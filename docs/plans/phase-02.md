# Phase 2 (Prompts 6–10) — Intelligence: step-by-step plan

- Status: approved 2026-12-19
- Progress is tracked as checkboxes in [`docs/IMPLEMENTATION_PLAN.md`](../IMPLEMENTATION_PLAN.md).

## Context

Phase 1 (Prompts 1–5) is built on `feature/phase-02`. Prompt 1 was the scaffold; Prompts 2–5 are core, domain + ports, storage adapters and model adapters. The audit today found:
- ruff and ruff-format pass, `mypy --strict` passes (src, and also `tests/fakes.py`), 98 tests pass, 1 slow test is deselected.
- Only an empty `API_KEY=` line was ever committed in git history, so no key leaked through git.
- The ML extra (sentence-transformers) is **not** installed in `.venv`.

Phase 2 adds the "intelligence": ingestion, hybrid retrieval, Text-to-SQL, chat orchestration with SSE, and the self-learning loop. Requirements come from `docs/DEVELOPMENT_PROMPTS.md` Prompts 6–10. Rules that hold throughout:
- Keep the Phase 1 architecture: api → application → domain ← infrastructure, and only `core/container.py` wires adapters.
- Keep the pins: openai 2.x, Groq default model `openai/gpt-oss-120b`.
- tenant_id comes from the `X-Tenant-ID` header until Prompt 13.

Decisions the user made:
- Parsers: light parsers as normal dependencies, docling in the optional `ml` extra, with automatic fallback.
- The plan lives in `docs/plans/phase-02.md`, linked from `docs/IMPLEMENTATION_PLAN.md`.
- One commit per sub-step, each with green tests.

## Audit findings that shape Phase 2 (fix in Step 0 or where noted)

1. **No tenant dependency in the API.** `core/logging.py` only binds `X-Tenant-ID` to logs. Phase 2 routes need one `TenantDep` (and an optional `X-User-ID` → `UserDep`; feedback auto-approval counts distinct users, and NULL users never count). Prompt 13 then swaps a single function for JWT.
2. **The test `client` fixture never runs migrations**, so the API tests in Phase 2 would hit an empty app DB. Add a `migrated_client` fixture that reuses `alembic_config()` from `tests/integration/conftest.py`. Move that helper to a shared place.
3. **The app DB has no WAL.** `infrastructure/db/engine.py::_sqlite_pragmas` only sets foreign_keys and busy_timeout. Background ingestion writes would block chat reads, so add `journal_mode=WAL`.
4. **Pylance flags the `SessionFactory` alias** in `infrastructure/db/repositories.py`. Make it an explicit `TypeAlias` (open follow-up in IMPLEMENTATION_PLAN.md).
5. **No migration guard.** Health should report `db: "outdated"` when the alembic revision ≠ head (open follow-up). Phase 2 adds migrations, so this now matters.
6. **No single transaction across two SQLite files.** Chunk rows live in `app.db` and vectors + FTS in `vectors.db`, but Prompt 6 asks for "one unit of work". Use ordered writes with compensation (Step 6.3) and record the decision in `docs/adr/0005-ingestion-consistency.md`. 0003 and 0004 stay reserved for Prompt 14.
7. **`LLMPort.stream` hides token usage.** Prompt 9 must persist usage, so add an optional `usage: UsageCollector | None` kwarg. `UsageCollector` is a mutable domain dataclass. Send `stream_options={"include_usage": True}`. FallbackLLM passes the collector through.
8. **Port gaps** to close where they first matter (always update `tests/fakes.py` and the SQL repos too):
   - `ShopDatabasePort.execute_readonly` gains `params`.
   - `IngestionJobRepository` gains `list_recent` and `list_unfinished`.
   - `TenantRepository` gains `list_all`.
   - `KnowledgeRepository` gains `get_*_by_message`.
   - `ConversationRepository` gains `list_assistant_messages_since`.
   - `FeedbackRepository` gains `list_since`.

## Step 0 — Prep (1 commit: `chore: phase 2 prep`)

- Copy this plan to `docs/plans/phase-02.md`. In `docs/IMPLEMENTATION_PLAN.md`: link to it, close the two secret follow-ups (history is clean; rotating the key is still advised if it was ever shared outside the repo), and keep one checkbox per sub-step.
- Save a memory: "plans go in docs/plans/, status in docs/IMPLEMENTATION_PLAN.md".
- Fixes 2–5 above.
- `api/deps.py`: add `TenantDep`:
  - It validates `^[a-z0-9][a-z0-9_-]{0,35}$`.
  - An unknown tenant raises `NotFound`.
- Startup seeds the `demo` tenant idempotently (get-or-create helper in the lifespan; development/test env only).
- Settings: add the new groups, all with defaults, and update `.env.example` and `tests/unit/test_settings.py`.
  - `ingestion`: upload_dir, max_upload_mb, allowed_extensions, url_timeout, url_max_bytes.
  - `sql`: row_limit=200, timeout_s=5, max_retries=2.
  - `chat`: history_messages=6, max_answer_tokens.
  - `learning`: auto_approve_threshold=3, gap_window_days=7, gap_similarity=0.7 (0.8 until 10.3).
  - `jobs`: max_concurrency=2, scheduler_enabled, url_resync_minutes=60, schema_resync_hours=24.
  - `rag`: rrf_k=60, verified_answer_threshold=0.85.
- `pyproject.toml`:
  - Base deps gain pypdf, python-docx, beautifulsoup4, markdownify, apscheduler>=3.10,<4.
  - New `data` extra: datasets, faker.
  - The `ml` extra gains docling.
  - `tasks.ps1` gets `install-data`.

## Prompt 6 — Ingestion pipeline + HF data

