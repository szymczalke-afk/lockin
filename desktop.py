"""Lockin as a Windows program: the local server runs in the background, the app opens
in its own window (WebView2). X closes it completely; with "Start with Windows" it waits in the tray.

Run from source:  .venv\\Scripts\\python desktop.py      Build the .exe:  build_exe.bat
"""
import ctypes
import os
import ctypes.wintypes
import socket
import sys
import threading
import time
from pathlib import Path

import pystray
import uvicorn
import webview
from PIL import Image, ImageDraw, ImageFont

APP = "Lockin"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
state = {"quitting": False, "window": None, "tray": None, "visible": True, "lol_was_open": False, "port": 8765}
popups = {}  # "draft" / "loading" -> pywebview window
shown = set()  # pop-ups on screen now
SETTINGS = Path.home() / "AppData" / "Local" / APP / "desktop.json"


def desk_setting(key, default=None):
    import json
    try:
        return json.loads(SETTINGS.read_text(encoding="utf-8")).get(key, default)
    except (OSError, ValueError):
        return default


def set_desk_setting(key, value):
    import json
    try:
        data = json.loads(SETTINGS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    data[key] = value
    SETTINGS.parent.mkdir(parents=True, exist_ok=True)
    SETTINGS.write_text(json.dumps(data), encoding="utf-8")


# ---------- icon ----------
def make_icon(size: int = 256) -> Image.Image:
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((0, 0, size - 1, size - 1), radius=size // 5, fill=(242, 165, 65, 255))
    try:
        font = ImageFont.truetype("segoeuib.ttf", int(size * 0.68))
    except OSError:
        font = ImageFont.load_default()
    d.text((size / 2, size / 2), "L", font=font, fill=(26, 26, 26, 255), anchor="mm")
    return img


# ---------- single instance ----------
def already_running() -> bool:
    ctypes.windll.kernel32.CreateMutexW(None, False, "Local\\LockinDesktop")
    return ctypes.windll.kernel32.GetLastError() == 183  # ERROR_ALREADY_EXISTS


# ---------- server ----------
def free_port(preferred: int = 8765) -> int:
    for port in (preferred, 0):
        with socket.socket() as s:
            try:
                s.bind(("127.0.0.1", port))
                return s.getsockname()[1]
            except OSError:
                continue
    raise RuntimeError("no free port")


def start_server(port: int) -> uvicorn.Server:
    from app.main import app
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    threading.Thread(target=server.run, daemon=True).start()
    for _ in range(200):
        if server.started:
            return server
        time.sleep(0.05)
    raise RuntimeError("Lockin server didn't start")


# ---------- start with Windows ----------
def exe_command() -> str | None:
    return f'"{sys.executable}" --minimized' if getattr(sys, "frozen", False) else None  # only the built .exe


def autostart_enabled(_=None) -> bool:
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            winreg.QueryValueEx(k, APP)
            return True
    except OSError:
        return False


def toggle_autostart(icon, _item):
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
        if autostart_enabled():
            winreg.DeleteValue(k, APP)
        elif exe_command():
            winreg.SetValueEx(k, APP, 0, winreg.REG_SZ, exe_command())
    icon.update_menu()


# ---------- window / tray ----------
def show(*_):
    w = state["window"]
    if w:
        w.show()
        w.restore()
        state["visible"] = True


def quit_app(*_):
    """Close every window and end the process: nothing may keep running in the background."""
    if state["quitting"]:
        return
    state["quitting"] = True
    threading.Timer(3, lambda: os._exit(0)).start()  # hidden pop-ups or a stuck thread must never keep Lockin alive
    if state["tray"]:
        state["tray"].stop()
    for w in [*popups.values(), state["window"]]:
        try:
            w and w.destroy()
        except Exception:
            pass


def on_closing():
    """The X button closes Lockin completely."""
    threading.Thread(target=quit_app, daemon=True).start()
    return True


# ---------- pop-ups: champ select and loading screen ----------
class Bridge:
    """Called from the pop-up pages (window.pywebview.api)."""

    def hide_popup(self, mode):
        hide_popup(str(mode))

    def open_main(self, view="", champ=""):
        show()
        view = "".join(ch for ch in str(view) if ch.isalpha())
        champ = "".join(ch for ch in str(champ) if ch.isalnum())
        if view and state["window"]:
            state["window"].evaluate_js(
                f"(() => {{ if ('{champ}' && champs['{champ}']) bChamp = '{champ}';"
                f" document.querySelector('nav [data-view=\"{view}\"]')?.click(); }})()")


def _rect(hwnd):
    """Window rectangle in logical pixels (what pywebview uses)."""
    r = ctypes.wintypes.RECT()
    ctypes.windll.user32.GetWindowRect(hwnd, ctypes.byref(r))
    scale = (ctypes.windll.user32.GetDpiForWindow(hwnd) or 96) / 96
    return [int(v / scale) for v in (r.left, r.top, r.right, r.bottom)], scale


def _work_area(hwnd):
    """The work area of the monitor a window is on, in logical pixels."""
    class MONITORINFO(ctypes.Structure):
        _fields_ = [("cbSize", ctypes.c_ulong), ("rcMonitor", ctypes.wintypes.RECT),
                    ("rcWork", ctypes.wintypes.RECT), ("dwFlags", ctypes.c_ulong)]
    u = ctypes.windll.user32
    mon = u.MonitorFromWindow(hwnd, 2) if hwnd else u.MonitorFromPoint(ctypes.wintypes.POINT(0, 0), 1)  # its monitor, else the main one
    mi = MONITORINFO(cbSize=ctypes.sizeof(MONITORINFO))
    u.GetMonitorInfoW(mon, ctypes.byref(mi))
    scale = ((u.GetDpiForWindow(hwnd) if hwnd else u.GetDpiForSystem()) or 96) / 96
    w = mi.rcWork
    return [int(v / scale) for v in (w.left, w.top, w.right, w.bottom)]


def draft_place():
    """Docked to the right of the League client, like Blitz; else at the right edge of the screen."""
    width = 520
    hwnd = ctypes.windll.user32.FindWindowW("RCLIENT", None)
    if hwnd:
        (l, t, r, b), _ = _rect(hwnd)
        wl, wt, wr, wb = _work_area(hwnd)
        height = max(600, min(b - t, wb - wt))
        x = r + 6 if r + 6 + width <= wr else max(wl, l - width - 6)
        return x, max(wt, t), width, height
    wl, wt, wr, wb = _work_area(None)
    return wr - width - 12, wt + 40, width, min(860, wb - wt - 80)


def loading_place():
    """Centered on the screen the game (or the client) is on."""
    hwnd = (ctypes.windll.user32.FindWindowW("RiotWindowClass", None)
            or ctypes.windll.user32.FindWindowW("RCLIENT", None))
    wl, wt, wr, wb = _work_area(hwnd)
    width, height = min(900, wr - wl - 40), min(860, wb - wt - 40)
    return wl + (wr - wl - width) // 2, wt + (wb - wt - height) // 2, width, height


def ingame_place():
    """Small, at the right edge of the screen the game is on (shows over borderless/windowed games, not exclusive fullscreen)."""
    hwnd = ctypes.windll.user32.FindWindowW("RiotWindowClass", None)
    wl, wt, wr, wb = _work_area(hwnd or None)
    width, height = 340, min(440, wb - wt - 200)
    return wr - width - 10, wt + 150, width, height


def show_popup(mode):
    x, y, w, h = {"draft": draft_place, "loading": loading_place, "ingame": ingame_place}[mode]()
    win = popups.get(mode)
    if win is None:
        popups[mode] = webview.create_window(
            f"{APP} · {({'draft': 'Champ select', 'loading': 'Loading screen', 'ingame': 'In game'})[mode]}",
            f"http://127.0.0.1:{state['port']}/popup.html?mode={mode}", js_api=Bridge(),
            x=x, y=y, width=w, height=h, frameless=True, easy_drag=False, on_top=True,
            background_color="#0B0E14", focus=False)
        popups[mode].events.closed += lambda: (popups.pop(mode, None), shown.discard(mode))  # Alt+F4
    else:
        win.move(x, y)
        win.resize(w, h)
        win.show()
    shown.add(mode)


def hide_popup(mode):
    shown.discard(mode)
    if popups.get(mode):
        popups[mode].hide()


def game_loaded() -> bool:
    """The in-game API answers with a running clock once the loading screen is over."""
    import httpx
    try:
        r = httpx.get("https://127.0.0.1:2999/liveclientdata/gamestats", verify=False, timeout=0.6)  # local game, self-signed
        return r.status_code == 200 and (r.json().get("gameTime") or 0) > 2
    except Exception:
        return False


def toggle_popups(icon, _item):
    set_desk_setting("popups", not desk_setting("popups", True))
    icon.update_menu()


def watch_league():
    """Brings Lockin to the front when the League client opens, and runs the pop-ups:
    champ select -> the draft window next to the client; loading screen -> all 10 players."""
    from app.main import lcu
    last = None
    while not state["quitting"]:
        try:
            phase = lcu.get("/lol-gameflow/v1/gameflow-phase")
        except Exception:
            phase = None
        open_now = phase is not None
        if open_now and not state["lol_was_open"] and not state["visible"]:
            show()
        state["lol_was_open"] = open_now
        try:
            on = desk_setting("popups", True)
            if phase != last:  # each pop-up opens once per champ select / game; X hides it until the next one
                if phase == "ChampSelect" and on:
                    show_popup("draft")
                elif last == "ChampSelect":
                    hide_popup("draft")
                if phase in ("GameStart", "InProgress") and last not in ("GameStart", "InProgress") and on and not game_loaded():
                    show_popup("loading")
                if phase not in ("GameStart", "InProgress"):
                    hide_popup("loading")
                    hide_popup("ingame")
                    state["ingame_done"] = False
            elif phase in ("GameStart", "InProgress") and ("loading" in shown or not state.get("ingame_done")) and game_loaded():
                hide_popup("loading")  # loading screen is over: the build window takes its place, once per game
                if on and not state.get("ingame_done"):
                    show_popup("ingame")
                state["ingame_done"] = True
        except Exception:
            pass  # a pop-up failing must never stop the watcher
        last = phase
        time.sleep(1)


def uninstall():
    """Settings > Apps > Lockin > Uninstall runs `Lockin.exe --uninstall`."""
    import os
    import shutil
    import subprocess
    import winreg
    box = ctypes.windll.user32.MessageBoxW
    if box(None, "Uninstall Lockin from this PC?", APP, 0x4 | 0x20) != 6:  # Yes
        return
    keep = box(None, "Keep your Lockin settings, saved players and accounts\n(in case you install it again)?", APP, 0x4 | 0x20) == 6
    me = os.getpid()
    subprocess.run(["taskkill", "/F", "/FI", "IMAGENAME eq Lockin.exe", "/FI", f"PID ne {me}"], capture_output=True, creationflags=0x08000000)
    for key, name in ((RUN_KEY, APP), (r"Software\Microsoft\Windows\CurrentVersion\Uninstall", APP)):
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key, 0, winreg.KEY_ALL_ACCESS) as k:
                (winreg.DeleteValue if key == RUN_KEY else winreg.DeleteKey)(k, name)
        except OSError:
            pass
    def shell_folder(csidl):  # Desktop may live in OneDrive, so ask Windows where it is
        buf = ctypes.create_unicode_buffer(260)
        ctypes.windll.shell32.SHGetFolderPathW(None, csidl, None, 0, buf)
        return Path(buf.value)
    for f in (shell_folder(0x10) / "Lockin.lnk", shell_folder(0x02) / "Lockin.lnk"):
        f.unlink(missing_ok=True)
    home = Path(os.environ.get("LOCALAPPDATA", "")) / APP
    if not keep:
        shutil.rmtree(home, ignore_errors=True)
    # the program folder can only go once this process has exited
    install_dir = Path(sys.executable).parent
    subprocess.Popen(f'cmd /c timeout /t 2 /nobreak >nul & rmdir /s /q "{install_dir}"', creationflags=0x08000000, close_fds=True, cwd=os.environ.get("TEMP", "C:\\"))
    box(None, "Lockin was uninstalled.", APP, 0x40)


def main():
    if "--uninstall" in sys.argv:
        return uninstall() if getattr(sys, "frozen", False) else None
    k32 = ctypes.windll.kernel32
    if already_running() and "--popup-test" not in sys.argv:
        # Lockin is in the tray: ask that copy to open its window, then leave
        ev = k32.OpenEventW(0x0002, False, "Local\\LockinShow")  # EVENT_MODIFY_STATE
        if ev:
            k32.SetEvent(ev)
        else:
            ctypes.windll.user32.MessageBoxW(None, "Lockin is already running — look for its icon in the tray.", APP, 0x40)
        return
    show_event = k32.CreateEventW(None, False, False, "Local\\LockinShow")

    def wait_for_show():  # a second start (desktop icon, Start menu) brings this window back
        while not state["quitting"]:
            if k32.WaitForSingleObject(show_event, 1000) == 0:
                show()
    threading.Thread(target=wait_for_show, daemon=True).start()
    port = free_port()
    state["port"] = port
    start_server(port)
    minimized = "--minimized" in sys.argv

    tray = pystray.Icon(APP, make_icon(64), APP, menu=pystray.Menu(
        pystray.MenuItem("Open Lockin", show, default=True),
        pystray.MenuItem("Start with Windows", toggle_autostart, checked=autostart_enabled, enabled=lambda _: bool(exe_command())),
        pystray.MenuItem("Champ select & loading pop-ups", toggle_popups, checked=lambda _: desk_setting("popups", True)),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Quit", quit_app)))
    state["tray"] = tray
    tray.run_detached()

    w = webview.create_window(APP, f"http://127.0.0.1:{port}/", width=1440, height=900, min_size=(1100, 700),
                              background_color="#12151B", hidden=minimized)
    state["window"], state["visible"] = w, not minimized
    w.events.closing += on_closing
    threading.Thread(target=watch_league, daemon=True).start()
    if "--popup-test" in sys.argv:  # opens both pop-ups without a game, to check how they look
        threading.Timer(4, lambda: (show_popup("draft"), show_popup("loading"), show_popup("ingame"))).start()
    webview.start(private_mode=False, storage_path=str(Path.home() / "AppData" / "Local" / APP / "webview"))
    os._exit(0)  # all windows are gone: end the server, tray and watcher threads too


if __name__ == "__main__":
    try:
        main()
    except Exception:  # never close silently: say why and keep the details
        import traceback
        err = traceback.format_exc()
        f = Path(os.environ.get("LOCALAPPDATA", ".")) / APP / "error.log"
        try:
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(err, encoding="utf-8")
        except OSError:
            pass
        hint = ("\n\nThis PC may need Microsoft WebView2: https://go.microsoft.com/fwlink/p/?LinkId=2124703"
                if "WebView2" in err or "webview" in err.lower() else "")
        ctypes.windll.user32.MessageBoxW(None, f"Lockin couldn't start:\n{err.strip().splitlines()[-1]}{hint}\n\nDetails: {f}", APP, 0x10)
