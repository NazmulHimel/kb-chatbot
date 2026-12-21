# KB Chatbot

A knowledge-base chatbot SaaS. Version 1 is an e-commerce customer support bot that answers from
documents (RAG over SQLite + sqlite-vec + FTS5) and from a shop database (Text-to-SQL), in English
or Bangla, with citations. The knowledge base updates itself from sources and verified feedback.

- Backend: Python 3.11, FastAPI, clean/hexagonal modular monolith (`backend/src/kbbot`).
- Embeddings: BAAI/bge-m3 (local). LLM: Groq (OpenAI-compatible API), Ollama optional.
- Frontend: Next.js, TypeScript, Tailwind CSS, shadcn/ui (`frontend/`, being built in Phase 3).

Architecture decisions live in [`docs/adr/`](docs/adr/). The step-by-step build plan is
[`docs/DEVELOPMENT_PROMPTS.md`](docs/DEVELOPMENT_PROMPTS.md).

## Backend quick start (Windows PowerShell)

```powershell
cd backend
.\tasks.ps1 install                 # creates .venv (Python 3.11) and installs dev dependencies
Copy-Item ..\.env.example ..\.env   # then fill in KBBOT_LLM__API_KEY (Groq)
.\tasks.ps1 migrate                 # creates data/app.db with Alembic
.\tasks.ps1 check                   # ruff + mypy --strict + pytest
.\tasks.ps1 run                     # http://127.0.0.1:8000/api/v1/health
```

If Windows refuses `tasks.ps1` because it is not signed, run the commands inside it directly, for
example `.\.venv\Scripts\python.exe -m alembic upgrade head` instead of `.\tasks.ps1 migrate`.

Local models (bge-m3 embeddings, bge reranker, docling PDF/DOCX parsing) need PyTorch and are
an optional extra, so the first install stays small. Models download to `data/hf-cache`
(`HF_HOME`) on first use. Without docling, PDF and DOCX are parsed with pypdf and python-docx:

```powershell
.\tasks.ps1 install-ml     # pip install -e ".[dev,ml]"
.\tasks.ps1 test-slow      # runs the @slow tests that load the real models
.\tasks.ps1 install-data   # pip install -e ".[dev,data]" (Hugging Face datasets, Faker)
```

### Demo shop database

Text-to-SQL answers questions from a read-only shop database. Create `data/shop.db`: tenant `demo` gets 500 customers, 200 products and 3,000 orders over 18 months, with BDT prices. Tenant `acme` gets a tiny shop. Faker comes with `.\tasks.ps1 install`. The script refuses to replace an existing file unless you pass `--force`:

```powershell
.\.venv\Scripts\python.exe scripts\seed_shop_db.py   # --help for --seed, --today, --force
```

Then load the few-shot SQL examples: 20 hand-written ones for the shop schema, plus query
patterns from the gretelai/synthetic_text_to_sql dataset (retail-like domains, SQLite-compatible
queries only). This needs the ml extra and a migrated database, plus the data extra unless you
pass `--no-gretel`. Running it again is safe, and examples an admin edited or rejected are left
as they are:

```powershell
.\.venv\Scripts\python.exe scripts\load_sql_examples.py --limit 50   # --help for options
```

### Demo knowledge base

With both extras installed and the database migrated, load the Bitext customer-support
dataset as one FAQ document per intent for the `demo` tenant. Running it again skips
unchanged documents:

```powershell
.\.venv\Scripts\python.exe scripts\load_hf_datasets.py --limit 2000   # --help for options
```

Add your own knowledge through the API (tenant from the `X-Tenant-ID` header, default `demo`).
Ingestion runs in the background; poll the returned job:

```powershell
curl.exe -F "file=@returns.pdf" http://127.0.0.1:8000/api/v1/sources/upload
curl.exe -H "Content-Type: application/json" -d '{\"url\": \"https://example.com/help\"}' http://127.0.0.1:8000/api/v1/sources/url
curl.exe http://127.0.0.1:8000/api/v1/jobs/<job id>
curl.exe http://127.0.0.1:8000/api/v1/documents
```

While the server runs, it checks all web pages again every hour and the shop schema every day
(first one minute after the start). Only changed pages are indexed again, and answers learned from
a changed passage go back to review. `KBBOT_JOBS__SCHEDULER_ENABLED=false` turns this off. To check
now:

```powershell
curl.exe -X POST http://127.0.0.1:8000/api/v1/admin/resync
```

## Frontend quick start

Needs Node.js 24 (with nvm: `nvm install 24`, then `nvm use 24`):

```powershell
cd frontend
npm install
Copy-Item .env.example .env.local   # optional: the defaults fit a local backend
npm run dev                         # http://localhost:3000
npm run check                       # API types, format, lint, types, tests, production build
```

After changing the backend's API, update its schema and the types generated from it:

```powershell
.\backend\.venv\Scripts\python.exe backend\scripts\export_openapi.py
npm --prefix frontend run types:api
```

`npm run dev` and `npm start` only accept connections from this computer: there is no login yet, and
the frontend passes calls on to the backend. The documentation that matches the installed Next.js
version is in `frontend/node_modules/next/dist/docs`.
