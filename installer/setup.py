"""LockinSetup.exe: one-click installer. Installs Lockin for the current Windows user
(no admin needed) into %LOCALAPPDATA%\\Programs\\Lockin, adds Desktop + Start menu
shortcuts and an entry in Settings > Apps so it can be uninstalled like any program."""
import os
import subprocess
import sys
import threading
import tkinter as tk
import winreg
import zipfile
from pathlib import Path
from tkinter import ttk

APP, VERSION, PUBLISHER = "Lockin", "1.1.1", "Lockin"
DEST = Path(os.environ["LOCALAPPDATA"]) / "Programs" / APP
EXE = DEST / "Lockin.exe"
UNINSTALL_KEY = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\Lockin"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
PAYLOAD = Path(getattr(sys, "_MEIPASS", Path(__file__).parent)) / "payload.zip"
BG, PANEL, TEXT, MUTED, ACCENT = "#12151b", "#1a1f27", "#e6e8ec", "#8b93a3", "#f2a541"
NO_WINDOW = 0x08000000
LOG = Path(os.environ.get("TEMP", ".")) / "LockinSetup.log"
WEBVIEW2 = "https://go.microsoft.com/fwlink/p/?LinkId=2124703"  # Microsoft's WebView2 Runtime installer


def log(msg: str):
    """Every step goes to %TEMP%\\LockinSetup.log, so a failed install on another PC can be explained."""
    try:
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(f"{msg}\n")
    except OSError:
        pass


def has_webview2() -> bool:
    """Lockin's window needs Microsoft Edge WebView2 (built into Windows 11, missing on some Windows 10 PCs)."""
    key = r"Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"
    for root, path in ((winreg.HKEY_LOCAL_MACHINE, "SOFTWARE\\WOW6432Node\\" + key), (winreg.HKEY_LOCAL_MACHINE, "SOFTWARE\\" + key),
                       (winreg.HKEY_CURRENT_USER, "Software\\" + key)):
        try:
            with winreg.OpenKey(root, path) as k:
                if (winreg.QueryValueEx(k, "pv")[0] or "0.0.0.0") != "0.0.0.0":
                    return True
        except OSError:
            pass
    return False


def shortcut(path: Path):
    """A missing shortcut must not fail the install (PowerShell can be blocked on some PCs)."""
    try:
        _shortcut(path)
    except Exception as e:
        log(f"shortcut {path} failed: {e!r}")


def _shortcut(path: Path):
    ps = (f"$s=(New-Object -ComObject WScript.Shell).CreateShortcut('{path}');$s.TargetPath='{EXE}';"
          f"$s.WorkingDirectory='{DEST}';$s.IconLocation='{EXE},0';$s.Description='Lockin - League of Legends companion';$s.Save()")
    subprocess.run(["powershell", "-NoProfile", "-Command", ps], check=True, creationflags=NO_WINDOW)


def folder(kind: str) -> Path:
    import ctypes.wintypes
    ids = {"desktop": 0x10, "programs": 0x02}
    buf = ctypes.create_unicode_buffer(260)
    ctypes.windll.shell32.SHGetFolderPathW(None, ids[kind], None, 0, buf)
    return Path(buf.value)


def remove_old_pickwise():
    """Lockin used to be called Pickwise: remove that install (its settings move over on first start)."""
    import shutil
    subprocess.run(["taskkill", "/IM", "Pickwise.exe", "/F"], capture_output=True, creationflags=NO_WINDOW)
    for key, value in ((RUN_KEY, "Pickwise"),):
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key, 0, winreg.KEY_SET_VALUE) as k:
                winreg.DeleteValue(k, value)
        except OSError:
            pass
    try:
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, UNINSTALL_KEY.replace("Lockin", "Pickwise"))
    except OSError:
        pass
    for f in (folder("desktop") / "Pickwise.lnk", folder("programs") / "Pickwise.lnk"):
        f.unlink(missing_ok=True)
    shutil.rmtree(DEST.parent / "Pickwise", ignore_errors=True)


