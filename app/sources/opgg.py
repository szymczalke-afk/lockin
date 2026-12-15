"""OP.GG stats via their official MCP endpoint (JSON-RPC over HTTP).

Everything OP.GG-specific lives in this file. Another source only needs a
`fetch_meta()` / `fetch_details()` pair returning the same shapes.
"""
import ast
import json
import re

import httpx

URL = "https://mcp-api.op.gg/mcp"
CLIENT = "Lockin/1.0"
ROLES = ["top", "jungle", "mid", "adc", "support"]


def api_name(display_name: str) -> str:
    """'Dr. Mundo' -> 'DR_MUNDO', "Kai'Sa" -> 'KAISA', 'Nunu & Willump' -> 'NUNU_WILLUMP'."""
    s = re.sub(r"['.]", "", display_name).replace("&", " ")
    return "_".join(s.upper().split())


def decode(text: str):
    """Decode OP.GG's compact output.

    It looks like:  class Jungle: champion,play,win \\n\\n Root(Data([Jungle("Sion",41107,22654)]))
    We read the field names from the `class` lines, then parse the call
    expression with `ast` (no eval) and turn each call into a dict.
    """
    text = text.strip()
    if text.startswith("{"):
        return json.loads(text)
    fields, body = {}, []
    for line in text.splitlines():
        m = re.match(r"class (\w+): (.*)", line)
        if m:
            fields[m.group(1)] = [f.strip() for f in m.group(2).split(",")]
        elif line.strip():
            body.append(line)
    tree = ast.parse("\n".join(body), mode="eval").body

    def conv(node):
        if isinstance(node, ast.Call):
            names = fields.get(node.func.id, [])
            return {k: conv(v) for k, v in zip(names, node.args)}
        if isinstance(node, (ast.List, ast.Tuple)):
            return [conv(x) for x in node.elts]
        if isinstance(node, ast.Constant):
            return node.value
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
            return -conv(node.operand)
        if isinstance(node, ast.Name):
            return {"true": True, "false": False, "null": None}.get(node.id)
        raise ValueError(f"unexpected node {ast.dump(node)[:80]}")

    return conv(tree)


