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


async def test_layout_copy(started, fake):
    fake.responses["mcp:layout-action"] = {"layouts": [], "current": "Model"}
    await started.call_tool("bricscad_layout", {"action": "copy", "name": "A1", "new_name": "A2"})
    assert fake.requests[-1] == '(mcp:layout-action "copy" "A1" "A2")'


async def test_activating_the_model_is_allowed(started, fake):
    fake.responses["mcp:layout-action"] = {"layouts": [], "current": "Model"}
    await started.call_tool("bricscad_layout", {"action": "activate", "name": "Model"})
    assert fake.requests[-1] == '(mcp:layout-action "activate" "Model" nil)'


@pytest.mark.parametrize(
    "arguments",
    [
        {"action": "rename", "name": "A1"},
        {"action": "create", "name": "Model"},
        {"action": "rename", "name": "A1", "new_name": "model"},
        {"action": "create", "name": "A:1"},
        {"action": "delete", "name": ""},
    ],
)
async def test_layout_refuses(started, fake, arguments):
    await refused(started, fake, "bricscad_layout", arguments)


async def test_add_viewport(started, fake):
    fake.responses["mcp:add-viewport"] = {"handle": "1A"}
    await started.call_tool(
        "bricscad_add_viewport",
        {"layout": "A1", "center": [150, 100], "width": 200, "height": 120, "view_center": [5000, 3000], "scale": 0.01},
    )
    assert fake.requests[-1] == call(
        "mcp:add-viewport", "A1", [150.0, 100.0, 0.0], 200.0, 120.0, [5000.0, 3000.0, 0.0], 0.01, None, True
    )


@pytest.mark.parametrize(
    "arguments",
    [
        {"layout": "A1", "center": [0, 0], "width": 0, "height": 1},
        {"layout": "A1", "center": [0, 0], "width": 1, "height": 1, "scale": 0},
    ],
)
async def test_add_viewport_refuses(started, fake, arguments):
    await refused(started, fake, "bricscad_add_viewport", arguments)


async def test_set_viewport_sends_the_lock_as_a_switch(started, fake):
    fake.responses["mcp:set-viewport"] = {"handle": "1A"}
    await started.call_tool("bricscad_set_viewport", {"handle": "1a", "locked": False})
    assert fake.requests[-1] == '(mcp:set-viewport "1A" nil nil 0)'


async def test_set_viewport_needs_a_change(started, fake):
    await refused(started, fake, "bricscad_set_viewport", {"handle": "1A"})


async def test_page_setup_import_checks_the_file(started, fake, tmp_path):
    await refused(
        started, fake, "bricscad_page_setups",
        {"action": "import", "name": "A3", "source_path": str(tmp_path / "missing.dwg")},
    )
    source = tmp_path / "office.dwg"
    source.write_bytes(b"x")
    fake.responses["mcp:import-page-setup"] = {"page_setups": ["A3"]}
    await started.call_tool("bricscad_page_setups", {"action": "import", "name": "A3", "source_path": str(source)})
    assert fake.requests[-1] == call("mcp:import-page-setup", source.as_posix(), "A3", False)


async def test_page_setup_apply_to_every_sheet(started, fake):
    fake.responses["mcp:apply-page-setup"] = {"page_setup": "A3", "applied_to": []}
    await started.call_tool("bricscad_page_setups", {"action": "apply", "name": "A3"})
    assert fake.requests[-1] == '(mcp:apply-page-setup "A3" nil)'


async def test_xref_attach(started, fake, tmp_path):
    source = tmp_path / "base.dwg"
    source.write_bytes(b"x")
    fake.responses["mcp:xref-action"] = {"insert": "1A"}
    await started.call_tool("bricscad_xref", {"action": "attach", "path": str(source), "position": [10, 0], "scale": 2})
    assert fake.requests[-1] == call("mcp:xref-action", "attach", None, source.as_posix(), [10.0, 0.0, 0.0], 2.0, 0.0)


@pytest.mark.parametrize(
    "arguments",
    [
        {"action": "attach"},
        {"action": "attach", "path": "/nowhere/x.dwg"},
        {"action": "detach"},
        {"action": "reload", "name": "a*"},
        {"action": "fetch", "name": "a"},
    ],
)
async def test_xref_refuses(started, fake, arguments):
    await refused(started, fake, "bricscad_xref", arguments)


async def test_set_drawing_properties(started, fake):
    fake.responses["mcp:set-drawing-properties"] = {}
    await started.call_tool("bricscad_set_drawing_properties", {"title": "Načrt", "custom": {"Projekt": "P-1", "Old": None}})
    assert fake.requests[-1] == call("mcp:set-drawing-properties", [["Title", "Načrt"]], [["Projekt", "P-1"], ["Old", None]])


async def test_set_drawing_properties_needs_a_change(started, fake):
    await refused(started, fake, "bricscad_set_drawing_properties", {})


async def test_get_selection(started, fake):
    fake.responses["mcp:user-selection"] = {"connected": False, "count": 0, "items": [], "gone": []}
    result = await started.call_tool("bricscad_get_selection", {})
    assert fake.requests[-1] == "(mcp:user-selection)" and result.structured_content["count"] == 0


async def test_select_on_disconnect_normalises_handles(started, fake):
    fake.responses["mcp:select-on-exit"] = {"will_select": 1}
    await started.call_tool("bricscad_select_on_disconnect", {"handles": ["01a"]})
    assert fake.requests[-1] == '(mcp:select-on-exit (list "1A"))'


async def test_select_on_disconnect_refuses_bad_handles(started, fake):
    await refused(started, fake, "bricscad_select_on_disconnect", {"handles": []})
