from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from kbbot.core.errors import Conflict, NotFound
from kbbot.domain.models import (
    Chunk,
    Citation,
    Conversation,
    Document,
    Feedback,
    IngestionJob,
    JobCounts,
    JobStatus,
    Message,
    Rating,
    RefreshToken,
    ReviewStatus,
    Role,
    SchemaAnnotation,
    Source,
    SourceStatus,
    SourceType,
    SQLExample,
    Tenant,
    User,
    UserRole,
    VerifiedAnswer,
    freeze,
)
from kbbot.domain.models import WidgetKey as _WidgetKey
from kbbot.infrastructure.db.models import MessageRow, RefreshTokenRow, UserRow
from kbbot.infrastructure.db.repositories import (
    SqlConversationRepository,
    SqlDocumentRepository,
    SqlFeedbackRepository,
    SqlIngestionJobRepository,
    SqlKnowledgeRepository,
    SqlRefreshTokenRepository,
    SqlSchemaAnnotationRepository,
    SqlTenantRepository,
    SqlUserRepository,
    SqlWidgetKeyRepository,
)

Sessions = async_sessionmaker[AsyncSession]
pytestmark = pytest.mark.integration


async def test_tenant_roundtrip(sessions: Sessions) -> None:
    repo = SqlTenantRepository(sessions)
    tenant = Tenant(name="Demo shop")
    await repo.add(tenant)

    loaded = await repo.get(tenant.id)
    assert loaded == tenant
    assert loaded.created_at.tzinfo is not None
    assert await repo.get("missing") is None


async def _document(repo: SqlDocumentRepository, tenant_id: str = "t1") -> Document:
    source = Source(tenant_id=tenant_id, type=SourceType.UPLOAD, name="faq.md")
    await repo.save_source(source)
    document = Document(
        tenant_id=tenant_id,
        source_id=source.id,
        title="FAQ",
        uri="upload://faq.md",
        content_hash="abc",
        metadata=freeze({"lang": "en"}),
    )
    await repo.save_document(document)
    return document


async def test_documents_and_chunks(sessions: Sessions) -> None:
    repo = SqlDocumentRepository(sessions)
    document = await _document(repo)
    chunks = [
        Chunk(tenant_id="t1", document_id=document.id, text=f"part {i}", position=i)
        for i in (2, 0, 1)
    ]
    await repo.replace_chunks("t1", document.id, chunks)

    assert await repo.get_document("t1", document.id) == document
    assert await repo.get_document("t2", document.id) is None
    assert await repo.get_document_by_uri("t1", "upload://faq.md") == document
    assert [s.name for s in await repo.list_sources("t1")] == ["faq.md"]
    assert await repo.get_source("t2", document.source_id) is None
    assert await repo.list_documents("t1", source_id=document.source_id) == [document]
    assert await repo.list_documents("t2") == []
    assert [c.position for c in await repo.list_chunks("t1", document.id)] == [0, 1, 2]
    picked = await repo.get_chunks("t1", [chunks[1].id, chunks[0].id, "missing"])
    assert [c.id for c in picked] == [chunks[1].id, chunks[0].id]
    assert await repo.get_chunks("t2", [chunks[0].id]) == []

    replacement = [Chunk(tenant_id="t1", document_id=document.id, text="new", position=0)]
    await repo.replace_chunks("t1", document.id, replacement)
    assert [c.text for c in await repo.list_chunks("t1", document.id)] == ["new"]

    updated = replace(document, content_hash="def")
    await repo.save_document(updated)
    loaded = await repo.get_document("t1", document.id)
    assert loaded is not None
    assert loaded.content_hash == "def"

    assert not await repo.delete_document("t2", document.id)
    assert await repo.delete_document("t1", document.id)
    assert await repo.list_chunks("t1", document.id) == []


