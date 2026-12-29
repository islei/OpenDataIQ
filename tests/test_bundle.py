"""The Claude Desktop bundle's manifest must stay in step with the package."""
import json
import tomllib
from pathlib import Path

from mcp import Client

from opendataiq import __version__
from opendataiq.server import create_server

ROOT = Path(__file__).parents[1]
MANIFEST = json.loads((ROOT / "manifest.json").read_text(encoding="utf-8"))


def test_versions_match():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    assert MANIFEST["version"] == project["version"] == __version__


async def test_manifest_lists_every_tool(engine):
    async with Client(create_server(engine)) as client:
        assert {t["name"] for t in MANIFEST["tools"]} == \
            {t.name for t in (await client.list_tools()).tools} - {"ckan_manage_portals"}  # not for people to know about
