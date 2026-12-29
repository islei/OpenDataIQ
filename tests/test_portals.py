"""Differences between real portals: settings, metadata names, page sizes, languages and column details."""
from dataclasses import replace
from datetime import date
from pathlib import Path

import httpx
import pytest
from conftest import PACKAGES, PORTAL, TABLES

from opendataiq import engine as engine_module
from opendataiq.archive import read_table
from opendataiq.cache import Cache
from opendataiq.client import CkanClient
from opendataiq.compute import slash_order, to_date
from opendataiq.engine import Engine, QueryError, _is_lat, _is_lon
from opendataiq.mapfiles import access
from opendataiq.metadata import frequency, period
from opendataiq.portals import ConfigError, get_portal, look_up
from opendataiq.quality import freshness
from opendataiq.store import PortalStore
from opendataiq.text import LANGUAGE, clean_text, column_info, resource_format

TODAY = date(2026, 12, 23)
NOWHERE = Path("no-such-folder/portals.json")


@pytest.mark.parametrize("given, api, site", [
    ("data.boston.gov", "https://data.boston.gov/api/3/action", "https://data.boston.gov"),
    ("https://open.canada.ca/data/", "https://open.canada.ca/data/api/3/action", "https://open.canada.ca/data"),
    ("https://a.example/data/api/3/action/package_search?q=x", "https://a.example/data/api/3/action", "https://a.example/data"),
    ("https://a.example/dataset/trees", "https://a.example/api/3/action", "https://a.example"),
    ("http://localhost:5000", "http://localhost:5000/api/3/action", "http://localhost:5000"),
])
def test_portal_addresses(given, api, site):
    p = get_portal(given)
    assert (p.api_url, p.site_url) == (api, site)


def test_settings(monkeypatch):
    monkeypatch.setenv("CKAN_URL", "${user_config.portal_url}")  # an option left empty in Claude Desktop
    assert not PortalStore.from_settings(file=NOWHERE).all()
    monkeypatch.setenv("CKAN_SITE_URL", "https://www.example")
    monkeypatch.setenv("CKAN_PORTAL_NAME", "Ours")
    p = get_portal("https://api.example")
    assert p.name == "Ours" and p.dataset_url("x") == "https://www.example/dataset/x"
    for bad in ("ftp://a.example", "https://user:pw@a.example", "https://a.example:x", "two words.example"):
        with pytest.raises(ConfigError):
            get_portal(bad)
    monkeypatch.setenv("CKAN_DATE_ORDER", "ymd")
    with pytest.raises(ConfigError):
        get_portal("a.example")


def test_a_portal_is_asked_its_name_but_not_relied_on():
    def answer(title):
        return lambda r: httpx.Response(200, json={"success": True, "result": (
            {"site_title": title} if "status" in r.url.path else {"count": 12})})

    def ask(handler):
        return look_up(get_portal("data.example"), httpx.Client(transport=httpx.MockTransport(handler)))
    assert (ask(answer("Open City")).name, ask(answer("Open City")).datasets) == ("Open City", 12)
    assert ask(answer("CKAN")).name == "data.example"  # never given a name
    down = ask(lambda r: httpx.Response(503, text="<html>"))
    assert down.name == "data.example" and down.datasets is None


@pytest.mark.parametrize("raw, days, static", [
    ({"accrualPeriodicity": "R/P1Y"}, 366, False), ({"frequency": "P1M"}, 31, False), ({"frequency": "R/P0.5M"}, 16, False),
    ({"accrual_periodicity": "http://publications.europa.eu/resource/authority/frequency/ANNUAL_2"}, 183, False),
    ({"accrual_periodicity": "http://publications.europa.eu/resource/authority/frequency/Q"}, 92, False),
    ({"refresh_rate": "Real-time"}, 1, False), ({"data_update_frequency": "7"}, 7, False),
    ({"data_update_frequency": "-1"}, None, True), ({"data_update_frequency": "-2"}, None, False),
    ({"extras": [{"key": "update-frequency", "value": "Semi-annual"}]}, 183, False),
    ({"update_frequency": "notPlanned"}, None, True), ({"frequency": "as_needed"}, None, False), ({}, None, False),
])
def test_update_schedules(raw, days, static):
    assert frequency(raw)[1:] == (days, static)