async def test_save_document_with_chunks_is_atomic_and_respects_foreign_keys(
    sessions: Sessions,
) -> None:
    repo = SqlDocumentRepository(sessions)
    source = Source(tenant_id="t1", type=SourceType.UPLOAD, name="faq.md")
    await repo.save_source(source)
    # A brand-new document: its row must be written before the chunks that reference it.
    document = Document(
        tenant_id="t1", source_id=source.id, title="FAQ", uri="upload://faq.md", content_hash="h1"
    )
    chunks = [
        Chunk(tenant_id="t1", document_id=document.id, text=f"c{i}", position=i) for i in range(3)
    ]
    await repo.save_document_with_chunks(document, chunks)
    assert await repo.get_document("t1", document.id) == document
    assert [c.text for c in await repo.list_chunks("t1", document.id)] == ["c0", "c1", "c2"]

    updated = replace(document, content_hash="h2")
    replacement = [Chunk(tenant_id="t1", document_id=document.id, text="new", position=0)]
    await repo.save_document_with_chunks(updated, replacement)
    loaded = await repo.get_document("t1", document.id)
    assert loaded is not None
    assert loaded.content_hash == "h2"
    assert [c.text for c in await repo.list_chunks("t1", document.id)] == ["new"]

    # A chunk that breaks a constraint rolls back the document update too.
    broken = Chunk(tenant_id="t1", document_id="no-such-document", text="x", position=0)
    with pytest.raises(Exception, match="FOREIGN KEY"):
        await repo.save_document_with_chunks(replace(updated, content_hash="h3"), [broken])
    loaded = await repo.get_document("t1", document.id)
    assert loaded is not None
    assert loaded.content_hash == "h2"
    assert [c.text for c in await repo.list_chunks("t1", document.id)] == ["new"]


async def test_jobs(sessions: Sessions) -> None:
    repo = SqlIngestionJobRepository(sessions)
    job = IngestionJob(tenant_id="t1", kind="ingest_file")
    await repo.save(job)
    done = replace(
        job, status=JobStatus.SUCCEEDED, counts=JobCounts(documents_seen=1, chunks_written=4)
    )
    await repo.save(done)

    loaded = await repo.get("t1", job.id)
    assert loaded is not None
    assert loaded.status is JobStatus.SUCCEEDED
    assert loaded.counts.chunks_written == 4
    assert await repo.get("t2", job.id) is None


async def test_chunk_counts_per_document(sessions: Sessions) -> None:
    repo = SqlDocumentRepository(sessions)
    document = await _document(repo)
    chunks = [
        Chunk(tenant_id="t1", document_id=document.id, text=f"c{i}", position=i) for i in range(3)
    ]
    await repo.replace_chunks("t1", document.id, chunks)
    empty = await _document(repo, tenant_id="t2")
    assert await repo.chunk_counts("t1") == {document.id: 3}
    assert await repo.chunk_counts("t2") == {}  # no chunks: left out
    assert empty.id not in await repo.chunk_counts("t1")


async def test_one_document_per_tenant_and_uri(sessions: Sessions) -> None:
    repo = SqlDocumentRepository(sessions)
    first = await _document(repo)
    duplicate = Document(
        tenant_id="t1",
        source_id=first.source_id,
        title="FAQ again",
        uri=first.uri,
        content_hash="other",
    )
    with pytest.raises(Exception, match="UNIQUE"):
        await repo.save_document(duplicate)
    other_tenant = await _document(repo, tenant_id="t2")  # same uri, other tenant: fine
    assert other_tenant.uri == first.uri


async def test_source_status_and_deletion(sessions: Sessions) -> None:
    repo = SqlDocumentRepository(sessions)
    jobs = SqlIngestionJobRepository(sessions)
    document = await _document(repo)
    source = await repo.get_source("t1", document.source_id)
    assert source is not None
    chunk = Chunk(tenant_id="t1", document_id=document.id, text="x", position=0)
    await repo.replace_chunks("t1", document.id, [chunk])
    job = IngestionJob(tenant_id="t1", kind="ingest_url", source_id=source.id)
    await jobs.save(job)

    await repo.set_source_status("t2", source.id, SourceStatus.FAILED)
    assert await repo.get_source("t1", source.id) == source
    await repo.set_source_status("t1", source.id, SourceStatus.FAILED)
    changed = await repo.get_source("t1", source.id)
    assert changed is not None
    assert changed.updated_at > source.updated_at
    assert replace(changed, updated_at=source.updated_at) == replace(
        source, status=SourceStatus.FAILED
    )

    assert not await repo.delete_source("t2", source.id)
    assert await repo.delete_source("t1", source.id)
    assert not await repo.delete_source("t1", source.id)
    assert await repo.get_document("t1", document.id) is None
    assert await repo.get_chunks("t1", [chunk.id]) == []
    assert await jobs.get("t1", job.id) == replace(job, source_id=None)  # the history stays

    await repo.set_source_status("t1", source.id, SourceStatus.READY)
    assert await repo.list_sources("t1") == []  # not brought back


