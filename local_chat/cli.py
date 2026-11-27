from __future__ import annotations

import argparse

import uvicorn

from .config import load_config


def main_desktop() -> None:
    parser = argparse.ArgumentParser(description="Launch Local Chat tray app (opens in Edge --app window).")
    parser.add_argument("--port", type=int, default=None, help="Localhost port (default from config: 18421)")
    parser.add_argument("--minimized", action="store_true", help="Start in the system tray without opening a window")
    args = parser.parse_args()
    from .desktop import run_desktop
    run_desktop(port=args.port, open_on_start=not args.minimized)


def main_web() -> None:
    parser = argparse.ArgumentParser(description="Run Local Chat in plain web server mode (no tray icon).")
    parser.add_argument("--port", type=int, default=None, help="Localhost port (default from config: 18421)")
    parser.add_argument("--host", type=str, default="127.0.0.1", help="Bind host")
    args = parser.parse_args()
    cfg = load_config()
    port = args.port or int(cfg.get("port") or 18421)
    uvicorn.run("local_chat.server:app", host=args.host, port=port, log_level="info")
