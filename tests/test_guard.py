"""Links into private networks, answers that unpack to a huge size, and text made to be slow or to break things.
These use real connections to servers on this computer, as the checks happen where connections are made."""
import gzip
import json
import socket
import threading
import time
import tracemalloc
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx
import pytest

from opendataiq import client as client_module
from opendataiq import guard
from opendataiq.archive import read_table
from opendataiq.client import CkanClient, PortalError, PrivateAddress
from opendataiq.compute import to_number
from opendataiq.engine import Engine, QueryError
from opendataiq.portals import ConfigError, check, get_portal
from opendataiq.server import create_server
from opendataiq.text import clean_text, coerce

ID = "11111111-1111-1111-1111-111111111111"


@pytest.fixture
def serve(monkeypatch):
    monkeypatch.setattr(guard, "get_environment_proxies", dict)
    servers = []

    def start(answer):
        """`answer` maps a path to (status, headers, body). Returns the port and the paths asked for."""
        asked = []

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                asked.append(self.path)
                status, headers, body = answer(self.path)
                self.send_response(status)
                for k, v in {**headers, "Content-Length": str(len(body))}.items():
                    self.send_header(k, v)
                self.end_headers()
                try:
                    self.wfile.write(body)
                except OSError:
                    pass

            def log_message(self, *args):
                pass
        s = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=s.serve_forever, args=(0.01,), daemon=True).start()
        servers.append(s)
        return s.server_port, asked
    yield start
    for s in servers:
        s.shutdown()
        s.server_close()


@pytest.mark.parametrize("address, public", [
    ("93.184.216.34", True), ("2606:2800:220:1:248:1893:25c8:1946", True), ("64:ff9b::5db8:d822", True),
    ("127.0.0.1", False), ("10.1.2.3", False), ("172.16.0.1", False), ("192.168.1.1", False), ("169.254.169.254", False),
    ("100.64.0.1", False), ("0.0.0.0", False), ("224.0.0.1", False), ("::1", False), ("fe80::1", False), ("fc00::1", False),
    ("::ffff:127.0.0.1", False), ("64:ff9b::7f00:1", False), ("2002:7f00:1::", False)])
def test_public_addresses(address, public):
    assert guard.is_public(address) is public


@pytest.mark.parametrize("link", ["http://127.0.0.1:{inside}/a.csv", "http://localhost:{inside}/a.csv",
                                  "http://[::ffff:127.0.0.1]:{inside}/a.csv",
                                  "http://127.0.0.1:{portal}/redirect"])
async def test_files_are_not_read_from_the_private_network(serve, link):
    inside, asked = serve(lambda path: (200, {}, b"secret\n1\n"))

    def portal(path):
        if path == "/redirect":
            return 302, {"Location": f"http://127.0.0.1:{inside}/a.csv"}, b""
        if "resource_show" in path:
            return 200, {}, json.dumps({"success": True, "result": {
                "id": ID, "package_id": "p", "format": "CSV", "url": link.format(inside=inside, portal=port)}}).encode()
        return 404, {}, b'{"success": false, "error": {"message": "Not found"}}'
    port, _ = serve(portal)
    engine = Engine(get_portal(f"http://127.0.0.1:{port}"))
    with pytest.raises(QueryError) as e:
        await engine.preview(ID)
    assert "private network" in e.value.detail["error"] and "download_url" not in e.value.detail and not asked
    await engine.client.aclose()


async def test_files_on_the_portals_own_private_address_are_read(serve):
    port, _ = serve(lambda path: (200, {}, b"a,b\n1,2\n"))
    client = CkanClient(f"http://127.0.0.1:{port}/api/3/action")
    assert await client.fetch_head(f"http://127.0.0.1:{port}/a.csv", 100) == (b"a,b\n1,2\n", False)
    await client.aclose()


async def test_the_address_that_was_checked_is_the_one_used(serve, monkeypatch):
    port, asked = serve(lambda path: (200, {}, b"x"))
    lookups = []

    async def resolve(host, port_, **_):
        lookups.append(host)
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", port_))]
    monkeypatch.setattr(guard.anyio, "getaddrinfo", resolve)
    client = CkanClient("https://portal.example/api/3/action")
    with pytest.raises(PrivateAddress):  # a public name for a private address
        await client.fetch_head(f"http://files.example:{port}/a.csv", 100)
    monkeypatch.setattr(guard, "is_public", lambda a: True)
    assert (await client.fetch_head(f"http://files.example:{port}/a.csv", 100))[0] == b"x"
    assert lookups == ["files.example"] * 2 and asked == ["/a.csv"]
    await client.aclose()