async def test_all_tenants(sessions: Sessions) -> None:
    repo = SqlTenantRepository(sessions)
    tenants = [Tenant(id=i, name=i) for i in ("b", "a")]
    for tenant in tenants:
        await repo.add(tenant)
    assert [t.id for t in await repo.list_all()] == ["a", "b"]


async def test_list_recent_and_unfinished_jobs(sessions: Sessions) -> None:
    repo = SqlIngestionJobRepository(sessions)
    base = datetime(2026, 1, 1, tzinfo=UTC)
    jobs = [
        IngestionJob(
            tenant_id="t1",
            kind="ingest_url",
            status=status,
            created_at=base + timedelta(minutes=i),
        )
        for i, status in enumerate(
            [JobStatus.SUCCEEDED, JobStatus.RUNNING, JobStatus.FAILED, JobStatus.QUEUED]
        )
    ]
    foreign = IngestionJob(tenant_id="t2", kind="ingest_url", created_at=base)
    for job in [*jobs, foreign]:
        await repo.save(job)

    recent = await repo.list_recent("t1", limit=3)
    assert [j.id for j in recent] == [jobs[3].id, jobs[2].id, jobs[1].id]  # newest first
    assert [j.id for j in await repo.list_recent("t2")] == [foreign.id]

    unfinished = await repo.list_unfinished()  # every tenant, oldest first
    assert [j.id for j in unfinished] == [foreign.id, jobs[1].id, jobs[3].id]


async def test_conversations_messages_and_feedback(sessions: Sessions) -> None:
    conversations = SqlConversationRepository(sessions)
    feedback = SqlFeedbackRepository(sessions)
    conversation = Conversation(tenant_id="t1", user_id="u1")
    await conversations.save_conversation(conversation)

    messages = [
        Message(
            tenant_id="t1",
            conversation_id=conversation.id,
            role=Role.USER if i % 2 == 0 else Role.ASSISTANT,
            content=f"message {i}",
            citations=(Citation(index=1, title="FAQ", chunk_id="c1"),) if i == 1 else (),
            metadata=freeze({"route": "rag"}),
        )
        for i in range(4)
    ]
    for message in messages:
        await conversations.add_message(message)

    assert await conversations.get_conversation("t1", conversation.id) == conversation
    assert await conversations.get_conversation("t2", conversation.id) is None
    recent = await conversations.list_messages("t1", conversation.id, limit=2)
    assert [m.content for m in recent] == ["message 2", "message 3"]
    assert len(await conversations.list_messages("t1", conversation.id)) == 4
    loaded = await conversations.get_message("t1", messages[1].id)
    assert loaded == messages[1]
    assert await conversations.get_message("t2", messages[1].id) is None

    target = messages[1].id
    for user, rating in [
        ("u1", Rating.UP),
        ("u2", Rating.UP),
        (None, Rating.UP),
        ("u1", Rating.DOWN),  # a user's (or the anonymous) new rating replaces the old one
        (None, Rating.DOWN),
    ]:
        await feedback.save(
            Feedback(
                tenant_id="t1", message_id=target, rating=rating, user_id=user, knowledge_id="k1"
            )
        )
    other = Feedback(
        tenant_id="t1",
        message_id=messages[3].id,
        rating=Rating.UP,
        user_id="u1",
        comment="ভালো",
        knowledge_id="k1",
    )
    await feedback.save(other)
    stored = await feedback.list_for_message("t1", target)
    expected = {("u2", Rating.UP), ("u1", Rating.DOWN), (None, Rating.DOWN)}
    assert {(f.user_id, f.rating) for f in stored} == expected
    assert len(stored) == 3
    ids = [m.id for m in messages]
    assert await feedback.ratings_by("t1", "u1", ids) == {ids[1]: Rating.DOWN, ids[3]: Rating.UP}
    assert await feedback.ratings_by("t1", None, ids) == {ids[1]: Rating.DOWN}
    assert await feedback.ratings_by("t1", "u1", ids[3:]) == {ids[3]: Rating.UP}
    assert await feedback.ratings_by("t2", "u1", ids) == {}
    votes = await feedback.list_for_knowledge("t1", "k1")
    assert [f.user_id for f in votes] == ["u2", "u1", None, "u1"]  # oldest first
    assert votes[-1] == other
    assert await feedback.list_for_knowledge("t2", "k1") == []
    assert await feedback.list_for_knowledge("t1", "k2") == []


