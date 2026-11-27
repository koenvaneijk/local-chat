from __future__ import annotations

import logging
import os
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path
from typing import Any

import pystray
import uvicorn
from PIL import Image, ImageDraw

from .config import get_browser_profile_dir, get_data_dir, load_config
from .startup import is_startup, set_startup
from .server import app, set_show_window_callback

LOG = logging.getLogger("local-chat-tray")


def _make_tray_icon() -> Image.Image:
    """Generate a crisp minimal chat-bubble icon for the system tray."""
    size = 64
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    draw.rounded_rectangle([4, 6, 60, 52], radius=14, fill=(37, 99, 235, 255))
    draw.polygon([(18, 50), (30, 50), (14, 60)], fill=(37, 99, 235, 255))
    for cx in (20, 32, 44):
        draw.ellipse([cx - 4, 25, cx + 4, 33], fill=(255, 255, 255, 255))
    return img


def _try_wake_existing(port: int, open_window: bool) -> bool:
    """Wake the already-running instance. When open_window is False (boot /
    background launch) only probe health so the existing window is not popped."""
    try:
        if open_window:
            req = urllib.request.Request(f"http://127.0.0.1:{port}/api/show", method="POST")
        else:
            req = urllib.request.Request(f"http://127.0.0.1:{port}/api/health")
        with urllib.request.urlopen(req, timeout=0.4) as resp:
            return resp.status == 200
    except Exception:
        return False


def _wait_for_server(port: int, timeout: float = 10.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=0.3) as resp:
                if resp.status == 200:
                    return True
        except Exception:
            time.sleep(0.1)
    return False


def _focus_existing_window_windows(title_substring: str = "Local Chat") -> bool:
    """Find an open Local Chat app window on Windows and bring it to the foreground."""
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        SW_RESTORE = 9
        matched: list[int] = []

        @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        def enum_cb(hwnd: int, _lparam: int) -> bool:
            if not user32.IsWindowVisible(hwnd):
                return True
            length = user32.GetWindowTextLengthW(hwnd)
            if length <= 0:
                return True
            buf = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buf, length + 1)
            if title_substring.lower() in buf.value.lower():
                matched.append(hwnd)
                return False
            return True

        user32.EnumWindows(enum_cb, 0)
        if not matched:
            return False

        hwnd = matched[0]
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, SW_RESTORE)
        user32.SetForegroundWindow(hwnd)
        return True
    except Exception:
        return False


def _find_chromium_binary() -> str | None:
    """Locate Microsoft Edge (preferred on Windows) or Google Chrome."""
    candidates: list[str] = []
    if sys.platform == "win32":
        pf = os.environ.get("PROGRAMFILES", r"C:\Program Files")
        pf86 = os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)")
        local = os.environ.get("LOCALAPPDATA", "")
        candidates.extend(
            [
                str(Path(pf86) / "Microsoft" / "Edge" / "Application" / "msedge.exe"),
                str(Path(pf) / "Microsoft" / "Edge" / "Application" / "msedge.exe"),
                str(Path(pf) / "Google" / "Chrome" / "Application" / "chrome.exe"),
                str(Path(pf86) / "Google" / "Chrome" / "Application" / "chrome.exe"),
                str(Path(local) / "Google" / "Chrome" / "Application" / "chrome.exe"),
            ]
        )
    for name in ("msedge", "microsoft-edge", "google-chrome", "chromium", "chromium-browser"):
        found = shutil.which(name)
        if found:
            candidates.append(found)

    for path in candidates:
        if path and Path(path).exists():
            return path
    return None


def _is_snap_chromium(path: str | None) -> bool:
    """True for snap-injected launchers (e.g. /snap/bin/chromium).

    Snap-confined Chromium cannot write to a custom --user-data-dir outside its
    sandbox, so forcing one makes the browser abort with exit code 21.
    """
    return bool(path) and "/snap/" in path


def _open_app_window(port: int) -> None:
    """Focus an existing Local Chat window, or launch a chromeless Edge/Chrome --app window."""
    if _focus_existing_window_windows("Local Chat"):
        return

    url = f"http://127.0.0.1:{port}"
    browser = _find_chromium_binary()
    if browser:
        cmd = [browser, f"--app={url}"]
        # Snap-confined Chromium can't write to our profile dir (no SingletonLock),
        # so let it use the profile managed by the snap instead.
        if not _is_snap_chromium(browser):
            cmd.append(f"--user-data-dir={get_browser_profile_dir()}")
        cmd.extend(
            [
                "--window-size=1120,760",
                "--no-first-run",
                "--no-default-browser-check",
            ]
        )
        creationflags = 0
        if sys.platform == "win32":
            creationflags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
        subprocess.Popen(
            cmd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=creationflags,
        )
    else:
        webbrowser.open(url)


def run_desktop(port: int | None = None, open_on_start: bool = True) -> None:
    cfg = load_config()
    listen_port = int(port or cfg.get("port") or 18421)

    logging.basicConfig(
        filename=str(get_data_dir() / "tray.log"),
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )

    # Single-instance behavior: wake/focus existing tray instance if already running
    if _try_wake_existing(listen_port, open_on_start):
        return

    uvi_config = uvicorn.Config(
        app,
        host="127.0.0.1",
        port=listen_port,
        log_level="warning",
    )
    uvi_server = uvicorn.Server(uvi_config)

    server_thread = threading.Thread(target=uvi_server.run, daemon=True, name="local-chat-uvicorn")
    server_thread.start()
    _wait_for_server(listen_port)

    tray_ref: dict[str, Any] = {"tray": None}

    def open_window(*_args: Any) -> None:
        _open_app_window(listen_port)

    def toggle_start(icon, item):
        try:
            set_startup(not is_startup())
        except Exception:
            LOG.exception("Windows startup registration failed")
        icon.update_menu()

    def quit_app(*_args: Any) -> None:
        tray = tray_ref.get("tray")
        if tray is not None:
            try:
                tray.stop()
            except Exception:
                pass
        uvi_server.should_exit = True

    set_show_window_callback(open_window)

    tray_menu = pystray.Menu(
        pystray.MenuItem("Open Local Chat", open_window, default=True),
        pystray.MenuItem("Start with Windows", toggle_start, checked=lambda i: is_startup()),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Quit", quit_app),
    )
    tray_icon = pystray.Icon("local-chat", _make_tray_icon(), "Local Chat", tray_menu)
    tray_ref["tray"] = tray_icon

    if open_on_start:
        threading.Timer(0.15, open_window).start()

    try:
        # Run pystray on the main thread (most reliable on Windows)
        tray_icon.run()
    finally:
        set_show_window_callback(None)
        uvi_server.should_exit = True
        server_thread.join(timeout=3.0)


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Launch Local Chat tray app (opens in Edge --app window).")
    parser.add_argument("--port", type=int, default=None, help="Localhost port (default from config: 18421)")
    parser.add_argument("--minimized", action="store_true", help="Start in the system tray without opening a window")
    args = parser.parse_args()
    run_desktop(port=args.port, open_on_start=not args.minimized)
