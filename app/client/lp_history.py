"""Your LP over time, recorded by Lockin from the client.

Neither the client nor OP.GG gives past LP for your account, so we store a
point whenever your rank, LP or game count changes. The graph starts the day
you first run Lockin; nothing before that is filled in.
"""
import json
import time

from app.config import DATA_DIR

TIERS = ["Iron", "Bronze", "Silver", "Gold", "Platinum", "Emerald", "Diamond", "Master", "Grandmaster", "Challenger"]
DIVISIONS = {"IV": 0, "III": 1, "II": 2, "I": 3}
APEX = {"Master", "Grandmaster", "Challenger"}  # no divisions; LP keeps counting from Master


def ladder_value(tier: str, division: str | None, lp: int) -> int:
    """One number for the graph: Iron IV 0 LP = 0, each division = 100, Master 0 LP = 2800."""
    if tier in APEX:
        return TIERS.index("Master") * 400 + lp
    return TIERS.index(tier) * 400 + DIVISIONS.get(division or "IV", 0) * 100 + lp


def _path(puuid: str):
    return DATA_DIR / f"lp_history_{puuid[:12]}.json"


def load(puuid: str) -> dict:
    p = _path(puuid)
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {"solo": [], "flex": []}


def record(puuid: str, ranked: dict, now: float | None = None) -> dict:
    """Add a point per queue when something changed. `ranked` = {"solo": {...}|None, "flex": ...}."""
    hist = load(puuid)
    changed = False
    for q in ("solo", "flex"):
        r = ranked.get(q)
        if not r:
            continue
        point = {"t": int(now or time.time()), "tier": r["tier"], "division": r["division"], "lp": r["lp"],
                 "wins": r["wins"], "losses": r["losses"],
                 "value": ladder_value(r["tier"], r["division"], r["lp"])}
        last = hist[q][-1] if hist[q] else None
        same = last and all(last[k] == point[k] for k in ("tier", "division", "lp", "wins", "losses"))
        if not same:
            hist[q].append(point)
            changed = True
    if changed:
        _path(puuid).write_text(json.dumps(hist), encoding="utf-8")
    return hist


def graph(recorded: dict, opgg_points: list, ranked_now: dict, now: float | None = None) -> dict:
    """Points for the graph per queue, oldest first: OP.GG's dated season points
    (season end, season peak, peak this season) + LP recorded by Lockin + today."""
    from datetime import datetime
    out = {}
    for q in ("solo", "flex"):
        pts = []
        for x in opgg_points:
            if x["queue"] == q:
                t = datetime.fromisoformat(x["time"]).timestamp()
                pts.append({"t": int(t), "kind": x["kind"], "tier": x["tier"], "division": x["division"],
                            "lp": x["lp"], "value": ladder_value(x["tier"], x["division"], x["lp"])})
        for r in recorded.get(q, []):
            pts.append({"t": r["t"], "kind": "recorded", "tier": r["tier"], "division": r["division"],
                        "lp": r["lp"], "value": r["value"]})
        cur = ranked_now.get(q)
        mine = recorded.get(q, [])
        if cur and mine and all(mine[-1][k] == cur[k] for k in ("tier", "division", "lp")):
            pts[-1]["kind"] = "now"  # today's recorded point is the current rank
        elif cur:
            pts.append({"t": int(now or time.time()), "kind": "now", "tier": cur["tier"], "division": cur["division"],
                        "lp": cur["lp"], "value": ladder_value(cur["tier"], cur["division"], cur["lp"])})
        out[q] = sorted(pts, key=lambda x: x["t"])
    return out
