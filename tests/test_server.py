"""End-to-end through the MCP protocol with an in-process client; the portal is faked."""
import json

from mcp import Client

from opendataiq.server import create_server

TOOLS = {"ckan_search_datasets", "ckan_get_dataset", "ckan_describe_table", "ckan_list_values", "ckan_query_table",
         "ckan_aggregate_table", "ckan_preview_file", "ckan_show_chart", "ckan_browse_datasets",
         "ckan_show_map", "ckan_manage_portals"}


def payload(result):
    assert not result.is_error, result.content
    return result.structured_content or json.loads(result.content[0].text)


async def test_lists_read_only_tools(engine):
    async with Client(create_server(engine)) as client:
        tools = {t.name: t for t in (await client.list_tools()).tools}
        assert set(tools) == TOOLS
        assert [n for n, t in tools.items() if not t.annotations.read_only_hint] == ["ckan_manage_portals"]


async def test_tools_that_need_an_id_say_where_to_find_one(engine):
    async with Client(create_server(engine)) as client:
        tools = {t.name: t for t in (await client.list_tools()).tools}
    for name in ("ckan_query_table", "ckan_aggregate_table", "ckan_show_chart"):
        assert "ckan_search_datasets" in tools[name].input_schema["properties"]["resource_id"]["description"]


async def test_workflow_over_protocol(engine):
    async with Client(create_server(engine)) as client:
        found = payload(await client.call_tool("ckan_search_datasets", {"query": "patronage"}))
        assert found["datasets"][0]["name"] == "patronage"
        ds = payload(await client.call_tool("ckan_get_dataset", {"name": "patronage"}))
        rid = next(r["id"] for r in ds["resources"] if r.get("latest"))
        rows = payload(await client.call_tool("ckan_query_table", {
            "resource_id": rid, "filters": {"Mode": "Tram"}, "columns": ["Month", "Trips"], "sort": "-Trips"}))
        assert rows["rows"] == [[2, 100], [1, 20]]
        assert rows["source"]["license"] == "CC BY 4.0"


async def test_errors_are_readable_tool_errors(engine):
    async with Client(create_server(engine)) as client:
        r = await client.call_tool("ckan_query_table", {"resource_id": "pat-2026", "filters": {"colour": "red"}})
        assert r.is_error and "Unknown column" in r.content[0].text and "Mode" in r.content[0].text
        r = await client.call_tool("ckan_get_dataset", {"name": "nope"})
        assert r.is_error and "Dataset not found" in r.content[0].text


async def test_instructions_mention_group_scope(fake):
    import httpx
    from conftest import PORTAL

    from opendataiq.client import CkanClient
    from opendataiq.engine import Engine
    eng = Engine(PORTAL, client=CkanClient(PORTAL.api_url, http=httpx.AsyncClient(transport=httpx.MockTransport(fake))), group="transport")
    srv = create_server(eng)
    async with Client(srv) as client:
        assert "'transport' group" in client.instructions


async def test_gaps_are_not_to_be_filled_from_elsewhere(engine):
    async with Client(create_server(engine)) as client:
        assert "Do not switch to a web search" in client.instructions
        for tool, args in (("ckan_preview_file", {"resource_id": "sig-pdf"}),       # a type that can't be read
                           ("ckan_preview_file", {"resource_id": "sig-broken"}),    # damaged
                           ("ckan_preview_file", {"resource_id": "sig-csv"}),       # first rows only
                           ("ckan_query_table", {"resource_id": "sig-csv"}),
                           ("ckan_describe_table", {"resource_id": "sig-csv"}),
                           ("ckan_get_dataset", {"name": "signals"}),
                           ("ckan_search_datasets", {"query": "zzqq"})):
            r = await client.call_tool(tool, args)
            assert "unless the user agrees" in r.content[0].text, (tool, args)
        for tool, args in (("ckan_query_table", {"resource_id": "pat-2026"}), ("ckan_get_dataset", {"name": "patronage"})):
            assert "outside_sources" not in (await client.call_tool(tool, args)).content[0].text


async def test_failed_downloads_say_so_too(engine, fake, monkeypatch):
    from opendataiq.client import PortalError

    async def refused(*a, **k):
        raise PortalError("Download failed with HTTP 403", status=403)
    monkeypatch.setattr(engine.client, "fetch_head", refused)
    async with Client(create_server(engine)) as client:
        r = await client.call_tool("ckan_preview_file", {"resource_id": "sig-csv"})
        text = r.content[0].text
        assert r.is_error and "403" in text and "unless the user agrees" in text
        assert "https://files.example/signals.csv" in text and "attach the file here" in text


async def test_dead_and_wrong_links_are_not_offered_for_attaching(engine, monkeypatch):
    page = await engine.preview("sig-page")
    assert "web page instead of the file" in page["note"] and "next_step" not in page
    from opendataiq.client import PortalError
    from opendataiq.engine import QueryError

    async def gone(*a, **k):
        raise PortalError("Download failed with HTTP 404", status=404)
    monkeypatch.setattr(engine.client, "fetch_head", gone)
    try:
        await engine.preview("sig-csv")
    except QueryError as e:
        assert "no longer" in e.detail["error"] and "attach" not in e.detail["next_step"]
    else:
        raise AssertionError("a missing file did not raise")


async def test_aggregate_over_protocol(engine):
    async with Client(create_server(engine)) as client:
        out = payload(await client.call_tool("ckan_aggregate_table", {
            "resource_id": "pat-2026", "group_by": ["Mode"], "metrics": ["sum(Trips)"],
            "filters": {"Month": {"gte": 2}}}))
        assert out["rows"] == [["Tram", 100], ["Train", 9]] and out["source"]["license"] == "CC BY 4.0"
        assert "ckan_aggregate_table" in client.instructions and '{"gte": 2019}' in client.instructions


async def test_a_portal_that_refuses_access_says_so(engine, monkeypatch):
    from opendataiq.client import PortalError

    async def denied(*a, **k):
        raise PortalError("Access denied", status=403)
    monkeypatch.setattr(engine.client, "action", denied)
    async with Client(create_server(engine)) as client:
        r = await client.call_tool("ckan_describe_table", {"resource_id": "pat-2026"})
        assert r.is_error and "can't sign in" in r.content[0].text


async def test_every_tool_has_a_title_and_says_whether_it_changes_anything(engine):
    async with Client(create_server(engine)) as client:
        for t in (await client.list_tools()).tools:
            assert t.title and t.annotations.title == t.title and t.annotations.destructive_hint is False
