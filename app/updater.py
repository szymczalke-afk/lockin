"""Updates from the GitHub Releases that publish.ps1 makes: checks the latest release,
downloads its LockinSetup.exe and runs it with --update (it replaces the program and starts it again)."""
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx

from app.version import REPO, VERSION

_cache: dict = {}


def _ver(tag: str) -> tuple:
    try:
        return tuple(int(x) for x in tag.lstrip("vV").split("."))
    except ValueError:
        return (0,)


def check(force: bool = False) -> dict:
    out = {"current": VERSION, "available": False, "can_install": bool(getattr(sys, "frozen", False))}
    if not REPO:
        return out | {"note": "Updates are switched on when Lockin is published (publish.ps1)."}
    if not force and _cache.get("at", 0) > time.time() - 30 * 60:
        return out | _cache["res"]
    try:
        r = httpx.get(f"https://api.github.com/repos/{REPO}/releases/latest", timeout=10,
                      headers={"Accept": "application/vnd.github+json", "User-Agent": "Lockin-updater"})
        r.raise_for_status()
        rel = r.json()
    except Exception as e:
        return out | {"error": f"Couldn't check for updates: {e}"}
    asset = next((a for a in rel.get("assets") or [] if a.get("name") == "LockinSetup.exe"), None)
    res = {"latest": rel.get("tag_name", "").lstrip("vV"), "notes": (rel.get("body") or "")[:600],
           "url": asset and asset.get("browser_download_url"), "size": asset and asset.get("size")}
    res["available"] = bool(res["url"]) and _ver(res["latest"]) > _ver(VERSION)
    _cache.update(at=time.time(), res=res)
    return out | res


def install() -> dict:
    """Download the new installer and start it; it closes this Lockin, updates and reopens it."""
    info = check()
    if not info.get("available"):
        return {"ok": False, "error": "No update available."}
    if not info["can_install"]:
        return {"ok": False, "error": "Running from source: pull the code instead."}
    url = info["url"]
    # only Lockin's own release on GitHub, over https
    if not url.startswith(f"https://github.com/{REPO}/releases/download/"):
        return {"ok": False, "error": "Unexpected download address."}
    dest = Path(tempfile.gettempdir()) / f"LockinSetup-{info['latest']}.exe"
    try:
        with httpx.stream("GET", url, follow_redirects=True, timeout=120) as r:
            r.raise_for_status()
            with open(dest, "wb") as f:
                for chunk in r.iter_bytes(1 << 16):
                    f.write(chunk)
    except Exception as e:
        dest.unlink(missing_ok=True)
        return {"ok": False, "error": f"Download failed: {e}"}
    if info.get("size") and dest.stat().st_size != info["size"]:
        dest.unlink(missing_ok=True)
        return {"ok": False, "error": "Download incomplete, try again."}
    subprocess.Popen([str(dest), "--update"], close_fds=True,
                     creationflags=0x00000008 | 0x00000200)  # DETACHED_PROCESS | NEW_PROCESS_GROUP
    return {"ok": True, "version": info["latest"]}