class OpggSource:
    name = "OP.GG"

    def __init__(self, client: httpx.Client | None = None):
        self.http = client or httpx.Client(timeout=60)

    def _call(self, tool: str, args: dict):
        args = {**args, "client_app": CLIENT}
        r = self.http.post(
            URL,
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                  "params": {"name": tool, "arguments": args}},
            headers={"Accept": "application/json, text/event-stream"},
        )
        r.raise_for_status()
        msg = r.json()
        if "error" in msg:
            raise LookupError(msg["error"].get("message", "OP.GG error"))
        return decode(msg["result"]["content"][0]["text"])

    def fetch_meta(self) -> dict:
        """{role: {display_name: {play, win, pick_rate, role_rate}}} for all roles."""
        fields = [f"data.positions.{r}[].{{champion,play,win,pick_rate,role_rate,ban_rate,tier,rank,rank_prev_patch,kda,is_rip}}" for r in ROLES]
        d = self._call("lol_list_lane_meta_champions", {"position": "all", "desired_output_fields": fields})
        positions = d["data"]["positions"]
        out = {}
        for role in ROLES:
            out[role] = {row["champion"]: {k: row.get(k) for k in ("play", "win", "pick_rate", "role_rate",
                                                                   "ban_rate", "tier", "rank", "rank_prev_patch", "kda", "is_rip")}
                         for row in positions.get(role) or []}
        return out

    def fetch_details(self, display_name: str, role: str) -> dict:
        """Lane matchups and duo synergies for one champion in one role.

        Returns {"patch": "16.24", "matchups": {opp_name: [play, win]},
                 "synergy": {ally_role: {ally_name: [play, win]}}}.
        Matchup win counts are from this champion's point of view.
        """
        name = api_name(display_name)
        guide = self._call("lol_get_lane_matchup_guide",
                           {"position": role, "my_champion": name, "opponent_champion": name})
        data = guide.get("data", {})
        trends = (data.get("trends") or {}).get("win") or [{}]
        out = {
            "patch": trends[0].get("version"),
            "matchups": {c["champion_name"]: [c["play"], c["win"]] for c in data.get("counters") or []},
            "synergy": {},
        }
        for ally_role in ROLES:
            if ally_role == role:
                continue
            try:
                s = self._call("lol_get_champion_synergies", {
                    "champion": name, "my_position": role, "synergy_position": ally_role,
                    "desired_output_fields": ["data.synergies[].{synergy_champion_name,play,win}"]})
            except LookupError:
                continue
            out["synergy"][ally_role] = {x["synergy_champion_name"]: [x["play"], x["win"]]
                                         for x in s["data"]["synergies"] or []}
        return out

    def fetch_player(self, game_name: str, tag: str, region: str) -> dict:
        """Any player's public OP.GG profile: rank, season champions, rank points, last 20 games."""
        d = self._call("lol_get_summoner_profile", {"game_name": game_name, "tag_line": tag, "region": region,
                       "desired_output_fields": ["data.summoner.{game_name,tagline,level,profile_image_url,updated_at}",
                                                 "data.summoner.league_stats[].{game_type,win,lose}",
                                                 "data.summoner.league_stats[].tier_info.{tier,division,lp}"]})
        s = d["data"]["summoner"]
        season = self.fetch_profile(game_name, tag, region)
        m = self._call("lol_list_summoner_matches", {"game_name": game_name, "tag_line": tag, "region": region, "limit": 20,
                       "desired_output_fields": ["data.game_history[].{id,created_at,game_type,game_length_second}",
                                                 "data.game_history[].participants[].{champion_name,spells[],items[],position}",
                                                 "data.game_history[].participants[].summoner.{game_name}",
                                                 "data.game_history[].participants[].stats.{kill,death,assist,result,minion_kill,neutral_minion_kill,op_score_rank}",
                                                 "data.game_history[].participants[].rune.{primary_page_id,primary_rune_id,secondary_page_id}"]})
        data = m.get("data") if isinstance(m, dict) else None
        games = []
        for g in (data or {}).get("game_history") or [] if isinstance(data, dict) else []:
            me = next((x for x in g.get("participants") or [] if (x.get("summoner") or {}).get("game_name") == s["game_name"]), None)
            if not me:
                continue
            st, rune = me.get("stats") or {}, me.get("rune") or {}
            games.append({"id": g.get("id"), "time": g.get("created_at"), "queue": GAME_TYPES.get(g.get("game_type"), (g.get("game_type") or "").title()),
                          "seconds": g.get("game_length_second") or 0, "champion": me.get("champion_name"),
                          "position": (me.get("position") or "").lower(), "kda": [st.get("kill", 0), st.get("death", 0), st.get("assist", 0)],
                          "cs": (st.get("minion_kill") or 0) + (st.get("neutral_minion_kill") or 0), "win": st.get("result") == "WIN",
                          "remake": st.get("result") not in ("WIN", "LOSE"), "rank_in_game": st.get("op_score_rank"),
                          "spells": me.get("spells") or [], "items": me.get("items") or [],
                          "keystone": rune.get("primary_rune_id"), "primary": rune.get("primary_page_id"), "secondary": rune.get("secondary_page_id")})
        return {"source": "opgg", "region": region,
                "summoner": {"name": s["game_name"], "tag": s.get("tagline"), "level": s.get("level"), "icon_url": s.get("profile_image_url")},
                "ranked": _ranked(s.get("league_stats")), "season": season, "games": games}

    def fetch_profile(self, game_name: str, tag: str, region: str) -> dict:
        """Your ranked season per champion: {"season_id", "updated_at", "total": [play, win],
        "champions": {display_name: [play, win]}}. Sends your Riot ID to OP.GG (you agreed to this)."""
        d = self._call("lol_get_summoner_profile", {
            "game_name": game_name, "tag_line": tag, "region": region,
            "desired_output_fields": [
                "data.summoner.updated_at",
                "data.summoner.previous_season_tiers[].season_id",
                "data.summoner.previous_season_tiers[].rank_entries[].game_type",
                "data.summoner.previous_season_tiers[].rank_entries[].rank_info.{tier,division,lp,created_at}",
                "data.summoner.previous_season_tiers[].rank_entries[].high_rank_info.{tier,division,lp,created_at}",
                "data.summoner.current_season_high_tiers.rank_entries[].game_type",
                "data.summoner.current_season_high_tiers.rank_entries[].high_rank_info.{tier,division,lp,created_at}",
                "data.summoner.ranked_most_champions.{season_id,play,win}",
                "data.summoner.ranked_most_champions.my_champion_stats[].{champion_name,play,win}",
                "data.summoner.league_stats[].{game_type,win,lose}",
                "data.summoner.league_stats[].tier_info.{tier,division,lp}"]})
        summ = d["data"]["summoner"]
        rm = summ.get("ranked_most_champions") or {}
        return {"season_id": rm.get("season_id"), "updated_at": summ.get("updated_at"),
                "rank_history": rank_history(summ),
                "total": [rm.get("play", 0), rm.get("win", 0)],
                "ranked": _ranked(summ.get("league_stats")),
                "champions": {c["champion_name"]: [c["play"], c["win"]] for c in rm.get("my_champion_stats") or []}}


