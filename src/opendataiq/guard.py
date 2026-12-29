"""Limits on what a portal can make this program do. Anyone who can publish on a portal chooses the links of its files,
so a link must not lead into the user's own network, and an answer must not unpack to more than memory holds."""
from __future__ import annotations

import socket
import time
import zlib
from collections.abc import Iterable
from ipaddress import IPv6Address, IPv6Network, ip_address

import anyio
import httpcore
import httpx
from httpx._utils import get_environment_proxies

ACCEPT = "gzip, deflate"   # what Unpacker reads
FIRST_TRIES = 3.0          # seconds for an address when there are others to try
_NAT64 = IPv6Network("64:ff9b::/96")


class BlockedAddress(httpx.RequestError):
    """A link that leads to this computer or its private network."""


class BadEncoding(ValueError):
    """Compressed data that is damaged, or packed in a way that is not read."""


def is_public(address: str) -> bool:
    ip = ip_address(address)
    if isinstance(ip, IPv6Address):  # an IPv4 address can be written inside an IPv6 one
        inner = (ip.ipv4_mapped or ip.sixtofour or (ip.teredo[1] if ip.teredo else None)
                 or (ip_address(int(ip) & 0xFFFFFFFF) if ip in _NAT64 else None))
        if inner is not None:
            return is_public(str(inner))
    return ip.is_global and not ip.is_multicast


def _origins(urls: Iterable[str]) -> set[tuple[str, int]]:
    """Host and port of the addresses the user gave, which may be on a private network."""
    out = set()
    for u in map(httpx.URL, urls):
        host, port = u.raw_host.decode("ascii"), u.port or (443 if u.scheme == "https" else 80)
        out.add((host, port))
        if port == 80:  # many sites redirect to https
            out.add((host, 443))
    return out


async def _addresses(host: str, port: int, trusted: set[tuple[str, int]]) -> list[str]:
    """Where a host is, without private addresses unless the user gave this host and port."""
    found = list(dict.fromkeys(str(a[4][0]) for a in await anyio.getaddrinfo(host, port, type=socket.SOCK_STREAM)))
    allowed = found if (host, port) in trusted else [a for a in found if is_public(a)]
    if found and not allowed:
        raise BlockedAddress("The link leads to this computer or a private network, so it was not opened")
    return allowed


class _Backend(httpcore.AsyncNetworkBackend):
    """Connects to the very address that was checked, so a name can't lead elsewhere a moment later. Every connection
    comes through here, also those for redirects."""

    def __init__(self, trusted: set[tuple[str, int]]):
        self._trusted = trusted
        self._net = httpcore.AnyIOBackend()

    async def connect_tcp(self, host, port, timeout=None, local_address=None, socket_options=None):
        started = time.monotonic()
        try:
            with anyio.fail_after(timeout):
                addresses = await _addresses(host, port, self._trusted)
        except TimeoutError as e:
            raise httpcore.ConnectTimeout("looking up the site took too long") from e
        except (OSError, UnicodeError) as e:
            raise httpcore.ConnectError(str(e)) from e
        problem: Exception = httpcore.ConnectError("the site has no address")
        for i, address in enumerate(addresses):
            left = None if timeout is None else timeout - (time.monotonic() - started)
            if left is not None and left <= 0:
                break
            if i < len(addresses) - 1:
                left = FIRST_TRIES if left is None else min(left, FIRST_TRIES)
            try:
                return await self._net.connect_tcp(address, port, timeout=left, local_address=local_address,
                                                   socket_options=socket_options)
            except (httpcore.ConnectError, httpcore.ConnectTimeout) as e:
                problem = e
        raise problem

    async def connect_unix_socket(self, path, timeout=None, socket_options=None):
        raise httpcore.ConnectError("not a web address")

    async def sleep(self, seconds: float) -> None:
        await self._net.sleep(seconds)


