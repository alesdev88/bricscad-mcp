import pytest

from bricscad_mcp.errors import LispError
from bricscad_mcp.lispgen import lisp_value
from bricscad_mcp.tools import construct, edit, read, text
from real.helpers import add_table, circle_at, dxf_value, entity_count, locked_line, make_block_with_attributes, text_at

pytestmark = pytest.mark.bricscad


def line(session, start, end):
    return session.bridge.send(
        f"(entmakex (list '(0 . \"LINE\") '(10 {float(start[0])} {float(start[1])} 0.0) '(11 {float(end[0])} {float(end[1])} 0.0)))"
    )


def square(session, x, y, size):
    corners = [(x, y), (x + size, y), (x + size, y + size), (x, y + size)]
    vertices = " ".join(f"'(10 {float(a)} {float(b)})" for a, b in corners)
    return session.bridge.send(
        "(entmakex (list '(0 . \"LWPOLYLINE\") '(100 . \"AcDbEntity\") '(100 . \"AcDbPolyline\") "
        f"'(90 . 4) '(70 . 1) {vertices}))"
    )


def area(session, handle):
    return session.bridge.send(f"(vla-get-area (vlax-ename->vla-object (handent {lisp_value(handle)})))")


def sysvars(session, names):
    return {name: session.bridge.send(f'(getvar "{name}")') for name in names}


# ---- Copy and array ----


def test_copy_makes_one_copy_per_displacement(real_session, blank):
    source = line(real_session, (0, 0), (1, 0))
    result = construct.copy_entities(real_session.bridge, [source], displacements=[[5, 0], [0, 5]])
    (first,), (second,) = result["copies"]
    assert dxf_value(real_session, first, 10) == [5.0, 0.0, 0.0]
    assert dxf_value(real_session, second, 10) == [0.0, 5.0, 0.0]
    assert dxf_value(real_session, source, 10) == [0.0, 0.0, 0.0]


def test_copy_carries_attributes(real_session, blank):
    make_block_with_attributes(real_session, "TB", {"A": "x"})
    insert = read.read_attributes(real_session.bridge)["items"][0]["handle"]
    construct.copy_entities(real_session.bridge, [insert], displacements=[[10, 0]])
    assert read.find_text(real_session.bridge, "x")["total"] == 2


def test_grid_array(real_session, blank):
    source = circle_at(real_session, 0, 0)
    result = construct.copy_entities(
        real_session.bridge, [source], grid={"rows": 2, "columns": 3, "row_spacing": 10, "column_spacing": 5}
    )
    centers = sorted(tuple(dxf_value(real_session, copy[0], 10)) for copy in result["copies"])
    assert centers == [(0, 10, 0), (5, 0, 0), (5, 10, 0), (10, 0, 0), (10, 10, 0)]


def test_polar_array_turns_copies(real_session, blank):
    source = line(real_session, (10, 0), (11, 0))
    result = construct.copy_entities(real_session.bridge, [source], polar={"count": 4, "center": [0, 0]})
    starts = [value for copy in result["copies"] for value in dxf_value(real_session, copy[0], 10)]
    assert starts == pytest.approx([0, 10, 0, -10, 0, 0, 0, -10, 0], abs=1e-9)
    assert dxf_value(real_session, result["copies"][0][0], 11) == pytest.approx([0, 11, 0], abs=1e-9)


def test_polar_array_can_keep_copies_upright(real_session, blank):
    source = line(real_session, (9, 0), (11, 0))
    result = construct.copy_entities(
        real_session.bridge, [source], polar={"count": 2, "center": [0, 0], "angle": 90, "rotate_items": False}
    )
    copy = result["copies"][0][0]
    assert dxf_value(real_session, copy, 10) == pytest.approx([-1, 10, 0], abs=1e-9)
    assert dxf_value(real_session, copy, 11) == pytest.approx([1, 10, 0], abs=1e-9)


def test_copy_is_one_undo_step(real_session, blank):
    source = line(real_session, (0, 0), (1, 0))
    before = entity_count(real_session)
    construct.copy_entities(real_session.bridge, [source], grid={"rows": 1, "columns": 4, "column_spacing": 2})
    assert entity_count(real_session) == before + 3
    edit.undo(real_session.bridge)
    assert entity_count(real_session) == before


