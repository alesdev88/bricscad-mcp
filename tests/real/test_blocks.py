import pytest

from bricscad_mcp.errors import LispError
from bricscad_mcp.lispgen import lisp_value
from bricscad_mcp.tools import blocks, edit, read
from real.helpers import circle_at, dxf_value, entity_count, line_at, locked_line, make_block_with_attributes

pytestmark = pytest.mark.bricscad


def exists(session, table, name):
    return session.bridge.send(f'(if (tblsearch "{table}" {lisp_value(name)}) T nil)') is True


def block_count(session, name):
    return session.bridge.send(f"(vla-get-count (vla-item (vla-get-blocks (mcp:active-document)) {lisp_value(name)}))")


def test_define_converts_entities_to_an_insert(real_session, blank):
    handles = [line_at(real_session, 10, 0), circle_at(real_session, 12, 0)]
    before = entity_count(real_session)
    result = blocks.define_block(real_session.bridge, "Part", handles, [10, 0])
    assert result["redefined"] is False and result["entities"] == 2
    assert block_count(real_session, "Part") == 2
    assert entity_count(real_session) == before - 1
    assert dxf_value(real_session, result["insert"], 10) == [10.0, 0.0, 0.0]
    assert dxf_value(real_session, result["insert"], 2) == "Part"


def test_define_can_keep_the_entities(real_session, blank):
    handles = [line_at(real_session, 0, 0), circle_at(real_session, 3, 0)]
    before = entity_count(real_session)
    result = blocks.define_block(real_session.bridge, "Kept", handles, [0, 0], keep="keep")
    assert result["insert"] is None
    assert entity_count(real_session) == before
    assert dxf_value(real_session, handles[0], 0) == "LINE"


def test_define_refuses_an_existing_name_unless_redefining(real_session, blank):
    blocks.define_block(real_session.bridge, "Same", [line_at(real_session, 0, 0)], [0, 0], keep="erase")
    with pytest.raises(LispError, match="already exists"):
        blocks.define_block(real_session.bridge, "Same", [circle_at(real_session, 0, 0)], [0, 0])
    handles = [circle_at(real_session, 0, 0), circle_at(real_session, 5, 0)]
    result = blocks.define_block(real_session.bridge, "Same", handles, [0, 0], keep="erase", redefine=True)
    assert result["redefined"] is True and block_count(real_session, "Same") == 2


def test_define_is_one_undo_step(real_session, blank):
    handles = [line_at(real_session, 0, 0)]
    before = entity_count(real_session)
    blocks.define_block(real_session.bridge, "Undone", handles, [0, 0])
    edit.undo(real_session.bridge)
    assert entity_count(real_session) == before and not exists(real_session, "BLOCK", "Undone")


def test_define_refuses_a_locked_layer(real_session, blank):
    with pytest.raises(LispError, match="LK is locked"):
        blocks.define_block(real_session.bridge, "Locked", [locked_line(real_session)], [0, 0])
    assert not exists(real_session, "BLOCK", "Locked")


def test_explode_an_insert_and_erase_it(real_session, blank):
    insert = blocks.define_block(
        real_session.bridge, "Two", [line_at(real_session, 0, 0), circle_at(real_session, 5, 0)], [0, 0]
    )["insert"]
    (result,) = blocks.explode_entities(real_session.bridge, [insert])["exploded"]
    assert len(result["into"]) == 2
    assert real_session.bridge.send(f"(entget (handent {lisp_value(insert)}))") is None


def test_explode_refuses_a_line(real_session, blank):
    with pytest.raises(LispError, match="cannot be exploded"):
        blocks.explode_entities(real_session.bridge, [line_at(real_session, 0, 0)])


