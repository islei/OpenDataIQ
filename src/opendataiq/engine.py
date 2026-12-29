"""Datastore side of the engine: columns, distinct values, row queries and file previews."""
from __future__ import annotations

import asyncio
import math
import re
from collections import Counter
from datetime import date
from typing import Any

from . import chart, mapview
from .archive import PAGED_BYTES, Missing, SparseFile, not_plain_text, read_table, read_zip
from .cache import Cache
from .catalog import OUTSIDE_SOURCES, Catalog, QueryError
from .client import PortalError, PrivateAddress
from .compute import GroupKey, Metric, Range, distance_m, slash_order
from .mapfiles import ATTACH_MAP, MAP_FILE_ENDS, next_step
from .periods import edge, find_incomplete, year_column
from .text import (NUMERIC_DS_TYPES, clean_text, coerce, column_info, filter_str, norm, numeric_map,
                   parse_attributes, resource_format, resource_name, sort_key)
from .workbook import OLD_EXCEL, NotReadable, read_workbook

__all__ = ["Engine", "QueryError"]

MAX_PAGE = 1000           # rows returned to the model per ckan_query_table call
LOCAL_SORT_LIMIT = 10000  # numeric-as-text sorts are re-done client-side up to this many matching rows
PAGE_LIMIT = 32000        # CKAN's usual maximum page size; a portal can set a lower one
MAX_REQUESTS = 100        # pages read for one answer, for portals with small pages
TOTAL_REQUESTS = 250      # and for a total, which is refused if it can't have every row: about a minute at 1,000 rows a page
SCAN_LIMIT = 320000       # rows ckan_list_values reads at most (about 10 requests, a few seconds)
AGGREGATE_LIMIT = 1_500_000  # rows ckan_aggregate_table reads at most; it refuses rather than give partial totals
SCAN_PARALLEL = 3         # pages requested at once
MAX_REFILLS = 5  # requests to complete one page that came back short
DATE_SAMPLE = 1000        # rows looked at to tell 1/02/2024 as day or month first
MAX_GROUP_COLUMNS = 4
PREVIEW_BYTES = 1_000_000
FILES_TTL = 600.0
FILES_BYTES = 100_000_000
EMPTY_TABLE = ("The portal lists this as a table but holds no rows for it. ckan_preview_file reads the first rows of the "
               "file itself, if its link works.")
WORKBOOK_BYTES = 15_000_000  # an Excel file can only be read whole
ZIP_TAIL = 70_000         # the end of a ZIP, where its list of files is
ZIP_STEP = 250_000        # then fetched in parts of this size, doubling
ZIP_FETCH = 25_000_000    # most that is fetched of one ZIP for one preview
WORKBOOK_FORMATS = {"XLS", ".XLS", "XLSX", ".XLSX", "XLSM", "XSLX"}  # as publishers write them
NEAR_DEFAULT_M = 500
ATTACH = ("Give the user download_url as a clickable link, naming the file, and ask them to open it in their browser and "
          "attach the file here so you can work from it. If several files are needed, link each one: every resource's "
          "`url` in ckan_get_dataset is its link. Say that you can't download it for them.")
NEAR_MAX_M = 50_000
FIELDS_KEPT = 500         # tables whose column list is remembered, for FIELDS_TTL seconds
FIELDS_TTL = 3600
PAIR_SAMPLE = 100         # rows looked at to find a column with "(latitude, longitude)"
ID_CHUNK = 200            # rows fetched per request by _id


def _words(name: str) -> set[str]:
    """'StopLat' and 'stop_lat' -> {'stop', 'lat'}, so that 'flat' is not taken for a latitude."""
    return set(re.findall(r"[a-z]+", re.sub(r"([a-z])([A-Z])", r"\1 \2", name).lower()))


def _is_lat(name: str) -> bool:  # "latitud" also covers Spanish, Catalan and Italian
    return "lat" in _words(name) or "latitud" in norm(name) or norm(name) == "breitengrad"


def _is_lon(name: str) -> bool:
    return bool({"lon", "lng", "long"} & _words(name)) or "longitud" in norm(name) or norm(name) in (
        "laengengrad", "längengrad")


def _float(v: Any) -> float | None:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _position(lat: Any, lon: Any) -> tuple[float, float] | None:
    """Coordinates in degrees, or None. 0, 0 is how missing ones are often written."""
    la, lo = map(_float, _split(lat, lon))
    if la is None or lo is None or (la == 0 and lo == 0) or not (-90 <= la <= 90 and -180 <= lo <= 180):
        return None
    return la, lo

# "170 MORTON ST\nROSLINDALE, MA 02130\n(42.30025, -71.10738)": how some portals export a location, latitude first.
_PAIR = re.compile(r"\(\s*(-?\d{1,2}\.\d+)\s*,\s*(-?\d{1,3}\.\d+)\s*\)\s*$")


def _split(lat: Any, lon: Any) -> tuple[Any, Any]:
    """The two values, also where one text column holds both and so is given twice."""
    if isinstance(lat, str) and lat == lon and (m := _PAIR.search(lat)):
        return m[1], m[2]
    return lat, lon


