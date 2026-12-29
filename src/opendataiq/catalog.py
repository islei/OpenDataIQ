"""Catalogue side of the engine: dataset search, dataset details and source citations."""
from __future__ import annotations

import re
from datetime import date
from typing import Any

from .client import CkanClient, PortalError
from .mapfiles import STEPS, access
from .metadata import period, with_periods
from .portals import Portal
from .quality import file_replaced, freshness, is_historical, latest_resource_ids, outgrown
from .text import clean_text, resource_format, resource_name

MAX_RESOURCES = 100
DEMOTED = {"stale", "old"}
# Sent with every answer that leaves a gap. Otherwise a model may fill it from a web search, and the user, who asked
# about a dataset on the portal, takes the figures as the portal's.
OUTSIDE_SOURCES = ("Tell the user plainly what could not be read from the portal, and give the dataset url. Do not fill the "
                   "gap from a web search, another tool or memory unless the user agrees: offer it and wait. If they "
                   "agree, say before the figures that they are not from this dataset, name and link their "
                   "real source, and never cite the portal for them.")
MAX_TAGS = 8  # shortcuts on the explorer's first page
FACETS = 50
# Formats as CKAN writes them. Its format filter is case-sensitive, and portals differ.
FORMATS = {f.upper(): f for f in ("GeoJSON", "Geopackage", "GeoTIFF", "TopoJSON", "Shapefile", "Esri REST",
                                  "ArcGIS GeoServices REST API", "Parquet")}
# A search on one field, as the explorer sends for a tag. Any other colon would be read as one.
_FIELD_QUERY = re.compile(r'^(tags|title|name|author):"[^"]+"$')
UUID = r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"


def resource_id_from(text: str) -> str:
    """A resource id from an id or a link."""
    t = text.strip()
    if m := re.search(rf"(?:/resource/|/datastore/dump/|resource_id=|[?&]id=)({UUID})", t):
        return m.group(1).lower()
    if m := re.fullmatch(rf"\s*({UUID})\s*", t):
        return m.group(1).lower()
    return t


class QueryError(Exception):
    """A request the server can explain back to the model (bad id, unknown column, ...)."""

    def __init__(self, detail: dict[str, Any]):
        super().__init__(detail.get("error", "query error"))
        self.detail = detail


def _quoted(text: str) -> str:
    return '"' + text.strip().replace("\\", "").replace('"', "") + '"'


def _formats(fmt: str) -> str:
    fmt = fmt.strip()
    names = dict.fromkeys([fmt, fmt.upper(), fmt.lower(), fmt.capitalize(), FORMATS.get(fmt.upper(), fmt)])
    return "(" + " OR ".join(map(_quoted, names)) + ")"


def _with_periods(package: dict) -> dict:
    return {**package, "resources": [with_periods(r) for r in package.get("resources") or []]}


def _date(value: str | None) -> str | None:
    return (value or "")[:10] or None