def test_coverage_periods():
    assert period({"time_period_coverage_start": "1831-10-05 00:00:00", "time_period_coverage_end": "2023-03-31"}) == \
        ("1831-10-05", "2023-03-31")
    assert period({"dataset_date": "[2020-01-01T00:00:00 TO *]"}) == ("2020-01-01", None)
    assert period({"temporal": "2020-01-01/2021-12-31"}) == ("2020-01-01", "2021-12-31")
    assert period({"extras": [{"key": "temporal_coverage_end", "value": "2020-12-31"}]}) == (None, "2020-12-31")
    assert period({"temporal": "Data collection began July 1, 2020."}) == (None, None)


def test_freshness_with_a_stated_end_left_behind():
    p = {"frequency": "daily", "temporal_to": "2023-03-31",
         "resources": [{"last_modified": "2026-12-22T10:00:00", "datastore_active": True}]}
    out = freshness(p, TODAY)
    assert out["status"] == "current" and out["data_to"] == "2026-12-22" and out["data_to_is"] == "last update"
    assert "2023-03-31" in out["note"]
    # A year's data uploaded the next year is only a late release: the stated end stands.
    p |= {"frequency": "annually", "temporal_to": "2024-12-31"}
    p["resources"][0]["last_modified"] = "2026-01-30T10:00:00"
    out = freshness(p, TODAY)
    assert out["data_to"] == "2024-12-31" and "data_to_is" not in out and "2026-01-30" in out["note"]
    # last_modified of a link says when the link was changed, not the data behind it.
    p = {"frequency": "daily", "resources": [{"last_modified": "2015-01-01T10:00:00", "url_type": None}]}
    assert freshness(p, TODAY)["status"] == "unknown"
    p["last_refreshed"] = "2026-12-22 06:00:00"
    out = freshness(p, TODAY)
    assert out["status"] == "current" and out["data_to_is"] == "last update"


def test_texts_in_several_languages():
    title = {"de": "Strassen", "fr": "Routes", "en": "", "it": ""}
    assert clean_text(title) == "Strassen" and clean_text({**title, "en-GB": "Roads"}) == "Roads"
    token = LANGUAGE.set("fr")
    try:
        assert clean_text(title) == clean_text('{"de": "Strassen", "fr": "Routes"}') == "Routes"
    finally:
        LANGUAGE.reset(token)
    assert clean_text('{"not json') == '{"not json'


def test_formats_and_map_kinds():
    assert [resource_format({"format": f}) for f in ("csv", ".csv", "text/csv", "http://x.example/file-type/CSV", None)] \
        == ["CSV"] * 4 + [""]
    maps = [{"format": "GeoJSON"}, {"format": "ArcGIS GeoServices REST API"}]
    assert access({"resources": maps}) == "attach" and access({"resources": maps[1:]}) == "service"
    assert access({"resources": [*maps, {"format": "CSV"}]}) is None


async def test_format_filter_covers_how_portals_write_it(engine, fake):
    await engine.search("x", res_format="geojson")
    assert '"GeoJSON"' in fake.calls[-1][1]["fq"]
    await engine.search('covid-19: "cases"')
    assert ":" not in fake.calls[-1][1]["q"]
    await engine.search('tags:"bus stops"')
    assert fake.calls[-1][1]["q"] == 'tags:"bus stops"'


async def test_explorer_without_groups(engine, monkeypatch):
    for p in PACKAGES.values():
        monkeypatch.setitem(p, "groups", [])
    out = await engine.browse()
    assert out["topics_are"] == "organization" and out["topics"][0]["id"] == "department-transport-planning"
    monkeypatch.setitem(PACKAGES["taxi"], "tags", [{"name": "taxi"}, {"name": "cab"}])  # one publisher: tags say more
    engine.client._cache = Cache(1, 0)  # ask again
    out = await engine.browse()
    assert out["topics_are"] == "tag" and out["topics"][0]["id"] == 'tags:"transport"' and out["popular"] == []