async def test_a_list_of_conversations_continues_where_it_ended(sessions: Sessions) -> None:
    repo = SqlConversationRepository(sessions)
    now = datetime.now(UTC)
    conversations = [  # two used at the same moment
        Conversation(id=f"c{n}", tenant_id="t1", user_id="u1", updated_at=now + timedelta(days=d))
        for n, d in enumerate([0, 1, 1, 2])
    ]
    for conversation in conversations:
        await repo.save_conversation(conversation)
    seen: list[str] = []
    before = None
    while page := await repo.list_conversations("t1", "u1", limit=1, before=before):
        seen += [c.id for c in page]
        before = (page[-1].updated_at, page[-1].id)
    assert seen == ["c3", "c2", "c1", "c0"]


async def test_queries_for_the_gap_report(sessions: Sessions) -> None:
    conversations = SqlConversationRepository(sessions)
    feedback = SqlFeedbackRepository(sessions)
    since = datetime(2026, 1, 8, tzinfo=UTC)

    async def add(
        content: str, *, tenant: str = "t1", age: int = 0, role: Role = Role.ASSISTANT, **meta: Any
    ) -> Message:
        conversation = Conversation(tenant_id=tenant)
        await conversations.save_conversation(conversation)
        message = Message(
            tenant_id=tenant,
            conversation_id=conversation.id,
            role=role,
            content=content,
            metadata=freeze(meta),
            created_at=since + timedelta(hours=1) - timedelta(days=age),
        )
        await conversations.add_message(message)
        return message

    second = await add("second", answered=False)
    first = await add("first", answered=False, sql_error="unsafe-sql")
    edge = await add("edge", answered=False)  # exactly at the start of the window
    async with sessions.begin() as session:
        for message, moment in ((first, since + timedelta(minutes=1)), (edge, since)):
            await session.execute(
                update(MessageRow).where(MessageRow.id == message.id).values(created_at=moment)
            )
    good = await add("good", answered=True)
    other = await add("other tenant", tenant="t2", answered=False)
    await add("old", age=1, answered=False)
    await add("refused", answered=False, blocked="injection")
    await add("broken off", answered=False, error="llm-unavailable")
    await add("question", role=Role.USER)
    await add("no metadata")

    found = await conversations.list_unanswered("t1", since)
    assert [m.content for m in found] == ["edge", "first", "second"]
    assert found[-1] == second
    ids = [second.id, "missing", other.id, good.id]
    assert {m.id for m in await conversations.get_messages("t1", ids)} == {second.id, good.id}
    assert await conversations.get_messages("t1", []) == []

    def vote(message: Message, rating: Rating, minutes: int, user: str = "u1") -> Feedback:
        return Feedback(
            tenant_id=message.tenant_id,
            message_id=message.id,
            rating=rating,
            user_id=user,
            created_at=since + timedelta(minutes=minutes),
        )

    late, early = vote(good, Rating.DOWN, 5), vote(second, Rating.DOWN, 0)
    for item in (
        late,
        early,
        vote(first, Rating.DOWN, -1),
        vote(good, Rating.UP, 5, user="u2"),
        vote(other, Rating.DOWN, 5),
    ):
        await feedback.save(item)
    assert await feedback.list_since("t1", since, rating=Rating.DOWN) == [early, late]


