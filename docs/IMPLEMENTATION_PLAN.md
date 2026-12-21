# KB Chatbot implementation plan

This file is the project-owned execution plan. `docs/DEVELOPMENT_PROMPTS.md` is the source of requirements; this document tracks audit findings and implementation progress.

## Project status

- Phase 1, Prompts 1-5: implemented and committed.
- Phase 2: Step 0 (prep), 6.1 (parsers), 6.2 (chunker), 6.3 (ingest/delete use cases), 6.4 (job queue, URL fetcher), 6.5 (API routes) and 6.6 (Hugging Face loader, code) are done, and so is Prompt 7 (7.1 rank fusion, 7.2 Retrieve use case), plus 8.1 (shop database seed), 8.2 (read-only shop adapter), 8.3 (schema catalog and admin schema API), 8.4 (SQL examples loader), 8.5 (SQL validator) and 8.6 (SQL generation), so Prompt 8 is complete. Prompt 6 is complete except the real dataset load, which needs the ml and data extras. Prompt 9 (chat orchestration) is complete: 9.1 (guardrails and PII masking), 9.2 (follow-up rewriting), 9.3 (router), 9.4 (answer use case) and 9.5 (chat API with SSE). 10.1 (feedback) is next. See [docs/plans/phase-02.md](plans/phase-02.md).
- Backend quality gate: Ruff passes, strict MyPy passes, 984 non-slow tests pass, 1 slow test is deselected by default, coverage is 98% statements.
- Tenant identity in the current phase: `X-Tenant-ID`, default `demo`; authentication moves it to the JWT in Prompt 13.
- OpenAI SDK: pinned below 3.x for respx compatibility.
- Default Groq model: `openai/gpt-oss-120b`.
- ML dependencies: optional `ml` extra; install separately with `backend\tasks.ps1 install-ml`.

## Phase 1 audit findings

### Completed correction

- [x] Removed the API-key-looking value from `.env.example`; the committed example now leaves `KBBOT_LLM__API_KEY` empty.
- [x] Replaced the machine-specific Hugging Face cache example with a project-relative path.

### Follow-up findings

- [x] Git history checked (2026-12-19): only an empty `KBBOT_LLM__API_KEY=` was ever committed, so no key leaked through Git. Still rotate the Groq key if it was ever shared outside the repository.
- [x] `.env` is ignored and untracked.
- [x] `SessionFactory` in `infrastructure/db/repositories.py` is now an explicit `TypeAlias` (Phase 2 Step 0).
- [ ] Pylance reports deprecation-style context-manager return annotations and unused callback parameters. These are low-priority cleanup items, not runtime failures.
- [x] Health reports `db: "outdated"` when the Alembic revision is behind head (Phase 2 Step 0).
- [ ] Keep Pydantic in infrastructure/domain boundary code intentionally limited to structured LLM schema validation; domain entities and ports remain framework-free apart from the existing Pydantic schema bound.

## Execution rules

- Implement one prompt at a time, in order, one commit per sub-step with green tests.
- Detailed plans live in `docs/plans/` (one file per phase); this file tracks status.
- Before each prompt: state files to create/change and update the phase plan if it changes.
- After each sub-step: update the checkboxes below, run `backend\tasks.ps1 check`, commit, then proceed.
- Do not change the Phase 1 architecture or dependency pins without an ADR and explicit approval.
- Put future plans and status in the repository; do not rely only on chat/session memory.

## Phase 2 — Intelligence (Prompts 6-10)

Detailed plan: [docs/plans/phase-02.md](plans/phase-02.md).

### Step 0 — Prep

- [x] Phase 2 plan saved to `docs/plans/phase-02.md`.
- [x] `migrated_client` test fixture; shared `alembic_config` helper.
- [x] WAL journal mode for the file-based app database.
- [x] `SessionFactory` explicit type alias.
- [x] Migration guard in health (`db: ok | outdated | error`).
- [x] `TenantDep` / `UserDep` API dependencies; `demo` tenant seeded at startup (development/test).
- [x] Settings groups: ingestion, sql, chat, learning, jobs; new rag fields.
- [x] Dependencies: light parsers, APScheduler, `data` extra, docling in `ml`; `tasks.ps1 install-data`.

### Prompt 6 — Ingestion pipeline and Hugging Face data

- [x] 6.1 Parsers (PDF/DOCX/HTML/Markdown/TXT/CSV, docling when installed) + registry.
- [x] 6.2 Structure-aware English/Bangla chunker.
- [x] 6.3 Ingest/delete document use cases + ADR 0005 (ingestion consistency).
- [x] 6.4 In-process async job queue + URL fetcher with SSRF guard.
- [x] 6.5 Sources/documents/jobs API routes.
- [x] 6.6 Hugging Face dataset loader for tenant `demo`.

### Prompt 7 — Retrieval

- [x] 7.1 Reciprocal Rank Fusion.
- [x] 7.2 Retrieve use case: hybrid search, rerank, verified-answer short-circuit, timings.

### Prompt 8 — Text-to-SQL

- [x] 8.1 Shop database seed script (`demo` + `acme`).
- [x] 8.2 Read-only SQLite shop adapter with timeout.
- [x] 8.3 Schema catalog, annotations migration, table cards, admin schema API.
- [x] 8.4 SQL examples loader (gretelai + 20 hand-written).
- [x] 8.5 sqlglot validator with tenant injection and LIMIT.
- [x] 8.6 GenerateSQL use case with repair retries.

### Prompt 9 — Chat orchestration

- [x] 9.1 Guardrails and PII masking.
- [x] 9.2 Follow-up rewriting.
- [x] 9.3 Router with keyword pre-checks.
- [x] 9.4 AnswerQuestion use case with persistence.
- [x] 9.5 SSE chat and conversation API.

### Prompt 10 — Learning loop

- [ ] 10.1 Feedback recording and auto-approval.
- [ ] 10.2 Review use cases and admin API.
- [ ] 10.3 Knowledge-gap report.
- [ ] 10.4 Re-sync use case and scheduler.

## Phase 3 — Product and delivery (Prompts 11-14)

- [ ] Prompt 11: build the Next.js chat UI and widget.
- [ ] Prompt 12: build the admin panel.
- [ ] Prompt 13: add JWT auth, tenant security, widget keys, and evaluation suite.
- [ ] Prompt 14: add Docker packaging, CI, documentation, and final delivery checks.

## Recommended next task

Prompt 10.1, feedback: `application/learning/record_feedback.py` and `POST /messages/{id}/feedback`. Use `find_conversation` for the owner check. Read the answer's metadata: a thumbs-up on a `rag`/`hybrid` answer upserts a pending `VerifiedAnswer` (question = `standalone_question`), on an `sql` answer a pending `SQLExample` (`metadata.sql`). An `sql` answer with `sql_error` came from the documents, so it is a `VerifiedAnswer`. Skip messages with `blocked`, `error` or `answered: false`, and small talk. Smaller open points: load the embedding model at startup (the first question after a restart waits 15 s to over a minute), and enable the fallback LLM (Groq's free tier limits quick bursts; one turn makes up to 4 calls). The ml and data extras are installed locally and the SQL examples are loaded for `demo` (20 hand-written, 50 gretel; bge-m3 cached in `data/hf-cache`). Still to run, any time: `scripts\load_hf_datasets.py --limit 2000` for the FAQ knowledge base.
