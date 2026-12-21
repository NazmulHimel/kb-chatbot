# ADR 0005: Keeping app.db and the vector store consistent during ingestion

- Status: accepted
- Date: 2026-12-19 (updated 2026-12-21: chunk ids, learned answers and sources, Prompt 10.4)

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

`IngestDocument` writes in this order. A chunk whose text did not change **keeps its id**, so
citations and learned answers still point to it; every other chunk gets a new id:

0. **Send learned answers back to review** if they cite a chunk that is about to go
   (`FlagOutdatedAnswers`): their vector is deleted, then the row becomes pending. If this
   fails, the ingest stops with the old document intact. If a later step fails, an answer is in
   review although its source still stands, which is the safe side.
1. **Upsert the new vectors.** The old vectors stay, so searches keep working.
2. **Save the document and its chunks in one `app.db` transaction**
   (`DocumentRepository.save_document_with_chunks`). The new content hash is stored only
   together with the chunks it describes.
   - On failure: delete the vectors that were added (`delete_ids`; not those of kept chunks)
     and re-raise. The old state is intact and the old hash is still stored, so the next run
     retries.
3. **Delete the document's other vectors**
   (`VectorStorePort.delete_by_document(..., keep_ids=new_ids)`). This removes the old chunks
   and any leftovers from earlier failed cleanups.
   - On failure: log `ingest.old_vectors_kept` and succeed. The leftovers are stale duplicates
     of the previous version, and the next successful ingest of the document removes them.

`DeleteDocument` deletes the vectors first and then the rows. If the row delete fails, the
document is still listed but no longer searchable, and a retry completes it. The other order
could leave deleted content answerable from orphaned vectors. Learned answers go first here too.
The source of a web page is deleted with its document, otherwise the next re-sync would bring the
page back; when the page itself is gone (404), the source stays, because the page may return.
`DeleteSource` deletes all documents this way and then the source, under the document's lock.

Unchanged content is detected with `sha256(title + markdown)`, because the title is part of
every chunk. `force=True` re-ingests anyway, for example after changing chunking settings.

**One document per `(tenant_id, uri)`.** The background job queue runs ingests in parallel,
and two jobs for the same new file (a double upload, or a resync during an upload) would
otherwise both see "no document yet" and create two.

- All ingest and delete use cases share one in-process `KeyedLock`, keyed by tenant and uri,
  so work on one document runs one at a time. Different documents still run in parallel.
- Migration 0002 makes `documents(tenant_id, uri)` unique. If a second process breaks the
  rule anyway (for example a script running next to the server), the losing ingest fails in
  step 2, and its vectors are discarded like any other step-2 failure.

## Consequences

- No two-phase commit or outbox table is needed, and every failure is repaired by the next
  ingest of the same document.
- **Window of stale results:** between steps 1 and 3, a search can return both old and new
  chunks of a document (milliseconds in practice).
- **Known gaps:**
  - If step 2 fails for a *brand-new* document and the rollback in step 2 also fails, its
    vectors remain under a document id that was never stored. Retrieval drops them: since
    Prompt 7.2, `Retrieve` resolves every chunk hit against the app DB (`get_chunks`) and
    discards hits without a row (logged as `retrieve.stale_hits_dropped`). The orphans still
    take up space until the document is ingested again.
  - The lock only covers one process. Running several API workers against the same SQLite
    files is not supported: the unique index still prevents duplicate documents, but parallel
    ingests then fail instead of waiting.
  - Jobs live in process memory. A restart loses queued and running jobs; at startup they are
    marked failed ("interrupted by a server restart") and their sources are set to `failed`,
    so users can submit them again.
- Moving to PostgreSQL + pgvector (ADR 0002) puts both writes in one database. Steps 1–3 can
  then become one transaction behind the same ports.
