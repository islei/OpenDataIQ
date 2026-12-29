"""Checks against live portals: do the tools work there, and do the totals agree with the portal's own counts?

    uv run python eval/live_check.py                          # a few portals that differ from each other
    uv run python eval/live_check.py https://data.example.org  # one to try before using it

Portals change every day, so nothing here depends on a particular dataset. Portals are checked side by side, one
request at a time each.
"""
from __future__ import annotations

import asyncio
import sys
import time

from opendataiq import engine as engine_module
from opendataiq.engine import Engine, QueryError
from opendataiq.client import PortalError
from opendataiq.hub import Hub
from opendataiq.portals import get_portal, look_up
from opendataiq.text import NUMERIC_DS_TYPES

PORTALS = ["https://data.boston.gov",                          # typed and text columns, large tables
           "https://ckan0.cf.opendata.inter.prod-toronto.ca",  # no groups, one publisher, a data dictionary
           "https://open.canada.ca/data",                      # 1,000 rows a page, two languages
           "https://ckan.opendata.swiss",                      # titles in four languages
           "https://data.ca.gov",
           "https://data.humdata.org",                         # tables only when signed in
           "https://discover.data.vic.gov.au"]                 # every column stored as text
ROWS = (1500, 40_000)  # size of the table checked: more than one small page, but quick to read
LOOK_AT = 40           # datasets looked through for such a table
TIME_LIMIT = 55


async def find_tables(e: Engine) -> list[tuple[str, int, list[dict]]]:
    """A table of a middling size, and one with coordinates."""
    size = mapped = None
    for offset in range(0, LOOK_AT, 20):
        res = await e.client.action("package_search", rows=20, start=offset, fq='+res_format:("CSV" OR "csv")')
        for p in res["results"]:
            r = next((r for r in p["resources"] if r.get("datastore_active")), None)
            if r is None:
                continue
            got = await e.client.action("datastore_search", resource_id=r["id"], limit=0)
            n, fields = got.get("total", 0), [f for f in got["fields"] if f["id"] != "_id"]
            if not size and ROWS[0] <= n <= ROWS[1]:
                size = (r["id"], n, fields)
            if not mapped and 0 < n <= ROWS[1] and any(engine_module._is_lat(f["id"]) for f in fields) \
                    and any(engine_module._is_lon(f["id"]) for f in fields):
                mapped = (r["id"], n, fields)
            if size and mapped:
                return [size, mapped]
    return [size, mapped]


async def check(url: str) -> list[tuple[str, bool | None, object]]:
    out: list[tuple[str, bool | None, object]] = []
    e = Engine(await asyncio.to_thread(look_up, get_portal(url)))

    async def step(name, coro):
        started = time.perf_counter()
        try:
            ok, detail = await coro
        except (QueryError, PortalError) as err:
            ok, detail = False, getattr(err, "detail", None) or str(err)
        out.append((name, ok, f"{detail}  [{time.perf_counter() - started:.1f}s]"))
        return ok

    async def browse():
        home = await e.browse()
        t = home["topics"][0]
        page = await e.browse(**{"organization": {"organization": t["id"]}, "tag": {"query": t["id"]},
                                 "group": {"group": t["id"]}}[home["topics_are"]])
        return page["total"] == t["count"], f"{e.portal.name}: {home['total']} datasets by {home['topics_are']}; {t['title']}: {t['count']} listed, {page['total']} found"

    async def formats():
        f = next(f for f in (await e.browse("data"))["formats"] if f["title"].upper() in ("CSV", "GEOJSON"))
        found = (await e.search("data", res_format=f["title"].lower()))["total"]
        return found >= f["count"], f"{f['title']}: {f['count']} listed, {found} found"

    async def dataset():
        found = (await e.search("water"))["datasets"]
        ds = await e.dataset(found[0]["name"])
        ok = all(isinstance(ds[k], str) and "{" not in ds[k][:2] for k in ("title", "publisher"))
        return ok, f"{ds['title']!r}, {ds['publisher']!r}, {ds['license']!r}, {ds['freshness']['status']} ({ds['freshness']['update_frequency']}); statuses {sorted({d['freshness']['status'] for d in found})}"

    async def totals(rid, n, fields):
        nums = [f["id"] for f in fields if f["type"] in NUMERIC_DS_TYPES]
        got = await e.aggregate(rid, [fields[0]["id"]], ["count"])
        seen = sum(r[1] for r in (await e.aggregate(rid, [fields[0]["id"]], ["count"], every_group=True))["rows"])
        ok = got["overall"]["count"] == n == seen
        said = f"{n} rows, counted {got['overall']['count']}"
        if nums:
            top = await e.query(rid, columns=[nums[0]], sort=f"{nums[0]} desc", limit=1)
            best = (await e.aggregate(rid, metrics=[f"max({nums[0]})"]))["overall"][f"max({nums[0]})"]
            ok = ok and float(top["rows"][0][0]) == float(best)
            said += f"; largest {nums[0]} {best} both ways"
        return ok, said

    async def values(rid, n, fields):
        col = fields[-1]["id"]
        got = await e.list_values(rid, col, limit=1000)
        groups = (await e.aggregate(rid, [col], every_group=True))["total_groups"]
        return "partial" not in got and abs(got["distinct_values"] - groups) <= 1, f"{col}: {got['distinct_values']} values, {groups} groups"

    async def on_a_map(rid, n, fields):
        m = await e.map_view(rid, limit=50)
        lon, lat = m["features"][0]["at"]
        near = await e.query(rid, near={"latitude": lat, "longitude": lon, "radius_m": 200}, limit=1)
        return near["total_matching"] >= 1 and near["rows"][0][-1] <= 1, f"{len(m['features'])} points; {near['total_matching']} within 200 m of the first"

    await step("browse", browse())
    await step("formats", formats())
    await step("dataset", dataset())
    try:
        size, mapped = await find_tables(e)
    except PortalError as err:
        out.append(("tables", None, f"not readable: {err.message[:120]}"))
        return out
    if size:
        await step("totals", totals(*size))
        await step("values", values(*size))
    if mapped:
        await step("map", on_a_map(*mapped))
    if not size and not mapped:
        out.append(("tables", None, "no table of a suitable size among the datasets looked at"))
    return out


async def one(url: str):
    try:
        return url, await asyncio.wait_for(check(url), TIME_LIMIT)
    except TimeoutError:
        return url, [("time", None, f"not finished within {TIME_LIMIT} s")]
    except Exception as err:  # one broken portal should not hide the others
        return url, [("check", False, repr(err))]


async def together(urls: list[str]):
    """One search of all the portals."""
    portals = await asyncio.gather(*(asyncio.to_thread(look_up, get_portal(u, False), None, False) for u in urls))
    hub = Hub.of(*(Engine(p) for p in portals))
    got = await hub.search(None, "water", None, None, None, 10, 0)
    seen = {d["portal"] for d in got["datasets"]}
    ok = not got.get("not_searched") and seen == {p["name"] for p in got["portals"] if p["total"]}
    return "all portals", [("search", ok, f"{got['total']} found, {got['returned']} shown from {len(seen)} portals; "
                                          f"not searched: {got.get('not_searched', [])}")]


async def main() -> int:
    failed = 0
    urls = sys.argv[1:] or PORTALS
    checks = [one(u) for u in urls] + ([together(urls)] if len(urls) > 1 else [])
    for url, results in await asyncio.gather(*checks):
        print(url)
        for name, ok, detail in results:
            failed += ok is False
            print(f"  {'ok  ' if ok else '--  ' if ok is None else 'FAIL'} {name}: {str(detail)[:400]}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(asyncio.run(main()))
