"""Builds dist/Lockin/Lockin.exe (one folder, no Python needed on the PC).
Your current settings, accounts and saved players are copied in as the starting data."""
import json
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
BUILD = ROOT / "build"
SEED = BUILD / "seed_data"

sys.path.insert(0, str(ROOT))
from desktop import make_icon  # noqa: E402

BUILD.mkdir(exist_ok=True)
make_icon(256).save(BUILD / "lockin.ico", sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
shutil.rmtree(SEED, ignore_errors=True)
# Only public data ships. Accounts, sessions, settings and LP history in data/ are private to this PC.
SEED.mkdir(parents=True)
# fresh installs start with defaults: no saved streamers
# the installer shows and registers the version from app/version.py
import re
from app.version import VERSION
_setup = ROOT / "installer" / "setup.py"
_setup.write_text(re.sub(r'(APP, VERSION, PUBLISHER = "Lockin", )"[\d.]+"', rf'\1"{VERSION}"', _setup.read_text(encoding="utf-8")), encoding="utf-8")

CONF = BUILD / "config_clean"
shutil.rmtree(CONF, ignore_errors=True)
shutil.copytree(ROOT / "config", CONF)
kp = json.loads((CONF / "known_players.json").read_text(encoding="utf-8"))
kp["players"] = []
(CONF / "known_players.json").write_text(json.dumps(kp, indent=2), encoding="utf-8")
if (ROOT / "data" / "players_index.json").exists():
    shutil.copy2(ROOT / "data" / "players_index.json", SEED / "players_index.json")

sep = ";"
subprocess.run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--windowed", "--name", "Lockin",
                "--icon", str(BUILD / "lockin.ico"),
                "--add-data", f"{ROOT / 'static'}{sep}static",
                "--add-data", f"{CONF}{sep}config",
                "--add-data", f"{SEED}{sep}seed_data",
                "--collect-submodules", "app", "--collect-submodules", "uvicorn",
                "--distpath", str(ROOT / "dist"), "--workpath", str(BUILD / "work"), "--specpath", str(BUILD),
                str(ROOT / "desktop.py")], check=True)
print("\nDone:", ROOT / "dist" / "Lockin" / "Lockin.exe")

# ---- one-click installer: LockinSetup.exe carries the program as a zip ----
payload = BUILD / "payload.zip"
payload.unlink(missing_ok=True)
shutil.make_archive(str(payload.with_suffix("")), "zip", ROOT / "dist" / "Lockin")
subprocess.run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--onefile", "--windowed", "--name", "LockinSetup",
                "--icon", str(BUILD / "lockin.ico"),
                "--add-data", f"{payload}{sep}.", "--add-data", f"{BUILD / 'lockin.ico'}{sep}.",
                "--distpath", str(ROOT / "dist"), "--workpath", str(BUILD / "work_setup"), "--specpath", str(BUILD),
                str(ROOT / "installer" / "setup.py")], check=True)
site = ROOT / "site"
(site / "img").mkdir(parents=True, exist_ok=True)
shutil.copy2(ROOT / "dist" / "LockinSetup.exe", site / "LockinSetup.exe")
make_icon(128).save(site / "img" / "icon.png")
print("Installer:", site / "LockinSetup.exe", f"{(site / 'LockinSetup.exe').stat().st_size / 2**20:.0f} MB")
