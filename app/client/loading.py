"""Loading screen: every player in your game with rank and a few plain tags
("Main", "Good farmer", "Hot streak", ...), all from their own recent games
and OP.GG season stats. Only shown once the game has started (names are public
on the loading screen then)."""
from concurrent.futures import ThreadPoolExecutor


def recent(lcu, puuid: str) -> list[dict]:
    """Last 20 games of a player, from the client's match list (no per-game calls)."""
    r = lcu.get(f"/lol-match-history/v1/products/lol/{puuid}/matches?begIndex=0&endIndex=19") or {}
    out = []
    for g in (r.get("games") or {}).get("games") or []:
        p = (g.get("participants") or [{}])[0]
        st = p.get("stats") or {}
        mins = max(1, (g.get("gameDuration") or 0) / 60)
        if (g.get("gameDuration") or 0) < 300:  # remakes
            continue
        out.append({"champ": str(p.get("championId")), "win": bool(st.get("win")), "time": g.get("gameCreation", 0),
                    "k": st.get("kills", 0), "d": st.get("deaths", 0), "a": st.get("assists", 0),
                    "cspm": ((st.get("totalMinionsKilled") or 0) + (st.get("neutralMinionsKilled") or 0)) / mins,
                    "role": ((p.get("timeline") or {}).get("lane") or "").lower(),
                    "dpm": (st.get("totalDamageDealtToChampions") or 0) / mins,
                    "gpm": (st.get("goldEarned") or 0) / mins, "vpm": (st.get("visionScore") or 0) / mins})
    return sorted(out, key=lambda x: x["time"], reverse=True)


def summary(games: list[dict], champ_id: str) -> dict:
    """Averages over the last games (real numbers, shown as they are)."""
    n = len(games)
    if not n:
        return {"games": 0}
    k, d, a = (sum(g[x] for g in games) / n for x in "kda")
    farm = [g["cspm"] for g in games if g["cspm"] > 3]  # supports and remakes would drag it down
    on = [g for g in games if g["champ"] == champ_id]
    roles = {}
    for g in games:
        if g["role"] and g["role"] != "none":
            roles[g["role"]] = roles.get(g["role"], 0) + 1
    streak = 0
    for g in games:
        if g["win"] != games[0]["win"]:
            break
        streak += 1
    return {"games": n, "wins": sum(g["win"] for g in games), "kda": [round(k, 1), round(d, 1), round(a, 1)],
            "cspm": round(sum(farm) / len(farm), 1) if len(farm) >= 3 else None,
            "on_champ": len(on), "on_champ_wins": sum(g["win"] for g in on),
            "main_role": max(roles, key=roles.get) if roles else None,
            "streak": streak if games[0]["win"] else -streak,
            "form": ["W" if g["win"] else "L" for g in games[:10]],
            "dpm": round(sum(g.get("dpm", 0) for g in games) / n), "gpm": round(sum(g.get("gpm", 0) for g in games) / n),
            "vpm": round(sum(g.get("vpm", 0) for g in games) / n, 1), "last_played": games[0]["time"],
            # on the champion they're playing now, in these games
            "champ_kda": [round(sum(g[x] for g in on) / len(on), 1) for x in "kda"] if on else None}