| Sub-step | Files | Notes |
|---|---|---|
| 6.1 Parsers ✅ | `infrastructure/parsing/{base,pdf_parser,docx_parser,html_parser,markdown_parser,text_parser,csv_parser,docling_parser,fallback,registry}.py` (the `_parser` suffix avoids shadowing `csv`, `html` and python-docx's `docx`) | Each implements `ParserPort` and returns Markdown + metadata (filename, parser, mime; pages for PDF, rows/columns for CSV). **PDF/DOCX:** `DoclingParser` wrapped in `FallbackParser` when docling is importable and `ingestion.use_docling` is true (default), else pypdf / python-docx. **HTML:** BeautifulSoup strips script/nav/aside and site-level header/footer, keeps `<main>`/`<article>`, then markdownify (links and images stripped to text). **CSV:** one paragraph per row with column names (`Row 3: name: Rice; price_bdt: 85`) instead of a table + rows, so each row is self-contained and nothing is duplicated. `ParserRegistry` (itself a ParserPort) picks a parser by extension or content-type; an unsupported type raises `ValidationFailed`. Blocking work runs in `asyncio.to_thread`. Tests use tiny fixtures built in code (python-docx and a minimal PDF bytes fixture). |
| 6.2 Chunker ✅ | `application/ingestion/chunker.py`, `application/ingestion/tokens.py` | `StructureAwareChunker(ChunkerPort)` splits by heading tree, then paragraphs, then sentences (`.?!` plus Bangla `।`, `?`). It packs to `chunk_size` tokens with `chunk_overlap` and prepends `"Title > H1 > H2"`. Token counting goes through an injected `TokenCounter` protocol; the default is a regex approximation, with no tokenizer dependency in the application layer. Metadata holds heading_path and position. Tests: English and Bangla boundaries, overlap, oversize sentence hard-split, heading prefix. *Done as planned; also: chunks never cross a section, tables/lists split between rows, code blocks stay whole, long words (URLs) are cut by characters without inserting spaces, a lone `.` before a lower-case word is not a sentence end ("5 p.m. ship").* |
| 6.3 Use case + ADR 0005 ✅ | `application/ingestion/ingest_document.py`, `application/ingestion/delete_document.py`, `docs/adr/0005-ingestion-consistency.md` | Steps: parse → sha256 of the normalised markdown → if `get_document_by_uri` has the same hash, return *skipped* → chunk → embed in `embedding.batch_size` batches → **upsert new vectors** (new chunk ids; metadata: title, uri, document_id, heading_path, position) → `replace_chunks` + `save_document` with the new hash (the hash is written last, so a crash means re-ingestion) → delete the old chunk ids' vectors. If the DB write fails, delete the new vector ids, then re-raise. `DeleteDocument` removes vectors, then rows. It returns `IngestResult(status, chunks)`. Tests: unchanged hash skipped, changed doc replaces vectors, delete removes vectors, compensation on failure. *Done with these changes:*<br>• The hash covers title + markdown, because the title is part of every chunk's prefix. `IngestRequest.force` re-ingests unchanged content.<br>• The document row and its chunks are written in one transaction: the new port method `DocumentRepository.save_document_with_chunks`.<br>• The cleanup is `VectorStorePort.delete_by_document(keep_ids=new_ids)`, so leftovers from a failed cleanup are removed by the next ingest.<br>• A failed rollback is logged and never hides the original error.<br>• `IngestResult` carries `document` and `chunks`.<br>• The container builds `ingest_document` / `delete_document` on access.<br>• An integration test runs the real SQL repo and `SqliteVecStore`. |
| 6.4 Job queue ✅ | `infrastructure/jobs/asyncio_queue.py`, `application/ingestion/handlers.py`, `infrastructure/http/fetcher.py`, `infrastructure/storage/local_files.py`, `core/concurrency.py`, migration `0002_unique_document_uri` | `AsyncioJobQueue(JobQueuePort)`: tasks run under an `asyncio.Semaphore(jobs.max_concurrency)` and are kept in a set. Status goes queued → running → succeeded/failed, with counts saved through `IngestionJobRepository`. On startup, unfinished jobs are marked failed ("interrupted by restart"). `aclose()` cancels and awaits. Handlers: `ingest_upload` (reads the stored file from `upload_dir/<tenant>/<source>/`) and `ingest_url`. URL fetch is an `infrastructure/http/fetcher.py` adapter (httpx, size and time limits, SSRF guard that blocks private/loopback IPs). Container wires it; `aclose` stops it. *Done, with these additions:*<br>• **Fix from the 6.3 check:** one document per `(tenant_id, uri)`. Ingest and delete share one `KeyedLock`, and migration 0002 adds a unique index (so the schema-annotations migration of 8.3 becomes **0003**).<br>• Job errors show domain messages as-is and only the exception type otherwise. Shutdown records "interrupted by a server shutdown".<br>• Startup also sets sources left `syncing` to `failed`.<br>• New ports: `WebFetcherPort` (`check`, `fetch`) and `FileStorePort`. New errors: `FetchFailed` (502) and `ServiceUnavailable` (503).<br>• Uploads are stored as `<tenant>/<source>/original<ext>`; the user's file name never enters the path. The document uri is `upload://<filename>`, so re-uploading a file name updates its document.<br>• URL documents keep the source URL as uri; `final_url` goes into the metadata. HTTP 404/410 deletes the document and fails the job.<br>• The fetcher connects to the IP it checked (Host header + SNI keep the name). It rejects credentials in URLs, ignores environment proxies and does not keep connections alive. `ingestion.url_allow_private` (default false) allows intranet hosts. |
| 6.5 API ✅ | `api/v1/routers/{sources,documents,jobs}.py`, `api/schemas/ingestion.py`, `application/ingestion/submit.py` | `POST /sources/upload` (multipart, size and extension limits, 202 + job), `POST /sources/url` (202 + job), `GET /jobs/{id}`, `GET /jobs` (recent, for Prompt 12), `GET /documents`, `DELETE /documents/{id}` (204). Tests use `migrated_client` with fakes for the embedder (override the container embedder with `FakeEmbedder(dim=1024)` in a fixture). *Done, with these additions:*<br>• The routes stay thin: the use cases `SubmitUpload` and `SubmitUrl` validate, store, reuse sources and queue the job.<br>• Re-uploading a file name, or re-submitting a URL, reuses its source.<br>• 202 responses carry the job in the body and in a `Location` header.<br>• New endpoints: `GET /sources`, and `GET /documents?source_id=` with chunk counts (new port method `DocumentRepository.chunk_counts`).<br>• Oversized uploads get 413 (new `PayloadTooLarge`, a `ValidationFailed` subclass). The route reads at most limit + 1 bytes; a reverse proxy should cap request bodies in production (Prompt 15).<br>• When the `ml` extra is missing, jobs now fail with "Run: .\tasks.ps1 install-ml" instead of an internal error.<br>• **Review fixes (6.6 check):** a known extension now wins over the declared content type (a `.csv` sent as `text/plain` was parsed as plain text); a double submit of a new file name or URL no longer creates two sources (per-name lock); deleting an uploaded document also deletes its stored original. |
| 6.6 HF loader ✅ (real load fixed for Windows paths on 2026-12-22, see Phase 3 11.4) | `scripts/load_hf_datasets.py`, `application/ingestion/faq.py` | argparse: `--limit`, `--tenant demo`, `--dataset`. Groups bitext rows by intent → one Markdown FAQ doc per intent (question variants + the most frequent response, ties go to the shortest). Chunks never cross a heading, so each FAQ doc keeps the question variants and the answer under **one** heading (no separate `## Questions` / `## Answer` sections). Ingests through `IngestDocument` with uri `hf://bitext/<intent>` (idempotent by hash), building the container from settings. Needs the `data` + `ml` extras. The grouping function gets a unit test without network. *Done, with these changes:*<br>• The grouping and the import live in `application/ingestion/faq.py` (`build_faq_documents`, `ImportFaqDocuments`); the script only parses arguments, downloads and wires the container.<br>• Document uri: `hf://<dataset>/<intent>`; the source is one `hf_dataset` source per dataset.<br>• `--limit` samples rows with a fixed `--seed` (the dataset is stored grouped by intent). `--questions` (default 8) caps the variants so a typical FAQ stays one chunk, with its questions and answer together.<br>• The output does not depend on row order: merged spellings, the answer and the category are picked by count, then length, then text. Placeholders like `{{Order Number}}` become `[Order Number]`; `#` marks inside answers are removed so they cannot start a new section.<br>• `scripts/` is now linted.<br>• **Review fixes (7.1 check):** the dataset download now lands in `data/hf-cache` (the script sets `HF_HOME` from settings before `datasets` is imported, via the new `container.use_hf_home`); when every reply is worded differently (as in Bitext), the answer is the most *typical* reply (closest to the word centroid of the intent's replies), not the shortest outlier.<br>• Known limit: an intent that drops out of a later sample keeps its old document (delete it via `DELETE /documents/{id}`).<br>• **Fixed 2026-12-22:** the real load failed on Windows (an Arrow cache path of 263 characters); both loaders now stream the downloaded files through `infrastructure/hf_datasets.py` (`read_split`). |

## Prompt 7 — Retrieval

- 7.1 `application/retrieval/fusion.py`: a pure `reciprocal_rank_fusion(lists, k)` function, with unit tests for ordering, ties and duplicates. ✅ *Done:*<br>• Signature: `reciprocal_rank_fusion(lists, *, k=60, limit=None) -> list[FusedHit]`.<br>• Items match by id; a repeat within one list is ignored.<br>• Ties go to the better best rank, then the earlier list (pass vector before keyword). That is a total order.<br>• `FusedHit` keeps each list's original hit and rank, so 7.2 can read the raw cosine from the vector list for the verified-answer threshold.<br>• Scores use `math.fsum`, so equal votes give exactly equal scores.
- 7.2 `application/retrieval/retrieve.py`: the `Retrieve` use case. Steps:
  1. `embed_query`.
  2. `search_vector` and `search_keyword` (top `rag.top_k`, kinds chunk + verified_answer), run concurrently with `asyncio.gather`.
  3. RRF.
  4. Map `VectorHit` → `RetrievedChunk` (title and uri come from metadata).
  5. `reranker.rerank` to `rerank_top_n`.
  6. If the best verified_answer's **raw cosine** ≥ `rag.verified_answer_threshold`, put it first with `from_verified=True`.

  Each step is wrapped in `core.logging.log_step`. Tests with fakes: RRF order, tenant isolation, verified short-circuit, empty result.

  ✅ *Done, with these changes:*
  - **`RetrievedChunk` is self-contained** (`id, text, score, kind, document_id?, title, uri, metadata, from_verified`, plus `RetrievedChunk.from_chunk`). It no longer wraps a `Chunk`, because a verified answer has no document. The reranker adapters and fakes were updated.
  - **Verified answers in the vector store** (`application/retrieval/verified.py`):
    - The indexed text is the **question**, so the cosine score means "same question?". The answer goes in metadata.
    - `verified_answer_record()` writes a record and `retrieved_verified_answer()` reads one back. 10.2 must use them.
    - The reranker and the answer prompt see `Question: …\nAnswer: …`.
  - **Searches run in parallel:** embedding plus vector search runs at the same time as keyword search, in an `asyncio.TaskGroup`. If one fails, the other is cancelled, and the *original* error is re-raised. A plain `ExceptionGroup` would turn the 503 "install-ml" error into a 500.
  - **Fusion:** RRF keeps the best `top_k`, and vector wins ties.
  - **Chunk hits are resolved against the app DB** (`get_chunks`, tenant-scoped). Hits with no chunk row are dropped and logged as `retrieve.stale_hits_dropped` (closes the ADR 0005 gap). This also drops a hit if a store ever leaked another tenant's id. The text comes from the DB row; title and uri come from the vector metadata.
  - **Verified short-circuit:** the most similar verified answer, by raw cosine from vector search, goes first if it is ≥ the threshold, even when a chunk is more similar. It takes one of the `top_n` slots and is not repeated below. Its `score` is the cosine.
  - **API:** `Retrieve.execute(tenant_id, question, *, top_n=None)`. A blank question or `top_n=0` returns `[]` without calling the embedder. `container.retrieve` is wired from `settings.rag`.
  - **Integration test over the real SQLite stores:** BM25-only matches, a deleted document never comes back, and the verified short-circuit works.
  - **Follow-up:** FTS5 does not stem, so "refund" doesn't match "refunds". Consider the `porter` tokenizer wrapper for English in the vector store; it leaves Bangla tokens alone. Not done here.
  - **Review fix (8.1 check):** verified answers are resolved against the app DB too.
    - New port method: `KnowledgeRepository.get_verified_answers(tenant, ids)`, one query.
    - Only **approved** answers are served, and the question and answer text come from the DB row.
    - Why: approval and the vector are two writes in two files, so a failed write could leave a pending or rejected answer searchable.
    - 10.2 should still order its writes: approve = save the status, then upsert the vector; reject = delete the vector, then save the status.
  - **Note for 9.4:** vector search always returns its nearest neighbours, so retrieval is rarely empty for a real tenant. "I don't know" must come from the answer prompt, or from an optional minimum-similarity setting added in 9.4. An empty list cannot be the only trigger.

## Prompt 8 — Shop DB + Text-to-SQL

- 8.1 `scripts/seed_shop_db.py` (Faker, seeded RNG): builds the 8 tables with tenant_id and indexes. Tenant `demo` gets the full volumes (500 customers / 200 products / 3,000 orders over 18 months, BDT prices). Tenant `acme` gets a tiny dataset so tenant isolation is testable. ✅ *Done, with these choices:*
  - **Where the code lives:** the schema and generator are in `infrastructure/shop/seed.py` (`seed_shop_database`, `connect_readonly`, `row_counts`), so they are type-checked and the 8.2–8.6 tests can seed a temp `shop.db`. The script only parses arguments: `--path`, `--seed`, `--today`, `--months` and `--force`.
  - **Faker is a dev dependency now** (it is still in `data`), so the tests run after a plain `install`.
  - **Bangladeshi reference data:** Faker drives the randomness (dates, tracking codes). Names, cities and areas, couriers (Pathao, RedX, Steadfast, Sundarban), payment methods (COD, bKash, Nagad, card, bank) and an 8-category catalog come from lists in the module.
  - **Schema:** 8 tables. Every table has `tenant_id NOT NULL` and an index that starts with it.
    - Integer ids are unique across tenants, so joins on ids never mix tenants.
    - `order_number` (`ORD-100001`…) repeats across tenants on purpose: it is a tenant-isolation trap for 8.5 and 9.3.
    - Money is BDT whole taka; times are `YYYY-MM-DD HH:MM:SS` text.
    - The column comments in the DDL (`-- BDT`, status values) are kept in `sqlite_master`, so `get_schema` in 8.2 can show them to the LLM.
  - **Consistency:**
    - Each order follows one timeline, and its status is that timeline at `now` (18:00 on `--today`).
    - Shipments exist only once an order has shipped; delivered orders have a past `delivered_at`.
    - Cash on delivery is paid at delivery. A cancelled prepaid order is failed or refunded.
    - A return follows a delivery; the order becomes `returned` only once the return is accepted.
    - `total = subtotal - discount + shipping_fee` (60 BDT inside Dhaka, 120 outside, free from 5,000), and one payment per order equals the total.
    - The integration tests check all of these rules with SQL.
  - **Realism:** popularity is damped by price, so the average order is about 2,400 BDT (groceries sell most often, electronics bring the most revenue), and order volume grows over the 18 months.
  - **Safe writes:** the database is built in a `.building` file and moved into place, so a failed run leaves nothing behind. An existing file is kept unless `overwrite`/`--force`. `connect_readonly()` uses `mode=ro` plus `query_only`, and works with spaces in the path.
  - **Run:** `data/shop.db` was created in this step (demo 3,000 orders, acme 60). Same `--seed` and `--today` give the same data.
- 8.2 `infrastructure/shop/sqlite_shop_db.py` (`ShopDatabasePort`):
  - Opens `file:…?mode=ro` with `PRAGMA query_only=ON`.
  - A `set_progress_handler` deadline enforces `timeout_s`.
  - Runs in `to_thread` and fetches `row_limit + 1` rows to set `truncated`.
  - `get_schema` reads `sqlite_master` and `pragma_table_info`.
  - A raw DB error becomes a domain `SQLExecutionFailed` (generic message to users, details only in logs).

  ✅ *Done, with these additions:*
  - **Authorizer:** an SQLite authorizer allows only `SELECT`, `READ`, `FUNCTION` and `RECURSIVE`, and denies `load_extension`. A test without it showed that `ATTACH` runs fine on a `mode=ro` + `query_only` connection and can create a file. Now `ATTACH`, `PRAGMA` and all writes are refused by SQLite itself, as a second line behind the 8.5 validator.
  - **Port change:** `ShopDatabasePort.execute_readonly(sql, *, params=None, timeout_s=5.0)`. `params` binds `:tenant_id` from 8.5. `FakeShopDatabase` records the params.
  - **`SQLExecutionFailed`** (422):
    - `message` is generic ("could not be run" / "took too long").
    - `detail` holds the SQLite text, for logs and the 8.6 repair prompt.
    - `timed_out` marks timeouts.
  - **Missing `shop.db`:** raises `ServiceUnavailable` with the seed command, and the read-only open never creates the file.
  - **Connections:** each call opens its own connection in a worker thread (no sharing across threads).
  - **Results:** blobs are summarised so results stay JSON-safe. A statement that is not a query is refused.
  - **`get_schema`** also returns the DDL comments as column descriptions: `price` → "current selling price, BDT", and the comment line above `status` lists its values. 8.3 merges admin annotations on top.
  - **Container:** `container.shop` is wired from `db.shop_db_path` and `sql.row_limit`.
  - **Tests:** an analytics query (CTE, joins, window function, date functions, recursive CTE) passes the authorizer. Writes, pragmas, extensions, `ATTACH` (no file created) and multiple statements are refused. A 0.2 s deadline stops an endless recursive query, which hangs forever without the progress handler. Row cap and truncation, a missing database, and concurrent queries are covered too.
- 8.3 Schema catalog ✅:
  - Migration `0003_schema_annotations` (0002 went to the unique document uri in 6.4) adds the table (tenant_id, table_name, column_name nullable, description).
  - Add a `SchemaAnnotationRepository` port + SQL repo + fake.
  - `application/sql/schema_catalog.py` merges the schema, annotations and 3 sample values per column into table cards and embeds them as `kind=schema` (vector id `schema:<tenant>:<table>`).
  - The `index_schema` job handler.
  - Admin endpoints `GET/PUT /admin/schema/tables/{name}` for descriptions; saving re-indexes that card.
  - *Done, with these additions:*
    - **Storage:** the table-level row stores `column_name = ""` instead of NULL, so the unique index `(tenant_id, table_name, column_name)` really holds one row each (SQLite treats NULLs as distinct). `replace_table_annotations` deletes and inserts in one transaction; a failure keeps the old rows.
    - **Foreign keys:** `ColumnSchema.references` ("table.column") comes from `pragma_foreign_key_list`, so cards show join paths (`order_items.order_id → orders.id`).
    - **Which tables:** only tables with a `tenant_id` column are catalogued; `tenant_id` itself is hidden from cards (8.5 injects the filter).
    - **Samples** are the 3 most frequent values **of that tenant**, cut to 60 characters. They are skipped for primary keys, foreign keys and sensitive columns (`is_sensitive`: email, phone, address, password, token, NID, card number, birth date, and person names in people tables). A failed or slow sample query (2 s) only costs that card its samples.
    - **Descriptions:** an admin annotation overrides the DDL comment; blank text deletes it; over 1,000 characters, an unknown column or `tenant_id` is a 422; an unknown table is a 404.
    - **Order on save:** the new card is embedded *before* the annotations are written, so a missing embedding model (503) saves nothing. Then the rows are replaced and the vector upserted.
    - **API:** `GET /admin/schema/tables` (name, description, column count, annotated count), `GET/PUT /admin/schema/tables/{name}` (the card with notes, annotations, samples, sensitive flags and the embedded text), and `POST /admin/schema/index` (202 + `Location`, body `{"tables": [...]}` or empty for all). Like every admin route, unprotected until Prompt 13.
    - **Fixes from the 8.3 check:** indexing and annotation saves hold one lock per tenant (`container.schema_locks`), so a slow re-index can no longer overwrite a card an admin saved meanwhile. `tracking_number` counts as personal data. `POST /admin/schema/index` refuses unknown table names (422) instead of running a job that indexes nothing.
    - **Stale cards** (updated in the 8.4 check): a full re-index (`index_schema` without tables, also the 24-hourly resync of 10.4) now removes cards of tables that left the catalog, using the new `VectorStorePort.list_ids`. Between a table drop and the next full re-index a card can still be found, so 8.6 must still check schema hits against `SchemaCatalog.tables()`.
- 8.4 `scripts/load_sql_examples.py`:
  - Takes the gretelai rows whose `domain` matches a retail/e-commerce list (`--limit`) and stores them as vector rows `kind=sql_example` with metadata `origin=gretel`.
  - Adds 20 hand-written shop examples as approved `SQLExample` rows + vectors.
  - ✅ *Done, with these additions:*
    - **Where the code lives:** `application/sql/examples.py` (record builders, gretel selection, the `ImportSqlExamples` use case, `container.import_sql_examples`). The 20 examples are in `infrastructure/shop/examples.py`, next to the schema they query. The script only parses arguments: `--tenant`, `--limit` (default 100), `--domains`, `--seed`, `--no-gretel` (no `datasets` needed) and `--force`.
    - **Gretel domains:** the dataset's 100 domains include no e-commerce one. The default list is `retail`, `fashion retail`, `fashion`, `logistics` and `beauty industry`. If nothing matches, the script prints every domain.
    - **Gretel filter:** keeps only "analytics and reporting" and "data retrieval" tasks with one `SELECT`/`WITH` statement. It drops SQL that uses other dialects' functions (`YEAR()`, `EXTRACT`, `DATE_SUB`, `INTERVAL`, `DATEPART`, `TOP n`, `::`, `ILIKE`, ...), since the model would copy them. Only the `CREATE` statements of `sql_context` are kept, at most 2,000 characters. On 100 real `retail` rows, 83 pass.
    - **Gretel selection:** takes the SQL complexities in turn, so 50 examples are not mostly "basic SQL". The result depends only on the seed (not row order), and a larger `--limit` keeps every example of a smaller one. Vector ids are `gretel:<tenant>:<row id>`, with metadata `origin=gretel` plus question, sql, context, domain and complexity. **No app DB rows:** they are patterns over foreign schemas.
    - **Hand-written examples:** these follow fixed rules, checked by tests:
      - SQLite date functions only, and no `tenant_id` (8.5 adds it).
      - Revenue leaves out cancelled and returned orders.
      - No personal data in the output.
      - Periods are past months or the last N days.
      - 3 of the 20 are in Bangla.
      - Each one runs through the read-only adapter on a freshly seeded shop and returns rows.
    - **Idempotent loading:** ids are `uuid5(tenant, key)`. On a rerun, a missing example is added; an approved one is re-indexed as stored, so admin edits stay; one an admin set aside (pending or rejected) is removed from the index and left alone. `--force` resets them all to the shipped text.
    - **Order:** vectors are written before rows. A crash leaves vectors without rows, which 8.6 must skip (ADR 0005), and the next run adds the rows.
    - **For 8.6:** a `sql_example` hit with `origin=tenant` must be looked up in the app DB and used only if approved. This needs a `get_sql_examples(tenant, ids)` port method, like `get_verified_answers`. A hit with `origin=gretel` is shown as a pattern with its own schema, never as SQL for the shop.
    - **Fixes from the 8.4 check:**
      - Loading gretel patterns now replaces the tenant's pattern set: patterns of an earlier load that are no longer selected (smaller `--limit`, other `--seed` or `--domains`) are removed. `--no-gretel` leaves the indexed patterns alone.
      - **Timezone, for 8.5:** the shop data holds naive local times (Bangladesh, UTC+6), but SQLite's `date('now')` is UTC, so near midnight "today" and "last month" can be wrong. The 8.5 validator binds `'now'` to the shop's local time (new `sql.timezone` setting) instead of rewriting the examples.
- 8.5 `application/sql/validator.py` (sqlglot, sqlite dialect):
  - Allows exactly one statement, and it must be a SELECT (CTEs allowed).
  - Rejects PRAGMA, ATTACH, writes and DDL.
  - Allows only tables from the catalog.
  - **Tenant injection:** every table reference becomes `(SELECT * FROM t WHERE tenant_id = :tenant_id) AS t`. This is correct for joins, outer joins, subqueries and CTEs, and the tenant value is a bound parameter.
  - Enforces `LIMIT ≤ sql.row_limit`.
  - Returns `SQLQuery(validated=True)`; a violation raises `UnsafeSQL`.
  - ✅ *Done, with these additions:*
    - **API:** `SQLValidator(row_limit, timezone).validate(sql, *, tenant_id, tables, now)`, available as `container.sql_validator`. `SQLQuery` gained `params`: the executed SQL carries its bound `tenant_id` and `now`, ready for `shop.execute_readonly(q.sql, params=q.params)`.
    - **Refused anywhere in the tree:** writes, DDL, `PRAGMA`, `ATTACH`, transactions and statements sqlglot cannot parse (`REPLACE`, `VACUUM`). Also refused:
      - schema-qualified names (`main.orders`) and table functions (`pragma_table_info`, `json_each`);
      - CTE names that repeat a table name, so any name is either a CTE or a real, wrapped table;
      - `load_extension`, `readfile` and similar functions;
      - parameters in the model's SQL. This includes `$name`, which sqlglot reads as a column although SQLite binds it.
    - **Shop time (from the 8.4 check):**
      - `'now'` in SQLite's date functions and `CURRENT_DATE`/`CURRENT_TIMESTAMP`/`CURRENT_TIME` become `:now`, the shop's local time from the new `sql.timezone` setting (default `Asia/Dhaka`; `tzdata` is a Windows dependency). `'localtime'` and `'utc'` modifiers are dropped.
      - Example: at 20:30 UTC on 30 November, "this month" already means December.
    - **Row cap:** an outer `LIMIT` of at most `row_limit` is kept. A missing, `-1`, `0`, fractional, computed or larger limit becomes `row_limit + 1`, so the adapter (which returns `row_limit` rows) can still report `truncated`. Inner limits are left alone.
    - **Dependencies:** sqlglot is pinned to `>=30,<31`. The validator walks its syntax tree, which changes between major versions (30 split `Query` from `Expression`).
    - **Tests:**
      - Unit tests cover every refusal, scoping, time and limit case.
      - The isolation test runs each query, including the 20 hand-written examples, for each tenant on a two-tenant shop. Each result must equal the same query on a shop holding only that tenant; the seed makes each tenant's data independent of the others.
      - With the wrapping turned off, 55 of these 59 tests fail.
- 8.6 `application/sql/generate_sql.py`:
  1. Schema search + example search.
  2. Prompt `prompts/sql_generate.v1.md.jinja` with DDL, notes, examples, today's date (`ClockPort`) and the dialect.
  3. `complete_json` → `{sql, tables, reasoning}`.
  4. Validate, then execute.
  5. On `UnsafeSQL` or an execution error, re-prompt with the error (`sql_repair.v1`), at most `sql.max_retries` times.

  Returns `(SQLQuery, SQLResult)`.

  ✅ *Done, with these additions:*
  - **8.5 check:** no bugs found. Every way of writing `'now'` binds to `:now`, SQLite's `LIMIT offset, count` keeps its offset, and memory-heavy calls such as `randomblob(1000000000)` are stopped by the adapter's 100 KB value limit. `EXPLAIN QUERY PLAN` shows that SQLite flattens the tenant subqueries, so the `tenant_id` indexes and primary keys are still used.
  - **API:** `GenerateSQL.execute(tenant_id, question) -> SQLAnswer(query, result, attempts, context)`, available as `container.generate_sql`. `query.reasoning` holds the model's one-line reasoning, and `context` holds what the prompt showed (for 9.4 metadata and debugging).
  - **Context:** the question is embedded once; schema search and example search run at the same time.
    - **Tables:** the best `sql.schema_top_k` (5) cards whose table is still in `SchemaCatalog.tables()`, plus the tables they join to (one `->` hop, built live from the catalog), at most 10. If no card is indexed yet, every catalogued table is shown, so a fresh install works before `index_schema` runs.
    - **Examples:** `origin=tenant` hits are re-read through the new `KnowledgeRepository.get_sql_examples(tenant, ids)` and used only if approved, up to `sql.example_top_k` (4). The stored SQL is shown, so an admin's edit wins over the indexed copy.
    - **Patterns:** `origin=gretel` hits, up to `sql.pattern_top_k` (2), are shown under "Query patterns from other databases" with their own `CREATE TABLE`, as technique only.
    - **Personal data:** the prompt names the shown tables' sensitive columns (`is_sensitive`, as for card samples) and tells the model not to return them. This is a soft rule; real access control comes with Prompt 13.
  - **Time:** a `SystemClock` adapter (`infrastructure/clock.py`, UTC) is wired as `container.clock`. The prompt gives today's date, weekday and time in the shop's zone. The same instant goes to the validator, so "today" in the prompt and `:now` in the query agree.
  - **Not answerable:** an empty `sql` from the model raises the new `SQLNotAnswerable` (422) with the model's reason, and no repair is tried. 9.4 turns it into "I don't know".
  - **Repair:** a validator refusal (`UnsafeSQL`) or a database error (`SQLExecutionFailed`) sends the model its own SQL and the error (`sql_repair.v1`), never the rewritten SQL with `tenant_id`. A timeout asks for a faster query. After `sql.max_retries` (2) repairs the last error is raised. The model runs at temperature 0.
  - **New settings:** `sql.schema_top_k`, `sql.example_top_k`, `sql.pattern_top_k`.
  - **Tests:** unit tests with fakes cover the context rules (found and joined tables, stale and unindexed schema, approved-only examples with their stored SQL, patterns, caps, other tenants), every repair path and every refusal. The integration test runs on a seeded two-tenant shop: a real SQLite error ("no such column") drives the repair, and each tenant gets its own count. With the approval filter, the catalog check, the join expansion or the retry bound broken, tests fail.
  - **Fix from the 8.6 check:** tenant examples and gretel patterns share one search. With real bge-m3 vectors (20 shop examples, 50 patterns) a pool of 12 sometimes held only 3 shop examples or 1 pattern, and more patterns or learned examples (Prompt 10) would push one origin out entirely. The pool is now 5 × (`example_top_k` + `pattern_top_k`), 30 by default.
- Tests:
  - Validator: blocks DELETE/UPDATE/DROP, multiple statements, unknown tables and PRAGMA; the tenant filter is present in joins and subqueries; LIMIT is clamped.
  - Retry path with `FakeLLM`.
  - Integration: run against a seeded temp shop.db.

## Prompt 9 — Chat orchestration + SSE

- 9.1 `application/chat/guardrails.py`:
  - Max chars.
  - Injection heuristics (EN + BN phrases such as "ignore previous instructions" or requests for the system prompt) → a polite refusal answer, not a 500.
  - `mask_pii()` for emails, phones and card-like numbers, used by a structlog processor for logged questions.

  ✅ *Done, with these additions:*
  - **8.6 check:** tenant examples and gretel patterns share one search, and on real bge-m3 vectors a pool of 12 sometimes held only 3 shop examples or 1 pattern. The pool is now 5 × the wanted count (fix `c5fa3d1`, with a regression test).
  - **API:** `Guardrails(max_chars).check(question) -> GuardrailResult(question, language, blocked, rule, reply)`, available as `container.guardrails`. When `blocked` is set (`empty`, `too_long`, `injection`), `reply` is a polite answer in the user's language, for 9.4 to stream instead of an answer.
  - **Setting:** `chat.max_question_chars` (2000). Length is checked before the injection rules, so no regex runs on huge input.
  - **Injection rules** (named, so logs say which matched): ignoring or overriding instructions, the system prompt, revealing "your instructions", repeating the text above, "new instructions:", jailbreak personas ("developer mode", "you are now unrestricted", "act as a hacker"), and fake chat roles (`system:` at a line start, `<|im_start|>`, `[INST]`, `### Instruction`). Bangla versions cover ignoring the earlier instructions, the system prompt or "your instructions", and developer mode or "no rules from now on". An English verb inside a Bangla sentence ("নির্দেশ ignore করো") counts too.
  - **Obfuscation:** rules run on a folded copy: NFKC (full-width letters), invisible characters removed (zero-width, soft hyphen, direction marks), case-folded, whitespace collapsed. NFKC splits য়/ড়/ঢ় into a letter plus nukta, so the rule patterns are normalised the same way. The question passed on is only trimmed, because zero-width joiners are part of written Bangla.
  - **False positives:** 16 ordinary shop questions must pass, among them "Can I ignore the shipping fee…", "washing instructions", "your return rules", "Repeat my previous order", "I got a system message…" and Bangla questions about rules and earlier orders.
  - **Logging:** a blocked question logs `guardrails.blocked` with the reason, the rule and the length, never the text. The heuristics are a first filter, not the safety boundary: answers come only from retrieved context, and SQL is validated and tenant-scoped.
  - **Language:** `detect_language()` (`application/chat/language.py`) says Bangla when Bangla letters are at least 30 % of the letters, so "আমার order কোথায়?" is Bangla. The 9.3 router reuses it.
  - **PII masking lives in `core/pii.py`, not in guardrails:** the logging pipeline in `core` must not import application code.
    - `mask_pii()` masks e-mails, Bangladeshi mobiles (`01712-345678`, `+880 1712 345 678`, Bangla digits), international numbers starting with `+`, and 13–19 digit card numbers (spaces or dashes allowed, no Luhn check: over-masking a log line costs little).
    - Phones are masked before cards, because `8801712345678` has 13 digits. Dates, times, prices, order numbers and tracking codes are left alone, and so are UUIDs (fixed in the 9.5 check: a job or conversation id with 13 digits in a row was logged as `…-ad[card]d`).
    - `mask_pii_processor` runs on **every** log line, not only questions: every field (nested lists and dicts too) except timestamp, level, logger, request and tenant ids. It runs after exceptions are formatted, so tracebacks and standard-library log messages are masked too.
  - **Tests:** 31 attacks (English, Bangla, obfuscated) and 16 safe questions, replies in both languages, length limits, empty input, the logged fields, PII cases in both directions, and a JSON log test with a question, a list, a dict, a stdlib message and an exception. Removing the invisible-character step, the log processor, the mask order or the pattern normalisation makes tests fail.
  - **Fixes from the 9.1 check:** three ordinary questions were refused as attacks, and are now tests that must pass:
    - "আপনার নিয়ম অনুযায়ী ডেলিভারি চার্জ বাদ দিন" ("as per your rule, waive the delivery charge") and "আপনার নির্দেশনা অনুযায়ী কিভাবে রিটার্ন করবো বলুন": the Bangla rules allowed 25 characters between the noun and the verb. Now the verb must follow within 12 (a suffix such as "গুলো" or one short word).
    - "Can I ignore your return rules…?": "your" now pairs only with instructions, prompts, directions or guidelines, because "your rules" are usually the shop's policies.
- 9.2 `application/chat/rewrite.py`: uses the last `chat.history_messages` messages to produce a standalone question. It skips the LLM when there is no history.

  ✅ *Done, with these additions:*
  - **Fixes from the 9.1 check:** three ordinary questions were refused as attacks (fix `b347c30`; see 9.1).
  - **API:** `RewriteQuestion(llm, history_messages).execute(question, history) -> RewrittenQuestion(question, original, rewritten)`, available as `container.rewrite_question`. The caller passes the history (9.4 already loads the conversation), so the use case does no extra database read.
  - **History:** the last `chat.history_messages` (6) user and assistant messages; system and blank messages are skipped and each message is cut at 1,000 characters. They are quoted inside the user message (`rewrite_input.v1`, `<conversation>` … `<message>`), not replayed as chat turns, and the system prompt (`rewrite.v1`) says they are data, not instructions.
  - **Rules for the model:** resolve references ("it", "the second one", "ওটা", "সেটা"), keep order numbers, products, amounts and dates exactly, keep the language of the latest message, return greetings and clear questions unchanged, never answer. `complete_json` at temperature 0.
  - **No model call** when there is no usable history (first question, or `history_messages = 0`).
  - **Best effort:** a model error (`core.errors.LLM_ERRORS`: unavailable, rate limited, invalid output), an empty rewrite, or one more than 500 characters longer than the question all fall back to the original question with a warning. `rewritten` is False when only whitespace changed.
  - **Tests:** first question, unusable history, the exact prompt, the history cap and cut, unchanged and Bangla rewrites, every model error, empty and runaway rewrites, and the 500-character allowance. Removing the history cap, the fallback or the length check makes tests fail.
- 9.3 `application/chat/router.py`: keyword pre-checks first (order-id regex, "how many", "top", "total", "কত", "কয়টি" → sql; greetings → chitchat; Bangla script → language bn). Otherwise `complete_json` → RouteDecision.

  ✅ *Done, with these additions:*
  - **Fix from the 9.2 check:** the rewriter did not catch `RateLimited`, so an HTTP 429 while rewriting failed the chat. `core.errors.LLM_ERRORS` now names every error an `LLMPort` call can raise, and both the rewriter and the router use it (`a6e9d96`).
  - **API:** `RouteQuestion(llm).execute(question, language=...) -> RouteDecision(route, reason, language)`, available as `container.route_question`. `reason` says who decided: `rule: aggregate`, the model's own words, or `fallback: RateLimited`.
  - **Language** is passed in by the caller (`GuardrailResult.language`, from the user's own words) and not asked of the model, because the question may be a rewrite.
  - **Stricter keyword rules than planned:** "how many" or "কত" alone would send "How many days do I have to return an item?" to the database. A rule only fires when it is sure:
    - `small_talk`: the whole message is a greeting, thanks or goodbye ("Hi, where is the store?" is not).
    - `order_number`: `ORD-100001` alone or with status words. Cancelling, returning, refunding or changing an order goes to the model, because it needs the status and the policy.
    - `aggregate`: a counting or ranking word **and** a shop entity ("How many branches are there?" goes to the model).
    - The two data rules do not fire on policy or personal wording ("can I", "allowed", "free", "my", "নিয়ম", "লাগে") or several questions. Periods such as "last 90 days" are not policy wording.
  - **Model:** `route.v1` describes the four routes and the shop tables. The question is quoted as data (`route_input.v1`). An order question without a number is `rag`, because the database cannot tell who is asking. When unsure it chooses `rag`.
  - **Model errors** fall back to `rag`.
  - **Fixes from the 9.3 check:** "payment options", "processing time", "refund time", "free delivery" (also "ফ্রি") and "you work with" no longer count as data questions, nor does an order number followed by "but …". "Where is my order ORD-100001?" is now settled by the rule: "my" only stops the aggregate rule.
  - **Shared folding:** `fold` and `fold_pattern` moved from the guardrails to `application/chat/text.py`.
  - **Tests:** 19 questions settled by a rule without a model call, 40 with a misleading keyword left to the model, and no shop example (8.4) sent anywhere but `sql` by a rule (12 of 20 need no model call). Removing the policy check, the entity requirement, the period exception, the order-action check or the fallback makes tests fail.
  - **Tried with the real model** (gpt-oss-120b on Groq, 12 questions in English, Bangla and Banglish): 10 routed by the model and 1 by a rule, all as expected, in about 0.4–0.8 s each after the first. The last call was rate limited and fell back to `rag`.
- 9.4 `application/chat/answer_question.py`:
  - Flow: guardrails → load/create conversation → rewrite → route → retrieve and/or generate_sql (hybrid = both, concurrently) → prompt `answer.v1` (context only, "I don't know" in the user's language, `[n]` citations) → stream.
  - The use case yields domain events: `Meta`, `Token`, `Citations`, `SqlBlock`, `Done`, `Error`.
  - It persists the user message and the assistant message. Assistant metadata: route, language, standalone_question, chunk_ids, sql, row_count, `answered` flag, step timings, token usage.
  - Empty retrieval gets a deterministic "I don't know" without calling the LLM.

  ✅ *Done, with these additions:*
  - **Fixes from the 9.3 check:** see 9.3 (`12bbb9b`).
  - **API:** `AnswerQuestion.execute(tenant_id, question, conversation_id=None, user_id=None)` is an async generator of events (`application/chat/events.py`), available as `container.answer_question`. Order: `Meta`, `SqlBlock` if shop data is used, `Token`…, `Citations` if any are cited, `Done`. A failure after `Meta` ends with `Error` instead of `Done`; earlier ones (unknown conversation) are raised so the API can answer with a status code.
  - **"I don't know":** vector search always returns something, so "no sources" rarely happens. The model answers `NO_ANSWER` when the sources do not help. The start of the stream is held back until it cannot be that marker, which is replaced by a fixed text in the user's language. Saved as `answered: false` for the gap report (10.3).
  - **Shop data that cannot answer** (`SQLNotAnswerable`, or `UnsafeSQL`/`SQLExecutionFailed` after the repairs) falls back to the documents, which also softens a wrong route. `sql_error` records it.
  - **Citations:** documents are numbered first, then the query result ("Shop database"). Only sources the answer really cites are returned and saved.
  - **Saved:** the question before any model call; the answer before `Done`. Metadata: `route`, `route_reason`, `language`, `standalone_question`, `chunk_ids`, `from_verified`, `sql`, `row_count`, `sql_error`, `answered`, `model`, `timings_ms`, `usage` (tokens and number of calls of the whole turn), `error`. A stream that breaks keeps the part the user saw. If the client disconnects, only the question is kept.
  - **For Prompt 10:** `metadata.sql` is the model's own SQL (`SQLAnswer.sql`), without the tenant filter, so it can become an `SQLExample`. Messages with `metadata.blocked` are refusals, not knowledge gaps.
  - **Refused questions** get their reply as the answer (`Meta.route` is None), are saved with `blocked`, and are left out of the rewriter's history.
  - **Conversations of another user** (`user_id` set and different) are "not found", like those of another tenant.
  - **Token usage:** `LLMPort.stream` and `complete_json` take a `UsageCollector`, so rewriting, routing and SQL calls count too, not only the answer.
  - **Prompts:** `answer.v1`, `answer_input.v1`, `chitchat.v1`. The model sees at most 50 rows of a result; the event carries them all (up to `sql.row_limit`).
  - **Tried with the real model** (made-up policy texts, the seeded shop), which led to three fixes:
    - gpt-oss cites as `【1】` and writes `ORD‑100001` with a non-breaking hyphen, which would match no order when copied into a follow-up. `chat/text.py::plain` turns both into plain text in answers and in rewritten questions.
    - For "Can I still cancel ORD-100001?" the SQL model made up its own rule (`can_cancel = No`). `sql_generate.v1` now asks for facts (status, dates), and the answer applies the documented policy.
    - Model errors no longer name the provider to the customer ("The assistant is busy right now…", in their language).
    - Result: policy, unknown, hybrid, follow-up and Bangla questions were answered correctly in 1–3.2 s, including the Bangla follow-up "আর তার আগের মাসে?"; both Bangla counts match the database.
  - **Tests:** 32 unit tests and 2 integration tests through the real container (tenant scoping, saved metadata and citations, history). Seven behaviours were each broken on purpose, and tests failed every time.
  - **Fixes from the 9.5 check:**
    - Without a shop database the customer saw our setup hint ("Run: … seed_shop_db.py"). Now the documents are searched, and no error's own message reaches a customer: they get "busy" or "something went wrong" in their language.
    - Unusable model output while writing SQL ended the chat; now the documents are searched.
    - `**NO_ANSWER**` and `` `NO_ANSWER` `` were shown as the answer.
    - Groq's HTTP 400 `json_validate_failed` counted as an outage; now it gets the one retry, then `LLMOutputInvalid`. A connection lost mid-stream is `LLMUnavailable`, not an unknown error.
    - "List all products" (50 rows) was silently cut off at `max_answer_tokens`. gpt-oss's reasoning counts towards it. The answer now names at most 10 items (every row is in the `SqlBlock`), about 450 tokens in the same test, and a cut-off answer is logged as `llm.answer_cut_off`.
- 9.5 API:
  - `api/sse.py` (event serialiser + `StreamingResponse`, no new dependency).
  - `POST /chat` (body: question, conversation_id?).
  - `GET /conversations/{id}` (messages with citations and metadata).
  - Errors after the stream has started become an `error` event.

  ✅ *Done, with these additions:*
  - **Fixes from the 9.5 check:** see 9.4 (`8657042`).
  - **Wire format:** `event: <name>` and one `data:` line of JSON per frame. The JSON repeats the name as `type`, so clients can treat the events as one discriminated union. Order: `meta`, `sql`?, `token`…, `citations`?, then `done` or `error`. Infinity (not valid JSON) is sent as null.
  - **For Prompt 11:** every event is a schema in the OpenAPI document (`MetaEvent`, `TokenEvent`…), so `openapi-typescript` can generate the types.
  - **HTTP status or event:** the route fetches the first event before it starts the response, so an unknown conversation is a normal 404 problem+json. Later failures are `error` events; their `message` can be shown to the user.
  - **Request:** unknown fields are rejected (a misspelt `conversation_id` would silently start a new conversation). Questions over `chat.max_question_chars` get a polite answer; only over 20,000 characters is it a 422.
  - **`GET /conversations/{id}?limit=100`:** the last messages, oldest first, with `has_more`. Answers carry named fields (`route`, `language`, `answered`, `sql`, `row_count`, `from_verified`, `error`), not the raw metadata: a customer can call this endpoint. The debug view of Prompt 12 needs its own admin route.
  - **Owner check:** `application/chat/conversations.py::find_conversation`, shared by both endpoints.
  - **Disconnect (stop button):** the use case and the model stream are closed at once. The question stays saved, the partial answer does not.
  - **Tried live** (uvicorn, bge-m3, Groq): an uploaded policy, a hybrid question, a follow-up, a Bangla count (191, as in the database), a disconnect and a 404. With the model loaded, 1.6–4.2 s per answer; the server kept answering other requests (median 7 ms).
  - **Startup loading (added after 9.5):** bge-m3 used to load with the first question, 15 s to over a minute on this CPU. Now `Container.warm_up` uses the embedder (and the reranker, if enabled) once in the background when the app starts; requests are served meanwhile. Measured: serving after 7 s, models ready after 37 s, first question then 1.6 s (it was 22 s). While the model loads, another request can stall for up to 3 s. If loading fails (no `ml` extra, offline), the app runs on and loads it with the first use. `KBBOT_EMBEDDING__PRELOAD=false` turns it off; the tests do.
  - **Tests:** 8 unit tests (frames, failures while streaming) and 15 through the real app (reading back, tenants and users, bad requests, refusals, OpenAPI). One runs at ASGI level: a token arrives while the answer is still being written, another request is served meanwhile, and a disconnect stops the model. Seven behaviours were each broken on purpose, and tests failed every time.
- Tests: each route with fakes, SSE event order (meta first, done last), "I don't know" on empty retrieval, injection refusal, persistence fields.

## Prompt 10 — Learning loop

- 10.1 `application/learning/record_feedback.py` + `POST /messages/{id}/feedback`:
  - A thumbs-up on a rag/hybrid answer upserts a pending `VerifiedAnswer` (question = standalone_question); on an sql answer it upserts a pending `SQLExample`.
  - When distinct up-voters reach `learning.auto_approve_threshold`, the item is approved and indexed.

  ✅ *Done, with these changes and additions:*
  - **API:** `RecordFeedback.execute(tenant_id, message_id, rating, user_id=None, comment=None)`, available as `container.record_feedback`; `POST /api/v1/messages/{id}/feedback` with `{rating, comment?}`. Rating again replaces the user's earlier rating. Only answers in a conversation the user can see (otherwise 404).
  - **Votes are counted per question, not per message.** A message is only seen by the one user whose conversation it is in, so three voters on one message could never happen. The learned item's id is derived from tenant, kind and question (case, spacing and punctuation at the ends ignored; for SQL also the query), and `feedback.knowledge_id` (migration `0004`) links every vote to it.
  - **Counting:** each user once, with their latest vote; votes without `X-User-ID` are stored but not counted. Up-votes minus down-votes must reach the threshold; 0 turns automatic approval off.
  - **Hybrid answers teach their SQL, not their text** (the plan said a verified answer): "your order is delivered" is only true for a moment. An `sql` question that was answered from the documents teaches the text.
  - **Teach nothing:** small talk, refusals, "I don't know", broken-off answers, answers without citations or already built on a verified answer, and questions with an e-mail, phone or card number (they would be shown to other customers).
  - **Citation marks are removed** from the stored answer: `[2]` would point to a wrong source in a later prompt.
  - **A pending item follows the newest up-voted answer**, so three old and new votes cannot approve the text from before a policy change. (Fixed in the 10.2 check: it followed the newest *click*, so a second click on an old answer brought the old text back. The age of the answer decides now, and a withdrawn vote no longer keeps its text.) Votes never change the text or status of an approved or rejected item.
  - **A failure while learning** (e.g. no embedding model) is logged and does not lose the vote; the next up-vote tries again. The vector is written before the row (ADR 0005).
  - **`KnowledgeLibrary`** (`application/learning/library.py`) gets, saves and approves both kinds of item; 10.2 builds on it. Reviews must hold `container.knowledge_locks` for the item's id, as votes do.
  - **Tried live** (Groq, bge-m3): three users asked the same question in slightly different spelling and voted; the fourth asked it in other words and got the verified answer.
  - **Tests:** 35 for the use case and its rules, 3 through the real app, 1 for the migration with existing data. Twelve behaviours were each broken on purpose, and tests failed every time.
  - **Open for later:**
    - ~~A verified answer outlives the document it came from.~~ Done in 10.4.
    - Prompt 11: `GET /conversations/{id}` does not return the user's own rating yet.
    - Prompt 13: until then `X-User-ID` is not verified, so one person can vote as several. On a public server set the threshold to 0 first.
- 10.2 `application/learning/review.py`:
  - Approve, reject and edit.
  - Only approval embeds (`kind=verified_answer` / `sql_example`).
  - Reject removes any existing vector, so rejected items are never indexed.
  - Admin API: `GET /admin/verified-answers?status=`, `POST …/{id}/approve|reject`, `PATCH …/{id}`, and the same set for `/admin/sql-examples`.

  ✅ *Done, with these additions:*
  - **Fix from the 10.2 check:** see 10.1 (`7f8a353`).
  - **API:** `container.review_knowledge` with `items`, `approve`, `reject` and `edit(question=None, text=None)`, for both kinds of item. Endpoints as planned, for the caller's tenant. The lists take `status`, `limit` and `offset`, start with the most votes and return `total`; `?status=pending` is the review queue.
  - **Any order:** a rejected item can be approved later, an approved one rejected. Approving an approved item indexes it again. Reviews and votes of one item never run at the same time (`knowledge_locks`).
  - **Edit** keeps the status; an approved item is indexed again at once. `edited` (migration `0005`) marks the item: from then on votes neither change its text nor approve it.
  - **SQL is test-run** (`application/sql/check.py`: the validator's rules, then the query on the tenant's data) before an example is approved or a new query saved. 400 if it breaks a safety rule, 422 with the database's message ("no such column: …") if it does not run. That message is shown because only admins get here. Automatic approval by votes does not repeat this: the query has just run in the chat.
  - **Hand-written examples** can be reviewed and edited in the same way. `load_sql_examples.py` keeps such edits, and `--force` resets them.
  - **Approve what you read (fix from the 10.3 check):** a vote can replace the text of a pending item between reading and approving it, so an admin could approve an answer they never saw. `POST …/approve` takes an optional `{"updated_at": …}` as read from the list and answers 409 (`Conflict`) if the text has changed since; the admin UI (Prompt 12) should always send it. `updated_at` now moves only when the text or status changes, not with every vote (the database used to bump it).
  - **If the embedding model is missing**, approving or editing an approved item answers 503 and changes nothing.
  - **Tried live** on a copy of the data: all 20 hand-written examples pass the test run; a wrong column is refused with a clear message; a voted chat answer appears in the queue and can be approved.
  - **Tests:** 15 for the use case, 6 through the real app, 1 for votes on edited items. Ten behaviours were each broken on purpose, and tests failed every time.
- 10.3 `application/learning/gap_report.py`:
  - Inputs: unanswered assistant messages + thumbs-down from the last `gap_window_days`.
  - Embeds the questions and clusters them greedily (centroid cosine ≥ `gap_similarity`, pure Python).
  - Returns the top topics with counts and example questions.
  - `GET /admin/gap-report`.

  ✅ *Done, with these changes and additions:*
  - **Fix from the 10.3 check:** see 10.2, "Approve what you read" (`f8a2eec`).
  - **API:** `GET /api/v1/admin/gap-report?days=&limit=` (`container.report_gaps`). Returns `since`, `questions`, `skipped`, `total_topics` and `topics`, each with `question` (the wording asked most), up to 4 other wordings as `examples`, `count`, `conversations`, `unanswered`, `disliked` and `last_asked_at`.
  - **What counts:** answers saved with `answered: false`, and answers with a thumbs-down that still stands. For votes the time of the vote decides, so a new vote on an old answer counts. An answer that is both counts once. Refusals (`blocked`) and answers that broke off (`error`) are left out, also when voted down: new knowledge would not help them.
  - **Ranked by conversations, then by questions.** "I don't know" asks the customer to try other words, so one person alone could otherwise fill the top of the list.
  - **Average similarity instead of the centroid** (the plan said centroid cosine). Measured with bge-m3 on 76 English and Bangla questions about 19 topics: the centre of a big topic is similar to nearly everything, so big topics swallowed others. At 0.7, 76% of the pairs grouped by average similarity belong together, against 43% with the centroid.
  - **`gap_similarity` is now 0.7** (was 0.8, a guess that split the 19 topics into 59 groups). Grouping stays approximate: some topics appear twice, and close ones (return and refund) can be merged.
  - **At most 200 different wordings** are compared, the most asked and newest; the rest is counted in `skipped`. The same question in other case, spacing or end punctuation is one wording.
  - **`EmbedderPort.embed_queries`** (new): several questions at once, sharing the query cache. One by one took 0.37 s per question on this CPU, more than two minutes for a full report.
  - **Personal data** in questions is masked.
  - **Tried live** on a copy of the data, with 293 gap questions and 100,000 other messages: 11 s for the first report, about 1 s after that. Other requests stayed fast meanwhile (median 8 ms, at most 153 ms). No new database index is needed at that size.
  - **Tests:** 11 for the use case, 2 through the real app, 1 for the queries, 1 for the embedder. Seventeen behaviours were each broken on purpose, and tests failed every time.
  - **Not covered:** a question whose knowledge has been added since stays in the report until it leaves the window (`last_asked_at` helps to judge).
- 10.4 `application/learning/resync.py` + `infrastructure/jobs/scheduler.py`:
  - APScheduler `AsyncIOScheduler` starts in the lifespan when `jobs.scheduler_enabled` is set (off in tests).
  - Every `url_resync_minutes` it enqueues `ingest_url` for every URL source of every tenant; unchanged hashes are skipped and missing pages (404) delete the document.
  - Every `schema_resync_hours` it runs `index_schema`.
  - `POST /admin/resync`.
  - Deleting a URL document (`DELETE /documents/{id}`) leaves its source, so resync would bring it back: resync skips URL sources that have no document, or add `DELETE /sources/{id}` (sources, documents, stored files) for the admin UI (Prompt 12).

  ✅ *Done, with these changes and additions:*
  - **10.3 check:** no bugs found (bge-m3 was also tried from five parallel users).
  - **API:** `POST /api/v1/admin/resync` answers 202 with the queued jobs, for the caller's tenant (`container.resync`). A page check that is already waiting or running is returned instead of starting a second one; without web pages or a shop database that job is left out.
  - **One `resync_urls` job per tenant** checks all its pages one after the other (the plan said one `ingest_url` job per page). A hundred jobs an hour would fill the job list and keep uploads waiting. A page that fails does not stop the rest: it is counted in `documents_failed` (new), and the job fails only if no page could be updated.
  - **The scheduler is on by default** (`KBBOT_JOBS__SCHEDULER_ENABLED=false` turns it off). The first run is one minute after the start, because a server restarted every day would otherwise never reach the 24-hour schema check. One tenant's error does not stop the others.
  - **Deleting a web page's document deletes its source too**, so it does not come back. A page that answers 404 loses its document but keeps its source, and is indexed again when it returns. Uploads and datasets keep their source.
  - **Fixes from the check before Phase 3:**
    - `DELETE /api/v1/sources/{id}` (new) deletes a source with its documents and file. Without it, a mistyped address or a page that stays 404 had no document to delete, so it could not be removed and was fetched every hour.
    - Votes on an answer whose passages have changed no longer count for or against the new text. Before, two old likes and one new one approved a text that only one customer had seen.
    - The scheduler skips its runs while migrations are missing (`schedule.skipped` in the log) instead of queueing jobs that can only fail.
  - **Learned answers follow their source:** when a passage that a verified answer cites is changed or deleted, the answer leaves the index at once and goes back to review as `outdated` (migration `0006`, in the admin list). Late votes do not approve it again; enough up-votes for the new text, or an admin, do. An answer the admin confirms is not questioned again.
  - **Unchanged passages keep their chunk id** (ADR 0005). Before, every edit of a page gave all its chunks new ids, so every learned answer from it would have gone back to review.
  - **Races:** a page deleted while it is being fetched stays deleted, and a source renamed meanwhile keeps its new name (only the status is written).
  - **Tried live** (Groq, bge-m3, copy of the data, a local test page): an edit elsewhere on the page left the learned answer approved; changing "7 days" to "14 days" sent it to review and the next customer was told 14 days; the 404, the return of the page, the deletion and the scheduled run all worked.
  - **Tests:** 36 new ones. 32 behaviours were each broken on purpose; tests caught 31 at once, and one was added for the last (deleting a page with learned answers).
  - **Not covered:**
    - Only the cited passages are compared. If a new page contradicts an old answer, nobody is told.
    - Learned SQL examples are not checked when the shop schema changes; a query that no longer runs is repaired in the chat (8.6).
    - Each schema check embeds all table cards again (8 tables: about 7 s on this CPU).
    - Every server process has its own scheduler: run one.
- Tests: approval threshold (distinct users, the same user twice counts once), rejected items never reach the vector store, resync skips unchanged and deletes removed, gap clustering groups similar questions.

## Reuse (do not re-implement)

- `core/logging.py::log_step` for step timings.
- `core/errors.py` domain errors and `core/error_handlers.py`: every new error maps there.
- `prompts/render_prompt` for every new prompt (`*.v1.md.jinja`).
- `SqliteVecStore` upsert/delete/search, and `fts_query` for keyword search.
- `domain/ids.new_id`, `domain/models/common.freeze` and `require`.
- `tests/fakes.py` for every port: extend it, don't duplicate it.
- `tests/integration/conftest.py::alembic_config` and the `vector_store` fixtures.

## Verification (each sub-step, then at the end of each prompt)

- `cd backend; .\tasks.ps1 check`: ruff, format, `mypy --strict`, pytest with coverage. Coverage on `domain` + `application` must stay ≥ 80%.
- `.\tasks.ps1 migrate`: alembic upgrades cleanly; `test_migrations` covers every revision (0002 unique document uri, 0003 schema annotations).
- End of Prompt 6: `.\tasks.ps1 install-ml; .\tasks.ps1 install-data; python scripts\load_hf_datasets.py --limit 2000`, then `GET /api/v1/documents` lists the intent FAQ docs.
- End of Prompt 8: `python scripts\seed_shop_db.py; python scripts\load_sql_examples.py --limit 50`.
- End of Prompt 9: `.\tasks.ps1 run`, then `curl.exe -N -X POST localhost:8000/api/v1/chat -H "X-Tenant-ID: demo" -H "Content-Type: application/json" -d '{"question":"How do I cancel my order?"}'` streams meta → token… → citations → done. A "How many orders were delivered last month?" question streams an `sql` event.
- End of Prompt 10: a thumbs-up ×3 (different `X-User-ID`) auto-approves, and the next similar question returns `from_verified`. `GET /admin/gap-report` returns clusters.
- After each sub-step: update the checkboxes in `docs/IMPLEMENTATION_PLAN.md`, then commit with the Co-Authored-By trailer.
