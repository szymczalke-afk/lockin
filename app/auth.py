"""Local Lockin accounts: register / log in so each person on this PC keeps their own
settings (favourites, saved players, banner, Flash key...). Nothing leaves this PC.
Passwords are stored only as salted scrypt hashes in data/users.json."""
import contextvars
import hashlib
import hmac
import json
import re
import secrets
import threading
import time

from app.config import DATA_DIR

USERS = DATA_DIR / "users.json"
SESSIONS = DATA_DIR / "sessions.json"
COOKIE = "lockin_session"
SESSION_DAYS = 30
NAME_RE = re.compile(r"^[A-Za-z0-9_.-]{3,20}$")
current_user: contextvars.ContextVar[str | None] = contextvars.ContextVar("current_user", default=None)
_lock = threading.Lock()
_fails: dict[str, list[float]] = {}


def _read(f) -> dict:
    return json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}


def _write(f, data: dict) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(data, indent=2), encoding="utf-8")


def _hash(password: str, salt: bytes) -> str:
    return hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1).hex()


def register(username: str, password: str) -> None:
    if not NAME_RE.match(username or ""):
        raise ValueError("Username: 3–20 letters, digits, _ . or -")
    if len(password or "") < 8:
        raise ValueError("Password: at least 8 characters")
    with _lock:
        users = _read(USERS)
        if username.lower() in {u.lower() for u in users}:
            raise ValueError("That username is taken")
        salt = secrets.token_bytes(16)
        users[username] = {"salt": salt.hex(), "hash": _hash(password, salt), "created": int(time.time())}
        _write(USERS, users)


def check(username: str, password: str) -> str:
    """Returns the stored username (right case) or raises ValueError."""
    key = (username or "").lower()
    recent = [t for t in _fails.get(key, []) if time.time() - t < 60]
    if len(recent) >= 5:
        raise ValueError("Too many wrong passwords. Wait a minute.")
    users = _read(USERS)
    name = next((u for u in users if u.lower() == key), None)
    ok = name and hmac.compare_digest(_hash(password or "", bytes.fromhex(users[name]["salt"])), users[name]["hash"])
    if not ok:
        _fails[key] = recent + [time.time()]
        raise ValueError("Wrong username or password")
    _fails.pop(key, None)
    return name


def new_session(username: str) -> str:
    token = secrets.token_urlsafe(32)
    with _lock:
        s = {k: v for k, v in _read(SESSIONS).items() if v["exp"] > time.time()}
        s[hashlib.sha256(token.encode()).hexdigest()] = {"user": username, "exp": time.time() + SESSION_DAYS * 86400}
        _write(SESSIONS, s)
    return token


def user_for(token: str | None) -> str | None:
    if not token:
        return None
    s = _read(SESSIONS).get(hashlib.sha256(token.encode()).hexdigest())
    return s["user"] if s and s["exp"] > time.time() and s["user"] in _read(USERS) else None


def end_session(token: str | None) -> None:
    if not token:
        return
    with _lock:
        s = _read(SESSIONS)
        s.pop(hashlib.sha256(token.encode()).hexdigest(), None)
        _write(SESSIONS, s)


class AuthMiddleware:
    """Sets current_user from the session cookie for the whole request."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        cookies = {}
        for k, v in scope.get("headers") or []:
            if k == b"cookie":
                for part in v.decode("latin-1").split(";"):
                    n, _, val = part.strip().partition("=")
                    cookies[n] = val
        tok = current_user.set(user_for(cookies.get(COOKIE)))
        try:
            await self.app(scope, receive, send)
        finally:
            current_user.reset(tok)