def tags(games: list[dict], champ_id: str, season: list | None) -> list[dict]:
    """Plain facts from data we have. season = [play, win] on this champion this ranked season."""
    out = []
    on = [g for g in games if g["champ"] == champ_id]
    s_play, s_win = season or (0, 0)
    if s_play >= 50 or (len(games) >= 10 and len(on) >= 0.6 * len(games)):
        out.append({"t": "One-trick" if len(on) >= 0.8 * max(1, len(games)) else "Main", "kind": "good",
                    "why": f"{s_play} ranked games on it this season, {len(on)} of last {len(games)} games"})
    elif s_play >= 15 or len(on) >= 5:
        out.append({"t": "Experienced", "kind": "good", "why": f"{s_play} ranked games this season, {len(on)} of last {len(games)}"})
    elif s_play == 0 and not on and games:
        out.append({"t": "First time", "kind": "bad", "first": True,
                    "why": f"no ranked games on it this season and none in their last {len(games)} games"})
    if s_play >= 10:
        wr = s_win / s_play
        if wr >= 0.6:
            out.append({"t": f"{round(100 * wr)}% WR on champ", "kind": "good", "why": f"{s_win}W {s_play - s_win}L this season"})
        elif wr <= 0.42:
            out.append({"t": f"{round(100 * wr)}% WR on champ", "kind": "bad", "why": f"{s_win}W {s_play - s_win}L this season"})
    streak = 0
    for g in games:
        if g["win"] != games[0]["win"]:
            break
        streak += 1
    if streak >= 3:
        out.append({"t": f"{streak} {'wins' if games[0]['win'] else 'losses'} in a row", "kind": "good" if games[0]["win"] else "bad",
                    "why": "most recent games"})
    farm = [g["cspm"] for g in games if g["role"] not in ("bottom",) or g["cspm"] > 3]  # supports drag the average down
    farm = [c for c in farm if c > 3]
    if len(farm) >= 5:
        avg = sum(farm) / len(farm)
        if avg >= 7.5:
            out.append({"t": "Big farmer", "kind": "good", "why": f"{avg:.1f} CS/min in last {len(farm)} games"})
        elif avg < 5.5:
            out.append({"t": "Low farm", "kind": "bad", "why": f"{avg:.1f} CS/min in last {len(farm)} games"})
    if len(games) >= 5:
        k, d, a = (sum(g[x] for g in games) for x in "kda")
        kda = (k + a) / max(1, d)
        if kda >= 4:
            out.append({"t": f"{kda:.1f} KDA", "kind": "good", "why": f"last {len(games)} games"})
        elif d / len(games) >= 8:
            out.append({"t": "Inter", "kind": "bad", "why": f"{d / len(games):.1f} deaths per game, last {len(games)}"})
    return out


def lobby(lcu, players, champions: dict, my_puuid: str | None, key_to_id: dict | None = None) -> dict | None:
    """key_to_id: the client's numeric champion ids -> Data Dragon ids (what the page and OP.GG stats use)."""
    key_to_id = key_to_id or {}
    s = lcu.get("/lol-gameflow/v1/session") or {}
    gd = s.get("gameData") or {}
    teams = [gd.get("teamOne") or [], gd.get("teamTwo") or []]
    if not any(teams):
        return None

    spells = {str(x.get("puuid") or x.get("summonerInternalName")): [x.get("spell1Id"), x.get("spell2Id")]
              for x in gd.get("playerChampionSelections") or []}

    def one(p):
        puuid, num = p.get("puuid"), str(p.get("championId") or "")
        cid = key_to_id.get(num, num)
        prof = players.get(puuid, champions) if puuid else None
        games = [g | {"champ": key_to_id.get(g["champ"], g["champ"])} for g in (recent(lcu, puuid) if puuid else [])]
        season = ((prof or {}).get("season") or {}).get("champions", {}).get(cid) if prof else None
        wr_recent = sum(g["win"] for g in games) / len(games) if games else None
        return {"puuid": puuid, "champ": cid, "me": puuid == my_puuid,
                "name": (prof or {}).get("summoner", {}).get("name") or p.get("gameName") or p.get("summonerName"),
                "tag": (prof or {}).get("summoner", {}).get("tag") or p.get("tagLine"),
                "icon": (prof or {}).get("summoner", {}).get("icon"),
                "ranked": (prof or {}).get("ranked") or {}, "season_champ": season,
                "level": (prof or {}).get("summoner", {}).get("level"),
                "position": (p.get("selectedPosition") or "").lower() or None,
                "spells": spells.get(str(puuid)) or spells.get(str(p.get("summonerInternalName"))),
                "recent": {"games": len(games), "wr": wr_recent}, "stats": summary(games, cid),
                "tags": tags(games, cid, season),
                # their 3 most played ranked champions this season (OP.GG)
                "top_champs": sorted(((k, v) for k, v in ((prof or {}).get("season") or {}).get("champions", {}).items() if v and v[0]),
                                     key=lambda kv: -kv[1][0])[:3]}

    order = {"top": 0, "jungle": 1, "middle": 2, "bottom": 3, "utility": 4}
    with ThreadPoolExecutor(10) as ex:
        t1, t2 = (sorted(ex.map(one, t), key=lambda x: order.get(x["position"] or "", 9)) for t in teams)
    mine = 0 if any(x["me"] for x in t1) else 1 if any(x["me"] for x in t2) else 0
    return {"queue": (gd.get("queue") or {}).get("description") or "", "allies": [t1, t2][mine], "enemies": [t1, t2][1 - mine]}
