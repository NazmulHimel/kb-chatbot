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

`npm run dev` and `npm start` only accept connections from this computer. The documentation that matches the installed Next.js
version is in `frontend/node_modules/next/dist/docs`.

## Checks on GitHub

`.github/workflows/ci.yml` runs on every push: lint, types and tests of both parts and the browser
tests, on Linux and without any keys. On `main` it then also builds the Docker images and starts
them once. The images are not published. Tests that load the real models (`-m slow`) or ask the
language model (`-m eval`) only run on your PC.

## Docker

Runs the whole app in containers, with Docker Desktop started. Settings and the Groq key come from
`.env`, as above. From the project folder:

```powershell
docker compose up -d --build --wait   # http://localhost:3000
docker compose exec backend python scripts/create_admin.py --email you@example.com
docker compose logs -f backend        # what it is doing
docker compose down                   # stop; the data stays
```

- **The first time takes a while.** The build downloads the Python packages, and the first start
  downloads the embedding model (2.3 GB). The site opens before the model is there; the first
  question waits for it. The images take about 4 GB, the backend up to 2.5 GB of memory.
- **Set `KBBOT_AUTH__SECRET_KEY` in `.env`** (`.env.example` says how). Without it, every restart
  makes a new one and access tokens stop working.
- **The containers have their own data**, in Docker volumes, not in the folder `data/`: SQLite's
  locks do not work reliably between Windows and a container. `docker compose down -v` deletes it.
- Every start brings the database up to date first.
- If port 3000 is taken: `$env:KBBOT_WEB_PORT = 3100` before `docker compose up`.

Demo data (see above for what it is):

```powershell
docker compose exec backend python scripts/seed_shop_db.py
docker compose exec backend python scripts/load_sql_examples.py --limit 50
docker compose exec backend python scripts/load_hf_datasets.py --limit 2000
```

Or copy the data and the embedding model of this PC. Stop the backend that runs without Docker
first. **This replaces the data in the containers:**

```powershell
docker compose stop backend
docker compose run --rm --no-deps -v "${PWD}/data:/pc:ro" backend sh docker/copy_data.sh
docker compose up -d --wait
```

A local language model as a fallback for Groq (`KBBOT_LLM__FALLBACK_ENABLED=true` in `.env`):

```powershell
docker compose --profile ollama up -d --wait
docker compose exec ollama ollama pull qwen2.5:7b-instruct   # the model in KBBOT_LLM__FALLBACK_MODEL
```

To use an Ollama that already runs on this PC instead, set
`KBBOT_DOCKER_OLLAMA_URL=http://host.docker.internal:11434/v1` in `.env` and leave the profile out.

**Before others can use it:** the site only answers on this computer. Put a reverse proxy with HTTPS
in front of port 3000. It must *replace* `X-Forwarded-For` with the visitor's real address (the
login limits count by it) and send `Strict-Transport-Security`. Set `KBBOT_APP__ENV=production`; the
backend then refuses to start without a secret key. Never publish the backend's port, and never run
more than one backend: its locks and limits live in memory.