class _Direct(httpx.AsyncHTTPTransport):
    def __init__(self, trusted: set[tuple[str, int]]):
        super().__init__()
        # httpx has no option for the backend, so its connection pool is replaced by one that has it.
        self._pool = httpcore.AsyncConnectionPool(
            ssl_context=httpx.create_ssl_context(), max_connections=100, max_keepalive_connections=20,
            keepalive_expiry=5.0, network_backend=_Backend(trusted))


class _Proxied(httpx.AsyncHTTPTransport):
    """Through the user's proxy, which looks names up itself: they can be checked here, but not pinned."""

    def __init__(self, proxy: str, trusted: set[tuple[str, int]]):
        super().__init__(proxy=proxy)
        self._trusted = trusted

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        url = request.url
        try:
            await _addresses(url.raw_host.decode("ascii"), url.port or (443 if url.scheme == "https" else 80), self._trusted)
        except (OSError, UnicodeError):
            pass  # behind some proxies only the proxy can look names up
        return await super().handle_async_request(request)


def guarded_client(trusted: Iterable[str], timeout: float, headers: dict[str, str]) -> httpx.AsyncClient:
    """A client that reaches public addresses, and private ones only at the host and port of `trusted` URLs."""
    origins = _origins(trusted)
    # httpx leaves the proxies of the environment out when it is given a transport.
    proxies = {k: _Proxied(p, origins) if p else None for k, p in get_environment_proxies().items()}
    return httpx.AsyncClient(timeout=timeout, follow_redirects=True, transport=_Direct(origins), mounts=proxies,
                             headers={**headers, "Accept-Encoding": ACCEPT})


class Unpacker:
    """Collects a response up to `limit` bytes. httpx unpacks whole chunks, which can grow a thousandfold or more."""

    def __init__(self, encoding: str, limit: int):
        self._limit = limit
        self.data = bytearray()
        self.more = False  # whether there was more than the limit
        encoding = encoding.strip().lower()
        if encoding not in ("", "identity", "gzip", "x-gzip", "deflate"):
            raise BadEncoding("The answer is compressed in a way that can't be read")
        self._start = b"" if encoding == "deflate" else None  # held until its form is known
        self._z = zlib.decompressobj(zlib.MAX_WBITS | 16) if "gzip" in encoding else None

    def feed(self, chunk: bytes) -> bool:
        """Adds a chunk; False once there is no need for another."""
        room = self._limit + 1 - len(self.data)
        if self._start is not None:
            chunk = self._start + chunk
            if len(chunk) < 2:
                self._start = chunk
                return True
            # Some servers leave out the header of two bytes that "deflate" should have.
            header = chunk[0] & 15 == 8 and int.from_bytes(chunk[:2], "big") % 31 == 0
            self._z, self._start = zlib.decompressobj(zlib.MAX_WBITS if header else -zlib.MAX_WBITS), None
        if self._z is not None and chunk:
            try:
                chunk = self._z.decompress(chunk, room)
            except zlib.error as e:
                raise BadEncoding("The answer is damaged") from e
        self.data += chunk[:room]
        if len(self.data) > self._limit:
            del self.data[self._limit:]
            self.more = True
        return not self.more


async def read_limited(resp: httpx.Response, limit: int) -> tuple[bytes, bool]:
    """The first `limit` bytes of a streamed response, unpacked, and whether there were more."""
    if resp.is_stream_consumed:  # already in memory
        data = await resp.aread()
        return data[:limit], len(data) > limit
    out = Unpacker(resp.headers.get("content-encoding", ""), limit)
    async for chunk in resp.aiter_raw():
        if not out.feed(chunk):
            break
    return bytes(out.data), out.more


def read_limited_sync(resp: httpx.Response, limit: int) -> tuple[bytes, bool]:
    if resp.is_stream_consumed:
        data = resp.read()
        return data[:limit], len(data) > limit
    out = Unpacker(resp.headers.get("content-encoding", ""), limit)
    for chunk in resp.iter_raw():
        if not out.feed(chunk):
            break
    return bytes(out.data), out.more
