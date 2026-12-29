"""A small in-memory CKAN portal with quirks seen on real ones, served through httpx.MockTransport.

Quirks reproduced: every datastore value is text, so `sort` is alphabetical; `distinct=true` reports
the right total but returns only one record; package_show 404s with a CKAN error body.
"""
from __future__ import annotations

import io
import json
import os
import random
import re
import zipfile
from collections import Counter
from datetime import date, datetime
from pathlib import Path
from urllib.parse import urlparse

import httpx
import pytest
from openpyxl import Workbook

from opendataiq.client import CkanClient
from opendataiq.engine import Engine
from opendataiq.portals import Portal

PORTAL = Portal("Test Portal", "https://data.example/api/3/action", "https://data.example")
TODAY = date(2026, 12, 23)

PATRONAGE_ATTRS = json.dumps([
    {"db_name": "Year", "name": "Year", "db_format": "INTEGER", "definition": "The calendar year"},
    {"db_name": "Month", "name": "Month number", "db_format": "INTEGER", "fixed_values": "1,2,3"},
    {"db_name": "Postcode", "name": "Postcode", "db_format": "CHAR"},
    {"db_name": "Trips", "name": "Trips", "db_format": "INTEGER", "definition": "Boardings \\- all modes"},
])


def _res(rid, pkg, name, *, fmt="CSV", ds=True, start=None, end=None, url=None, **extra):
    return {"id": rid, "package_id": pkg, "name": name, "format": fmt, "datastore_active": ds,
            "period_start": start, "period_end": end, "url": url or f"https://files.example/{rid}.csv", **extra}


def _pkg(name, title, freq, resources, org="department-transport-planning", **extra):
    return {"id": f"id-{name}", "name": name, "title": title, "update_frequency": freq,
            "organization": {"name": org, "title": "Department of Transport and Planning "},
            "notes": f"About {title}\\. Includes \\*all\\* modes.", "license_title": "CC BY 4.0",
            "metadata_modified": "2026-12-23T00:00:00", "resources": resources, "tags": [{"name": "transport"}],
            "groups": [{"name": "transport"}], **extra}


PACKAGES = {
    "patronage": _pkg("patronage", "Monthly patronage", "monthly", [
        _res("pat-2025", "patronage", "Patronage 2025", start="2025-01-01", end="2025-12-31"),
        _res("pat-2026", "patronage", "Patronage 2026", start="2026-01-01", end="2026-11-30",
             attributes=PATRONAGE_ATTRS),
        _res("pat-old", "patronage", "Patronage 2010", start="2010-01-01", end="2010-12-31", historical="yes"),
        _res("pat-xlsx", "patronage", "Patronage workbook", fmt="XLSX", ds=False,
             url="https://files.example/p.xlsx"),
    ]),
    "taxi": _pkg("taxi", "Taxi statistics", "monthly", [
        _res("taxi-1", "taxi", "Taxi trips", end="2015-10-31"),
        _res("sig-empty", "taxi", "Never loaded", start="2010-01-01", end="2010-12-31", historical="yes",
             url="https://files.example/signals.csv")]),
    "crashes": _pkg("crashes", "Road crashes", "monthly", [
        _res("crash-geo", "crashes", "Crashes", start="2012-01-01", end="2026-11-30")]),
    "signals": _pkg("signals", "Traffic signals", "notPlanned", [
        _res("sig-csv", "signals", "Signal sites", ds=False, end="2024-01-01",
             url="https://files.example/signals.csv"),
        _res("sig-zip", "signals", "Signals zipped", ds=False, url="https://files.example/zipped.csv", size=2048),
        _res("sig-pdf", "signals", "Signals guide", fmt="PDF", ds=False, url="https://files.example/guide.pdf"),
        _res("sig-xls", "signals", "Old workbook", fmt="XLS", ds=False, url="https://files.example/old.xls"),
        _res("sig-broken", "signals", "Broken workbook", fmt="XLS", ds=False, url="https://files.example/broken.xls"),
        _res("sig-xml", "signals", "Council export", fmt="XLS", ds=False, url="https://files.example/council.xls"),
        _res("sig-big", "signals", "Archive", fmt="ZIP", ds=False, url="https://files.example/big.zip"),
        _res("sig-shp", "signals", "Shapes", fmt="ZIP", ds=False, url="https://files.example/shapes.zip"),
        _res("sig-page", "signals", "Not a workbook", fmt="XLS", ds=False, url="https://files.example/page.xls"),
        _res("sig-mac", "signals", "Signals old Mac", ds=False, url="https://files.example/mac.csv", size=-1)]),
}

SHARE = "https://maps.example/order?md=1"
PACKAGES |= {
    "zones": _pkg("zones", "Planning zones", "weekly", [_res("zone-wms", "zones", "Zones", fmt="WMS", ds=False, url=SHARE)]),
    "forest": _pkg("forest", "Forest areas", "quarterly", [
        _res("forest-shp", "forest", "FOREST SHP", fmt="SHP", ds=False, url=SHARE)]),
    "photos": _pkg("photos", "Aerial photos", "notPlanned", [
        _res("photo-ecw", "photos", "PHOTO ECW", fmt="ECW", ds=False, url=SHARE)]),
    "pipes": _pkg("pipes", "Pipes", "annually", [
        _res("pipe-kml", "pipes", "Pipes", fmt="KML", ds=False, url="https://files.example/pipes.kml")]),
}
for _p in ("zones", "forest", "photos", "pipes"):
    PACKAGES[_p]["groups"] = [{"name": "spatial-data"}]

