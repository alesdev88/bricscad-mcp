import pytest

from bricscad_mcp.errors import LispError
from bricscad_mcp.lispgen import call
from bricscad_mcp.tools import edit, read, sheets
from real.helpers import circle_at, save_as

pytestmark = pytest.mark.bricscad


def sheet_names(session):
    return session.bridge.send("(layoutlist)")


# ---- Layouts ----


def test_create_copy_rename_and_delete_sheets(real_session, blank):
    bridge = real_session.bridge
    assert "Plan" in sheets.layout_action(bridge, "create", "Plan")["layouts"]
    assert "Plan 2" in sheets.layout_action(bridge, "copy", "plan", "Plan 2")["layouts"]
    assert "Tloris" in sheets.layout_action(bridge, "rename", "Plan 2", "Tloris")["layouts"]
    state = sheets.layout_action(bridge, "delete", "Tloris")
    assert "Tloris" not in state["layouts"] and "Plan" in state["layouts"]


def test_activate_and_back_to_the_model(real_session, blank):
    bridge = real_session.bridge
    assert sheets.layout_action(bridge, "activate", "Layout1")["current"] == "Layout1"
    assert sheets.layout_action(bridge, "activate", "Model")["current"] == "Model"


def test_layout_refusals_change_nothing(real_session, blank):
    bridge = real_session.bridge
    before = sheet_names(real_session)
    with pytest.raises(LispError, match="already exists"):
        sheets.layout_action(bridge, "create", "layout1")
    with pytest.raises(LispError, match="no sheet"):
        sheets.layout_action(bridge, "delete", "Nope")
    assert sheet_names(real_session) == before


def test_the_last_sheet_stays(real_session, blank):
    bridge = real_session.bridge
    for name in sheet_names(real_session)[1:]:
        sheets.layout_action(bridge, "delete", name)
    with pytest.raises(LispError, match="at least one sheet"):
        sheets.layout_action(bridge, "delete", sheet_names(real_session)[0])


def test_creating_a_sheet_is_one_undo_step(real_session, blank):
    before = sheet_names(real_session)
    sheets.layout_action(real_session.bridge, "create", "Temp")
    edit.undo(real_session.bridge)
    assert sheet_names(real_session) == before


# ---- Viewports ----


def test_add_a_viewport_at_a_scale(real_session, blank):
    circle_at(real_session, 5000, 3000, radius=1000)
    made = sheets.add_viewport(
        real_session.bridge, "Layout1", [150, 100], 200, 120, view_center=[5000, 3000], scale=0.01
    )
    assert made["layout"] == "Layout1" and made["locked"] is True and made["on"] is True
    assert made["scale"] == pytest.approx(0.01)
    assert made["view_center"] == pytest.approx([5000, 3000])
    listed = sheets.list_viewports(real_session.bridge, "Layout1")["items"]
    assert made["handle"] in [item["handle"] for item in listed]


def test_change_a_locked_viewport(real_session, blank):
    made = sheets.add_viewport(real_session.bridge, "Layout1", [150, 100], 200, 120, view_center=[0, 0], scale=0.02)
    changed = sheets.set_viewport(real_session.bridge, made["handle"], view_center=[100, 50], scale=0.05)
    assert changed["scale"] == pytest.approx(0.05) and changed["view_center"] == pytest.approx([100, 50])
    assert changed["locked"] is True
    assert sheets.set_viewport(real_session.bridge, made["handle"], locked=False)["locked"] is False


def test_a_viewport_needs_a_sheet(real_session, blank):
    with pytest.raises(LispError, match="no sheet"):
        sheets.add_viewport(real_session.bridge, "Model", [0, 0], 10, 10)


# ---- Page setups ----


def add_page_setup(session, name):
    """Add a named page setup for Print As PDF.pc3 as DXF data.

    The plot configurations collection cannot Add on V25, and on V26 its Add hands back a plain
    IAcadObject whose ConfigName cannot always be set.
    """
    session.bridge.send(
        "(progn"
        " (setq test:dict (cdr (assoc -1 (dictsearch (namedobjdict) \"ACAD_PLOTSETTINGS\"))))"
        " (if (null test:dict) (setq test:dict (dictadd (namedobjdict) \"ACAD_PLOTSETTINGS\""
        "   (entmakex '((0 . \"DICTIONARY\") (100 . \"AcDbDictionary\"))))))"
        f" (dictadd test:dict \"{name}\" (entmakex (list '(0 . \"PLOTSETTINGS\") '(100 . \"AcDbPlotSettings\")"
        f" (cons 1 \"{name}\") '(2 . \"Print As PDF.pc3\") '(4 . \"\") '(6 . \"\") '(40 . 0.0) '(41 . 0.0)"
        " '(42 . 0.0) '(43 . 0.0) '(44 . 0.0) '(45 . 0.0) '(46 . 0.0) '(47 . 0.0) '(48 . 0.0) '(49 . 0.0)"
        " '(140 . 0.0) '(141 . 0.0) '(142 . 1.0) '(143 . 1.0) '(70 . 688) '(72 . 1) '(73 . 0) '(74 . 5)"
        " '(7 . \"\") '(75 . 16) '(147 . 1.0) '(76 . 0) '(77 . 2) '(78 . 300) '(148 . 0.0) '(149 . 0.0))))"
        " T)"
    )


