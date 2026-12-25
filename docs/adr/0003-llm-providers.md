# ADR 0003: Language models through one OpenAI-compatible adapter

- Status: accepted
- Date: 2026-12-25 (records decisions made from 2026-12-19 on)

## Context

One chat turn makes up to four model calls: making a follow-up question standalone, choosing the
route, writing SQL, and writing the answer. The project starts on Groq's free tier, which limits
requests and tokens per minute and per day. It must be possible to use another provider, or a local
model, without touching the chat logic. Some calls need JSON, and models sometimes return invalid
JSON.

## Decision

- **One port, `LLMPort`** (`domain/ports/llm.py`): `complete`, `stream` and `complete_json`. Use
  cases know nothing else about language models.
- **One adapter, `OpenAICompatibleLLM`,** on the `openai` SDK. Groq and Ollama speak the same
  protocol, so provider, model and address are settings, not code. No LangChain or LiteLLM: three
  methods do not justify another layer.
- **The adapter owns the difficult parts:**
  - Rate limits, server errors and timeouts are retried with growing pauses. The SDK's own retries
    are off, so that nothing is retried twice over.
  - A stream is only retried while it is being opened. If it breaks later, it fails: the customer
    has already read the first half.
  - Provider errors become `RateLimited`, `LLMUnavailable` or `LLMOutputInvalid`.
  - `complete_json` checks the output against a Pydantic model. Invalid JSON gets one second try,
    with the list of errors.
- **Optional fallback, `FallbackLLM`:** on a rate limit or an outage the call goes to a second
  model, by design Ollama on the same machine. It is off by default, and it never takes over an
  answer that has already begun.
- **Without a model the bot still behaves sensibly:** if the router fails, the question goes to the
  documents; if rewriting fails, the question is used as it was typed.

## Consequences

- Another OpenAI-compatible provider needs only `KBBOT_LLM__BASE_URL`, `KBBOT_LLM__MODEL` and a key.
  `KBBOT_LLM__PROVIDER` only accepts `groq` and `ollama`. It names the provider in logs and errors
  and decides whether production insists on a key.
- A provider with its own protocol needs a second adapter behind the same port.
- With the fallback on, two models of different quality answer, and the customer does not see which
  one did (the log does: `llm.fallback`). The evaluation therefore runs without it.
- Prompts are written for and measured with `openai/gpt-oss-120b`. **A model change needs a new
  evaluation run** (`scripts/eval.py`); a smaller local model must be expected to do worse,
  above all at SQL and Bangla.
- Questions, passages from documents and rows of shop data are sent to the provider. A shop that
  does not allow this needs a local model.
