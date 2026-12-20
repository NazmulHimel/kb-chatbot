"""VectorStorePort on SQLite: sqlite-vec (KNN) + FTS5 (BM25) in one database file.

This is the only module that knows about sqlite-vec. A ``PgVectorStore`` implementing the
same port can replace it without touching use cases (see docs/adr/0002-vector-store.md).

Layout (one SQLite file, ``settings.vector.sqlite_path``):

* ``vector_items``  - one row per indexed item; its integer ``rowid`` keys the two indexes.
* ``chunk_vectors`` - ``vec0`` virtual table (cosine distance) with ``tenant_id`` and ``kind``
  metadata columns, so KNN is filtered inside the index.
* ``chunk_fts``     - FTS5 table for BM25; the tokenizer keeps combining marks so Bangla
  words stay whole.

sqlite3 calls are blocking, so every public method runs them in ``asyncio.to_thread``.
"""

from __future__ import annotations

import asyncio
import json
import re
import sqlite3
import threading
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, TypeVar

import sqlite_vec

from kbbot.core.errors import ValidationFailed
from kbbot.domain.models import KnowledgeKind, VectorHit, VectorRecord, freeze

T = TypeVar("T")

# Latin/digits plus the Bengali block (vowel signs included, danda excluded).
_TOKEN = re.compile(r"[\w\u0980-\u09FF]+", re.UNICODE)
_FTS_TOKENIZER = "unicode61 remove_diacritics 0 categories 'L* N* Co M*'"


def fts_query(text: str) -> str | None:
    """Turn free text into a safe FTS5 query: quoted terms joined by OR."""
    terms = dict.fromkeys(t.lower() for t in _TOKEN.findall(text))
    if not terms:
        return None
    return " OR ".join('"' + t.replace('"', '""') + '"' for t in terms)


