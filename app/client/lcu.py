"""Connection to the local League client (LCU API).

The client writes a `lockfile` with its port and a one-time password while it
runs. We only call it on 127.0.0.1 and only read: champ select, your summoner,
your ranked stats and your match history. Hidden enemy names are never read.
"""
import base64
import os
import subprocess
import time
from pathlib import Path

import httpx

DEFAULT_DIRS = [r"C:\Riot Games\League of Legends", r"D:\Riot Games\League of Legends"]


def _lockfile_from_process() -> Path | None:
    """Find the install folder from the running LeagueClientUx.exe (custom install paths)."""
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "(Get-CimInstance Win32_Process -Filter \"Name='LeagueClientUx.exe'\").ExecutablePath"],
            capture_output=True, text=True, timeout=10,
            creationflags=0x08000000).stdout.strip()  # CREATE_NO_WINDOW: no console flashing every few seconds
    except (OSError, subprocess.TimeoutExpired):
        return None
    return Path(out).parent / "lockfile" if out else None


_last_process_check = 0.0


def find_lockfile() -> Path | None:
    global _last_process_check
    dirs = [os.environ["LEAGUE_DIR"]] if os.environ.get("LEAGUE_DIR") else []
    for d in dirs + DEFAULT_DIRS:
        p = Path(d) / "lockfile"
        if p.exists():
            return p
    if time.time() - _last_process_check < 15:  # the process lookup is slow, don't spam it
        return None
    _last_process_check = time.time()
    p = _lockfile_from_process()
    return p if p and p.exists() else None


class Lcu:
    """Tiny LCU client. Reads freely; writes only for rune/spell import you click. Reconnects by itself."""

    def __init__(self):
        self.http: httpx.Client | None = None
        self.lockfile_data: str | None = None

    def _connect(self) -> bool:
        lock = find_lockfile()
        if not lock:
            self.http = None
            return False
        try:
            data = lock.read_text()
        except OSError:
            return False
        if self.http and data == self.lockfile_data:
            return True
        # lockfile: name:pid:port:password:protocol
        _, _, port, password, proto = data.split(":")
        token = base64.b64encode(f"riot:{password}".encode()).decode()
        # The client uses a self-signed certificate on localhost.
        self.http = httpx.Client(base_url=f"{proto}://127.0.0.1:{port}", verify=False, timeout=5,
                                 headers={"Authorization": f"Basic {token}"})
        self.lockfile_data = data
        return True

    def get(self, path: str):
        """GET a client endpoint. Returns None if the client is closed or the data isn't there."""
        if not self._connect():
            return None
        try:
            r = self.http.get(path)
        except httpx.HTTPError:
            self.http = None
            return None
        return r.json() if r.status_code == 200 else None

    def send(self, method: str, path: str, body=None) -> tuple[int, object]:
        """PUT/POST/PATCH/DELETE. Returns (status, json or None); status 0 if the client is closed."""
        if not self._connect():
            return 0, None
        try:
            r = self.http.request(method, path, json=body)
        except httpx.HTTPError:
            self.http = None
            return 0, None
        try:
            return r.status_code, r.json()
        except ValueError:
            return r.status_code, None

    @property
    def connected(self) -> bool:
        return self.get("/lol-summoner/v1/current-summoner") is not None
