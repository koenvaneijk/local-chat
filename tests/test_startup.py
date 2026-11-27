"""Tests for the Windows startup-registration helpers.

The registration itself (winreg Run key) is Windows-only; these tests pin the
platform-independent behavior: the command format and the non-Windows fallback.
"""

from __future__ import annotations

import os
import sys

import pytest

from local_chat import startup


def test_startup_command_launches_desktop_module_minimized() -> None:
    command = startup.startup_command()
    assert "-m local_chat.desktop" in command
    assert "--minimized" in command


@pytest.mark.skipif(os.name == "nt", reason="Linux-specific assertion")
def test_startup_command_targets_current_interpreter_off_windows() -> None:
    assert startup.startup_command() == f'"{sys.executable}" -m local_chat.desktop --minimized'


def test_startup_command_quotes_interpreter_path() -> None:
    command = startup.startup_command()
    assert command.startswith('"') and command.count('"') >= 2


@pytest.mark.skipif(os.name == "nt", reason="non-Windows branch")
def test_is_startup_false_off_windows() -> None:
    assert startup.is_startup() is False


@pytest.mark.skipif(os.name == "nt", reason="non-Windows branch")
def test_set_startup_raises_off_windows() -> None:
    with pytest.raises(RuntimeError):
        startup.set_startup(True)
    with pytest.raises(RuntimeError):
        startup.set_startup(False)


def test_run_key_identity() -> None:
    assert startup.VALUE_NAME == "LocalChat"
    assert startup.RUN_KEY.endswith(r"Software\Microsoft\Windows\CurrentVersion\Run")
