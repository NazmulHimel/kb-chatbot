"""Every route needs a login unless it is on a short public list, and the right role.

This walks all routes of the app, so a new endpoint cannot be left open by accident: put its
router into the right group in ``kbbot.api.v1.router``, or add it to PUBLIC here on purpose.
"""

import importlib
import pkgutil
import re
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from kbbot.api.v1 import routers
from kbbot.domain.models import UserRole
from kbbot.main import create_app
from tests.helpers import bearer, isolated_settings, migrate

PUBLIC = {
    ("GET", "/api/v1/health"),
    ("POST", "/api/v1/auth/login"),
    ("POST", "/api/v1/auth/refresh"),
    ("POST", "/api/v1/auth/logout"),
    ("GET", "/api/v1/widget/keys/{public_key}"),
    ("POST", "/api/v1/widget/sessions"),
}
VISITOR = "visitor:0190a5b2-7c3d-4e5f-8a9b-0c1d2e3f4a5b"
ADMIN_ONLY = ("/api/v1/admin/", "/api/v1/sources", "/api/v1/documents", "/api/v1/jobs")

# Routes only: building the app touches no database, and the lifespan does not run here.
SCHEMA = create_app(isolated_settings(Path("unused"))).openapi()
ROUTES = sorted((method.upper(), path) for path, ops in SCHEMA["paths"].items() for method in ops)
PROTECTED = [r for r in ROUTES if r not in PUBLIC]
ADMIN_ROUTES = [r for r in PROTECTED if r[1].startswith(ADMIN_ONLY)]
USER_ROUTES = [r for r in PROTECTED if not r[1].startswith(ADMIN_ONLY)]


def concrete(path: str) -> str:
    return re.sub(r"\{[^}]+\}", "x", path)


def call(client: TestClient, method: str, path: str, headers: dict[str, str]) -> int:
    return client.request(method, concrete(path), headers=headers, json={}).status_code


@pytest.fixture(scope="module")
def client(tmp_path_factory: pytest.TempPathFactory) -> Iterator[TestClient]:
    settings = isolated_settings(tmp_path_factory.mktemp("routes"))
    migrate(settings.db.app_db_url)
    with TestClient(create_app(settings)) as client:
        yield client


@pytest.fixture(scope="module")
def member(client: TestClient) -> str:
    """A stored user's id: /auth/me answers only for users that exist."""
    container = client.app.state.container  # type: ignore[attr-defined]
    user = client.portal.call(  # type: ignore[union-attr]
        lambda: container.create_user.execute("demo", "door@example.com", "door test pass phrase")
    )
    return str(user.id)


def test_the_route_list_is_complete() -> None:
    declared = [
        (method, route)
        for info in pkgutil.iter_modules(routers.__path__)
        for route in importlib.import_module(f"{routers.__name__}.{info.name}").router.routes
        if isinstance(route, APIRoute)
        for method in route.methods
    ]
    # Every route of every router module is in the app, and none hides from the schema.
    assert len(declared) == len(ROUTES) >= 30
    assert all(route.include_in_schema for _, route in declared)
    assert all(path.startswith("/api/v1/") for _, path in ROUTES)
    assert set(PUBLIC) <= set(ROUTES)  # a renamed public route must be renamed here too
    assert ("GET", "/api/v1/auth/me") in USER_ROUTES
    assert ("POST", "/api/v1/chat") in USER_ROUTES
    assert ("DELETE", "/api/v1/sources/{source_id}") in ADMIN_ROUTES
    assert ("POST", "/api/v1/admin/widget-keys") in ADMIN_ROUTES


def test_the_schema_shows_which_routes_need_a_token() -> None:
    for method, path in ROUTES:
        needs_token = bool(SCHEMA["paths"][path][method.lower()].get("security"))
        assert needs_token == ((method, path) not in PUBLIC), (method, path)


@pytest.mark.parametrize(("method", "path"), PROTECTED)
def test_no_token_no_entry(client: TestClient, method: str, path: str) -> None:
    response = client.request(method, concrete(path), json={})
    assert response.status_code == 401, response.text
    assert response.headers["www-authenticate"] == "Bearer"


@pytest.mark.parametrize(("method", "path"), PROTECTED)
def test_a_bad_token_is_no_token(client: TestClient, method: str, path: str) -> None:
    assert call(client, method, path, {"Authorization": "Bearer not-a-token"}) == 401
    assert call(client, method, path, {"Authorization": "Basic YTpi"}) == 401


@pytest.mark.parametrize(("method", "path"), ADMIN_ROUTES)
def test_users_cannot_use_admin_routes(client: TestClient, method: str, path: str) -> None:
    response = client.request(
        method, concrete(path), headers=bearer(client, role=UserRole.USER), json={}
    )
    assert response.status_code == 403, response.text
    assert response.json()["type"].endswith("forbidden")


@pytest.mark.parametrize(("method", "path"), ADMIN_ROUTES)
def test_widget_visitors_cannot_use_admin_routes(
    client: TestClient, method: str, path: str
) -> None:
    for shop_data in (False, True):
        headers = bearer(
            client, VISITOR, role=UserRole.USER, widget_key_id="k1", shop_data=shop_data
        )
        assert call(client, method, path, headers) == 403, path


@pytest.mark.parametrize(("method", "path"), USER_ROUTES)
def test_widget_visitors_get_past_the_door_of_user_routes(
    client: TestClient, method: str, path: str
) -> None:
    headers = bearer(client, VISITOR, role=UserRole.USER, widget_key_id="k1", shop_data=False)
    status = call(client, method, path, headers)
    if path == "/api/v1/auth/me":
        assert status == 401  # a visitor is no stored user: "who am I" has no answer
    else:
        assert status not in (401, 403), (path, status)


@pytest.mark.parametrize(("method", "path"), USER_ROUTES)
def test_users_and_admins_get_past_the_door_of_user_routes(
    client: TestClient, member: str, method: str, path: str
) -> None:
    for role in UserRole:
        # Past the login check; the request itself may still be wrong (404, 422 ...).
        assert call(client, method, path, bearer(client, member, role=role)) not in (401, 403)


def test_admins_get_past_the_door_of_admin_routes(client: TestClient) -> None:
    readers = [r for r in ADMIN_ROUTES if r[0] == "GET"]  # the writing ones would start work
    assert len(readers) >= 8
    for method, path in readers:
        assert call(client, method, path, bearer(client)) not in (401, 403), path


def test_public_routes_need_no_token(client: TestClient) -> None:
    assert call(client, "GET", "/api/v1/health", {}) == 200
    # Without a body they are malformed, not forbidden.
    for path in (
        "/api/v1/auth/login",
        "/api/v1/auth/refresh",
        "/api/v1/auth/logout",
        "/api/v1/widget/sessions",
    ):
        assert client.post(path).status_code == 422
    assert call(client, "GET", "/api/v1/widget/keys/wk_unknown1234567890ab", {}) == 404
