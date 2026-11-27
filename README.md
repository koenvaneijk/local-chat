# local-chat

A minimal, lean desktop chat client built with **Starlette**, **SQLite FTS5**, **httpx**, and **pystray**—designed for OpenAI-compatible endpoints and local `stdio` MCP servers.

## Features
- **Lean footprint:** No `pywebview`, `pythonnet`, `fastapi`, or `openai` SDK required. Uses Microsoft Edge (or Chrome) `--app` mode with a dedicated profile for a clean, chromeless desktop window, plus a `pystray` system tray icon and Windows window-focus helper.
- **Always available in the tray:** Closing the app window leaves the local server and MCP subprocesses warm in the background. Clicking the tray icon (or launching `local-chat` again) focuses or reopens the window. Quit from the tray menu to cleanly shut down all MCP subprocesses.
- **OpenAI-compatible endpoints:** Configure any base URL + API key, fetch `/v1/models`, pin favorite models, and set a default model. Direct `httpx` SSE streaming with a live **"Thinking…"** indicator while waiting for the first token or tool follow-up.
- **Local `stdio` MCP support:** Configure your own MCP servers in Settings. Toggle them per conversation, inspect collapsible tool calls inline, and auto-reconnect on transient errors.
- **Cost & usage tracking:** Sums streaming token usage across multi-step tool-calling turns, shows a small cost line under each assistant message, and tracks overall spend by model (7d / 30d / All time).
- **Keyword search popup (`Ctrl+K`):** Fast SQLite FTS5 search with substring fallback across conversation titles and message bodies, highlighted snippets, keyboard navigation, and direct jump-to-message highlighting.

## Installation (Windows)

```powershell
cd C:\path\to\local-chat
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e .
```

## Running

### Desktop tray app (no console window)
```powershell
.\.venv\Scripts\pythonw.exe -m local_chat.desktop
```
Or from a terminal:
```powershell
.\.venv\Scripts\local-chat.exe
```
Start silently in the tray without opening a window immediately:
```powershell
.\.venv\Scripts\local-chat.exe --minimized
```

### Browser / server mode (no tray icon)
```powershell
.\.venv\Scripts\local-chat-web.exe
```
Then open `http://127.0.0.1:18421`.

## Configuration & Data
Stored in `%LOCALAPPDATA%\local-chat` (override with `LOCAL_CHAT_HOME`):
- `config.json` — API endpoint, key, cached models, MCP server definitions, and pricing table.
- `chat.sqlite` — Conversations, messages, FTS5 search index, and usage log.
- `browser_profile/` — Dedicated Edge/Chrome `--app` profile so Local Chat stays separate from your regular browser.

## Development & Tests

```powershell
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
.\.venv\Scripts\pytest.exe
```
