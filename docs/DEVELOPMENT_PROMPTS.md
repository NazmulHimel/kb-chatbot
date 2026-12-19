# Knowledge base chatbot: step-by-step development prompts

Dec 18, 2026 · @Himel

Fifteen prompts, run in order, build the e-commerce support chatbot from the concept doc: Python FastAPI backend with clean architecture, SQLite + sqlite-vec, bge-m3 embeddings, Groq LLM, and a Next.js UI.

## How to use these prompts / কীভাবে ব্যবহার করবেন

1. Open your AI coding tool (Claude Code, Cursor, Copilot Chat, etc.) in an empty folder, for example `E:\projects\kb-chatbot`.
2. Paste **Prompt 0** first in every new session. It gives the tool the project rules.
3. Run Prompts 1–14 **one at a time, in order**. After each one: read the code, run the tests, commit to git, then go to the next.
4. If a step fails, paste the error and say “fix this without changing the architecture”.

বাংলায়:

- একটি খালি ফোল্ডারে AI কোডিং টুল খুলুন (যেমন `E:\projects\kb-chatbot`)।
- প্রতিটি নতুন সেশনে প্রথমে **Prompt 0** পেস্ট করুন, এতে প্রজেক্টের নিয়মগুলো টুল জানবে।
- Prompt 1–14 **একটি করে, ক্রম অনুযায়ী** চালান। প্রতিটির পরে কোড দেখুন, টেস্ট চালান, git commit করুন।
- কোনো ধাপে এরর হলে এরর পেস্ট করে বলুন “architecture না বদলে এটি ঠিক করো”।

**Before you start / শুরুর আগে:** create a free API key at Groq (console.groq.com), install Git, and keep Python 3.11 and Node 20 (already on your PC). / Groq-এ ফ্রি API key নিন এবং Git ইনস্টল করুন।

## Target architecture / লক্ষ্য আর্কিটেকচার

**Style: a modular monolith with Clean (Hexagonal) Architecture.** One deployable backend, split into feature modules; business logic depends only on interfaces (ports), and every external tool (SQLite, Groq, bge-m3) is a replaceable adapter. This lets you start on one PC and later swap SQLite → pgvector or Groq → Ollama by changing one adapter and one config value. / **একটি মডুলার মনোলিথ, ক্লিন (হেক্সাগোনাল) আর্কিটেকচার।** বিজনেস লজিক শুধু ইন্টারফেসের উপর নির্ভর করে; SQLite, Groq, bge-m3 সবই বদলানো যায় এমন অ্যাডাপ্টার।

| Layer / স্তর | Responsibility / দায়িত্ব | May import / যা ইমপোর্ট করতে পারে |
| --- | --- | --- |
| `api` | FastAPI routers, request/response schemas, auth, SSE | `application` |
| `application` | Use cases: IngestDocument, AnswerQuestion, GenerateSQL, RecordFeedback | `domain` |
| `domain` | Entities, value objects, ports (Protocols), domain errors. No framework code. | nothing |
| `infrastructure` | Adapters: SQLite repos, sqlite-vec store, Groq/Ollama LLM, bge-m3 embedder, parsers, scheduler | `domain` |
| `core` | Settings, logging, DI container, error handlers | everything may import `core` |

Repository layout / ফোল্ডার কাঠামো:

```text
kb-chatbot/
├── backend/
│   ├── src/kbbot/
│   │   ├── core/            # config.py, logging.py, container.py, errors.py
│   │   ├── domain/          # models/, ports/ (LLMPort, EmbedderPort, VectorStorePort, ...)
│   │   ├── application/     # ingestion/, retrieval/, sql/, chat/, learning/
│   │   ├── infrastructure/  # db/, vector/, llm/, embedding/, parsing/, jobs/
│   │   ├── api/             # v1/routers/, schemas/, deps.py, sse.py
│   │   └── main.py          # app factory
│   ├── scripts/             # load_hf_datasets.py, seed_shop_db.py, eval.py
│   ├── tests/               # unit/, integration/, eval/
│   ├── alembic/
│   └── pyproject.toml
├── frontend/                # Next.js (App Router) + TypeScript
│   └── src/{app,features,components,lib}
├── data/                    # sqlite files, uploads (git-ignored)
├── docs/adr/                # architecture decision records
├── docker-compose.yml
└── README.md
```

