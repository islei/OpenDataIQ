import pytest

from opendataiq.engine import QueryError


async def test_search_flags_freshness_and_demotes_stale(engine):
    out = await engine.search("")
    names = [d["name"] for d in out["datasets"]]
    assert names[-1] == "taxi"  # stale dataset moved to the end of the page
    by_name = {d["name"]: d for d in out["datasets"]}
    assert by_name["patronage"]["freshness"]["status"] == "current"
    assert by_name["patronage"]["queryable_resources"] == 3
    assert by_name["taxi"]["freshness"]["status"] == "stale"
    assert by_name["patronage"]["publisher"] == "Department of Transport and Planning"


async def test_search_builds_filter_query(engine, fake):
    await engine.search("trips", group="transport", organization="city-of-melbourne", res_format="csv")
    params = fake.calls[-1][1]
    assert params["fq"] == '+groups:"transport" +organization:"city-of-melbourne" +res_format:("csv" OR "CSV" OR "Csv")'
    await engine.search("trips", group="all")
    assert "fq" not in fake.calls[-1][1]


async def test_dataset_marks_latest_and_historical(engine):
    out = await engine.dataset("https://data.example/dataset/patronage")
    res = {r["id"]: r for r in out["resources"]}
    assert res["pat-2026"].get("latest") and not res["pat-2025"].get("latest")
    assert res["pat-old"]["historical"] and not res["pat-old"].get("latest")
    assert res["pat-xlsx"]["queryable"] is False
    assert out["description"] == "About Monthly patronage. Includes *all* modes."
    assert out["url"] == "https://data.example/dataset/patronage"


async def test_unknown_dataset_is_explained(engine):
    with pytest.raises(QueryError) as e:
        await engine.dataset("nope")
    assert e.value.detail["error"] == "Dataset not found"


async def test_describe_resource_types_and_definitions(engine):
    out = await engine.describe_resource("pat-2026", sample=2)
    cols = {c["name"]: c for c in out["columns"]}
    assert cols["Year"]["type"] == "number" and cols["Year"]["definition"] == "The calendar year"
    assert cols["Month"]["label"] == "Month number" and cols["Month"]["allowed_values"] == ["1", "2", "3"]
    assert cols["Postcode"]["type"] == "text"
    assert cols["Trips"]["definition"] == "Boardings - all modes"
    assert out["total_rows"] == 4
    assert out["sample"]["rows"][0] == [2026, 1, "3000", 20, "Tram"]


async def test_query_sorts_text_numbers_numerically(engine):
    out = await engine.query("pat-2026", columns=["month", "Trips"], sort="Trips desc")
    # Datastore text sort would give "9" > "20" > "100"; blanks go last.
    assert out["rows"] == [[2, 100], [1, 20], [3, 9], [1, None]]
    assert out["columns"] == ["Month", "Trips"]


async def test_query_filters_and_paging(engine, fake):
    out = await engine.query("pat-2026", filters={"Year": 2026.0, "Mode": ["Tram"]}, limit=1)
    assert out["total_matching"] == 2 and out["returned"] == 1 and out["next_offset"] == 1
    sent = [p for a, p in fake.calls if a == "datastore_search"][-1]
    assert sent["filters"] == '{"Year": "2026", "Mode": ["Tram"]}'
    assert out["source"]["dataset"] == "Monthly patronage"
    assert out["source"]["period"] == ["2026-01-01", "2026-11-30"]
    assert "newer_resource_available" not in out["source"]


async def test_query_on_older_resource_points_to_newer(engine):
    out = await engine.query("pat-2025", limit=1)
    assert out["source"]["newer_resource_available"] == ["pat-2026"]


async def test_query_no_match_explains_exact_filters(engine):
    out = await engine.query("pat-2026", filters={"Mode": "tram"})
    assert out["total_matching"] == 0 and "case-sensitive" in out["notes"][0]


async def test_unknown_column_lists_available(engine):
    with pytest.raises(QueryError) as e:
        await engine.query("pat-2026", filters={"mode_of_transport": "Tram"})
    assert e.value.detail["available"] == ["Year", "Month", "Postcode", "Trips", "Mode"]


async def test_not_queryable_resource(engine):
    with pytest.raises(QueryError) as e:
        await engine.query("pat-xlsx")
    assert e.value.detail["download_url"] == "https://files.example/p.xlsx"


async def test_list_values_scans_despite_broken_distinct(engine):
    out = await engine.list_values("pat-2026", "Trips")
    assert out["values"] == ["9", "20", "100", ""]  # all values, numeric order, raw text kept for filters
    out = await engine.list_values("pat-2026", "mode", search="TRA")
    assert out["values"] == ["Train", "Tram"] and "partial" not in out


