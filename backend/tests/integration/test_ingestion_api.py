"""Sources, documents and jobs endpoints, end to end with the real app and databases."""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

from kbbot.core.config import IngestionSettings, Settings
from kbbot.core.container import Container
from kbbot.domain.models import KnowledgeKind, Tenant
from kbbot.main import create_app
from tests.fakes import FakeEmbedder, FakeWebFetcher
from tests.helpers import bearer, sign_in

FAQ = b"# Returns\n\nReturn within 7 days.\n\n## Refunds\n\nRefunds take 3 days."
PAGE = (
    "<html><head><title>Shipping</title></head><body><main><h1>Shipping</h1>"
    "<p>We ship in 2 days.</p></main></body></html>"
)
URL = "https://shop.example/help/shipping"


def container_of(client: TestClient) -> Container:
    return client.app.state.container  # type: ignore[attr-defined,no-any-return]


def wait_for_jobs(client: TestClient) -> None:
    client.portal.call(container_of(client).job_queue.join)  # type: ignore[union-attr]


def use_fakes(client: TestClient) -> FakeWebFetcher:
    container = container_of(client)
    client.portal.call(container.fetcher.aclose)  # type: ignore[attr-defined,union-attr]
    container.embedder = FakeEmbedder(dimension=container.settings.vector.dim)
    fetcher = FakeWebFetcher()
    container.fetcher = fetcher
    return fetcher


@pytest.fixture
def api(migrated_client: TestClient) -> TestClient:
    use_fakes(migrated_client)
    return migrated_client


@pytest.fixture
def fetcher(api: TestClient) -> FakeWebFetcher:
    fake = container_of(api).fetcher
    assert isinstance(fake, FakeWebFetcher)
    return fake


def upload(client: TestClient, name: str = "returns.md", data: bytes = FAQ, **form: Any) -> Any:
    return client.post(
        "/api/v1/sources/upload", files={"file": (name, data, "text/markdown")}, data=form
    )


def test_upload_is_accepted_ingested_and_listed(api: TestClient) -> None:
    response = upload(api)
    assert response.status_code == 202
    body = response.json()
    job_id = body["job"]["id"]
    assert body["job"]["status"] == "queued"
    assert body["source"]["type"] == "upload"
    assert body["source"]["name"] == "returns.md"
    assert response.headers["location"] == f"/api/v1/jobs/{job_id}"

    wait_for_jobs(api)
    job = api.get(f"/api/v1/jobs/{job_id}").json()
    assert job["status"] == "succeeded"
    assert job["finished"] is True
    assert job["counts"]["documents_ingested"] == 1
    assert job["counts"]["chunks_written"] > 0

    (document,) = api.get("/api/v1/documents").json()["items"]
    assert document["title"] == "Returns"
    assert document["uri"] == "upload://returns.md"
    assert document["chunks"] == job["counts"]["chunks_written"]
    (source,) = api.get("/api/v1/sources").json()["items"]
    assert source["status"] == "ready"


def test_same_file_name_reuses_source_and_skips_unchanged(api: TestClient) -> None:
    first = upload(api).json()
    wait_for_jobs(api)
    second = upload(api).json()
    wait_for_jobs(api)
    assert second["source"]["id"] == first["source"]["id"]
    job = api.get(f"/api/v1/jobs/{second['job']['id']}").json()
    assert job["counts"]["documents_skipped"] == 1

    forced = upload(api, force="true").json()
    wait_for_jobs(api)
    counts = api.get(f"/api/v1/jobs/{forced['job']['id']}").json()["counts"]
    assert counts["documents_ingested"] == 1
    assert len(api.get("/api/v1/documents").json()["items"]) == 1


def test_title_form_field_overrides_the_parsed_title(api: TestClient) -> None:
    upload(api, title="Return policy 2026")
    wait_for_jobs(api)
    (document,) = api.get("/api/v1/documents").json()["items"]
    assert document["title"] == "Return policy 2026"


