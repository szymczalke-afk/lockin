"""Pick rating: score = weighted mix of meta, lane matchup, synergy, team fit
and (when the client is connected) your own results on the champion.

Every part is a 0-100 number (50 = neutral). A part without real data is left
out and the remaining weights are rescaled. Nothing is ever estimated.
"""
from dataclasses import dataclass, field


@dataclass
class Draft:
    my_role: str
    allies: dict = field(default_factory=dict)   # role -> champ id
    enemies: dict = field(default_factory=dict)  # role -> champ id
    bans: list = field(default_factory=list)
    # Your results: {"by_role": {role: {champ: [games, wins]}} (client, last 20),
    #                "season": {champ: [games, wins]} (OP.GG ranked season, all roles)}
    personal: dict | None = None

    def taken(self) -> set:
        return set(self.allies.values()) | set(self.enemies.values()) | set(self.bans)


def clamp(x: float) -> float:
    return max(0.0, min(100.0, x))


def shrunk_wr(play: int, win: int, prior_games: int) -> float:
    """Win rate pulled toward 50% by `prior_games` virtual games.
    Rarely played champions (low pick rate) get pulled hardest."""
    return (win + prior_games * 0.5) / (play + prior_games)


def pct(play: int, win: int) -> str:
    return f"{100 * win / play:.1f}%"


def games(n: int) -> str:
    return f"{n / 1000:.1f}k games" if n >= 1000 else f"{n} games"


def part(score=None, note="no data", reason=None):
    return {"score": None if score is None else round(score, 1), "note": note, "reason": reason}


def meta_part(cid, d: Draft, stats, cfg):
    row = stats.get("meta", {}).get(d.my_role, {}).get(cid)
    if not row or not row["play"]:
        return part()
    c = cfg["meta"]
    s = clamp(50 + (shrunk_wr(row["play"], row["win"], c["prior_games"]) - 0.5) * c["scale"])
    txt = f"{pct(row['play'], row['win'])} win rate, {games(row['play'])}"
    word = "Strong" if s >= 50 else "Weak"
    return part(s, txt, f"{word} this patch ({txt})")


def matchup_part(cid, d: Draft, stats, cfg, names):
    enemy = d.enemies.get(d.my_role)
    if not enemy:
        return part(note="no lane opponent yet")
    det = stats.get("details", {}).get(d.my_role, {}).get(cid)
    pair = det and det["matchups"].get(enemy)
    c = cfg["matchup"]
    if not pair or pair[0] < c["min_games"]:
        return part()
    play, win = pair
    s = clamp(50 + (shrunk_wr(play, win, c["prior_games"]) - 0.5) * c["scale"])
    txt = f"{pct(play, win)} vs {names[enemy]}, {games(play)}"
    word = "Good into" if s >= 50 else "Struggles into"
    return part(s, txt, f"{word} {names[enemy]} ({pct(play, win)} in {games(play)})")


def synergy_part(cid, d: Draft, stats, cfg, names):
    allies = {r: a for r, a in d.allies.items() if r != d.my_role}
    if not allies:
        return part(note="no allies yet")
    det = stats.get("details", {}).get(d.my_role, {}).get(cid)
    c = cfg["synergy"]
    found = []
    for role, ally in allies.items():
        pair = det and det["synergy"].get(role, {}).get(ally)
        if pair and pair[0] >= c["min_games"]:
            found.append((50 + (shrunk_wr(*pair, c["prior_games"]) - 0.5) * c["scale"], ally, pair))
    if not found:
        return part()
    s = clamp(sum(f[0] for f in found) / len(found))
    best = max(found, key=lambda f: abs(f[0] - 50))
    _, ally, (play, win) = best
    word = "Good with" if best[0] >= 50 else "Weak with"
    note = f"{len(found)}/{len(allies)} allies with data"
    return part(s, note, f"{word} {names[ally]} ({pct(play, win)} together)")


def personal_part(cid, d: Draft, cfg, names):
    if d.personal is None:
        return part(note="client not connected")
    # Prefer your ranked season (bigger sample); fall back to recent games in this role.
    season = (d.personal.get("season") or {}).get(cid)
    recent = (d.personal.get("by_role") or {}).get(d.my_role, {}).get(cid)
    if season:
        (play, win), where = season, "ranked games this season"
    elif recent:
        (play, win), where = recent, f"recent {d.my_role} games"
    else:
        return part(note="you haven't played it recently")
    c = cfg["personal"]
    wr_points = (shrunk_wr(play, win, c["prior_games"]) - 0.5) * c["scale"]
    # Experience: games played earn up to `experience_bonus` points (full at `experience_full_games`).
    exp_points = c["experience_bonus"] * min(1.0, play / c["experience_full_games"])
    s = clamp(50 + wr_points + exp_points)
    txt = f"{pct(play, win)} in {play} {where}"
    if play >= c["experience_full_games"]:
        return part(s, txt, f"Your main: {names[cid]} ({txt})")
    word = "You do well on" if s >= 50 else "You struggle on"
    return part(s, txt, f"{word} {names[cid]} ({txt})")


def damage(cid, tags, champions):
    t = tags.get(cid)
    if t and t.get("dmg"):
        return t["dmg"]
    info = champions.get(cid, {}).get("info", {})  # Riot's own 0-10 ratings
    if not info:
        return None
    if abs(info["attack"] - info["magic"]) <= 1:
        return "MIXED"
    return "AP" if info["magic"] > info["attack"] else "AD"


