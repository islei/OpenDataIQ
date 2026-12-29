"""Incomplete periods and the in-chat chart."""
from datetime import date

import pytest
from conftest import TABLES
from mcp import Client

from opendataiq.chart import filter_words, plain, shape
from opendataiq.engine import QueryError
from opendataiq.periods import edge, find_incomplete
from opendataiq.server import CHART_URI, create_server
from opendataiq.text import parse_attributes

TODAY = date(2026, 12, 23)


@pytest.fixture
def daily(monkeypatch):
    dates = ["2024-07-01", "2025-01-15", "2025-06-30", "2025-12-30", "2026-03-31", ""]
    monkeypatch.setitem(TABLES, "taxi-1", {"fields": ["DAY", "KIND"], "rows": [[d, "a"] for d in dates]})


def values(found):
    return [i["value"] for i in found]


def test_part_years_at_both_ends():
    found = find_incomplete({2024: 5, 2025: 9, 2026: 3}, "year", date(2024, 7, 1), date(2026, 4, 29), TODAY)
    assert values(found) == [2024, 2026]
    assert "starts 2024-07-01" in found[0]["reason"] and "ends 2026-04-29" in found[1]["reason"]
    assert find_incomplete({2025: 9}, "year", date(2025, 1, 2), date(2025, 12, 29), TODAY) == []