def install(desktop: bool, autostart: bool, progress):
    import platform
    log(f"--- Lockin {VERSION} install, Windows {platform.version()}, {platform.machine()}, to {DEST}")
    try:
        remove_old_pickwise()
    except Exception as e:
        log(f"removing old Pickwise failed: {e!r}")
    subprocess.run(["taskkill", "/IM", "Lockin.exe", "/F"], capture_output=True, creationflags=NO_WINDOW)  # update a running copy
    import shutil
    import time
    with zipfile.ZipFile(PAYLOAD) as z:
        names = z.namelist()
        if DEST.exists():
            # a closing Lockin can hold its files for a moment; a stuck one forever. Move the old copy
            # aside (renaming works even while files are open), so the new one always gets a clean folder.
            old = DEST.with_name(f"Lockin.old-{int(time.time())}")
            for _ in range(20):
                try:
                    DEST.rename(old)
                    break
                except OSError:
                    time.sleep(0.5)
            else:
                log("couldn't move the old copy aside; installing over it")
            shutil.rmtree(old, ignore_errors=True)
        for stale in DEST.parent.glob("Lockin.old-*"):
            shutil.rmtree(stale, ignore_errors=True)
        DEST.mkdir(parents=True, exist_ok=True)
        for i, n in enumerate(names):
            for attempt in range(10):
                try:
                    z.extract(n, DEST)
                    break
                except PermissionError:
                    if attempt == 9:
                        raise
                    time.sleep(0.5)
            if i % 25 == 0:
                progress(0.9 * i / len(names))
    shortcut(folder("programs") / "Lockin.lnk")
    if desktop:
        shortcut(folder("desktop") / "Lockin.lnk")
    size_kb = sum(f.stat().st_size for f in DEST.rglob("*") if f.is_file()) // 1024
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, UNINSTALL_KEY) as k:
        for name, val in {"DisplayName": APP, "DisplayVersion": VERSION, "Publisher": PUBLISHER,
                          "DisplayIcon": f"{EXE},0", "InstallLocation": str(DEST),
                          "UninstallString": f'"{EXE}" --uninstall'}.items():
            winreg.SetValueEx(k, name, 0, winreg.REG_SZ, val)
        for name, val in {"NoModify": 1, "NoRepair": 1, "EstimatedSize": size_kb}.items():
            winreg.SetValueEx(k, name, 0, winreg.REG_DWORD, val)
    if autostart:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
            winreg.SetValueEx(k, APP, 0, winreg.REG_SZ, f'"{EXE}" --minimized')
    log("installed OK")
    progress(1.0)