**Engineering standards / ইঞ্জিনিয়ারিং মানদণ্ড:**

- **SOLID + dependency inversion:** use cases receive ports through constructor injection; only `core/container.py` knows concrete adapters.
- **Typed everywhere:** Python type hints + `mypy --strict`, Pydantic v2 models at boundaries; TypeScript `strict`.
- **Quality gates:** `ruff` (lint + format), `mypy`, `pytest` with ≥80% coverage on `domain` and `application`; ESLint + Prettier on the frontend; `pre-commit` runs all of them.
- **Async I/O:** FastAPI async endpoints, SQLAlchemy 2.0 async + aiosqlite, `httpx` for HTTP.
- **Config:** `pydantic-settings`, `.env` file, never hard-code keys; `.env.example` committed.
- **Observability:** structured JSON logs (`structlog`) with request\_id and tenant\_id; timing for retrieval, LLM and SQL steps.
- **Errors:** domain errors mapped to RFC 7807 problem+json responses in one handler.
- **Security:** read-only SQL connection, `sqlglot` validation, tenant\_id filter on every query, input length limits, prompt-injection guard, rate limiting, CORS allow-list.
- **Multi-tenant ready:** every table and vector row has `tenant_id` from day one, even with one tenant.
- **Decisions recorded:** one short ADR per big choice in `docs/adr/`.

## Prompt 0 — Master context (paste first, every session)

```text
You are a senior software architect and senior Python/TypeScript engineer. You are building "KB Chatbot", a knowledge-base chatbot SaaS. Follow these rules for every task in this project.

PRODUCT
- Version 1 use case: an e-commerce customer support bot.
- Two answer paths: (1) RAG over documents (policies, FAQs, help articles); (2) Text-to-SQL over a shop database (orders, products, customers).
- A router decides per question: "rag", "sql", "hybrid" or "chitchat".
- The knowledge base updates itself: source re-sync by content hash, verified answers from user feedback, SQL example memory, a knowledge-gap report. The LLM is never fine-tuned.
- Answers in the user's language (English or Bangla), streamed, with citations (document links or the SQL + result table).
- Multi-tenant ready: every record carries tenant_id.

TECH STACK (do not change without asking)
- Backend: Python 3.11, FastAPI, Pydantic v2, pydantic-settings, SQLAlchemy 2.0 async + aiosqlite, Alembic, structlog, httpx, tenacity.
- Vector store: SQLite + sqlite-vec (KNN) + SQLite FTS5 (BM25) for hybrid search.
- Embeddings: BAAI/bge-m3 via sentence-transformers, local (CPU or CUDA on a GTX 1660 SUPER 6 GB).
- Re-ranker: BAAI/bge-reranker-v2-m3 (optional, behind a feature flag).
- LLM: Groq via its OpenAI-compatible API (openai Python SDK with base_url); Ollama as an optional fallback adapter.
- SQL safety: sqlglot.
- Frontend: Next.js (App Router), TypeScript strict, Tailwind CSS, shadcn/ui, TanStack Query, Zod.
- Dev OS: Windows 11. Paths and scripts must work on Windows (use pathlib; provide PowerShell commands).

ARCHITECTURE
- Modular monolith with Clean/Hexagonal architecture. Package: backend/src/kbbot.
- Layers: api -> application -> domain <- infrastructure. domain has no framework imports. Ports are typing.Protocol classes in domain/ports. Adapters live in infrastructure. Only core/container.py wires concrete adapters.
- Use cases are small classes with one public async method (execute/__call__), receiving ports via constructor.
- Errors: domain exceptions mapped to RFC 7807 problem+json in one FastAPI exception handler.

CODE STANDARDS
- Full type hints; must pass ruff and mypy --strict.
- Pydantic models at API boundaries only; domain uses dataclasses (frozen where possible).
- No secrets in code; read from settings (.env). Keep .env.example updated.
- Structured logs with request_id, tenant_id and step timings. No print().
- Write pytest tests for every use case and adapter (use fakes for ports). Keep tests fast; mark slow model tests with @pytest.mark.slow.
- Small, focused files. Docstrings on public classes. No dead code.

HOW TO WORK
- Before coding, state a short plan (files to create or change).
- Then implement fully; no placeholders or TODOs unless I ask.
- After coding, list the commands to run (install, migrate, test) and what I should see.
- If something in my request conflicts with these rules, say so and propose the better option.

Reply "Ready" and wait for the first task.
```

