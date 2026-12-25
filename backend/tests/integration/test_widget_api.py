"""Widget keys (admin) and widget visitors, with the real app and databases; fake models."""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterator
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from kbbot.core.config import Settings
from kbbot.core.container import Container
from kbbot.domain.models import Tenant, UserRole
from kbbot.infrastructure.shop.seed import Volumes, seed_shop_database
from kbbot.main import create_app
from tests.fakes import FakeEmbedder, FakeLLM
from tests.helpers import bearer, sign_in

KEYS = "/api/v1/admin/widget-keys"
SESSIONS = "/api/v1/widget/sessions"
SITE = "https://shop.example"
COUNT = json.dumps({"sql": "SELECT COUNT(*) AS n FROM orders"})


def container_of(client: TestClient) -> Container:
    return client.app.state.container  # type: ignore[attr-defined,no-any-return]


@pytest.fixture
def client(migrated_settings: Settings, tmp_path: Path) -> Iterator[TestClient]:
    shop = tmp_path / "widget-shop.db"
    seed_shop_database(shop, tenants={"demo": Volumes(10, 10, 40)}, today=date(2026, 12, 20))
    db = migrated_settings.db.model_copy(update={"shop_db_path": shop})
    with TestClient(create_app(migrated_settings.model_copy(update={"db": db}))) as client:
        sign_in(client)
        container = container_of(client)
        container.embedder = FakeEmbedder(dimension=migrated_settings.vector.dim)
        client.portal.call(container.tenants.add, Tenant(id="acme", name="Acme"))  # type: ignore[union-attr]
        yield client


def new_key(client: TestClient, **body: Any) -> dict[str, Any]:
    fields = {"name": "Shop", "allowed_origins": [SITE]} | body
    response = client.post(KEYS, json=fields)
    assert response.status_code == 201, response.text
    return response.json()  # type: ignore[no-any-return]


def start(client: TestClient, key: str, origin: str = SITE, **body: Any) -> Any:
    fields = {"key": key, "origin": origin, "visitor_id": str(uuid.uuid4())} | body
    return client.post(SESSIONS, json=fields, headers={"Authorization": ""})


def visitor(client: TestClient, key: str) -> dict[str, str]:
    response = start(client, key)
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def test_admins_create_list_and_change_keys(client: TestClient) -> None:
    first = new_key(client, allowed_origins=["HTTPS://Shop.Example:443", "http://localhost:3000"])
    assert first["allowed_origins"] == [SITE, "http://localhost:3000"]
    assert first["public_key"].startswith("wk_")
    assert (first["allow_shop_data"], first["active"]) == (False, True)
    second = new_key(client, name="Intranet", allow_shop_data=True)

    listed = client.get(KEYS).json()["items"]
    assert [key["id"] for key in listed] == [second["id"], first["id"]]  # newest first

    changed = client.patch(f"{KEYS}/{first['id']}", json={"active": False, "name": "Old shop"})
    assert changed.status_code == 200, changed.text
    body = changed.json()
    assert (body["name"], body["active"], body["public_key"]) == (
        "Old shop",
        False,
        first["public_key"],
    )
    assert body["allowed_origins"] == first["allowed_origins"]  # not given: unchanged
    assert client.get(KEYS).json()["items"][1]["active"] is False


def test_a_change_to_an_older_version_is_a_409(client: TestClient) -> None:
    key = new_key(client)
    address, read = f"{KEYS}/{key['id']}", {"updated_at": key["updated_at"]}
    assert client.patch(address, json={"name": "First", **read}).status_code == 200
    late = client.patch(address, json={"name": "Second", **read})
    assert late.status_code == 409
    assert late.json()["type"] == "urn:kbbot:problem:conflict"
    assert client.get(KEYS).json()["items"][0]["name"] == "First"
    assert client.patch(address, json={"active": False}).status_code == 200  # not asked for


@pytest.mark.parametrize(
    "body",
    [
        {"name": "Shop", "allowed_origins": ["https://shop.example/path"]},
        {"name": "Shop", "allowed_origins": ["https://*.example"]},
        {"name": "Shop", "allowed_origins": ["ftp://shop.example"]},
        {"name": "Shop", "allowed_origins": []},
        {"name": "Shop", "allowed_origins": [f"https://s{n}.example" for n in range(21)]},
        {"name": "", "allowed_origins": [SITE]},
        {"name": "Shop", "allowed_origins": [SITE], "tenant_id": "acme"},
        {"name": "Shop", "allowed_origins": [SITE], "public_key": "wk_mine_mine_mine_mine"},
    ],
)
def test_bad_keys_are_refused(client: TestClient, body: dict[str, Any]) -> None:
    response = client.post(KEYS, json=body)
    assert response.status_code == 422, response.text
    assert response.headers["content-type"] == "application/problem+json"
    assert client.get(KEYS).json()["items"] == []


