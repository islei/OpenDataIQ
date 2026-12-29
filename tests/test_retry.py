"""Portals that are briefly busy, drop connections, or send fewer rows than asked for."""
import httpx
import pytest
from conftest import TABLES, PORTAL

from opendataiq.client import CkanClient, PortalError, PrivateAddress, _wait
from opendataiq.guard import BlockedAddress

OK = {"success": True, "result": {"total": 1}}


def client(*answers):
    """A client whose portal gives these answers in turn, repeating the last, and the list of requests made."""
    seen = []

    def portal(request):
        answer = answers[min(len(seen), len(answers) - 1)]
        seen.append(request)
        if isinstance(answer, Exception):
            raise answer
        return httpx.Response(answer[0], json=answer[1], headers=answer[2] if len(answer) > 2 else {})
    return CkanClient(PORTAL.api_url, http=httpx.AsyncClient(transport=httpx.MockTransport(portal))), seen


@pytest.mark.parametrize("trouble", [(429, {}), (502, {}), (503, {}), httpx.ConnectError("x"), httpx.ReadError("x"),
                                     httpx.RemoteProtocolError("x")])
async def test_brief_trouble_is_retried(trouble):
    ckan, seen = client(trouble, (200, OK))
    assert await ckan.action("datastore_search", resource_id="a") == {"total": 1}
    assert len(seen) == 2 and seen[0].url == seen[1].url


async def test_long_requests_are_sent_again_whole():
    ckan, seen = client((503, {}), (200, OK))
    await ckan.action("datastore_search", filters={"a": ["x" * 4000]})
    assert [r.method for r in seen] == ["POST", "POST"] and seen[0].content == seen[1].content


@pytest.mark.parametrize("trouble, tries", [
    ((503, {}), 3), (httpx.ConnectError("x"), 3),
    ((503, {}, {"retry-after": "3600"}), 1),       # too long to wait
    ((504, {}), 1), ((409, {}), 1), (httpx.ReadTimeout("x"), 1)])
async def test_lasting_trouble_is_reported(trouble, tries):
    ckan, seen = client(trouble)
    with pytest.raises(PortalError):
        await ckan.action("datastore_search")
    assert len(seen) == tries


async def test_blocked_address_is_not_retried():
    ckan, seen = client(BlockedAddress("private"))
    with pytest.raises(PrivateAddress):
        await ckan.action("datastore_search")
    assert len(seen) == 1


def test_wait_the_portal_asks_for():
    assert [_wait(a, 1.0) for a in (None, "5", "0", "11", "Wed, 21 Oct 2026 07:28:00 GMT")] == [1.0, 5.0, 1.0, None, 1.0]


@pytest.fixture
def many(monkeypatch, fake):
    monkeypatch.setitem(TABLES, "pat-2026", {"fields": ["N"], "rows": [[str(i)] for i in range(50)]})
    fake.max_rows = 10
    return fake


def shorten(monkeypatch, fake, keep):
    """Have the portal send only the first `keep(offset)` rows of a page."""
    whole = fake.datastore_search

    def short(p):
        res = whole(p)
        return {**res, "records": res["records"][:keep(int(p.get("offset", 0)))]}
    monkeypatch.setattr(fake, "datastore_search", short)


async def test_short_page_is_completed(engine, many, monkeypatch):
    shorten(monkeypatch, many, lambda offset: 4 if offset == 20 else 10)
    out = await engine.aggregate("pat-2026", metrics=["count", "sum(N)", "count_distinct(N)"])
    assert out["overall"] == {"count": 50, "sum(N)": 1225, "count_distinct(N)": 50}


@pytest.mark.parametrize("keep", [lambda offset: 0 if 24 <= offset < 30 else 4 if offset == 20 else 10,  # a gap
                                  lambda offset: 1 if offset >= 20 else 10,                             # a trickle
                                  lambda offset: 0])                                                    # nothing
async def test_missing_rows_are_an_error_not_a_low_total(engine, many, monkeypatch, keep):
    shorten(monkeypatch, many, keep)
    with pytest.raises(PortalError, match="sent only some|sent none"):
        await engine.aggregate("pat-2026", metrics=["count"])
