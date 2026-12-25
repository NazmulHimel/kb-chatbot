# ADR 0001: Modular monolith with clean (hexagonal) architecture

- Status: accepted
- Date: 2026-12-19

## Context

KB Chatbot starts on one Windows PC (GTX 1660 SUPER, 6 GB) with free models, and must later run as
a multi-tenant SaaS. The tools we start with (SQLite, Groq, bge-m3) are likely to be replaced as
load grows (pgvector, other LLM providers, hosted embeddings).

## Decision

- One deployable backend (`backend/src/kbbot`), split into layers:
  `api -> application -> domain <- infrastructure`, plus `core` (settings, logging, DI, errors).
- `domain` holds entities (frozen dataclasses), value objects, domain errors and ports
  (`typing.Protocol`). It imports no framework code.
- `application` holds small use-case classes that receive ports by constructor injection.
- `infrastructure` holds adapters for each port. Only `core/container.py` knows concrete adapters.
- Every record carries `tenant_id` from day one.

## Why SQLite + sqlite-vec now, pgvector later

- Zero operations: one file, no server, works offline on Windows; good enough for tens of
  thousands to low millions of chunks with `vec0` KNN plus FTS5 BM25 for hybrid search.
- The same database engine serves the app data and the demo shop database, which keeps the first
  version simple to install.
- Its limits (single writer, no horizontal scale, brute-force KNN) matter only at SaaS scale.
  Because the vector store sits behind `VectorStorePort`, moving to PostgreSQL + pgvector means
  writing one `PgVectorStore` adapter and choosing it in
  `core/container.py`; use cases do not change.

## Consequences

- Slightly more files and indirection than a script-style app.
- Unit tests run against in-memory fakes of the ports, so they stay fast.
- Swapping a provider is a local change in `infrastructure` and `core/container.py`.
