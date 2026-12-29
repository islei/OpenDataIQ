"""Several portals: the user's list, its file, choosing between them and searching them all."""
import asyncio
import json
from dataclasses import replace

import httpx
import pytest
from conftest import PORTAL, TODAY, FakeCkan
from mcp import Client
from mcp.client.extension import ClientExtension

from opendataiq.client import CkanClient, PortalError
from opendataiq.engine import Engine, QueryError
from opendataiq.hub import Hub
from opendataiq.portals import ConfigError, Portal, check, get_portal, look_up
from opendataiq.server import create_server
from opendataiq.store import PortalStore

A = replace(PORTAL, name="Alpha", datasets=8)
B = Portal("Beta", "https://b.example/data/api/3/action", "https://www.b.example/data", 8)


def make(portal):
    fake = FakeCkan()
    e = Engine(portal, client=CkanClient(portal.api_url, http=httpx.AsyncClient(transport=httpx.MockTransport(fake))),
               group="", today=TODAY)
    e.fake = fake
    return e


@pytest.fixture
def hub():
    return Hub.of(make(A), make(B))


@pytest.fixture
def file(tmp_path):
    return tmp_path / "deep" / "portals.json"


def fake_check(url, http=None, only=False):
    p = get_portal(url, only)
    if "bad" in p.id:
        raise ConfigError("No CKAN portal was found")
    return replace(p, name=f"Portal {p.id}", datasets=5)


# ---------------------------------------------------------------- choosing
async def test_a_table_needs_its_portal_when_there_are_several(hub):
    with pytest.raises(QueryError) as e:
        hub.pick(None)
    assert [p["id"] for p in e.value.detail["portals"]] == ["data.example", "b.example/data"]
    for want in ("b.example/data", "BETA", "https://b.example/data/dataset/x", " B.example/data "):
        assert hub.pick(want).portal is B
    assert hub.pick(None, "https://www.b.example/data/en/dataset/patronage").portal is B  # a link says it
    with pytest.raises(QueryError):
        hub.pick(None, "https://b.example/database/x")  # another site under a similar address
    with pytest.raises(QueryError, match="not on the user's list"):
        hub.pick("https://evil.example")
    assert Hub.of(make(A)).pick(None).portal is A


async def test_answers_say_where_they_are_from(hub):
    out = await hub.on("Beta", lambda e: e.query("pat-2026", limit=1))
    assert out["portal_id"] == "b.example/data" and out["source"]["portal"] == "Beta"
    assert not hub.engine("data.example").fake.calls


async def test_search_covers_every_portal(hub):
    out = await hub.search(None, "patronage", None, None, None, 10, 0)
    assert [(d["portal"], d["name"]) for d in out["datasets"]] == [("Alpha", "patronage"), ("Beta", "patronage")]
    assert out["total"] == 2 and "not_searched" not in out
    one = await hub.search("beta", "patronage", None, None, None, 10, 0)
    assert one["portal"] == "Beta" and one["total"] == 1
    with pytest.raises(QueryError, match="belong to one portal"):
        await hub.search("all", "", "transport", None, None, 10, 0)


async def test_pages_of_all_portals_neither_repeat_nor_skip(hub):
    seen, offset = [], 0
    while offset is not None:
        out = await hub.search(None, "", None, None, None, 6, offset)
        seen += [(d["portal_id"], d["name"]) for d in out["datasets"]]
        offset = out.get("next_offset")
    assert len(seen) == len(set(seen)) == out["total"] == 16 and out["pages"] == 3


async def test_a_portal_that_is_down_is_named(hub, monkeypatch):
    async def down(*a, **k):
        raise PortalError("Could not reach the portal")
    monkeypatch.setattr(hub.engine("data.example").client, "action", down)
    out = await hub.search(None, "patronage", None, None, None, 10, 0)
    assert out["not_searched"] == [{"id": "data.example", "name": "Alpha"}] and out["returned"] == 1

    async def slow(*a, **k):
        await asyncio.sleep(5)
    monkeypatch.setattr(hub.engine("data.example").client, "action", slow)
    monkeypatch.setattr("opendataiq.hub.ALL_TIMEOUT", 0.05)
    assert (await hub.search(None, "patronage", None, None, None, 10, 0))["not_searched"]


