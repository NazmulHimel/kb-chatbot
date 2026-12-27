# KB Chatbot

A customer support chatbot for online shops. It answers in English or Bangla, from two sources:

- **Documents** (PDF, Word, web pages, text): hybrid search, answers with the sources they cite.
- **The shop's database:** it writes a read-only SQL query and explains the result.

It says "I don't know" instead of guessing. Helpful answers can be reused once they are approved,
web pages are checked for changes, and an admin panel shows what the knowledge base lacks. The chat
runs on its own page or as a widget on other websites.

| Part | Built with |
| --- | --- |
| Backend, `backend/` | Python 3.11, FastAPI, SQLite with sqlite-vec and FTS5 |
| Frontend, `frontend/` | Next.js 16, TypeScript, Tailwind CSS, shadcn/ui |
| Models | Embeddings: BAAI/bge-m3, on your PC. Answers: Groq's API, or a local model with Ollama |

**Contents:** [How it works](#how-it-works) · [Start on Windows](#start-on-windows) ·
[Start with Docker](#start-with-docker) · [Load data](#load-data) · [Widget](#widget) ·
[Measure the answers](#measure-the-answers) · [Switch to Ollama](#switch-to-ollama) ·
[Switch to pgvector](#switch-to-pgvector) · [Development](#development) · [Settings](#settings) ·
[Decisions](#decisions)

## How it works

```mermaid
flowchart LR
    user["Browser<br/>chat, admin panel"] --> next
    site["Other website<br/>with the widget"] --> next
    next["Next.js<br/>login cookies, forwards calls"] --> api["FastAPI<br/>login, limits"]

    subgraph turn ["One question"]
        guard["Guardrails"] --> rewrite["Make follow-ups<br/>standalone"] --> route{"Route"}
        route -->|documents| search["Hybrid search"]
        route -->|shop data| sql["Write, check and<br/>run SQL"]
        route -->|both| search & sql
        route -->|small talk| answer
        search --> answer["Answer with sources"]
        sql --> answer
    end

    api --> guard
    search <--> vectors[("vectors.db<br/>vectors, full text")]
    sql <--> shop[("shop.db<br/>read-only")]
    rewrite & route & sql & answer <--> llm["Language model<br/>Groq or Ollama"]

    upload["Uploads, web pages"] --> ingest["Parse, split, embed"] --> vectors
    ingest --> app[("app.db<br/>documents, chats, users")]
    answer --> votes["Votes"] --> review["Approval"] --> vectors
```

The backend is one program in layers: `api` → `application` → `domain` ← `infrastructure`. The
domain defines what it needs as interfaces ("ports"), and `core/container.py` plugs in the parts
that provide it. Locks, jobs and limits live in memory, so **run exactly one backend process**.

## Start on Windows

You need Python 3.11, [Node.js 24](https://nodejs.org) and a free API key from
[Groq](https://console.groq.com/keys). The packages and the embedding model take about 7 GB. All
commands are for PowerShell and start in the project folder. Its path may have **at most 49
characters**, for example `C:\kb-chatbot`: Windows does not allow longer paths for the demo documents.

**1. Backend**

```powershell
Copy-Item .env.example .env      # then open .env and fill in KBBOT_LLM__API_KEY
cd backend
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev,ml,data]" -c constraints.txt
.\.venv\Scripts\python.exe -m alembic upgrade head        # creates data/app.db
.\.venv\Scripts\python.exe scripts\check_llm.py           # does the API key work?
```

**2. Demo shop and demo documents** (more under [Load data](#load-data)). The first command that
needs the embedding model downloads it, 4.5 GB (the model in two file formats):

```powershell
.\.venv\Scripts\python.exe scripts\seed_shop_db.py
.\.venv\Scripts\python.exe scripts\load_sql_examples.py --limit 50
.\.venv\Scripts\python.exe scripts\load_hf_datasets.py --limit 2000
```

**3. Your login.** It asks for a password that you do not see while typing:

```powershell
.\.venv\Scripts\python.exe scripts\create_admin.py --email you@example.com
```

**4. Start the backend** and leave the window open:

```powershell
.\.venv\Scripts\python.exe -m uvicorn kbbot.main:create_app --factory --port 8000
```

**5. Start the frontend** in a second window:

```powershell
cd frontend
npm ci
npm run build
npm start
```

Open <http://localhost:3000> and log in. Try "How do I track my refund?" and "How many orders were
delivered last month?". After a start, the first question waits until the embedding model is loaded.

If something does not work: <http://127.0.0.1:8000/api/v1/health> shows whether the database is
ready, and the backend's window shows errors. "Too many requests" usually means that the limit of
Groq's free plan is reached.

`backend\tasks.ps1` has short forms of the backend commands. Windows may refuse to run it because it
is not signed; the commands above always work.

## Start with Docker

Runs the whole app in containers, with Docker Desktop started. Settings and the Groq key come from
`.env`, as above. From the project folder:

```powershell
docker compose up -d --build --wait   # http://localhost:3000
docker compose exec backend python scripts/create_admin.py --email you@example.com
docker compose logs -f backend        # what it is doing
docker compose down                   # stop; the data stays
```

- **The first time takes a while.** The build downloads the Python packages, and the first start
  downloads the embedding model (4.5 GB). The site opens before the model is there; the first
  question waits for it. The images take about 4 GB, the backend up to 2.5 GB of memory.
- **Set `KBBOT_AUTH__SECRET_KEY` in `.env`** (`.env.example` says how). Without it, every restart
  makes a new one and access tokens stop working.
- **The containers have their own data**, in Docker volumes, not in the folder `data/`: SQLite's
  locks do not work reliably between Windows and a container. `docker compose down -v` deletes it.
- Every start brings the database up to date first.
- If port 3000 is taken: `$env:KBBOT_WEB_PORT = 3100` before `docker compose up`.

Demo data ([what it is](#load-data)):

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
login limits count by it), pass on the `Host`, set `X-Forwarded-Proto: https` (login cookies are then
only sent over HTTPS) and send `Strict-Transport-Security`. Set `KBBOT_APP__ENV=production`; the
backend then refuses to start without a secret key. Never publish the backend's port, and never run
more than one backend: its locks and limits live in memory.

## Load data

**Your own documents and web pages:** in the admin panel under *Sources*. They are read in the
background. Web pages are checked for changes every hour, and the shop's tables once a day;
*Knowledge review* shows learned answers whose source has changed.

**Demo data,** from `backend`. Every script explains its options with `--help`, and all can be run
again safely:

| Command (`.\.venv\Scripts\python.exe scripts\...`) | What it loads |
| --- | --- |
| `seed_shop_db.py` | `data/shop.db`: 500 customers, 200 products, 3,000 orders over 18 months, prices in BDT. Replaces an existing file only with `--force` |
| `load_sql_examples.py --limit 50` | 20 example queries for this shop and 50 general patterns ([gretelai/synthetic_text_to_sql](https://huggingface.co/datasets/gretelai/synthetic_text_to_sql)), as models for writing SQL. Leaves examples alone that an admin edited or rejected |
| `load_hf_datasets.py --limit 2000` | Customer service questions and answers, one document per topic ([Bitext](https://huggingface.co/datasets/bitext/Bitext-customer-support-llm-chatbot-training-dataset)) |

**Another shop database:** put it at `KBBOT_DB__SHOP_DB_PATH`. It must be SQLite. The bot only uses
tables with a `tenant_id` column. Describe the tables in the admin panel under *Shop tables*; good
descriptions lead to better queries.

**A second shop (tenant):** `create_admin.py --tenant acme --tenant-name "Acme" --email ...`. Each
tenant only sees its own documents, chats and shop rows.

**Backup:** stop the backend and copy the folder `data`.

## Widget

Create a key in the admin panel under *Website widget*. It lists the websites that may show the chat.
Then add this line to their pages:

```html
<script src="https://your-chat-site/embed.js" data-key="wk_..." data-lang="en" defer></script>
```

`data-lang` is `en` or `bn`. Visitors get answers from documents only. Turn on shop data for internal
sites only: a visitor could then ask for the revenue or for somebody else's order.

## Measure the answers

61 fixed questions (documents, shop data, Bangla) with known answers. A second model grades them. The
run uses the settings of `.env` but documents and shop data of its own; it never touches `data`:

```powershell
cd backend
.\.venv\Scripts\python.exe scripts\eval.py run before
$env:KBBOT_RAG__RERANK_TOP_N = "8"                              # try a setting
.\.venv\Scripts\python.exe scripts\eval.py run after
Remove-Item Env:KBBOT_RAG__RERANK_TOP_N
.\.venv\Scripts\python.exe scripts\eval.py compare before after
```

**On Groq's free plan one run takes two days,** because it allows about 45 questions a day. The run
stops by itself, and the same command continues it, as long as the code, the questions and the
settings have not changed. `eval.py report before` shows the numbers and every wrong answer.

## Switch to Ollama

With [Ollama](https://ollama.com) the answers come from a model on your own PC: no key, no limits, and
nothing leaves the PC. **Not tried or measured with this project yet.** Expect a small model to do
worse, above all with SQL and Bangla, and measure it first (see above).

```powershell
ollama pull qwen2.5:7b-instruct      # 4.7 GB
```

In `.env`, then restart the backend:

```ini
KBBOT_LLM__PROVIDER=ollama
KBBOT_LLM__MODEL=qwen2.5:7b-instruct
KBBOT_LLM__BASE_URL=http://localhost:11434/v1
KBBOT_LLM__TIMEOUT=120
```

`scripts\check_llm.py` tests the connection. If answers ignore the documents, Ollama may be cutting
off long questions: give it more room with the environment variable `OLLAMA_CONTEXT_LENGTH=8192`.

Or keep Groq and use Ollama only when Groq refuses or fails: leave the lines above as they were and
set `KBBOT_LLM__FALLBACK_ENABLED=true`. For Docker see [Start with Docker](#start-with-docker).

## Switch to pgvector

**This is not built yet, so there is no setting for it.** SQLite is enough for one server and up to
about a million passages ([ADR 0002](docs/adr/0002-vector-store.md)). The code is prepared: only one
class knows how vectors are stored. The change would be:

1. Add `PgVectorStore` in `backend/src/kbbot/infrastructure/vector/`. It provides the methods of
   `VectorStorePort` (`domain/ports/vector_store.py`), plus `initialize` and `close`: a
   `vector(1024)` column with an HNSW index, and a `tsvector` column for keywords. PostgreSQL has no
   word rules for Bangla, so use its `simple` configuration.
2. Add settings for the address, and choose the class in `backend/src/kbbot/core/container.py`.
3. Run the existing tests of `SqliteVecStore` against the new class as well.
4. Fill the new store: load all documents and SQL examples again, and approve the verified answers
   again.

The other data can stay in `app.db`. Moving it to PostgreSQL too would also allow more than one
backend, but then the locks, jobs and limits have to leave the memory as well.

## Development

```powershell
cd backend
.\.venv\Scripts\python.exe -m ruff check .
.\.venv\Scripts\python.exe -m ruff format --check .
.\.venv\Scripts\python.exe -m mypy src
.\.venv\Scripts\python.exe -m pytest            # add -m slow for the tests with real models
cd ..\frontend
npm run dev                                     # the site, updated while you edit
npm run check                                   # API types, format, lint, types, tests, build
npm run e2e                                     # browser tests; they start their own servers
```

After a change to the API, renew its description and the types made from it, from the project folder:

```powershell
.\backend\.venv\Scripts\python.exe backend\scripts\export_openapi.py
npm --prefix frontend run types:api
```

`.github/workflows/ci.yml` runs all this on every push, on Linux and without any keys. On `main` it
also builds the Docker images and starts them once; they are not published. Outside production, the
API's documentation is at <http://127.0.0.1:8000/docs>.

## Settings

In `.env` in the project folder; restart the backend after a change. What is not there has the default
below. `.env.example` is a template.

**General**

| Setting | Default | Meaning |
| --- | --- | --- |
| `KBBOT_APP__NAME` | `KB Chatbot` | Name in the API's documentation |
| `KBBOT_APP__ENV` | `development` | `development`, `test` or `production`. Production needs a secret key and hides the API's documentation |
| `KBBOT_APP__DEBUG` | `false` | More detail when something fails; must be off in production |
| `KBBOT_APP__LOG_LEVEL` | `INFO` | `DEBUG`, `INFO`, `WARNING` or `ERROR` |
| `KBBOT_APP__LOG_JSON` | `true` | Log lines as JSON; `false` is easier to read |
| `KBBOT_APP__CORS_ORIGINS` | empty | Sites whose pages may call the API directly. The frontend and the widget do not need it |

**Databases**

| Setting | Default | Meaning |
| --- | --- | --- |
| `KBBOT_DB__APP_DB_URL` | `sqlite+aiosqlite:///data/app.db` | Documents, chats, users |
| `KBBOT_DB__SHOP_DB_PATH` | `data/shop.db` | The shop's data, only read |
| `KBBOT_DB__ECHO` | `false` | Log every SQL statement of the app |

**Search index**

| Setting | Default | Meaning |
| --- | --- | --- |
| `KBBOT_VECTOR__SQLITE_PATH` | `data/vectors.db` | Vectors and full text |
| `KBBOT_VECTOR__DIM` | `1024` | Length of a vector; must fit the embedding model |

**Language model**

| Setting | Default | Meaning |
| --- | --- | --- |
| `KBBOT_LLM__PROVIDER` | `groq` | `groq` or `ollama` |
| `KBBOT_LLM__MODEL` | `openai/gpt-oss-120b` | Model that writes the answers |
| `KBBOT_LLM__BASE_URL` | `https://api.groq.com/openai/v1` | Address of its OpenAI-compatible API |
| `KBBOT_LLM__API_KEY` | empty | Your key. **Secret** |
| `KBBOT_LLM__TIMEOUT` | `30.0` | Seconds to wait for the model |
| `KBBOT_LLM__MAX_RETRIES` | `3` | Further tries after a limit or an outage |
| `KBBOT_LLM__TEMPERATURE` | `0.1` | 0 = always the likeliest words, up to 2 |
| `KBBOT_LLM__FALLBACK_ENABLED` | `false` | Use a second model when the first refuses or fails |
| `KBBOT_LLM__FALLBACK_MODEL` | `qwen2.5:7b-instruct` | The second model |
| `KBBOT_LLM__FALLBACK_BASE_URL` | `http://localhost:11434/v1` | Its address. In Docker, `KBBOT_DOCKER_OLLAMA_URL` replaces it |

**Embeddings**

| Setting | Default | Meaning |
| --- | --- | --- |
| `KBBOT_EMBEDDING__MODEL_NAME` | `BAAI/bge-m3` | Model that turns text into vectors. After a change, load all documents again |
| `KBBOT_EMBEDDING__DEVICE` | `auto` | `auto`, `cpu` or `cuda` |
| `KBBOT_EMBEDDING__BATCH_SIZE` | `16` | Texts at a time; less needs less memory |
| `KBBOT_EMBEDDING__QUERY_CACHE_SIZE` | `1024` | Questions whose vectors are remembered |
| `KBBOT_EMBEDDING__PRELOAD` | `true` | Load the model at the start instead of with the first question |

**Search in documents**

| Setting | Default | Meaning |
| --- | --- | --- |
| `KBBOT_RAG__CHUNK_SIZE` | `512` | Longest passage, in tokens. Applies to documents loaded from then on |
| `KBBOT_RAG__CHUNK_OVERLAP` | `64` | Tokens repeated from the passage before |
| `KBBOT_RAG__TOP_K` | `30` | Passages each search finds |
| `KBBOT_RAG__RERANK_TOP_N` | `5` | Passages the model gets to read |
| `KBBOT_RAG__USE_RERANKER` | `false` | Sort the passages with a second model: better, but slow without a graphics card |
| `KBBOT_RAG__RERANKER_MODEL` | `BAAI/bge-reranker-v2-m3` | That model |
| `KBBOT_RAG__RRF_K` | `60` | How evenly vector and keyword search are mixed |
| `KBBOT_RAG__VERIFIED_ANSWER_THRESHOLD` | `0.85` | How similar a question must be to reuse an approved answer (0 to 1) |

**Loading documents**

| Setting | Default | Meaning |
| --- | --- | --- |
| `KBBOT_INGESTION__UPLOAD_DIR` | `data/uploads` | Uploaded files |
| `KBBOT_INGESTION__MAX_UPLOAD_MB` | `20` | Largest file |
| `KBBOT_INGESTION__ALLOWED_EXTENSIONS` | `[".pdf", ".docx", ".html", ".htm", ".md", ".txt", ".csv"]` | Accepted file types |
| `KBBOT_INGESTION__URL_TIMEOUT` | `20.0` | Seconds to wait for a web page |
| `KBBOT_INGESTION__URL_MAX_BYTES` | `5000000` | Largest web page |
| `KBBOT_INGESTION__URL_ALLOW_PRIVATE` | `false` | Allow pages in your own network. Keep it off on a server |
| `KBBOT_INGESTION__USE_DOCLING` | `true` | Read layout, tables and scans in PDF and Word (needs the `ml` packages) |

**Shop questions**

| Setting | Default | Meaning |
| --- | --- | --- |
| `KBBOT_SQL__ROW_LIMIT` | `200` | Most rows a query returns |
| `KBBOT_SQL__TIMEOUT_S` | `5.0` | Seconds a query may run |
| `KBBOT_SQL__MAX_RETRIES` | `2` | Tries to repair a wrong query |
| `KBBOT_SQL__SCHEMA_TOP_K` | `5` | Tables shown to the model |
| `KBBOT_SQL__EXAMPLE_TOP_K` | `4` | Example queries shown to it |
| `KBBOT_SQL__PATTERN_TOP_K` | `2` | General patterns shown to it |
| `KBBOT_SQL__TIMEZONE` | `Asia/Dhaka` | The shop's time zone, for "today" and "last month" |

**Chat**

| Setting | Default | Meaning |
| --- | --- | --- |
| `KBBOT_CHAT__HISTORY_MESSAGES` | `6` | Earlier messages used to understand a follow-up |
| `KBBOT_CHAT__MAX_QUESTION_CHARS` | `2000` | Longest question |
| `KBBOT_CHAT__MAX_ANSWER_TOKENS` | `1024` | Longest answer, including the model's thinking |

**Learning**

| Setting | Default | Meaning |
| --- | --- | --- |
| `KBBOT_LEARNING__AUTO_APPROVE_THRESHOLD` | `3` | Agreeing users that approve an answer; `0` = only admins |
| `KBBOT_LEARNING__GAP_WINDOW_DAYS` | `7` | Days the report of open questions covers |
| `KBBOT_LEARNING__GAP_SIMILARITY` | `0.7` | How similar questions must be to form one topic (0 to 1) |

**Background jobs**

| Setting | Default | Meaning |
| --- | --- | --- |
| `KBBOT_JOBS__MAX_CONCURRENCY` | `2` | Jobs at the same time |
| `KBBOT_JOBS__SCHEDULER_ENABLED` | `true` | Check web pages and shop tables regularly |
| `KBBOT_JOBS__URL_RESYNC_MINUTES` | `60` | Minutes between checks of web pages |
| `KBBOT_JOBS__SCHEMA_RESYNC_HOURS` | `24` | Hours between checks of the shop's tables |

**Logins**

| Setting | Default | Meaning |
| --- | --- | --- |
| `KBBOT_AUTH__SECRET_KEY` | empty | Signs logins; at least 32 random characters. Empty: a new one at every start. **Secret** |
| `KBBOT_AUTH__ACCESS_TOKEN_MINUTES` | `15` | How long a login is valid without renewal |
| `KBBOT_AUTH__REFRESH_TOKEN_DAYS` | `14` | How long you stay logged in without using it |
| `KBBOT_AUTH__FREE_LOGIN_FAILURES` | `5` | Wrong passwords before waiting starts |
| `KBBOT_AUTH__MAX_LOGIN_WAIT_SECONDS` | `900` | Longest wait after wrong passwords |
| `KBBOT_AUTH__WIDGET_TOKEN_MINUTES` | `30` | How long a widget visitor's token is valid; it renews itself |

**Limits**

| Setting | Default | Meaning |
| --- | --- | --- |
| `KBBOT_SECURITY__RATE_LIMIT` | `120/minute` | Calls per user or visitor |
| `KBBOT_SECURITY__CHAT_RATE_LIMIT` | `20/minute` | Questions per user or visitor |
| `KBBOT_SECURITY__TENANT_CHAT_RATE_LIMIT` | `200/minute` | Questions per shop |
| `KBBOT_SECURITY__LOGIN_RATE_LIMIT` | `10/minute` | Login attempts per address |
| `KBBOT_SECURITY__WIDGET_SESSION_RATE_LIMIT` | `10/minute` | New widget visitors per key and address |
| `KBBOT_SECURITY__WIDGET_KEY_RATE_LIMIT` | `600/minute` | New widget visitors per key |
| `KBBOT_SECURITY__MAX_BODY_KB` | `1024` | Largest request, except uploads |

**Others**

| Setting | Default | Meaning |
| --- | --- | --- |
| `HF_HOME` | `data/hf-cache` | Downloaded models |
| `KBBOT_API_URL` | `http://127.0.0.1:8000` | Where the frontend finds the backend. In `frontend/.env.local` |
| `KBBOT_WEB_PORT` | `3000` | Docker only: port of the site |
| `KBBOT_DOCKER_OLLAMA_URL` | `http://ollama:11434/v1` | Docker only: address of the second model |

## Decisions

Why it is built this way, one page each:

- [0001: One program in layers](docs/adr/0001-architecture.md)
- [0002: Vector store on SQLite](docs/adr/0002-vector-store.md)
- [0003: Language models through one adapter](docs/adr/0003-llm-providers.md)
- [0004: Learning from votes, after approval](docs/adr/0004-learning-with-approval.md)
- [0005: Keeping documents and index consistent](docs/adr/0005-ingestion-consistency.md)
- [0006: Login tokens stay on the web server](docs/adr/0006-login-and-forwarding.md)

What was built when, and what is open: [docs/IMPLEMENTATION_PLAN.md](docs/IMPLEMENTATION_PLAN.md).