class Engine(Catalog):
    def __init__(self, *args: Any, **kwargs: Any):
        super().__init__(*args, **kwargs)
        self.date_order = self.portal.date_order
        self._orders = Cache(FIELDS_TTL, FIELDS_KEPT)
        self._blanks_last = True  # until the portal refuses "nulls last"
        self._fields = Cache(FIELDS_TTL, FIELDS_KEPT)
        self._files = Cache(FILES_TTL, FILES_BYTES)  # downloaded files, so the next page doesn't fetch them again

    async def _fields_for(self, resource_id: str) -> list[dict]:
        if (fields := self._fields.get(resource_id)) is None:
            res = await self.client.action("datastore_search", resource_id=resource_id, limit=0)
            fields = [f for f in res.get("fields", []) if f.get("id") != "_id"]
            self._fields.put(resource_id, fields)
        return fields

    async def _require_queryable(self, resource_id: str) -> dict:
        r = await self._resource(resource_id)
        if not r.get("datastore_active"):
            if step := next_step(r):
                raise QueryError({"error": "This is a map file, not a table", "resource": resource_name(r)[0],
                                  "format": resource_format(r), "download_url": r.get("url"), "next_step": step})
            raise QueryError({"error": "Resource is not queryable through the portal's datastore",
                              "resource": resource_name(r)[0], "format": resource_format(r),
                              "download_url": r.get("url"),
                              "hint": "Use ckan_preview_file for CSV, Excel and ZIP files, or give the user the download url.",
                              "outside_sources": OUTSIDE_SOURCES})
        return r

    @staticmethod
    def _resolver(fields: list[dict]):
        exact = {f["id"] for f in fields}
        loose = {norm(f["id"]): f["id"] for f in fields}

        def resolve(name: str) -> str:
            if name in exact:
                return name
            if (hit := loose.get(norm(name))) is not None:
                return hit
            raise QueryError({"error": "Unknown column", "column": name,
                              "available": [f["id"] for f in fields]})
        return resolve

    # ---------------------------------------------------------------- describe
    async def describe_resource(self, resource_id: str, sample: int = 5) -> dict:
        r = await self._resource(resource_id)
        out: dict[str, Any] = {"source": await self._source(r), "format": resource_format(r) or None,
                               "queryable": bool(r.get("datastore_active")), "download_url": r.get("url")}
        if r.get("description"):
            out["description"] = clean_text(r["description"], 1500)
        attrs = parse_attributes(r)
        if not out["queryable"]:
            if attrs:
                unique = {id(v): v for v in attrs.values()}.values()
                out["columns"] = [{"name": v["label"], **{k: v[k] for k in ("definition", "allowed_values")
                                                          if v.get(k)}} for v in unique]
            out["hint"] = "Not queryable via the API. ckan_preview_file(id) reads the first rows of CSV and Excel files, also in a ZIP."
            if step := next_step(r):
                out["hint"] = step
            out["outside_sources"] = OUTSIDE_SOURCES
            return out
        res = await self.client.action("datastore_search", resource_id=r["id"], limit=max(0, min(sample, 50)))
        fields = [f for f in res.get("fields", []) if f.get("id") != "_id"]
        self._fields.put(r["id"], fields)
        attrs = column_info(r, fields)
        numeric = numeric_map(fields, attrs)
        cols = []
        for f in fields:
            a = attrs.get(norm(f["id"])) or {}
            kind = numeric[f["id"]]
            col: dict[str, Any] = {"name": f["id"],
                                   "type": "number" if kind else ("text" if kind is False else f.get("type"))}
            if a.get("label") and norm(a["label"]) != norm(f["id"]):
                col["label"] = a["label"]
            if kind and (f.get("type") or "").lower() not in NUMERIC_DS_TYPES and (res.get("total") or 0) > LOCAL_SORT_LIMIT:
                col["sorts_as_text"] = True  # unless filters leave few enough rows to sort here
            for k in ("definition", "allowed_values"):
                if a.get(k):
                    col[k] = a[k]
            cols.append(col)
        names = [f["id"] for f in fields]
        if "period_unknown" in out["source"]:
            # A column of full dates, e.g. 2026-11-30: the portal can sort those even where it holds them as text.
            dated = next((n for n in names if (vs := [v for rec in res.get("records", []) if (v := rec.get(n))])
                          and all(re.match(r"\d{4}-\d{2}-\d{2}", str(v)) for v in vs)), None)
            if dated:
                await self._real_period(r, dated, out["source"])
        out["total_rows"] = res.get("total")
        out["columns"] = cols
        out["sample"] = {"columns": names,
                         "rows": [[coerce(rec.get(n), numeric[n]) for n in names] for rec in res.get("records", [])]}
        out["hint"] = ("ckan_query_table filters are exact, case-sensitive matches on column values; "
                       "use ckan_list_values(resource_id, column) to see valid values.")
        if not res.get("total"):
            out["hint"] = EMPTY_TABLE
        return out

    # ---------------------------------------------------------------- values
    async def list_values(self, resource_id: str, column: str, search: str | None = None,
                          limit: int = 100) -> dict:
        r = await self._require_queryable(resource_id)
        rid = r["id"]
        fields = await self._fields_for(rid)
        col = self._resolver(fields)(column)
        numeric = numeric_map(fields, column_info(r, fields))[col]
        # Some portals count the distinct values correctly but return only some of them, and others send at most one
        # page: then collect them by scanning the column.
        res = await self.client.action("datastore_search", resource_id=rid, distinct=True, fields=[col],
                                       limit=PAGE_LIMIT)
        expected = res.get("total")
        seen: dict[Any, None] = dict.fromkeys(rec.get(col) for rec in res.get("records", []))
        scanned = 0
        complete = expected is not None and len(seen) >= expected
        if not complete:
            async for rows, total in self._pages({"resource_id": rid}, [col], SCAN_LIMIT):
                seen.update(dict.fromkeys(row[0] for row in rows))
                scanned += len(rows)
                if complete := scanned >= total or (expected is not None and len(seen) >= expected):
                    break
        values = sorted(seen, key=lambda v: sort_key(coerce(v, numeric) if isinstance(v, str) else v, False))
        if search:
            needle = search.casefold()
            values = [v for v in values if v is not None and needle in str(v).casefold()]
        limit = max(1, min(limit, 1000))
        out: dict[str, Any] = {"column": col, "distinct_values": len(values), "values": values[:limit]}
        if not complete:
            out["partial"] = (f"Scanned the first {scanned} rows only; the column has "
                              f"{expected} distinct values in total.")
        if len(values) > limit:
            out["truncated"] = True
            out["hint"] = "Pass search='...' to narrow the list."
        return out

    # ---------------------------------------------------------------- query
    async def query(self, resource_id: str, filters: dict[str, Any] | None = None, q: str | None = None,
                    columns: list[str] | None = None, sort: str | None = None,
                    limit: int = 100, offset: int = 0, near: dict[str, Any] | None = None) -> dict:
        r = await self._require_queryable(resource_id)
        rid = r["id"]
        fields = await self._fields_for(rid)
        resolve = self._resolver(fields)
        numeric = numeric_map(fields, column_info(r, fields))
        notes: list[str] = []

        ds_filters, ranges = _split_filters(filters, resolve)

        names = [resolve(c) for c in columns] if columns else [f["id"] for f in fields]
        sort_keys = _parse_sort(sort, resolve)
        ds_type = {f["id"]: (f.get("type") or "").lower() for f in fields}
        # Many portals load every column as text, so their ORDER BY puts '100' before '20'.
        text_numeric_sort = any(ds_type[n] not in NUMERIC_DS_TYPES and numeric[n] is not False
                                for n, _ in sort_keys)

        limit = max(1, min(limit, MAX_PAGE))
        offset = max(0, offset)
        base = {"resource_id": rid, "filters": ds_filters or None, "q": q or None}
        fetch = list(dict.fromkeys(names + [n for n, _ in sort_keys]))

        partial = sorted_as_text = False
        if near is not None or ranges:
            notes += await self._date_orders(rid, fields, ranges)
            total, records, scan_notes, partial = await self._scan_query(
                base, fields, resolve, numeric, near, ranges, sort_keys, names, limit, offset)
            notes += scan_notes
            if near is not None:
                names = names + ["distance_m"]
                numeric = {**numeric, "distance_m": True}
        elif text_numeric_sort:
            total = (await self.client.action("datastore_search", **base, limit=0)).get("total", 0)
            if total <= LOCAL_SORT_LIMIT:
                records = [dict(zip(fetch, row)) async for rows, _ in self._pages(base, fetch, LOCAL_SORT_LIMIT)
                           for row in rows]
                for name, desc in reversed(sort_keys):
                    records.sort(key=lambda rec, n=name, d=desc: sort_key(coerce(rec.get(n), numeric[n]), d),
                                 reverse=desc)
                records = records[offset: offset + limit]
            else:
                notes.append("Sort columns are stored as text, so the portal sorts them alphabetically "
                             f"('100' before '20'); {total} rows is too many to re-sort locally. Narrow with filters.")
                res = await self._sorted(sort_keys, **base, fields=fetch, limit=limit, offset=offset)
                records = res.get("records", [])
                sorted_as_text = True
        else:
            # Always in some order: rows would otherwise move between pages.
            res = await self._sorted(sort_keys, **base, fields=fetch, limit=limit, offset=offset)
            total = res.get("total", 0)
            records = res.get("records", [])

        rows = [[rec.get(n) if n == "distance_m" else coerce(rec.get(n), numeric[n]) for n in names]
                for rec in records]
        out: dict[str, Any] = {"source": await self._source(r), "total_matching": total, "offset": offset,
                               "returned": len(rows), "columns": names, "rows": rows}
        if partial:
            out["partial"] = True
        if sorted_as_text:
            out["sorted_as_text"] = True
        if offset + len(rows) < total:
            out["next_offset"] = offset + len(rows)
        if total == 0 and not (ds_filters or ranges or q or near):
            notes.append(EMPTY_TABLE)
        if total == 0 and ds_filters:
            notes.append("No rows matched. Filters are exact, case-sensitive matches; "
                         "check values with ckan_list_values(resource_id, column).")
        if notes:
            out["notes"] = notes
        return out

    async def _pages(self, base: dict, fields: list[str], limit: int, refuse: bool = False):
        """Yield (rows, total) for every row matching the exact filters, up to `limit` rows."""
        async def page(offset: int) -> dict:
            # In row order: without it, the database may repeat or skip rows from one page to the next.
            return await self.client.action("datastore_search", **base, fields=fields, records_format="lists",
                                            sort=_sort_param([]), limit=PAGE_LIMIT, offset=offset)

        async def full(offset: int) -> list:
            """The rows from `offset` to the next page. A portal may send fewer than it did for the first page."""
            rows: list = []
            for _ in range(MAX_REFILLS):
                res = await page(offset + len(rows))
                got = res.get("records", [])
                rows += got
                if len(rows) >= min(step, res.get("total", total) - offset):
                    return rows[:step]
                if not got:
                    break
            raise PortalError(f"The portal sent only some of the {total} matching rows, so any result would be "
                              "incomplete. Try again later, or add exact-match filters")

        first = await page(0)
        total, step = first.get("total", 0), len(first.get("records", []))
        limit = min(limit, max(1, step) * (TOTAL_REQUESTS if refuse else MAX_REQUESTS))  # portals set their own page size: 32,000 rows, or only 1,000
        if refuse and total > limit:
            raise QueryError({"error": f"{total} rows match, more than the {limit} that can be totalled"
                              + (f", as this portal sends only {step} at a time" if limit < AGGREGATE_LIMIT else ""),
                              "hint": "Add exact-match filters (range filters and near do not reduce this number). Counts and "
                                      "sums can also be read for each value of a column in turn, then added up."})
        if total and not step:
            raise PortalError(f"The portal says {total} rows match but sent none of them. Try again later")
        yield first.get("records", []), total
        if not step:
            return
        offsets = list(range(step, min(total, limit), step))
        for i in range(0, len(offsets), SCAN_PARALLEL):
            for rows in await asyncio.gather(*(full(o) for o in offsets[i:i + SCAN_PARALLEL])):
                yield rows, total

    async def _sorted(self, keys: list[tuple[str, bool]], **params: Any) -> dict:
        """A search in this order. PostgreSQL puts blanks first when descending; older portals can't change that."""
        if self._blanks_last and any(desc for _, desc in keys):
            try:
                return await self.client.action("datastore_search", **params, sort=_sort_param(keys, True))
            except PortalError as e:
                if e.status not in (400, 409):
                    raise
                out = await self.client.action("datastore_search", **params, sort=_sort_param(keys))
                self._blanks_last = False  # only now is it known that the order was what it refused
                return out
        return await self.client.action("datastore_search", **params, sort=_sort_param(keys))

    async def _date_orders(self, resource_id: str, fields: list[dict], users: list[Any]) -> list[str]:
        """Tell each range, group and metric whether its column writes 1/02/2024 day or month first. Returns notes."""
        typed = {f["id"] for f in fields if (f.get("type") or "").lower() not in ("text", "varchar", "")}
        notes = []
        for col in dict.fromkeys(u.column for u in users if u.column and u.column not in typed):
            key = f"{resource_id} {col}"
            if (found := self._orders.get(key)) is None:
                res = await self.client.action("datastore_search", resource_id=resource_id, fields=[col],
                                               records_format="lists", limit=DATE_SAMPLE)
                values = [r[0] if isinstance(r, list) else r.get(col) for r in res.get("records", [])]
                found = slash_order(values, self.date_order) or ("dmy", True)
                self._orders.put(key, found)
            order, certain = found
            for u in users:
                if u.column == col:
                    u.order = order
                    if isinstance(u, Range):
                        u.use_order(order)
            if not certain:
                notes.append(f"Dates in {col} such as 1/02/2024 could be day or month first; they were read as "
                             f"{'day/month' if order == 'dmy' else 'month/day'}/year. Say so in the answer.")
        return notes

    async def _located(self, resource_id: str, fields: list[dict], resolve, near: dict[str, Any]) -> dict[str, Any]:
        """`near` with the columns that hold the coordinates, if the table has any. When no column is named like one,
        look for a text column that ends in "(latitude, longitude)": it is then given as both."""
        names = [f["id"] for f in fields]
        lat = resolve(near["lat_column"]) if near.get("lat_column") else next((n for n in names if _is_lat(n)), None)
        lon = resolve(near["lon_column"]) if near.get("lon_column") else next((n for n in names if _is_lon(n)), None)
        if not (lat and lon) and not near.get("lat_column") and not near.get("lon_column"):
            res = await self.client.action("datastore_search", resource_id=resource_id, limit=PAIR_SAMPLE)
            for n in names:
                seen = [v for rec in res.get("records", []) if isinstance(v := rec.get(n), str) and v.strip()]
                if seen and sum(bool(_PAIR.search(v)) for v in seen) * 2 >= len(seen):
                    lat = lon = n
                    break
        return {**near, "lat_column": lat, "lon_column": lon} if lat and lon else near

    async def _scan_query(self, base: dict, fields: list[dict], resolve, numeric: dict, near: dict[str, Any] | None,
                          ranges: list[Range], sort_keys: list[tuple[str, bool]], names: list[str], limit: int,
                          offset: int) -> tuple[int, list[dict], list[str], bool]:
        """Rows within a radius or range. CKAN has neither filter, so the columns needed to decide are read
        for every row matching the exact filters, and only the requested page is then fetched in full."""
        if near is not None:
            near = await self._located(base["resource_id"], fields, resolve, near)
        circle = _Near(near, fields, resolve) if near is not None else None
        extra = [n for n, _ in sort_keys]
        cols = list(dict.fromkeys(["_id"] + (circle.columns if circle else []) + [r.column for r in ranges] + extra))
        at = {c: i for i, c in enumerate(cols)}
        hits: list[tuple[float, Any, list[Any]]] = []
        scanned = total = 0
        async for rows, total in self._pages(base, cols, SCAN_LIMIT):
            scanned += len(rows)
            for row in rows:
                if not all(r.matches(row[at[r.column]]) for r in ranges):
                    continue
                d = circle.distance(row[at[circle.lat]], row[at[circle.lon]]) if circle else 0.0
                if d is not None:
                    hits.append((d, row[0], [row[at[n]] for n in extra]))
        _check_ranges(ranges)
        if circle:
            hits.sort(key=lambda h: h[0])
        for i, (name, desc) in reversed(list(enumerate(sort_keys))):
            hits.sort(key=lambda h, i=i, n=name, d=desc: sort_key(coerce(h[2][i], numeric[n]), d), reverse=desc)
        page = hits[offset: offset + limit]
        by_id: dict[str, dict] = {}
        want = list(dict.fromkeys(["_id"] + names))
        ids = [h[1] for h in page]
        for i in range(0, len(ids), ID_CHUNK):
            chunk = ids[i:i + ID_CHUNK]
            res = await self.client.action("datastore_search", resource_id=base["resource_id"],
                                           filters={"_id": chunk}, fields=want, limit=len(chunk))
            by_id.update({str(rec.get("_id")): rec for rec in res.get("records", [])})
        records = []
        for d, rid_, _ in page:
            rec = dict(by_id.get(str(rid_), {}))
            if circle:
                rec["distance_m"] = round(d)
            records.append(rec)
        notes = _range_notes(ranges)
        if circle:
            order = "nearest first" if not sort_keys else "sorted as requested"
            notes = circle.notes(len(hits), order) + notes
        partial = scanned < total
        if partial:
            notes.append(f"Only the first {scanned} of {total} candidate rows were checked, so total_matching is a "
                         "minimum; add exact filters (e.g. an area or year column) to cover the rest.")
        return len(hits), records, notes, partial

    # ---------------------------------------------------------------- aggregate
    async def aggregate(self, resource_id: str, group_by: list[str] | None = None,
                        metrics: list[str] | None = None, filters: dict[str, Any] | None = None,
                        q: str | None = None, near: dict[str, Any] | None = None, sort: str | None = None,
                        limit: int = 100, offset: int = 0, every_group: bool = False) -> dict:
        r = await self._require_queryable(resource_id)
        rid = r["id"]
        fields = await self._fields_for(rid)
        resolve = self._resolver(fields)
        attrs = column_info(r, fields)
        numeric = numeric_map(fields, attrs)
        ds_filters, ranges = _split_filters(filters, resolve)
        keys = [GroupKey(g, resolve) for g in dict.fromkeys(group_by or [])]
        if len(keys) > MAX_GROUP_COLUMNS:
            raise QueryError({"error": f"Group by at most {MAX_GROUP_COLUMNS} columns"})
        try:
            measures = [Metric(m, resolve) for m in dict.fromkeys(metrics or ["count"])]
        except ValueError as e:
            raise QueryError({"error": str(e)}) from None
        if near is not None:
            near = await self._located(rid, fields, resolve, near)
        circle = _Near(near, fields, resolve) if near is not None else None
        date_notes = await self._date_orders(rid, fields, [
            *ranges, *(k for k in keys if k.part), *(m for m in measures if m.fn in ("min", "max"))])

        labels = [k.label for k in keys] + [m.label for m in measures]
        sort_keys = _parse_sort(sort, self._resolver([{"id": n} for n in labels])) or [(measures[0].label, True)]
        cols = list(dict.fromkeys(["_id"] + [k.column for k in keys] + [m.column for m in measures if m.column]
                                  + [x.column for x in ranges] + (circle.columns if circle else [])))
        at = {c: i for i, c in enumerate(cols)}

        base = {"resource_id": rid, "filters": ds_filters or None, "q": q or None}
        units = [_time_unit(k, attrs) for k in keys]
        clock = next((i for i, u in enumerate(units) if u), None)  # the key that is a year or month, if any
        rows_in: Counter = Counter()
        groups: dict[tuple, list[Any]] = {}
        overall = [m.start() for m in measures]
        rows_used = 0
        async for rows, _ in self._pages(base, cols, AGGREGATE_LIMIT, refuse=True):
            for row in rows:
                if not all(x.matches(row[at[x.column]]) for x in ranges):
                    continue
                if circle and circle.distance(row[at[circle.lat]], row[at[circle.lon]]) is None:
                    continue
                rows_used += 1
                key = tuple(k.value(row[at[k.column]], numeric[k.column]) for k in keys)
                if clock is not None:
                    rows_in[key[clock]] += 1
                states = groups.get(key)
                if states is None:
                    states = groups[key] = [m.start() for m in measures]
                for i, m in enumerate(measures):
                    v = m.read(row[at[m.column]] if m.column else None)
                    states[i] = m.add(states[i], v)
                    overall[i] = m.add(overall[i], v)
        _check_ranges(ranges)

        notes = date_notes + (circle.notes(rows_used, "totalled") if circle else [])
        notes += _range_notes(ranges)
        for m in measures:
            if m.unreadable and not m.readable:
                raise QueryError({"error": f"{m.label}: the column has no numeric values"
                                  + (" or dates" if m.fn in ("min", "max") else ""), "examples": m.examples})
            if m.unreadable:
                notes.append(f"{m.label} skips {m.unreadable} values it cannot use, e.g. {', '.join(m.examples)}.")
        for k in keys:
            if k.part and k.unreadable:
                notes.append(f"{k.unreadable} rows have a {k.column} that is not a recognised date; they are grouped "
                             "under null.")
        if rows_used == 0 and ds_filters:
            notes.append("No rows matched. Filters are exact, case-sensitive matches; "
                         "check values with ckan_list_values(resource_id, column).")

        table = [list(key) + [m.result(s) for m, s in zip(measures, states)] for key, states in groups.items()]
        # Ties come out in group order, so pages are stable.
        table.sort(key=lambda t: [sort_key(v, False) for v in t[:len(keys)]])
        for name, desc in reversed(sort_keys):
            i = labels.index(name)
            table.sort(key=lambda t, i=i, d=desc: sort_key(t[i], d), reverse=desc)
        limit, offset = max(1, min(limit, MAX_PAGE)), max(0, offset)
        page = table if every_group else table[offset: offset + limit]
        out: dict[str, Any] = {"source": await self._source(r), "rows_aggregated": rows_used}
        dated = next((k.column for k in keys if k.part), None)
        if dated and "period_unknown" in out["source"]:
            await self._real_period(r, dated, out["source"])
        if keys:
            out |= {"total_groups": len(table), "offset": offset, "returned": len(page), "columns": labels,
                    "rows": page}
            if offset + len(page) < len(table):
                out["next_offset"] = offset + len(page)
        if clock is not None and rows_in:
            start, end = await self._coverage(r, keys[clock])
            if incomplete := find_incomplete(rows_in, units[clock], start, end, self.today):
                out["incomplete"] = [{"column": keys[clock].label, **i} for i in incomplete]
                out["hint"] = ("Groups listed in `incomplete` do not cover their whole period: say so, and leave them "
                               "out of trends and comparisons.")
        out["overall"] = {m.label: m.result(s) for m, s in zip(measures, overall)}
        if notes:
            out["notes"] = notes
        return out

    async def _coverage(self, r: dict, key: GroupKey) -> tuple[date | None, date | None]:
        """First and last date the whole table covers, whatever the filters, from its dates and stated period."""
        period = [edge(r.get("period_start"), False), edge(r.get("period_end"), True)]
        if key.part is None:
            return period[0], period[1]
        first, last = await self._dates_in(r, key.column)
        return (min((d for d in (first, period[0]) if d), default=None),
                max((d for d in (last, period[1]) if d), default=None))

    async def _real_period(self, r: dict, column: str, source: dict) -> None:
        """Give the table's own first and last date in place of a stated period that was left behind."""
        first, last = await self._dates_in(r, column, whole_months=False)
        if first and last:
            del source["period_unknown"]
            source["period"] = [first.isoformat(), last.isoformat()]
            source["period_from"] = f"the first and last {column} in the table"

    async def _dates_in(self, r: dict, column: str, whole_months: bool = True) -> tuple[date | None, date | None]:
        """The first and last date in a column, or None where the portal's order can't tell. A last date on the first of a
        month stands for that month, unless not `whole_months`."""
        async def end_of(order: str, last: bool) -> date | None:
            async def value(offset: int = 0) -> Any:
                res = await self._sorted([(column, order == "desc")], resource_id=r["id"], fields=[column],
                                         limit=1, offset=offset)
                return (res.get("records") or [{}])[0].get(column)
            try:
                v = await value()
                if v == "":  # empty text sorts before every date: step over it
                    blank = await self.client.action("datastore_search", resource_id=r["id"], limit=0,
                                                     filters={column: ""})
                    v = await value(blank.get("total", 0))
            except PortalError:
                return None
            d = edge(v, last)
            return d if d and (d.year, d.month) <= (self.today.year, self.today.month) else None  # not a typo
        return tuple(await asyncio.gather(end_of("asc", False), end_of("desc", whole_months)))

    # ---------------------------------------------------------------- chart
    async def chart(self, resource_id: str, group_by: str, metric: str = "count", split_by: str | None = None,
                    title: str | None = None, filters: dict[str, Any] | None = None,
                    near: dict[str, Any] | None = None, limit: int | None = None) -> dict:
        """One metric for one grouping, optionally split into series, ready to draw."""
        r = await self._require_queryable(resource_id)
        fields = await self._fields_for(r["id"])
        attrs = column_info(r, fields)
        resolve = self._resolver(fields)
        keys = [GroupKey(g, resolve) for g in (group_by, split_by) if g]
        if len(keys) == 2:
            if keys[0].label == keys[1].label:
                raise QueryError({"error": "split_by must differ from group_by"})
            if _time_unit(keys[1], attrs) and not _time_unit(keys[0], attrs):
                keys.reverse()  # time belongs along the axis
        unit = _time_unit(keys[0], attrs)
        out = await self.aggregate(resource_id, [k.label for k in keys], [metric], filters=filters, near=near,
                                   every_group=True)
        measure = out["columns"][-1]
        if any(isinstance(row[-1], str) for row in out["rows"]):
            raise QueryError({"error": f"{measure} gives dates, which cannot be drawn",
                              "hint": "Use ckan_aggregate_table for first and last dates."})
        s = chart.shape(out["rows"], unit, len(keys) == 2, measure, limit)
        for k in ("offset", "next_offset", "columns", "rows", "returned"):
            out.pop(k, None)
        if s["notes"]:
            out["notes"] = out.get("notes", []) + s["notes"]
        shown = {row[0] for row in s["rows"]}
        if "incomplete" in out:
            out["incomplete"] = [i for i in out["incomplete"] if i["value"] in shown]
        value = chart.metric_label(measure, Metric(metric, resolve).column, attrs)
        labels = [chart.key_label(k, attrs) for k in keys]
        subtitle = [f"{value} by {chart._mid(labels[0])}"
                    + (f", split by {chart._mid(labels[1])}" if len(keys) == 2 else "")]
        subtitle += [chart.filter_words(resolve(c), v, attrs) for c, v in (filters or {}).items()]
        if near:
            place = f"{near.get('latitude')}, {near.get('longitude')}"
            subtitle.append(f"within {float(near.get('radius_m') or NEAR_DEFAULT_M):g} m of {place}")
        used = {str(g) for g in shown}
        view = {"type": s["type"], "stacked": s["stacked"],
                "title": (title or "").strip() or out["source"].get("dataset") or value,
                "subtitle": " · ".join(subtitle), "group": labels[0], "value": value, "time": unit,
                "names": {c: n for c, n in chart.code_names(keys[0].column, attrs).items() if c in used},
                "series": [chart.code_names(keys[1].column, attrs).get(x, x) for x in s["series"]]
                if len(keys) == 2 else []}
        return {"chart": view, **out, "total_groups": s["total_groups"], "returned": len(s["rows"]),
                "columns": [keys[0].label] + (s["series"] or [measure]), "rows": s["rows"]}

    # ---------------------------------------------------------------- map
    async def map_view(self, resource_id: str, near: dict[str, Any] | None = None,
                       filters: dict[str, Any] | None = None, color_by: str | None = None,
                       columns: list[str] | None = None, title: str | None = None, limit: int | None = None) -> dict:
        """Rows of a table with coordinates as points, ready to draw."""
        r = await self._require_queryable(resource_id)
        fields = await self._fields_for(r["id"])
        resolve = self._resolver(fields)
        attrs = column_info(r, fields)
        names = [f["id"] for f in fields]
        given = await self._located(r["id"], fields, resolve, near or {})
        lat, lon = given.get("lat_column"), given.get("lon_column")
        if not lat or not lon:
            raise QueryError({"error": "No latitude/longitude columns found in this table, so it can't be mapped",
                              "available": names,
                              "hint": "Pass near.lat_column and near.lon_column if they have other names. Projected "
                                      "coordinates (easting/northing) are not supported. For totals by area, use "
                                      "ckan_show_chart."})
        colour = resolve(color_by) if color_by else None
        first = [colour] if colour else []
        shown = (list(dict.fromkeys(first + [resolve(c) for c in columns])) if columns
                 else mapview.default_columns(names, {lat, lon} if lat != lon else set(), first))
        limit = max(1, min(limit or mapview.DEFAULT_POINTS, mapview.MAX_POINTS))
        if near is not None:
            near = {**near, "lat_column": lat, "lon_column": lon}
        out = await self.query(r["id"], filters=filters, columns=list(dict.fromkeys(shown + [lat, lon])),
                               limit=limit, near=near)
        cols = out["columns"]
        props = [c for c in cols if c in shown or c == "distance_m"]
        at = [cols.index(c) for c in props]
        ia, io = cols.index(lat), cols.index(lon)
        features, values, missing = [], [], 0
        for row in out["rows"]:
            if (here := _position(row[ia], row[io])) is None:
                missing += 1
                continue
            features.append({"at": [round(here[1], mapview.ROUND), round(here[0], mapview.ROUND)],
                             "p": [row[i] for i in at]})
            if colour:
                values.append(row[cols.index(colour)])
        notes = list(out.get("notes") or [])
        if lat == lon and near is None:
            notes.append(f"Positions are the coordinates written in the {lat} column.")
        total = out["total_matching"]
        if total > len(out["rows"]):
            which = "nearest" if near is not None else "first"
            notes.append(f"The map shows the {which} {len(out['rows'])} of {total} matching rows. Narrow it with "
                         "filters or a smaller radius to see them all.")
        if missing:
            notes.append(f"{missing} of the rows shown have no usable coordinates, so they are not on the map.")
        centre = self._map_centre(near)
        subtitle = [chart.filter_words(resolve(c), v, attrs) for c, v in (filters or {}).items()]
        if centre:
            subtitle.append(f"within {centre['radius_m']:g} m of {centre['label']}")
        labels = ["Distance (m)" if c == "distance_m" else chart.plain(c, attrs) for c in props]
        view: dict[str, Any] = {"title": (title or "").strip() or out["source"].get("dataset") or "Map",
                                "subtitle": " · ".join(subtitle), "columns": props, "labels": labels,
                                "tiles": mapview.BASEMAP}
        if colour:
            view["groups"], ks = mapview.groups(values, chart.code_names(colour, attrs))
            view["color_by"] = chart.plain(colour, attrs)
            for f, k in zip(features, ks):
                f["k"] = k
        if centre:
            view["centre"] = centre
        # A radius frames the place itself; otherwise the view fits what was found.
        view["bounds"] = mapview.bounds([] if centre else [f["at"] for f in features], centre)
        return {"map": view, "features": features, "total_matching": total, "source": out["source"],
                **({"notes": notes} if notes else {})}

    @staticmethod
    def _map_centre(near: dict[str, Any] | None) -> dict | None:
        if near is None:
            return None
        lat, lon = float(near["latitude"]), float(near["longitude"])
        return {"latitude": lat, "longitude": lon, "label": f"{lat:.5f}, {lon:.5f}",
                "radius_m": float(near.get("radius_m") or NEAR_DEFAULT_M)}

    # ---------------------------------------------------------------- preview
    async def preview(self, resource_id: str, rows: int = 20, sheet: str | None = None,
                      file: str | None = None, offset: int = 0) -> dict:
        r = await self._resource(resource_id)
        rows, offset = max(1, min(rows, 200)), max(0, offset)
        if r.get("datastore_active"):
            out = await self.query(r["id"], limit=rows, offset=offset)
            if out["total_matching"]:
                out["notes"] = out.get("notes", []) + ["This resource is queryable: use ckan_query_table to filter it."]
                return out
            # About one table in six was never filled on one portal, though its file often opens.
        fmt = resource_format(r)
        url = r.get("url") or ""
        path = url.lower().split("?")[0]
        out = {"source": await self._source(r), "format": fmt or None, "download_url": r.get("url"),
               "outside_sources": OUTSIDE_SOURCES}  # also with rows: they are only the first ones
        try:
            if fmt == "ZIP" or path.endswith(".zip"):
                return out | await self._preview_zip(url, rows, sheet, file, offset)
            if fmt in WORKBOOK_FORMATS or path.endswith((".xls", ".xlsx", ".xlsm")):
                return out | await self._preview_workbook(url, rows, sheet, offset)
            if fmt in ("CSV", "TSV", "TXT") or path.endswith((".csv", ".tsv")):
                data, truncated = await self._start_of(url, PAGED_BYTES if offset else PREVIEW_BYTES)
                if data.startswith(b"PK\x03\x04"):  # some publishers label ZIP files as CSV
                    return out | await self._preview_zip(url, rows, sheet, file, offset)
                return out | await asyncio.to_thread(read_table, data, truncated, rows,
                                                     fmt == "TSV" or path.endswith(".tsv"), offset)
        except NotReadable as e:
            if str(e) == "a web page":  # moved or archived: attaching it would not help
                return out | {"problem": str(e), "note": "The link leads to a web page instead of the file, so it "
                              "can't be previewed. It may have moved: link the dataset page, not this address."}
            return out | {"problem": str(e), "note": f"The file is {e}, so it can't be previewed.", "next_step": ATTACH}
        except PrivateAddress as e:  # no link to it either: opening it in a browser would be no safer
            raise QueryError({"error": e.message, "file": resource_name(r)[0], "dataset_url": out["source"]["url"],
                              "next_step": "Tell the user, and don't give them the file's link. Link the dataset page.",
                              "outside_sources": OUTSIDE_SOURCES}) from e
        except PortalError as e:
            gone = e.status in (404, 410)
            raise QueryError({
                "error": "The file is no longer at its link" if gone else
                         "The publisher's site did not let this program download the file",
                "message": e.message, "file": resource_name(r)[0], "download_url": url,
                "dataset_url": out["source"]["url"],
                "next_step": "Link the dataset page and say the publisher's link is broken." if gone else
                             ATTACH + " Sites that refuse programs often allow browsers, but not always.",
                "outside_sources": OUTSIDE_SOURCES}) from e
        if step := next_step(r):
            return out | {"note": "This kind of resource can't be previewed.", "next_step": step}
        return out | {"note": f"Preview supports CSV, Excel and ZIP files only; this resource is "
                              f"{fmt or 'an unknown format'}. Give the user the download url."}

    async def _start_of(self, url: str, limit: int) -> tuple[bytes, bool]:
        """The file, or its first `limit` bytes and True. Kept for a while."""
        for size in sorted({limit, PAGED_BYTES}, reverse=True):
            if (kept := self._files.get(f"{size} {url}")) is not None:
                data, truncated = kept
                return data[:limit], truncated or len(data) > limit
        data, truncated = await self.client.fetch_head(url, limit)
        # A file that ended early is whole whatever the limit was.
        self._files.put(f"{limit if truncated else PAGED_BYTES} {url}", (data, truncated), len(data))
        return data, truncated

    async def _preview_workbook(self, url: str, rows: int, sheet: str | None, offset: int) -> dict:
        data, truncated = await self._start_of(url, WORKBOOK_BYTES)
        if truncated:
            raise NotReadable("too large to preview")
        if not data.startswith((b"PK", OLD_EXCEL)):
            raise NotReadable(not_plain_text(data) or "not an Excel workbook")
        book = await asyncio.to_thread(read_workbook, data, rows, sheet, offset, self._files, url)  # large files take a second or two
        return _checked(book, sheet)

    async def _preview_zip(self, url: str, rows: int, sheet: str | None, file: str | None, offset: int) -> dict:
        if (kept := self._files.get(f"zip {url}")) is not None:
            source = kept.again()
        else:
            start, data, size = await self.client.fetch_part(url, -ZIP_TAIL, limit=WORKBOOK_BYTES)
            if size is None:
                raise NotReadable("too large to preview, as the publisher's site only sends it whole")
            source = SparseFile(size)
            source.add(start, data)
        fetched, step = 0, ZIP_STEP
        while True:
            try:
                out = await asyncio.to_thread(read_zip, source, rows, file, sheet, False, offset, self._files, url)
                break
            except Missing as m:
                want = min(max(m.end - m.start, step), source.size - m.start)
                if fetched + want > ZIP_FETCH:
                    raise NotReadable("too large to preview") from None
                start, data, _ = await self.client.fetch_part(url, m.start, want, limit=want)
                if start != m.start or not data:
                    raise NotReadable("not readable in parts from the publisher's site") from None
                source.add(start, data)
                fetched, step = fetched + len(data), step * 2
        self._files.put(f"zip {url}", source, source.fetched())
        if "unknown_file" in out:
            raise QueryError({"error": "No such file in the ZIP", "file": out["unknown_file"], "files": out["files"]})
        if (inside := out.get("inside")) and "unknown_file" in inside:
            raise QueryError({"error": "No such file in the inner ZIP", "file": inside["unknown_file"],
                              "files": inside["files"]})
        for part in (out, out.get("inside") or {}):
            _checked(part, sheet)
        if "file" not in out and any(f["name"].lower().endswith(MAP_FILE_ENDS) for f in out["files"]):
            out["next_step"] = ATTACH_MAP
        out["zip_note"] = ("`files` lists what is in the ZIP; the rows are from `file`. Use the `file` argument for "
                           "another one, and 'inner.zip > data.csv' for a file in an inner ZIP.")
        return out


