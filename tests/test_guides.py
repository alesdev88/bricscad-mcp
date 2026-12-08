import json

import pytest

pytestmark = pytest.mark.anyio

PROMPTS = {
    "title_block_revision", "pre_issue_check", "room_areas", "door_window_schedule", "compare_revisions",
    "work_in_my_drawing", "plot_set",
}
RESOURCES = {
    "bricscad://status", "bricscad://drawing", "bricscad://drawing/layers", "bricscad://drawing/blocks",
    "bricscad://drawing/layouts", "bricscad://drawing/xrefs",
}


async def test_prompts_are_listed(client):
    assert {prompt.name for prompt in (await client.list_prompts()).prompts} == PROMPTS


async def test_a_prompt_fills_in_its_arguments(client):
    result = await client.get_prompt("title_block_revision", {"revision": "C", "folder": "/plans", "output_folder": "/out"})
    text = result.messages[0].content.text
    assert "revision to C" in text and "every drawing in /plans" in text and "dry_run=true" in text


async def test_every_prompt_names_only_real_tools(client):
    tools = {tool.name for tool in (await client.list_tools()).tools}
    arguments = {
        "title_block_revision": {"revision": "B"}, "room_areas": {"layer": "ROOMS"},
        "compare_revisions": {"other_path": "/a.dwg"}, "work_in_my_drawing": {"task": "x"},
        "plot_set": {"folder": "/a", "output_folder": "/b"},
    }
    import re

    for name in PROMPTS:
        text = (await client.get_prompt(name, arguments.get(name, {}))).messages[0].content.text
        named = set(re.findall(r"bricscad_[a-z_]+", text))
        assert named and named <= tools, (name, named - tools)


async def test_resources_are_listed(client):
    assert {str(resource.uri) for resource in (await client.list_resources()).resources} == RESOURCES
    templates = (await client.list_resource_templates()).resource_templates
    assert [template.uri_template for template in templates] == ["bricscad://entity/{handle}"]


async def test_layers_resource_reads_every_page(client, fake):
    await client.call_tool("bricscad_start", {})
    pages = iter([
        {"items": [{"name": "0"}], "total": 2, "limit": 2000, "offset": 0},
        {"items": [{"name": "A"}], "total": 2, "limit": 2000, "offset": 1},
    ])
    fake.responses["mcp:list-layers"] = lambda expr: next(pages)
    result = await client.read_resource("bricscad://drawing/layers")
    assert json.loads(result.contents[0].text) == [{"name": "0"}, {"name": "A"}]


async def test_entity_resource(client, fake):
    await client.call_tool("bricscad_start", {})
    fake.responses["mcp:get-entity"] = {"handle": "1A", "type": "LINE", "layer": "0", "dxf": []}
    result = await client.read_resource("bricscad://entity/1a")
    assert json.loads(result.contents[0].text)["handle"] == "1A"
    assert fake.requests[-1] == '(mcp:get-entity "1A")'
