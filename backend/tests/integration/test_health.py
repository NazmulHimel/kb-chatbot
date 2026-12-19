from fastapi.testclient import TestClient

from kbbot import __version__


def test_health_reports_status(migrated_client: TestClient) -> None:
    response = migrated_client.get("/api/v1/health")

    assert response.status_code == 200
    body = response.json()
    assert body == {
        "status": "ok",
        "version": __version__,
        "environment": "development",
        "llm_provider": "groq",
        "db": "ok",
    }


def test_health_flags_missing_migrations(client: TestClient) -> None:
    body = client.get("/api/v1/health").json()

    assert body["db"] == "outdated"
    assert body["status"] == "degraded"


def test_request_id_is_generated_and_echoed(client: TestClient) -> None:
    generated = client.get("/api/v1/health")
    assert len(generated.headers["x-request-id"]) == 32

    echoed = client.get("/api/v1/health", headers={"X-Request-ID": "abc-123"})
    assert echoed.headers["x-request-id"] == "abc-123"


def test_cors_allows_configured_origin(client: TestClient) -> None:
    response = client.options(
        "/api/v1/health",
        headers={"Origin": "http://localhost:3000", "Access-Control-Request-Method": "GET"},
    )
    assert response.headers["access-control-allow-origin"] == "http://localhost:3000"
