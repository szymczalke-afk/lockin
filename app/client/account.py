"""Your own account: summoner and rank from the client, per-champion results from
the client (last 20 games) and from OP.GG (your ranked season)."""
import re
import time

from app.client import lp_history, social

# Summoner's Rift queues that count for your champion stats.
SR_QUEUES = {400: "Normal Draft", 420: "Ranked Solo/Duo", 430: "Normal Blind", 440: "Ranked Flex", 490: "Quickplay"}
LANES = {"TOP": "top", "JUNGLE": "jungle", "MIDDLE": "mid", "MID": "mid"}


def game_role(p: dict) -> str | None:
    t = p.get("timeline") or {}
    lane, role = t.get("lane"), t.get("role")
    if lane == "BOTTOM":
        return "support" if role == "DUO_SUPPORT" else "adc"
    return LANES.get(lane)


def champion_stats(games: list, key_to_id: dict) -> dict:
    """Match list -> {"by_role": {role: {champ: [games, wins]}}, "all": {champ: [games, wins]}, "counted": n}."""
    by_role, all_, counted = {}, {}, 0
    for g in games:
        if g.get("queueId") not in SR_QUEUES or g.get("gameDuration", 0) < 300:  # skip other modes, remakes
            continue
        p = (g.get("participants") or [{}])[0]  # the client only includes you here
        champ = key_to_id.get(str(p.get("championId")))
        if not champ:
            continue
        win = 1 if (p.get("stats") or {}).get("win") else 0
        counted += 1
        for bucket in [all_] + ([by_role.setdefault(game_role(p), {})] if game_role(p) else []):
            rec = bucket.setdefault(champ, [0, 0])
            rec[0] += 1
            rec[1] += win
    return {"by_role": by_role, "all": all_, "counted": counted}


QUEUE_NAMES = SR_QUEUES | {450: "ARAM", 1700: "Arena", 1710: "Arena", 3140: "Practice Tool", 0: "Custom",
                            2400: "ARAM: Mayhem", 900: "URF", 1900: "URF", 830: "Co-op vs AI", 840: "Co-op vs AI",
                            850: "Co-op vs AI", 870: "Co-op vs AI", 880: "Co-op vs AI", 890: "Co-op vs AI"}


def recent_games(games: list, key_to_id: dict, n: int = 20) -> list:
    out = []
    for g in games[:n]:
        p = (g.get("participants") or [{}])[0]
        s = p.get("stats") or {}
        out.append({"id": g.get("gameId"), "champion": key_to_id.get(str(p.get("championId"))),
                    "win": bool(s.get("win")), "remake": g.get("gameDuration", 0) < 300,
                    "kda": [s.get("kills", 0), s.get("deaths", 0), s.get("assists", 0)],
                    "cs": s.get("totalMinionsKilled", 0) + s.get("neutralMinionsKilled", 0),
                    "level": s.get("champLevel"), "gold": s.get("goldEarned"),
                    "damage": s.get("totalDamageDealtToChampions"),
                    "items": [s.get(f"item{i}", 0) for i in range(7)],
                    "spells": [p.get("spell1Id"), p.get("spell2Id")],
                    "queue": QUEUE_NAMES.get(g.get("queueId"), f"Queue {g.get('queueId')}"),
                    "role": game_role(p), "seconds": g.get("gameDuration", 0), "created": g.get("gameCreation")})
    return out


def game_detail(lcu, game_id: int, key_to_id: dict, my_puuid: str | None) -> dict | None:
    """Both teams of one of your games: champions, KDA, CS, items. No player names."""
    g = lcu.get(f"/lol-match-history/v1/games/{int(game_id)}")
    if not g:
        return None
    me = next((i["participantId"] for i in g.get("participantIdentities") or []
               if (i.get("player") or {}).get("puuid") == my_puuid), None)
    teams = {100: [], 200: []}
    for p in g.get("participants") or []:
        s = p.get("stats") or {}
        teams.setdefault(p.get("teamId"), []).append({
            "champion": key_to_id.get(str(p.get("championId"))), "me": p.get("participantId") == me,
            "kda": [s.get("kills", 0), s.get("deaths", 0), s.get("assists", 0)],
            "cs": s.get("totalMinionsKilled", 0) + s.get("neutralMinionsKilled", 0),
            "damage": s.get("totalDamageDealtToChampions"), "gold": s.get("goldEarned"),
            "items": [s.get(f"item{i}", 0) for i in range(7)], "win": bool(s.get("win"))})
    return {"id": g.get("gameId"), "teams": [{"side": "Blue" if k == 100 else "Red", "players": v,
                                             "win": bool(v and v[0]["win"])} for k, v in sorted(teams.items())]}


# Client region -> OP.GG region code, where they differ.
OPGG_REGIONS = {"NA1": "NA", "LA1": "LAN", "LA2": "LAS", "OC1": "OCE", "EUN1": "EUNE", "EUW1": "EUW"}


