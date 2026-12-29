"""Thin async client for the CKAN Action API."""
from __future__ import annotations

import asyncio
import json
import re
from typing import Any

import httpx

from . import __version__
from .cache import Cache
from .guard import BadEncoding, BlockedAddress, guarded_client, read_limited

USER_AGENT = f"opendataiq/{__version__}"
CACHE_BYTES = 10_000_000  # of response text; takes several times that once parsed
MAX_RESPONSE = 50_000_000  # of one answer once unpacked; the largest pages of rows are a few million
MAX_QUERY = 3000          # longer requests go by POST: some web servers refuse long addresses
RETRY_WAITS = (1.0, 3.0)   # seconds before asking a busy portal again
MAX_WAIT = 10.0            # the longest wait a portal can ask for; past this, say it is busy instead
BUSY = {429, 502, 503}
DROPPED = (httpx.ConnectError, httpx.ReadError, httpx.RemoteProtocolError)  # not timeouts: those waited long enough
LISTS = {"fields": ",", "sort": ", "}  # sent as text joined by these, which column names with commas would break


class PortalError(Exception):
    """The API refused a request or could not be reached."""

    def __init__(self, message: str, status: int | None = None, detail: Any = None):
        super().__init__(message)
        self.message = message
        self.status = status
        self.detail = detail


class PrivateAddress(PortalError):
    """A file's link leads to this computer or its private network."""


def _problem(what: str, e: Exception) -> PortalError:
    if isinstance(e, BlockedAddress):
        return PrivateAddress(str(e))
    if isinstance(e, BadEncoding):
        return PortalError(str(e))
    return PortalError(f"{what}: {e.__class__.__name__}: {e}")


def _wait(asked: str | None, default: float) -> float | None:
    """Seconds to wait before trying again, or None if the portal asks for too long a wait."""
    seconds = float(asked) if asked and re.fullmatch(r"[0-9]{1,6}", asked) else 0.0
    return None if seconds > MAX_WAIT else max(seconds, default)


FAILURES = (httpx.HTTPError, httpx.InvalidURL, BadEncoding)


class CkanClient:
    """Read-only CKAN client with a small in-memory TTL cache for metadata calls."""

    CACHEABLE = {"package_search", "package_show", "resource_show", "group_list", "organization_list"}

    def __init__(self, base_url: str, http: httpx.AsyncClient | None = None,
                 timeout: float = 30.0, cache_ttl: float = 600.0, site_url: str = ""):
        self.base_url = base_url.rstrip("/")
        # The user chose the portal's own addresses, so those may be on a private network; links to files may not.
        self._http = http or guarded_client([u for u in (self.base_url, site_url) if u], timeout,
                                            {"User-Agent": USER_AGENT})
        self._cache = Cache(cache_ttl, CACHE_BYTES)

    async def aclose(self) -> None:
        await self._http.aclose()

    @staticmethod
    def _encode(params: dict[str, Any]) -> dict[str, str]:
        out: dict[str, str] = {}
        for k, v in params.items():
            if v is None:
                continue
            if isinstance(v, bool):
                out[k] = "true" if v else "false"
            elif k in LISTS and isinstance(v, list):
                out[k] = LISTS[k].join(v)
            elif isinstance(v, (dict, list)):
                out[k] = json.dumps(v, ensure_ascii=False)
            else:
                out[k] = str(v)
        return out

    async def _send(self, method: str, url: str, **kwargs: Any) -> tuple[httpx.Response, bytes, bool]:
        """Send a request, trying again if the portal is briefly busy or drops the connection.
        That is safe as every action used only reads."""
        for default in (*RETRY_WAITS, None):
            try:
                resp = await self._http.send(self._http.build_request(method, url, **kwargs), stream=True)
                try:
                    content, more = await read_limited(resp, MAX_RESPONSE)
                finally:
                    await resp.aclose()
            except DROPPED as e:
                if default is None or isinstance(e, BlockedAddress):
                    raise
                wait = default
            else:
                if resp.status_code not in BUSY or default is None:
                    break
                if (wait := _wait(resp.headers.get("retry-after"), default)) is None:
                    break
            await asyncio.sleep(wait)
        return resp, content, more

    async def action(self, name: str, **params: Any) -> Any:
        """Call a CKAN action and return its `result`, raising PortalError on failure."""
        query = self._encode(params)
        key = name + "?" + json.dumps(query, sort_keys=True)
        if name in self.CACHEABLE and (hit := self._cache.get(key)) is not None:
            return hit
        try:
            url = f"{self.base_url}/{name}"
            if len(httpx.QueryParams(query).__str__()) > MAX_QUERY or any(
                    "," in x for k in LISTS if isinstance(params.get(k), list) for x in params[k]):
                body = {k: v for k, v in params.items() if v is not None}
                resp, content, more = await self._send("POST", url, json=body)
            else:
                resp, content, more = await self._send("GET", url, params=query)
        except FAILURES as e:
            raise _problem("Could not reach the portal", e) from e
        if more:
            raise PortalError("The portal's answer is too large to read. Ask for fewer columns or rows",
                              status=resp.status_code)
        try:
            body = json.loads(content)
        except (ValueError, RecursionError):
            raise PortalError(f"The portal returned a non-JSON response (HTTP {resp.status_code})",
                               status=resp.status_code, detail=content[:300].decode("utf-8", "replace")) from None
        if not isinstance(body, dict):  # e.g. "Bad request - Action name not known"
            raise PortalError(str(body)[:300], status=resp.status_code)
        if not body.get("success"):
            err = body.get("error") or {}
            msg = err.get("message") if isinstance(err, dict) else str(err)
            if not msg and isinstance(err, dict):
                msg = "; ".join(f"{k}: {v}" for k, v in err.items() if k != "__type")
            raise PortalError(msg or f"{name} failed", status=resp.status_code, detail=err)
        result = body["result"]
        if name in self.CACHEABLE:
            self._cache.put(key, result, len(content))
        return result

    async def fetch_part(self, url: str, start: int, length: int = 0, *, limit: int) -> tuple[int, bytes, int | None]:
        """Part of a file: `length` bytes from `start`, or the last -start bytes when negative. Returns where the data
        starts, the data and the file's size. A site that can't send parts sends the whole file from 0; the size is
        None if that is over `limit`, and reading stops there."""
        span = f"bytes={start}" if start < 0 else f"bytes={start}-{start + length - 1}"
        try:
            async with self._http.stream("GET", url, headers={"Range": span, "Accept-Encoding": "identity"}) as resp:
                if resp.status_code >= 400:
                    raise PortalError(f"Download failed with HTTP {resp.status_code}", status=resp.status_code)
                m = re.match(r"bytes (\d+)-\d+/(\d+)", resp.headers.get("content-range", ""))
                partial = resp.status_code == 206 and m is not None
                data, more = await read_limited(resp, limit)
        except FAILURES as e:
            raise _problem("Download failed", e) from e
        if more:
            return 0, b"", None
        return (int(m[1]), data, int(m[2])) if partial else (0, data, len(data))

    async def fetch_head(self, url: str, max_bytes: int) -> tuple[bytes, bool]:
        """Download at most max_bytes of a file. Returns (data, truncated)."""
        try:
            async with self._http.stream("GET", url) as resp:
                if resp.status_code >= 400:
                    raise PortalError(f"Download failed with HTTP {resp.status_code}", status=resp.status_code)
                return await read_limited(resp, max_bytes)
        except FAILURES as e:
            raise _problem("Download failed", e) from e