## Phase 1 — Foundation (Prompts 1–5)

### Prompt 1 — Repository scaffold and tooling

```text
Task 1: Create the monorepo skeleton exactly as in the architecture.
- Root: README.md (short), .gitignore (Python, Node, data/, .env), .editorconfig, docs/adr/0001-architecture.md (modular monolith + hexagonal; why SQLite + sqlite-vec now and pgvector later).
- backend/: pyproject.toml (uv or pip, Python 3.11) with runtime and dev dependencies from Prompt 0; ruff, mypy (strict), pytest + pytest-asyncio + coverage configured in pyproject; src/kbbot/ package with empty layer folders and __init__.py files; tests/unit and tests/integration.
- .pre-commit-config.yaml running ruff, ruff-format, mypy.
- A Makefile-equivalent for Windows: backend/tasks.ps1 with commands: install, lint, typecheck, test, run.
- Do not create the frontend yet.
Done when: `pytest` runs (0 tests OK), `ruff check` and `mypy src` pass.
```

### Prompt 2 — Core: settings, logging, errors, DI, app factory

```text
Task 2: Build backend core.
- core/config.py: Settings (pydantic-settings) with nested groups: app (env, debug, cors_origins), db (app_db_url, shop_db_url read-only), vector (sqlite path, dim=1024), llm (provider: groq|ollama, model, base_url, api_key, timeout, max_retries), embedding (model name, device auto/cpu/cuda, batch_size), rag (chunk_size, chunk_overlap, top_k, rerank_top_n, use_reranker), security (rate_limit, max_question_chars). Load from .env; write .env.example.
- core/logging.py: structlog JSON logging; middleware that adds request_id and tenant_id to every log line and logs latency.
- core/errors.py: base DomainError and subclasses (NotFound, ValidationFailed, UnsafeSQL, LLMUnavailable, RateLimited); FastAPI handler returning RFC 7807 problem+json.
- core/container.py: a simple DI container (dataclass holding singletons, built in FastAPI lifespan) plus FastAPI dependencies in api/deps.py.
- main.py: create_app() factory, lifespan, CORS, routers under /api/v1, GET /api/v1/health returning version, llm provider and db status.
- Tests: health endpoint, error handler mapping, settings loading.
```

### Prompt 3 — Domain model and ports

```text
Task 3: Create the domain layer (pure Python, no FastAPI/SQLAlchemy imports).
- domain/models: Tenant, Source (type: upload|url|hf_dataset|db_schema, status), Document (id, tenant_id, source_id, title, uri, content_hash, updated_at), Chunk (id, document_id, tenant_id, text, position, metadata), RetrievedChunk (chunk + score), Conversation, Message (role, content, citations), Citation, RouteDecision (route, reason), SQLQuery (sql, tables, validated), SQLResult (columns, rows, truncated), Feedback (message_id, rating, comment), VerifiedAnswer (question, answer, status: pending|approved|rejected), SQLExample (question, sql, status), IngestionJob (status, counts, error).
- domain/ports (typing.Protocol): LLMPort (complete, stream, complete_json), EmbedderPort (embed_documents, embed_query, dimension), VectorStorePort (upsert, delete_by_document, search_vector, search_keyword), RerankerPort, DocumentRepository, ConversationRepository, FeedbackRepository, KnowledgeRepository (verified answers, SQL examples), ShopDatabasePort (get_schema, execute_readonly), ParserPort, ChunkerPort, JobQueuePort, ClockPort.
- Keep entities immutable (frozen dataclasses) and IDs as UUID7/ULID strings.
- Write in-memory fake implementations of every port in tests/fakes.py for later unit tests.
```

### Prompt 4 — Storage adapters: app DB, sqlite-vec, FTS5

