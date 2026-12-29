"""Sends each request to the right portal, or a search to all of them."""
from __future__ import annotations

import asyncio
from dataclasses import replace
from typing import Any, Awaitable, Callable

from . import portals as portals_module
from .catalog import DEMOTED, OUTSIDE_SOURCES, QueryError
from .client import PortalError
from .engine import Engine
from .portals import ConfigError, Portal, portal_id
from .store import PortalStore
from .text import LANGUAGE

ALL = "all"
ALL_TIMEOUT = 15.0  # a slow portal is left out of a search of all of them
EACH_AT_LEAST = 3   # results from each portal in such a search
NO_PORTALS = {"error": "No portals are set up yet",
              "hint": "Tell the user to add one: on the Portals page of the explorer (ckan_browse_datasets), in apps that "
                      "can show it, or by its address in this server's settings. You can't add it for them."}


class Hub:
    def __init__(self, store: PortalStore, make: Callable[[Portal], Engine] = Engine,
                 check: Callable[..., Portal] = portals_module.check):
        self.store = store
        self._make, self._check = make, check
        self._engines: dict[str, Engine] = {}

    @classmethod
    def of(cls, *engines: Engine) -> Hub:
        """Engines that already exist, with a list that is not saved."""
        hub = cls(PortalStore([e.portal for e in engines], None))
        hub._engines = {e.portal.id: e for e in engines}
        return hub

    # ---------------------------------------------------------------- choosing
    def engine(self, pid: str) -> Engine:
        portal = self.store.all()[pid]
        known = self._engines.get(pid)
        if known is None or known.portal.api_url != portal.api_url:
            known = self._engines[pid] = self._make(portal)
        elif known.portal.name != portal.name:  # renamed, here or in another copy of the server
            known.portal = replace(known.portal, name=portal.name)
        return known

    def listed(self) -> list[dict[str, Any]]:
        return [{"id": i, "name": p.name} for i, p in self.store.all().items()]

    def pick(self, portal: str | None, link: str = "") -> Engine:
        """The portal asked for, by id, name or address, or the one a link leads to. It must be on the user's list."""
        listed = self.store.all()
        if not listed:
            raise QueryError(NO_PORTALS)
        if portal and (want := portal.strip()):
            if want.lower() in listed:
                return self.engine(want.lower())
            if len(named := [i for i, p in listed.items() if p.name.casefold() == want.casefold()]) == 1:
                return self.engine(named[0])
            try:
                if (pid := portal_id(want)) in listed:
                    return self.engine(pid)
            except ConfigError:
                pass
            raise QueryError({"error": "Several portals have that name: use the id" if named else
                              "That portal is not on the user's list", "portal": want, "portals": self.listed(),
                              "hint": "Only the user can add a portal, on the Portals page of the explorer or in the "
                                      "settings."})
        if len(listed) == 1:
            return self.engine(next(iter(listed)))
        if link.strip().startswith("http"):
            here = link.split("://", 1)[1].lower()
            homes = [(home.split("://", 1)[1].lower(), i) for i, p in listed.items() for home in (p.url, p.site_url)]
            if fits := [(len(h), i) for h, i in homes if here == h or here.startswith(f"{h}/")]:
                return self.engine(max(fits)[1])
        raise QueryError({"error": "Say which portal", "portals": self.listed(),
                          "hint": "Repeat the call with `portal`: the portal_id that came with the dataset."})

    async def run(self, engine: Engine, ask: Callable[[Engine], Awaitable[dict]]) -> dict:
        token = LANGUAGE.set(engine.portal.language)
        try:
            return {"portal": engine.portal.name, "portal_id": engine.portal.id, **await ask(engine)}
        finally:
            LANGUAGE.reset(token)

    async def on(self, portal: str | None, ask: Callable[[Engine], Awaitable[dict]], link: str = "") -> dict:
        return await self.run(self.pick(portal, link), ask)

    # ---------------------------------------------------------------- search
    def _is_all(self, portal: str | None) -> bool:
        listed = self.store.all()
        return len(listed) > 1 and (portal or ALL).strip().lower() == ALL

    async def search(self, portal: str | None, query: str, group: str | None, organization: str | None,
                     res_format: str | None, limit: int, offset: int) -> dict:
        if self._is_all(portal):
            return await self._everywhere(query, group, organization, res_format, limit, offset)
        one = None if (portal or "").strip().lower() == ALL else portal
        return await self.on(one, lambda e: e.search(query, group=group, organization=organization,
                                                     res_format=res_format, limit=limit, offset=offset))

    async def _everywhere(self, query: str, group: str | None, organization: str | None, res_format: str | None,
                          limit: int, offset: int, facets: bool = False) -> dict:
        if organization or (group and group.strip().lower() != ALL):
            raise QueryError({"error": "Topics and publishers belong to one portal: say which", "portals": self.listed()})
        engines = [self.engine(i) for i in self.store.all()]
        each = max(EACH_AT_LEAST, -(-limit // len(engines)))

        async def ask(e: Engine) -> dict:
            work = (lambda x: x.browse(query, "all", None, res_format, offset, limit=each)) if facets else (
                lambda x: x.search(query, group="all", res_format=res_format, limit=each, offset=offset))
            return await asyncio.wait_for(self.run(e, work), ALL_TIMEOUT)
        got = await asyncio.gather(*(ask(e) for e in engines), return_exceptions=True)
        for r in got:
            if isinstance(r, BaseException) and not isinstance(r, (PortalError, QueryError, TimeoutError)):
                raise r
        fine = [r for r in got if isinstance(r, dict)]
        # Portals rank their own results and the ranks can't be compared, so take each one's best in turn.
        datasets = [{"portal": r["portal"], "portal_id": r["portal_id"], **r["datasets"][k]}
                    for k in range(each) for r in fine if k < len(r["datasets"])]
        datasets.sort(key=lambda d: d["freshness"]["status"] in DEMOTED)
        largest = max((r["total"] for r in fine), default=0)
        out: dict[str, Any] = {
            "portal": "All portals", "portal_id": ALL, "total": sum(r["total"] for r in fine), "offset": offset,
            "returned": len(datasets), "datasets": datasets,
            "portals": [{"id": r["portal_id"], "name": r["portal"], "total": r["total"]} for r in fine],
            "page_size": each, "pages": -(-largest // each)}
        if offset + each < largest:
            out["next_offset"] = offset + each  # skips as many of each portal's results
        if failed := [{"id": e.portal.id, "name": e.portal.name} for e, r in zip(engines, got) if not isinstance(r, dict)]:
            out["not_searched"] = failed
            out["hint"] = "The portals in `not_searched` did not answer: say so, and don't take it as nothing found."
        if not datasets:
            out.setdefault("hint", "No match on any portal. Try fewer or broader keywords.")
            out["outside_sources"] = OUTSIDE_SOURCES
        if facets:
            formats: dict[str, dict] = {}
            for f in (f for r in fine for f in r["formats"]):
                seen = formats.setdefault(f["title"].upper(), {**f, "count": 0})
                seen["count"] += f["count"]
            out |= {"view": "results", "query": query.strip(), "publishers": [],
                    "formats": sorted(formats.values(), key=lambda f: -f["count"])[:50]}
        return out

    async def browse(self, portal: str | None, query: str, group: str | None, organization: str | None,
                     res_format: str | None, offset: int) -> dict:
        """The explorer's pages, always with the list of portals for its picker."""
        listed = self.store.all()
        if not listed:
            return {"view": "portals", **self.state()}
        everywhere = len(listed) > 1 and (portal or "").strip().lower() == ALL
        if not (portal or "").strip() and len(listed) > 1:
            # A search without a portal goes everywhere; without a search, the explorer opens on the default portal.
            everywhere = bool(query.strip()) and not (organization or group)
        if everywhere and (query.strip() or res_format):
            out = await self._everywhere(query, group, organization, res_format, 10, offset, facets=True)
        elif everywhere:
            out = {"view": "topics", "portal": "All portals", "portal_id": ALL, "topics_are": "portal", "popular": [],
                   "total": sum(p.datasets or 0 for p in listed.values()),
                   "topics": [{"id": i, "title": p.name, "count": p.datasets or 0} for i, p in listed.items()]}
        else:
            one = None if (portal or "").strip().lower() == ALL else (portal or "").strip() or self.store.default
            out = await self.on(one, lambda e: e.browse(query, group=group, organization=organization,
                                                        res_format=res_format, offset=offset))
        return out | self.state()

    # ---------------------------------------------------------------- the list, for the explorer's Portals page
    def state(self) -> dict[str, Any]:
        default = self.store.default
        return {"my_portals": [{"id": i, "name": p.name, "url": p.site_url, "address": p.url, "datasets": p.datasets,
                                **({"own_name": own} if (own := self.store.own_name(i)) else {}),
                                **({"default": True} if i == default else {})}
                               for i, p in self.store.all().items()]}

    async def manage(self, action: str, address: str, name: str = "") -> dict[str, Any]:
        try:
            if action == "check" or action == "add":
                only = self.store.is_only_configured(portal_id(address))
                found = await asyncio.to_thread(self._check, address, only=only)
                if action == "add":
                    self.store.add(found)
                    self._engines.pop(found.id, None)
                    found = self.store.all()[found.id]  # one that comes back keeps the name the user gave it
                return {"found": {"id": found.id, "name": found.name, "url": found.site_url, "datasets": found.datasets,
                                  "listed": found.id in self.store.all()}, **self.state()}
            if action == "remove":
                self.store.remove(address)
                self._engines.pop(address, None)
            elif action == "rename":
                self.store.rename(address, name)
            else:
                self.store.set_default(address)
        except ConfigError as e:
            return {"problem": str(e), **self.state()}
        return self.state()