def _checked(book: dict, sheet: str | None) -> dict:
    """A workbook's sheets with a note on how to read them; other results unchanged."""
    if "unknown_sheet" in book:
        raise QueryError({"error": "Unknown sheet" if sheet else "Say which sheet to page through", "sheet": sheet, "sheets": book["sheet_names"]})
    if "sheets" in book:
        book["note"] = ("First rows of each sheet as laid out, without blank rows and columns: titles and notes may "
                        "come before the headings. Sheets listed without rows can be read with `sheet`. These rows are "
                        "not the whole sheet unless more_rows is false, so don't total them otherwise.")
        if hidden := book.pop("hidden_sheets", 0):
            book["note"] += f" {hidden} sheet(s) the publisher hid are left out."
    return book


def _parse_sort(sort: str | None, resolve) -> list[tuple[str, bool]]:
    keys = []
    for part in (sort or "").split(","):
        part = part.strip()
        if not part:
            continue
        desc = part.startswith("-") or part.lower().endswith(" desc")
        name = re.sub(r"\s+(asc|desc)$", "", part.lstrip("-+"), flags=re.I).strip().strip('"')
        keys.append((resolve(name), desc))
    return keys


def _sort_param(keys: list[tuple[str, bool]], blanks_last: bool = False) -> list[str]:
    """Ends with the row id, so rows with equal values keep one order across pages."""
    desc = " desc nulls last" if blanks_last else " desc"
    return [f'"{n}"' + (desc if d else "") for n, d in keys] + ['"_id"']


