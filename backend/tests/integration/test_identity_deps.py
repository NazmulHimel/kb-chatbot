from collections.abc import Iterator

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from kbbot.api.deps import TenantDep, UserDep
from kbbot.core.config import Settings
from kbbot.main import create_app


@pytest.fixture
def app_client(migrated_settings: Settings) -> Iterator[TestClient]:
    app: FastAPI = create_app(migrated_settings)

    @app.get("/whoami")
    async def whoami(tenant_id: TenantDep, user_id: UserDep) -> dict[str, str | None]:
        return {"tenant_id": tenant_id, "user_id": user_id}

    with TestClient(app) as client:
        yield client


def test_default_tenant_is_seeded_demo(app_client: TestClient) -> None:
    response = app_client.get("/whoami")
    assert response.status_code == 200
    assert response.json() == {"tenant_id": "demo", "user_id": None}


def test_header_selects_tenant_and_user(app_client: TestClient) -> None:
    response = app_client.get("/whoami", headers={"X-Tenant-ID": "demo", "X-User-ID": "u-1"})
    assert response.json() == {"tenant_id": "demo", "user_id": "u-1"}


def test_unknown_tenant_is_not_found(app_client: TestClient) -> None:
    response = app_client.get("/whoami", headers={"X-Tenant-ID": "nobody"})
    assert response.status_code == 404
    assert response.headers["content-type"] == "application/problem+json"


@pytest.mark.parametrize("tenant", ["Demo", "-x", "a" * 37, "a b", "x;drop"])
def test_malformed_tenant_is_rejected(app_client: TestClient, tenant: str) -> None:
    response = app_client.get("/whoami", headers={"X-Tenant-ID": tenant})
    assert response.status_code == 422


def test_malformed_user_is_rejected(app_client: TestClient) -> None:
    response = app_client.get("/whoami", headers={"X-User-ID": "a b"})
    assert response.status_code == 422
