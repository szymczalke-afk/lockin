"""Who you played with before, from your own match history: the last game with each player,
kept on this PC (data/played_with.json) so it remembers more than the client's last 20 games."""
import json

from app import config

_mem: dict | None = None


def _file():
    return config.DATA_DIR / "played_with.json"


def _load() -> dict:
    global _mem
    if _mem is None:
        try:
            _mem = json.loads(_file().read_text(encoding="utf-8"))
        except (OSError, ValueError):
            _mem = {}
    return _mem


def record(games: list[dict], my_puuid: str | None) -> None:
    """games: parsed matches (history.get). Keeps the newest game per player."""
    if not my_puuid or not games:
        return
    mem, changed = _load(), False
    for g in games:
        me = next((p for p in g.get("players") or [] if p.get("puuid") == my_puuid), None)
        if not me or g.get("remake"):
            continue
        for p in g["players"]:
            pid = p.get("puuid")
            if not pid or pid == my_puuid or pid.startswith("00000000"):
                continue
            old = mem.get(pid)
            if old and old["time"] >= g["created"]:
                continue
            mem[pid] = {"time": g["created"], "champ": p.get("champion"), "with": p.get("team") == me.get("team"),
                        "win": bool(me.get("win")), "queue": g.get("queue")}
            changed = True
    if changed:
        f = _file()
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps(mem), encoding="utf-8")


def last_game(puuid: str | None) -> dict | None:
    return _load().get(puuid) if puuid else None