```text
Task 4: Implement persistence adapters in infrastructure/.
- db/: SQLAlchemy 2.0 async models + repositories for tenants, sources, documents, chunks, conversations, messages, feedback, verified_answers, sql_examples, ingestion_jobs. Every table has tenant_id and created_at/updated_at. Alembic initial migration.
- vector/sqlite_vec_store.py implementing VectorStorePort:
  * load the sqlite-vec extension; vec0 virtual table chunk_vectors(embedding float[1024]) keyed by chunk rowid, plus tenant_id and kind (chunk|verified_answer|schema|sql_example) as filter columns;
  * FTS5 table chunk_fts(text) for BM25 keyword search;
  * upsert/delete in one transaction; search_vector(query_vec, tenant_id, kinds, k) and search_keyword(query, tenant_id, kinds, k).
  * Run blocking sqlite calls in a thread (asyncio.to_thread) so the event loop is not blocked.
- Document that only this file knows about sqlite-vec, so a PgVectorStore can replace it later (ADR 0002).
- Integration tests with a temp database: upsert, filter by tenant, delete by document, keyword and vector search return expected ids.
```

### Prompt 5 — Model adapters: embedder, LLM, re-ranker

```text
Task 5: Implement model adapters.
- embedding/bge_m3.py (EmbedderPort): sentence-transformers BAAI/bge-m3, normalize_embeddings=True, batching, device auto (CUDA if available else CPU), lazy load on first use, model cache folder from settings (so it can live on drive E:). Add an LRU cache for repeated queries.
- llm/openai_compatible.py (LLMPort): one adapter for Groq and Ollama using the openai SDK with base_url; complete(), stream() as async iterator of tokens, complete_json() that validates output into a Pydantic model and retries once with the validation error. Timeouts, tenacity retries on 429/5xx with backoff, token usage logged.
- llm/fallback.py: FallbackLLM(primary, secondary) that switches to Ollama when Groq is rate-limited or down (only if configured).
- rerank/bge_reranker.py (RerankerPort) behind settings.rag.use_reranker; NoOpReranker otherwise.
- prompts/: keep all prompt templates as versioned .md or .jinja files, not inline strings.
- Unit tests with mocked HTTP (respx) for the LLM; a @slow test that embeds two Bangla/English sentences and checks cosine similarity is higher for the matching pair.
```

## Phase 2 — Intelligence (Prompts 6–10)

### Prompt 6 — Ingestion pipeline and Hugging Face data

```text
Task 6: Build document ingestion.
- infrastructure/parsing: parsers for PDF, DOCX, HTML, Markdown, TXT, CSV (use docling or unstructured; fall back to pypdf/python-docx). Output clean Markdown + metadata.
- application/ingestion/chunker.py: structure-aware chunker — split on headings, then paragraphs, then sentences (Bangla danda "।" counts as a sentence end); target settings.rag.chunk_size tokens with chunk_overlap; prepend "Document title > Section heading" to each chunk.
- application/ingestion/ingest_document.py (use case): parse -> compute content_hash -> skip if unchanged -> chunk -> embed in batches -> upsert vectors + FTS + chunk rows in one unit of work -> mark job status. Deleting a document deletes its vectors.
- infrastructure/jobs: an in-process async job queue (asyncio task + DB-backed IngestionJob table) implementing JobQueuePort, so ingestion never blocks the HTTP request. Must be replaceable by Celery/arq later.
- API: POST /api/v1/sources/upload (multipart), POST /api/v1/sources/url, GET /api/v1/jobs/{id}, GET /api/v1/documents, DELETE /api/v1/documents/{id}.
- scripts/load_hf_datasets.py: download "bitext/Bitext-customer-support-llm-chatbot-training-dataset" with the datasets library, group rows by intent into one FAQ document per intent (question variants + best answer), and ingest them for tenant "demo". Make row limit a CLI option.
- Tests: chunker boundaries (English and Bangla), unchanged hash is skipped, delete removes vectors.
```

### Prompt 7 — Retrieval: hybrid search and re-ranking

