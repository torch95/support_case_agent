"""Persistent idempotency lock and hourly circuit breaker for alert deduplication.

In multi-instance Cloud Run deployments, replace the SQLite backend with an atomic
distributed store such as Firestore transactions or GCS ``ifGenerationMatch=0`` objects
so Pub/Sub at-least-once retries never create duplicate support cases.
"""

from __future__ import annotations

import sqlite3
import time
from pathlib import Path


class IdempotencyAndCircuitBreaker:
    """Prevents duplicate alert processing and ticket storms per GCP project."""

    def __init__(
        self,
        db_path: str = "./support_agent_idempotency.db",
        *,
        max_cases_per_hour: int = 5,
    ) -> None:
        self.db_path = db_path
        self.max_cases_per_hour = max_cases_per_hour
        if db_path != ":memory:":
            Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(db_path, check_same_thread=False)
        self._init_schema()

    def _init_schema(self) -> None:
        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS processed_alerts (
                idempotency_key TEXT PRIMARY KEY,
                project_id TEXT NOT NULL,
                incident_id TEXT NOT NULL,
                alert_state TEXT NOT NULL,
                created_at_epoch REAL NOT NULL
            )
            """
        )
        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS created_case_events (
                event_id INTEGER PRIMARY KEY AUTOINCREMENT,
                project_id TEXT NOT NULL,
                case_name TEXT NOT NULL,
                created_at_epoch REAL NOT NULL
            )
            """
        )
        self._conn.commit()

    def claim_alert_event(
        self,
        *,
        project_id: str,
        incident_id: str,
        alert_state: str,
        started_at_utc: str,
    ) -> bool:
        """Atomically claim an alert delivery key.

        Returns ``True`` if this is the first time seeing the event, or ``False`` if it
        is a duplicate Pub/Sub at-least-once delivery.
        """
        key = f"{project_id}|{incident_id}|{alert_state}|{started_at_utc}"
        try:
            self._conn.execute(
                """
                INSERT INTO processed_alerts (
                    idempotency_key, project_id, incident_id, alert_state, created_at_epoch
                ) VALUES (?, ?, ?, ?, ?)
                """,
                (key, project_id, incident_id, alert_state, time.time()),
            )
            self._conn.commit()
            return True
        except sqlite3.IntegrityError:
            return False

    def allow_new_case(self, project_id: str, *, now_epoch: float | None = None) -> bool:
        """Check hourly circuit breaker before opening a brand-new support case."""
        cutoff = (now_epoch or time.time()) - 3600.0
        row = self._conn.execute(
            """
            SELECT COUNT(*) FROM created_case_events
            WHERE project_id = ? AND created_at_epoch >= ?
            """,
            (project_id, cutoff),
        ).fetchone()
        return int(row[0]) < self.max_cases_per_hour

    def record_new_case(
        self,
        project_id: str,
        case_name: str,
        *,
        now_epoch: float | None = None,
    ) -> None:
        """Record a newly opened case against the project's hourly circuit breaker."""
        self._conn.execute(
            """
            INSERT INTO created_case_events (project_id, case_name, created_at_epoch)
            VALUES (?, ?, ?)
            """,
            (project_id, case_name, now_epoch or time.time()),
        )
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()
