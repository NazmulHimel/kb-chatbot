"""Download web pages for ingestion without letting a URL reach internal services (SSRF).

Every request, including each redirect hop, goes through the same checks:

* only ``http``/``https``, no credentials in the URL;
* the host name is resolved here and **every** address must be public (no loopback,
  private, link-local/cloud-metadata, CGNAT, multicast or reserved ranges, also when
  wrapped as IPv4-mapped IPv6), unless ``allow_private`` is set for an intranet install;
* the connection goes to the address that was checked (the URL's host is replaced by the
  IP; ``Host`` and TLS SNI keep the name), so DNS cannot answer differently on connect;
* redirects are followed by hand, at most ``max_redirects``;
* the body is streamed and cut off at ``max_bytes``; the whole download must finish within
  ``timeout`` seconds.
"""

from __future__ import annotations

import asyncio
import ipaddress
import socket
from collections.abc import Awaitable, Callable

import httpx

from kbbot import __version__
from kbbot.core.errors import FetchFailed, NotFound, PayloadTooLarge, ValidationFailed
from kbbot.domain.models import FetchedResource

Resolver = Callable[[str, int], Awaitable[list[str]]]
IPAddress = ipaddress.IPv4Address | ipaddress.IPv6Address

USER_AGENT = f"kbbot/{__version__} (knowledge-base ingestion)"
_ACCEPT = (
    "text/html,application/xhtml+xml,text/markdown,text/plain,text/csv,application/pdf,"
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document;q=0.9,*/*;q=0.1"
)
_GONE = frozenset({404, 410})


async def system_resolver(host: str, port: int) -> list[str]:
    """All addresses the OS resolver returns for ``host``."""
    loop = asyncio.get_running_loop()
    try:
        infos = await loop.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise FetchFailed(f"Could not resolve host {host}") from exc
    return list(dict.fromkeys(str(info[4][0]) for info in infos))


def is_public_address(address: IPAddress) -> bool:
    """True only for globally routable unicast addresses."""
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
        address = address.ipv4_mapped
    return address.is_global and not address.is_multicast


class HttpxWebFetcher:
    """Implements :class:`~kbbot.domain.ports.WebFetcherPort` with httpx."""

    def __init__(
        self,
        *,
        timeout: float,
        max_bytes: int,
        allow_private: bool = False,
        max_redirects: int = 5,
        resolver: Resolver | None = None,
    ) -> None:
        self._timeout = timeout
        self._max_bytes = max_bytes
        self._allow_private = allow_private
        self._max_redirects = max_redirects
        self._resolve = resolver or system_resolver
        self._client = httpx.AsyncClient(
            timeout=timeout,
            follow_redirects=False,
            trust_env=False,  # a proxy from the environment would bypass the address checks
            # Connections are keyed by IP, so a kept-alive TLS connection could be reused for
            # another host name on the same IP with the wrong SNI. Fetches are rare: no reuse.
            limits=httpx.Limits(max_keepalive_connections=0),
            headers={"User-Agent": USER_AGENT, "Accept": _ACCEPT},
        )

    async def aclose(self) -> None:
        """Close the HTTP client."""
        await self._client.aclose()

    async def check(self, url: str) -> str:
        parsed = self._parse(url)
        await self._public_address(parsed)
        return str(parsed)

    async def fetch(self, url: str) -> FetchedResource:
        try:
            async with asyncio.timeout(self._timeout):
                return await self._fetch(url)
        except TimeoutError:
            raise FetchFailed(f"Timed out after {self._timeout:g} s fetching {url}") from None

    # ------------------------------------------------------------------ internals

    async def _fetch(self, url: str) -> FetchedResource:
        current = self._parse(url)
        for _ in range(self._max_redirects + 1):
            response = await self._send(current)
            try:
                if response.is_redirect:
                    location = response.headers.get("location")
                    if not location:
                        raise FetchFailed(f"{current} redirected without a location")
                    current = self._parse(str(current.join(location)))
                    continue
                if response.status_code in _GONE:
                    raise NotFound(f"Page not found (HTTP {response.status_code}): {current}")
                if response.status_code >= 400:
                    raise FetchFailed(f"{current} answered HTTP {response.status_code}")
                content = await self._read_limited(response, current)
                return FetchedResource(
                    url=url,
                    final_url=str(current),
                    content=content,
                    content_type=response.headers.get("content-type"),
                )
            finally:
                await response.aclose()
        raise FetchFailed(f"Too many redirects (more than {self._max_redirects}) for {url}")

    async def _send(self, url: httpx.URL) -> httpx.Response:
        address = await self._public_address(url)
        host = url.raw_host.decode("ascii")
        extensions = {"sni_hostname": host} if url.scheme == "https" else {}
        request = self._client.build_request(
            "GET",
            url.copy_with(host=str(address)),
            headers={"Host": url.netloc.decode("ascii")},
            extensions=extensions,
        )
        try:
            return await self._client.send(request, stream=True)
        except httpx.HTTPError as exc:
            raise FetchFailed(f"Could not fetch {url}: {type(exc).__name__}") from exc

    def _parse(self, url: str) -> httpx.URL:
        try:
            parsed = httpx.URL(url.strip())
        except (httpx.InvalidURL, TypeError) as exc:
            raise ValidationFailed(f"Not a valid URL: {url}") from exc
        if parsed.scheme not in ("http", "https"):
            raise ValidationFailed("Only http and https URLs can be ingested")
        if not parsed.raw_host:
            raise ValidationFailed(f"URL has no host: {url}")
        if parsed.userinfo:
            raise ValidationFailed("URLs with a user name or password are not allowed")
        return parsed.copy_with(fragment=None)

    async def _public_address(self, url: httpx.URL) -> IPAddress:
        """Resolve the URL's host; refuse it unless every address is allowed."""
        host = url.raw_host.decode("ascii")
        try:
            addresses = [ipaddress.ip_address(host)]
        except ValueError:
            resolved = await self._resolve(host, url.port or (443 if url.scheme == "https" else 80))
            addresses = [ipaddress.ip_address(a.split("%", 1)[0]) for a in resolved]
        if not addresses:
            raise FetchFailed(f"Could not resolve host {host}")
        if not self._allow_private and not all(is_public_address(a) for a in addresses):
            raise ValidationFailed(
                f"{host} points to a private or local network address, which is not allowed"
            )
        return addresses[0]

    async def _read_limited(self, response: httpx.Response, url: httpx.URL) -> bytes:
        too_large = PayloadTooLarge(f"{url} is larger than the limit of {self._max_bytes:,} bytes")
        declared = response.headers.get("content-length", "")
        if declared.isdigit() and int(declared) > self._max_bytes:
            raise too_large
        body = bytearray()
        try:
            async for piece in response.aiter_bytes():
                body.extend(piece)
                if len(body) > self._max_bytes:
                    raise too_large
        except httpx.HTTPError as exc:
            raise FetchFailed(f"Download of {url} broke off: {type(exc).__name__}") from exc
        return bytes(body)