```text
Task 7: Build the retrieval use case.
- application/retrieval/retrieve.py: given (tenant_id, question):
  1. embed_query; 2. vector search top 30 and BM25 top 30 (kinds: chunk + verified_answer);
  3. merge with Reciprocal Rank Fusion (k=60); 4. rerank to top settings.rag.rerank_top_n;
  5. if a verified_answer scores above a threshold, return it first with flag from_verified=True.
- Return RetrievedChunk list with scores and source metadata for citations.
- Log timings for each step.
- Tests with fakes: RRF ordering, tenant isolation, verified-answer short-circuit.
```

### Prompt 8 — Shop database and Text-to-SQL

```text
Task 8: Build the Text-to-SQL path.
- scripts/seed_shop_db.py: create data/shop.db (SQLite) with tables customers, products, categories, orders, order_items, payments, shipments, returns — all with tenant_id. Generate realistic fake data with Faker (500 customers, 200 products, 3,000 orders over the last 18 months, statuses, BDT prices). Add a read-only connection mode (file:...?mode=ro).
- application/sql/schema_catalog.py: read schema, store per-table descriptions, column notes, 3 sample values per column; embed table cards (kind=schema) into the vector store. Admin can edit descriptions.
- scripts/load_sql_examples.py: load "gretelai/synthetic_text_to_sql" from Hugging Face, keep a small set of retail/e-commerce examples as generic few-shot patterns (kind=sql_example). Also hand-write 20 examples for our shop schema.
- application/sql/generate_sql.py (use case):
  1. find relevant tables (schema search) and similar examples (sql_example search);
  2. prompt the LLM with DDL, column notes, examples, today's date and the SQLite dialect; get JSON {sql, tables, reasoning};
  3. validate with sqlglot: single SELECT only, no PRAGMA/ATTACH, only allowed tables, inject tenant_id filter, enforce LIMIT 200;
  4. execute on the read-only connection with a 5 s timeout;
  5. on error, send the error back to the LLM and retry at most 2 times.
- Return SQLQuery + SQLResult. Never return raw DB errors to the user.
- Tests: validator blocks DELETE/UPDATE/DROP/multiple statements/unknown tables; tenant filter is always present; retry path works with a fake LLM.
```

### Prompt 9 — Chat orchestration, router and streaming

```text
Task 9: Build the answer pipeline.
- application/chat/guardrails.py: max length, prompt-injection heuristics ("ignore previous instructions", system-prompt requests), PII masking in logs.
- application/chat/rewrite.py: turn a follow-up into a standalone question using the last 6 messages.
- application/chat/router.py: LLM complete_json -> RouteDecision {route: rag|sql|hybrid|chitchat, language: en|bn}. Add simple keyword pre-checks (order id pattern, "how many", "top", "কত") to save LLM calls.
- application/chat/answer_question.py (use case): guardrails -> rewrite -> route -> retrieve and/or generate_sql -> build answer prompt (answer only from context; say "I don't know" if missing; reply in the detected language; cite sources as [1], [2]) -> stream tokens.
- Persist conversation, messages, route, retrieved chunk ids, SQL, latency and token usage.
- API: POST /api/v1/chat (SSE stream). Event types: meta (route, conversation_id), token, citations, sql (query + rows), done, error. GET /api/v1/conversations/{id}.
- Tests: each route with fakes; SSE event order; "I don't know" when retrieval is empty.
```

### Prompt 10 — Self-updating knowledge base

```text
Task 10: Build the learning loop.
- API: POST /api/v1/messages/{id}/feedback {rating: up|down, comment?}.
- application/learning/record_feedback.py: on thumbs-up for a RAG answer, create VerifiedAnswer(status=pending); for an SQL answer, create SQLExample(status=pending). Auto-approve when it reaches N thumbs-up from different users (setting) or when an admin approves. Approved items are embedded (kind=verified_answer / sql_example). Rejected ones are never indexed.
- application/learning/gap_report.py: cluster unanswered ("I don't know") and thumbs-down questions from the last 7 days by embedding similarity; return top topics with example questions and counts.
- application/learning/resync.py + scheduler (APScheduler in the app lifespan): re-check URL sources every hour and schema every day; only changed content_hash is re-ingested; removed documents are deleted.
- Admin API: list/approve/reject verified answers and SQL examples; GET gap report; POST resync now.
- Tests: approval threshold, rejected items never reach the vector store, resync skips unchanged docs.
```