def test_keys_of_other_tenants_are_a_plain_404(client: TestClient) -> None:
    key = new_key(client)
    acme = bearer(client, tenant_id="acme")
    assert client.get(KEYS, headers=acme).json()["items"] == []
    response = client.patch(f"{KEYS}/{key['id']}", json={"active": False}, headers=acme)
    assert response.status_code == 404
    assert client.patch(f"{KEYS}/missing", json={"active": False}).status_code == 404
    assert client.get(KEYS).json()["items"][0]["active"] is True


def test_only_admins_manage_keys(client: TestClient) -> None:
    user = bearer(client, role=UserRole.USER)
    assert client.get(KEYS, headers=user).status_code == 403
    assert (
        client.post(KEYS, json={"name": "x", "allowed_origins": [SITE]}, headers=user).status_code
        == 403
    )
    assert client.get(KEYS, headers={"Authorization": ""}).status_code == 401


def test_the_public_key_gives_the_allowed_sites(client: TestClient) -> None:
    key = new_key(client, allowed_origins=[SITE, "https://other.example"])
    url = f"/api/v1/widget/keys/{key['public_key']}"
    response = client.get(url, headers={"Authorization": ""})
    assert response.status_code == 200
    assert response.json() == {"allowed_origins": [SITE, "https://other.example"]}

    client.patch(f"{KEYS}/{key['id']}", json={"active": False})
    assert client.get(url, headers={"Authorization": ""}).status_code == 404
    assert client.get("/api/v1/widget/keys/wk_unknown_unknown_x").status_code == 404
    assert client.get("/api/v1/widget/keys/not-a-key").status_code == 404


def test_a_session_is_given_to_allowed_sites_only(client: TestClient) -> None:
    key = new_key(client)
    response = start(client, key["public_key"], "https://shop.example:443")
    assert response.status_code == 200, response.text
    session = response.json()
    assert session["allow_shop_data"] is False
    expires = session["expires_at"]
    now = container_of(client).clock.now()
    lifetime = timedelta(minutes=container_of(client).settings.auth.widget_token_minutes)
    assert expires.startswith(str((now + lifetime).date()))

    assert start(client, key["public_key"], "https://evil.example").status_code == 403
    assert start(client, key["public_key"], "null").status_code == 403
    assert start(client, "wk_unknown_unknown_x").status_code == 404
    assert start(client, key["public_key"], visitor_id="me").status_code == 422
    client.patch(f"{KEYS}/{key['id']}", json={"active": False})
    assert start(client, key["public_key"]).status_code == 404


def test_a_visitor_chats_and_sees_only_their_own_conversations(client: TestClient) -> None:
    key = new_key(client)
    first, second = visitor(client, key["public_key"]), visitor(client, key["public_key"])
    container_of(client).llm = FakeLLM(["Hello!"])

    response = client.post("/api/v1/chat", json={"question": "Hi"}, headers=first)
    assert response.status_code == 200, response.text
    conversation_id = json.loads(response.text.split("\n")[1].removeprefix("data: "))[
        "conversation_id"
    ]

    mine = client.get("/api/v1/conversations", headers=first).json()["items"]
    assert [c["id"] for c in mine] == [conversation_id]
    assert client.get("/api/v1/conversations", headers=second).json()["items"] == []
    url = f"/api/v1/conversations/{conversation_id}"
    assert client.get(url, headers=second).status_code == 404
    assert client.get(url, headers=first).status_code == 200

    # Visitors are no users: no account, no admin pages.
    assert client.get("/api/v1/auth/me", headers=first).status_code == 401
    assert client.get(KEYS, headers=first).status_code == 403


def meta_of(body: str) -> dict[str, Any]:
    name, data = body.split("\n\n")[0].split("\n")
    assert name == "event: meta"
    return json.loads(data.removeprefix("data: "))  # type: ignore[no-any-return]


def test_without_shop_data_visitors_get_documents_only(client: TestClient) -> None:
    public = visitor(client, new_key(client)["public_key"])
    container_of(client).llm = FakeLLM([COUNT, "40 orders."])
    response = client.post(
        "/api/v1/chat", json={"question": "Total number of orders"}, headers=public
    )
    assert response.status_code == 200, response.text
    assert meta_of(response.text)["route"] == "rag"
    assert "event: sql" not in response.text

    internal = visitor(client, new_key(client, allow_shop_data=True)["public_key"])
    container_of(client).llm = FakeLLM([COUNT, "40 orders."])
    response = client.post(
        "/api/v1/chat", json={"question": "Total number of orders"}, headers=internal
    )
    assert meta_of(response.text)["route"] == "sql"
    assert "event: sql" in response.text
