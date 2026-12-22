"""scripts/create_admin.py against a real, migrated temp database and real argon2."""

import importlib.util
import sys
from collections.abc import Callable, Iterator
from pathlib import Path
from types import ModuleType

import pytest

from kbbot.core.config import Settings
from kbbot.core.container import build_container
from kbbot.domain.models import Tenant, User, UserRole
from kbbot.infrastructure.security.argon2_hasher import Argon2PasswordHasher

pytestmark = pytest.mark.integration

BACKEND = Path(__file__).resolve().parents[2]
GOOD = "correct horse battery"


def load_script() -> ModuleType:
    path = BACKEND / "scripts" / "create_admin.py"
    spec = importlib.util.spec_from_file_location("create_admin", path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def script(monkeypatch: pytest.MonkeyPatch, migrated_settings: Settings) -> ModuleType:
    module = load_script()
    monkeypatch.setattr(module, "get_settings", lambda: migrated_settings)
    monkeypatch.setattr(module, "configure_logging", lambda *a, **k: None)
    return module


def typed(*answers: str) -> Callable[[str], str]:
    """A prompt that gives these answers in turn and fails if asked once more."""
    remaining: Iterator[str] = iter(answers)

    def prompt(question: str) -> str:
        try:
            return next(remaining)
        except StopIteration:
            raise AssertionError(f"asked once too often: {question}") from None

    return prompt


def never(question: str) -> str:
    raise AssertionError(f"should not ask for a password: {question}")


async def stored(settings: Settings, email: str) -> tuple[User | None, Tenant | None]:
    container = await build_container(settings)
    try:
        user = await container.users.get_by_email(email)
        tenant = await container.tenants.get(user.tenant_id) if user else None
        return user, tenant
    finally:
        await container.aclose()


async def test_creates_the_tenant_and_its_first_admin(
    script: ModuleType, migrated_settings: Settings, capsys: pytest.CaptureFixture[str]
) -> None:
    argv = ["--email", " Boss@Acme.example ", "--tenant", "acme", "--tenant-name", "Acme Ltd"]

    assert await script.create(script.parse_args(argv), typed(GOOD, GOOD)) == 0

    out = capsys.readouterr().out
    assert "Created admin boss@acme.example for tenant 'acme' (Acme Ltd)." in out
    assert GOOD not in out
    user, tenant = await stored(migrated_settings, "boss@acme.example")
    assert user is not None
    assert tenant == Tenant(id="acme", name="Acme Ltd", created_at=tenant.created_at)
    assert (user.tenant_id, user.role, user.active) == ("acme", UserRole.ADMIN, True)
    assert GOOD not in user.password_hash
    assert await Argon2PasswordHasher().verify(user.password_hash, GOOD)


async def test_demo_tenant_and_a_plain_user(
    script: ModuleType, migrated_settings: Settings
) -> None:
    args = script.parse_args(["--email", "ana@example.com", "--role", "user"])

    assert await script.create(args, typed(GOOD, GOOD)) == 0

    user, tenant = await stored(migrated_settings, "ana@example.com")
    assert user is not None
    assert user.role is UserRole.USER
    assert tenant is not None
    assert (tenant.id, tenant.name) == ("demo", "Demo shop")


async def test_existing_login_is_not_replaced_and_no_password_is_asked(
    script: ModuleType, migrated_settings: Settings, capsys: pytest.CaptureFixture[str]
) -> None:
    args = script.parse_args(["--email", "ana@example.com"])
    assert await script.create(args, typed(GOOD, GOOD)) == 0
    before, _ = await stored(migrated_settings, "ana@example.com")

    again = script.parse_args(["--email", "ANA@example.com", "--tenant", "acme"])
    assert await script.create(again, never) == 1

    assert "already has a login. Use --reset-password" in capsys.readouterr().out
    after, _ = await stored(migrated_settings, "ana@example.com")
    assert after == before


async def test_reset_password(
    script: ModuleType, migrated_settings: Settings, capsys: pytest.CaptureFixture[str]
) -> None:
    await script.create(script.parse_args(["--email", "ana@example.com"]), typed(GOOD, GOOD))
    before, _ = await stored(migrated_settings, "ana@example.com")
    assert before is not None
    new = "a brand new pass phrase"

    args = script.parse_args(["--email", "ana@example.com", "--reset-password"])
    assert await script.create(args, typed(new, new)) == 0

    assert "New password set for ana@example.com (tenant 'demo')." in capsys.readouterr().out
    after, _ = await stored(migrated_settings, "ana@example.com")
    assert after is not None
    assert (after.id, after.role) == (before.id, UserRole.ADMIN)
    hasher = Argon2PasswordHasher()
    assert await hasher.verify(after.password_hash, new)
    assert not await hasher.verify(after.password_hash, GOOD)


async def test_reset_password_of_unknown_login(
    script: ModuleType, capsys: pytest.CaptureFixture[str]
) -> None:
    args = script.parse_args(["--email", "nobody@example.com", "--reset-password"])
    assert await script.create(args, never) == 1
    assert "No login has the e-mail nobody@example.com." in capsys.readouterr().out


async def test_three_bad_tries_store_nothing(
    script: ModuleType, migrated_settings: Settings, capsys: pytest.CaptureFixture[str]
) -> None:
    prompt = typed("short", GOOD, "not the same", " " * 12)

    assert await script.create(script.parse_args(["--email", "ana@example.com"]), prompt) == 1

    out = capsys.readouterr().out
    assert "at least 12 characters" in out
    assert "The two passwords are not the same." in out
    assert "only spaces" in out
    assert "No password set." in out
    assert await stored(migrated_settings, "ana@example.com") == (None, None)


def test_a_bad_try_can_be_followed_by_a_good_one(script: ModuleType) -> None:
    assert script.ask_password(typed("short", GOOD, "typo", GOOD, GOOD)) == GOOD


async def test_bad_email_is_refused(
    script: ModuleType, migrated_settings: Settings, capsys: pytest.CaptureFixture[str]
) -> None:
    args = script.parse_args(["--email", "not-an-address"])
    assert await script.create(args, typed(GOOD, GOOD)) == 1
    assert "FAILED: This is not an e-mail address" in capsys.readouterr().out


async def test_unmigrated_database_is_refused_before_any_question(
    monkeypatch: pytest.MonkeyPatch, settings: Settings, capsys: pytest.CaptureFixture[str]
) -> None:
    module = load_script()
    monkeypatch.setattr(module, "get_settings", lambda: settings)
    assert await module.create(module.parse_args(["--email", "ana@example.com"]), never) == 1
    assert "alembic upgrade head" in capsys.readouterr().out


def test_ctrl_c_at_the_prompt_changes_nothing(
    script: ModuleType, capsys: pytest.CaptureFixture[str]
) -> None:
    def interrupted(question: str) -> str:
        raise KeyboardInterrupt

    assert script.main(["--email", "ana@example.com"], prompt=interrupted) == 1
    assert "nothing was changed" in capsys.readouterr().out


def test_arguments() -> None:
    script = load_script()
    args = script.parse_args(["--email", "a@example.com"])
    assert (args.tenant, args.tenant_name, args.role, args.reset_password) == (
        "demo",
        None,
        "admin",
        False,
    )
    for bad in (
        [],
        ["--email", "a@example.com", "--tenant", "Bad Tenant"],
        ["--email", "a@example.com", "--role", "owner"],
    ):
        with pytest.raises(SystemExit):
            script.parse_args(bad)
    with pytest.raises(SystemExit):  # there is no way to give the password as an argument
        script.parse_args(["--email", "a@example.com", "--password", GOOD])