async def test_preview_csv_file(engine):
    out = await engine.preview("sig-csv")
    assert out["columns"] == ["site_id", "name", "lanes"]
    assert out["rows"] == [["001", "Bourke St", 4], [2, "Swanston St", 2.5]]
    assert out["note"] == "Whole file shown."
    assert out["source"]["publisher"] == "Department of Transport and Planning"


async def test_preview_zip_labelled_csv(engine):
    out = await engine.preview("sig-zip")
    assert out["file"] == "b/data.csv" and out["columns"] == ["id", "name"] and out["rows"] == [[1, "A"], [2, "B"]]
    assert [(f["name"], f["can_preview"]) for f in out["files"]] == [("b/data.csv", True), ("readme.pdf", False)]


async def test_preview_zip_fetches_only_the_parts_it_needs(engine, fake):
    out = await engine.preview("sig-big", file="day2.csv")
    assert out["rows"] == [[2, "B"]] and out["total_files"] == 6
    assert sum(fake.ranged) < 1_000_000  # of a file over 6 MB


async def test_preview_zip_members(engine):
    book = await engine.preview("sig-big", file="book.xlsx", sheet="Primary")
    assert book["sheets"][1]["rows"][0] == ["Average class sizes", None, None] and "more_rows" in book["note"]
    week = (await engine.preview("sig-big", file="week.zip"))["inside"]
    assert week["file"] == "inner.csv" and week["rows"] == [[9]]
    deep = (await engine.preview("sig-big", file="week.zip > deep.zip"))["inside"]
    assert deep["problem"] == "not a CSV or Excel file"
    assert (await engine.preview("sig-big", file="a/noise.bin"))["problem"] == "not a CSV or Excel file"
    for wrong in ("nope.csv", "week.zip > nope.csv"):
        with pytest.raises(QueryError) as e:
            await engine.preview("sig-big", file=wrong)
        assert e.value.detail["files"]


async def test_preview_zip_without_tables_or_partial_downloads(engine, fake, monkeypatch):
    assert "no rows to show" in (await engine.preview("sig-shp"))["note"]
    fake.ranges = False
    assert (await engine.preview("sig-big", file="day1.csv"))["rows"] == [[1, "A"]]
    from opendataiq import engine as module
    monkeypatch.setattr(module, "WORKBOOK_BYTES", 1_000_000)
    engine._files = module.Cache(60, 1)  # forget the ZIP
    assert "only sends it whole" in (await engine.preview("sig-big"))["problem"]


def test_zip_limits(monkeypatch):
    import io

    from conftest import _zip

    from opendataiq import archive
    monkeypatch.setattr(archive, "MEMBER_BYTES", 1000)
    bomb = _zip({"bomb.xlsx": b"0" * 5_000_000, "small.csv": "a\n1\n"})
    assert archive.read_zip(io.BytesIO(bomb), 5)["file"] == "small.csv"  # not the one that is too large
    out = archive.read_zip(io.BytesIO(bomb), 5, "bomb.xlsx")
    assert out["problem"] == "too large to preview"
    with pytest.raises(archive.NotReadable):
        archive.read_zip(io.BytesIO(b"PK\x03\x04 broken"), 5)


async def test_preview_old_mac_line_breaks(engine):
    out = await engine.preview("sig-mac")
    assert out["columns"] == ["id", "name"] and out["rows"] == [[1, "Bourke St"], [2, "Swanston St"]]


async def test_dataset_gives_file_sizes_when_known(engine):
    files = {r["id"]: r for r in (await engine.dataset("signals"))["resources"]}
    assert files["sig-zip"]["size"] == 2048
    assert "size" not in files["sig-mac"] and "size" not in files["sig-csv"]


async def test_preview_other_formats_link_only(engine):
    out = await engine.preview("sig-pdf")
    assert "files only" in out["note"] and out["download_url"].endswith(".pdf")


async def test_preview_workbook_keeps_the_layout(engine):
    out = await engine.preview("pat-xlsx")
    assert [s["name"] for s in out["sheets"]] == ["Info", "Primary", "Blank"] and "1 sheet(s)" in out["note"]
    assert out["sheets"][0] == {"name": "Info", "columns": ["B"], "row_numbers": [3], "rows": [["Class sizes"]],
                                "more_rows": False, "total_rows": 1}
    primary = out["sheets"][1]
    assert primary["columns"] == ["A", "C", "D"] and primary["row_numbers"] == [2, 4, 5, 6]
    assert primary["rows"][1:] == [["Year", "Size", "Share"], ["2024-02-01", 21.9, "25.3%"], ["2023-02-01", 22, "25%"]]
    assert out["sheets"][2]["rows"] == []


