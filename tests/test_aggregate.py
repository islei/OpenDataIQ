import pytest
from conftest import TABLES

from opendataiq import engine as engine_module
from opendataiq.compute import Range, to_date, to_number
from opendataiq.engine import QueryError


@pytest.fixture
def dated(monkeypatch):
    monkeypatch.setitem(TABLES, "crash-geo", {
        "fields": ["NO", "DATE", "SPEED", "COST", "LATITUDE", "LONGITUDE"],
        "rows": [
            ["1", "2023-12-31", "50 km/hr", "0.1", "-37.8001", "145.0"],
            ["2", "2024-01-01", "80 km/hr", "0.2", "-37.8001", "145.0"],
            ["3", "2024-12-31", "110 km/hr", "1,000", "-37.9", "145.0"],
            ["4", "2025-01-01", "Not known", "<5", "", ""],
            ["5", "", "", "", "-37.8001", "145.0"],
        ]})


async def test_groups_sum_and_rank(engine):
    out = await engine.aggregate("pat-2026", ["mode"], ["sum(trips)", "count", "avg(Trips)"])
    assert out["columns"] == ["Mode", "sum(Trips)", "count", "avg(Trips)"]
    # The blank Trips value counts as a row but not towards the average.
    assert out["rows"] == [["Tram", 120, 2, 60], ["Train", 9, 2, 9]]
    assert out["overall"] == {"sum(Trips)": 129, "count": 4, "avg(Trips)": 43}
    assert out["rows_aggregated"] == 4 and out["source"]["dataset"] == "Monthly patronage"


async def test_overall_only_and_other_metrics(engine):
    out = await engine.aggregate("pat-2026", metrics=["min(Trips)", "max(Trips)", "count_distinct(Postcode)"])
    assert out["overall"] == {"min(Trips)": 9, "max(Trips)": 100, "count_distinct(Postcode)": 2}
    assert "rows" not in out


async def test_group_paging_covers_all_groups_and_keeps_overall(engine):
    first = await engine.aggregate("pat-2026", ["Month"], limit=2, sort="Month")
    rest = await engine.aggregate("pat-2026", ["Month"], limit=2, offset=2, sort="Month")
    assert first["rows"] == [[1, 2], [2, 1]] and first["next_offset"] == 2
    assert rest["rows"] == [[3, 1]] and "next_offset" not in rest
    assert first["overall"] == rest["overall"] == {"count": 4}


async def test_group_by_year_and_month_of_date(engine, dated):
    out = await engine.aggregate("crash-geo", ["year(DATE)"], sort="year(DATE)")
    assert out["rows"] == [[2023, 1], [2024, 2], [2025, 1], [None, 1]]
    out = await engine.aggregate("crash-geo", ["month(DATE)"], filters={"DATE": {"gte": "2024", "lte": 2024}},
                                 sort="month(DATE)")
    assert out["rows"] == [["2024-01", 1], ["2024-12", 1]]


async def test_sum_is_exact_and_reports_suppressed_values(engine, dated):
    out = await engine.aggregate("crash-geo", metrics=["sum(COST)"])
    assert out["overall"] == {"sum(COST)": 1000.3}
    assert "skips 1 values it cannot use, e.g. <5" in out["notes"][0]
    with pytest.raises(QueryError) as e:
        await engine.aggregate("crash-geo", metrics=["sum(SPEED)"])
    assert "no numeric values" in e.value.detail["error"]


async def test_first_and_last_dates(engine, dated, monkeypatch):
    out = await engine.aggregate("crash-geo", metrics=["min(DATE)", "max(DATE)"])
    assert out["overall"] == {"min(DATE)": "2023-12-31", "max(DATE)": "2025-01-01"}
    monkeypatch.setitem(TABLES, "crash-geo", {"fields": ["DATE"], "rows": [["2/01/2024"], ["31/12/2023"], ["n/a"]]})
    out = await engine.aggregate("crash-geo", metrics=["min(DATE)", "max(DATE)"])
    assert out["overall"] == {"min(DATE)": "31/12/2023", "max(DATE)": "2/01/2024"}  # by date, not by text
    with pytest.raises(QueryError) as e:
        await engine.chart("crash-geo", "DATE", metric="max(DATE)")
    assert "cannot be drawn" in e.value.detail["error"]


async def test_aggregate_with_near(engine, dated):
    out = await engine.aggregate("crash-geo", metrics=["count"],
                                 near={"latitude": -37.8, "longitude": 145.0, "radius_m": 100})
    assert out["overall"] == {"count": 3}
    assert any("1 matching rows have no coordinates" in n for n in out["notes"])


async def test_query_range_filters(engine, dated):
    out = await engine.query("crash-geo", filters={"DATE": {"gte": "2024-01-01", "lt": "2025-01-01"}},
                             columns=["NO"], sort="NO desc")
    assert out["rows"] == [[3], [2]] and out["total_matching"] == 2 and out["columns"] == ["NO"]
    out = await engine.query("crash-geo", filters={"SPEED": {"gte": 80}}, columns=["NO"])
    assert out["rows"] == [[2], [3]]
    assert any("Not known" in n for n in out["notes"]) and any("blank" in n for n in out["notes"])


async def test_range_combines_with_exact_filter_and_pages(engine):
    out = await engine.query("pat-2026", filters={"Mode": "Tram", "Trips": {"gt": 9}}, columns=["Trips"], limit=1)
    assert out["total_matching"] == 2 and out["rows"] == [[20]] and out["next_offset"] == 1


async def test_bad_ranges_and_metrics_are_explained(engine):
    for bad in ({"Trips": {"above": 5}}, {"Trips": {}}, {"Trips": {"gte": "lots"}}, {"Mode": {"gte": 5}}):
        with pytest.raises(QueryError):
            await engine.query("pat-2026", filters=bad)
    with pytest.raises(QueryError) as e:
        await engine.aggregate("pat-2026", metrics=["median(Trips)"])
    assert "avg(column)" in e.value.detail["error"]
    with pytest.raises(QueryError):
        await engine.aggregate("pat-2026", ["nope"])


async def test_reads_every_page_and_refuses_partial_totals(engine, monkeypatch):
    monkeypatch.setattr(engine_module, "PAGE_LIMIT", 1)
    assert (await engine.aggregate("pat-2026", metrics=["sum(Trips)"]))["overall"] == {"sum(Trips)": 129}
    monkeypatch.setattr(engine_module, "AGGREGATE_LIMIT", 3)
    with pytest.raises(QueryError) as e:
        await engine.aggregate("pat-2026")
    assert "4 rows match" in e.value.detail["error"]
    monkeypatch.setattr(engine_module, "SCAN_LIMIT", 2)
    out = await engine.query("pat-2026", filters={"Trips": {"gt": 0}})
    assert out["partial"] is True and out["total_matching"] == 2


def test_parsing():
    assert to_date("1/02/2024") == (2024, 2, 1) and to_date("2024-02-30") is None and to_date("31/31/2024") is None
    assert to_date("2024-07-01T10:00:00") == (2024, 7, 1)
    assert to_number("-$1,234.50") == -1234.5 and to_number("80 km/hr") is None and to_number("3-5") is None
    assert Range("d", {"lte": "2024-06"}).matches("2024-06-30") and not Range("d", {"gt": 2024}).matches("2024-06-30")
