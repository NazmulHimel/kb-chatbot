# ADR 0002: Vector store on SQLite (sqlite-vec + FTS5), behind a port

- Status: accepted
- Date: 2026-12-19

## Context

Retrieval needs dense KNN search (bge-m3, 1024 dimensions) and keyword search (BM25) for
hybrid ranking, filtered by `tenant_id` and by item kind (`chunk`, `verified_answer`,
`schema`, `sql_example`). Version 1 runs on one Windows PC with no database server.

## Decision

- Use one SQLite file (`settings.vector.sqlite_path`) with:
  - `vector_items`: one row per indexed item; its integer `rowid` keys both indexes;
  - `chunk_vectors`: a sqlite-vec `vec0` table, cosine distance, with `tenant_id` and `kind`
    as metadata columns so filtering happens inside the KNN query;
  - `chunk_fts`: an FTS5 table for BM25, tokenizer
    `unicode61 remove_diacritics 0 categories 'L* N* Co M*'` so Bangla vowel signs stay part
    of words.
- Writes for one batch run in a single `BEGIN IMMEDIATE` transaction; blocking `sqlite3` calls
  run in `asyncio.to_thread`.
- `infrastructure/vector/sqlite_vec_store.py` is the **only** module that imports
  `sqlite_vec`. Use cases see only `VectorStorePort`.
- The vector file is separate from the app database, which Alembic manages; the store creates
  its own tables on start-up (virtual tables are not something Alembic autogenerates).

## Consequences

- No extra service to install; backups are file copies.
- KNN is brute force inside `vec0`: fine up to roughly a million chunks per file on this PC.
- Single writer: ingestion must batch writes, which the store already does.
- Moving to PostgreSQL + pgvector (HNSW index, `tsvector` for keywords) means adding a
  `PgVectorStore` that implements `VectorStorePort` and switching it in `core/container.py`.
