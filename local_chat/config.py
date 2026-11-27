from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

# Default pricing per 1,000,000 tokens (USD). Editable in Settings or auto-updated
# when an endpoint (such as OpenRouter) returns per-model pricing in /v1/models.
DEFAULT_PRICING: dict[str, dict[str, float]] = {
    "gpt-4o": {"input": 2.50, "output": 10.00},
    "gpt-4o-mini": {"input": 0.15, "output": 0.60},
    "gpt-4.1": {"input": 2.00, "output": 8.00},
    "gpt-4.1-mini": {"input": 0.40, "output": 1.60},
    "gpt-4.1-nano": {"input": 0.10, "output": 0.40},
    "o3-mini": {"input": 1.10, "output": 4.40},
    "o4-mini": {"input": 1.10, "output": 4.40},
    "claude-3.5-sonnet": {"input": 3.00, "output": 15.00},
    "claude-3.7-sonnet": {"input": 3.00, "output": 15.00},
    "claude-sonnet-4": {"input": 3.00, "output": 15.00},
    "gemini-2.5-flash": {"input": 0.15, "output": 0.60},
    "gemini-2.5-pro": {"input": 1.25, "output": 10.00},
    "deepseek-chat": {"input": 0.27, "output": 1.10},
    "deepseek-reasoner": {"input": 0.55, "output": 2.19},
}

DEFAULT_SYSTEM_PROMPT = (
    "You are a concise, helpful local desktop assistant. "
    "Current date and time: {datetime}. "
    "Use connected MCP tools when the user asks about emails, documents, or local files."
)


def get_data_dir() -> Path:
    override = os.environ.get("LOCAL_CHAT_HOME")
    if override:
        path = Path(override).expanduser()
    elif os.name == "nt":
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        path = Path(base) / "local-chat"
    else:
        base = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
        path = Path(base) / "local-chat"
    path.mkdir(parents=True, exist_ok=True)
    return path


def get_config_path() -> Path:
    return get_data_dir() / "config.json"


def get_db_path() -> Path:
    return get_data_dir() / "chat.sqlite"


def get_browser_profile_dir() -> Path:
    path = get_data_dir() / "browser_profile"
    path.mkdir(parents=True, exist_ok=True)
    return path


def default_config() -> dict[str, Any]:
    return {
        "api_base_url": "https://api.openai.com/v1",
        "api_key": "",
        "default_model": "gpt-4o-mini",
        "favorite_models": ["gpt-4o-mini", "gpt-4o"],
        "cached_models": [],
        "system_prompt": DEFAULT_SYSTEM_PROMPT,
        "max_tool_rounds": 10,
        "port": 18421,
        "mcp_servers": [],
        "pricing": dict(DEFAULT_PRICING),
    }


def load_config() -> dict[str, Any]:
    path = get_config_path()
    cfg = default_config()
    if path.exists():
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                cfg.update(raw)
                merged_pricing = dict(DEFAULT_PRICING)
                if isinstance(raw.get("pricing"), dict):
                    merged_pricing.update(raw["pricing"])
                cfg["pricing"] = merged_pricing
        except Exception:
            pass
    else:
        save_config(cfg)
    return cfg


def save_config(cfg: dict[str, Any]) -> dict[str, Any]:
    path = get_config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(cfg, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)
    return cfg


def lookup_price(model: str, pricing: dict[str, dict[str, float]]) -> tuple[float, float] | None:
    """Return (input_per_1m, output_per_1m) for a model, trying exact then normalized matches."""
    if not model:
        return None
    if model in pricing:
        p = pricing[model]
        return float(p.get("input", 0.0)), float(p.get("output", 0.0))

    short = model.split("/", 1)[-1]
    if short in pricing:
        p = pricing[short]
        return float(p.get("input", 0.0)), float(p.get("output", 0.0))

    best_key = None
    for key in pricing:
        if short.startswith(key) or model.startswith(key):
            if best_key is None or len(key) > len(best_key):
                best_key = key
    if best_key:
        p = pricing[best_key]
        return float(p.get("input", 0.0)), float(p.get("output", 0.0))
    return None


def calculate_cost(
    model: str,
    prompt_tokens: int,
    completion_tokens: int,
    pricing: dict[str, dict[str, float]],
) -> float:
    rates = lookup_price(model, pricing)
    if not rates:
        return 0.0
    in_rate, out_rate = rates
    return (prompt_tokens * in_rate + completion_tokens * out_rate) / 1_000_000.0
