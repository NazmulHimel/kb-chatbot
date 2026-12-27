# KB Chatbot implementation plan

This file is the project-owned execution plan. `docs/DEVELOPMENT_PROMPTS.md` is the source of requirements; this document tracks audit findings and implementation progress.

## Project status

- Phase 1, Prompts 1-5: implemented and committed.
- Phase 2: Step 0 (prep), 6.1 (parsers), 6.2 (chunker), 6.3 (ingest/delete use cases), 6.4 (job queue, URL fetcher), 6.5 (API routes) and 6.6 (Hugging Face loader, code) are done, and so is Prompt 7 (7.1 rank fusion, 7.2 Retrieve use case), plus 8.1 (shop database seed), 8.2 (read-only shop adapter), 8.3 (schema catalog and admin schema API), 8.4 (SQL examples loader), 8.5 (SQL validator) and 8.6 (SQL generation), so Prompt 8 is complete. Prompt 6 is complete; the real dataset load works since the fix of 2026-12-22 (see below). Prompt 9 (chat orchestration) is complete: 9.1 (guardrails and PII masking), 9.2 (follow-up rewriting), 9.3 (router), 9.4 (answer use case) and 9.5 (chat API with SSE). Prompt 10 (learning loop) is complete: 10.1 (feedback and auto-approval), 10.2 (review), 10.3 (gap report) and 10.4 (re-sync and scheduler). All code of Phase 2 is done. See [docs/plans/phase-02.md](plans/phase-02.md).
- Backend quality gate: Ruff passes, strict MyPy passes, 1754 non-slow tests pass, 2 (one `slow`, one `eval`) are deselected by default, coverage is 98% statements.
- Frontend quality gate: `npm run check` in `frontend/` (needs Node 24) passes with 311 tests. Browser tests: `npm run e2e` (7 tests; starts the backend with fake models, a test user and a widget key, and a production build itself). All pass.
- Identity since 13.2: tenant, user and role come only from the access token (`Authorization: Bearer …`, from `POST /api/v1/auth/login`). `X-Tenant-ID` and `X-User-ID` are no longer read. Since 13.3 the site keeps both tokens in `httpOnly` cookies and its forwarding route adds the access token; `/chat` needs a login, `/admin` an admin. Since 13.4 the widget needs a widget key (`data-key`); its visitors get a 30-minute visitor token and answers from documents only, unless the key allows shop data.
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

- [x] 10.1 Feedback recording and auto-approval.
- [x] 10.2 Review use cases and admin API.
- [x] 10.3 Knowledge-gap report.
- [x] 10.4 Re-sync use case and scheduler.

## Phase 3 — Product and delivery (Prompts 11-14)

Detailed plan: [docs/plans/phase-03.md](plans/phase-03.md) (approved 2026-12-21). Steps are in the order they will be built: login comes before the admin panel.

### Prompt 11 — Chat UI and widget

- [x] 11.1 Backend for the chat page (conversation list, own rating, passages, stopped answers, OpenAPI export).
- [x] 11.2 Frontend scaffold.
- [x] 11.3 Connection to the API and the answer stream.
- [x] 11.4 Chat page.
- [x] 11.5 Conversations, language switch, accessibility.
- [x] 11.6 Widget and browser tests.

### Prompt 13, part 1 — Login and security

- [x] 13.1 Users and first admin.
- [x] 13.2 Tokens and roles in the backend.
- [x] 13.3 Login in the frontend.
- [x] 13.4 Widget keys.
- [x] 13.5 Hardening (rate limits, headers, production checks, personal columns in SQL).

### Prompt 12 — Admin panel

- [x] 12.1 Backend for the panel (conversations, statistics).
- [x] 12.2 Frame and sources.
- [x] 12.3 Knowledge review.
- [x] 12.4 Schema.
- [x] 12.5 Insights.
- [x] 12.6 Conversations and widget keys.

### Prompt 13, part 2 — Evaluation

- [x] 13.6 Sixty evaluation questions.
- [x] 13.7 Evaluation script and comparison.

### Prompt 14 — Packaging, CI, documentation

- [x] 14.1 Docker.
- [x] 14.2 CI.
- [x] 14.3 README and ADRs.
- [x] 14.4 Final check from a fresh clone.

## Recommended next task

All steps of the plan are done; the baseline evaluation is complete (58 of 60 right, `backend/tests/eval/results/baseline.json`). Open:

1. **CI has never really run.** The first push (2026-12-25) started it, but GitHub refused every job: "your account is locked due to a billing issue". The user has to solve that on GitHub, then start the run again; fix what it finds.
2. **Finish the evaluation run `no-promises`** (started 2026-12-27; about two days on Groq's free plan). In `backend`: `.\.venv\Scripts\python.exe scripts\eval.py run no-promises`, again each day until it is done, then `eval.py compare baseline no-promises`. It measures the new answer prompt (`answer.v2`), see 14.4 in [the plan](plans/phase-03.md). Do not change `backend/src`, the questions or the settings before it is done. If answers got worse, remove `answer.v2.md.jinja`: the bot then uses version 1 again.
3. Merge `feature/phase-03` into `main` when CI is green. Only there the Docker images are built.

`onnxruntime` was installed in `backend/.venv` on 2026-12-27, and `docker/check_ocr.py` reads its test picture there.

**Still open for the user:** `data/app.db` was migrated to 0008 on 2026-12-23 with the user's permission (backup of the 0006 file first; 27 documents kept), and to 0009 (indexes only) the same day, again with permission and a backup (`data/app.before-0009.db`). It has no user yet, so nobody can log in on the real data. In `backend`, in PowerShell: `.\.venv\Scripts\python.exe scripts\create_admin.py --email <their e-mail>` and type the password at the hidden prompt. Optional: `KBBOT_AUTH__SECRET_KEY` in `.env` (see `.env.example`), so access tokens survive a backend restart. The frontend needs Node 24: it is installed with nvm (24.24.0), `nvm use 24` switches to it.

Before the server goes on the internet (README, "Start with Docker"): a reverse proxy with TLS in front of Next.js that replaces `X-Forwarded-For` with the real address (otherwise a script can choose its address for the login and visitor-token limits) and sends HSTS; `KBBOT_APP__ENV=production`, which refuses to start without a token secret of 32+ characters and the Groq key; one backend process (rate limits and locks live in memory). `.env` on this PC sets `KBBOT_SECURITY__RATE_LIMIT=60/minute`, half the new default: fine for the chat, maybe tight for the admin panel; and `KBBOT_APP__CORS_ORIGINS=["http://localhost:3000"]`, which nothing needs (the browser only talks to Next.js) and can be removed.

**Fixed 2026-12-22: the FAQ can be loaded on Windows.** `datasets` converted the download to Arrow files under `data/hf-cache/datasets/...`, a path with the dataset's name twice: 263 characters, over the Windows limit of 260. Both loader scripts now read through `kbbot/infrastructure/hf_datasets.py`: the files are downloaded once into the hub cache and read from there as a stream, without Arrow files. Tried on a copy: 27 FAQ documents in 1.5 minutes, a second run skips all of them, and `load_sql_examples.py` works the same way. (The same day `data/app.db` was migrated to 0006 and the FAQ loaded, with the user's permission.)

Smaller open point: enable the fallback LLM (Groq's free tier limits quick bursts; one turn makes up to 4 calls, and the 11.4 browser run hit the limit after a few quick questions). The ml and data extras are installed locally and the SQL examples are loaded for `demo` (20 hand-written, 50 gretel; bge-m3 cached in `data/hf-cache`).