@pytest.mark.parametrize(
    "kind, table, name",
    [("block", "BLOCK", None), ("layer", "LAYER", "Old"), ("text_style", "STYLE", "OldStyle")],
)
def test_rename(real_session, blank, kind, table, name):
    if kind == "block":
        name = "OldBlock"
        blocks.define_block(real_session.bridge, name, [line_at(real_session, 0, 0)], [0, 0])
    elif kind == "layer":
        edit.set_layer(real_session.bridge, name)
    else:
        real_session.bridge.send(
            "(entmake (list '(0 . \"STYLE\") '(100 . \"AcDbSymbolTableRecord\") '(100 . \"AcDbTextStyleTableRecord\") "
            f"(cons 2 {lisp_value(name)}) '(70 . 0) '(40 . 0.0) '(41 . 1.0) '(50 . 0.0) '(71 . 0) '(42 . 2.5) '(3 . \"txt\") '(4 . \"\")))"
        )
    blocks.rename(real_session.bridge, kind, name, "Novo ime")
    assert exists(real_session, table, "Novo ime") and not exists(real_session, table, name)


def test_rename_keeps_inserts_pointing_at_the_block(real_session, blank):
    insert = blocks.define_block(real_session.bridge, "Before", [line_at(real_session, 0, 0)], [0, 0])["insert"]
    blocks.rename(real_session.bridge, "block", "Before", "After")
    assert dxf_value(real_session, insert, 2) == "After"


def test_rename_refuses_a_taken_name(real_session, blank):
    edit.set_layer(real_session.bridge, "A")
    edit.set_layer(real_session.bridge, "B")
    with pytest.raises(LispError, match="already exists"):
        blocks.rename(real_session.bridge, "layer", "A", "B")


def unused_things(session):
    send = session.bridge.send
    send("(entmake '((0 . \"BLOCK\") (2 . \"INNER\") (70 . 0) (10 0.0 0.0 0.0)))")
    send("(entmake '((0 . \"LINE\") (10 0.0 0.0 0.0) (11 1.0 0.0 0.0)))")
    send("(entmake '((0 . \"ENDBLK\")))")
    send("(entmake '((0 . \"BLOCK\") (2 . \"OUTER\") (70 . 0) (10 0.0 0.0 0.0)))")
    send("(entmake '((0 . \"INSERT\") (2 . \"INNER\") (10 0.0 0.0 0.0)))")
    send("(entmake '((0 . \"ENDBLK\")))")
    edit.set_layer(session.bridge, "EMPTY")


def test_purge_dry_run_keeps_everything(real_session, blank):
    unused_things(real_session)
    result = blocks.purge(real_session.bridge, dry_run=True)
    assert {"INNER", "OUTER"} <= set(result["purged"]["blocks"])
    assert "EMPTY" in result["purged"]["layers"]
    assert exists(real_session, "BLOCK", "INNER") and exists(real_session, "LAYER", "EMPTY")


def test_purge_removes_nested_unused_blocks(real_session, blank):
    unused_things(real_session)
    make_block_with_attributes(real_session, "USED", {"A": "x"})
    result = blocks.purge(real_session.bridge, ["blocks", "layers"])
    assert {"INNER", "OUTER"} <= set(result["purged"]["blocks"]) and "USED" not in result["purged"]["blocks"]
    assert not exists(real_session, "BLOCK", "INNER") and not exists(real_session, "LAYER", "EMPTY")
    assert exists(real_session, "BLOCK", "USED")


def test_purge_every_kind_runs(real_session, blank):
    result = blocks.purge(real_session.bridge, dry_run=True)
    assert set(result["purged"]) == {"blocks", "layers", "linetypes", "text_styles", "dimension_styles"}


def test_an_ordinary_block_has_no_dynamic_properties(real_session, blank):
    make_block_with_attributes(real_session, "PLAIN", {"A": "x"})
    insert = read.read_attributes(real_session.bridge)["items"][0]["handle"]
    result = blocks.block_properties(real_session.bridge, insert)
    assert result == {"handle": insert, "block": "PLAIN", "dynamic": False, "properties": []}
    with pytest.raises(LispError, match="not a dynamic block"):
        blocks.set_block_properties(real_session.bridge, [{"handle": insert, "properties": {"A": 1}}])


def test_block_properties_refuse_a_line(real_session, blank):
    with pytest.raises(LispError, match="not a block insert"):
        blocks.block_properties(real_session.bridge, line_at(real_session, 0, 0))