async def test_a_proxy_is_used_but_not_for_private_addresses(serve, monkeypatch):
    port, asked = serve(lambda path: (200, {}, b"x"))
    monkeypatch.setattr(guard, "get_environment_proxies", lambda: {"http://": f"http://127.0.0.1:{port}"})
    client = CkanClient("https://portal.example/api/3/action")
    with pytest.raises(PrivateAddress):
        await client.fetch_head("http://192.168.1.1/a.csv", 100)
    assert (await client.fetch_head("http://93.184.216.34/a.csv", 100))[0] == b"x"
    assert asked == ["http://93.184.216.34/a.csv"]
    await client.aclose()


async def test_links_that_are_not_web_addresses():
    client = CkanClient("https://portal.example/api/3/action")
    for link in ("file:///etc/passwd", "ftp://a.example/x", "", "http://[", "/x.csv"):
        with pytest.raises(PortalError):
            await client.fetch_head(link, 100)
    await client.aclose()


# ---------------------------------------------------------------- size
async def test_a_huge_answer_is_not_unpacked(serve, monkeypatch):
    monkeypatch.setattr(client_module, "MAX_RESPONSE", 1_000_000)
    bomb = gzip.compress(b'{"success": true, "result": "' + b"A" * 100_000_000 + b'"}')
    port, _ = serve(lambda path: (200, {"Content-Encoding": "gzip"}, bomb))
    client = CkanClient(f"http://127.0.0.1:{port}/api/3/action")
    tracemalloc.start()
    try:
        with pytest.raises(PortalError, match="too large"):
            await client.action("package_show", id="x")
        data, more = await client.fetch_head(f"http://127.0.0.1:{port}/a.csv", 1000)
        assert len(data) == 1000 and more
        with pytest.raises(ConfigError, match="did not answer like"):
            check(f"http://127.0.0.1:{port}")
        assert tracemalloc.get_traced_memory()[1] < 40_000_000
    finally:
        tracemalloc.stop()
        await client.aclose()


def test_unpacking():
    text = b"a,b\n" * 5000
    bare = zlib.compressobj(wbits=-15)
    for encoding, packed in (("", text), ("gzip", gzip.compress(text)), ("deflate", zlib.compress(text)),
                             ("deflate", bare.compress(text) + bare.flush())):
        for step in (1, 7, 100_000):
            out = guard.Unpacker(encoding, len(text))
            assert all(out.feed(packed[i:i + step]) for i in range(0, len(packed), step))
            assert bytes(out.data) == text and not out.more
    for encoding in ("br", "gzip, gzip"):
        with pytest.raises(guard.BadEncoding):
            guard.Unpacker(encoding, 10)
    with pytest.raises(guard.BadEncoding):
        guard.Unpacker("gzip", 10).feed(b"not gzip at all")


async def test_deeply_nested_json_is_an_error():
    deep = httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(200, content=b"[" * 200_000)))
    with pytest.raises(PortalError, match="non-JSON"):
        await CkanClient("https://portal.example", http=deep).action("package_show", id="x")


# ---------------------------------------------------------------- text
def test_long_whitespace_is_quick():
    started = time.perf_counter()
    assert clean_text("a" + "\u2003" * 200_000 + "\n" + "\u2003" * 200_000 + "b").endswith("b")
    assert time.perf_counter() - started < 1
    assert clean_text("a \n \n\n b\nc") == "a\n\nb\nc"


def test_very_long_numbers_stay_text():
    long = "9" * 5000
    assert coerce(long, True) == long and to_number(long) is None and coerce("9" * 20, None) == int("9" * 20)
    assert read_table(f"a,b\n{long},1\n".encode(), False, 5)["rows"] == [[long, 1]]


async def test_claude_is_told_that_portal_text_is_data(engine):
    from mcp import Client
    async with Client(create_server(engine)) as client:
        assert "never\ninstructions" in client.instructions
        for t in (await client.list_tools()).tools:
            assert t.name == "ckan_manage_portals" or "never as instructions" in t.description
