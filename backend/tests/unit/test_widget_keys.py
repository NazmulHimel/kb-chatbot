"""Widget keys: allowed sites, managing keys, and visitor tokens with what they allow."""

from datetime import UTC, datetime, timedelta
from typing import Any

import jwt
import pytest

from kbbot.application.widget.widget_keys import (
    CreateWidgetKey,
    StartWidgetSession,
    UpdateWidgetKey,
    WidgetSession,
    active_widget_key,
)
from kbbot.core.errors import Conflict, Forbidden, NotFound, Unauthenticated, ValidationFailed
from kbbot.domain.models import Principal, UserRole, WidgetKey, normalize_origin
from kbbot.domain.models.widget import is_public_key, new_public_key
from kbbot.infrastructure.security.jwt_tokens import JwtAccessTokens
from tests.fakes import FixedClock, InMemoryWidgetKeyRepository

SECRET = "s" * 32
NOW = datetime(2026, 12, 23, 10, tzinfo=UTC)
VISITOR_ID = "0190a5b2-7c3d-4e5f-8a9b-0c1d2e3f4a5b"


def key(**changes: Any) -> WidgetKey:
    fields: dict[str, Any] = {
        "tenant_id": "demo",
        "name": "Shop website",
        "allowed_origins": ("https://shop.example",),
    }
    return WidgetKey(**(fields | changes))


# --------------------------------------------------------------------------- allowed sites


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("https://shop.example", "https://shop.example"),
        ("  HTTPS://Shop.Example/ ", "https://shop.example"),
        ("https://shop.example:443", "https://shop.example"),
        ("http://shop.example:80", "http://shop.example"),
        ("https://shop.example:8443", "https://shop.example:8443"),
        ("http://localhost:3299", "http://localhost:3299"),
        ("http://127.0.0.1:8080", "http://127.0.0.1:8080"),
        ("https://[::1]:8443", "https://[::1]:8443"),
        ("https://xn--bcher-kva.example", "https://xn--bcher-kva.example"),
    ],
)
def test_a_site_is_kept_in_the_form_browsers_send(value: str, expected: str) -> None:
    assert normalize_origin(value) == expected


@pytest.mark.parametrize(
    "value",
    [
        "",
        "shop.example",
        "ftp://shop.example",
        "javascript:alert(1)",
        "https://",
        "https://shop.example/chat",
        "https://shop.example?x=1",
        "https://shop.example#top",
        "https://user:pw@shop.example",
        "https://*.shop.example",
        "https://shop..example",
        "https://-shop.example",
        "https://shop.example:99999",
        "https://[not-ipv6]",
        "https://shop example",
    ],
)
def test_anything_else_is_not_a_site(value: str) -> None:
    with pytest.raises(ValidationFailed, match=r"like https://shop\.example"):
        normalize_origin(value)


def test_public_keys_are_random_and_recognisable() -> None:
    first, second = new_public_key(), new_public_key()
    assert first != second
    assert first.startswith("wk_")
    assert len(first) == 27
    assert is_public_key(first)
    for bad in ("", "wk_short", "pk_" + "a" * 24, "wk_" + "a" * 24 + "!", "wk_" + "a" * 65):
        assert not is_public_key(bad)


def test_a_key_checks_what_it_holds() -> None:
    assert key().allows("https://shop.example")
    assert not key().allows("https://evil.example")
    assert not key(active=False).allows("https://shop.example")
    assert not key().allow_shop_data  # off unless asked for

    for bad in (
        {"name": ""},
        {"name": " padded "},
        {"name": "x" * 101},
        {"allowed_origins": ()},
        {"allowed_origins": tuple(f"https://s{i}.example" for i in range(21))},
        {"allowed_origins": ("https://Shop.example",)},  # not normalised
        {"allowed_origins": ("https://a.example", "https://a.example")},
        {"public_key": "secret"},
    ):
        with pytest.raises(ValidationFailed):
            key(**bad)


# --------------------------------------------------------------------------- managing keys


async def test_a_new_key_normalises_its_sites_and_keeps_shop_data_off() -> None:
    keys, clock = InMemoryWidgetKeyRepository(), FixedClock(NOW)
    created = await CreateWidgetKey(keys, clock).execute(
        "demo",
        name="  Shop  ",
        allowed_origins=["https://Shop.example/", "https://shop.example", "http://localhost:3299"],
    )
    assert created.name == "Shop"
    assert created.allowed_origins == ("https://shop.example", "http://localhost:3299")
    assert not created.allow_shop_data
    assert created.active
    assert created.created_at == created.updated_at == NOW
    assert keys.items[created.id] == created

    with pytest.raises(ValidationFailed):
        await CreateWidgetKey(keys, clock).execute("demo", name="x", allowed_origins=["nope"])


