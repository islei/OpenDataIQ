"""One CKAN portal: its address, its settings, and whether it answers."""
from __future__ import annotations

import json
import logging
import os
import re
from dataclasses import dataclass, replace
from typing import Any
from urllib.parse import urlsplit

import httpx

from .guard import ACCEPT, BadEncoding, read_limited_sync

log = logging.getLogger("opendataiq")

# Where a portal's own address ends in a link to one of its pages or to its API.
_PAGES = re.compile(r"/(?:api(?:/\d+)?(?:/action)?|dataset|group|organization)(?:/.*)?$")
MAX_NAME = 80
_KEYED = re.compile(r"((?:https?://)?(?:localhost|[\w-]+(?:\.[\w-]+)+)(?::\d+)?(?:/[\w./-]*)?)\s*=\s*([^=\s].*)$")  # address=value
_NO_NAME = {"", "ckan"}  # titles of portals that never set one
MAX_ANSWER = 5_000_000   # bytes; the questions asked here have short answers
START_TIMEOUT = 5.0      # clients wait for the server to start, so a slow portal must not hold it up


class ConfigError(ValueError):
    """An address or setting that can't be used."""


@dataclass(frozen=True)
class Portal:
    name: str
    api_url: str
    site_url: str
    datasets: int | None = None
    group: str = ""
    language: str = "en"
    date_order: str = "dmy"

    @property
    def id(self) -> str:
        """Its address without https://, e.g. 'open.canada.ca/data'."""
        return portal_id(self.api_url)

    @property
    def url(self) -> str:
        return self.api_url.removesuffix("/api/3/action")

    def dataset_url(self, name: str) -> str:
        return f"{self.site_url}/dataset/{name}"


def portal_id(url: str) -> str:
    return _base(url).split("://", 1)[1].lower()


def clean_name(name: object) -> str:
    """A name reaches Claude's instructions, so it is kept to one short line."""
    return " ".join("".join(c if c.isprintable() else " " for c in str(name or "")).split())[:MAX_NAME].strip()


def setting(name: str) -> str:
    """An environment variable. Claude Desktop passes on '${user_config.x}' for options left empty."""
    value = os.environ.get(name, "").strip()
    return "" if value.startswith("${") else value


def _own(name: str, pid: str, plain: bool) -> str:
    """One portal's part of a setting. 'data.a.org=x, data.b.org=y' gives each portal its own value; a value without an
    address counts only if `plain`, so that one portal's name or group is never given to another."""
    raw = setting(name)
    keyed = False
    for part in re.split(r"[,\n]", raw):
        if m := _KEYED.match(part.strip()):
            keyed = True
            if portal_id(m[1]) == pid:
                return m[2].strip()
    return raw if plain and not keyed else ""


def _is_local(host: str | None) -> bool:
    return host in ("localhost", "127.0.0.1", "::1")


def _base(url: str) -> str:
    """'data.example.org/dataset/trees?x=1' -> 'https://data.example.org'."""
    url = url.strip()
    if "://" not in url:
        url = f"{'http' if _is_local(re.split('[:/]', url)[0].lower()) else 'https'}://{url}"
    try:
        parts = urlsplit(url)
        parts.port  # raises if it is not a number
    except ValueError:
        raise ConfigError(f"Not a web address: {url}") from None
    if parts.scheme not in ("http", "https") or not parts.hostname or re.search(r"\s", url):
        raise ConfigError(f"Not a web address: {url}")
    if "@" in parts.netloc:
        raise ConfigError("Leave the user name and password out of the address")
    return f"{parts.scheme}://{parts.netloc.lower()}{_PAGES.sub('', parts.path.rstrip('/')).rstrip('/')}"


def split_addresses(text: str) -> list[str]:
    return [a for a in re.split(r"[,;\s]+", text) if a]


def get_portal(url: str, only: bool = True, name: str = "", datasets: int | None = None) -> Portal:
    """The portal at `url` with its settings. `only`: it is the one portal in the settings, so values given there
    without an address are its own."""
    base = _base(url)
    pid = portal_id(base)
    site = _base(_own("CKAN_SITE_URL", pid, only) or base)
    order = (_own("CKAN_DATE_ORDER", pid, True) or "dmy").lower()
    if order not in ("dmy", "mdy"):
        raise ConfigError("CKAN_DATE_ORDER is dmy (day first) or mdy (month first)")
    return Portal(_own("CKAN_PORTAL_NAME", pid, only) or name or urlsplit(site).netloc, f"{base}/api/3/action", site,
                  datasets, _own("CKAN_GROUP", pid, only), (_own("CKAN_LANGUAGE", pid, True) or "en").lower(), order)


def _json(http: httpx.Client, url: str, **kwargs) -> tuple[Any, int]:
    """A page's JSON, or None if it isn't any, and its status."""
    with http.stream("GET", url, **kwargs) as resp:
        try:
            data, more = read_limited_sync(resp, MAX_ANSWER)
            return None if more else json.loads(data), resp.status_code
        except (BadEncoding, ValueError, RecursionError):
            return None, resp.status_code


def _ask(portal: Portal, http: httpx.Client | None, only: bool) -> tuple[Portal, str]:
    """The portal with the name it gives itself and its number of datasets, and what went wrong if it has none."""
    from .client import USER_AGENT
    http = http or httpx.Client(timeout=START_TIMEOUT, follow_redirects=True, headers={"User-Agent": USER_AGENT,
                                                                                             "Accept-Encoding": ACCEPT})
    with http:
        try:
            answer, status = _json(http, f"{portal.api_url}/package_search", params={"rows": "0"})
            count = answer["result"]["count"]
            if not isinstance(count, int):
                raise ValueError
        except httpx.HTTPError as e:
            return portal, f"it could not be reached ({e.__class__.__name__})"
        except (ValueError, KeyError, TypeError):
            return portal, f"it did not answer like a CKAN portal (HTTP {status})"
        portal = replace(portal, datasets=count)
        if not _own("CKAN_PORTAL_NAME", portal.id, only):
            try:
                title = _json(http, f"{portal.api_url}/status_show")[0]["result"]["site_title"]
            except (httpx.HTTPError, ValueError, KeyError, TypeError):
                title = ""
            title = clean_name(title)
            if title.lower() not in _NO_NAME:
                portal = replace(portal, name=title)
    return portal, ""


def look_up(portal: Portal, http: httpx.Client | None = None, only: bool = True) -> Portal:
    """As much as the portal says about itself; it may be down just now."""
    portal, problem = _ask(portal, http, only)
    if problem:
        log.info("%s: %s", portal.id, problem)
    return portal


def check(url: str, http: httpx.Client | None = None, only: bool = False) -> Portal:
    """The portal at an address the user gives, or a ConfigError saying why it can't be used."""
    portal, problem = _ask(get_portal(url, only), http, only)
    if problem:
        raise ConfigError(f"No CKAN portal was found at {portal.url}: {problem}. If the site is under a path, include "
                          "it, e.g. https://open.canada.ca/data")
    return portal
