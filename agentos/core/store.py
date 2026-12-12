"""SQLite persistence for the audit log, approvals and long-term memory."""

from __future__ import annotations

import json
import sqlite3
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS audit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL,
    actor TEXT NOT NULL,
    agent TEXT NOT NULL,
    action TEXT NOT NULL,
    instruction TEXT NOT NULL,
    reason TEXT NOT NULL,
    risk INTEGER NOT NULL,
    decision TEXT NOT NULL,
    result TEXT NOT NULL,
    files_modified TEXT NOT NULL,
    database_changes TEXT NOT NULL,
    rollback_id TEXT,
    details TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS approvals (
    id TEXT PRIMARY KEY,
    created_at TEXT NOT NULL,
    resolved_at TEXT,
    status TEXT NOT NULL,
    instruction TEXT NOT NULL,
    agent TEXT NOT NULL,
    action TEXT NOT NULL,
    params TEXT NOT NULL,
    risk INTEGER NOT NULL,
    reason TEXT NOT NULL,
    resolved_by TEXT
);

CREATE TABLE IF NOT EXISTS memory (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL,
    namespace TEXT NOT NULL,
    key TEXT NOT NULL,
    value TEXT NOT NULL,
    UNIQUE (namespace, key)
);

CREATE TABLE IF NOT EXISTS system_state (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS conversations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL,
    role TEXT NOT NULL,
    content TEXT NOT NULL
);
"""


class Store:
    """Thin, thread-safe wrapper around a single SQLite database file."""

    def __init__(self, path: Path) -> None:
        self._path = path
        self._lock = threading.Lock()
        path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as conn:
            conn.executescript(SCHEMA)

    @property
    def path(self) -> Path:
        return self._path

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            conn = sqlite3.connect(self._path)
            conn.row_factory = sqlite3.Row
            try:
                yield conn
                conn.commit()
            finally:
                conn.close()

    def execute(self, sql: str, params: tuple[Any, ...] = ()) -> int:
        with self.connect() as conn:
            cursor = conn.execute(sql, params)
            return int(cursor.lastrowid or 0)

    def execute_rowcount(self, sql: str, params: tuple[Any, ...] = ()) -> int:
        """Run a statement and return how many rows it changed."""
        with self.connect() as conn:
            cursor = conn.execute(sql, params)
            return int(cursor.rowcount)

    def get_state(self, key: str, default: str | None = None) -> str | None:
        """Read a persisted runtime flag (for example the current permission level)."""
        rows = self.query("SELECT value FROM system_state WHERE key = ?", (key,))
        return rows[0]["value"] if rows else default

    def set_state(self, key: str, value: str) -> None:
        """Persist a runtime flag so it survives a process restart."""
        self.execute(
            """
            INSERT INTO system_state (key, value, updated_at) VALUES (?, ?, ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value,
                                          updated_at = excluded.updated_at
            """,
            (key, value, datetime.now(timezone.utc).isoformat(timespec="seconds")),
        )

    def query(self, sql: str, params: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
        with self.connect() as conn:
            return [dict(row) for row in conn.execute(sql, params)]


def dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def loads(value: str) -> Any:
    return json.loads(value)
