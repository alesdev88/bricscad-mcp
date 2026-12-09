"""Resources read through an MCP client from a real BricsCAD."""

import json

import pytest
from mcp import Client

from bricscad_mcp import server
from real.helpers import line_at

pytestmark = [pytest.mark.bricscad, pytest.mark.anyio]


@pytest.fixture
def anyio_backend():
    return "asyncio"


async def test_resources_read_the_current_drawing(real_session, blank):
    handle = line_at(real_session, 0, 0)
    server.set_session(real_session)
    try:
        async with Client(server.mcp) as client:
            drawing = json.loads((await client.read_resource("bricscad://drawing")).contents[0].text)
            layers = json.loads((await client.read_resource("bricscad://drawing/layers")).contents[0].text)
            layouts = json.loads((await client.read_resource("bricscad://drawing/layouts")).contents[0].text)
            entity = json.loads((await client.read_resource(f"bricscad://entity/{handle.lower()}")).contents[0].text)
    finally:
        server.set_session(None)
    assert drawing["name"].startswith("Drawing")
    assert "0" in [layer["name"] for layer in layers]
    assert [layout["name"] for layout in layouts][0] == "Model"
    assert entity["type"] == "LINE" and entity["handle"] == handle
