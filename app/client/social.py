"""Your accounts (every account seen logged in on this PC) and player search."""
import json
from urllib.parse import quote

from app.auth import current_user
from app.config import DATA_DIR

ACCOUNTS = DATA_DIR / "accounts.json"  # every account seen on this PC (guest view)


def _user_file(user: str):
    return DATA_DIR / "users" / user / "accounts.json"


def _read(f) -> list[dict]:
    return json.loads(f.read_text(encoding="utf-8")) if f.exists() else []


def _put(f, row: dict) -> None:
    rows = [row] + [a for a in _read(f) if a["puuid"] != row["puuid"]]
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(rows, indent=2), encoding="utf-8")


def accounts() -> list[dict]:
    """Logged in to Lockin: the League accounts used while logged in to it. Guest: all on this PC."""
    u = current_user.get()
    return _read(_user_file(u) if u else ACCOUNTS)


def device_accounts() -> list[dict]:
    return _read(ACCOUNTS)


def link(user: str, puuid: str | None) -> None:
    """Adds the League account now in the client to a Lockin user's list."""
    row = next((a for a in device_accounts() if a["puuid"] == puuid), None)
    if row and not any(a["puuid"] == puuid for a in _read(_user_file(user))):
        _put(_user_file(user), row)


def remember(summ: dict) -> None:
    """Called whenever the client is logged in: keeps a list of your accounts."""
    if not summ.get("puuid"):
        return
    row = {"puuid": summ["puuid"], "name": summ.get("gameName"), "tag": summ.get("tagLine"),
           "icon": summ.get("profileIconId"), "level": summ.get("summonerLevel")}
    _put(ACCOUNTS, row)
    if (u := current_user.get()) and _user_file(u).exists():
        _put(_user_file(u), row)  # keeps name/icon fresh


def search(lcu, q: str, recent_players: list[dict], limit: int = 8) -> list[dict]:
    """Suggestions while typing: your accounts, friends, people from your recent games.
    'Name#TAG' also looks the exact Riot ID up in the client (your region)."""
    q = q.strip()
    if not q:
        return []
    name_q, _, tag_q = q.partition("#")
    key = lambda s: (s or "").lower().replace(" ", "")  # noqa: E731
    out, seen = [], set()

    def add(puuid, name, tag, icon, source):
        if puuid and puuid not in seen:
            seen.add(puuid)
            out.append({"puuid": puuid, "name": name, "tag": tag, "icon": icon, "source": source})

    if tag_q:
        hit = lcu.get(f"/lol-summoner/v1/alias/lookup?gameName={quote(name_q)}&tagLine={quote(tag_q)}")
        if hit and hit.get("puuid"):
            s = lcu.get(f"/lol-summoner/v2/summoners/puuid/{hit['puuid']}") or {}
            add(hit["puuid"], hit["alias"]["gameName"], hit["alias"]["tagLine"], s.get("profileIconId"), "Riot ID")
    friends = [{"puuid": f.get("puuid"), "name": f.get("gameName"), "tag": f.get("gameTag"), "icon": f.get("icon")}
               for f in (lcu.get("/lol-chat/v1/friends") or [])]
    for source, rows in (("Your account", accounts()), ("Friend", friends), ("Recent game", recent_players)):
        for r in rows:
            if key(r.get("name")).startswith(key(name_q)) or (len(name_q) >= 3 and key(name_q) in key(r.get("name"))):
                if not tag_q or key(r.get("tag")).startswith(key(tag_q)):
                    add(r.get("puuid"), r.get("name"), r.get("tag"), r.get("icon"), source)
    from app.client import players_index
    for r in players_index.search(q, limit * 2):
        if r.get("puuid") and r["puuid"] in seen:
            continue
        k = f"{r['name']}#{r['tag']}@{r['region']}".lower()
        if k in seen:
            continue
        seen.add(k)
        out.append({"puuid": r.get("puuid"), "name": r["name"], "tag": r["tag"], "icon": r.get("icon"),
                    "region": r["region"], "source": r.get("source") or "Seen before"})
    return out[:limit]
