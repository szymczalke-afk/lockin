"""Runes and summoner spells based on what the best players of a champion play.

1. OP.GG champion leaderboards (KR, EUW, EUNE, NA): the top one-tricks of the champion.
2. Their last 20 games from OP.GG, keeping the games on that champion:
   keystone, rune trees, spells, date, result.
3. A full rune page needs every minor rune, which OP.GG's match list doesn't give.
   So the page comes from OP.GG's most-played page for the champion and role
   (Challenger first, then lower tiers) whose trees match the pros' most common
   keystone + trees. If none matches, OP.GG's Challenger page is used and the
   result says so.
"""
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

from app.sources.opgg import OpggSource, api_name

REGIONS = ["KR", "EUW", "EUNE", "NA"]
PER_REGION = 3
TTL = 6 * 3600
TIERS = ["challenger", "grandmaster", "master", "all"]
_cache: dict = {}


def _pros(src: OpggSource, champ: str) -> list[dict]:
    def board(region):
        try:
            lb = src._call("lol_list_champion_leaderboard", {"region": region, "champion": champ, "desired_output_fields": [
                "leaderboard[].rank", "leaderboard[].summoner.{game_name,tagline}", "leaderboard[].most_champion_stat.{play,win}"]})
        except Exception:
            return []
        return [{"region": region, "rank": x["rank"], "name": x["summoner"]["game_name"], "tag": x["summoner"]["tagline"],
                 "play": x["most_champion_stat"]["play"], "win": x["most_champion_stat"]["win"]}
                for x in (lb.get("leaderboard") or [])[:PER_REGION]]
    with ThreadPoolExecutor(4) as ex:
        return [p for b in ex.map(board, REGIONS) for p in b]


def _games(src: OpggSource, pro: dict, display_name: str) -> list[dict]:
    try:
        m = src._call("lol_list_summoner_matches", {"game_name": pro["name"], "tag_line": pro["tag"], "region": pro["region"], "limit": 20,
                      "desired_output_fields": ["data.game_history[].{created_at,game_type}",
                                                "data.game_history[].participants[].{champion_name,spells[],position,items[]}",
                                                "data.game_history[].participants[].rune.{primary_page_id,primary_rune_id,secondary_page_id}",
                                                "data.game_history[].participants[].summoner.{game_name}",
                                                "data.game_history[].participants[].stats.{result}"]})
    except Exception:
        return []
    out = []
    data = m.get("data") if isinstance(m, dict) else None
    for g in (data or {}).get("game_history") or [] if isinstance(data, dict) else []:
        me = next((p for p in g.get("participants") or [] if (p.get("summoner") or {}).get("game_name") == pro["name"]), None)
        if not me or me.get("champion_name") != display_name or not me.get("rune"):
            continue
        out.append({"player": pro["name"], "tag": pro["tag"], "region": pro["region"], "time": g.get("created_at"),
                    "queue": g.get("game_type"), "position": (me.get("position") or "").lower(), "items": me.get("items") or [],
                    "keystone": me["rune"]["primary_rune_id"], "primary": me["rune"]["primary_page_id"],
                    "secondary": me["rune"]["secondary_page_id"], "spells": me.get("spells") or [],
                    "win": (me.get("stats") or {}).get("result") == "WIN"})
    return out


def _page(src: OpggSource, champ: str, role: str, tier: str) -> dict | None:
    try:
        a = src._call("lol_get_champion_analysis", {"game_mode": "ranked", "champion": champ, "position": role, "tier": tier,
                      "desired_output_fields": ["data.runes.{primary_page_id,primary_rune_ids[],secondary_page_id,secondary_rune_ids[],stat_mod_ids[],play,win}",
                                                "data.summoner_spells.{ids[],play,win}"]})
    except Exception:
        return None
    d = a.get("data") or {}
    r = d.get("runes")
    if not r or not r.get("primary_rune_ids"):
        return None
    return {"tier": tier, "primary": r["primary_page_id"], "secondary": r["secondary_page_id"],
            "perks": r["primary_rune_ids"] + r["secondary_rune_ids"] + r["stat_mod_ids"],
            "play": r.get("play"), "win": r.get("win"), "spells": (d.get("summoner_spells") or {}).get("ids") or []}


def build(display_name: str, role: str, src: OpggSource | None = None) -> dict:
    key = (display_name, role)
    if key in _cache and time.time() - _cache[key]["at"] < TTL:
        return _cache[key]["data"]
    src = src or OpggSource()
    champ = api_name(display_name)
    pros = _pros(src, champ)
    with ThreadPoolExecutor(4) as ex:
        games = [g for gs in ex.map(lambda p: _games(src, p, display_name), pros) for g in gs]
    games.sort(key=lambda g: g["time"] or "", reverse=True)
    data = from_games(src, champ, display_name, role, games)
    data["pros"] = pros
    _cache[key] = {"at": time.time(), "data": data}
    return data


