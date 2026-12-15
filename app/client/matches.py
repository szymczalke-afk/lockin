"""Your match history with full games: all 10 players, their names, stats and a
performance score (0-10) with MVP (best on the winning team) and ACE (best on
the losing team).

The score is Lockin's own: each player is ranked against the other nine on a
few stats and the ranks are mixed with the weights in config/weights.json
("match_score"). It is not OP.GG's OP Score, whose formula is not public.
"""
from app.client.account import QUEUE_NAMES

MULTI = {2: "Double Kill", 3: "Triple Kill", 4: "Quadra Kill", 5: "Penta Kill"}


def rank_share(values: list) -> list:
    """Each value -> 0..1 by its rank among the others (best = 1, ties share)."""
    n = len(values)
    if n < 2:
        return [0.5] * n
    out = []
    for v in values:
        below = sum(1 for o in values if o < v)
        equal = sum(1 for o in values if o == v) - 1
        out.append((below + equal / 2) / (n - 1))
    return out


def score_players(players: list, weights: dict) -> None:
    """Adds "score", "score_rank" and "badge" (MVP/ACE) to each player in place."""
    metrics = {
        "kda": [(p["kda"][0] + p["kda"][2]) / max(1, p["kda"][1]) for p in players],
        "kp": [p["kp"] for p in players],
        "damage": [p["damage"] for p in players],
        "taken": [p["taken"] for p in players],
        "gold": [p["gold"] for p in players],
        "vision": [p["vision"] for p in players],
        "cs": [p["cs"] for p in players],
    }
    shares = {m: rank_share(v) for m, v in metrics.items()}
    total_w = sum(weights[m] for m in metrics)
    for i, p in enumerate(players):
        p["score"] = round(10 * sum(weights[m] * shares[m][i] for m in metrics) / total_w, 1)
    order = sorted(range(len(players)), key=lambda i: players[i]["score"], reverse=True)
    for r, i in enumerate(order, 1):
        players[i]["score_rank"] = r
    for win in (True, False):
        team = [p for p in players if p["win"] == win]
        if team:
            max(team, key=lambda p: p["score"])["badge"] = "MVP" if win else "ACE"


def _position(t: dict) -> str | None:
    lane, role = t.get("lane"), t.get("role")
    if lane == "BOTTOM":
        return "support" if role == "DUO_SUPPORT" else "adc"
    return {"TOP": "top", "JUNGLE": "jungle", "MIDDLE": "mid"}.get(lane)


def parse_game(g: dict, key_to_id: dict, my_puuid: str | None, weights: dict) -> dict:
    ids = {i["participantId"]: (i.get("player") or {}) for i in g.get("participantIdentities") or []}
    minutes = max(1, (g.get("gameDuration") or 0) / 60)
    team_kills = {}
    for p in g.get("participants") or []:
        team_kills[p["teamId"]] = team_kills.get(p["teamId"], 0) + (p.get("stats") or {}).get("kills", 0)

    players = []
    for p in g.get("participants") or []:
        s, who = p.get("stats") or {}, ids.get(p.get("participantId"), {})
        k, d, a = s.get("kills", 0), s.get("deaths", 0), s.get("assists", 0)
        cs = s.get("totalMinionsKilled", 0) + s.get("neutralMinionsKilled", 0)
        players.append({
            "name": who.get("gameName") or who.get("summonerName") or "", "tag": who.get("tagLine") or "",
            "puuid": who.get("puuid") or "",
            "me": bool(my_puuid) and who.get("puuid") == my_puuid,
            "team": p.get("teamId"), "win": bool(s.get("win")),
            "champion": key_to_id.get(str(p.get("championId"))), "level": s.get("champLevel"),
            "spells": [p.get("spell1Id"), p.get("spell2Id")],
            "keystone": s.get("perk0"), "sub_style": s.get("perkSubStyle"),
            "kda": [k, d, a], "kp": round((k + a) / max(1, team_kills.get(p.get("teamId"), 0)), 3),
            "cs": cs, "cs_min": round(cs / minutes, 1),
            "damage": s.get("totalDamageDealtToChampions", 0), "taken": s.get("totalDamageTaken", 0),
            "gold": s.get("goldEarned", 0), "vision": s.get("visionScore", 0),
            "wards": [s.get("wardsPlaced", 0), s.get("wardsKilled", 0), s.get("visionWardsBoughtInGame", 0)],
            "items": [s.get(f"item{i}", 0) for i in range(7)],
            "multikill": MULTI.get(s.get("largestMultiKill", 0)),
            "position": _position(p.get("timeline") or {}),
        })
    remake = (g.get("gameDuration") or 0) < 300
    if len(players) >= 2 and not remake:
        score_players(players, weights)

    teams = []
    for t in g.get("teams") or []:
        tid = t.get("teamId")
        mates = [p for p in players if p["team"] == tid]
        teams.append({
            "side": "Blue" if tid == 100 else "Red", "id": tid,
            "win": t.get("win") in ("Win", True),
            "kills": sum(p["kda"][0] for p in mates), "gold": sum(p["gold"] for p in mates),
            "baron": t.get("baronKills", 0), "dragon": t.get("dragonKills", 0), "tower": t.get("towerKills", 0),
            "grubs": t.get("hordeKills", 0), "herald": t.get("riftHeraldKills", 0),
            "bans": [key_to_id.get(str(b.get("championId"))) for b in t.get("bans") or []],
        })
    me = next((p for p in players if p["me"]), players[0] if len(players) == 1 else None)
    return {"id": g.get("gameId"), "queue": QUEUE_NAMES.get(g.get("queueId"), f"Queue {g.get('queueId')}"),
            "created": g.get("gameCreation"), "seconds": g.get("gameDuration", 0), "remake": remake,
            "teams": teams, "players": players, "me": me}


class MatchHistory:
    """Loads full details of your last 20 games from the client. Finished games never
    change, so each one is fetched once and kept in memory."""

    def __init__(self, lcu):
        self.lcu, self.cache = lcu, {}

    def get(self, key_to_id: dict, my_puuid: str | None, weights: dict, of_puuid: str | None = None) -> list | None:
        """Last 20 games of you, or of any player (`of_puuid`) the client can see."""
        who = of_puuid or "current-summoner"
        r = self.lcu.get(f"/lol-match-history/v1/products/lol/{who}/matches?begIndex=0&endIndex=19")
        if r is None:
            return None
        games = sorted(((r.get("games") or {}).get("games") or []), key=lambda g: g.get("gameCreation", 0), reverse=True)
        focus = of_puuid or my_puuid
        out = []
        for g in games:
            key = (g.get("gameId"), focus)
            if key in self.cache:
                out.append(self.cache[key])
                continue
            full = self.lcu.get(f"/lol-match-history/v1/games/{g.get('gameId')}")
            if not full:
                continue
            parsed = parse_game(full, key_to_id, focus, weights)
            if focus:  # only cache once we know whose game it is
                self.cache[key] = parsed
            out.append(parsed)
        return out