def _split_filters(filters: dict[str, Any] | None, resolve) -> tuple[dict[str, Any], list[Range]]:
    """Exact filters the portal applies, and {"gte": ..} ranges applied here."""
    exact: dict[str, Any] = {}
    ranges: list[Range] = []
    for k, v in (filters or {}).items():
        col = resolve(k)
        if isinstance(v, dict):
            try:
                ranges.append(Range(col, v))
            except ValueError as e:
                raise QueryError({"error": str(e), "column": col,
                                  "example": {col: {"gte": 2019, "lt": 2024}}}) from None
        else:
            exact[col] = [filter_str(x) for x in v] if isinstance(v, list) else filter_str(v)
    return exact, ranges


def _time_unit(key: GroupKey, attrs: dict[str, dict]) -> str | None:
    """'year' or 'month' when the groups are calendar periods."""
    return key.part or ("year" if year_column(key.column, attrs.get(norm(key.column))) else None)


def _check_ranges(ranges: list[Range]) -> None:
    for r in ranges:
        if r.unreadable and not r.compared:
            raise QueryError({"error": f"{r.column} has no values that can be compared with this range",
                              "examples": r.examples,
                              "hint": "Ranges work on numbers and on dates written 2024-07-01 or 31/07/2024. "
                                      "Otherwise list the exact values, from ckan_list_values."})


