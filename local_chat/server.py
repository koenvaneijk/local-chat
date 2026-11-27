from __future__ import annotations

import json
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Callable

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, StreamingResponse
from starlette.routing import Route

from . import __version__
from .config import get_data_dir, get_db_path, load_config, save_config
from .db import ChatDB
from .llm import fetch_provider_models, stream_chat_turn
from .mcp_manager import MCPManager

STATIC_DIR = Path(__file__).parent / "static"

_show_window_callback: Callable[[], None] | None = None


def set_show_window_callback(cb: Callable[[], None] | None) -> None:
    global _show_window_callback
    _show_window_callback = cb


async def _json_body(request: Request) -> dict[str, Any]:
    try:
        data = await request.json()
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def create_app() -> Starlette:
    db = ChatDB(get_db_path())
    mcp_manager = MCPManager()

    @asynccontextmanager
    async def lifespan(_app: Starlette):
        cfg = load_config()
        await mcp_manager.start(cfg.get("mcp_servers") or [])
        try:
            yield
        finally:
            await mcp_manager.shutdown()

    async def index(_request: Request) -> HTMLResponse:
        html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
        return HTMLResponse(content=html)

    async def health(_request: Request) -> JSONResponse:
        return JSONResponse({"ok": True, "version": __version__, "data_dir": str(get_data_dir())})

    async def show_window(_request: Request) -> JSONResponse:
        if _show_window_callback is not None:
            _show_window_callback()
            return JSONResponse({"ok": True, "shown": True})
        return JSONResponse({"ok": True, "shown": False})

    # --- Settings & Models ---

    async def get_config(_request: Request) -> JSONResponse:
        cfg = load_config()
        return JSONResponse(
            {
                **cfg,
                "data_dir": str(get_data_dir()),
                "mcp_status": mcp_manager.list_status(),
            }
        )

    async def update_config(request: Request) -> JSONResponse:
        body = await _json_body(request)
        cfg = load_config()
        allowed = {
            "api_base_url",
            "api_key",
            "default_model",
            "favorite_models",
            "system_prompt",
            "max_tool_rounds",
            "mcp_servers",
            "pricing",
        }
        reload_mcps = "mcp_servers" in body and body["mcp_servers"] is not None
        for k, v in body.items():
            if k in allowed and v is not None:
                cfg[k] = v
        save_config(cfg)
        if reload_mcps:
            await mcp_manager.reload(cfg.get("mcp_servers") or [])
        return JSONResponse(
            {
                **cfg,
                "data_dir": str(get_data_dir()),
                "mcp_status": mcp_manager.list_status(),
            }
        )

    async def refresh_models(_request: Request) -> JSONResponse:
        cfg = load_config()
        base_url = cfg.get("api_base_url") or ""
        api_key = cfg.get("api_key") or ""
        if not base_url:
            return JSONResponse({"detail": "API base URL is not configured."}, status_code=400)
        try:
            models, discovered_pricing = await fetch_provider_models(base_url, api_key)
        except Exception as exc:
            return JSONResponse({"detail": f"Failed to fetch models: {exc}"}, status_code=502)

        cfg["cached_models"] = models
        if discovered_pricing:
            pricing = dict(cfg.get("pricing") or {})
            for mid, rates in discovered_pricing.items():
                pricing.setdefault(mid, rates)
            cfg["pricing"] = pricing
        if models and not cfg.get("default_model"):
            cfg["default_model"] = models[0]
        save_config(cfg)
        return JSONResponse(
            {
                "models": models,
                "default_model": cfg.get("default_model"),
                "pricing_added": len(discovered_pricing),
            }
        )

    async def reload_mcp(_request: Request) -> JSONResponse:
        cfg = load_config()
        await mcp_manager.reload(cfg.get("mcp_servers") or [])
        return JSONResponse({"mcp_status": mcp_manager.list_status()})

    async def mcp_status(_request: Request) -> JSONResponse:
        return JSONResponse({"mcp_status": mcp_manager.list_status()})

    # --- Conversations & Search ---

    async def list_conversations(request: Request) -> JSONResponse:
        q = (request.query_params.get("q") or "").strip()
        if q:
            items = db.search_conversations(q)
        else:
            items = db.list_conversations()
        return JSONResponse({"conversations": items, "query": q})

    async def create_conversation(request: Request) -> JSONResponse:
        body = await _json_body(request)
        cfg = load_config()
        model = body.get("model") or cfg.get("default_model") or ""
        conv = db.create_conversation(
            title=body.get("title") or "New Chat",
            model=model,
            enabled_mcps=body.get("enabled_mcps"),
        )
        return JSONResponse({"conversation": conv})

    async def get_conversation(request: Request) -> JSONResponse:
        conv_id = request.path_params["conv_id"]
        conv = db.get_conversation(conv_id)
        if not conv:
            return JSONResponse({"detail": "Conversation not found"}, status_code=404)
        messages = db.get_messages(conv_id)
        return JSONResponse({"conversation": conv, "messages": messages})

    async def patch_conversation(request: Request) -> JSONResponse:
        conv_id = request.path_params["conv_id"]
        body = await _json_body(request)
        update_mcps = "enabled_mcps" in body
        conv = db.update_conversation(
            conv_id,
            title=body.get("title"),
            model=body.get("model"),
            enabled_mcps=body.get("enabled_mcps"),
            update_mcps=update_mcps,
        )
        if not conv:
            return JSONResponse({"detail": "Conversation not found"}, status_code=404)
        return JSONResponse({"conversation": conv})

    async def delete_conversation(request: Request) -> JSONResponse:
        conv_id = request.path_params["conv_id"]
        deleted = db.delete_conversation(conv_id)
        if not deleted:
            return JSONResponse({"detail": "Conversation not found"}, status_code=404)
        return JSONResponse({"ok": True})

    # --- Streaming Chat ---

    async def chat(request: Request) -> StreamingResponse | JSONResponse:
        conv_id = request.path_params["conv_id"]
        conv = db.get_conversation(conv_id)
        if not conv:
            return JSONResponse({"detail": "Conversation not found"}, status_code=404)

        body = await _json_body(request)
        content = str(body.get("content") or "").strip()
        if not content:
            return JSONResponse({"detail": "Message cannot be empty"}, status_code=400)

        cfg = load_config()
        model = body.get("model") or conv.get("model") or cfg.get("default_model") or ""
        if not model:
            return JSONResponse(
                {"detail": "No model selected. Configure a model in Settings."},
                status_code=400,
            )

        enabled_mcps = body.get("enabled_mcps") if "enabled_mcps" in body else conv.get("enabled_mcps")

        existing_msgs = db.get_messages(conv_id)
        db.add_message(conv_id, "user", content)

        new_title = conv["title"]
        if len(existing_msgs) == 0 and conv["title"] == "New Chat":
            cleaned = " ".join(content.split())
            new_title = cleaned[:56] + ("…" if len(cleaned) > 56 else "")
            db.update_conversation(conv_id, title=new_title, model=model)
        elif model != conv.get("model"):
            db.update_conversation(conv_id, model=model)

        history = db.get_messages(conv_id)

        async def event_stream():
            saved = False
            async for ev in stream_chat_turn(
                cfg=cfg,
                model=model,
                history=history,
                mcp_manager=mcp_manager,
                enabled_mcps=enabled_mcps,
                is_disconnected=request.is_disconnected,
            ):
                if ev["type"] == "finish":
                    usage = ev["usage"]
                    saved_msg = db.add_message(
                        conv_id,
                        "assistant",
                        ev["content"],
                        tool_events=ev["tool_events"],
                        model=usage["model"],
                        prompt_tokens=usage["prompt_tokens"],
                        completion_tokens=usage["completion_tokens"],
                        cost_usd=usage["cost_usd"],
                    )
                    saved = True
                    payload = {
                        "type": "done",
                        "message": saved_msg,
                        "conversation_title": new_title,
                    }
                    yield f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"
                else:
                    yield f"data: {json.dumps(ev, ensure_ascii=False)}\n\n"

            if not saved:
                yield f"data: {json.dumps({'type': 'aborted'})}\n\n"

        return StreamingResponse(
            event_stream(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",
            },
        )

    # --- Usage Stats ---

    async def stats(request: Request) -> JSONResponse:
        raw_days = request.query_params.get("days")
        days = int(raw_days) if raw_days and raw_days.isdigit() else None
        return JSONResponse(db.get_usage_stats(days=days))

    routes = [
        Route("/", index, methods=["GET"]),
        Route("/api/health", health, methods=["GET"]),
        Route("/api/show", show_window, methods=["POST"]),
        Route("/api/config", get_config, methods=["GET"]),
        Route("/api/config", update_config, methods=["PUT"]),
        Route("/api/models/refresh", refresh_models, methods=["POST"]),
        Route("/api/mcp/reload", reload_mcp, methods=["POST"]),
        Route("/api/mcp/status", mcp_status, methods=["GET"]),
        Route("/api/conversations", list_conversations, methods=["GET"]),
        Route("/api/conversations", create_conversation, methods=["POST"]),
        Route("/api/conversations/{conv_id}", get_conversation, methods=["GET"]),
        Route("/api/conversations/{conv_id}", patch_conversation, methods=["PATCH"]),
        Route("/api/conversations/{conv_id}", delete_conversation, methods=["DELETE"]),
        Route("/api/conversations/{conv_id}/chat", chat, methods=["POST"]),
        Route("/api/stats", stats, methods=["GET"]),
    ]

    app = Starlette(routes=routes, lifespan=lifespan)
    app.state.db = db
    app.state.mcp = mcp_manager
    return app


app = create_app()
