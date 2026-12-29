"""The in-chat map: table rows as points."""
import pytest
from mcp import Client

from opendataiq import mapview
from opendataiq.engine import QueryError
from opendataiq.server import MAP_URI, create_server

HERE = {"latitude": -37.8, "longitude": 145.0, "radius_m": 200}


async def test_rows_near_a_point_are_points_nearest_first(engine):
    out = await engine.map_view("crash-geo", near=HERE, color_by="TYPE")
    assert [f["p"][0] for f in out["features"]] == ["Struck Pedestrian", "Collision with vehicle", "Struck Pedestrian"]
    assert out["map"]["columns"] == ["TYPE", "ACCIDENT_NO", "YEAR", "distance_m"]
    assert out["features"][0]["at"] == [145.0, -37.8002]
    assert out["map"]["groups"] == [{"name": "Struck Pedestrian", "count": 2}, {"name": "Collision with vehicle", "count": 1}]
    assert [f["k"] for f in out["features"]] == [0, 1, 0]
    centre = out["map"]["centre"]
    assert centre["radius_m"] == 200 and "within 200 m of" in out["map"]["subtitle"]
    w, s, e, n = out["map"]["bounds"]  # framed on the circle, not just the points
    assert s < -37.8017 and n > -37.7983 and w < 145.0 < e


async def test_rows_without_coordinates_are_left_off_and_said(engine):
    out = await engine.map_view("crash-geo", filters={"TYPE": "Struck Pedestrian"})
    assert len(out["features"]) == 3 and "1 of the rows shown have no usable coordinates" in out["notes"][-1]
    assert out["map"]["subtitle"] == "Type: Struck Pedestrian" and "groups" not in out["map"]
    out = await engine.map_view("crash-geo", limit=2)
    assert "first 2 of 5" in out["notes"][0]


async def test_tables_without_coordinates(engine):
    with pytest.raises(QueryError, match="No latitude/longitude"):
        await engine.map_view("pat-2026")


def test_groups():
    groups, ks = mapview.groups(list("aaabbcdefg") + [None])
    assert [g["name"] for g in groups] == ["a", "b", "(blank)", "c", "d", "Other"] and groups[-1]["count"] == 3
    assert ks[:3] == [0, 0, 0] and ks[-1] == 2 and ks[-2] == 5


async def test_map_tool_tells_the_model_less_than_the_page(engine):
    async with Client(create_server(engine)) as client:
        tool = next(t for t in (await client.list_tools()).tools if t.name == "ckan_show_map")
        assert tool.meta["ui"]["resourceUri"] == MAP_URI
        page = (await client.read_resource(MAP_URI)).contents[0]
        assert page.meta["ui"]["csp"] == {"resourceDomains": ["https://tile.openstreetmap.org"]}
        assert "<script src" not in page.text and "<link" not in page.text and "innerHTML" not in page.text
        out = await client.call_tool("ckan_show_map", {"resource_id": "crash-geo", "near": HERE})
        assert not out.is_error and len(out.structured_content["features"]) == 3
        told = out.content[0].text
        assert '"features"' not in told and '"rows"' in told and "give the main findings" in told
        bad = await client.call_tool("ckan_show_map", {"resource_id": "pat-2026"})
        assert bad.is_error and "No latitude/longitude" in bad.content[0].text


async def test_coordinates_inside_a_text_column(engine, monkeypatch):
    from conftest import TABLES
    rows = [[n, f"{n} ST\nTOWN, MA 02130\n({lat}, 145.0)" if lat else None, "71106033"]
            for n, lat in (("A", "-37.8010"), ("B", "-37.8002"), ("C", "-37.8100"), ("D", None))]
    monkeypatch.setitem(TABLES, "crash-geo", {"fields": ["NAME", "Location", "XCOORD"], "rows": rows})
    out = await engine.map_view("crash-geo")
    assert len(out["features"]) == 3 and out["map"]["columns"] == ["NAME", "Location", "XCOORD"]
    assert "in the Location column" in out["notes"][0] and "1 of the rows" in out["notes"][-1]
    near = {"latitude": -37.8, "longitude": 145.0, "radius_m": 200}
    out = await engine.map_view("crash-geo", near=near)
    assert [f["p"][0] for f in out["features"]] == ["B", "A"]
    out = await engine.query("crash-geo", near=near, columns=["NAME"])
    assert out["total_matching"] == 2 and "coordinates in the Location column" in " ".join(out["notes"])
    assert (await engine.aggregate("crash-geo", near=near))["rows_aggregated"] == 2