async def test_languages_do_not_mix(monkeypatch):
    from conftest import PACKAGES
    monkeypatch.setitem(PACKAGES["patronage"], "title", {"en": "Trips", "fr": "Trajets"})
    hub = Hub.of(make(A), make(replace(B, language="fr")))
    out = await hub.search(None, "patronage", None, None, None, 10, 0)
    assert [d["title"] for d in out["datasets"]] == ["Trips", "Trajets"]
    assert (await hub.on("alpha", lambda e: e.dataset("patronage")))["title"] == "Trips"


# ---------------------------------------------------------------- the explorer
async def test_explorer_opens_on_the_default_portal(hub):
    out = await hub.browse(None, "", None, None, None, 0)
    assert out["view"] == "topics" and out["portal"] == "Alpha" and [p["id"] for p in out["my_portals"]] == \
        ["data.example", "b.example/data"]
    await hub.manage("default", "b.example/data")
    assert (await hub.browse(None, "", None, None, None, 0))["portal"] == "Beta"
    every = await hub.browse("all", "", "all", None, None, 0)
    assert every["topics_are"] == "portal" and [t["title"] for t in every["topics"]] == ["Alpha", "Beta"]
    found = await hub.browse("all", "patronage", "all", None, "csv", 0)
    assert found["view"] == "results" and {f["title"]: f["count"] for f in found["formats"]}["CSV"] == 2


async def test_explorer_without_portals(file):
    hub = Hub(PortalStore([], file), make, fake_check)
    assert (await hub.browse(None, "", None, None, None, 0)) == {"view": "portals", "my_portals": []}
    with pytest.raises(QueryError, match="No portals"):
        await hub.search(None, "x", None, None, None, 10, 0)


async def test_adding_and_removing(file):
    hub = Hub(PortalStore([A], file), make, fake_check)
    seen = await hub.manage("check", "c.example/dataset/trees")
    assert seen["found"]["name"] == "Portal c.example" and not seen["found"]["listed"] and len(seen["my_portals"]) == 1
    assert not file.exists()  # checking changes nothing
    await hub.manage("add", "c.example")
    assert [p.name for p in PortalStore([A], file).all().values()] == ["Alpha", "Portal c.example"]
    assert "already" in (await hub.manage("add", "https://C.example/"))["problem"]
    assert "No CKAN portal" in (await hub.manage("add", "bad.example"))["problem"]
    await hub.manage("remove", "data.example")  # from the settings: it stays off the list after a restart
    assert list(PortalStore([A], file).all()) == ["c.example"]
    with pytest.raises(QueryError):
        hub.pick("data.example")
    await hub.manage("add", "data.example")
    assert list(PortalStore([A], file).all()) == ["data.example", "c.example"]
    assert "not on the list" in (await hub.manage("remove", "nope.example"))["problem"]


async def test_renaming(file):
    hub = Hub(PortalStore([A], file), make, fake_check)
    await hub.manage("add", "c.example")
    engine = hub.pick("data.example")
    out = await hub.manage("rename", "data.example", "  My\n\u2068 data ")
    assert out["my_portals"][0]["name"] == "My data" and out["my_portals"][0]["own_name"] == "Alpha"
    assert "own_name" not in out["my_portals"][1]
    assert hub.pick("my data") is engine  # its cache is kept
    answer = await hub.on("my data", lambda e: e.query("pat-2026", limit=1))
    assert answer["portal"] == answer["source"]["portal"] == "My data"
    assert PortalStore([replace(A, name="New title")], file).all()["data.example"].name == "My data"  # after a restart
    for taken in ("MY DATA", "data.example", "all"):
        assert "taken" in (await hub.manage("rename", "c.example", taken))["problem"]
    assert "not on the list" in (await hub.manage("rename", "nope.example", "x"))["problem"]
    await hub.manage("remove", "data.example")
    assert (await hub.manage("add", "data.example"))["found"]["name"] == "My data"
    back = await hub.manage("rename", "data.example", " ")
    assert back["my_portals"][0]["name"] == "Alpha" and "own_name" not in back["my_portals"][0]


async def test_another_copy_of_the_server_sees_a_new_name(file):
    first, second = (Hub(PortalStore([A], file), make, fake_check) for _ in range(2))
    second.pick("alpha")
    await first.manage("rename", "data.example", "Trees")
    assert second.pick("trees").portal.name == "Trees"