# OP.GG region codes, most played first; searched in parallel for a Riot ID
ALL_REGIONS = ["EUW", "EUNE", "NA", "KR", "BR", "LAN", "LAS", "OCE", "JP", "TR", "RU", "ME", "SG", "TW", "VN"]
GAME_TYPES = {"SOLORANKED": "Ranked Solo/Duo", "FLEXRANKED": "Ranked Flex", "NORMAL": "Normal", "ARAM": "ARAM"}


def _ranked(stats: list) -> dict:
    out = {"solo": None, "flex": None}
    for x in stats or []:
        q = QUEUES.get(x.get("game_type"))
        t = x.get("tier_info") or {}
        if q and t.get("tier"):
            div = t.get("division")
            apex = t["tier"].upper() in ("MASTER", "GRANDMASTER", "CHALLENGER")
            out[q] = {"tier": t["tier"].title(), "division": None if apex or not div else ROMAN.get(div, str(div)),
                      "lp": t.get("lp"), "wins": x.get("win") or 0, "losses": x.get("lose") or 0}
    return out


_pro_cache: dict = {}


def find_pros(src, query: str, regions: list[str]) -> list[dict]:
    """Esports pros whose nickname/alias matches what you typed (OP.GG pro player list)."""
    from concurrent.futures import ThreadPoolExecutor
    q = query.strip().lower()
    if len(q) < 3:
        return []

    def one(region):
        key = (q, region)
        if key not in _pro_cache:
            try:
                d = src._call("lol_get_pro_player_riot_id", {"player_name": query.strip(), "region": region, "return_suggestions": True})
                cands = [(d.get("data") or {}).get("player")] + list(d.get("suggestions") or [])
            except Exception:
                cands = []
            out = []
            for c in cands:
                if not c or not c.get("riot_id"):
                    continue
                names = [str(a).lower() for a in [c.get("nickname"), *(c.get("aliases") or []), c["riot_id"]["game_name"]] if a]
                # only real matches: OP.GG's lookup is fuzzy and sometimes returns someone else
                if any(n == q or (len(q) >= 4 and n.startswith(q)) for n in names):
                    out.append({"name": c["riot_id"]["game_name"], "tag": c["riot_id"]["tagline"], "region": (c.get("region") or region).upper(),
                                "pro": c.get("nickname"), "team": (c.get("team") or {}).get("name"), "source": "Pro"})
            _pro_cache[key] = out
        return _pro_cache[key]
    with ThreadPoolExecutor(4) as ex:
        return [r for rows in ex.map(one, regions) for r in rows]


def lookup(src, game_name: str, tag: str, regions: list[str] | None = None) -> list[dict]:
    """Find a Riot ID on every region (OP.GG). Returns the regions where it exists."""
    from concurrent.futures import ThreadPoolExecutor

    def one(region):
        try:
            d = src._call("lol_get_summoner_profile", {"game_name": game_name, "tag_line": tag, "region": region,
                          "desired_output_fields": ["data.summoner.{game_name,tagline,level,profile_image_url}",
                                                    "data.summoner.league_stats[].{game_type,win,lose}",
                                                    "data.summoner.league_stats[].tier_info.{tier,division,lp}"]})
            s = d["data"]["summoner"]
        except Exception:
            return None
        if not s or not s.get("game_name"):
            return None
        return {"region": region, "name": s["game_name"], "tag": s.get("tagline"), "level": s.get("level"),
                "icon_url": s.get("profile_image_url"), "ranked": _ranked(s.get("league_stats"))}
    with ThreadPoolExecutor(8) as ex:
        return [r for r in ex.map(one, regions or ALL_REGIONS) if r]


ROMAN = {1: "I", 2: "II", 3: "III", 4: "IV"}
QUEUES = {"SOLORANKED": "solo", "FLEXRANKED": "flex"}


def rank_history(summ: dict) -> list:
    """Dated rank points OP.GG knows: each past season's final rank and peak, and this
    season's peak. [{"queue", "kind", "time", "tier", "division", "lp"}], oldest first."""
    out = []

    def add(queue, kind, info):
        if not info or not info.get("tier") or not info.get("created_at"):
            return
        tier = info["tier"].title()
        out.append({"queue": QUEUES.get(queue, queue), "kind": kind, "time": info["created_at"], "tier": tier,
                    "division": None if tier in ("Master", "Grandmaster", "Challenger") else ROMAN.get(info.get("division")),
                    "lp": info.get("lp") or 0})

    for season in summ.get("previous_season_tiers") or []:
        for e in season.get("rank_entries") or []:
            add(e.get("game_type"), "season end", e.get("rank_info"))
            add(e.get("game_type"), "season peak", e.get("high_rank_info"))
    for e in (summ.get("current_season_high_tiers") or {}).get("rank_entries") or []:
        add(e.get("game_type"), "peak this season", e.get("high_rank_info"))
    return sorted(out, key=lambda x: x["time"])