## Phase 3 — Product and delivery (Prompts 11–14)

### Prompt 11 — Next.js chat UI

```text
Task 11: Create frontend/ with Next.js (App Router), TypeScript strict, Tailwind, shadcn/ui, TanStack Query, Zod, ESLint + Prettier.
- Structure: src/app (routes), src/features/chat, src/features/admin, src/components/ui, src/lib (api client, sse client, env validation with Zod).
- Typed API client generated from the FastAPI OpenAPI schema (openapi-typescript), so types never drift.
- Chat page (/chat): conversation list sidebar, message list, input box; streams the SSE events from POST /api/v1/chat (use fetch + ReadableStream, not EventSource, because it is a POST); renders Markdown answers, citation chips [1] that open the source, a collapsible "SQL used" block with a result table, and thumbs up/down buttons that call the feedback API.
- Language toggle (English / বাংলা) for UI text; Bangla font (Noto Sans Bengali / Hind Siliguri).
- States: loading skeletons, error toasts, stop-generation button, retry.
- Accessible (keyboard, aria labels), responsive down to mobile.
- Also build /widget: a minimal embeddable chat bubble page plus a small embed.js snippet that injects it in an iframe on any website.
- Tests: Vitest + Testing Library for the SSE parser and message rendering.
```

### Prompt 12 — Admin panel

```text
Task 12: Build /admin in the same Next.js app.
- Sources: upload files, add URLs, see ingestion jobs with live status, delete documents, "Resync now".
- Knowledge review: pending verified answers and SQL examples with approve/reject and edit.
- Schema: list shop tables and edit table/column descriptions used by Text-to-SQL.
- Insights: knowledge-gap report (topics, counts, example questions), thumbs up/down rate, route mix, average latency per step (simple charts with Recharts).
- Conversations: search and open past chats with route, chunks and SQL shown for debugging.
- Use server components for data fetching where possible, client components only for interactivity.
```

### Prompt 13 — Security, auth and evaluation

```text
Task 13: Harden and measure.
- Auth: JWT (access + refresh) with roles admin and user, password hashing with argon2; tenant_id comes from the token, never from the request body. Widget uses a per-tenant public key with domain allow-list.
- Rate limiting per user and per tenant (slowapi); request size limits; CORS allow-list; security headers.
- Secrets only in .env; add a check that fails startup if required secrets are missing in production.
- Evaluation: tests/eval/ with a YAML set of 60 questions (30 RAG, 20 SQL, 10 Bangla) and expected answers or expected SQL results; scripts/eval.py runs them and reports answer correctness (LLM-as-judge with a strict rubric), retrieval hit rate, SQL execution accuracy, "I don't know" rate and p95 latency. Save results as JSON so runs can be compared.
- Add a pytest marker so eval runs separately from unit tests.
```

### Prompt 14 — Packaging, CI and documentation

```text
Task 14: Make it easy to run and ship.
- Dockerfiles for backend (multi-stage, non-root, model cache volume) and frontend (standalone output); docker-compose.yml with backend, frontend and an optional ollama service.
- GitHub Actions CI: lint, typecheck, unit tests (backend and frontend) on every push; build images on main.
- README: architecture diagram (Mermaid), setup on Windows step by step (PowerShell), .env variables table, how to load Hugging Face data, how to seed the shop DB, how to run eval, how to switch Groq -> Ollama and SQLite -> pgvector.
- ADRs: 0002 vector store choice, 0003 LLM provider abstraction, 0004 self-learning with human approval.
- Final check: fresh clone -> follow README -> chat works with demo data.
```

**After Prompt 14 / প্রম্পট ১৪-এর পরে:** run the eval, fix the weakest area first (usually chunking or table descriptions), then add real SaaS connectors (Shopify, WooCommerce, Zendesk) as new adapters. / ইভালুয়েশন চালিয়ে সবচেয়ে দুর্বল অংশ আগে ঠিক করুন, তারপর আসল SaaS কানেক্টর যোগ করুন।
