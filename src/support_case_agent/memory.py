"""Persistent session state, durable memory storage, and async memory consolidation.

- Session history uses ADK ``DatabaseSessionService`` (SQLite locally, Postgres in Cloud Run).
- Long-term semantic/keyword memory uses a dedicated SQLite store with active PII redaction.
- Expensive memory summarization/consolidation executes asynchronously via ``asyncio.Queue``
  so user-facing turns never block on background writes.
"""

from __future__ import annotations

import asyncio
import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .pii_redaction import PiiRedactor


@dataclass(frozen=True)
class MemoryEntry:
    """A durable, PII-redacted long-term memory entry."""

    memory_id: int
    user_id: str
    session_id: str
    summary: str
    tags: list[str]
    created_at_utc: str


class PersistentMemoryStore:
    """Durable SQLite memory archive with mandatory PII scrubbing before persistence."""

    def __init__(
        self,
        db_path: str = "./support_agent_memory.db",
        *,
        redactor: PiiRedactor | None = None,
    ) -> None:
        self.db_path = db_path
        self._redactor = redactor or PiiRedactor()
        if db_path != ":memory:":
            Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS long_term_memories (
                memory_id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id TEXT NOT NULL,
                session_id TEXT NOT NULL,
                summary TEXT NOT NULL,
                tags_json TEXT NOT NULL,
                created_at_utc TEXT NOT NULL
            )
            """
        )
        self._conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_memories_user
            ON long_term_memories (user_id, created_at_utc DESC)
            """
        )
        self._conn.commit()

    def save_memory(
        self,
        *,
        user_id: str,
        session_id: str,
        summary: str,
        tags: list[str] | None = None,
    ) -> MemoryEntry:
        """Scrub PII and persist a consolidated memory summary."""
        clean_summary = self._redactor.redact_text(summary).text
        clean_tags = sorted({tag.strip().lower() for tag in (tags or []) if tag.strip()})
        created_at = datetime.now(timezone.utc).isoformat()
        cursor = self._conn.execute(
            """
            INSERT INTO long_term_memories (user_id, session_id, summary, tags_json, created_at_utc)
            VALUES (?, ?, ?, ?, ?)
            """,
            (user_id, session_id, clean_summary, json.dumps(clean_tags), created_at),
        )
        self._conn.commit()
        return MemoryEntry(
            memory_id=int(cursor.lastrowid),
            user_id=user_id,
            session_id=session_id,
            summary=clean_summary,
            tags=clean_tags,
            created_at_utc=created_at,
        )

    def search_memories(
        self,
        *,
        user_id: str,
        query: str,
        limit: int = 5,
    ) -> list[MemoryEntry]:
        """Retrieve relevant historical memories for a user ordered by recency."""
        tokens = [tok.lower() for tok in query.split() if len(tok) >= 2]
        rows = self._conn.execute(
            """
            SELECT memory_id, user_id, session_id, summary, tags_json, created_at_utc
            FROM long_term_memories
            WHERE user_id = ?
            ORDER BY memory_id DESC
            LIMIT 50
            """,
            (user_id,),
        ).fetchall()

        matches: list[tuple[int, MemoryEntry]] = []
        for row in rows:
            tags = json.loads(row["tags_json"])
            haystack = f"{row['summary']} {' '.join(tags)}".lower()
            score = sum(1 for tok in tokens if tok in haystack) if tokens else 1
            if score > 0:
                entry = MemoryEntry(
                    memory_id=int(row["memory_id"]),
                    user_id=str(row["user_id"]),
                    session_id=str(row["session_id"]),
                    summary=str(row["summary"]),
                    tags=tags,
                    created_at_utc=str(row["created_at_utc"]),
                )
                matches.append((score, entry))
        matches.sort(key=lambda pair: (pair[0], pair[1].memory_id), reverse=True)
        return [entry for _, entry in matches[:limit]]

    def close(self) -> None:
        self._conn.close()


class AsyncMemoryConsolidationWorker:
    """Background worker that consolidates session turns without blocking the UI."""

    def __init__(
        self,
        store: PersistentMemoryStore,
        *,
        max_queue_size: int = 256,
    ) -> None:
        self.store = store
        self._queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue(
            maxsize=max_queue_size
        )
        self._task: asyncio.Task[None] | None = None
        self.processed_count = 0

    def start(self) -> None:
        """Start the background asyncio consumer if not already running."""
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._run(), name="memory-consolidation-worker")

    async def enqueue(
        self,
        *,
        user_id: str,
        session_id: str,
        events: list[str],
        tags: list[str] | None = None,
    ) -> None:
        """Schedule memory consolidation asynchronously and return immediately."""
        self.start()
        job = {
            "user_id": user_id,
            "session_id": session_id,
            "events": list(events),
            "tags": list(tags or []),
        }
        await self._queue.put(job)

    def _consolidate_events(self, events: list[str]) -> str:
        """Compact raw conversational turns into a concise durable digest."""
        non_empty = [line.strip() for line in events if line and line.strip()]
        if not non_empty:
            return "Empty interaction."
        # Keep key head/tail turns to stay compact without losing root cause or resolution.
        if len(non_empty) <= 4:
            return " | ".join(non_empty)
        digest = non_empty[:2] + [f"... ({len(non_empty) - 4} intermediate turns compacted) ..."] + non_empty[-2:]
        return " | ".join(digest)

    async def _run(self) -> None:
        while True:
            job = await self._queue.get()
            try:
                if job is None:
                    return
                summary = self._consolidate_events(job["events"])
                # Run SQLite persistence in a worker thread so the event loop stays responsive.
                await asyncio.to_thread(
                    self.store.save_memory,
                    user_id=job["user_id"],
                    session_id=job["session_id"],
                    summary=summary,
                    tags=job["tags"],
                )
                self.processed_count += 1
            finally:
                self._queue.task_done()

    async def drain(self) -> None:
        """Wait until all queued consolidation jobs finish."""
        await self._queue.join()

    async def stop(self) -> None:
        """Flush queued jobs and terminate the background task cleanly."""
        if self._task is not None and not self._task.done():
            await self._queue.put(None)
            await self._task


def create_database_session_service(db_url: str):
    """Build an ADK ``DatabaseSessionService`` backed by SQLite or PostgreSQL."""
    from google.adk.sessions import DatabaseSessionService

    return DatabaseSessionService(db_url=db_url)