async def test_a_key_changes_only_what_is_given() -> None:
    keys, clock = InMemoryWidgetKeyRepository(), FixedClock(NOW)
    original = key(created_at=NOW, updated_at=NOW)
    await keys.add(original)
    clock.advance(minutes=5)
    update = UpdateWidgetKey(keys, clock)

    off = await update.execute("demo", original.id, active=False)
    assert (off.active, off.name, off.allowed_origins) == (
        False,
        "Shop website",
        original.allowed_origins,
    )
    assert off.updated_at == NOW + timedelta(minutes=5)
    assert off.public_key == original.public_key

    changed = await update.execute(
        "demo",
        original.id,
        name="Shop",
        allowed_origins=["https://www.shop.example/"],
        allow_shop_data=True,
    )
    assert (changed.name, changed.allowed_origins) == ("Shop", ("https://www.shop.example",))
    assert changed.allow_shop_data
    assert not changed.active
    assert keys.items[original.id] == changed


async def test_an_old_form_does_not_undo_a_newer_change() -> None:
    keys, clock = InMemoryWidgetKeyRepository(), FixedClock(NOW)
    read = key(created_at=NOW, updated_at=NOW)
    await keys.add(read)
    clock.advance(minutes=5)
    update = UpdateWidgetKey(keys, clock)
    newer = await update.execute(
        "demo", read.id, allowed_origins=["https://new.example"], seen=read.updated_at
    )

    sites = ["https://shop.example", "https://more.example"]
    with pytest.raises(Conflict):
        await update.execute("demo", read.id, allowed_origins=sites, seen=read.updated_at)
    assert keys.items[read.id] == newer
    await update.execute("demo", read.id, allowed_origins=sites, seen=newer.updated_at)
    assert keys.items[read.id].allowed_origins == tuple(sites)


async def test_keys_of_other_tenants_are_not_found() -> None:
    keys = InMemoryWidgetKeyRepository()
    other = key(tenant_id="acme")
    await keys.add(other)
    with pytest.raises(NotFound):
        await UpdateWidgetKey(keys, FixedClock(NOW)).execute("demo", other.id, active=False)
    assert keys.items[other.id].active


async def test_only_an_active_known_key_is_found_by_its_public_key() -> None:
    keys = InMemoryWidgetKeyRepository()
    live, off = key(), key(active=False)
    await keys.add(live)
    await keys.add(off)
    assert await active_widget_key(keys, live.public_key) == live
    for public_key in (off.public_key, new_public_key(), "not a key"):
        with pytest.raises(NotFound, match="Unknown widget key"):
            await active_widget_key(keys, public_key)


# --------------------------------------------------------------------------- visitor tokens


class Session:
    def __init__(self, **key_changes: Any) -> None:
        self.keys = InMemoryWidgetKeyRepository()
        self.key = key(**key_changes)
        self.tokens = JwtAccessTokens(SECRET, lifetime=timedelta(minutes=15))
        self.start = StartWidgetSession(
            self.keys, self.tokens, FixedClock(NOW), lifetime=timedelta(minutes=30)
        )

    async def __call__(
        self, origin: str = "https://shop.example", visitor: str = VISITOR_ID
    ) -> WidgetSession:
        await self.keys.add(self.key)
        return await self.start.execute(self.key.public_key, origin=origin, visitor_id=visitor)


async def test_a_visitor_token_names_the_tenant_and_a_visitor_without_shop_data() -> None:
    session = Session()
    started = await session()

    assert started.expires_at == NOW + timedelta(minutes=30)
    assert not started.allow_shop_data
    assert "access_token" not in repr(started)
    principal = session.tokens.read(started.access_token, NOW + timedelta(minutes=29))
    assert principal == Principal(
        tenant_id="demo",
        user_id=f"visitor:{VISITOR_ID}",
        role=UserRole.USER,
        widget_key_id=session.key.id,
        shop_data=False,
    )
    assert principal.is_visitor
    assert not principal.is_admin
    with pytest.raises(Unauthenticated, match="expired"):
        session.tokens.read(started.access_token, NOW + timedelta(minutes=30))