def norm(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", name.lower())


def rank_of(queues: dict, q: str) -> dict | None:
    r = queues.get(q) or {}
    if not r.get("tier") or r.get("tier") in ("NONE", ""):
        return None
    div = r.get("division")
    return {"tier": r["tier"].title(), "division": None if div in (None, "", "NA") else div, "lp": r.get("leaguePoints"),
            "wins": r.get("wins"), "losses": r.get("losses")}


def fix_hidden_losses(ranked: dict, opgg: dict) -> None:
    """The client reports other players' losses as 0 (so 94W 0L looked like 100% WR).
    Take wins/losses from OP.GG then; without it, the record is unknown, not 100%."""
    for q, r in ranked.items():
        if r and r.get("wins") and not r.get("losses"):
            o = opgg.get(q)
            if o and o.get("losses"):
                r["wins"], r["losses"] = o["wins"], o["losses"]
            else:
                r["wins"] = r["losses"] = None


def season_profile(source, lcu, name: str, tag: str, champions: dict) -> dict | None:
    """Ranked season per champion + dated rank points from OP.GG."""
    if not source or not name:
        return None
    loc = lcu.get("/riotclient/region-locale") or {}
    region = OPGG_REGIONS.get(loc.get("region", ""), loc.get("region", ""))
    try:
        prof = source.fetch_profile(name, tag or "", region)
    except Exception as e:  # OP.GG down or account not found: keep going without it
        return {"error": f"{type(e).__name__}: {e}"}
    ids = {norm(c["name"]): cid for cid, c in champions.items()}
    prof["champions"] = {ids[norm(n)]: v for n, v in prof["champions"].items() if norm(n) in ids}
    prof["region"] = region
    return prof


class Players:
    """Profiles of other players (clicked in match history), read from the client
    plus their public OP.GG season stats. Cached for `ttl` seconds."""

    def __init__(self, lcu, source=None, ttl: int = 600):
        self.lcu, self.source, self.ttl, self.cache = lcu, source, ttl, {}

    def get(self, puuid: str, champions: dict) -> dict | None:
        hit = self.cache.get(puuid)
        if hit and time.time() - hit[0] < self.ttl:
            return hit[1]
        summ = self.lcu.get(f"/lol-summoner/v2/summoners/puuid/{puuid}")
        if not summ:
            return None
        queues = (self.lcu.get(f"/lol-ranked/v1/ranked-stats/{puuid}") or {}).get("queueMap") or {}
        ranked = {"solo": rank_of(queues, "RANKED_SOLO_5x5"), "flex": rank_of(queues, "RANKED_FLEX_SR")}
        season = season_profile(self.source, self.lcu, summ.get("gameName"), summ.get("tagLine"), champions)
        fix_hidden_losses(ranked, (season or {}).get("ranked") or {})
        data = {
            "puuid": puuid,
            "summoner": {"name": summ.get("gameName"), "tag": summ.get("tagLine"),
                         "level": summ.get("summonerLevel"), "icon": summ.get("profileIconId")},
            "ranked": ranked,
            "season": season,
            "lp_graph": lp_history.graph({"solo": [], "flex": []}, (season or {}).get("rank_history") or [], ranked),
        }
        self.cache[puuid] = (time.time(), data)
        return data


class Account:
    """Reads and caches your account. Re-reads at most every `ttl` seconds."""

    def __init__(self, lcu, ttl: int = 300, season_source=None, season_ttl: int = 1800):
        self.lcu, self.ttl = lcu, ttl
        self.data, self.loaded_at, self.puuid = None, 0.0, None
        self.season_source, self.season_ttl = season_source, season_ttl
        self.season, self.season_at = None, 0.0

    def _season(self, summ: dict, champions: dict) -> dict | None:
        """Ranked season per champion from OP.GG, cached for `season_ttl` seconds."""
        if self.season and time.time() - self.season_at < self.season_ttl:
            return self.season
        prof = season_profile(self.season_source, self.lcu, summ.get("gameName"), summ.get("tagLine"), champions)
        if prof and "error" not in prof:
            self.season, self.season_at = prof, time.time()
        return prof

    def _matches(self) -> list:
        # The client only returns your last 20 games, whatever begIndex/endIndex say.
        r = self.lcu.get("/lol-match-history/v1/products/lol/current-summoner/matches?begIndex=0&endIndex=19")
        games = ((r or {}).get("games") or {}).get("games") or []
        seen, unique = set(), []
        for g in sorted(games, key=lambda g: g.get("gameCreation", 0), reverse=True):
            if g.get("gameId") not in seen:
                seen.add(g.get("gameId"))
                unique.append(g)
        return unique

    def get(self, key_to_id: dict, force: bool = False, champions: dict | None = None) -> dict | None:
        summ = self.lcu.get("/lol-summoner/v1/current-summoner")
        if not summ:
            return None
        fresh = time.time() - self.loaded_at < self.ttl and summ.get("puuid") == self.puuid
        if self.data and fresh and not force:
            return self.data
        if force:
            self.season = None
        ranked = self.lcu.get("/lol-ranked/v1/current-ranked-stats") or {}
        queues = ranked.get("queueMap") or {}

        rank = lambda q: rank_of(queues, q)  # noqa: E731

        games = self._matches()
        ranked_now = {"solo": rank("RANKED_SOLO_5x5"), "flex": rank("RANKED_FLEX_SR")}
        lp = lp_history.record(summ["puuid"], ranked_now) if summ.get("puuid") else {"solo": [], "flex": []}
        self.data = {
            "puuid": summ.get("puuid"),
            "summoner": {"name": summ.get("gameName") or summ.get("displayName"), "tag": summ.get("tagLine"),
                         "level": summ.get("summonerLevel"), "icon": summ.get("profileIconId")},
            "ranked": ranked_now,
            "lp_history": lp,
            "champions": champion_stats(games, key_to_id),
            "recent": recent_games(games, key_to_id),
            "games_read": len(games),
            "season": (season := self._season(summ, champions or {})),
            "lp_graph": lp_history.graph(lp, (season or {}).get("rank_history") or [], ranked_now),
        }
        self.loaded_at, self.puuid = time.time(), summ.get("puuid")
        social.remember(summ)
        return self.data
