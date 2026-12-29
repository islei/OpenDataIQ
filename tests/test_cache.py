import logging

import pytest
from mcp.client import Client

from opendataiq import cache as cache_module
from opendataiq.cache import Cache
from opendataiq.server import create_server


@pytest.fixture
def clock(monkeypatch):
    now = [100.0]
    monkeypatch.setattr(cache_module.time, "monotonic", lambda: now[0])
    return now


def test_expired_entries_are_removed_not_just_ignored(clock):
    c = Cache(ttl=10, max_size=100)
    c.put("a", 1)
    clock[0] += 5
    c.put("b", 2)
    assert c.get("a") == 1
    clock[0] += 5
    assert c.get("b") == 2 and len(c) == 1 and c.get("a") is None


def test_oldest_entries_make_room(clock):
    c = Cache(ttl=10, max_size=10)
    c.put("a", 1, 6)
    c.put("b", 2, 4)
    c.put("b", 3, 4)  # replacing does not count twice
    assert c.get("a") == 1 and c.get("b") == 3
    c.put("c", 4, 5)
    assert c.get("a") is None and c.get("b") == 3 and c.get("c") == 4
    c.put("huge", 5, 11)  # never fits, and does not push the others out
    assert c.get("huge") is None and len(c) == 2


async def test_searches_and_columns_are_reused(engine, fake):
    for _ in range(2):
        await engine.search("tram")
        await engine.aggregate("pat-2026", ["Mode"])
    assert sum(a == "package_search" for a, _ in fake.calls) == 1
    assert sum(a == "datastore_search" and p.get("limit") == "0" for a, p in fake.calls) == 1


async def test_logs_leave_out_what_was_asked(engine):
    lines = []
    handler = logging.Handler()
    handler.emit = lambda record: lines.append(record.getMessage())
    ours = logging.getLogger("opendataiq")
    loggers = [logging.getLogger(), ours]
    levels = [x.level for x in loggers]
    for x in loggers:
        x.addHandler(handler)
        x.setLevel(logging.INFO)
    try:
        async with Client(create_server(engine)) as client:
            await client.call_tool("ckan_query_table", {
                "resource_id": "crash-geo", "near": {"latitude": -37.8, "longitude": 145}, "q": "secretword"})
            bad = await client.call_tool("ckan_aggregate_table", {"resource_id": "pat-2026",
                                                                 "group_by": ["secretcolumn"]})
            assert bad.is_error
    finally:
        for x, level in zip(loggers, levels):
            x.removeHandler(handler)
            x.setLevel(level)
    text = "\n".join(lines).lower()
    assert "call query" in text and "done aggregate: query error" in text
    assert "37.8" not in text and "secret" not in text