def main():
    root = tk.Tk()
    root.title("Lockin Setup")
    root.configure(bg=BG)
    root.resizable(False, False)
    w, h = 460, 330
    root.geometry(f"{w}x{h}+{(root.winfo_screenwidth() - w) // 2}+{(root.winfo_screenheight() - h) // 2}")
    try:
        root.iconbitmap(str(Path(getattr(sys, "_MEIPASS", ".")) / "lockin.ico"))
    except tk.TclError:
        pass
    style = ttk.Style(root)
    style.theme_use("clam")
    style.configure("P.Horizontal.TProgressbar", troughcolor=PANEL, background=ACCENT, bordercolor=PANEL, lightcolor=ACCENT, darkcolor=ACCENT)

    top = tk.Frame(root, bg=BG)
    top.pack(fill="x", padx=28, pady=(26, 6))
    tk.Label(top, text="L", bg=ACCENT, fg="#1a1a1a", font=("Segoe UI", 22, "bold"), width=2).pack(side="left")
    t = tk.Frame(top, bg=BG)
    t.pack(side="left", padx=14)
    tk.Label(t, text="Lockin", bg=BG, fg=TEXT, font=("Segoe UI", 18, "bold")).pack(anchor="w")
    tk.Label(t, text=f"League of Legends companion · v{VERSION}", bg=BG, fg=MUTED, font=("Segoe UI", 9)).pack(anchor="w")

    body = tk.Frame(root, bg=BG)
    body.pack(fill="both", expand=True, padx=28)
    msg = tk.Label(body, text="Installs for your Windows account. No admin rights needed.", bg=BG, fg=MUTED, font=("Segoe UI", 9), justify="left")
    msg.pack(anchor="w", pady=(8, 10))
    desk, auto = tk.BooleanVar(value=True), tk.BooleanVar(value=False)
    for var, label in ((desk, "Create a Desktop shortcut"), (auto, "Start Lockin with Windows")):
        tk.Checkbutton(body, text=label, variable=var, bg=BG, fg=TEXT, selectcolor=PANEL, activebackground=BG,
                       activeforeground=TEXT, font=("Segoe UI", 10), bd=0, highlightthickness=0).pack(anchor="w", pady=2)
    bar = ttk.Progressbar(body, style="P.Horizontal.TProgressbar", maximum=1.0, length=404)
    bar.pack(pady=(16, 0))

    btns = tk.Frame(root, bg=BG)
    btns.pack(fill="x", padx=28, pady=20)
    go = tk.Button(btns, text="Install", bg=ACCENT, fg="#1a1a1a", activebackground="#ffc068", font=("Segoe UI", 11, "bold"),
                   relief="flat", padx=22, pady=6, cursor="hand2")
    go.pack(side="right")
    cancel = tk.Button(btns, text="Cancel", bg=PANEL, fg=TEXT, activebackground="#2a313d", activeforeground=TEXT,
                       font=("Segoe UI", 10), relief="flat", padx=16, pady=6, command=root.destroy)
    cancel.pack(side="right", padx=8)

    def done(err=None):
        if err:
            msg.config(text=f"Install failed: {err}", fg="#ff6b6b")
            go.config(state="normal")
            return
        msg.config(text="Lockin is installed. Find it on your Desktop and in the Start menu.", fg="#3ecf8e")
        if not has_webview2():  # without it Lockin can't open its window
            msg.config(text="Lockin is installed, but this PC needs Microsoft WebView2 first.\nClick Get WebView2, install it, then launch Lockin.", fg="#f2c94c")
            cancel.config(text="Close")
            import webbrowser
            go.config(text="Get WebView2", state="normal", command=lambda: webbrowser.open(WEBVIEW2))
            return
        cancel.config(text="Close")
        go.config(text="Launch Lockin", state="normal", command=lambda: (subprocess.Popen([str(EXE)], cwd=str(DEST)), root.destroy()))

    def run():
        try:
            install(desk.get(), auto.get(), lambda v: root.after(0, bar.config, {"value": v}))
            root.after(0, done)
        except Exception as e:  # show it instead of a silent failure
            import traceback
            log(traceback.format_exc())
            root.after(0, done, f"{e} (details: {LOG})")

    def start():
        go.config(state="disabled", text="Installing…")
        threading.Thread(target=run, daemon=True).start()

    go.config(command=start)
    root.mainloop()


def update():
    """--update (started by Lockin's updater): same install, keep the user's choices, reopen Lockin."""
    from tkinter import messagebox
    root = tk.Tk()
    root.title("Lockin")
    root.configure(bg=BG)
    root.overrideredirect(True)
    w, h = 320, 90
    root.geometry(f"{w}x{h}+{(root.winfo_screenwidth() - w) // 2}+{(root.winfo_screenheight() - h) // 2}")
    tk.Label(root, text=f"Updating Lockin to v{VERSION}…", bg=BG, fg=TEXT, font=("Segoe UI", 11, "bold")).pack(pady=(18, 8))
    bar = ttk.Progressbar(root, maximum=1.0, length=270)
    bar.pack()

    def run():
        try:
            install((folder("desktop") / "Lockin.lnk").exists(), False, lambda v: root.after(0, bar.config, {"value": v}))
            subprocess.Popen([str(EXE)], cwd=str(DEST))
            root.after(0, root.destroy)
        except Exception as e:
            import traceback
            log("update failed:\n" + traceback.format_exc())
            msg = f"Update failed: {e}\n\nDetails: {LOG}"
            root.after(0, lambda: (messagebox.showerror("Lockin", msg), root.destroy()))
    threading.Thread(target=run, daemon=True).start()
    root.mainloop()


if __name__ == "__main__":
    update() if "--update" in sys.argv else main()