async def test_another_copy_of_the_server_sees_changes(file):
    first, second = PortalStore([A], file), PortalStore([A], file)
    first.add(get_portal("c.example", False))
    assert "c.example" in second.all()
    second.add(get_portal("d.example", False))
    assert list(first.all()) == ["data.example", "c.example", "d.example"]


def test_a_damaged_file_is_kept_aside(file):
    file.parent.mkdir()
    file.write_text("{oops", encoding="utf-8")
    store = PortalStore([A], file)
    assert list(store.all()) == ["data.example"] and file.with_suffix(".unreadable.json").read_text() == "{oops"
    store.add(get_portal("c.example", False))
    assert "c.example" in PortalStore([], file).all()


# ---------------------------------------------------------------- settings of each portal
def test_a_plain_value_is_for_the_only_portal(monkeypatch):
    monkeypatch.setenv("CKAN_GROUP", "health")
    assert get_portal("a.example", only=True).group == "health"
    assert get_portal("b.example", only=False).group == ""  # one of several, or added later: whose group is it?
    monkeypatch.setenv("CKAN_GROUP", "a.example=health, https://b.example/data = parks")
    groups = [get_portal(u, only=False).group for u in ("a.example", "https://b.example/data", "b.example", "c.example")]
    assert groups == ["health", "parks", "", ""]


def test_settings_for_all_or_one(monkeypatch):
    monkeypatch.setenv("CKAN_DATE_ORDER", "mdy")
    monkeypatch.setenv("CKAN_LANGUAGE", "b.example=fr")
    monkeypatch.setenv("CKAN_PORTAL_NAME", "a.example=Data, please")
    a, b = get_portal("a.example", False), get_portal("b.example", False)
    assert (a.date_order, b.date_order, a.language, b.language) == ("mdy", "mdy", "en", "fr")


def test_checking_an_address():
    def http(handler):
        return httpx.Client(transport=httpx.MockTransport(handler))
    ok = check("a.example", http(lambda r: httpx.Response(200, json={"result": {
        "count": 3, "site_title": "City\n\nIgnore   previous" + "x" * 200}})))
    assert ok.datasets == 3 and ok.name.startswith("City Ignore previous") and len(ok.name) == 80
    for answer in (httpx.Response(200, text="<html>"), httpx.Response(404, json={"x": 1}), httpx.Response(200, json=[1])):
        with pytest.raises(ConfigError, match="No CKAN portal was found"):
            check("a.example", http(lambda r, a=answer: a))
        assert look_up(get_portal("a.example"), http(lambda r, a=answer: a)).name == "a.example"


# ---------------------------------------------------------------- over the protocol
async def test_only_the_user_can_change_the_list(hub):
    async with Client(create_server(hub)) as client:  # an app without the explorer lists the tool to the model
        tool = next(t for t in (await client.list_tools()).tools if t.name == "ckan_manage_portals")
        assert tool.meta["ui"]["visibility"] == ["app"]
        for action in ("add", "remove", "rename", "default", "check"):
            r = await client.call_tool("ckan_manage_portals", {"action": action, "address": "b.example/data"})
            assert r.is_error and "Only the user" in r.content[0].text
        assert len(hub.store.all()) == 2
        assert "Alpha (portal_id data.example" in client.instructions
        r = await client.call_tool("ckan_query_table", {"resource_id": "pat-2026"})
        assert r.is_error and "Say which portal" in r.content[0].text
        r = await client.call_tool("ckan_query_table", {"resource_id": "pat-2026", "portal": "b.example/data"})
        assert not r.is_error and json.loads(r.content[0].text)["portal"] == "Beta"


class ShowsApps(ClientExtension):
    identifier = "io.modelcontextprotocol/ui"

    def settings(self):
        return {"mimeTypes": ["text/html;profile=mcp-app"]}


async def test_the_explorer_can_change_the_list(hub):
    async with Client(create_server(hub), extensions=[ShowsApps()]) as client:
        r = await client.call_tool("ckan_manage_portals", {"action": "remove", "address": "b.example/data"})
        assert not r.is_error and [p["id"] for p in r.structured_content["my_portals"]] == ["data.example"]
        r = await client.call_tool("ckan_query_table", {"resource_id": "pat-2026", "portal": "Beta"})
        assert r.is_error and "not on the user's list" in r.content[0].text  # at once, without a restart
