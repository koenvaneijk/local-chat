"""Regression tests for MCP SDK version compatibility in mcp_manager.

The project supports mcp SDK 1.x (Tool.inputSchema / CallToolResult.isError)
and mcp SDK 2.x (Tool.input_schema / CallToolResult.is_error). These tests
pin the schema/isError normalization so the MCP settings editor keeps working
across both.
"""

from __future__ import annotations

import sys
import types
from types import SimpleNamespace


def _install_mcp_stub() -> None:
    """Stub the mcp package so local_chat.mcp_manager imports without it."""
    for name in ("mcp", "mcp.client", "mcp.client.stdio"):
        if name in sys.modules:
            continue
        sys.modules[name] = types.ModuleType(name)
    mcp_pkg = sys.modules["mcp"]
    mcp_pkg.ClientSession = type("ClientSession", (), {})
    mcp_pkg.StdioServerParameters = type("StdioServerParameters", (), {})
    client_mod = sys.modules["mcp.client"]
    stdio_mod = sys.modules["mcp.client.stdio"]
    stdio_mod.stdio_client = lambda params: None
    client_mod.stdio = stdio_mod
    mcp_pkg.client = client_mod


_install_mcp_stub()

from local_chat.mcp_manager import _extract_is_error, _extract_tool_schema  # noqa: E402


def test_extract_tool_schema_from_mcp_1_x_tool() -> None:
    tool = SimpleNamespace(
        name="my_tool",
        description="does things",
        inputSchema={"type": "object", "properties": {"q": {"type": "string"}}, "required": ["q"]},
    )
    assert _extract_tool_schema(tool) == {
        "type": "object",
        "properties": {"q": {"type": "string"}},
        "required": ["q"],
    }


def test_extract_tool_schema_from_mcp_2_x_tool() -> None:
    tool = SimpleNamespace(
        name="my_tool",
        description="does things",
        input_schema={"type": "object", "properties": {"q": {"type": "string"}}},
    )
    assert _extract_tool_schema(tool) == {
        "type": "object",
        "properties": {"q": {"type": "string"}},
    }


def test_extract_tool_schema_accepts_wire_model_input_schema() -> None:
    class InputSchema:
        def model_dump(self, mode=None, by_alias=None):
            return {"type": "object", "properties": {"q": {"type": "string"}}, "required": ["q"]}

    tool = SimpleNamespace(name="my_tool", description="", input_schema=InputSchema())
    assert _extract_tool_schema(tool) == {
        "type": "object",
        "properties": {"q": {"type": "string"}},
        "required": ["q"],
    }


def test_extract_tool_schema_falls_back_to_empty_object() -> None:
    assert _extract_tool_schema(SimpleNamespace(name="t")) == {
        "type": "object",
        "properties": {},
    }
    empty = SimpleNamespace(name="t", input_schema=None)
    assert _extract_tool_schema(empty) == {"type": "object", "properties": {}}


def test_extract_is_error_from_mcp_1_x_result() -> None:
    assert _extract_is_error(SimpleNamespace(isError=True)) is True
    assert _extract_is_error(SimpleNamespace(isError=False)) is False
    assert _extract_is_error(SimpleNamespace()) is False


def test_extract_is_error_from_mcp_2_x_result() -> None:
    assert _extract_is_error(SimpleNamespace(is_error=True)) is True
    assert _extract_is_error(SimpleNamespace(is_error=False)) is False
    # 2.x result with the flag present must win over a 1.x-style isError
    assert _extract_is_error(SimpleNamespace(is_error=False, isError=True)) is False
    assert _extract_is_error(SimpleNamespace()) is False
