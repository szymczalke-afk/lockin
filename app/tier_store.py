"""Tier list for one rank bracket (Challenger, Master+, Emerald+, ...).

OP.GG's lane meta list has no rank filter, but its champion analysis does, and one call
returns every position of a champion. So a bracket = one call per champion (~170),
fetched in the background and cached for 12 hours.
"""
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

from app.config import CACHE_DIR
from app.sources.opgg import OpggSource, api_name

TIERS = ["aram", "all", "iron", "bronze", "silver", "gold", "gold_plus", "platinum_plus", "emerald_plus",
         "diamond_plus", "master_plus", "master", "grandmaster", "challenger"]
TTL = 12 * 3600
POS = {"ARAM": "aram", "TOP": "top", "JUNGLE": "jungle", "MID": "mid", "ADC": "adc", "BOTTOM": "adc", "SUPPORT": "support", "UTILITY": "support"}
progress: dict = {}  # tier -> {running, done, total, error}


def _file(tier):
    return CACHE_DIR / f"tier_{tier}.json"


def load(tier: str) -> dict | None:
    f = _file(tier)
    if not f.exists():
        return None
    d = json.loads(f.read_text(encoding="utf-8"))
    return d if time.time() - d.get("ts", 0) < TTL else None


def start(tier: str, champions: dict) -> None:
    if progress.get(tier, {}).get("running"):
        return
    progress[tier] = {"running": True, "done": 0, "total": len(champions), "error": None}

    def one(item):
        cid, c = item
        try:
            aram = tier == "aram"
            a = OpggSource()._call("lol_get_champion_analysis", {"game_mode": "aram" if aram else "ranked", "champion": api_name(c["name"]), "position": "mid",
                                   **({} if aram else {"tier": tier}),
                                   "desired_output_fields": ["data.summary.average_stats.{win_rate,pick_rate,play,tier,rank,kda,ban_rate}",
                                                             "data.summary.positions[].name",
                                                             "data.summary.positions[].stats.{win_rate,pick_rate,ban_rate,play,role_rate,kda}",
                                                             "data.summary.positions[].stats.tier_data.{tier,rank,rank_prev_patch}"]})
            summary = (a.get("data") or {}).get("summary") or {}
            positions = summary.get("positions") or []
            if aram:  # no lanes in ARAM: one row per champion
                av = summary.get("average_stats") or {}
                positions = [{"name": "ARAM", "stats": {**av, "role_rate": 1, "tier_data": {"tier": av.get("tier"), "rank": av.get("rank")}}}] if av.get("play") else []
        except Exception:
            positions = []
        finally:
            progress[tier]["done"] += 1
        out = []
        for p in positions:
            role, st = POS.get(str(p.get("name", "")).upper()), p.get("stats") or {}
            if role and st.get("play"):
                td = st.get("tier_data") or {}
                out.append((role, cid, {"play": st["play"], "win": round(st.get("win_rate", 0) * st["play"]),
                                        "win_rate": st.get("win_rate"), "pick_rate": st.get("pick_rate"), "ban_rate": st.get("ban_rate"),
                                        "role_rate": st.get("role_rate"), "kda": st.get("kda"),
                                        "tier": td.get("tier"), "rank": td.get("rank"), "rank_prev_patch": td.get("rank_prev_patch")}))
        return out

    def run():
        try:
            meta = {}
            with ThreadPoolExecutor(8) as ex:
                for rows in ex.map(one, list(champions.items())):
                    for role, cid, row in rows:
                        meta.setdefault(role, {})[cid] = row
            if not meta:
                raise RuntimeError("OP.GG returned no data")
            CACHE_DIR.mkdir(parents=True, exist_ok=True)
            _file(tier).write_text(json.dumps({"ts": time.time(), "tier": tier,
                                               "fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "meta": meta}), encoding="utf-8")
        except Exception as e:
            progress[tier]["error"] = str(e)
        finally:
            progress[tier]["running"] = False

    threading.Thread(target=run, daemon=True).start()