@pytest.mark.parametrize(
    ("name", "data", "detail"),
    [
        ("virus.exe", b"MZ", "not accepted"),
        ("empty.md", b"", "is empty"),
        ("noextension", b"text", "not accepted"),
    ],
)
def test_rejected_uploads(api: TestClient, name: str, data: bytes, detail: str) -> None:
    response = upload(api, name, data)
    assert response.status_code == 422
    assert response.headers["content-type"] == "application/problem+json"
    assert detail in response.json()["detail"]
    assert api.get("/api/v1/sources").json()["items"] == []  # nothing stored or queued


def test_too_large_upload_is_413(migrated_settings: Settings, tmp_path: Any) -> None:
    small = migrated_settings.model_copy(
        update={"ingestion": IngestionSettings(upload_dir=tmp_path / "up", max_upload_mb=1)}
    )
    with TestClient(create_app(small)) as client:
        sign_in(client)
        use_fakes(client)
        response = upload(client, "big.txt", b"x" * (1024 * 1024 + 1))
        assert response.status_code == 413
        assert response.json()["type"].endswith("payload-too-large")
        assert upload(client, "fits.txt", b"x" * (1024 * 1024)).status_code == 202
        wait_for_jobs(client)


def test_windows_path_in_file_name_is_reduced_to_the_base_name(api: TestClient) -> None:
    body = upload(api, "C:\\Users\\shop\\Desktop\\returns.md").json()
    assert body["source"]["name"] == "returns.md"
    wait_for_jobs(api)


def test_url_is_accepted_fetched_and_ingested(api: TestClient, fetcher: FakeWebFetcher) -> None:
    fetcher.page(URL, PAGE)
    response = api.post("/api/v1/sources/url", json={"url": URL, "name": "Shipping help"})
    assert response.status_code == 202
    body = response.json()
    assert body["source"] == body["source"] | {"type": "url", "uri": URL, "name": "Shipping help"}

    wait_for_jobs(api)
    job = api.get(f"/api/v1/jobs/{body['job']['id']}").json()
    assert job["status"] == "succeeded"
    (document,) = api.get("/api/v1/documents").json()["items"]
    assert document["uri"] == URL
    assert document["title"] == "Shipping"

    again = api.post("/api/v1/sources/url", json={"url": URL}).json()
    assert again["source"]["id"] == body["source"]["id"]
    assert again["source"]["name"] == "Shipping help"  # kept when no new name is given
    wait_for_jobs(api)


def test_failed_url_job_reports_the_reason(api: TestClient) -> None:
    body = api.post("/api/v1/sources/url", json={"url": URL}).json()  # not served → 404
    wait_for_jobs(api)
    job = api.get(f"/api/v1/jobs/{body['job']['id']}").json()
    assert job["status"] == "failed"
    assert "Page not found" in job["error"]
    (source,) = api.get("/api/v1/sources").json()["items"]
    assert source["status"] == "failed"


def test_url_validation_uses_the_ssrf_guard(migrated_client: TestClient) -> None:
    for url in ("http://127.0.0.1:8000/admin", "http://169.254.169.254/", "file:///etc/passwd"):
        response = migrated_client.post("/api/v1/sources/url", json={"url": url})
        assert response.status_code == 422, url
    assert migrated_client.get("/api/v1/sources").json()["items"] == []
    too_long = {"url": "https://a.example/" + "a" * 2048}
    assert migrated_client.post("/api/v1/sources/url", json=too_long).status_code == 422


def test_delete_document_removes_it_and_its_vectors(api: TestClient) -> None:
    upload(api)
    wait_for_jobs(api)
    (document,) = api.get("/api/v1/documents").json()["items"]
    container = container_of(api)

    def vector_hits() -> int:
        return len(
            api.portal.call(  # type: ignore[union-attr]
                container.vector_store.search_keyword, "refunds", "demo", [KnowledgeKind.CHUNK], 10
            )
        )

    upload_dir = container.settings.ingestion.upload_dir
    stored = [p for p in upload_dir.rglob("*") if p.is_file()]
    assert len(stored) == 1

    assert vector_hits() > 0
    response = api.delete(f"/api/v1/documents/{document['id']}")
    assert response.status_code == 204
    assert response.content == b""
    assert api.get("/api/v1/documents").json()["items"] == []
    assert vector_hits() == 0
    assert not stored[0].exists()  # the uploaded original is gone from the server too
    assert api.delete(f"/api/v1/documents/{document['id']}").status_code == 404