class SqliteVecStore:
    """Hybrid vector/keyword store backed by sqlite-vec and FTS5."""

    def __init__(self, path: Path | str, dim: int) -> None:
        self._path = str(path)
        self._dim = dim
        self._lock = threading.Lock()
        self._conn: sqlite3.Connection | None = None

    # ------------------------------------------------------------------ lifecycle

    async def initialize(self) -> None:
        """Open the database, load sqlite-vec and create tables if missing."""
        await asyncio.to_thread(self._initialize)

    async def close(self) -> None:
        """Close the connection."""
        await asyncio.to_thread(self._close)

    def _initialize(self) -> None:
        with self._lock:
            if self._conn is not None:
                return
            if self._path != ":memory:":
                Path(self._path).parent.mkdir(parents=True, exist_ok=True)
            conn = sqlite3.connect(self._path, check_same_thread=False, isolation_level=None)
            conn.enable_load_extension(True)
            sqlite_vec.load(conn)
            conn.enable_load_extension(False)
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA busy_timeout=5000")
            conn.executescript(
                f"""
                CREATE TABLE IF NOT EXISTS vector_items (
                    rowid INTEGER PRIMARY KEY AUTOINCREMENT,
                    item_id TEXT NOT NULL UNIQUE,
                    tenant_id TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    document_id TEXT,
                    text TEXT NOT NULL,
                    metadata TEXT NOT NULL DEFAULT '{{}}',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS ix_vector_items_tenant_document
                    ON vector_items (tenant_id, document_id);
                CREATE VIRTUAL TABLE IF NOT EXISTS chunk_vectors USING vec0(
                    embedding float[{self._dim}] distance_metric=cosine,
                    tenant_id text,
                    kind text
                );
                CREATE VIRTUAL TABLE IF NOT EXISTS chunk_fts USING fts5(
                    text, tokenize="{_FTS_TOKENIZER}"
                );
                """
            )
            self._conn = conn

    def _close(self) -> None:
        with self._lock:
            if self._conn is not None:
                self._conn.close()
                self._conn = None

    async def _run(self, fn: Callable[[sqlite3.Connection], T]) -> T:
        if self._conn is None:
            await self.initialize()

        def call() -> T:
            with self._lock:
                assert self._conn is not None
                return fn(self._conn)

        return await asyncio.to_thread(call)

    # ------------------------------------------------------------------ writes

    async def upsert(self, records: Sequence[VectorRecord]) -> None:
        """Insert or replace records by id, all in one transaction."""
        for record in records:
            if len(record.embedding) != self._dim:
                raise ValidationFailed(
                    f"Embedding has {len(record.embedding)} dimensions, expected {self._dim}"
                )
        if records:
            await self._run(lambda conn: self._upsert(conn, records))

    @staticmethod
    def _upsert(conn: sqlite3.Connection, records: Sequence[VectorRecord]) -> None:
        now = datetime.now(UTC).isoformat()
        with _transaction(conn):
            for r in records:
                existing = conn.execute(
                    "SELECT rowid FROM vector_items WHERE item_id = ?", (r.id,)
                ).fetchone()
                metadata = json.dumps(dict(r.metadata), ensure_ascii=False, default=str)
                if existing:
                    rowid = int(existing[0])
                    conn.execute(
                        "UPDATE vector_items SET tenant_id=?, kind=?, document_id=?, text=?,"
                        " metadata=?, updated_at=? WHERE rowid=?",
                        (r.tenant_id, r.kind.value, r.document_id, r.text, metadata, now, rowid),
                    )
                    conn.execute("DELETE FROM chunk_vectors WHERE rowid = ?", (rowid,))
                    conn.execute("DELETE FROM chunk_fts WHERE rowid = ?", (rowid,))
                else:
                    cursor = conn.execute(
                        "INSERT INTO vector_items (item_id, tenant_id, kind, document_id, text,"
                        " metadata, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                        (
                            r.id,
                            r.tenant_id,
                            r.kind.value,
                            r.document_id,
                            r.text,
                            metadata,
                            now,
                            now,
                        ),
                    )
                    assert cursor.lastrowid is not None
                    rowid = cursor.lastrowid
                conn.execute(
                    "INSERT INTO chunk_vectors (rowid, embedding, tenant_id, kind)"
                    " VALUES (?, ?, ?, ?)",
                    (
                        rowid,
                        sqlite_vec.serialize_float32(list(r.embedding)),
                        r.tenant_id,
                        r.kind.value,
                    ),
                )
                conn.execute("INSERT INTO chunk_fts (rowid, text) VALUES (?, ?)", (rowid, r.text))

    async def delete_by_document(
        self, tenant_id: str, document_id: str, *, keep_ids: Sequence[str] = ()
    ) -> int:
        """Delete every item of a document except ``keep_ids`` (one transaction)."""
        where = "tenant_id = ? AND document_id = ?"
        params: tuple[str, ...] = (tenant_id, document_id)
        if keep_ids:
            # Only "?" placeholders are interpolated; every value is a bound parameter.
            where += f" AND item_id NOT IN ({','.join('?' * len(keep_ids))})"
            params = (*params, *keep_ids)
        return await self._run(lambda conn: self._delete_where(conn, where, params))

    async def delete_ids(self, tenant_id: str, ids: Sequence[str]) -> int:
        """Delete items by id."""
        if not ids:
            return 0
        placeholders = ",".join("?" * len(ids))
        return await self._run(
            lambda conn: self._delete_where(
                conn, f"tenant_id = ? AND item_id IN ({placeholders})", (tenant_id, *ids)
            )
        )

    async def list_ids(self, tenant_id: str, kind: KnowledgeKind) -> list[str]:
        """Ids of the tenant's items of one kind, sorted."""

        def query(conn: sqlite3.Connection) -> list[str]:
            rows = conn.execute(
                "SELECT item_id FROM vector_items WHERE tenant_id = ? AND kind = ? "
                "ORDER BY item_id",
                (tenant_id, kind.value),
            )
            return [str(row[0]) for row in rows]

        return await self._run(query)

    @staticmethod
    def _delete_where(conn: sqlite3.Connection, where: str, params: Sequence[Any]) -> int:
        with _transaction(conn):
            rowids = [
                row[0]
                for row in conn.execute(f"SELECT rowid FROM vector_items WHERE {where}", params)  # noqa: S608
            ]
            for rowid in rowids:
                conn.execute("DELETE FROM chunk_vectors WHERE rowid = ?", (rowid,))
                conn.execute("DELETE FROM chunk_fts WHERE rowid = ?", (rowid,))
                conn.execute("DELETE FROM vector_items WHERE rowid = ?", (rowid,))
        return len(rowids)

    # ------------------------------------------------------------------ reads

    async def search_vector(
        self,
        query_vec: Sequence[float],
        tenant_id: str,
        kinds: Sequence[KnowledgeKind],
        k: int,
    ) -> list[VectorHit]:
        """KNN by cosine distance; ``score = 1 - distance`` (higher is better)."""
        if len(query_vec) != self._dim:
            raise ValidationFailed(f"Query vector must have {self._dim} dimensions")
        if not kinds or k <= 0:
            return []
        kind_values = [kind.value for kind in kinds]
        placeholders = ",".join("?" * len(kind_values))
        # Only "?" placeholders are interpolated; every value is a bound parameter.
        sql = (
            "SELECT i.item_id, i.kind, i.document_id, i.text, i.metadata, v.distance"  # noqa: S608
            " FROM chunk_vectors v JOIN vector_items i ON i.rowid = v.rowid"
            " WHERE v.embedding MATCH ? AND v.k = ? AND v.tenant_id = ?"
            f" AND v.kind IN ({placeholders})"
            " ORDER BY v.distance"
        )
        params = (_blob(query_vec), k, tenant_id, *kind_values)
        rows = await self._run(lambda conn: conn.execute(sql, params).fetchall())
        return [_hit(row, 1.0 - float(row[5])) for row in rows]

    async def search_keyword(
        self,
        query: str,
        tenant_id: str,
        kinds: Sequence[KnowledgeKind],
        k: int,
    ) -> list[VectorHit]:
        """BM25 full-text search; ``score = -bm25`` (higher is better)."""
        match = fts_query(query)
        if match is None or not kinds or k <= 0:
            return []
        kind_values = [kind.value for kind in kinds]
        placeholders = ",".join("?" * len(kind_values))
        # Only "?" placeholders are interpolated; every value is a bound parameter.
        sql = (
            "SELECT i.item_id, i.kind, i.document_id, i.text, i.metadata,"  # noqa: S608
            " bm25(chunk_fts) AS rank"
            " FROM chunk_fts JOIN vector_items i ON i.rowid = chunk_fts.rowid"
            f" WHERE chunk_fts MATCH ? AND i.tenant_id = ? AND i.kind IN ({placeholders})"
            " ORDER BY rank LIMIT ?"
        )
        params = (match, tenant_id, *kind_values, k)
        rows = await self._run(lambda conn: conn.execute(sql, params).fetchall())
        return [_hit(row, -float(row[5])) for row in rows]


def _blob(vector: Sequence[float]) -> bytes:
    return bytes(sqlite_vec.serialize_float32(list(vector)))


def _hit(row: Sequence[Any], score: float) -> VectorHit:
    return VectorHit(
        id=row[0],
        kind=KnowledgeKind(row[1]),
        document_id=row[2],
        text=row[3],
        metadata=freeze(json.loads(row[4])),
        score=score,
    )


class _transaction:  # noqa: N801 - used like a function: ``with _transaction(conn):``
    """BEGIN IMMEDIATE ... COMMIT, or ROLLBACK on error (autocommit connection)."""

    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn

    def __enter__(self) -> None:
        self._conn.execute("BEGIN IMMEDIATE")

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        self._conn.execute("ROLLBACK" if exc_type else "COMMIT")