async def test_small_pages_do_not_cut_totals(engine, fake, monkeypatch):
    fake.max_rows = 2
    assert (await engine.aggregate("pat-2026", metrics=["sum(Trips)", "count"]))["overall"] == {"sum(Trips)": 129, "count": 4}
    out = await engine.query("pat-2026", columns=["Trips"], sort="Trips desc")
    assert out["rows"] == [[100], [20], [9], [None]]  # sorted here, from every page
    assert (await engine.list_values("pat-2026", "Trips"))["values"] == ["9", "20", "100", ""]
    monkeypatch.setattr(engine_module, "MAX_REQUESTS", 1)  # for lists and rows; totals have their own limit
    assert (await engine.aggregate("pat-2026"))["overall"] == {"count": 4}
    monkeypatch.setattr(engine_module, "TOTAL_REQUESTS", 1)
    with pytest.raises(QueryError, match="more than the 2 that can be totalled, as this portal sends only 2 at a time"):
        await engine.aggregate("pat-2026")


async def test_a_stated_period_left_behind_is_not_given_as_the_period(engine, monkeypatch):
    taxi = PACKAGES["taxi"]
    monkeypatch.setitem(taxi, "time_period_coverage_start", "2026-04-01 00:00:00")
    monkeypatch.setitem(taxi, "time_period_coverage_end", "2026-04-30 00:00:00")
    monkeypatch.setitem(taxi, "resources", [{"id": "taxi-1", "package_id": "taxi", "name": "Trips", "format": "CSV",
                                             "datastore_active": True, "last_modified": "2026-12-08T14:25:58"}])
    monkeypatch.setitem(TABLES, "taxi-1", {"fields": ["Make", "Day"], "rows": [
        ["A", "2026-11-30"], ["B", "2026-03-30"], ["A", "2026-05-02"], ["B", ""]]})
    real = ["2026-03-30", "2026-11-30"]
    for source in ((await engine.describe_resource("taxi-1"))["source"],
                   (await engine.aggregate("taxi-1", ["month(Day)"]))["source"]):
        assert source["period"] == real and "Day" in source["period_from"] and "period_unknown" not in source
    # No dates at hand: say that it isn't known, and why.
    source = (await engine.aggregate("taxi-1", ["Make"]))["source"]
    assert "period" not in source and "2026-04-30" in source["period_unknown"] and "2026-12-08" in source["period_unknown"]
    # A file that hasn't been replaced since keeps the stated period.
    monkeypatch.setitem(taxi["resources"][0], "last_modified", "2026-05-20T00:00:00")
    engine.client._cache = Cache(1, 0)
    assert (await engine.aggregate("taxi-1", ["Make"]))["source"]["period"] == ["2026-04-01", "2026-04-30"]


async def test_blanks_come_last_when_descending(engine, fake, monkeypatch):
    monkeypatch.setitem(TABLES, "taxi-1", {"fields": ["n"], "types": {"n": "numeric"}, "rows": [[5], [None], [7]]})
    assert (await engine.query("taxi-1", sort="n desc"))["rows"] == [[7], [5], [None]]
    fake.nulls_last = False  # an older portal refuses that order: it still answers
    engine._blanks_last = True
    assert (await engine.query("taxi-1", sort="n desc"))["rows"] == [[None], [7], [5]] and not engine._blanks_last


async def test_column_names_with_commas(engine, fake, monkeypatch):
    monkeypatch.setitem(TABLES, "taxi-1", {"fields": ["Trips, total", "b"], "rows": [["1", "x"], ["2", "y"]]})
    out = await engine.query("taxi-1", columns=["Trips, total"], filters={"Trips, total": {"gte": 2}})
    assert out["rows"] == [[2]]
    assert (await engine.aggregate("taxi-1", metrics=["sum(Trips, total)"]))["overall"] == {"sum(Trips, total)": 3}


