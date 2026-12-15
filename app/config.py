"""Paths and editable config files."""
import json
import os
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONFIG_DIR = ROOT / "config"
DATA_DIR = ROOT / "data"
STATIC_DIR = ROOT / "static"

if getattr(sys, "frozen", False):
    # Lockin.exe: files shipped inside the program are read-only, so your settings and
    # cache live in %LOCALAPPDATA%\Lockin. First start copies the shipped defaults there.
    BUNDLE = Path(sys._MEIPASS)
    HOME = Path(os.environ.get("LOCKIN_HOME") or Path(os.environ.get("LOCALAPPDATA", Path.home())) / "Lockin")
    OLD = HOME.parent / "Pickwise"  # the app's former name: carry your settings over once
    if not os.environ.get("LOCKIN_HOME") and not HOME.exists() and OLD.is_dir():
        shutil.copytree(OLD, HOME, ignore=shutil.ignore_patterns("cache"))
    ROOT, STATIC_DIR, CONFIG_DIR, DATA_DIR = HOME, BUNDLE / "static", HOME / "config", HOME / "data"
    for src, dst in ((BUNDLE / "config", CONFIG_DIR), (BUNDLE / "seed_data", DATA_DIR)):
        if src.exists():
            for f in src.rglob("*"):
                t = dst / f.relative_to(src)
                if f.is_file() and not t.exists():  # never overwrite what you changed
                    t.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(f, t)

CACHE_DIR = DATA_DIR / "cache"
CACHE_DIR.mkdir(parents=True, exist_ok=True)

# Load .env (KEY=VALUE lines) without extra dependencies. Real env vars win.
if (ROOT / ".env").exists():
    for line in (ROOT / ".env").read_text(encoding="utf-8").splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip())

ROLES = ["top", "jungle", "mid", "adc", "support"]


def load_json(name: str) -> dict:
    return json.loads((CONFIG_DIR / name).read_text(encoding="utf-8"))


def weights() -> dict:
    """Re-read on every call so edits to config/weights.json apply without restart."""
    return load_json("weights.json")


def champion_tags() -> dict:
    tags = load_json("champion_tags.json")
    tags.pop("_help", None)
    return tags
