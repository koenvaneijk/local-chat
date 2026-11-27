from __future__ import annotations

import asyncio
import json
import os
import re
from contextlib import AsyncExitStack
from dataclasses import dataclass, field
from typing import Any

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


def _safe_tool_name(server_id: str, tool_name: str) -> str:
    raw = f"{server_id}__{tool_name}"
    cleaned = re.sub(r"[^a-zA-Z0-9_-]", "_", raw)
    return cleaned[:64]


def _extract_tool_schema(tool: Any) -> dict[str, Any]:
    """Return the tool's input schema as a plain dict.

    mcp SDK 1.x exposes `inputSchema` (a dict) on Tool; mcp SDK 2.x exposes
    `input_schema` (a dict, or a pydantic model when a versioned wire type is
    in play). Either way we normalize to a JSON-schema dict for OpenAI tools.
    """
    schema = getattr(tool, "input_schema", None)
    if schema is None:
        schema = getattr(tool, "inputSchema", None)
    if isinstance(schema, dict):
        return schema
    model_dump = getattr(schema, "model_dump", None)
    if callable(model_dump):
        try:
            dumped = model_dump(mode="json", by_alias=True)
        except TypeError:
            try:
                dumped = model_dump()
            except Exception:
                dumped = None
        if isinstance(dumped, dict):
            return dumped
    return {"type": "object", "properties": {}}


def _extract_is_error(result: Any) -> bool:
    """Read the isError flag from a CallToolResult across mcp SDK versions.

    mcp SDK 1.x exposes `isError`; mcp SDK 2.x exposes `is_error`.
    """
    is_error = getattr(result, "is_error", None)
    if is_error is None:
        is_error = getattr(result, "isError", False)
    return bool(is_error)


@dataclass
class MCPServerState:
    config: dict[str, Any]
    stack: AsyncExitStack | None = None
    session: ClientSession | None = None
    tools: list[dict[str, Any]] = field(default_factory=list)
    tool_map: dict[str, str] = field(default_factory=dict)  # openai_name -> original_name
    status: str = "disabled"  # disabled | connected | error
    error: str | None = None


class MCPManager:
    """Manages local stdio MCP server subprocesses across the ASGI lifespan."""

    def __init__(self) -> None:
        self._servers: dict[str, MCPServerState] = {}
        self._lock = asyncio.Lock()

    async def start(self, server_configs: list[dict[str, Any]]) -> None:
        async with self._lock:
            await self._shutdown_unlocked()
            for cfg in server_configs:
                sid = str(cfg.get("id") or "").strip()
                if not sid:
                    continue
                state = MCPServerState(config=dict(cfg))
                self._servers[sid] = state
                if cfg.get("enabled"):
                    await self._connect_one(sid, state)

    async def reload(self, server_configs: list[dict[str, Any]]) -> None:
        await self.start(server_configs)

    async def shutdown(self) -> None:
        async with self._lock:
            await self._shutdown_unlocked()

    async def _shutdown_unlocked(self) -> None:
        for state in list(self._servers.values()):
            await self._disconnect_state(state)
        self._servers.clear()

    async def _disconnect_state(self, state: MCPServerState) -> None:
        if state.stack is not None:
            try:
                await state.stack.aclose()
            except Exception:
                pass
        state.stack = None
        state.session = None
        state.tools = []
        state.tool_map = {}

    async def _connect_one(self, sid: str, state: MCPServerState) -> None:
        await self._disconnect_state(state)
        command = str(state.config.get("command") or "").strip()
        args = [str(a) for a in (state.config.get("args") or [])]
        extra_env = state.config.get("env") or {}
        if not command:
            state.status = "error"
            state.error = "Missing command"
            return

        env = dict(os.environ)
        for k, v in extra_env.items():
            env[str(k)] = str(v)

        stack = AsyncExitStack()
        try:
            params = StdioServerParameters(command=command, args=args, env=env)
            read_stream, write_stream = await asyncio.wait_for(
                stack.enter_async_context(stdio_client(params)),
                timeout=15.0,
            )
            session = await stack.enter_async_context(ClientSession(read_stream, write_stream))
            await asyncio.wait_for(session.initialize(), timeout=15.0)
            tools_resp = await asyncio.wait_for(session.list_tools(), timeout=15.0)

            openai_tools: list[dict[str, Any]] = []
            tool_map: dict[str, str] = {}
            for t in tools_resp.tools:
                oai_name = _safe_tool_name(sid, t.name)
                tool_map[oai_name] = t.name
                schema = _extract_tool_schema(t)
                openai_tools.append(
                    {
                        "type": "function",
                        "function": {
                            "name": oai_name,
                            "description": f"[{state.config.get('name', sid)}] {t.description or ''}".strip(),
                            "parameters": schema,
                        },
                    }
                )

            state.stack = stack
            state.session = session
            state.tools = openai_tools
            state.tool_map = tool_map
            state.status = "connected"
            state.error = None
        except Exception as exc:
            try:
                await stack.aclose()
            except Exception:
                pass
            state.status = "error"
            state.error = f"{type(exc).__name__}: {exc}"

    def list_status(self) -> list[dict[str, Any]]:
        out = []
        for sid, state in self._servers.items():
            out.append(
                {
                    "id": sid,
                    "name": state.config.get("name", sid),
                    "enabled": bool(state.config.get("enabled")),
                    "status": state.status,
                    "tool_count": len(state.tools),
                    "error": state.error,
                }
            )
        return out

    def get_openai_tools(self, enabled_server_ids: list[str] | None = None) -> list[dict[str, Any]]:
        tools: list[dict[str, Any]] = []
        for sid, state in self._servers.items():
            if state.status != "connected":
                continue
            if enabled_server_ids is not None and sid not in enabled_server_ids:
                continue
            tools.extend(state.tools)
        return tools

    def resolve_tool(self, openai_tool_name: str) -> tuple[str, str] | None:
        for sid, state in self._servers.items():
            if openai_tool_name in state.tool_map:
                return sid, state.tool_map[openai_tool_name]
        return None

    async def call_tool(self, openai_tool_name: str, arguments: dict[str, Any]) -> tuple[str, bool]:
        """Execute an MCP tool and return (text_output, is_error). Auto-reconnects once on failure."""
        resolved = self.resolve_tool(openai_tool_name)
        if not resolved:
            return f"Unknown tool: {openai_tool_name}", True
        sid, orig_name = resolved
        state = self._servers.get(sid)
        if not state:
            return f"MCP server '{sid}' not found", True

        for attempt in range(2):
            if state.session is None:
                async with self._lock:
                    await self._connect_one(sid, state)
                if state.session is None:
                    return f"MCP server '{sid}' unavailable: {state.error}", True
            try:
                result = await asyncio.wait_for(
                    state.session.call_tool(orig_name, arguments or {}),
                    timeout=60.0,
                )
                parts: list[str] = []
                for item in result.content:
                    if hasattr(item, "text") and item.text is not None:
                        parts.append(item.text)
                    else:
                        parts.append(json.dumps(item.model_dump() if hasattr(item, "model_dump") else str(item)))
                text = "\n".join(parts).strip() or "(empty result)"
                return text, _extract_is_error(result)
            except Exception as exc:
                if attempt == 0:
                    async with self._lock:
                        await self._connect_one(sid, state)
                    continue
                return f"Tool '{orig_name}' failed: {type(exc).__name__}: {exc}", True

        return "Tool execution failed.", True