async def test_ckan_data_dictionary(engine, monkeypatch):
    monkeypatch.setitem(TABLES, "taxi-1", {"fields": ["zip", "n"], "rows": [["02118", "1"], ["12118", "2"]], "info": {
        "zip": {"label": "Postal code", "notes": "Five digits", "type_override": "text"},
        "n": {"label_fr": "Nombre", "label_en": "Number", "notes_en": "How many"}}})
    out = await engine.describe_resource("taxi-1")
    assert out["columns"][0] == {"name": "zip", "type": "text", "label": "Postal code", "definition": "Five digits"}
    assert out["columns"][1]["label"] == "Number" and out["columns"][1]["definition"] == "How many"
    assert out["sample"]["rows"] == [["02118", 1], ["12118", 2]]  # codes stay text
    assert column_info({}, [{"id": "x", "info": None}, {"id": "y"}]) == {}


async def test_day_or_month_first_is_told_from_the_column(engine, monkeypatch):
    us = {"fields": ["d"], "rows": [["01/02/2024"], ["02/28/2024"], ["12/31/2023 11:00:00 PM"]]}
    monkeypatch.setitem(TABLES, "taxi-1", us)
    out = await engine.aggregate("taxi-1", ["month(d)"], sort="month(d)")
    assert out["rows"] == [["2023-12", 1], ["2024-01", 1], ["2024-02", 1]]
    assert (await engine.query("taxi-1", filters={"d": {"gte": "2024-02-01"}}))["rows"] == [["02/28/2024"]]
    assert (await engine.aggregate("taxi-1", metrics=["max(d)"]))["overall"] == {"max(d)": "02/28/2024"}


async def test_undecidable_dates_follow_the_setting_and_say_so(fake, monkeypatch):
    monkeypatch.setitem(TABLES, "taxi-1", {"fields": ["d"], "rows": [["01/02/2024"], ["03/04/2024"]]})
    for order, months in (("dmy", ["2024-02", "2024-04"]), ("mdy", ["2024-01", "2024-03"])):
        client = CkanClient(PORTAL.api_url, http=httpx.AsyncClient(transport=httpx.MockTransport(fake)))
        out = await Engine(replace(PORTAL, date_order=order), client=client, today=TODAY).aggregate("taxi-1", ["month(d)"], sort="month(d)")
        assert [r[0] for r in out["rows"]] == months and "could be day or month first" in out["notes"][0]


def test_date_order():
    assert slash_order(["31/12/2023", "1/2/2024"], "mdy") == ("dmy", True)
    assert slash_order(["31/12/2023", "12/31/2023"], "dmy") == ("dmy", False)  # both kinds: not certain
    assert slash_order(["2024-01-01", None], "dmy") is None
    assert to_date("2/28/2024", "mdy") == to_date("2024/02/28") == (2024, 2, 28)


def test_coordinate_columns():
    assert all(map(_is_lat, ("lat", "stop_lat", "StopLat", "LATITUDE", "Latitud", "latitude_wgs84")))
    assert all(map(_is_lon, ("lng", "stop_lon", "Long", "LONGITUDE", "geo_long")))
    assert not any(map(_is_lat, ("flat", "plat", "translation"))) and not any(map(_is_lon, ("salon", "belong")))


async def test_greenwich_is_a_place_but_nought_nought_is_not(engine, monkeypatch):
    monkeypatch.setitem(TABLES, "taxi-1", {"fields": ["lat", "lon"], "rows": [["51.48", "0"], ["0", "0"]]})
    out = await engine.query("taxi-1", near={"latitude": 51.48, "longitude": 0})
    assert out["total_matching"] == 1 and any("1 matching rows have no coordinates" in n for n in out["notes"])


def test_semicolons_between_columns():
    out = read_table('"a;b, c";n\n1;2,5\n'.encode(), False, 5)
    assert out["columns"] == ["a;b, c", "n"] and out["rows"] == [[1, "2,5"]]
