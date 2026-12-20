import asyncio
import ipaddress
from collections.abc import AsyncIterator, Iterator

import httpx
import pytest
import respx

from kbbot.core.errors import FetchFailed, NotFound, ValidationFailed
from kbbot.infrastructure.http.fetcher import (
    HttpxWebFetcher,
    is_public_address,
    system_resolver,
)

PUBLIC_IP = "93.184.216.34"
DNS = {
    "shop.example": [PUBLIC_IP],
    "localhost": ["127.0.0.1", "::1"],
    "cdn.example": ["2606:2800:220:1:248:1893:25c8:1946"],
    "intranet.example": ["10.0.0.5"],
    "rebind.example": [PUBLIC_IP, "127.0.0.1"],  # one bad answer is enough to refuse
    "metadata.example": ["169.254.169.254"],
}


async def fake_resolver(host: str, port: int) -> list[str]:
    if host not in DNS:
        raise FetchFailed(f"Could not resolve host {host}")
    return DNS[host]


@pytest.fixture
async def fetcher() -> AsyncIterator[HttpxWebFetcher]:
    client = HttpxWebFetcher(timeout=2, max_bytes=1000, resolver=fake_resolver)
    yield client
    await client.aclose()


@pytest.fixture
def mock() -> Iterator[respx.MockRouter]:
    with respx.mock(assert_all_called=False) as router:
        yield router


async def test_fetch_connects_to_the_checked_ip_with_host_and_sni(
    fetcher: HttpxWebFetcher, mock: respx.MockRouter
) -> None:
    route = mock.get(f"https://{PUBLIC_IP}/help?x=1").respond(
        200, html="<h1>Help</h1>", headers={"Content-Type": "text/html; charset=utf-8"}
    )
    page = await fetcher.fetch("https://shop.example/help?x=1#top")

    assert page.content == b"<h1>Help</h1>"
    assert page.content_type == "text/html; charset=utf-8"
    assert page.url == "https://shop.example/help?x=1#top"
    assert page.final_url == "https://shop.example/help?x=1"  # fragment dropped
    request = route.calls.last.request
    assert request.headers["host"] == "shop.example"
    assert request.extensions["sni_hostname"] == "shop.example"
    assert request.headers["user-agent"].startswith("kbbot/")


async def test_ipv6_host_and_custom_port(fetcher: HttpxWebFetcher, mock: respx.MockRouter) -> None:
    route = mock.get("http://[2606:2800:220:1:248:1893:25c8:1946]:8080/a").respond(200, text="ok")
    page = await fetcher.fetch("http://cdn.example:8080/a")
    assert page.content == b"ok"
    assert route.calls.last.request.headers["host"] == "cdn.example:8080"
    assert "sni_hostname" not in route.calls.last.request.extensions  # plain http


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1/admin",
        "http://localhost/",
        "http://[::1]/",
        "http://[::ffff:127.0.0.1]/",
        "http://10.1.2.3/",
        "http://192.168.0.1/",
        "http://100.64.0.1/",  # carrier-grade NAT
        "http://169.254.169.254/latest/meta-data/",  # cloud metadata
        "http://0.0.0.0/",
        "http://intranet.example/",
        "http://rebind.example/",
        "http://metadata.example/",
    ],
)
async def test_internal_addresses_are_refused_before_any_request(
    fetcher: HttpxWebFetcher, mock: respx.MockRouter, url: str
) -> None:
    with pytest.raises(ValidationFailed, match="private or local"):
        await fetcher.fetch(url)
    assert not mock.calls


@pytest.mark.parametrize(
    ("url", "message"),
    [
        ("ftp://shop.example/file", "Only http and https"),
        ("file:///etc/passwd", "Only http and https"),
        ("javascript:alert(1)", "Only http and https"),
        ("https://user:secret@shop.example/", "user name or password"),
        ("https:///path-only", "no host"),
        ("not a url", "Only http and https"),
    ],
)
async def test_bad_urls_are_rejected(fetcher: HttpxWebFetcher, url: str, message: str) -> None:
    with pytest.raises(ValidationFailed, match=message):
        await fetcher.check(url)


async def test_check_returns_normalised_url(fetcher: HttpxWebFetcher) -> None:
    assert await fetcher.check("  https://SHOP.example/a#b ") == "https://shop.example/a"
    with pytest.raises(ValidationFailed, match="private or local"):
        await fetcher.check("http://intranet.example/")


async def test_allow_private_permits_intranet_hosts(mock: respx.MockRouter) -> None:
    mock.get("http://10.0.0.5/wiki").respond(200, text="intranet")
    fetcher = HttpxWebFetcher(timeout=2, max_bytes=1000, resolver=fake_resolver, allow_private=True)
    try:
        page = await fetcher.fetch("http://intranet.example/wiki")
    finally:
        await fetcher.aclose()
    assert page.content == b"intranet"