def test_copy_refuses_a_locked_layer(real_session, blank):
    handle = locked_line(real_session)
    with pytest.raises(LispError, match="LK is locked"):
        construct.copy_entities(real_session.bridge, [handle], displacements=[[1, 0]])


# ---- Mirror ----


def test_mirror_keeps_text_readable(real_session, blank):
    handle = text_at(real_session, 10, 0, "ABC")
    before = sysvars(real_session, ["MIRRTEXT"])
    (mirrored,) = construct.mirror_entities(real_session.bridge, [handle], [[0, 0], [0, 1]])["mirrored"]
    assert dxf_value(real_session, mirrored, 10)[0] < 0
    assert dict(read.get_entity(real_session.bridge, mirrored)["dxf"]).get(71, 0) == 0
    assert sysvars(real_session, ["MIRRTEXT"]) == before


def test_mirror_in_place_erases_the_source(real_session, blank):
    source = line(real_session, (1, 0), (2, 0))
    (mirrored,) = construct.mirror_entities(real_session.bridge, [source], [[0, 0], [0, 1]], keep_source=False)["mirrored"]
    assert dxf_value(real_session, mirrored, 10) == pytest.approx([-1, 0, 0])
    assert real_session.bridge.send(f"(entget (handent {lisp_value(source)}))") is None


# ---- Offset ----


def test_offset_goes_toward_the_point(real_session, blank):
    handle = square(real_session, 0, 0, 10)
    before = sysvars(real_session, ["OFFSETDIST", "OSMODE"])
    result = construct.offset_entities(
        real_session.bridge,
        [{"handle": handle, "distance": 1, "toward": [5, 50]}, {"handle": handle, "distance": 1, "toward": [5, 5]}],
    )
    (outer,), (inner,) = result["offsets"]
    assert area(real_session, outer) == pytest.approx(144)
    assert area(real_session, inner) == pytest.approx(64)
    assert sysvars(real_session, ["OFFSETDIST", "OSMODE"]) == before


def test_an_impossible_offset_leaves_nothing(real_session, blank):
    circle = circle_at(real_session, 0, 0, radius=1)
    good = line(real_session, (0, 5), (1, 5))
    before = entity_count(real_session)
    with pytest.raises(LispError, match="could not offset"):
        construct.offset_entities(
            real_session.bridge,
            [{"handle": good, "distance": 1, "toward": [0, 10]}, {"handle": circle, "distance": 2, "toward": [0, 0]}],
        )
    assert entity_count(real_session) == before


# ---- Trim and extend ----


def test_trim_cuts_the_picked_part(real_session, blank):
    target = line(real_session, (0, 0), (10, 0))
    edge = line(real_session, (5, -5), (5, 5))
    result = construct.trim_entities(real_session.bridge, [{"handle": target, "point": [8, 0.2]}], edges=[edge])
    assert result["picks"][0]["result"] == "changed"
    assert dxf_value(real_session, target, 11) == pytest.approx([5, 0, 0])


def test_trimming_the_middle_splits(real_session, blank):
    target = line(real_session, (0, 0), (30, 0))
    edges = [line(real_session, (10, -5), (10, 5)), line(real_session, (20, -5), (20, 5))]
    result = construct.trim_entities(real_session.bridge, [{"handle": target, "point": [15, 0]}], edges=edges)
    (piece,) = result["picks"][0]["created"]
    assert dxf_value(real_session, target, 11) == pytest.approx([10, 0, 0])
    assert dxf_value(real_session, piece, 10) == pytest.approx([20, 0, 0])


def test_trim_with_no_edge_is_refused(real_session, blank):
    target = line(real_session, (0, 0), (10, 0))
    far = line(real_session, (100, -5), (100, 5))
    with pytest.raises(LispError, match="Nothing to trim"):
        construct.trim_entities(real_session.bridge, [{"handle": target, "point": [8, 0]}], edges=[far])
    assert dxf_value(real_session, target, 11) == pytest.approx([10, 0, 0])