def test_documents_filter_by_source(api: TestClient) -> None:
    a = upload(api, "a.md", b"# A\n\nAlpha text.").json()
    upload(api, "b.md", b"# B\n\nBeta text.")
    wait_for_jobs(api)
    items = api.get("/api/v1/documents", params={"source_id": a["source"]["id"]}).json()["items"]
    assert [d["title"] for d in items] == ["A"]
    assert len(api.get("/api/v1/documents").json()["items"]) == 2


def test_jobs_list_is_newest_first_and_limited(api: TestClient) -> None:
    ids = [upload(api, f"f{i}.md", b"# F\n\ntext %d" % i).json()["job"]["id"] for i in range(3)]
    wait_for_jobs(api)
    listed = [j["id"] for j in api.get("/api/v1/jobs", params={"limit": 2}).json()["items"]]
    assert listed == ids[::-1][:2]
    assert api.get("/api/v1/jobs", params={"limit": 0}).status_code == 422
    assert api.get("/api/v1/jobs", params={"limit": 201}).status_code == 422


@pytest.fixture
def two_tenants(api: TestClient) -> TestClient:
    acme = Tenant(id="acme", name="Acme")
    api.portal.call(container_of(api).tenants.add, acme)  # type: ignore[union-attr]
    return api


def test_tenants_cannot_see_or_touch_each_others_data(two_tenants: TestClient) -> None:
    api = two_tenants
    body = upload(api).json()
    wait_for_jobs(api)
    (document,) = api.get("/api/v1/documents").json()["items"]
    acme = bearer(api, tenant_id="acme")

    assert api.get(f"/api/v1/jobs/{body['job']['id']}", headers=acme).status_code == 404
    assert api.get("/api/v1/jobs", headers=acme).json()["items"] == []
    assert api.get("/api/v1/documents", headers=acme).json()["items"] == []
    assert api.get("/api/v1/sources", headers=acme).json()["items"] == []
    assert api.delete(f"/api/v1/documents/{document['id']}", headers=acme).status_code == 404
    assert len(api.get("/api/v1/documents").json()["items"]) == 1  # demo's document survived


def test_unknown_job_is_404(api: TestClient) -> None:
    response = api.get("/api/v1/jobs/does-not-exist")
    assert response.status_code == 404
    assert response.json()["type"].endswith("not-found")


def test_a_source_that_never_worked_can_be_deleted(two_tenants: TestClient) -> None:
    client = two_tenants
    source = client.post("/api/v1/sources/url", json={"url": URL}).json()["source"]
    wait_for_jobs(client)  # HTTP 404: there is no document to delete
    assert client.get("/api/v1/documents").json()["items"] == []
    path = f"/api/v1/sources/{source['id']}"
    assert client.delete(path, headers=bearer(client, tenant_id="acme")).status_code == 404
    assert client.delete(path).status_code == 204
    assert client.get("/api/v1/sources").json()["items"] == []
    assert client.delete(path).status_code == 404


def test_deleting_a_source_deletes_its_document_and_file(api: TestClient) -> None:
    client = api
    upload(client)
    wait_for_jobs(client)
    container = container_of(client)
    folder = container.settings.ingestion.upload_dir
    assert [p for p in folder.rglob("*") if p.is_file()]
    [source] = client.get("/api/v1/sources").json()["items"]
    assert client.delete(f"/api/v1/sources/{source['id']}").status_code == 204
    assert client.get("/api/v1/documents").json()["items"] == []
    assert [p for p in folder.rglob("*") if p.is_file()] == []
    ids = client.portal.call(container.vector_store.list_ids, "demo", KnowledgeKind.CHUNK)  # type: ignore[union-attr]
    assert ids == []
