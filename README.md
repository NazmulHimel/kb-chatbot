# KB Chatbot

A knowledge-base chatbot SaaS. Version 1 is an e-commerce customer support bot that answers from
documents (RAG over SQLite + sqlite-vec + FTS5) and from a shop database (Text-to-SQL), in English
or Bangla, with citations. The knowledge base updates itself from sources and verified feedback.

- Backend: Python 3.11, FastAPI, clean/hexagonal modular monolith (`backend/src/kbbot`).
- Embeddings: BAAI/bge-m3 (local). LLM: Groq (OpenAI-compatible API), Ollama optional.
- Frontend: Next.js (added in a later phase).

Architecture decisions live in [`docs/adr/`](docs/adr/). The step-by-step build plan is
[`docs/DEVELOPMENT_PROMPTS.md`](docs/DEVELOPMENT_PROMPTS.md).

## Backend quick start (Windows PowerShell)

```powershell
cd backend
.\tasks.ps1 install      # creates .venv (Python 3.11) and installs dev dependencies
Copy-Item ..\.env.example ..\.env   # then fill in KBBOT_LLM__API_KEY
.\tasks.ps1 lint
.\tasks.ps1 typecheck
.\tasks.ps1 test
.\tasks.ps1 run          # http://127.0.0.1:8000/api/v1/health
```