async def test_knowledge(sessions: Sessions) -> None:
    repo = SqlKnowledgeRepository(sessions)
    answer = VerifiedAnswer(tenant_id="t1", question="Return window?", answer="7 days")
    example = SQLExample(tenant_id="t1", question="How many orders?", sql="SELECT count(*)")
    await repo.save_verified_answer(answer)
    await repo.save_sql_example(example)
    await repo.save_verified_answer(replace(answer, status=ReviewStatus.APPROVED, approvals=3))

    loaded = await repo.get_verified_answer("t1", answer.id)
    assert loaded is not None
    assert loaded.status is ReviewStatus.APPROVED
    assert loaded.approvals == 3
    assert await repo.list_verified_answers("t1", status=ReviewStatus.PENDING) == []
    assert len(await repo.list_verified_answers("t1")) == 1
    assert await repo.get_verified_answer("t2", answer.id) is None
    batch = await repo.get_verified_answers("t1", [answer.id, "missing", answer.id])
    assert [a.id for a in batch] == [answer.id]
    assert await repo.get_verified_answers("t2", [answer.id]) == []
    assert await repo.get_verified_answers("t1", []) == []
    assert await repo.get_sql_example("t1", example.id) == example
    assert await repo.get_sql_example("t2", example.id) is None
    assert await repo.get_sql_examples("t1", [example.id, "missing", example.id]) == [example]
    assert await repo.get_sql_examples("t2", [example.id]) == []
    assert await repo.get_sql_examples("t1", []) == []
    assert await repo.list_sql_examples("t1", status=ReviewStatus.PENDING) == [example]
    assert await repo.list_sql_examples("t2") == []


async def test_a_new_vote_count_is_not_a_change_of_the_text(sessions: Sessions) -> None:
    repo = SqlKnowledgeRepository(sessions)
    old = datetime(2026, 1, 1, tzinfo=UTC)
    answer = VerifiedAnswer(tenant_id="t1", question="Q", answer="A", updated_at=old)
    await repo.save_verified_answer(answer)
    voted = replace(answer, approvals=2, outdated=True)
    await repo.save_verified_answer(voted)
    assert await repo.get_verified_answer("t1", answer.id) == voted


async def test_schema_annotations(sessions: Sessions) -> None:
    repo = SqlSchemaAnnotationRepository(sessions)

    def note(column: str | None, text: str, tenant: str = "t1") -> SchemaAnnotation:
        return SchemaAnnotation(
            tenant_id=tenant, table_name="orders", column_name=column, description=text
        )

    first = [note(None, "Orders"), note("status", "s")]
    await repo.replace_table_annotations("t1", "orders", first)
    await repo.replace_table_annotations("t2", "orders", [note(None, "Other tenant", "t2")])
    stored = await repo.list_annotations("t1")
    assert [(a.column_name, a.description) for a in stored] == [(None, "Orders"), ("status", "s")]
    assert await repo.list_annotations("t1", table_name="customers") == []

    await repo.replace_table_annotations("t1", "orders", [note("total", "t")])  # full replace
    assert [a.column_name for a in await repo.list_annotations("t1")] == ["total"]
    assert [a.description for a in await repo.list_annotations("t2")] == ["Other tenant"]

    # One row per (tenant, table, column), the table-level row included; a failed
    # replace keeps the old rows (one transaction).
    with pytest.raises(IntegrityError):
        await repo.replace_table_annotations("t1", "orders", [note(None, "a"), note(None, "b")])
    assert [a.column_name for a in await repo.list_annotations("t1")] == ["total"]
    with pytest.raises(ValueError, match="belong"):
        await repo.replace_table_annotations("t1", "customers", [note(None, "wrong table")])


# --------------------------------------------------------------------------- users


def _user(email: str = "ana@example.com", tenant_id: str = "t1", **changes: Any) -> User:
    return User(tenant_id=tenant_id, email=email, password_hash="$argon2id$x", **changes)


async def test_user_roundtrip(sessions: Sessions) -> None:
    repo = SqlUserRepository(sessions)
    admin = _user(role=UserRole.ADMIN)
    await repo.add(admin)

    assert await repo.get("t1", admin.id) == admin
    assert await repo.get_by_email("ana@example.com") == admin
    assert await repo.get("t2", admin.id) is None  # another tenant cannot see it
    assert await repo.get("t1", "missing") is None
    assert await repo.get_by_email("nobody@example.com") is None


async def test_user_email_is_unique_across_tenants(sessions: Sessions) -> None:
    repo = SqlUserRepository(sessions)
    await repo.add(_user())

    with pytest.raises(Conflict):
        await repo.add(_user(tenant_id="t2"))

    await repo.add(_user("bo@example.com", tenant_id="t2"))  # the session is still usable