def layout_printer(session, layout):
    return session.bridge.send(
        f'(cdr (assoc 2 (dictsearch (cdr (assoc -1 (dictsearch (namedobjdict) "ACAD_LAYOUT"))) "{layout}")))'
    )


def test_apply_a_page_setup(real_session, blank):
    add_page_setup(real_session, "A3 PDF")
    assert sheets.page_setups(real_session.bridge)["page_setups"] == ["A3 PDF"]
    result = sheets.page_setups(real_session.bridge, "apply", "a3 pdf", ["Layout1"])
    assert result == {"page_setup": "A3 PDF", "applied_to": ["Layout1"]}
    assert layout_printer(real_session, "Layout1") == "Print As PDF.pc3"


def test_import_a_page_setup(real_session, blank, tmp_path):
    add_page_setup(real_session, "Office A1")
    source = tmp_path / "template.dwg"
    save_as(real_session, source)
    real_session.bridge.send("(progn (vla-activate (vla-add (mcp:documents))) T)")
    try:
        result = sheets.page_setups(real_session.bridge, "import", "Office A1", source_path=str(source))
        assert result["page_setups"] == ["Office A1"]
        with pytest.raises(LispError, match="already exists"):
            sheets.page_setups(real_session.bridge, "import", "Office A1", source_path=str(source))
    finally:
        real_session.bridge.send(call("mcp:close-drawing"))


# ---- Xrefs ----


def test_xref_attach_unload_reload_and_detach(real_session, blank, tmp_path):
    circle_at(real_session, 0, 0, radius=5)
    base = tmp_path / "base.dwg"
    save_as(real_session, base)
    real_session.bridge.send("(progn (vla-activate (vla-add (mcp:documents))) T)")
    try:
        bridge = real_session.bridge
        attached = sheets.xref_action(bridge, "attach", path=str(base), position=[10, 0])
        assert attached["xref"]["name"] == "base" and attached["xref"]["resolved"] is True
        assert sheets.xref_action(bridge, "unload", "base")["xref"]["resolved"] is False
        assert sheets.xref_action(bridge, "reload", "base")["xref"]["resolved"] is True
        sheets.xref_action(bridge, "detach", "base")
        assert read.list_xrefs(bridge)["total"] == 0
    finally:
        real_session.bridge.send(call("mcp:close-drawing"))


def test_xref_bind_makes_a_block(real_session, blank, tmp_path):
    circle_at(real_session, 0, 0, radius=5)
    base = tmp_path / "bound.dwg"
    save_as(real_session, base)
    real_session.bridge.send("(progn (vla-activate (vla-add (mcp:documents))) T)")
    try:
        sheets.xref_action(real_session.bridge, "attach", path=str(base))
        sheets.xref_action(real_session.bridge, "bind", "bound")
        assert read.list_xrefs(real_session.bridge)["total"] == 0
        assert real_session.bridge.send('(if (tblsearch "BLOCK" "bound") T nil)') is True
    finally:
        real_session.bridge.send(call("mcp:close-drawing"))


def test_xref_actions_refuse_an_unknown_name(real_session, blank):
    with pytest.raises(LispError, match="no xref"):
        sheets.xref_action(real_session.bridge, "reload", "nothing")


# ---- Drawing properties ----


def version(session):
    return int(session.bridge.send('(getvar "_VERNUM")').split(".")[0])


def test_drawing_properties_are_refused_on_v25(real_session, blank):
    if version(real_session) >= 26:
        pytest.skip("V26 has working drawing properties")
    with pytest.raises(LispError, match="V26"):
        sheets.drawing_properties(real_session.bridge)


def test_drawing_properties_round_trip(real_session, blank):
    if version(real_session) < 26:
        pytest.skip("Reading drawing properties ends BricsCAD V25")
    bridge = real_session.bridge
    result = sheets.set_drawing_properties(bridge, title="Načrt pritličja", custom={"Projekt": "P-12", "Faza": "PZI"})
    assert result["title"] == "Načrt pritličja" and result["custom"] == {"Projekt": "P-12", "Faza": "PZI"}
    result = sheets.set_drawing_properties(bridge, custom={"Projekt": "P-13", "Faza": None})
    assert result["custom"] == {"Projekt": "P-13"}
    assert sheets.drawing_properties(bridge)["title"] == "Načrt pritličja"