def _range_notes(ranges: list[Range]) -> list[str]:
    notes = []
    for r in ranges:
        if r.unreadable:
            notes.append(f"{r.unreadable} rows left out: their {r.column} cannot be compared with the range, "
                         f"e.g. {', '.join(r.examples)}.")
        if r.blank:
            notes.append(f"{r.blank} rows left out: their {r.column} is blank.")
    return notes


class _Near:
    """The `near` argument: a circle, and which columns hold the coordinates."""

    def __init__(self, near: dict[str, Any], fields: list[dict], resolve):
        try:
            self.lat0, self.lon0 = float(near["latitude"]), float(near["longitude"])
        except (KeyError, TypeError, ValueError):
            raise QueryError({"error": "near needs numeric latitude and longitude",
                              "example": {"latitude": 42.3601, "longitude": -71.0589, "radius_m": 500}}) from None
        if not (-90 <= self.lat0 <= 90 and -180 <= self.lon0 <= 180):
            raise QueryError({"error": "latitude must be from -90 to 90 and longitude from -180 to 180"})
        self.radius = float(near.get("radius_m") or NEAR_DEFAULT_M)
        if not 0 < self.radius <= NEAR_MAX_M:
            raise QueryError({"error": f"radius_m must be between 1 and {NEAR_MAX_M}"})
        names = [f["id"] for f in fields]
        lat = resolve(near["lat_column"]) if near.get("lat_column") else next((n for n in names if _is_lat(n)), None)
        lon = resolve(near["lon_column"]) if near.get("lon_column") else next((n for n in names if _is_lon(n)), None)
        if not lat or not lon:
            raise QueryError({"error": "No latitude/longitude columns found in this resource",
                              "available": names,
                              "hint": "Pass near.lat_column and near.lon_column if they have other names. "
                                      "Projected coordinates (easting/northing) are not supported."})
        self.lat, self.lon = lat, lon
        self.columns = [lat, lon]
        self.missing = 0
        # Cheap box test before the exact distance.
        self.dlat = self.radius / 110_574 * 1.01
        self.dlon = self.radius / (111_320 * max(0.1, math.cos(math.radians(self.lat0)))) * 1.01

    def distance(self, lat: Any, lon: Any) -> float | None:
        """Metres from the centre, or None when outside the circle or without coordinates."""
        if (here := _position(lat, lon)) is None:
            self.missing += 1
            return None
        la, lo = here
        if abs(la - self.lat0) > self.dlat or abs(lo - self.lon0) > self.dlon:
            return None
        d = distance_m(self.lat0, self.lon0, la, lo)
        return d if d <= self.radius else None

    def notes(self, hits: int, order: str) -> list[str]:
        out = [f"{hits} rows within {self.radius:g} m of ({self.lat0}, {self.lon0}), {order}. Distance is "
               f"straight-line, from the " + (f"{self.lat}/{self.lon} columns." if self.lat != self.lon else
                                            f"coordinates in the {self.lat} column.")]
        if self.missing:
            out.append(f"{self.missing} matching rows have no coordinates and could not be placed.")
        return out