async def test_user_save_changes_role_activity_and_hash(sessions: Sessions) -> None:
    repo = SqlUserRepository(sessions)
    user = _user()
    await repo.add(user)
    later = user.updated_at + timedelta(hours=1)
    changed = replace(
        user, role=UserRole.ADMIN, active=False, password_hash="$argon2id$y", updated_at=later
    )

    await repo.save(changed)

    assert await repo.get("t1", user.id) == changed


async def test_user_save_needs_the_stored_user_of_that_tenant(sessions: Sessions) -> None:
    repo = SqlUserRepository(sessions)
    user = _user()
    with pytest.raises(NotFound):
        await repo.save(user)
    await repo.add(user)
    with pytest.raises(NotFound):
        await repo.save(replace(user, tenant_id="t2", password_hash="$argon2id$stolen"))
    assert await repo.get("t1", user.id) == user


async def test_user_count_by_role(sessions: Sessions) -> None:
    repo = SqlUserRepository(sessions)
    await repo.add(_user("a@example.com", role=UserRole.ADMIN))
    await repo.add(_user("b@example.com"))
    await repo.add(_user("c@example.com", tenant_id="t2", role=UserRole.ADMIN))

    assert await repo.count("t1") == 2
    assert await repo.count("t1", role=UserRole.ADMIN) == 1
    assert await repo.count("t1", role=UserRole.USER) == 1
    assert await repo.count("t3") == 0


async def test_refresh_tokens_go_with_their_user(sessions: Sessions) -> None:
    repo = SqlUserRepository(sessions)
    user = _user()
    await repo.add(user)
    async with sessions.begin() as session:
        session.add(
            RefreshTokenRow(
                id="r1",
                tenant_id="t1",
                user_id=user.id,
                family_id="f1",
                token_hash="0" * 64,
                expires_at=datetime(2027, 1, 5, tzinfo=UTC),
            )
        )
    async with sessions.begin() as session:
        duplicate = RefreshTokenRow(
            id="r2",
            tenant_id="t1",
            user_id=user.id,
            family_id="f1",
            token_hash="0" * 64,
            expires_at=datetime(2027, 1, 5, tzinfo=UTC),
        )
        session.add(duplicate)
        with pytest.raises(IntegrityError):  # a token hash is stored once
            await session.flush()
        await session.rollback()

    async with sessions.begin() as session:
        await session.execute(delete(UserRow).where(UserRow.id == user.id))
    async with sessions() as session:
        assert (await session.scalars(select(RefreshTokenRow))).all() == []


# --------------------------------------------------------------------------- refresh tokens

T0 = datetime(2026, 12, 22, 12, tzinfo=UTC)


async def _owner(sessions: Sessions, email: str = "ana@example.com", tenant_id: str = "t1") -> User:
    user = _user(email, tenant_id=tenant_id)
    await SqlUserRepository(sessions).add(user)
    return user


def _token(user: User, family: str = "f1", n: int = 0, days: int = 14) -> RefreshToken:
    return RefreshToken(
        tenant_id=user.tenant_id,
        user_id=user.id,
        family_id=family,
        token_hash=f"{n:064x}",
        expires_at=T0 + timedelta(days=days),
    )


async def test_refresh_token_roundtrip(sessions: Sessions) -> None:
    repo = SqlRefreshTokenRepository(sessions)
    token = _token(await _owner(sessions))
    await repo.add(token)

    assert await repo.get_by_hash(token.token_hash) == token
    assert await repo.get_by_hash("f" * 64) is None


async def test_a_refresh_token_is_used_once(sessions: Sessions) -> None:
    repo = SqlRefreshTokenRepository(sessions)
    token = _token(await _owner(sessions))
    await repo.add(token)

    assert await repo.use(token.id, T0)
    assert not await repo.use(token.id, T0 + timedelta(seconds=1))
    stored = await repo.get_by_hash(token.token_hash)
    assert stored is not None
    assert (stored.used_at, stored.updated_at) == (T0, T0)


