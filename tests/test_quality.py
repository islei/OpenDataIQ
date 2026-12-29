from datetime import date

from opendataiq.quality import freshness, latest_resource_ids
from opendataiq.text import clean_text, coerce, numeric_map, parse_attributes

TODAY = date(2026, 12, 23)


def pkg(freq, *ends, modified=None):
    return {"update_frequency": freq,
            "resources": [{"id": f"r{i}", "period_end": e, "last_modified": modified, "url_type": "upload"} for i, e in enumerate(ends)]}


def test_freshness_levels_for_monthly_data():
    assert freshness(pkg("monthly", "2026-11-30"), TODAY)["status"] == "current"
    overdue = freshness(pkg("monthly", "2026-06-30"), TODAY)
    assert overdue["status"] == "overdue" and "Still the most recent" in overdue["reason"]
    assert freshness(pkg("monthly", "2015-10-31"), TODAY)["status"] == "stale"


def test_freshness_uses_period_not_metadata_modified():
    # Portal syncs bump metadata_modified; the coverage period is what counts.
    p = pkg("annually", "2018-06-30")
    p["metadata_modified"] = "2026-12-23T00:00:00"
    assert freshness(p, TODAY)["status"] == "stale"


def test_freshness_other_schedules():
    assert freshness(pkg("notPlanned", "2015-01-01"), TODAY)["status"] == "static"
    assert freshness(pkg("unknown", "2013-09-30"), TODAY)["status"] == "old"
    assert freshness(pkg("irregular", "2025-01-01"), TODAY)["status"] == "unknown"
    assert freshness(pkg("monthly"), TODAY)["status"] == "unknown"


def test_freshness_falls_back_to_file_date():
    out = freshness(pkg("annually", None, modified="2026-02-01T10:00:00"), TODAY)
    assert out["status"] == "current" and out["data_to"] == "2026-02-01" and "note" in out


def test_latest_resources_handles_ties_and_single_period():
    res = [{"id": "a", "period_end": "2026-04-30"}, {"id": "b", "period_end": "2026-04-30"},
           {"id": "c", "period_end": "2025-04-30"}, {"id": "h", "period_end": "2027-01-01", "historical": "yes"}]
    assert latest_resource_ids(res) == {"a", "b"}
    # Several tables covering one period are not a series: nothing is "older".
    assert latest_resource_ids(res[:2]) == set()


def test_clean_text_removes_markdown_escapes():
    assert clean_text("The Infra\\-Red Traffic Logger \\(TIRTL\\)\n\n \n\nNext") == \
        "The Infra-Red Traffic Logger (TIRTL)\n\nNext"
    assert clean_text("one two three four", 10) == "one two…"


def test_clean_text_removes_html_but_not_comparisons():
    assert clean_text('<p style="color: red">Air &amp; noise in<br>Argyle Square</p><ul><li>One</li></ul>') == \
        "Air & noise in\n\nArgyle Square\n\n- One"
    assert clean_text('Sensor readings <span style="font') == "Sensor readings"
    assert clean_text("speed < 60 and a<b, see <https://example.org/?a=1&copy=2>") == \
        "speed < 60 and a<b, see <https://example.org/?a=1&copy=2>"


def test_clean_text_keeps_single_line_breaks():
    assert clean_text("Fines for:\r\nphones\r\nseatbelts") == "Fines for:\nphones\nseatbelts"


def test_coerce_respects_column_types():
    assert coerce("2024", True) == 2024 and coerce("2.5", None) == 2.5
    assert coerce("3000", False) == "3000"       # postcode column declared CHAR
    assert coerce("0123", None) == "0123"        # leading zero: a code, not a number
    assert coerce("T2012", None) == "T2012" and coerce("", True) is None


def test_attributes_drive_numeric_map():
    attrs = parse_attributes({"attributes": '[{"db_name": "Year", "db_format": "INTEGER"},'
                                            ' {"db_name": "Postcode", "db_format": "CHAR"}]'})
    fields = [{"id": "Year", "type": "text"}, {"id": "Postcode", "type": "text"},
              {"id": "Other", "type": "text"}, {"id": "n", "type": "numeric"}]
    assert numeric_map(fields, attrs) == {"Year": True, "Postcode": False, "Other": None, "n": True}
    assert parse_attributes({"attributes": "not json"}) == {}


def test_attribute_types_with_brackets():
    # A real portal's station patronage table declares "INTEGER()"; a bare-name match missed it.
    attrs = parse_attributes({"attributes": [{"db_name": "Pax", "db_format": "INTEGER()"},
                                             {"db_name": "Cost", "db_format": "decimal(10,2)"},
                                             {"db_name": "Name", "db_format": "VARCHAR(50)"}]})
    fields = [{"id": "Pax", "type": "text"}, {"id": "Cost", "type": "text"}, {"id": "Name", "type": "text"}]
    assert numeric_map(fields, attrs) == {"Pax": True, "Cost": True, "Name": False}

def test_names_for_files_without_one():
    from opendataiq.text import resource_name
    link = "https://x.example/dataset/1/resource/2/download/"
    for r, want in (
        ({"name": "Trees", "url": link + "a-b-c.csv"}, ("Trees", "")),
        ({"url": link + "analyze-boston-data-dictionary_food-licenses.xlsx", "description": "x"},
         ("Analyze boston data dictionary food licenses", "filename")),
        ({"name": " ", "url": link + "Equitable%20Order_2019-20.pdf?x=1"}, ("Equitable Order 2019-20", "filename")),
        ({"url": link + "tmp3i8xx3af.csv", "description": "Codes used by the U.S. census. More text."},
         ("Codes used by the U.S. census", "description")),
        ({"url": "https://x.example/index.html?id=1", "format": "HTML"}, ("Web page", "format")),
        ({"url": link + "untitled-spreadsheet-sheet1.pdf", "format": "PDF"}, ("PDF file", "format")),
        ({"url": link + "f1e13724-284d-478c-b8bc-ef042aa5b70b.csv", "format": "CSV"}, ("CSV file", "format")),
        ({"url": "https://x.example"}, ("", "")),
    ):
        assert resource_name(r) == want


async def test_a_name_that_is_not_the_publishers_is_marked(engine, monkeypatch):
    from conftest import PACKAGES
    monkeypatch.setitem(PACKAGES["patronage"]["resources"][0], "name", None)
    monkeypatch.setitem(PACKAGES["patronage"]["resources"][0], "url", "https://files.example/trips-by-day.csv")
    by_id = {r["id"]: r for r in (await engine.dataset("patronage"))["resources"]}
    assert by_id["pat-2025"]["name"] == "Trips by day" and by_id["pat-2025"]["name_from"] == "filename"
    assert "name_from" not in by_id["pat-2026"]
