from __future__ import annotations

import json
from datetime import datetime
from typing import Any, AsyncIterator, Awaitable, Callable

import httpx

from .config import calculate_cost
from .mcp_manager import MCPManager


async def fetch_provider_models(
    base_url: str,
    api_key: str,
) -> tuple[list[str], dict[str, dict[str, float]]]:
    """Fetch available models from an OpenAI-compatible /models endpoint.

    Also extracts per-1M-token pricing if the provider includes it (e.g., OpenRouter).
    """
    url = base_url.rstrip("/") + "/models"
    headers = {}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    async with httpx.AsyncClient(timeout=20.0) as client:
        resp = await client.get(url, headers=headers)
        resp.raise_for_status()
        payload = resp.json()

    items = payload.get("data") if isinstance(payload, dict) else payload
    if not isinstance(items, list):
        return [], {}

    models: list[str] = []
    discovered_pricing: dict[str, dict[str, float]] = {}

    for item in items:
        if not isinstance(item, dict):
            continue
        mid = item.get("id")
        if not isinstance(mid, str) or not mid:
            continue
        models.append(mid)

        pricing = item.get("pricing")
        if isinstance(pricing, dict):
            try:
                p_in = float(pricing.get("prompt", 0)) * 1_000_000.0
                p_out = float(pricing.get("completion", 0)) * 1_000_000.0
                if p_in > 0 or p_out > 0:
                    discovered_pricing[mid] = {
                        "input": round(p_in, 6),
                        "output": round(p_out, 6),
                    }
            except (TypeError, ValueError):
                pass

    models = sorted(set(models))
    return models, discovered_pricing


def build_system_prompt(template: str) -> str:
    now_str = datetime.now().strftime("%A, %B %d, %Y %H:%M")
    try:
        return template.format(datetime=now_str)
    except Exception:
        return f"{template}\nCurrent date and time: {now_str}"


def _extract_error_detail(status_code: int, body_bytes: bytes) -> str:
    text = body_bytes.decode("utf-8", errors="replace").strip()
    try:
        data = json.loads(text)
        if isinstance(data, dict):
            err = data.get("error")
            if isinstance(err, dict) and err.get("message"):
                return f"HTTP {status_code}: {err['message']}"
            if isinstance(err, str):
                return f"HTTP {status_code}: {err}"
            if data.get("detail"):
                return f"HTTP {status_code}: {data['detail']}"
    except Exception:
        pass
    return f"HTTP {status_code}: {text[:300] or 'Request failed'}"


async def _iter_sse_chunks(
    client: httpx.AsyncClient,
    url: str,
    headers: dict[str, str],
    payload: dict[str, Any],
) -> AsyncIterator[dict[str, Any]]:
    """POST to /chat/completions with stream=True and yield parsed JSON SSE chunks."""
    async with client.stream("POST", url, headers=headers, json=payload) as resp:
        if resp.status_code >= 400:
            raw = await resp.aread()
            detail = _extract_error_detail(resp.status_code, raw)
            # Retry once without stream_options if the endpoint rejects it
            if "stream_options" in payload and "stream_options" in detail.lower():
                retry_payload = dict(payload)
                retry_payload.pop("stream_options", None)
                async for item in _iter_sse_chunks(client, url, headers, retry_payload):
                    yield item
                return
            raise RuntimeError(detail)

        async for line in resp.aiter_lines():
            line = line.strip()
            if not line or not line.startswith("data:"):
                continue
            data_str = line[5:].strip()
            if data_str == "[DONE]":
                break
            try:
                chunk = json.loads(data_str)
                if isinstance(chunk, dict):
                    yield chunk
            except json.JSONDecodeError:
                continue


