# ADR 0005: Keeping app.db and the vector store consistent during ingestion

- Status: accepted
- Date: 2026-12-19

ADRs 0003 (LLM provider abstraction) and 0004 (self-learning with human approval) are reserved
for Prompt 14.

## Context

Ingesting a document writes to two SQLite files: `app.db` (the `documents` row with its
content hash, and its `chunks`) and `vectors.db` (one vector + FTS row per chunk, see
ADR 0002). One database transaction cannot span both files. A crash or error between the two
writes must never leave a state that:

- answers from content that was deleted or replaced, or
- stores a content hash for text that was never indexed, because re-sync would then skip the
  document forever.

## Decision

`IngestDocument` writes in this order. Each re-ingest gets **new chunk ids**:

1. **Upsert the new vectors.** The old vectors stay, so searches keep working.
2. **Save the document and its chunks in one `app.db` transaction**
   (`DocumentRepository.save_document_with_chunks`). The new content hash is stored only
   together with the chunks it describes.
   - On failure: delete the new vectors (`delete_ids`) and re-raise. The old state is intact
     and the old hash is still stored, so the next run retries.
3. **Delete the document's other vectors**
   (`VectorStorePort.delete_by_document(..., keep_ids=new_ids)`). This removes the old chunks
   and any leftovers from earlier failed cleanups.
   - On failure: log `ingest.old_vectors_kept` and succeed. The leftovers are stale duplicates
     of the previous version, and the next successful ingest of the document removes them.

`DeleteDocument` deletes the vectors first and then the rows. If the row delete fails, the
document is still listed but no longer searchable, and a retry completes it. The other order
could leave deleted content answerable from orphaned vectors.

Unchanged content is detected with `sha256(title + markdown)`, because the title is part of
every chunk. `force=True` re-ingests anyway, for example after changing chunking settings.

## Consequences

- No two-phase commit or outbox table is needed, and every failure is repaired by the next
  ingest of the same document.
- **Window of stale results:** between steps 1 and 3, a search can return both old and new
  chunks of a document (milliseconds in practice).
- **Known gaps:**
  - If step 2 fails for a *brand-new* document and the rollback in step 2 also fails, its
    vectors remain under a document id that was never stored. Retrieval (Prompt 7) must drop
    hits whose document no longer exists.
  - Two concurrent ingests of the same URI race: the last writer wins, and each one's cleanup
    keeps only its own chunk ids. The job queue (Prompt 6.4) runs one job per document at a
    time.
- Moving to PostgreSQL + pgvector (ADR 0002) puts both writes in one database. Steps 1–3 can
  then become one transaction behind the same ports.