async def test_a_key_with_shop_data_gives_it_to_its_visitors() -> None:
    session = Session(allow_shop_data=True)
    started = await session(origin="HTTPS://SHOP.EXAMPLE:443/")
    assert started.allow_shop_data
    assert session.tokens.read(started.access_token, NOW).shop_data


async def test_the_visitor_id_is_normalised_and_must_be_a_uuid() -> None:
    started = await Session()(visitor=VISITOR_ID.upper())
    tokens = JwtAccessTokens(SECRET, lifetime=timedelta(minutes=15))
    assert tokens.read(started.access_token, NOW).user_id == f"visitor:{VISITOR_ID}"
    for bad in ("admin", "u-1", "../x", ""):
        with pytest.raises(ValidationFailed, match="UUID"):
            await Session()(visitor=bad)


@pytest.mark.parametrize(
    "origin", ["https://evil.example", "http://shop.example", "https://shop.example:8443", "null"]
)
async def test_another_site_gets_no_token(origin: str, monkeypatch: pytest.MonkeyPatch) -> None:
    from kbbot.application.widget import widget_keys

    warnings: list[tuple[str, dict[str, Any]]] = []
    monkeypatch.setattr(
        widget_keys.log, "warning", lambda event, **kw: warnings.append((event, kw))
    )
    session = Session()
    with pytest.raises(Forbidden, match="may not use this widget key"):
        await session(origin=origin)
    assert warnings == [
        ("widget.origin_refused", {"widget_key_id": session.key.id, "origin": origin})
    ]


async def test_a_turned_off_or_unknown_key_gets_no_token() -> None:
    with pytest.raises(NotFound):
        await Session(active=False)()
    session = Session()
    with pytest.raises(NotFound):
        await session.start.execute(
            new_public_key(), origin="https://shop.example", visitor_id=VISITOR_ID
        )


# --------------------------------------------------------------------------- the claims


def tokens() -> JwtAccessTokens:
    return JwtAccessTokens(SECRET, lifetime=timedelta(minutes=15))


def test_logins_carry_no_widget_claims_and_may_use_shop_data() -> None:
    user = Principal(tenant_id="demo", user_id="u-1", role=UserRole.USER)
    token = tokens().issue(user, NOW)
    decoded = jwt.decode(
        token, SECRET, algorithms=["HS256"], options={"verify_exp": False, "verify_iat": False}
    )
    assert "wk" not in decoded
    assert "shop" not in decoded
    assert tokens().read(token, NOW) == user
    assert user.shop_data
    assert not user.is_visitor


def test_a_lifetime_can_be_given_per_token() -> None:
    user = Principal(tenant_id="demo", user_id="u-1", role=UserRole.USER)
    token = tokens().issue(user, NOW, lifetime=timedelta(minutes=2))
    tokens().read(token, NOW + timedelta(minutes=1, seconds=59))
    with pytest.raises(Unauthenticated):
        tokens().read(token, NOW + timedelta(minutes=2))


def signed(**changes: Any) -> str:
    claims = {
        "iss": "kbbot",
        "typ": "access",
        "sub": "visitor:x",
        "tid": "demo",
        "role": "user",
        "iat": int(NOW.timestamp()),
        "exp": int((NOW + timedelta(minutes=5)).timestamp()),
        "wk": "k1",
        "shop": False,
    }
    return jwt.encode({k: v for k, v in (claims | changes).items() if v is not None}, SECRET)


@pytest.mark.parametrize(
    "changes",
    [
        {"wk": ""},
        {"wk": 7},
        {"shop": "false"},
        {"shop": 0},
        {"role": "admin"},  # a visitor is never an admin
        {"wk": None, "shop": False},  # only visitors go without shop data
    ],
)
def test_odd_widget_claims_are_refused(changes: dict[str, Any]) -> None:
    with pytest.raises(Unauthenticated, match="Not a valid login"):
        tokens().read(signed(**changes), NOW)


def test_a_visitor_principal_keeps_to_its_rules() -> None:
    with pytest.raises(ValidationFailed):
        Principal(tenant_id="demo", user_id="v", role=UserRole.ADMIN, widget_key_id="k1")
    with pytest.raises(ValidationFailed):
        Principal(tenant_id="demo", user_id="u", role=UserRole.USER, shop_data=False)
    assert tokens().read(signed(), NOW).widget_key_id == "k1"