async def stream_chat_turn(
    *,
    cfg: dict[str, Any],
    model: str,
    history: list[dict[str, Any]],
    mcp_manager: MCPManager,
    enabled_mcps: list[str] | None,
    is_disconnected: Callable[[], Awaitable[bool]],
) -> AsyncIterator[dict[str, Any]]:
    """Run an OpenAI-compatible streaming chat turn with MCP tool-calling loop."""
    api_key = (cfg.get("api_key") or "").strip()
    base_url = (cfg.get("api_base_url") or "https://api.openai.com/v1").rstrip("/")
    url = base_url + "/chat/completions"
    max_rounds = int(cfg.get("max_tool_rounds") or 10)
    pricing = cfg.get("pricing") or {}

    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    messages: list[dict[str, Any]] = []
    sys_prompt = build_system_prompt(cfg.get("system_prompt") or "")
    if sys_prompt.strip():
        messages.append({"role": "system", "content": sys_prompt})

    for m in history:
        if m["role"] in ("user", "assistant"):
            messages.append({"role": m["role"], "content": m["content"]})

    tools = mcp_manager.get_openai_tools(enabled_mcps)

    total_prompt_tokens = 0
    total_completion_tokens = 0
    final_text_parts: list[str] = []
    tool_events: list[dict[str, Any]] = []

    timeout = httpx.Timeout(connect=20.0, read=180.0, write=30.0, pool=20.0)
    async with httpx.AsyncClient(timeout=timeout) as client:
        try:
            for _round in range(max_rounds):
                if await is_disconnected():
                    break

                payload: dict[str, Any] = {
                    "model": model,
                    "messages": messages,
                    "stream": True,
                    "stream_options": {"include_usage": True},
                }
                if tools:
                    payload["tools"] = tools

                round_text_parts: list[str] = []
                tool_calls_acc: dict[int, dict[str, Any]] = {}

                async for chunk in _iter_sse_chunks(client, url, headers, payload):
                    if await is_disconnected():
                        break

                    usage = chunk.get("usage")
                    if isinstance(usage, dict):
                        total_prompt_tokens += int(usage.get("prompt_tokens") or 0)
                        total_completion_tokens += int(usage.get("completion_tokens") or 0)

                    choices = chunk.get("choices") or []
                    if not choices:
                        continue
                    delta = choices[0].get("delta") or {}

                    content_piece = delta.get("content")
                    if content_piece:
                        round_text_parts.append(content_piece)
                        final_text_parts.append(content_piece)
                        yield {"type": "token", "text": content_piece}

                    tc_deltas = delta.get("tool_calls") or []
                    for tc in tc_deltas:
                        idx = int(tc.get("index", 0))
                        entry = tool_calls_acc.setdefault(
                            idx,
                            {
                                "id": tc.get("id") or f"call_{_round}_{idx}",
                                "type": "function",
                                "function": {"name": "", "arguments": ""},
                            },
                        )
                        if tc.get("id"):
                            entry["id"] = tc["id"]
                        fn = tc.get("function") or {}
                        if fn.get("name"):
                            entry["function"]["name"] += fn["name"]
                        if fn.get("arguments"):
                            entry["function"]["arguments"] += fn["arguments"]

                if await is_disconnected():
                    break

                if not tool_calls_acc:
                    break

                ordered_calls = [tool_calls_acc[i] for i in sorted(tool_calls_acc.keys())]
                assistant_msg: dict[str, Any] = {
                    "role": "assistant",
                    "content": "".join(round_text_parts) or None,
                    "tool_calls": ordered_calls,
                }
                messages.append(assistant_msg)

                for tc in ordered_calls:
                    oai_name = tc["function"]["name"]
                    raw_args = tc["function"]["arguments"] or "{}"
                    try:
                        parsed_args = json.loads(raw_args)
                        if not isinstance(parsed_args, dict):
                            parsed_args = {"value": parsed_args}
                    except json.JSONDecodeError:
                        parsed_args = {}

                    resolved = mcp_manager.resolve_tool(oai_name)
                    server_id, orig_name = resolved if resolved else ("unknown", oai_name)

                    yield {
                        "type": "tool_start",
                        "id": tc["id"],
                        "server": server_id,
                        "name": orig_name,
                        "args": parsed_args,
                    }

                    result_text, is_error = await mcp_manager.call_tool(oai_name, parsed_args)
                    preview = result_text if len(result_text) <= 400 else result_text[:400] + "…"

                    event_record = {
                        "id": tc["id"],
                        "server": server_id,
                        "name": orig_name,
                        "args": parsed_args,
                        "preview": preview,
                        "is_error": is_error,
                    }
                    tool_events.append(event_record)

                    yield {"type": "tool_result", **event_record}

                    messages.append(
                        {
                            "role": "tool",
                            "tool_call_id": tc["id"],
                            "content": result_text,
                        }
                    )

                if round_text_parts:
                    final_text_parts.append("\n\n")
                    yield {"type": "token", "text": "\n\n"}

            cost_usd = calculate_cost(model, total_prompt_tokens, total_completion_tokens, pricing)
            yield {
                "type": "finish",
                "content": "".join(final_text_parts).strip(),
                "tool_events": tool_events,
                "usage": {
                    "model": model,
                    "prompt_tokens": total_prompt_tokens,
                    "completion_tokens": total_completion_tokens,
                    "cost_usd": round(cost_usd, 6),
                },
            }
        except Exception as exc:
            yield {"type": "error", "message": f"{type(exc).__name__}: {exc}"}
