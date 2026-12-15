"""A local index of Riot IDs Lockin has seen, for search-as-you-type.

Riot's and OP.GG's public APIs only find a player by the full Name#TAG; neither offers
"names starting with...". So Lockin remembers every player it sees (your games,
profiles you open, OP.GG lookups) and, once a week in the background, the top 10
players of every champion on EUW, EUNE, NA and KR (OP.GG champion leaderboards).
"""
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from app.config import DATA_DIR

FILE = DATA_DIR / "players_index.json"
SEED_REGIONS = ["EUW", "EUNE", "NA", "KR"]
SEED_EVERY = 7 * 24 * 3600
_lock = threading.Lock()
_rows: dict | None = None  # "name#tag@region" -> row
_meta = {"seeded_at": 0}


def _key(name, tag, region):
    return f"{(name or '').lower()}#{(tag or '').lower()}@{region}"


def _load():
    global _rows
    if _rows is None:
        data = json.loads(FILE.read_text(encoding="utf-8")) if FILE.exists() else {}
        _rows = data.get("rows", {})
        _meta["seeded_at"] = data.get("seeded_at", 0)
    return _rows


def _save():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    FILE.write_text(json.dumps({"seeded_at": _meta["seeded_at"], "rows": _rows}, ensure_ascii=False), encoding="utf-8")


def add(rows: list[dict], save: bool = True) -> None:
    """rows: {name, tag, region, icon?, puuid?, source}"""
    with _lock:
        idx = _load()
        changed = False
        for r in rows:
            if not r.get("name") or not r.get("tag") or not r.get("region"):
                continue
            k = _key(r["name"], r["tag"], r["region"])
            old = idx.get(k, {})
            new = {**old, **{x: r[x] for x in ("name", "tag", "region", "icon", "puuid", "source") if r.get(x)}}
            if new != old:
                idx[k], changed = new, True
        if changed and save:
            _save()


def search(q: str, limit: int = 8) -> list[dict]:
    norm = lambda s: (s or "").lower().replace(" ", "")  # noqa: E731
    name_q, _, tag_q = q.partition("#")
    nq, tq = norm(name_q), norm(tag_q)
    if not nq:
        return []
    with _lock:
        rows = list(_load().values())
    starts = [r for r in rows if norm(r["name"]).startswith(nq) and norm(r["tag"]).startswith(tq)]
    contains = [r for r in rows if len(nq) >= 3 and nq in norm(r["name"]) and r not in starts and norm(r["tag"]).startswith(tq)]
    starts.sort(key=lambda r: (len(r["name"]), r["name"].lower()))
    return (starts + contains)[:limit]


def size() -> int:
    with _lock:
        return len(_load())


def seed_in_background(src, champion_names: list[str]) -> None:
    """Weekly: top 10 players of every champion on a few big regions."""
    with _lock:
        _load()
        if time.time() - _meta["seeded_at"] < SEED_EVERY:
            return

    def one(job):
        region, champ = job
        try:
            lb = src._call("lol_list_champion_leaderboard", {"region": region, "champion": champ,
                           "desired_output_fields": ["leaderboard[].summoner.{game_name,tagline,profile_image_url}"]})
        except Exception:
            return []
        return [{"name": x["summoner"]["game_name"], "tag": x["summoner"]["tagline"], "region": region,
                 "icon": x["summoner"].get("profile_image_url"), "source": "Top player"}
                for x in lb.get("leaderboard") or [] if x.get("summoner")]

    def run():
        jobs = [(r, c) for r in SEED_REGIONS for c in champion_names]
        with ThreadPoolExecutor(6) as ex:
            for rows in ex.map(one, jobs):
                add(rows, save=False)
        with _lock:
            _meta["seeded_at"] = time.time()
            _save()

    threading.Thread(target=run, daemon=True).start()
