"""SQLite manifest tracks documents separately from Hermes long-term memory."""

from __future__ import annotations

import json
from pathlib import Path
import sqlite3
from typing import Any

from hermes_constants import get_hermes_home


def manifest_path() -> Path:
    return get_hermes_home() / "plugins" / "knowledge-base" / "manifest.sqlite3"


class Manifest:
    def __init__(self, path: Path | None = None) -> None:
        self.path = path or manifest_path()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path)
        connection.row_factory = sqlite3.Row
        return connection

    def _init_db(self) -> None:
        with self._connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS state (key TEXT PRIMARY KEY, value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS documents (
                    document_id TEXT PRIMARY KEY, source_path TEXT NOT NULL,
                    source_id TEXT NOT NULL, content_hash TEXT NOT NULL, status TEXT NOT NULL,
                    chunk_count INTEGER NOT NULL DEFAULT 0, error TEXT, updated_at TEXT NOT NULL,
                    ingestion_version TEXT NOT NULL, scope TEXT NOT NULL,
                    UNIQUE(scope, source_path)
                );
                CREATE TABLE IF NOT EXISTS chunks (
                    chunk_id TEXT PRIMARY KEY, document_id TEXT NOT NULL,
                    chunk_index INTEGER NOT NULL, metadata TEXT NOT NULL,
                    FOREIGN KEY(document_id) REFERENCES documents(document_id)
                );
                CREATE INDEX IF NOT EXISTS chunks_document_idx ON chunks(document_id);
                CREATE TABLE IF NOT EXISTS pending_deletions (
                    scope TEXT NOT NULL, document_id TEXT NOT NULL, chunk_id TEXT NOT NULL,
                    created_at TEXT NOT NULL, PRIMARY KEY(scope, document_id, chunk_id)
                );
                CREATE INDEX IF NOT EXISTS pending_deletions_document_idx
                    ON pending_deletions(scope, document_id);
            """)

    def get_state(self, key: str) -> str | None:
        with self._connect() as db:
            row = db.execute("SELECT value FROM state WHERE key = ?", (key,)).fetchone()
        return str(row["value"]) if row else None

    def set_state(self, key: str, value: str) -> None:
        with self._connect() as db:
            db.execute("INSERT INTO state(key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value", (key, value))

    def document(self, reference: str, *, scope: str) -> dict[str, Any] | None:
        with self._connect() as db:
            row = db.execute(
                "SELECT * FROM documents WHERE scope = ? AND (document_id = ? OR source_id = ? OR source_path = ?)",
                (scope, reference, reference, reference),
            ).fetchone()
        return dict(row) if row else None

    def list_documents(self, *, scope: str) -> list[dict[str, Any]]:
        with self._connect() as db:
            rows = db.execute("SELECT * FROM documents WHERE scope = ? ORDER BY updated_at DESC", (scope,)).fetchall()
        return [dict(row) for row in rows]

    def upsert_document(self, record: dict[str, Any]) -> None:
        with self._connect() as db:
            db.execute("""
                INSERT INTO documents(document_id, source_path, source_id, content_hash, status, chunk_count, error, updated_at, ingestion_version, scope)
                VALUES (:document_id, :source_path, :source_id, :content_hash, :status, :chunk_count, :error, :updated_at, :ingestion_version, :scope)
                ON CONFLICT(document_id) DO UPDATE SET content_hash=excluded.content_hash, status=excluded.status,
                chunk_count=excluded.chunk_count, error=excluded.error, updated_at=excluded.updated_at,
                ingestion_version=excluded.ingestion_version, scope=excluded.scope
            """, record)

    def chunks_for(self, document_id: str) -> list[str]:
        with self._connect() as db:
            rows = db.execute("SELECT chunk_id FROM chunks WHERE document_id = ? ORDER BY chunk_index", (document_id,)).fetchall()
        return [str(row["chunk_id"]) for row in rows]

    def replace_chunks(self, document_id: str, chunks: list[tuple[str, int, dict[str, Any]]]) -> None:
        with self._connect() as db:
            db.execute("DELETE FROM chunks WHERE document_id = ?", (document_id,))
            db.executemany("INSERT INTO chunks(chunk_id, document_id, chunk_index, metadata) VALUES (?, ?, ?, ?)", [
                (chunk_id, document_id, index, json.dumps(metadata, ensure_ascii=False, separators=(",", ":")))
                for chunk_id, index, metadata in chunks
            ])

    def add_pending_deletions(self, *, scope: str, document_id: str, chunk_ids: list[str], created_at: str) -> None:
        if not chunk_ids:
            return
        with self._connect() as db:
            db.executemany(
                "INSERT OR IGNORE INTO pending_deletions(scope, document_id, chunk_id, created_at) VALUES (?, ?, ?, ?)",
                [(scope, document_id, chunk_id, created_at) for chunk_id in chunk_ids],
            )

    def pending_deletions(self, *, scope: str, document_id: str) -> list[str]:
        with self._connect() as db:
            rows = db.execute(
                "SELECT chunk_id FROM pending_deletions WHERE scope = ? AND document_id = ? ORDER BY chunk_id",
                (scope, document_id),
            ).fetchall()
        return [str(row["chunk_id"]) for row in rows]

    def clear_pending_deletions(self, *, scope: str, document_id: str, chunk_ids: list[str]) -> None:
        if not chunk_ids:
            return
        with self._connect() as db:
            db.executemany(
                "DELETE FROM pending_deletions WHERE scope = ? AND document_id = ? AND chunk_id = ?",
                [(scope, document_id, chunk_id) for chunk_id in chunk_ids],
            )

    def forget_document(self, document_id: str) -> None:
        with self._connect() as db:
            db.execute("DELETE FROM pending_deletions WHERE document_id = ?", (document_id,))
            db.execute("DELETE FROM chunks WHERE document_id = ?", (document_id,))
            db.execute("DELETE FROM documents WHERE document_id = ?", (document_id,))