TABLES = {
    "pat-2026": {
        "fields": ["Year", "Month", "Postcode", "Trips", "Mode"],
        "rows": [
            ["2026", "1", "3000", "20", "Tram"],
            ["2026", "2", "3000", "100", "Tram"],
            ["2026", "3", "3001", "9", "Train"],
            ["2026", "1", "3001", "", "Train"],
        ],
    },
}
TABLES["pat-2025"] = TABLES["pat-2026"]
TABLES["sig-empty"] = {"fields": ["_x"], "rows": []}  # registered as a table, but never filled
TABLES["taxi-1"] = {"fields": ["Trips"], "rows": [["1"]]}
# Centre point -37.8000, 145.0000. 0.001 deg of latitude is about 111 m.
TABLES["crash-geo"] = {
    "fields": ["ACCIDENT_NO", "YEAR", "TYPE", "LATITUDE", "LONGITUDE"],
    "rows": [
        ["A1", "2024", "Struck Pedestrian", "-37.8010", "145.0000"],   # ~111 m
        ["A2", "2025", "Struck Pedestrian", "-37.8002", "145.0000"],   # ~22 m
        ["A3", "2023", "Collision with vehicle", "-37.8004", "145.0000"],  # ~44 m
        ["A4", "2025", "Struck Pedestrian", "-37.8100", "145.0000"],   # ~1.1 km
        ["A5", "2022", "Struck Pedestrian", "", ""],                   # no coordinates
    ],
}

def _zip(files: dict) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for name, body in files.items():
            z.writestr(name, body)
    return out.getvalue()


FILES = {"https://files.example/signals.csv": "﻿site_id,name,lanes\n001,Bourke St,4\n2,Swanston St,2.5\n",
         "https://files.example/zipped.csv": _zip({"b/data.csv": "id,name\n1,A\n2,B\n", "readme.pdf": "%PDF", "__MACOSX/._x.csv": "x"}),
         "https://files.example/mac.csv": "id,name\r1,Bourke St\r2,Swanston St\r"}




def _workbook() -> bytes:
    """A cover page, a table that starts lower down, a hidden sheet and an empty one."""
    book = Workbook()
    cover = book.active
    cover.title = "Info"
    cover["B3"] = "Class   sizes"
    data = book.create_sheet("Primary")
    data["A2"] = "Average class sizes"
    for r, row in enumerate([["Year", None, "Size", "Share"], [datetime(2024, 2, 1), None, 21.900000000000002, 0.253],
                             [datetime(2023, 2, 1), None, 22.0, 0.25]], start=4):
        for c, v in enumerate(row, start=1):
            data.cell(r, c, v)
        data.cell(r, 4).number_format = "0.0%"
    book.create_sheet("Workings").sheet_state = "hidden"
    book.create_sheet("Blank")
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


FILES["https://files.example/p.xlsx"] = _workbook()
FILES["https://files.example/old.xls"] = (Path(__file__).parent / "data/old.xls").read_bytes()
FILES["https://files.example/broken.xls"] = b"\xd0\xcf\x11\xe0" + b"\0" * 50
FILES["https://files.example/page.xls"] = "<!DOCTYPE html><p>Sign in"
FILES["https://files.example/council.xls"] = '<?xml version="1.0"?>\n<?mso-application progid="Excel.Sheet"?><Workbook/>'


def _big_zip() -> bytes:
    noise = random.Random(1).randbytes(3_000_000)  # doesn't compress, so the ZIP is really this big
    return _zip({"a/noise.bin": noise, "day1.csv": "id,name\n1,A\n", "day2.csv": "id,name\n2,B\n", "book.xlsx": _workbook(),
                 "week.zip": _zip({"inner.csv": "x\n9\n", "deep.zip": _zip({"no.csv": "x"})}), "z/noise.bin": noise})


FILES["https://files.example/big.zip"] = _big_zip()
FILES["https://files.example/shapes.zip"] = _zip({"roads.shp": "x", "roads.dbf": "y"})


