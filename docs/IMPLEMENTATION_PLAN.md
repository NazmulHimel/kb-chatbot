# KB Chatbot implementation plan

This file is the project-owned execution plan. `docs/DEVELOPMENT_PROMPTS.md` is the source of requirements; this document tracks audit findings and implementation progress.

## Project status

- Phase 1, Prompts 1-5: implemented and committed.
- Backend quality gate: Ruff passes, strict MyPy passes, 98 non-slow tests pass, 1 slow test is deselected by default, coverage is 97% statements.
- Tenant identity in the current phase: `X-Tenant-ID`, default `demo`; authentication moves it to the JWT in Prompt 13.
- OpenAI SDK: pinned below 3.x for respx compatibility.
- Default Groq model: `openai/gpt-oss-120b`.
- ML dependencies: optional `ml` extra; install separately with `backend\tasks.ps1 install-ml`.

## Phase 1 audit findings

### Completed correction

- [x] Removed the API-key-looking value from `.env.example`; the committed example now leaves `KBBOT_LLM__API_KEY` empty.
- [x] Replaced the machine-specific Hugging Face cache example with a project-relative path.

### Follow-up findings

- [ ] Rotate/revoke the Groq key if `.env.example` contained an active key or if it was ever shared outside the repository.
- [ ] Confirm no secret is present in Git history; `.env` itself is ignored and should remain untracked.
- [ ] Pylance reports six `reportInvalidTypeForm` diagnostics in `infrastructure/db/repositories.py` around the `SessionFactory` alias. Runtime and MyPy are currently passing, but this alias should be converted to an explicit PEP 613 type alias before future repository work.
- [ ] Pylance reports deprecation-style context-manager return annotations and unused callback parameters. These are low-priority cleanup items, not runtime failures.
- [ ] Add a startup/health guard for missing Alembic migrations if database readiness is treated as a release gate.
- [ ] Keep Pydantic in infrastructure/domain boundary code intentionally limited to structured LLM schema validation; domain entities and ports remain framework-free apart from the existing Pydantic schema bound.

## Execution rules

- Implement one prompt at a time, in order.
- Before each prompt: state files to create/change and report a short plan here if the plan changes.
- After each prompt: update this document, run targeted tests plus the relevant quality gate, commit, then proceed.
- Do not change the Phase 1 architecture or dependency pins without an ADR and explicit approval.
- Put future plans and status in this file; do not rely only on chat/session memory.

## Phase 2 — Intelligence (Prompts 6-10)

### Prompt 6 — Ingestion pipeline and Hugging Face data

- [ ] Implement PDF/DOCX/HTML/Markdown/TXT/CSV parsers with required fallbacks.
- [ ] Implement the structure-aware English/Bangla chunker.
- [ ] Implement the document ingestion use case and unchanged-hash skip behavior.
- [ ] Implement an in-process async ingestion job queue.
- [ ] Add source upload/URL/document/job API routes.
- [ ] Add the Hugging Face dataset loader for tenant `demo`.
- [ ] Add chunking, unchanged-hash, delete, and queue tests.

### Prompt 7 — Retrieval

- [ ] Implement vector/BM25 retrieval with tenant and kind filtering.
- [ ] Implement Reciprocal Rank Fusion and reranking.
- [ ] Implement verified-answer short-circuit behavior.
- [ ] Add retrieval timing logs and tenant-isolation tests.

### Prompt 8 — Text-to-SQL

- [ ] Seed the shop database with all required tables and realistic data.
- [ ] Implement read-only SQLite execution and schema descriptions.
- [ ] Index table cards and SQL examples.
- [ ] Implement sqlglot validation, tenant injection, and result limits.
- [ ] Implement LLM SQL repair retries and safe error mapping.
- [ ] Add SQL safety and retry tests.

### Prompt 9 — Chat orchestration

- [ ] Implement guardrails, follow-up rewriting, and routing.
- [ ] Implement RAG/SQL/hybrid/chitchat answer orchestration.
- [ ] Implement SSE meta/token/citations/sql/done/error events.
- [ ] Persist conversations, messages, route, evidence, SQL, latency, and usage.
- [ ] Add route, SSE ordering, and empty-retrieval tests.

### Prompt 10 — Learning loop

- [ ] Implement feedback recording and approval thresholds.
- [ ] Add verified-answer and SQL-example review APIs.
- [ ] Implement gap-report clustering.
- [ ] Implement URL/schema re-sync scheduling.
- [ ] Add approval, rejection, and unchanged-resync tests.

## Phase 3 — Product and delivery (Prompts 11-14)

- [ ] Prompt 11: build the Next.js chat UI and widget.
- [ ] Prompt 12: build the admin panel.
- [ ] Prompt 13: add JWT auth, tenant security, widget keys, and evaluation suite.
- [ ] Prompt 14: add Docker packaging, CI, documentation, and final delivery checks.

## Recommended next task

Start with Prompt 6 only. The first implementation slice should establish the ingestion pipeline before retrieval or chat work, preserving the existing port/adapter boundaries.
