"""Windows startup registration for the Local Chat tray toggle.

Mirrors the gmail-local-mcp tray app: on Windows, writes a per-user Run-key
entry so Local Chat launches in the background (silent tray, no window) at
sign-in. On other platforms the registration helpers fail loudly and
is_startup() reports False, so the tray menu item stays consistent.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
VALUE_NAME = "LocalChat"


def startup_command() -> str:
    """Command written to the Run key: launch Local Chat headless in the tray."""
    exe = Path(sys.executable)
    if os.name == "nt" and exe.name.lower() == "python.exe" and (exe.parent / "pythonw.exe").exists():
        exe = exe.parent / "pythonw.exe"
    # --minimized keeps boot from popping a window; the app starts tray-only.
    return f'"{exe}" -m local_chat.desktop --minimized'


def is_startup() -> bool:
    if os.name != "nt":
        return False
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            value, _ = winreg.QueryValueEx(key, VALUE_NAME)
            return value == startup_command()
    except OSError:
        return False


def set_startup(value: bool) -> None:
    if os.name != "nt":
        raise RuntimeError("Windows startup registration is only supported on Windows")
    import winreg

    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
        if value:
            winreg.SetValueEx(key, VALUE_NAME, 0, winreg.REG_SZ, startup_command())
        else:
            try:
                winreg.DeleteValue(key, VALUE_NAME)
            except FileNotFoundError:
                pass
