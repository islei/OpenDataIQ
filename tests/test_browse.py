"""The dataset explorer: its data, and the tool that opens it."""
import json

import httpx
from conftest import PORTAL
from mcp import Client

from opendataiq.client import CkanClient
from opendataiq.engine import Engine
from opendataiq.server import BROWSE_URI, create_server


async def test_opens_on_topics_with_counts(engine, fake):
    out = await engine.browse()
    assert out["view"] == "topics" and out["total"] == 8
    assert out["topics"] == [{"id": "spatial-data", "title": "Spatial-Data", "count": 4},
                             {"id": "transport", "title": "Transport", "count": 4}]
    assert out["topics_are"] == "group" and out["popular"] == [{"title": "transport", "query": 'tags:"transport"'}]
    assert fake.calls[-1][1]["rows"] == "0"


async def test_results_carry_filters(engine, fake):
    out = await engine.browse("patronage", organization="dtp", res_format="csv", offset=0)
    assert out["view"] == "results" and out["query"] == "patronage"
    assert out["datasets"][0]["name"] == "patronage"
    assert out["publishers"][0]["title"] == "Department of Transport and Planning"
    assert {f["id"] for f in out["formats"]} == {"CSV", "XLSX"}
    assert fake.calls[-1][1]["fq"] == '+organization:"dtp" +res_format:("csv" OR "CSV" OR "Csv")'


async def test_topic_has_its_title(engine):
    out = await engine.browse(group="transport")
    assert out["view"] == "results" and out["group"] == "transport" and out["group_title"] == "Transport"


async def test_default_group_opens_that_topic_and_all_widens(fake):
    client = CkanClient(PORTAL.api_url, http=httpx.AsyncClient(transport=httpx.MockTransport(fake)))
    eng = Engine(PORTAL, client=client, group="transport")
    assert (await eng.browse())["group"] == "transport"
    assert (await eng.browse(group="all"))["view"] == "topics"


async def test_search_answer_has_no_explorer_extras(engine):
    assert not {"publishers", "formats", "view"} & set(await engine.search("patronage"))


async def test_tool_is_bound_to_its_page(engine):
    async with Client(create_server(engine)) as client:
        tool = next(t for t in (await client.list_tools()).tools if t.name == "ckan_browse_datasets")
        assert tool.meta["ui"] == {"resourceUri": BROWSE_URI, "visibility": ["model", "app"]}
        page = (await client.read_resource(BROWSE_URI)).contents[0]
        assert page.mime_type == "text/html;profile=mcp-app" and "ckan_browse_datasets" in page.text
        result = await client.call_tool("ckan_browse_datasets", {})
        assert not result.is_error
        out = result.structured_content or json.loads(result.content[0].text)
        assert "summarise" in out["display"]  # this client did not offer to show apps