def test_extend_reaches_the_boundary(real_session, blank):
    target = line(real_session, (0, 0), (5, 0))
    boundary = line(real_session, (10, -5), (10, 5))
    construct.trim_entities(real_session.bridge, [{"handle": target, "point": [4, 0]}], edges=[boundary], extend=True)
    assert dxf_value(real_session, target, 11) == pytest.approx([10, 0, 0])


def test_trim_refuses_a_locked_target(real_session, blank):
    handle = locked_line(real_session)
    with pytest.raises(LispError, match="LK is locked"):
        construct.trim_entities(real_session.bridge, [{"handle": handle, "point": [0.5, 0.5]}])


# ---- Fillet ----


def test_fillet_adds_an_arc_and_trims_both(real_session, blank):
    first = line(real_session, (0, 0), (10, 0))
    second = line(real_session, (12, 2), (12, 10))
    before = sysvars(real_session, ["FILLETRAD", "TRIMMODE", "OSMODE"])
    result = construct.fillet_entities(
        real_session.bridge, {"handle": first, "point": [5, 0]}, {"handle": second, "point": [12, 5]}, radius=1
    )
    (arc,) = result["created"]
    assert dxf_value(real_session, arc, 0) == "ARC" and dxf_value(real_session, arc, 40) == pytest.approx(1)
    assert dxf_value(real_session, first, 11) == pytest.approx([11, 0, 0])
    assert dxf_value(real_session, second, 10) == pytest.approx([12, 1, 0])
    assert sysvars(real_session, ["FILLETRAD", "TRIMMODE", "OSMODE"]) == before


def test_fillet_with_no_radius_makes_a_corner(real_session, blank):
    first = line(real_session, (0, 0), (10, 0))
    second = line(real_session, (12, 2), (12, 10))
    result = construct.fillet_entities(
        real_session.bridge, {"handle": first, "point": [5, 0]}, {"handle": second, "point": [12, 5]}
    )
    assert result["created"] == []
    assert dxf_value(real_session, first, 11) == pytest.approx([12, 0, 0])


# ---- Replace text ----


def mtext_at(session, value):
    return session.bridge.send(
        f"(entmakex (list '(0 . \"MTEXT\") '(100 . \"AcDbEntity\") '(100 . \"AcDbMText\") '(10 0.0 0.0 0.0) '(40 . 1.0) (cons 1 {lisp_value(value)})))"
    )


def test_replace_reaches_every_kind_of_text(real_session, blank):
    text_at(real_session, 0, 0, "Room 1")
    mtext_at(real_session, "\\fArial|b1;Room\\PRoom")
    add_table(real_session, 1, 1, {(0, 0): "Room"})
    make_block_with_attributes(real_session, "TB", {"NAME": "Room"})
    result = text.replace_text(real_session.bridge, "room", "Prostor")
    assert result["occurrences"] == 5
    assert read.find_text(real_session.bridge, "room")["total"] == 0
    stored = sorted(item["text"] for item in read.find_text(real_session.bridge, "Prostor")["items"])
    assert stored == ["Prostor", "Prostor", "Prostor 1", "\\fArial|b1;Prostor\\PProstor"]


def test_replace_is_one_undo_step(real_session, blank):
    text_at(real_session, 0, 0, "Room")
    text_at(real_session, 0, 5, "Room")
    text.replace_text(real_session.bridge, "Room", "X")
    edit.undo(real_session.bridge)
    assert read.find_text(real_session.bridge, "Room")["total"] == 2


def test_replace_refuses_a_locked_attribute_and_changes_nothing(real_session, blank):
    text_at(real_session, 0, 0, "Room")
    edit.set_layer(real_session.bridge, "LK")
    real_session.bridge.send(
        "(entmakex (list '(0 . \"TEXT\") '(8 . \"LK\") '(10 0.0 5.0 0.0) '(40 . 1.0) '(1 . \"Room\")))"
    )
    edit.set_layer(real_session.bridge, "LK", locked=True)
    with pytest.raises(LispError, match="LK is locked"):
        text.replace_text(real_session.bridge, "Room", "X")
    assert read.find_text(real_session.bridge, "Room")["total"] == 2