async def test_redirects_are_followed_and_each_hop_is_checked(
    fetcher: HttpxWebFetcher, mock: respx.MockRouter
) -> None:
    mock.get(f"https://{PUBLIC_IP}/old").respond(301, headers={"Location": "/new"})
    mock.get(f"https://{PUBLIC_IP}/new").respond(200, text="moved")
    page = await fetcher.fetch("https://shop.example/old")
    assert page.content == b"moved"
    assert page.final_url == "https://shop.example/new"

    mock.get(f"https://{PUBLIC_IP}/sneaky").respond(
        302, headers={"Location": "http://169.254.169.254/latest/meta-data/"}
    )
    with pytest.raises(ValidationFailed, match="private or local"):
        await fetcher.fetch("https://shop.example/sneaky")


async def test_redirect_loop_stops(fetcher: HttpxWebFetcher, mock: respx.MockRouter) -> None:
    mock.get(f"https://{PUBLIC_IP}/loop").respond(302, headers={"Location": "/loop"})
    with pytest.raises(FetchFailed, match="Too many redirects"):
        await fetcher.fetch("https://shop.example/loop")


@pytest.mark.parametrize(("status", "error"), [(404, NotFound), (410, NotFound)])
async def test_gone_pages_raise_not_found(
    fetcher: HttpxWebFetcher, mock: respx.MockRouter, status: int, error: type[Exception]
) -> None:
    mock.get(f"https://{PUBLIC_IP}/gone").respond(status)
    with pytest.raises(error, match=f"HTTP {status}"):
        await fetcher.fetch("https://shop.example/gone")


async def test_server_errors_and_network_errors_raise_fetch_failed(
    fetcher: HttpxWebFetcher, mock: respx.MockRouter
) -> None:
    mock.get(f"https://{PUBLIC_IP}/broken").respond(500)
    with pytest.raises(FetchFailed, match="HTTP 500"):
        await fetcher.fetch("https://shop.example/broken")
    mock.get(f"https://{PUBLIC_IP}/down").mock(side_effect=httpx.ConnectError("refused"))
    with pytest.raises(FetchFailed, match="ConnectError"):
        await fetcher.fetch("https://shop.example/down")
    with pytest.raises(FetchFailed, match="resolve"):
        await fetcher.fetch("https://unknown.example/")


async def test_body_size_limit_by_header_and_by_stream(
    fetcher: HttpxWebFetcher, mock: respx.MockRouter
) -> None:
    mock.get(f"https://{PUBLIC_IP}/declared").respond(
        200, headers={"Content-Length": "5000"}, content=b"x"
    )
    with pytest.raises(ValidationFailed, match="larger than the limit"):
        await fetcher.fetch("https://shop.example/declared")

    async def chunks() -> AsyncIterator[bytes]:
        for _ in range(20):
            yield b"y" * 100

    mock.get(f"https://{PUBLIC_IP}/streamed").respond(200, stream=chunks())  # no length
    with pytest.raises(ValidationFailed, match="larger than the limit"):
        await fetcher.fetch("https://shop.example/streamed")

    mock.get(f"https://{PUBLIC_IP}/exact").respond(200, content=b"z" * 1000)
    assert len((await fetcher.fetch("https://shop.example/exact")).content) == 1000


async def test_whole_download_has_a_deadline(mock: respx.MockRouter) -> None:
    async def slow(request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(5)
        return httpx.Response(200)

    mock.get(f"https://{PUBLIC_IP}/slow").mock(side_effect=slow)
    fetcher = HttpxWebFetcher(timeout=0.05, max_bytes=1000, resolver=fake_resolver)
    try:
        with pytest.raises(FetchFailed, match="Timed out"):
            await fetcher.fetch("https://shop.example/slow")
    finally:
        await fetcher.aclose()


async def test_default_resolver_refuses_localhost() -> None:
    addresses = await system_resolver("localhost", 80)
    assert {"127.0.0.1", "::1"} & set(addresses)
    fetcher = HttpxWebFetcher(timeout=2, max_bytes=1000)  # the real OS resolver
    try:
        with pytest.raises(ValidationFailed, match="private or local"):
            await fetcher.fetch("http://localhost:8000/api/v1/health")
    finally:
        await fetcher.aclose()


@pytest.mark.parametrize(
    ("address", "public"),
    [
        ("93.184.216.34", True),
        ("2606:2800:220:1:248:1893:25c8:1946", True),
        ("127.0.0.1", False),
        ("10.0.0.1", False),
        ("172.16.0.1", False),
        ("192.168.1.1", False),
        ("100.64.0.1", False),
        ("169.254.169.254", False),
        ("224.0.0.1", False),
        ("::1", False),
        ("fe80::1", False),
        ("fc00::1", False),
        ("::ffff:10.0.0.1", False),
        ("::ffff:93.184.216.34", True),
    ],
)
def test_is_public_address(address: str, public: bool) -> None:
    assert is_public_address(ipaddress.ip_address(address)) is public
