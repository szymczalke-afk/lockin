"""Local cache of patch stats, keyed by Data Dragon champion id.

Cache shape (data/cache/stats.json):
  source, patch, fetched_at,
  meta:    {role: {champ_id: {play, win, pick_rate, role_rate}}}
  details: {role: {champ_id: {matchups: {opp_id: [play, win]},
                              synergy:  {ally_role: {ally_id: [play, win]}}}}}
"""
import json
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

from app import config
from app.sources import ddragon
from app.sources.opgg import OpggSource

CACHE = config.CACHE_DIR / "stats.json"

_lock = threading.Lock()
_stats: dict | None = None
progress = {"running": False, "done": 0, "total": 0, "error": None, "role": None}


def load() -> dict:
    global _stats
    if _stats is None:
        _stats = json.loads(CACHE.read_text(encoding="utf-8")) if CACHE.exists() else {}
    return _stats


def _ids_by_name(champions: dict) -> dict:
    return {ddragon.norm(c["name"]): cid for cid, c in champions.items()} | \
           {ddragon.norm(cid): cid for cid in champions}


def _remap(rows: dict, ids: dict) -> dict:
    """OP.GG display names -> Data Dragon ids. Unknown names are dropped."""
    return {ids[ddragon.norm(n)]: v for n, v in rows.items() if ddragon.norm(n) in ids}


def detail_candidates(meta_role: dict, favourites: list, meta_cfg: dict) -> list:
    """Favourites plus every champion that can show up as a meta suggestion."""
    pool = [c for c, row in meta_role.items()
            if row["play"] >= meta_cfg["min_games"] and row["role_rate"] >= meta_cfg["min_role_rate"]]
    return list(dict.fromkeys(favourites + pool))


def _save(new: dict) -> None:
    global _stats
    with _lock:
        CACHE.write_text(json.dumps(new), encoding="utf-8")
        _stats = new


def refresh(role: str, favourites, source=None) -> None:
    """Fetch meta for all roles, then matchups/synergy for every role, `role` first.
    Saved after each role, so the first one is usable while the rest download. Runs in a thread.
    favourites: {role: [ids]} (or a list = favourites for `role`)."""
    source = source or OpggSource()
    favs = favourites if isinstance(favourites, dict) else {role: list(favourites or [])}
    progress.update(running=True, done=0, total=1, error=None, role=None)
    try:
        dd = ddragon.load(refresh=True)
        champs = dd["champions"]
        ids = _ids_by_name(champs)
        meta = {r: _remap(rows, ids) for r, rows in source.fetch_meta().items()}
        progress["done"] = 1

        meta_cfg = config.weights()["meta"]
        order = [role] + [r for r in config.ROLES if r != role and r in meta]
        cands = {r: [c for c in detail_candidates(meta.get(r, {}), favs.get(r, []), meta_cfg) if c in champs]
                 for r in order}
        progress["total"] = 1 + sum(len(v) for v in cands.values())

        def one(cid, r):
            try:
                d = source.fetch_details(champs[cid]["name"], r)
            except Exception:  # no data for this champion in this role, or one failed call: skip it
                d = None
            progress["done"] += 1
            return cid, d

        old = load()
        details, patch = {}, None
        for r in order:
            progress["role"] = r
            got = {}
            with ThreadPoolExecutor(max_workers=4) as pool:  # be gentle with OP.GG
                for cid, d in pool.map(lambda c: one(c, r), cands[r]):
                    if d is None:
                        continue
                    patch = patch or d["patch"]
                    got[cid] = {
                        "matchups": _remap(d["matchups"], ids),
                        "synergy": {ar: _remap(rows, ids) for ar, rows in d["synergy"].items()},
                    }
            details[r] = got
            # roles not downloaded yet keep their old data if it's from the same patch
            kept = old.get("details", {}) if old.get("patch") == (patch or old.get("patch")) else {}
            _save({
                "source": source.name,
                "patch": patch or old.get("patch"),
                "ddragon_version": dd["version"],
                "fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "meta": meta,
                "details": kept | details,
            })
    except Exception as e:  # shown in the UI
        progress["error"] = f"{type(e).__name__}: {e}"
    finally:
        progress["running"] = False
        progress["role"] = None


def start_refresh(role: str, favourites) -> bool:
    if progress["running"]:
        return False
    progress.update(running=True, done=0, total=1, error=None)  # set before the thread starts, so the UI sees it
    threading.Thread(target=refresh, args=(role, favourites), daemon=True).start()
    return True