async def test_a_revoked_refresh_token_cannot_be_used(sessions: Sessions) -> None:
    repo = SqlRefreshTokenRepository(sessions)
    token = _token(await _owner(sessions))
    await repo.add(token)
    assert await repo.revoke_family("f1", T0) == 1
    assert not await repo.use(token.id, T0)
    assert await repo.revoke_family("f1", T0) == 0  # only open tokens are counted


async def test_revoking_a_family_leaves_other_logins_alone(sessions: Sessions) -> None:
    repo = SqlRefreshTokenRepository(sessions)
    ana = await _owner(sessions)
    for token in (_token(ana, "f1", 1), _token(ana, "f1", 2), _token(ana, "f2", 3)):
        await repo.add(token)

    assert await repo.revoke_family("f1", T0) == 2

    revoked = {n: (await repo.get_by_hash(f"{n:064x}")).revoked_at for n in (1, 2, 3)}  # type: ignore[union-attr]
    assert revoked == {1: T0, 2: T0, 3: None}


async def test_revoking_a_user_ends_all_their_logins_in_their_tenant_only(
    sessions: Sessions,
) -> None:
    repo = SqlRefreshTokenRepository(sessions)
    ana = await _owner(sessions)
    bo = await _owner(sessions, "bo@example.com")
    stranger = await _owner(sessions, "cy@example.com", tenant_id="t2")
    await repo.add(_token(ana, "f1", 1))
    await repo.add(_token(ana, "f2", 2))
    await repo.add(_token(bo, "f3", 3))
    await repo.add(replace(_token(stranger, "f4", 4), user_id=ana.id))  # same id, other tenant

    assert await repo.revoke_user("t1", ana.id, T0) == 2
    still_open = [
        n for n in (1, 2, 3, 4) if (await repo.get_by_hash(f"{n:064x}")).revoked_at is None
    ]  # type: ignore[union-attr]
    assert still_open == [3, 4]


async def test_expired_refresh_tokens_are_deleted(sessions: Sessions) -> None:
    repo = SqlRefreshTokenRepository(sessions)
    ana = await _owner(sessions)
    await repo.add(_token(ana, n=1, days=1))
    await repo.add(_token(ana, n=2, days=2))

    assert await repo.delete_expired(T0 + timedelta(days=1)) == 1
    assert await repo.get_by_hash(f"{1:064x}") is None
    assert await repo.get_by_hash(f"{2:064x}") is not None


def _widget_key(tenant: str = "demo", n: int = 1, **changes: Any) -> _WidgetKey:
    fields: dict[str, Any] = {
        "tenant_id": tenant,
        "name": f"Site {n}",
        "allowed_origins": ("https://shop.example", "http://localhost:3299"),
        "created_at": T0 + timedelta(minutes=n),
        "updated_at": T0 + timedelta(minutes=n),
    }
    return _WidgetKey(**(fields | changes))


async def test_widget_keys(sessions: Sessions) -> None:
    repo = SqlWidgetKeyRepository(sessions)
    first, second, other = _widget_key(n=1), _widget_key(n=2), _widget_key("acme", n=3)
    for key in (first, second, other):
        await repo.add(key)

    assert await repo.get("demo", first.id) == first
    assert await repo.get("acme", first.id) is None
    # The public key alone finds a key of any tenant; the order of the sites is kept.
    found = await repo.get_by_public_key(other.public_key)
    assert found == other
    assert found is not None
    assert found.allowed_origins == ("https://shop.example", "http://localhost:3299")
    assert await repo.get_by_public_key("wk_" + "x" * 24) is None
    assert await repo.list("demo") == [second, first]

    changed = replace(
        first,
        name="Renamed",
        allowed_origins=("https://www.shop.example",),
        allow_shop_data=True,
        active=False,
        updated_at=T0 + timedelta(hours=1),
    )
    await repo.save(changed)
    assert await repo.get("demo", first.id) == changed

    with pytest.raises(NotFound):
        await repo.save(replace(other, tenant_id="demo"))
    with pytest.raises(NotFound):
        await repo.save(_widget_key(n=9))


async def test_a_public_key_is_unique(sessions: Sessions) -> None:
    repo = SqlWidgetKeyRepository(sessions)
    first = _widget_key()
    await repo.add(first)
    with pytest.raises(IntegrityError):
        await repo.add(_widget_key("acme", n=2, public_key=first.public_key))