def team_fit_part(cid, d: Draft, cfg, tags, champions):
    c = cfg["team_fit"]
    allies = [a for r, a in d.allies.items() if r != d.my_role]
    if len(allies) < c["min_allies"]:
        return part(note="waiting for ally picks")
    if cid not in tags:
        return part(note="champion not tagged")
    mine = set(tags[cid].get("tags", []))
    my_dmg = damage(cid, tags, champions)
    dmg = [damage(a, tags, champions) for a in allies]
    ap = sum(1 if x == "AP" else 0.5 if x == "MIXED" else 0 for x in dmg)
    ad = sum(1 if x == "AD" else 0.5 if x == "MIXED" else 0 for x in dmg)
    team = [set(tags.get(a, {}).get("tags", [])) for a in allies]

    rules = []  # (points, reason)
    if ap == 0 and my_dmg in ("AP", "MIXED"):
        rules.append((c["fills_damage"], "Your team has no magic damage"))
    if ad == 0 and my_dmg in ("AD", "MIXED"):
        rules.append((c["fills_damage"], "Your team has no physical damage"))
    if ap == 0 and my_dmg == "AD" and len(allies) >= 3:
        rules.append((-c["one_sided_damage"], "Makes your team full AD"))
    if ad == 0 and my_dmg == "AP" and len(allies) >= 3:
        rules.append((-c["one_sided_damage"], "Makes your team full AP"))
    for need in ("frontline", "engage"):
        if need in mine and not any(need in t for t in team):
            rules.append((c[need], f"Your team has no {need}"))
    if "cc" in mine and sum("cc" in t for t in team) < c["cc_wanted"]:
        rules.append((c["cc"], "Adds crowd control"))

    s = clamp(50 + sum(p for p, _ in rules))
    best = max(rules, key=lambda r: abs(r[0]), default=None)
    note = ", ".join(r for _, r in rules) or "no gaps filled"
    return part(s, note, best[1] if best else None)


def rate(cid, d: Draft, stats, cfg, tags, champions) -> dict:
    names = {k: v["name"] for k, v in champions.items()}
    parts = {
        "meta": meta_part(cid, d, stats, cfg),
        "matchup": matchup_part(cid, d, stats, cfg, names),
        "synergy": synergy_part(cid, d, stats, cfg, names),
        "team_fit": team_fit_part(cid, d, cfg, tags, champions),
        "personal": personal_part(cid, d, cfg, names),
    }
    w = cfg["weights"]
    used = {k: p for k, p in parts.items() if p["score"] is not None}
    total_w = sum(w[k] for k in used)
    score = round(sum(w[k] * p["score"] for k, p in used.items()) / total_w) if total_w else None

    # Reasons: the 1-2 parts that move this pick furthest from neutral.
    ranked = sorted(used, key=lambda k: w[k] * abs(used[k]["score"] - 50), reverse=True)
    reasons = [used[k]["reason"] for k in ranked
               if used[k]["reason"] and abs(used[k]["score"] - 50) >= cfg["min_reason_delta"]][:2]
    if not reasons and "meta" in used:
        reasons = [f"About average this patch ({used['meta']['note']})"]
    return {"id": cid, "name": names.get(cid, cid), "score": score, "parts": parts, "reasons": reasons}


def suggest(d: Draft, stats, cfg, tags, champions, favourites: list) -> dict:
    taken = d.taken()
    favs = [rate(c, d, stats, cfg, tags, champions) for c in favourites if c not in taken and c in champions]
    favs.sort(key=lambda r: -1 if r["score"] is None else r["score"], reverse=True)

    m = cfg["meta"]
    pool = [c for c, row in stats.get("meta", {}).get(d.my_role, {}).items()
            if c in champions and c not in taken and c not in favourites
            and row["play"] >= m["min_games"] and row["role_rate"] >= m["min_role_rate"]]
    meta = sorted((rate(c, d, stats, cfg, tags, champions) for c in pool),
                  key=lambda r: r["score"], reverse=True)[: cfg["suggestions"]["meta_count"]]
    # Your pool: champions you actually play. Season champions only count if they are
    # really played in this role (OP.GG role rate), since season stats are all roles.
    per = d.personal or {}
    role_meta = stats.get("meta", {}).get(d.my_role, {})
    games = dict((per.get("by_role") or {}).get(d.my_role, {}))
    for c, rec in (per.get("season") or {}).items():
        if role_meta.get(c, {}).get("role_rate", 0) >= m["min_role_rate"] and rec[0] > games.get(c, [0])[0]:
            games[c] = rec
    played = sorted(games.items(), key=lambda kv: kv[1][0], reverse=True)
    mine = [c for c, (g, _) in played if g >= cfg["personal"]["pool_min_games"]
            and c in champions and c not in taken and c not in favourites][: cfg["suggestions"]["pool_count"]]
    pool_cards = sorted((rate(c, d, stats, cfg, tags, champions) for c in mine),
                        key=lambda r: -1 if r["score"] is None else r["score"], reverse=True)
    meta = [m for m in meta if m["id"] not in mine]
    return {"favourites": favs, "pool": pool_cards, "meta": meta}
