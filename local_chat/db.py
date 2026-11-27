from __future__ import annotations

import html
import json
import re
import sqlite3
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _make_snippet(text: str, terms: list[str], radius: int = 90) -> str:
    """Build a safe HTML snippet with <mark> highlights around matching terms."""
    clean = " ".join((text or "").split())
    if not clean:
        return ""
    lower = clean.lower()
    pos = -1
    for t in terms:
        idx = lower.find(t.lower())
        if idx != -1 and (pos == -1 or idx < pos):
            pos = idx

    if pos == -1:
        excerpt = clean[: radius * 2] + ("…" if len(clean) > radius * 2 else "")
    else:
        start = max(0, pos - radius)
        end = min(len(clean), pos + radius)
        prefix = "…" if start > 0 else ""
        suffix = "…" if end < len(clean) else ""
        excerpt = prefix + clean[start:end] + suffix

    escaped = html.escape(excerpt)
    if terms:
        pattern = re.compile(
            "(" + "|".join(re.escape(html.escape(t)) for t in sorted(terms, key=len, reverse=True)) + ")",
            re.IGNORECASE,
        )
        escaped = pattern.sub(r"<mark>\1</mark>", escaped)
    return escaped


class ChatDB:
    def __init__(self, db_path: Path):
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS conversations (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    model TEXT NOT NULL DEFAULT '',
                    enabled_mcps TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
                    role TEXT NOT NULL,
                    content TEXT NOT NULL DEFAULT '',
                    tool_events TEXT,
                    model TEXT NOT NULL DEFAULT '',
                    prompt_tokens INTEGER NOT NULL DEFAULT 0,
                    completion_tokens INTEGER NOT NULL DEFAULT 0,
                    cost_usd REAL NOT NULL DEFAULT 0.0,
                    created_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_messages_conv ON messages(conversation_id, id);

                CREATE TABLE IF NOT EXISTS usage_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    conversation_id TEXT,
                    message_id INTEGER,
                    model TEXT NOT NULL,
                    prompt_tokens INTEGER NOT NULL DEFAULT 0,
                    completion_tokens INTEGER NOT NULL DEFAULT 0,
                    cost_usd REAL NOT NULL DEFAULT 0.0,
                    created_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_usage_created ON usage_log(created_at);
                CREATE INDEX IF NOT EXISTS idx_usage_model ON usage_log(model);

                CREATE VIRTUAL TABLE IF NOT EXISTS messages_fts USING fts5(
                    conversation_id UNINDEXED,
                    message_id UNINDEXED,
                    title,
                    content,
                    tokenize='unicode61'
                );
                """
            )
            # Ensure FTS index is populated if messages exist in an upgraded DB
            msg_count = conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
            fts_count = conn.execute("SELECT COUNT(*) FROM messages_fts").fetchone()[0]
            if msg_count > 0 and fts_count == 0:
                self._rebuild_fts(conn)

    def _rebuild_fts(self, conn: sqlite3.Connection) -> None:
        conn.execute("DELETE FROM messages_fts")
        conn.execute(
            """
            INSERT INTO messages_fts (conversation_id, message_id, title, content)
            SELECT id, 0, title, '' FROM conversations
            """
        )
        conn.execute(
            """
            INSERT INTO messages_fts (conversation_id, message_id, title, content)
            SELECT conversation_id, id, '', content FROM messages
            """
        )

    # --- Conversations ---

    def create_conversation(
        self,
        title: str = "New Chat",
        model: str = "",
        enabled_mcps: list[str] | None = None,
    ) -> dict[str, Any]:
        conv_id = uuid.uuid4().hex
        now = utc_now_iso()
        mcps_json = json.dumps(enabled_mcps) if enabled_mcps is not None else None
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO conversations (id, title, model, enabled_mcps, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (conv_id, title, model, mcps_json, now, now),
            )
            conn.execute(
                "INSERT INTO messages_fts (conversation_id, message_id, title, content) VALUES (?, ?, ?, ?)",
                (conv_id, 0, title, ""),
            )
        return self.get_conversation(conv_id)  # type: ignore[return-value]

    def get_conversation(self, conv_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM conversations WHERE id = ?", (conv_id,)
            ).fetchone()
            if not row:
                return None
            return self._row_to_conv(row)

    def list_conversations(self, limit: int = 100) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT c.*,
                       (SELECT COUNT(*) FROM messages m WHERE m.conversation_id = c.id) AS message_count,
                       (SELECT COALESCE(SUM(m.cost_usd), 0.0) FROM messages m WHERE m.conversation_id = c.id) AS total_cost_usd
                FROM conversations c
                ORDER BY c.updated_at DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
            return [self._row_to_conv(r) for r in rows]

    def update_conversation(
        self,
        conv_id: str,
        *,
        title: str | None = None,
        model: str | None = None,
        enabled_mcps: list[str] | None = None,
        update_mcps: bool = False,
    ) -> dict[str, Any] | None:
        existing = self.get_conversation(conv_id)
        if not existing:
            return None
        new_title = title if title is not None else existing["title"]
        new_model = model if model is not None else existing["model"]
        new_mcps = enabled_mcps if update_mcps else existing["enabled_mcps"]
        mcps_json = json.dumps(new_mcps) if new_mcps is not None else None
        now = utc_now_iso()
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE conversations
                SET title = ?, model = ?, enabled_mcps = ?, updated_at = ?
                WHERE id = ?
                """,
                (new_title, new_model, mcps_json, now, conv_id),
            )
            if title is not None:
                conn.execute(
                    "DELETE FROM messages_fts WHERE conversation_id = ? AND message_id = 0",
                    (conv_id,),
                )
                conn.execute(
                    "INSERT INTO messages_fts (conversation_id, message_id, title, content) VALUES (?, ?, ?, ?)",
                    (conv_id, 0, new_title, ""),
                )
        return self.get_conversation(conv_id)

    def delete_conversation(self, conv_id: str) -> bool:
        with self._connect() as conn:
            conn.execute("DELETE FROM messages_fts WHERE conversation_id = ?", (conv_id,))
            cur = conn.execute("DELETE FROM conversations WHERE id = ?", (conv_id,))
            return cur.rowcount > 0

    def _row_to_conv(self, row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        d["enabled_mcps"] = json.loads(d["enabled_mcps"]) if d.get("enabled_mcps") else None
        return d

    # --- Messages ---

    def add_message(
        self,
        conversation_id: str,
        role: str,
        content: str,
        *,
        tool_events: list[dict[str, Any]] | None = None,
        model: str = "",
        prompt_tokens: int = 0,
        completion_tokens: int = 0,
        cost_usd: float = 0.0,
    ) -> dict[str, Any]:
        now = utc_now_iso()
        tools_json = json.dumps(tool_events, ensure_ascii=False) if tool_events else None
        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO messages
                    (conversation_id, role, content, tool_events, model, prompt_tokens, completion_tokens, cost_usd, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    conversation_id,
                    role,
                    content,
                    tools_json,
                    model,
                    prompt_tokens,
                    completion_tokens,
                    cost_usd,
                    now,
                ),
            )
            msg_id = int(cur.lastrowid)
            conn.execute(
                "UPDATE conversations SET updated_at = ? WHERE id = ?",
                (now, conversation_id),
            )
            conn.execute(
                "INSERT INTO messages_fts (conversation_id, message_id, title, content) VALUES (?, ?, ?, ?)",
                (conversation_id, msg_id, "", content),
            )
            if role == "assistant" and (prompt_tokens > 0 or completion_tokens > 0 or cost_usd > 0):
                conn.execute(
                    """
                    INSERT INTO usage_log
                        (conversation_id, message_id, model, prompt_tokens, completion_tokens, cost_usd, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (conversation_id, msg_id, model, prompt_tokens, completion_tokens, cost_usd, now),
                )
            row = conn.execute("SELECT * FROM messages WHERE id = ?", (msg_id,)).fetchone()
        return self._row_to_msg(row)

    def get_messages(self, conversation_id: str) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM messages WHERE conversation_id = ? ORDER BY id ASC",
                (conversation_id,),
            ).fetchall()
            return [self._row_to_msg(r) for r in rows]

    def _row_to_msg(self, row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        d["tool_events"] = json.loads(d["tool_events"]) if d.get("tool_events") else []
        return d

    # --- Keyword Search (FTS5 + substring LIKE fallback) ---

    @staticmethod
    def _extract_terms(raw: str) -> list[str]:
        return re.findall(r"[0-9A-Za-z_\u00C0-\u024F]+", raw.strip())

    def search_conversations(self, query: str, limit: int = 30) -> list[dict[str, Any]]:
        """Search across conversation titles and messages.

        Uses SQLite FTS5 prefix search first, then falls back to case-insensitive
        substring LIKE search so partial/mid-word queries also work reliably.
        """
        raw = query.strip()
        if not raw:
            return self.list_conversations(limit=limit)

        terms = self._extract_terms(raw)
        if not terms:
            terms = [raw]

        fts_q = " AND ".join(f'"{t}"*' for t in self._extract_terms(raw))
        results: list[dict[str, Any]] = []
        seen_convs: set[str] = set()

        with self._connect() as conn:
            # 1. Fast FTS5 search (handles multi-word, ranked by bm25)
            if fts_q:
                try:
                    fts_rows = conn.execute(
                        """
                        SELECT
                            f.conversation_id,
                            f.message_id,
                            f.title AS fts_title,
                            f.content AS fts_content,
                            bm25(messages_fts) AS score
                        FROM messages_fts f
                        WHERE messages_fts MATCH ?
                        ORDER BY score ASC
                        LIMIT 200
                        """,
                        (fts_q,),
                    ).fetchall()
                except sqlite3.OperationalError:
                    fts_rows = []

                for r in fts_rows:
                    cid = r["conversation_id"]
                    if cid in seen_convs:
                        continue
                    conv_row = conn.execute(
                        "SELECT * FROM conversations WHERE id = ?", (cid,)
                    ).fetchone()
                    if not conv_row:
                        continue
                    seen_convs.add(cid)
                    d = self._row_to_conv(conv_row)
                    msg_id = int(r["message_id"] or 0)
                    d["matched_message_id"] = msg_id
                    if msg_id > 0:
                        m_row = conn.execute(
                            "SELECT role, content, created_at FROM messages WHERE id = ?", (msg_id,)
                        ).fetchone()
                        d["matched_role"] = m_row["role"] if m_row else ""
                        d["snippet"] = _make_snippet(m_row["content"] if m_row else r["fts_content"], terms)
                    else:
                        d["matched_role"] = "title"
                        d["snippet"] = _make_snippet(d["title"], terms)
                    results.append(d)
                    if len(results) >= limit:
                        return results

            # 2. Substring LIKE fallback (catches mid-word matches, punctuation, symbols, etc.)
            like_clauses = " AND ".join("LOWER(m.content) LIKE ?" for _ in terms)
            like_params = [f"%{t.lower()}%" for t in terms]
            msg_rows = conn.execute(
                f"""
                SELECT m.id AS message_id, m.conversation_id, m.role, m.content, c.*
                FROM messages m
                JOIN conversations c ON c.id = m.conversation_id
                WHERE {like_clauses}
                ORDER BY c.updated_at DESC, m.id DESC
                LIMIT ?
                """,
                (*like_params, limit * 3),
            ).fetchall()

            for r in msg_rows:
                cid = r["conversation_id"]
                if cid in seen_convs:
                    continue
                seen_convs.add(cid)
                d = self._row_to_conv(r)
                d["matched_message_id"] = int(r["message_id"])
                d["matched_role"] = r["role"]
                d["snippet"] = _make_snippet(r["content"], terms)
                results.append(d)
                if len(results) >= limit:
                    return results

            title_clauses = " AND ".join("LOWER(title) LIKE ?" for _ in terms)
            title_rows = conn.execute(
                f"""
                SELECT * FROM conversations
                WHERE {title_clauses}
                ORDER BY updated_at DESC
                LIMIT ?
                """,
                (*like_params, limit),
            ).fetchall()

            for r in title_rows:
                cid = r["id"]
                if cid in seen_convs:
                    continue
                seen_convs.add(cid)
                d = self._row_to_conv(r)
                d["matched_message_id"] = 0
                d["matched_role"] = "title"
                d["snippet"] = _make_snippet(d["title"], terms)
                results.append(d)
                if len(results) >= limit:
                    return results

        return results

    # --- Usage Stats ---

    def get_usage_stats(self, days: int | None = None) -> dict[str, Any]:
        where = ""
        params: list[Any] = []
        if days is not None and days > 0:
            cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat(timespec="seconds")
            where = "WHERE created_at >= ?"
            params.append(cutoff)

        with self._connect() as conn:
            totals = conn.execute(
                f"""
                SELECT
                    COUNT(*) AS turns,
                    COALESCE(SUM(prompt_tokens), 0) AS prompt_tokens,
                    COALESCE(SUM(completion_tokens), 0) AS completion_tokens,
                    COALESCE(SUM(cost_usd), 0.0) AS cost_usd
                FROM usage_log
                {where}
                """,
                params,
            ).fetchone()

            by_model_rows = conn.execute(
                f"""
                SELECT
                    model,
                    COUNT(*) AS turns,
                    COALESCE(SUM(prompt_tokens), 0) AS prompt_tokens,
                    COALESCE(SUM(completion_tokens), 0) AS completion_tokens,
                    COALESCE(SUM(cost_usd), 0.0) AS cost_usd
                FROM usage_log
                {where}
                GROUP BY model
                ORDER BY cost_usd DESC, turns DESC
                """,
                params,
            ).fetchall()

            conv_count = conn.execute("SELECT COUNT(*) FROM conversations").fetchone()[0]

        return {
            "days": days,
            "conversations": conv_count,
            "turns": totals["turns"],
            "prompt_tokens": totals["prompt_tokens"],
            "completion_tokens": totals["completion_tokens"],
            "total_tokens": totals["prompt_tokens"] + totals["completion_tokens"],
            "cost_usd": round(float(totals["cost_usd"]), 6),
            "by_model": [
                {
                    "model": r["model"],
                    "turns": r["turns"],
                    "prompt_tokens": r["prompt_tokens"],
                    "completion_tokens": r["completion_tokens"],
                    "cost_usd": round(float(r["cost_usd"]), 6),
                }
                for r in by_model_rows
            ],
        }