def test_recent_months_still_filling_in():
    # The real crash table: 2026 holds mostly fatal crashes so far, although its dates run to 29 April.
    rows = {f"2025-{m:02d}": 1300 for m in range(1, 13)} | {"2026-01": 530, "2026-02": 124, "2026-03": 21,
                                                           "2026-04": 28}
    found = find_incomplete(rows, "month", None, date(2026, 4, 29), TODAY)
    assert values(found) == ["2026-01", "2026-02", "2026-03", "2026-04"] and "usual 1,300" in found[0]["reason"]
    # Small counts, long-finished data and one-row-per-month tables are left alone.
    assert find_incomplete({k: v // 100 for k, v in rows.items()}, "month", None, date(2026, 4, 29), TODAY) == []
    assert find_incomplete(rows, "month", None, date(2026, 4, 29), date(2029, 1, 1)) == []
    assert find_incomplete(dict.fromkeys(rows, 1), "month", None, date(2026, 4, 30), TODAY) == []


def test_edges_only_trust_sortable_dates():
    assert edge("31/12/2024", True) is None and edge("", True) is None
    assert edge("2025-12-01", True) == date(2025, 12, 31)  # monthly stamp covers its month
    assert edge("2025-12-01", False) == date(2025, 12, 1)


async def test_aggregate_flags_part_years_from_the_whole_table(engine, daily):
    out = await engine.aggregate("taxi-1", ["year(DAY)"], sort="year(DAY)")
    assert values(out["incomplete"]) == [2024, 2026] and out["incomplete"][0]["column"] == "year(DAY)"
    assert "leave them out of trends" in out["hint"] and "notes" not in out
    # A filter that stops early does not make 2025 look incomplete: the table itself covers it.
    out = await engine.aggregate("taxi-1", ["year(DAY)"], filters={"DAY": "2025-01-15"})
    assert "incomplete" not in out


async def test_year_column_uses_the_stated_period(engine):
    out = await engine.aggregate("pat-2026", ["Year"])  # the resource says it ends 2026-11-30
    assert "incomplete" not in out  # within a month of year end
    assert "incomplete" not in await engine.aggregate("pat-2026", ["Mode"])


async def test_chart_orders_periods_by_date_and_others_by_size(engine, daily):
    out = await engine.chart("taxi-1", "year(DAY)", limit=3)
    assert out["rows"] == [[2024, 1], [2025, 3], [2026, 1]]  # the undated row is not drawn
    out = await engine.chart("taxi-1", "year(DAY)", limit=1)
    assert out["rows"] == [[2026, 1]] and values(out["incomplete"]) == [2026]
    out = await engine.chart("pat-2026", "Mode", metric="sum(Trips)", filters={"Month": {"gte": 1}})
    assert out["rows"] == [["Tram", 120], ["Train", 9]]
    assert out["chart"]["type"] == "bar" and out["chart"]["title"] == "Monthly patronage"
    assert out["chart"]["subtitle"] == "Total trips by mode · Month number: from 1"


async def test_chart_split_puts_time_on_the_axis(engine):
    out = await engine.chart("pat-2026", "Mode", split_by="Month", metric="sum(Trips)")
    assert out["columns"] == ["Mode", "2", "1", "3"] and out["chart"]["stacked"]  # Month is not a full date
    out = await engine.chart("pat-2026", "Mode", split_by="Year", metric="sum(Trips)")
    assert out["columns"] == ["Year", "Tram", "Train"] and out["rows"] == [[2026, 120, 9]]
    assert out["chart"]["subtitle"] == "Total trips by year, split by mode"
    with pytest.raises(QueryError):
        await engine.chart("pat-2026", "Mode", split_by="mode")


def test_shape_fills_gaps_and_folds_small_series():
    s = shape([[2020, 5], [2022, 7], [None, 1]], "year", False, "count", None)
    assert s["rows"] == [[2020, 5], [2021, 0], [2022, 7]] and s["type"] == "line"
    assert "without a usable date" in s["notes"][0]
    s = shape([["2024-11", 5], ["2025-02", 7]], "month", False, "avg(x)", None)
    assert [r[0] for r in s["rows"]] == ["2024-11", "2024-12", "2025-01", "2025-02"] and s["rows"][1][1] is None
    assert len(shape([[201, 1], [2024, 5], [2025, 5]], "year", False, "count", None)["rows"]) == 3  # a mistyped year
    many = [["a", f"s{i}", 10 - i] for i in range(9)]
    s = shape(many, None, True, "count", None)
    assert s["series"] == ["s0", "s1", "s2", "s3", "s4", "Other"] and s["rows"] == [["a", 10, 9, 8, 7, 6, 14]]
    s = shape(many, None, True, "avg(x)", None)  # averages cannot be added up
    assert len(s["series"]) == 6 and "Other" not in s["series"] and not s["stacked"]


def test_plain_labels():
    attrs = parse_attributes({"attributes": [{"db_name": "FUEL", "name": "Vehicle Fuel Type",
                                              "fixed_values": "E = Electric or Hybrid Electric,D = Diesel"}]})
    assert plain("SITE_ID", {}) == plain("Site ID", {}) == "Site ID" and plain("Metropolitan train", {}) == "Metropolitan train"
    assert filter_words("FUEL", ["E", "D"], attrs) == "Vehicle fuel type: Electric or Hybrid Electric or Diesel"
    assert filter_words("YEAR", {"gte": 2019, "lt": 2024}, {}) == "Year: from 2019 before 2024"


async def test_chart_tool_is_linked_to_a_self_contained_view(engine):
    async with Client(create_server(engine)) as client:
        tool = next(t for t in (await client.list_tools()).tools if t.name == "ckan_show_chart")
        assert tool.meta["ui"]["resourceUri"] == CHART_URI
        page = (await client.read_resource(CHART_URI)).contents[0]
        assert page.mime_type == "text/html;profile=mcp-app"
        assert "<script src" not in page.text and "<link" not in page.text and "innerHTML" not in page.text
        out = await client.call_tool("ckan_show_chart", {"resource_id": "pat-2026", "group_by": "Mode"})
        assert not out.is_error and out.structured_content["chart"]["type"] == "bar"
        assert "give the main figures" in out.structured_content["display"]  # this client has no Apps support
        bad = await client.call_tool("ckan_show_chart", {"resource_id": "pat-2026", "group_by": "nope"})
        assert bad.is_error and "Unknown column" in bad.content[0].text
