from __future__ import annotations

from pathlib import Path

from local_chat.config import DEFAULT_PRICING, calculate_cost, lookup_price
from local_chat.db import ChatDB


def test_conversation_crud_and_search(tmp_path: Path) -> None:
    db = ChatDB(tmp_path / "chat.sqlite")

    c1 = db.create_conversation(title="Invoice Q4", model="gpt-4o-mini")
    c2 = db.create_conversation(title="Weekend plans", model="gpt-4o-mini")

    db.add_message(c1["id"], "user", "Find the Acme Corp invoice from November.")
    m2 = db.add_message(
        c1["id"],
        "assistant",
        "Found invoice #4421 from Acme Corp totaling €1,250.",
        model="gpt-4o-mini",
        prompt_tokens=500,
        completion_tokens=100,
        cost_usd=0.000135,
    )
    db.add_message(c2["id"], "user", "Let's hike in Flanders this Sunday.")

    # 1. Multi-word FTS5 search
    hits = db.search_conversations("Acme invoice")
    assert len(hits) == 1
    assert hits[0]["id"] == c1["id"]
    assert "<mark>" in (hits[0]["snippet"] or "")
    assert hits[0]["matched_message_id"] > 0

    # 2. Mid-word substring fallback search ("voice" matches "invoice")
    sub_hits = db.search_conversations("4421")
    assert len(sub_hits) == 1
    assert sub_hits[0]["matched_message_id"] == m2["id"]

    mid_hits = db.search_conversations("voice")
    assert len(mid_hits) == 1
    assert mid_hits[0]["id"] == c1["id"]
    assert "<mark>voice</mark>" in mid_hits[0]["snippet"].lower()

    # 3. Title search
    title_hits = db.search_conversations("Weekend")
    assert len(title_hits) == 1
    assert title_hits[0]["id"] == c2["id"]
    assert title_hits[0]["matched_role"] == "title"

    # 4. Usage stats
    stats = db.get_usage_stats()
    assert stats["turns"] == 1
    assert stats["prompt_tokens"] == 500
    assert stats["completion_tokens"] == 100
    assert stats["cost_usd"] > 0
    assert stats["by_model"][0]["model"] == "gpt-4o-mini"

    # 5. Deletion cleans FTS
    assert db.delete_conversation(c1["id"]) is True
    assert db.search_conversations("Acme") == []


def test_pricing_lookup_and_cost() -> None:
    assert lookup_price("gpt-4o-mini", DEFAULT_PRICING) == (0.15, 0.60)
    assert lookup_price("openai/gpt-4o-mini", DEFAULT_PRICING) == (0.15, 0.60)
    assert lookup_price("gpt-4o-mini-2024-07-18", DEFAULT_PRICING) == (0.15, 0.60)
    assert lookup_price("unknown-local-model", DEFAULT_PRICING) is None

    cost = calculate_cost("gpt-4o-mini", 1_000_000, 1_000_000, DEFAULT_PRICING)
    assert abs(cost - 0.75) < 1e-9
