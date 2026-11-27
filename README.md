# local-chat

A minimal, lean desktop chat client built with **Starlette**, **SQLite FTS5**, **httpx**, and **pystray**—designed for OpenAI-compatible endpoints and local `stdio` MCP servers.

## Features
- **Lean footprint:** No `pywebview`, `pythonnet`, `fastapi`, or `openai` SDK required. Uses Microsoft Edge (or Chrome) `--app` mode with a dedicated profile for a clean, chromeless desktop window, plus a `pystray` system tray icon and Windows window-focus helper.
- **Always available in the tray:** Closing the app window leaves the local server and MCP subprocesses warm in the background. Clicking the tray icon (or launching `local-chat` again) focuses or reopens the window. Quit from the tray menu to cleanly shut down all MCP subprocesses.
- **OpenAI-compatible endpoints:** Configure any base URL + API key, fetch `/v1/models`, pin favorite models, and set a default model. Direct `httpx` SSE streaming with a live **"Thinking…"** indicator while waiting for the first token or tool follow-up.
- **Local `stdio` MCP support:** Configure your own MCP servers in Settings. Toggle them per conversation, inspect collapsible tool calls inline, and auto-reconnect on transient errors.
- **Cost & usage tracking:** Sums streaming token usage across multi-step tool-calling turns, shows a small cost line under each assistant message, and tracks overall spend by model (7d / 30d / All time).
- **Keyword search popup (`Ctrl+K`):** Fast SQLite FTS5 search with substring fallback across conversation titles and message bodies, highlighted snippets, keyboard navigation, and direct jump-to-message highlighting.
- **New conversation shortcut (`Ctrl+Alt+N`):** Create a new conversation from anywhere in the window (no need to click the button — the button shows the shortcut badge).
- **Message entry focus:** Opening the app from the tray icon (or re-launching `local-chat`) focuses the message entry field, so you can type immediately.

## Supported MCP servers

Local Chat talks to any `stdio` MCP server (added via ⚙ **Settings** → **MCP Servers** → **+ Add Server**). Companion servers from the same space:

- [Gmail Local Search](https://github.com/koenvaneijk/gmail-local-mcp) — read-only Gmail → SQLite FTS5 index and MCP server (`search_mail`, `get_mail`, `open_mail_in_gmail`, `index_status`).
- [Local Docs Search](https://github.com/koenvaneijk/local-docs-mcp) — multi-folder document full-text search, PDF OCR, and MCP tools (`search_documents`, `read_document`, `open_document`, `index_status`).
- [Outlook Classic Search](https://github.com/koenvaneijk/outlook-classic-mcp) — local Outlook Classic mailbox indexer with a read-only MCP server (`search_mail`, `get_mail`, `open_mail_in_outlook`, `index_status`, `list_mail_folders`).

## Installation

### From GitHub (recommended)

Requires **`git`** on your `PATH` (pip clones the repo via `git+https`) and Python 3.11+. Install into a virtual environment if you can:

```bash
pip install "git+https://github.com/koenvaneijk/local-chat.git"
```

On Windows:

```powershell
py -3.13 -m pip install "git+https://github.com/koenvaneijk/local-chat.git"
```

This installs the package plus two console commands: `local-chat` (desktop tray app) and `local-chat-web` (plain browser/server mode).

To pin to a specific branch:

```bash
pip install "git+https://github.com/koenvaneijk/local-chat.git@master"
```

> There are no tagged releases yet — pin to a branch (or a commit, e.g. `.git@e180bc1`) until releases ship.

### From source (editable)

```powershell
cd C:\path\to\local-chat
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e .
```

## Running

After any install method, the `local-chat` and `local-chat-web` commands are on your `PATH` (or under your venv's `Scripts`/`bin` directory).

### Desktop tray app (no console window)

```powershell
# after installing into a venv with an active interpreter:
.\.venv\Scripts\pythonw.exe -m local_chat.desktop
```
Or from a terminal:
```powershell
local-chat
# or: .\.venv\Scripts\local-chat.exe
```
Start silently in the tray without opening a window immediately:
```powershell
local-chat --minimized
```

Right-click the tray icon to open the app or toggle **Start with Windows** — Local Chat then launches silently in the tray (no window) at sign-in. The item is checked while the registration is active (per-user `Run` key); on non-Windows platforms it stays unchecked and enabling it does nothing (errors are logged to `tray.log`).

### Browser / server mode (no tray icon)
```powershell
local-chat-web
# then open http://127.0.0.1:18421
```

## Configuration & Data
Stored in `%LOCALAPPDATA%\local-chat` on Windows (override with `LOCAL_CHAT_HOME`; on Linux/macOS it falls back to `$XDG_DATA_HOME/local-chat` or `~/.local/share/local-chat`):
- `config.json` — API endpoint, key, cached models, MCP server definitions, and pricing table.
- `chat.sqlite` — Conversations, messages, FTS5 search index, and usage log.
- `browser_profile/` — Dedicated Edge/Chrome `--app` profile so Local Chat stays separate from your regular browser.
- `tray.log` — Optional tray diagnostics (e.g. startup-registration failures).

## Development & Tests

```powershell
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
.\.venv\Scripts\pytest.exe
```