async def test_preview_workbook_one_sheet_and_row_limit(engine):
    out = await engine.preview("pat-xlsx", rows=2, sheet="Primary")
    assert "rows" not in out["sheets"][0]
    assert out["sheets"][1]["row_numbers"] == [2, 4] and out["sheets"][1]["more_rows"] is True
    with pytest.raises(QueryError) as e:
        await engine.preview("pat-xlsx", sheet="Nope")
    assert e.value.detail["sheets"] == ["Info", "Primary", "Blank"]


async def test_preview_workbook_explains_what_it_cannot_read(engine):
    assert "damaged" in (await engine.preview("sig-broken"))["note"]
    assert "XML format" in (await engine.preview("sig-xml"))["note"]
    assert "a web page" in (await engine.preview("sig-page"))["note"]


async def test_preview_older_excel_format(engine):
    out = await engine.preview("sig-xls")
    assert [s["name"] for s in out["sheets"]] == ["Info", "Houses", "Blank"] and "1 sheet(s)" in out["note"]
    houses = out["sheets"][1]
    assert houses["columns"] == ["A", "C", "D"] and houses["row_numbers"] == [2, 4, 5, 6]
    assert houses["rows"][2:] == [["2024-03-31", 650000, "2.53%"], ["2023-12-31", 640000.5, "-1%"]]


def test_large_workbooks_list_later_sheets_by_name(monkeypatch):
    from conftest import _workbook

    from opendataiq import workbook
    monkeypatch.setattr(workbook, "MAX_CELLS", 1)
    assert ["rows" in s for s in workbook.read_workbook(_workbook(), 20)["sheets"]] == [True, False, False]
    for bad in (b"PK\x03\x04 broken", b"PK"):
        with pytest.raises(workbook.NotReadable):
            workbook.read_workbook(bad, 5)


NEAR = {"latitude": -37.8, "longitude": 145.0, "radius_m": 200}


async def test_near_returns_rows_within_radius_nearest_first(engine):
    out = await engine.query("crash-geo", columns=["ACCIDENT_NO", "TYPE"], near=NEAR)
    assert out["total_matching"] == 3
    assert out["columns"] == ["ACCIDENT_NO", "TYPE", "distance_m"]
    assert [r[0] for r in out["rows"]] == ["A2", "A3", "A1"]
    assert 20 <= out["rows"][0][2] <= 25 and 105 <= out["rows"][2][2] <= 115
    assert any("1 matching rows have no coordinates" in n for n in out["notes"])
    assert any("LATITUDE/LONGITUDE" in n for n in out["notes"])


async def test_near_combines_with_exact_filters_and_sort(engine):
    out = await engine.query("crash-geo", filters={"TYPE": "Struck Pedestrian"}, columns=["ACCIDENT_NO", "YEAR"],
                             near=NEAR, sort="YEAR desc")
    assert out["rows"] == [["A2", 2025, 22], ["A1", 2024, 111]]


async def test_near_pages(engine):
    first = await engine.query("crash-geo", columns=["ACCIDENT_NO"], near=NEAR, limit=2)
    assert [r[0] for r in first["rows"]] == ["A2", "A3"] and first["next_offset"] == 2
    rest = await engine.query("crash-geo", columns=["ACCIDENT_NO"], near=NEAR, limit=2, offset=2)
    assert [r[0] for r in rest["rows"]] == ["A1"] and "next_offset" not in rest


async def test_near_explains_missing_coordinates_and_bad_input(engine):
    with pytest.raises(QueryError) as err:
        await engine.query("pat-2026", near=NEAR)
    assert "No latitude/longitude columns" in err.value.detail["error"]
    with pytest.raises(QueryError):
        await engine.query("crash-geo", near={"latitude": "here"})
    with pytest.raises(QueryError):
        await engine.query("crash-geo", near={**NEAR, "radius_m": 10_000_000})


async def test_near_column_override(engine):
    out = await engine.query("crash-geo", columns=["ACCIDENT_NO"],
                             near={**NEAR, "lat_column": "latitude", "lon_column": "longitude"})
    assert out["total_matching"] == 3


def test_resource_id_from_links():
    from opendataiq.catalog import resource_id_from
    rid = "5df1f373-0c90-48f5-80e1-7b2a35507134"
    assert resource_id_from(rid) == rid
    assert resource_id_from(f"https://data.example/dataset/bb77800e-1857-4edc-bf9e-e188437a1c8e"
                            f"/resource/{rid}/download/victorian_road_crash_data.csv") == rid
    assert resource_id_from(f"https://data.example/en/dataset/crashes/resource/{rid}") == rid
    assert resource_id_from(f"https://data.example/api/3/action/datastore_search?resource_id={rid}"
                            "&limit=5") == rid
    assert resource_id_from("pat-2026") == "pat-2026"


async def test_dataset_from_a_link_under_a_path(engine):
    ds = await engine.dataset("https://data.example/data/en/dataset/patronage?x=1")
    assert ds["name"] == "patronage"


