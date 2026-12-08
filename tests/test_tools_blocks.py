import pytest

from bricscad_mcp.lispgen import call

pytestmark = pytest.mark.anyio


@pytest.fixture
async def started(client, fake):
    await client.call_tool("bricscad_start", {})
    fake.requests.clear()
    return client


async def refused(client, fake, tool, arguments):
    result = await client.call_tool(tool, arguments)
    assert result.is_error and fake.requests == []
    return result


async def test_define_block_sends_everything(started, fake):
    fake.responses["mcp:define-block"] = {"block": "B"}
    await started.call_tool(
        "bricscad_define_block", {"name": "Door 90", "handles": ["1a"], "base_point": [1, 2], "keep": "keep"}
    )
    assert fake.requests[-1] == call("mcp:define-block", "Door 90", ["1A"], [1.0, 2.0, 0.0], "keep", False, None)


@pytest.mark.parametrize("name", ["", " B", "A*", "A|B", "*U1"])
async def test_define_block_refuses_bad_names(started, fake, name):
    await refused(started, fake, "bricscad_define_block", {"name": name, "handles": ["1A"], "base_point": [0, 0]})


async def test_define_block_refuses_a_bad_keep(started, fake):
    await refused(
        started, fake, "bricscad_define_block", {"name": "B", "handles": ["1A"], "base_point": [0, 0], "keep": "x"}
    )


async def test_explode_sends_handles(started, fake):
    fake.responses["mcp:explode-entities"] = {"exploded": []}
    await started.call_tool("bricscad_explode_entities", {"handles": ["1a", "2b"]})
    assert fake.requests[-1] == '(mcp:explode-entities (list "1A" "2B"))'


async def test_rename_maps_kind_to_table(started, fake):
    fake.responses["mcp:rename"] = {"renamed": "A", "to": "B"}
    await started.call_tool("bricscad_rename", {"kind": "text_style", "name": "A", "new_name": "B"})
    assert fake.requests[-1] == '(mcp:rename "STYLE" "A" "B")'


@pytest.mark.parametrize(
    "arguments",
    [
        {"kind": "layer", "name": "0", "new_name": "X"},
        {"kind": "layer", "name": "Defpoints", "new_name": "X"},
        {"kind": "block", "name": "*U2", "new_name": "X"},
        {"kind": "block", "name": "XR|DOOR", "new_name": "X"},
        {"kind": "linetype", "name": "ByLayer", "new_name": "X"},
        {"kind": "block", "name": "A", "new_name": "B?"},
        {"kind": "view", "name": "A", "new_name": "B"},
    ],
)
async def test_rename_refuses(started, fake, arguments):
    await refused(started, fake, "bricscad_rename", arguments)


async def test_purge_defaults_to_every_kind(started, fake):
    fake.responses["mcp:purge"] = {"BLOCK": ["A"], "LAYER": [], "LTYPE": [], "STYLE": [], "DIMSTYLE": []}
    result = await started.call_tool("bricscad_purge", {"dry_run": True})
    assert fake.requests[-1] == call(
        "mcp:purge",
        [["BLOCK", "_Blocks"], ["LAYER", "_LAyers"], ["LTYPE", "_LTypes"], ["STYLE", "_STyles"], ["DIMSTYLE", "_Dimstyles"]],
        "*", True,
    )
    assert result.structured_content["purged"]["blocks"] == ["A"] and result.structured_content["count"] == 1


@pytest.mark.parametrize("arguments", [{"kinds": ["views"]}, {"pattern": ""}, {"pattern": "a;b"}])
async def test_purge_refuses(started, fake, arguments):
    await refused(started, fake, "bricscad_purge", arguments)


async def test_block_properties_sends_one_handle(started, fake):
    fake.responses["mcp:block-properties"] = {"handle": "1A", "properties": []}
    await started.call_tool("bricscad_get_block_properties", {"handle": "1a"})
    assert fake.requests[-1] == '(mcp:block-properties "1A")'


async def test_set_block_properties_keeps_value_types(started, fake):
    fake.responses["mcp:set-block-properties"] = {"inserts": 1, "properties": 2}
    await started.call_tool(
        "bricscad_set_block_properties",
        {"updates": [{"handle": "1a", "properties": {"Visibility1": "Open", "Width": 900}}]},
    )
    assert fake.requests[-1] == '(mcp:set-block-properties (list (list "1A" (list (list "Visibility1" "Open") (list "Width" 900)))))'


async def test_set_block_properties_refuses_empty(started, fake):
    await refused(started, fake, "bricscad_set_block_properties", {"updates": [{"handle": "1A", "properties": {}}]})