class FakeCkan:
    def __init__(self):
        self.calls: list[tuple[str, dict]] = []
        self.max_rows = 32000         # the portal's page size
        self.nulls_last = True        # whether it knows "nulls last"
        self.ranges = True            # whether the file site can send parts of files
        self.ranged: list[int] = []   # sizes of the parts sent

    def __call__(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if (body := FILES.get(url.split("?")[0])) is not None:
            body = body if isinstance(body, bytes) else body.encode("utf-8")
            if (span := request.headers.get("range")) and self.ranges:
                first, last = re.fullmatch(r"bytes=(\d*)-(\d+)", span).groups()
                start, end = (int(first), int(last) + 1) if first else (max(0, len(body) - int(last)), len(body))
                self.ranged.append(min(end, len(body)) - start)
                return httpx.Response(206, content=body[start:end], headers={
                    "content-range": f"bytes {start}-{min(end, len(body)) - 1}/{len(body)}"})
            return httpx.Response(200, content=body)
        action = urlparse(url).path.rsplit("/", 1)[-1]
        params = dict(request.url.params) or {k: v if isinstance(v, str) else json.dumps(v)
                                              for k, v in json.loads(request.content or b"{}").items()}
        self.calls.append((action, params))
        handler = getattr(self, action, None)
        if handler is None:
            return httpx.Response(400, json={"success": False, "error": {"message": f"Action name not known: {action}"}})
        try:
            return httpx.Response(200, json={"success": True, "result": handler(params)})
        except ValueError as e:
            return httpx.Response(409, json={"success": False, "error": {"__type": "Validation Error", "sort": [str(e)]}})
        except KeyError:
            return httpx.Response(404, json={"success": False,
                                             "error": {"__type": "Not Found Error", "message": "Not found"}})

    def package_search(self, p):
        q = (p.get("q") or "").lower()
        hits = [pk for pk in PACKAGES.values() if q in json.dumps(pk).lower()]
        start, rows = int(p.get("start", 0)), int(p.get("rows", 10))
        out = {"count": len(hits), "results": hits[start:start + rows], "search_facets": {}}
        for f in json.loads(p.get("facet.field") or "[]"):
            values = {"groups": lambda k: [(g["name"], g["name"].title()) for g in k["groups"]],
                      "tags": lambda k: [(t["name"], t["name"]) for t in k["tags"]],
                      "organization": lambda k: [(k["organization"]["name"], k["organization"]["title"])],
                      "res_format": lambda k: {(r["format"], r["format"]) for r in k["resources"]}}[f]
            counts = Counter(v for k in hits for v in values(k))
            out["search_facets"][f] = {"title": f, "items": [{"name": n, "display_name": t, "count": c}
                                                             for (n, t), c in counts.items()]}
        return out

    def package_show(self, p):
        by_id = {pk["id"]: pk for pk in PACKAGES.values()}
        return PACKAGES.get(p["id"]) or by_id[p["id"]]

    def resource_show(self, p):
        for pk in PACKAGES.values():
            for r in pk["resources"]:
                if r["id"] == p["id"]:
                    return r
        raise KeyError(p["id"])

    def datastore_search(self, p):
        t = TABLES[p["resource_id"]]
        names = t["fields"]
        rows = [{"_id": i + 1, **dict(zip(names, r))} for i, r in enumerate(t["rows"])]
        for k, v in json.loads(p.get("filters") or "{}").items():
            if k not in names and k != "_id":
                raise ValueError(k)
            allowed = v if isinstance(v, list) else [v]
            rows = [r for r in rows if r[k] in allowed]
        raw = p.get("fields") or ""
        cols = json.loads(raw) if raw.startswith("[") else [c.strip() for c in raw.split(",")] if raw else names
        if "nulls last" in p.get("sort", "") and not self.nulls_last:
            raise ValueError("invalid sort")
        if p.get("sort"):
            for part in reversed(json.loads(p["sort"]) if p["sort"].startswith("[") else p["sort"].split(",")):
                bits = part.strip().split()
                col, desc = bits[0].strip('"'), len(bits) > 1 and bits[1] == "desc"
                # Text sort, and PostgreSQL's blanks: last, or first when descending.
                known = sorted((r for r in rows if r[col] is not None), key=lambda r: r[col], reverse=desc)
                blank = [r for r in rows if r[col] is None]
                rows = blank + known if desc and "last" not in bits else known + blank
        records = [{c: r[c] for c in cols} for r in rows]
        if p.get("distinct") == "true":
            uniq = list(dict.fromkeys(tuple(rec.items()) for rec in records))
            return {"total": len(uniq), "fields": [{"id": c, "type": "text"} for c in cols],
                    "records": [dict(uniq[0])] if uniq and p.get("limit") != "0" else []}
        total = len(records)
        offset, limit = int(p.get("offset", 0)), min(int(p.get("limit", 100)), self.max_rows)
        records = records[offset:offset + limit]
        if p.get("records_format") == "lists":
            records = [[rec[c] for c in cols] for rec in records]
        return {"total": total, "records": records,
                "fields": [{"id": "_id", "type": "int"}] + [{"id": c, "type": t.get("types", {}).get(c, "text"),
                                                            **({"info": t["info"][c]} if c in t.get("info", {}) else {})}
                                                           for c in cols if c != "_id"]}


@pytest.fixture(autouse=True)
def no_settings(monkeypatch):
    for name in [n for n in os.environ if n.startswith("CKAN_")]:
        monkeypatch.delenv(name)


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch):
    monkeypatch.setattr("opendataiq.client.RETRY_WAITS", (0, 0))


@pytest.fixture
def fake():
    return FakeCkan()


@pytest.fixture
def engine(fake):
    client = CkanClient(PORTAL.api_url, http=httpx.AsyncClient(transport=httpx.MockTransport(fake)))
    return Engine(PORTAL, client=client, group="", today=TODAY)