async def test_pages_of_a_sorted_table_neither_repeat_nor_skip_rows(engine):
    pages = [(await engine.query("crash-geo", sort="TYPE desc", limit=2, offset=o))["rows"] for o in (0, 2, 4)]
    assert sorted(r[0] for page in pages for r in page) == ["A1", "A2", "A3", "A4", "A5"]


async def test_says_when_numbers_are_sorted_as_text(engine, fake, monkeypatch):
    assert "sorted_as_text" not in await engine.query("pat-2026", sort="Trips")
    assert not any("sorts_as_text" in c for c in (await engine.describe_resource("pat-2026"))["columns"])
    monkeypatch.setattr("opendataiq.engine.LOCAL_SORT_LIMIT", 3)
    assert (await engine.query("pat-2026", sort="Trips"))["sorted_as_text"]
    assert fake.calls[-1][1]["sort"] == '"Trips", "_id"'  # equal values keep one order across pages
    flagged = [c["name"] for c in (await engine.describe_resource("pat-2026"))["columns"] if c.get("sorts_as_text")]
    assert flagged == ["Year", "Month", "Trips"]  # not Postcode, a code


async def test_empty_table_falls_back_to_its_file(engine):
    assert "ckan_preview_file" in (await engine.describe_resource("sig-empty"))["hint"]
    assert "ckan_preview_file" in (await engine.query("sig-empty"))["notes"][0]
    out = await engine.preview("sig-empty")
    assert out["columns"] == ["site_id", "name", "lanes"] and len(out["rows"]) == 2


async def test_pages_through_a_csv_without_fetching_it_again(engine, fake, monkeypatch):
    from conftest import FILES
    url = "https://files.example/signals.csv"
    monkeypatch.setitem(FILES, url, "id,name\n" + "".join(f"{i},row {i}\n" for i in range(1, 121)))
    first = await engine.preview("sig-csv", rows=50)
    assert first["total_rows"] == 120 and first["next_offset"] == 50
    monkeypatch.setitem(FILES, url, "gone")
    last = await engine.preview("sig-csv", rows=50, offset=100)
    assert [r[0] for r in last["rows"]] == list(range(101, 121)) and "next_offset" not in last
    assert (await engine.preview("sig-csv", rows=50, offset=500))["rows"] == []


async def test_a_long_csv_says_how_far_it_can_be_read(engine, monkeypatch):
    from conftest import FILES
    monkeypatch.setitem(FILES, "https://files.example/signals.csv", "id\n" + "".join(f"{i:04}\n" for i in range(1000)))
    monkeypatch.setattr("opendataiq.engine.PREVIEW_BYTES", 500)
    monkeypatch.setattr("opendataiq.engine.PAGED_BYTES", 2503)
    first = await engine.preview("sig-csv", rows=50)
    assert first["next_offset"] == 50 and not {"total_rows", "reachable_rows"} & set(first)
    page = await engine.preview("sig-csv", rows=50, offset=450)
    assert page["reachable_rows"] == 500 and "next_offset" not in page and "total_rows" not in page


async def test_pages_through_a_sheet(engine, monkeypatch):
    out = await engine.preview("pat-xlsx", rows=2, sheet="Primary", offset=2)
    sheet = next(s for s in out["sheets"] if s["name"] == "Primary")
    assert sheet["row_numbers"] == [5, 6] and sheet["total_rows"] == 4 and "next_offset" not in sheet
    monkeypatch.setattr("opendataiq.workbook._open_new", None)  # the sheet is kept, so not opened again
    again = await engine.preview("pat-xlsx", rows=2, sheet="Primary")
    assert next(s for s in again["sheets"] if s["name"] == "Primary")["next_offset"] == 2


async def test_paging_a_workbook_needs_a_sheet(engine):
    with pytest.raises(QueryError) as e:
        await engine.preview("pat-xlsx", offset=20)
    assert e.value.detail["sheets"] == ["Info", "Primary", "Blank"]


async def test_pages_through_files_in_a_zip(engine, fake):
    first = await engine.preview("sig-big", file="book.xlsx", sheet="Primary", rows=2)
    fetched = len(fake.ranged)
    more = await engine.preview("sig-big", file="book.xlsx", sheet="Primary", rows=2, offset=2)
    assert len(fake.ranged) == fetched
    pick = lambda o: next(s for s in o["sheets"] if s["name"] == "Primary")["row_numbers"]
    assert pick(first) + pick(more) == [2, 4, 5, 6]


async def test_a_kept_zip_can_still_fetch_more_parts(engine, fake):
    await engine.preview("sig-big", file="week.zip")      # near the end, so little is fetched
    engine._files.get("zip https://files.example/big.zip")._parts[1:] = []
    fetched = len(fake.ranged)
    assert (await engine.preview("sig-big", file="day1.csv"))["rows"] == [[1, "A"]]
    assert len(fake.ranged) > fetched