def from_games(src: OpggSource, champ: str, display_name: str, role: str, games: list[dict]) -> dict:
    pos = lambda g: {"bottom": "adc", "utility": "support", "middle": "mid"}.get(g["position"], g["position"])  # noqa: E731
    in_role = [g for g in games if pos(g) == role] or games

    combos = Counter((g["keystone"], g["primary"], g["secondary"]) for g in in_role)
    spells = Counter(tuple(g["spells"]) for g in in_role if len(g["spells"]) == 2)
    top = combos.most_common(1)[0][0] if combos else None

    page, note = None, ""
    first = None
    for tier in TIERS:
        p = _page(src, champ, role, tier)
        first = first or p
        if p and top and p["primary"] == top[1] and p["secondary"] == top[2]:
            page = dict(p, perks=[top[0]] + p["perks"][1:])  # slots 1-3 don't depend on the keystone
            note = f"Their most-used keystone and trees; minor runes and shards from OP.GG's most-played {tier.title()} page with the same trees."
            break
    if not page and first:
        page = first
        note = ("OP.GG's most-played Challenger page. Their most common setup uses other trees, "
                "and OP.GG doesn't list its minor runes, so it can't be built exactly." if top else
                "No recent games on this champion found; OP.GG's most-played Challenger page.")
    spell_pick = list(spells.most_common(1)[0][0]) if spells else (page or {}).get("spells") or []
    data = {"champion": display_name, "role": role, "games": in_role[:30],
            "keystones": [{"keystone": k, "primary": p, "secondary": s, "games": n} for (k, p, s), n in combos.most_common(4)],
            "spells": spell_pick, "spells_from": "their games" if spells else "OP.GG",
            "page": page, "note": note}
    return data


def from_player(name: str, tag: str, region: str, display_name: str, role: str | None = None, src: OpggSource | None = None) -> dict:
    """Runes and spells one player used on a champion in their last 20 games."""
    src = src or OpggSource()
    prof = src.fetch_player(name, tag, region)
    games = [dict(g, player=prof["summoner"]["name"], tag=prof["summoner"]["tag"], region=region)
             for g in prof["games"] if g["champion"] == display_name and g["keystone"]]
    if not role:
        roles = Counter(g["position"] for g in games if g["position"])
        role = roles.most_common(1)[0][0] if roles else "jungle"
        role = {"bottom": "adc", "utility": "support", "middle": "mid"}.get(role, role)
    data = from_games(src, api_name(display_name), display_name, role, games)
    data["pros"] = [{"region": region, "name": prof["summoner"]["name"], "tag": prof["summoner"]["tag"], "play": len(games), "rank": None}]
    data["player"] = True
    return data


_analysis: dict = {}


def analysis(display_name: str, role: str, tier: str = "emerald_plus", src: OpggSource | None = None, mode: str = "ranked") -> dict:
    """OP.GG's most popular full build for a champion + role (Emerald+): runes, spells, items, skill order."""
    key = (display_name, role, tier, mode)
    if key in _analysis and time.time() - _analysis[key]["at"] < TTL:
        return _analysis[key]["data"]
    src = src or OpggSource()
    a = src._call("lol_get_champion_analysis", {"game_mode": mode, "champion": api_name(display_name), "position": role, **({} if mode == "aram" else {"tier": tier}),
                  "desired_output_fields": [
                      "data.runes.{primary_page_id,primary_rune_ids[],secondary_page_id,secondary_rune_ids[],stat_mod_ids[],play,win}",
                      "data.summoner_spells.{ids[],play,win}", "data.starter_items.{ids[],play,win}", "data.core_items.{ids[],play,win}",
                      "data.boots.{ids[],play,win}", "data.fourth_items[].{ids[],play,win}", "data.last_items[].{ids[],play,win}",
                      "data.skills.{order[],play,win}", "data.skill_masteries.{ids[],play,win}", "data.summary.average_stats.{win_rate,play}"]})
    d = a.get("data") or {}
    r = d.get("runes") or {}
    pick = lambda x: {"ids": x.get("ids") or [], "play": x.get("play"), "win": x.get("win")} if x else None  # noqa: E731
    data = {
        "page": {"primary": r.get("primary_page_id"), "secondary": r.get("secondary_page_id"),
                 "perks": (r.get("primary_rune_ids") or []) + (r.get("secondary_rune_ids") or []) + (r.get("stat_mod_ids") or []),
                 "play": r.get("play"), "win": r.get("win")} if r.get("primary_rune_ids") else None,
        "spells": pick(d.get("summoner_spells")),
        "items": {"starter": pick(d.get("starter_items")), "core": pick(d.get("core_items")), "boots": pick(d.get("boots")),
                  "fourth": [pick(x) for x in d.get("fourth_items") or []], "last": [pick(x) for x in d.get("last_items") or []]},
        "skills": {"order": (d.get("skills") or {}).get("order") or [], "max": (d.get("skill_masteries") or {}).get("ids") or [],
                   "play": (d.get("skills") or {}).get("play"), "win": (d.get("skills") or {}).get("win")},
        "stats": (d.get("summary") or {}).get("average_stats") or {},
        "tier": tier, "mode": mode,
    }
    _analysis[key] = {"at": time.time(), "data": data}
    return data


def items_from_games(games: list[dict], item_data: dict) -> dict:
    """Most common finished items / boots in a list of games (final inventories)."""
    fin, boots = Counter(), Counter()
    for g in games:
        for i in set(g.get("items") or []):
            it = item_data.get(str(i))
            if not it or it["consumable"]:
                continue
            if it["boots"] and it["gold"] > 300:
                boots[i] += 1
            elif it["final"] and it["gold"] >= 2000:
                fin[i] += 1
    n = max(1, len(games))
    return {"core": [{"id": i, "share": c / n} for i, c in fin.most_common(6)],
            "boots": [{"id": i, "share": c / n} for i, c in boots.most_common(2)]}
