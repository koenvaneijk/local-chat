# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.4.0] - 2026-11-27

### Added
- **New-conversation shortcut:** `Ctrl+Alt+N` (`⌘+Alt+N` on macOS) creates a new conversation from anywhere in the window; the New Chat button shows the shortcut badge.
- **Message-entry focus on open:** clicking the tray icon (or re-launching `local-chat`) focuses the composer instead of leaving focus on whatever element held it.
- **Tray: "Start with Windows"** — right-click the tray icon and toggle **Start with Windows** to launch Local Chat in the tray (no window) at Windows sign-in, mirroring the Gmail tray app. The menu item is checked while the Run-key registration is active; on non-Windows platforms it stays unchecked and enabling it does nothing (failures are logged to `tray.log`). `pythonw.exe -m local_chat.desktop --minimized` is a documented headless launch path, and a background re-launch no longer pops the window of an already-running instance.

## [0.3.1] - 2026-11-27

### Fixed
- **MCP servers (mcp SDK 2.x):** configuring an MCP server failed with
  `AttributeError: tool object has no attribute inputSchema`. The manager now
  reads the tool input schema from `input_schema` (mcp SDK 2.x) or
  `inputSchema` (mcp SDK 1.x), and normalizes pydantic-model schemas to plain
  dicts before handing tools to the OpenAI chat API.
- **MCP tool errors on mcp SDK 2.x:** the `isError` flag was read from the
  removed 1.x attribute, silently suppressing tool errors; it now reads
  `is_error` (2.x) with a fallback to `isError` (1.x).

## [0.3.0] - 2026-11-27

### Fixed
- **Linux/Ubuntu:** don't pass a custom `--user-data-dir` to snap-installed Chromium (e.g. `/snap/bin/chromium`). Snap-confined Chromium cannot write to that path, so it aborted with exit code 21 (`SingletonLock` permission denied) and the chat window never opened. Snap launchers now let Chromium use its snap-managed profile; non-snap browsers keep the dedicated profile as before.

### Changed
- Slimmed the chat chrome:
  - Removed the `Thread: N tok · $0.00` header stats and the bottom-left spend pill (and the now-unused usage-stats modal and its JS)
  - Removed the model selector from the chat — the active model is now only set via Settings (single Default Model field; favorite-models field removed)
  - Removed the per-message `model · in/out tokens · $cost` line
  - Removed the sidebar "Local Chat" title and the "Search history…" trigger text (search trigger is a bare 🔍 with the Ctrl+K badge)
  - Send button is now a send icon; New Chat now uses a pencil icon
  - Dark mode now follows the OS preference automatically — the theme toggle button was removed

## [0.2.0] - 2026-11-27

### Notes
- Initial public release of the desktop tray app and web server mode:
  - Starlette + SQLite FTS5 chat client for OpenAI-compatible endpoints
  - Chromeless Edge/Chrome `--app` window with a dedicated profile, pystray tray icon, single-instance wake/focus behavior
  - Streaming chat with live "Thinking…" indicator, multi-step tool-calling support
  - Local `stdio` MCP server management (per-conversation toggles, inline tool-call inspection)
  - Cost & usage tracking, SQLite FTS5 keyword search popup (Ctrl+K)
  - Cross-platform data storage (XDG data dir on Linux/macOS)