class Catalog:
    def __init__(self, portal: Portal, client: CkanClient | None = None,
                 group: str | None = None, today: date | None = None):
        self.portal = portal
        self.client = client or CkanClient(portal.api_url, site_url=portal.site_url)
        self.group = (portal.group if group is None else group).strip()
        self._today = today

    @property
    def today(self) -> date:
        return self._today or date.today()

    # ---------------------------------------------------------------- search
    async def search(self, query: str = "", group: str | None = None, organization: str | None = None,
                     res_format: str | None = None, limit: int = 10, offset: int = 0) -> dict:
        return (await self._search(query, group, organization, res_format, limit, offset))[0]

    async def browse(self, query: str = "", group: str | None = None, organization: str | None = None,
                     res_format: str | None = None, offset: int = 0, limit: int = 10) -> dict:
        """What the in-chat explorer shows: the topics with their sizes, or one page of matching datasets with the
        publishers and formats they can be narrowed to."""
        everything = (self.group if group is None else group.strip()).lower() in ("", "all")
        if everything and not (query.strip() or organization or res_format):
            result = await self.client.action("package_search", rows=0,
                                              **{"facet.field": ["groups", "organization", "tags"], "facet.limit": FACETS})
            tags = [{**t, "id": f"tags:{_quoted(t['id'])}"} for t in self._facet(result, "tags")]
            # Not every portal sorts its datasets into groups, and some have a single publisher.
            kind, topics = "group", self._facet(result, "groups")
            if not topics:
                kind, topics = "organization", self._facet(result, "organization")
            if len(topics) < 2 and len(tags) > len(topics):
                kind, topics = "tag", tags
            return {"view": "topics", "portal": self.portal.name, "total": result.get("count", 0), "topics_are": kind,
                    "topics": topics,
                    "popular": [{"title": t["title"], "query": t["id"]} for t in tags[:MAX_TAGS]] if kind != "tag" else []}
        out, result = await self._search(query, group, organization, res_format, limit, offset,
                                         **{"facet.field": ["organization", "res_format", "groups"],
                                            "facet.limit": FACETS})
        out = {"view": "results", "portal": self.portal.name, "query": query.strip(), **out,
               "publishers": self._facet(result, "organization"), "formats": self._facet(result, "res_format")}
        if out.get("group"):
            out["group_title"] = next((g["title"] for g in self._facet(result, "groups") if g["id"] == out["group"]),
                                      out["group"])
        return out

    @staticmethod
    def _facet(result: dict, field: str) -> list[dict]:
        facet = (result.get("search_facets") or {}).get(field)
        items = (facet.get("items") if isinstance(facet, dict) else None) or []
        return [{"id": i["name"], "title": clean_text(i.get("display_name")) or i["name"], "count": i["count"]}
                for i in sorted(items, key=lambda i: (-i["count"], i["name"]))]

    async def _search(self, query: str, group: str | None, organization: str | None, res_format: str | None,
                      limit: int, offset: int, **extra: Any) -> tuple[dict, dict]:
        """The answer for one page of matches, and the portal's own response."""
        group = self.group if group is None else group.strip()
        if group.lower() == "all":
            group = ""
        fq = []
        if group:
            fq.append(f"+groups:{_quoted(group)}")
        if organization:
            fq.append(f"+organization:{_quoted(organization)}")
        if res_format:
            fq.append(f"+res_format:{_formats(res_format)}")
        query = query.strip()
        if not _FIELD_QUERY.match(query):
            query = query.replace(":", " ")
        limit = max(1, min(limit, 50))
        offset = max(0, offset)
        result = await self.client.action(
            "package_search", q=query or None, fq=" ".join(fq) or None, rows=limit,
            start=offset, sort="score desc, metadata_modified desc, name asc",
            **extra)  # name settles ties, so pages neither repeat nor skip a dataset
        datasets = [self._summary(p) for p in map(_with_periods, result.get("results", []))]
        # Within the page, keep relevance order but move stale and very old datasets to the end.
        datasets.sort(key=lambda d: d["freshness"]["status"] in DEMOTED)
        total = result.get("count", 0)
        out: dict[str, Any] = {"portal": self.portal.name, "total": total, "offset": offset,
                               "returned": len(datasets), "datasets": datasets}
        if group:
            out["group"] = group
        if offset + len(datasets) < total:
            out["next_offset"] = offset + len(datasets)
        if not datasets:
            out["hint"] = ("No match. Try fewer or broader keywords"
                           + (", or group='all' to search the whole portal." if group else "."))
            out["outside_sources"] = OUTSIDE_SOURCES
        return out, result

    def _summary(self, p: dict) -> dict:
        res = p.get("resources") or []
        org = p.get("organization") or {}
        fresh = freshness(p, self.today)
        return {
            "name": p.get("name"),
            "title": clean_text(p.get("title")),
            "publisher": clean_text(org.get("title")),
            "publisher_id": org.get("name"),
            "summary": clean_text(p.get("notes"), 280),
            "freshness": {k: fresh[k] for k in ("status", "update_frequency", "data_to", "data_to_is") if fresh.get(k)},
            "formats": sorted({resource_format(r) for r in res if resource_format(r)}),
            "resources": len(res),
            "queryable_resources": sum(1 for r in res if r.get("datastore_active")),
        }

    # ---------------------------------------------------------------- dataset
    async def dataset(self, name: str) -> dict:
        p = await self._package(name)
        all_res = p.get("resources") or []
        latest = latest_resource_ids(all_res)
        shown = all_res
        if len(all_res) > MAX_RESOURCES:
            shown = sorted(all_res, key=lambda r: r.get("period_end") or "", reverse=True)[:MAX_RESOURCES]
        resources = [self._resource_item(r, latest) for r in shown]
        org = p.get("organization") or {}
        out: dict[str, Any] = {
            "name": p.get("name"),
            "title": clean_text(p.get("title")),
            "publisher": clean_text(org.get("title")),
            "description": clean_text(p.get("notes"), 3000),
            "license": self._licence(p),
            "freshness": freshness(p, self.today),
            "tags": [t.get("display_name") or t.get("name") for t in p.get("tags") or []],
            "groups": [g.get("name") for g in p.get("groups") or []],
            "url": self.portal.dataset_url(p.get("name", "")),
            "resources": resources,
        }
        if len(all_res) > MAX_RESOURCES:
            out["resources_note"] = f"Showing the newest {MAX_RESOURCES} of {len(all_res)} resources."
        out["hint"] = ("Use ckan_describe_table(id) on a queryable resource to see its columns, then ckan_query_table."
                       if any(r["queryable"] for r in resources) else
                       "No resource is queryable through the API; use ckan_preview_file(id) or give the user the url.")
        if how := access(p):
            out["map_access"] = how
            out["hint"] = STEPS[how]
        if not any(r["queryable"] for r in resources):
            out["outside_sources"] = OUTSIDE_SOURCES
        return out

    @staticmethod
    def _licence(p: dict) -> str | None:
        return clean_text(p.get("license_title")) or p.get("license_id") or None

    @staticmethod
    def _resource_item(r: dict, latest: set[str]) -> dict:
        name, name_from = resource_name(r)
        item: dict[str, Any] = {"id": r.get("id"), "name": name, **({"name_from": name_from} if name_from else {}),
                                "format": resource_format(r) or None,
                                "queryable": bool(r.get("datastore_active"))}
        if r.get("period_start") or r.get("period_end"):
            item["period"] = [_date(r.get("period_start")), _date(r.get("period_end"))]
        if r.get("id") in latest:
            item["latest"] = True
        if is_historical(r):
            item["historical"] = True
        size = str(r.get("size") or r.get("filesize") or "")
        if size.isdigit() and int(size):  # some portals write -1 for unknown
            item["size"] = int(size)
        item["url"] = r.get("url")
        return item

    # ---------------------------------------------------------------- lookups
    async def _package(self, name: str) -> dict:
        name = name.strip()
        if name.startswith("http") and re.search(rf"/resource/{UUID}", name):
            # A link to a file: find its dataset through the file (dataset ids differ between portals).
            name = (await self._resource(name))["package_id"]
        elif name.startswith("http"):
            name = name.rstrip("/").split("/dataset/")[-1].split("/")[0].split("?")[0]
        try:
            return _with_periods(await self.client.action("package_show", id=name))
        except PortalError as e:
            if e.status == 404 or "not found" in e.message.lower():
                raise QueryError({"error": "Dataset not found", "dataset": name,
                                  "hint": "Use the `name` returned by ckan_search_datasets, "
                                          "or a link to one of the dataset's files."}) from e
            raise

    async def _resource(self, resource_id: str) -> dict:
        resource_id = resource_id_from(resource_id)
        try:
            return with_periods(await self.client.action("resource_show", id=resource_id))
        except PortalError as e:
            if e.status == 404 or "not found" in e.message.lower():
                raise QueryError({"error": "Resource not found", "resource_id": resource_id,
                                  "hint": "Resource ids come from ckan_get_dataset(name).resources[].id."}) from e
            raise

    async def _source(self, r: dict) -> dict:
        """Citation block attached to every data response."""
        try:
            p = await self._package(r["package_id"])
        except (QueryError, PortalError, KeyError):
            p = {}
        src: dict[str, Any] = {
            "portal": self.portal.name,
            "dataset": clean_text(p.get("title")) or None,
            "dataset_name": p.get("name"),
            "resource": resource_name(r)[0],
            "resource_id": r.get("id"),
            "publisher": clean_text((p.get("organization") or {}).get("title")) or None,
            "license": self._licence(p),
            "url": self.portal.dataset_url(p["name"]) if p.get("name") else r.get("url"),
        }
        dates = (r.get("period_start"), r.get("period_end"))
        if any(dates):
            src["period"] = [_date(dates[0]), _date(dates[1])]
        elif any(dates := period(p)):
            # The dataset's own period is typed by hand and often left behind when its files are replaced.
            end = date.fromisoformat(dates[1]) if dates[1] else None
            if outgrown(p, end, replaced := file_replaced(r)):
                src["period_unknown"] = (f"The portal says the data ends {dates[1]}, but the file was replaced on "
                                         f"{replaced.isoformat()}, so that looks out of date. Don't give it as the period.")
            else:
                src["period"] = [_date(dates[0]), _date(dates[1])]
        if p:
            fresh = freshness(p, self.today)
            if fresh["status"] in DEMOTED:
                src["warning"] = fresh["reason"]
            elif fresh["status"] == "overdue":
                src["note"] = fresh["reason"]
            # Only for resources in a dated series; lookup tables (e.g. site lists) have no period.
            latest = latest_resource_ids(p.get("resources") or [])
            if r.get("period_end") and latest and r.get("id") not in latest:
                src["newer_resource_available"] = sorted(latest)
        return src
