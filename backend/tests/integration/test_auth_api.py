"""/auth/*: log in, refresh, log out and who am I, with the real database and argon2."""

from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any, cast

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from kbbot.core.config import Settings
from kbbot.core.container import Container
from kbbot.domain.models import Tenant, User, UserRole
from kbbot.main import create_app
from tests.fakes import FixedClock
from tests.helpers import bearer

PASSWORD = "correct horse battery"
LOGIN, REFRESH, LOGOUT, ME = (f"/api/v1/auth/{p}" for p in ("login", "refresh", "logout", "me"))


def container_of(client: TestClient) -> Container:
    return cast(Container, cast(FastAPI, client.app).state.container)


@pytest.fixture
def client(migrated_settings: Settings) -> Iterator[TestClient]:
    with TestClient(create_app(migrated_settings)) as client:  # not signed in
        yield client


@pytest.fixture
def ana(client: TestClient) -> User:
    container = container_of(client)
    return client.portal.call(  # type: ignore[union-attr]
        lambda: container.create_user.execute(
            "demo", "ana@example.com", PASSWORD, role=UserRole.ADMIN
        )
    )


def log_in(client: TestClient, email: str = "ana@example.com", password: str = PASSWORD) -> Any:
    return client.post(LOGIN, json={"email": email, "password": password})


def test_log_in_and_use_the_access_token(client: TestClient, ana: User) -> None:
    response = log_in(client, " Ana@Example.com ")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["token_type"] == "bearer"
    assert body["user"] == {
        "id": ana.id,
        "email": "ana@example.com",
        "role": "admin",
        "tenant_id": "demo",
    }
    issued = datetime.fromisoformat(body["expires_at"])
    refresh_until = datetime.fromisoformat(body["refresh_expires_at"])
    assert timedelta(minutes=14) < issued - datetime.now(UTC) <= timedelta(minutes=15)
    assert timedelta(days=13) < refresh_until - datetime.now(UTC) <= timedelta(days=14)
    headers = {"Authorization": f"Bearer {body['access_token']}"}
    assert client.get(ME, headers=headers).json() == body["user"]
    assert client.get("/api/v1/sources", headers=headers).status_code == 200  # an admin route


def test_wrong_password_and_unknown_address_get_the_same_answer(
    client: TestClient, ana: User
) -> None:
    wrong = log_in(client, password="not the password")
    unknown = log_in(client, email="nobody@example.com")

    for response in (wrong, unknown):
        assert response.status_code == 401
        assert response.headers["www-authenticate"] == "Bearer"
        assert response.headers["content-type"] == "application/problem+json"
    strip = ("request_id",)
    assert {k: v for k, v in wrong.json().items() if k not in strip} == {
        k: v for k, v in unknown.json().items() if k not in strip
    }
    assert wrong.json()["detail"] == "Wrong e-mail or password"


def test_a_deactivated_user_cannot_log_in(client: TestClient, ana: User) -> None:
    container = container_of(client)
    client.portal.call(container.users.save, replace(ana, active=False))  # type: ignore[union-attr]
    assert log_in(client).status_code == 401


def test_repeated_wrong_passwords_must_wait(client: TestClient, ana: User) -> None:
    for _ in range(5):
        assert log_in(client, password="not the password").status_code == 401

    blocked = log_in(client)  # the right password, but too soon

    assert blocked.status_code == 429
    assert blocked.headers["retry-after"] == "1"
    assert blocked.json()["type"].endswith("rate-limited")


def test_refresh_gives_a_new_pair_once(client: TestClient, ana: User) -> None:
    first = log_in(client).json()

    second = client.post(REFRESH, json={"refresh_token": first["refresh_token"]})

    assert second.status_code == 200, second.text
    pair = second.json()
    assert pair["refresh_token"] != first["refresh_token"]
    assert pair["user"]["id"] == ana.id
    headers = {"Authorization": f"Bearer {pair['access_token']}"}
    assert client.get(ME, headers=headers).status_code == 200

    reused = client.post(REFRESH, json={"refresh_token": first["refresh_token"]})
    assert reused.status_code == 401
    assert reused.headers["www-authenticate"] == "Bearer"
    # The copy ended the whole login, the newer token included.
    assert client.post(REFRESH, json={"refresh_token": pair["refresh_token"]}).status_code == 401


def test_log_out_ends_the_login(client: TestClient, ana: User) -> None:
    login = log_in(client).json()

    response = client.post(LOGOUT, json={"refresh_token": login["refresh_token"]})

    assert response.status_code == 204
    assert response.content == b""
    assert client.post(REFRESH, json={"refresh_token": login["refresh_token"]}).status_code == 401
    assert client.post(LOGOUT, json={"refresh_token": "made-up"}).status_code == 204


def test_me_needs_a_user_that_still_exists_and_is_active(client: TestClient, ana: User) -> None:
    container = container_of(client)
    headers = {"Authorization": f"Bearer {log_in(client).json()['access_token']}"}
    client.portal.call(container.users.save, replace(ana, active=False))  # type: ignore[union-attr]
    assert client.get(ME, headers=headers).status_code == 401
    assert client.get(ME, headers=bearer(client, "no-such-user")).status_code == 401
    assert client.get(ME).status_code == 401


def test_an_access_token_expires(client: TestClient, ana: User) -> None:
    container = container_of(client)
    container.clock = clock = FixedClock(datetime(2026, 12, 22, 12, tzinfo=UTC))
    headers = {"Authorization": f"Bearer {log_in(client).json()['access_token']}"}
    assert client.get(ME, headers=headers).status_code == 200

    clock.advance(minutes=15)

    response = client.get(ME, headers=headers)
    assert response.status_code == 401
    assert response.json()["detail"] == "The login has expired"


def test_identity_headers_and_body_fields_choose_nothing(client: TestClient, ana: User) -> None:
    acme = Tenant(id="acme", name="Acme")
    client.portal.call(container_of(client).tenants.add, acme)  # type: ignore[union-attr]
    token = log_in(client).json()["access_token"]
    headers = {"Authorization": f"Bearer {token}", "X-Tenant-ID": "acme", "X-User-ID": "bo"}

    assert client.get(ME, headers=headers).json()["tenant_id"] == "demo"
    assert client.get("/api/v1/conversations", headers={"X-Tenant-ID": "demo"}).status_code == 401


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"email": "ana@example.com"},
        {"email": "", "password": PASSWORD},
        {"email": "ana@example.com", "password": ""},
        {"email": "ana@example.com", "password": "x" * 129},
        {"email": "ana@example.com", "password": PASSWORD, "tenant_id": "acme"},
    ],
)
def test_malformed_logins_are_rejected(client: TestClient, body: dict[str, str]) -> None:
    assert client.post(LOGIN, json=body).status_code == 422


@pytest.mark.parametrize("path", [REFRESH, LOGOUT])
@pytest.mark.parametrize("body", [{}, {"refresh_token": ""}, {"refresh_token": "x" * 201}])
def test_malformed_refresh_requests_are_rejected(
    client: TestClient, path: str, body: dict[str, str]
) -> None:
    assert client.post(path, json=body).status_code == 422
