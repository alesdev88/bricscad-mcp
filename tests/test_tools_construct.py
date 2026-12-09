import math

import pytest

from bricscad_mcp.lispgen import call
from bricscad_mcp.tools import text
from bricscad_mcp.tools.construct import Grid, Polar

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


# ---- Copy and array ----


async def test_copy_sends_one_displacement_per_copy(started, fake):
    fake.responses["mcp:copy-entities"] = {"copies": [["1B"], ["1C"]]}
    await started.call_tool("bricscad_copy_entities", {"handles": ["1a"], "displacements": [[5, 0], [10, 0, 1]]})
    assert fake.requests[-1] == "(mcp:copy-entities (list \"1A\") (list (list 5.0 0.0 0.0) (list 10.0 0.0 1.0)))"


@pytest.mark.parametrize(
    "arguments",
    [
        {"handles": ["1A"]},
        {"handles": ["1A"], "displacements": [[1, 0]], "grid": {"rows": 2, "columns": 1}},
        {"handles": ["1A"], "displacements": []},
        {"handles": ["1A"], "grid": {"rows": 1, "columns": 1}},
        {"handles": ["1A"], "polar": {"count": 1, "center": [0, 0]}},
        {"handles": ["1A"], "polar": {"count": 3, "center": [0, 0], "angle": 0}},
        {"handles": ["1A"], "polar": {"count": 3, "center": [0, 0], "angle": 400}},
        {"handles": ["1A", "1B"], "grid": {"rows": 40, "columns": 26}},
        {"handles": [], "displacements": [[1, 0]]},
    ],
)
async def test_copy_refuses_bad_input(started, fake, arguments):
    await refused(started, fake, "bricscad_copy_entities", arguments)


def test_grid_skips_the_original_cell():
    grid = Grid(rows=2, columns=3, row_spacing=10, column_spacing=5)
    assert grid.displacements() == [
        [5.0, 0.0, 0.0], [10.0, 0.0, 0.0], [0.0, 10.0, 0.0], [5.0, 10.0, 0.0], [10.0, 10.0, 0.0],
    ]


def test_full_circle_spreads_copies_evenly():
    assert Polar(count=4, center=[0, 0]).angles() == pytest.approx([math.pi / 2, math.pi, 3 * math.pi / 2])


def test_part_circle_fills_end_to_end():
    assert Polar(count=3, center=[0, 0], angle=-90).angles() == pytest.approx([-math.pi / 4, -math.pi / 2])


async def test_polar_sends_radians(started, fake):
    fake.responses["mcp:polar-copies"] = {"copies": [["1B"]]}
    await started.call_tool(
        "bricscad_copy_entities",
        {"handles": ["1A"], "polar": {"count": 2, "center": [1, 2], "angle": 180, "rotate_items": False}},
    )
    assert fake.requests[-1] == call("mcp:polar-copies", ["1A"], [1.0, 2.0, 0.0], [math.pi], False)


# ---- Mirror ----


async def test_mirror_sends_line_and_switches(started, fake):
    fake.responses["mcp:mirror-entities"] = {"mirrored": ["1B"], "source_kept": False}
    await started.call_tool(
        "bricscad_mirror_entities", {"handles": ["1A"], "line": [[0, 0], [0, 1]], "keep_source": False}
    )
    assert fake.requests[-1] == '(mcp:mirror-entities (list "1A") (list 0.0 0.0 0.0) (list 0.0 1.0 0.0) nil nil)'


@pytest.mark.parametrize("line", [[[0, 0]], [[0, 0], [0, 0]], [[0, 0], [1, 1], [2, 2]]])
async def test_mirror_refuses_a_bad_line(started, fake, line):
    await refused(started, fake, "bricscad_mirror_entities", {"handles": ["1A"], "line": line})


# ---- Offset ----


async def test_offset_sends_each_item(started, fake):
    fake.responses["mcp:offset-entities"] = {"offsets": [["1B"]]}
    await started.call_tool(
        "bricscad_offset_entities", {"offsets": [{"handle": "1a", "distance": 2.5, "toward": [0, 10]}]}
    )
    assert fake.requests[-1] == '(mcp:offset-entities (list (list "1A" 2.5 (list 0.0 10.0 0.0))))'


@pytest.mark.parametrize(
    "offsets",
    [[], [{"handle": "1A", "distance": 0, "toward": [0, 1]}], [{"handle": "x)", "distance": 1, "toward": [0, 1]}]],
)
async def test_offset_refuses_bad_items(started, fake, offsets):
    await refused(started, fake, "bricscad_offset_entities", {"offsets": offsets})


# ---- Trim and fillet ----


async def test_trim_sends_edges_and_picks(started, fake):
    fake.responses["mcp:trim-entities"] = {"picks": []}
    await started.call_tool(
        "bricscad_trim_entities", {"picks": [{"handle": "1a", "point": [8, 0]}], "edges": ["2b"], "extend": True}
    )
    assert fake.requests[-1] == '(mcp:trim-entities (list "2B") (list (list "1A" (list 8.0 0.0 0.0))) T)'


async def test_trim_without_edges_sends_none(started, fake):
    fake.responses["mcp:trim-entities"] = {"picks": []}
    await started.call_tool("bricscad_trim_entities", {"picks": [{"handle": "1A", "point": [8, 0]}]})
    assert fake.requests[-1] == '(mcp:trim-entities nil (list (list "1A" (list 8.0 0.0 0.0))) nil)'


async def test_trim_refuses_no_picks(started, fake):
    await refused(started, fake, "bricscad_trim_entities", {"picks": []})


async def test_fillet_sends_radius(started, fake):
    fake.responses["mcp:fillet-entities"] = {"created": ["1C"]}
    await started.call_tool(
        "bricscad_fillet_entities",
        {"first": {"handle": "1A", "point": [5, 0]}, "second": {"handle": "1B", "point": [10, 5]}, "radius": 2},
    )
    assert fake.requests[-1] == (
        '(mcp:fillet-entities (list "1A" (list 5.0 0.0 0.0)) (list "1B" (list 10.0 5.0 0.0)) 2.0)'
    )


@pytest.mark.parametrize(
    "arguments",
    [
        {"first": {"handle": "1A", "point": [0, 0]}, "second": {"handle": "01a", "point": [1, 0]}},
        {"first": {"handle": "1A", "point": [0, 0]}, "second": {"handle": "1B", "point": [1, 0]}, "radius": -1},
    ],
)
async def test_fillet_refuses_bad_input(started, fake, arguments):
    await refused(started, fake, "bricscad_fillet_entities", arguments)


# ---- Replace text ----


def test_mtext_pieces_keep_codes_apart():
    assert text.mtext_pieces("{\\fArial|b1;Room}\\PA\\H2.5;b\\U+00B0") == [
        (False, "{"), (False, "\\fArial|b1;"), (True, "Room"), (False, "}"), (False, "\\P"),
        (True, "A"), (False, "\\H2.5;"), (True, "b"), (False, "\\U+00B0"),
    ]


def pattern(find, case_sensitive=False):
    import re

    return re.compile(re.escape(find), 0 if case_sensitive else re.IGNORECASE)


def test_replace_never_touches_format_codes():
    assert text.replace_in("\\fArial;Arial\\PP", "MTEXT", pattern("p"), "x") == ("\\fArial;Arial\\Px", 1)
    assert text.replace_in("\\fArial;Arial", "MTEXT", pattern("arial"), "Helvetica") == ("\\fArial;Helvetica", 1)


def test_replacement_is_escaped_in_mtext_only():
    assert text.replace_in("a", "MTEXT", pattern("a"), "{1}\\x\nb") == ("\\{1\\}\\\\x\\Pb", 1)
    assert text.replace_in("a", "TEXT", pattern("a"), "{1}\\x") == ("{1}\\x", 1)


def test_case_sensitive_replace():
    assert text.replace_in("Aa", "TEXT", pattern("a", True), "b") == ("Ab", 1)


def found(*items, total=None):
    return {"items": list(items), "total": len(items) if total is None else total, "limit": 2000, "offset": 0}


def item(handle, kind, value, layout="Model", **extra):
    return {"handle": handle, "type": kind, "text": value, "layer": "0", "layout": layout, "position": [0, 0, 0], **extra}


async def test_replace_sends_before_and_after(started, fake):
    fake.responses["mcp:find-text"] = found(item("1A", "TEXT", "Room 1"), item("2B", "ACAD_TABLE", "Room", row=1, column=0))
    fake.responses["mcp:replace-texts"] = {"changed": 2}
    result = await started.call_tool("bricscad_replace_text", {"find": "room", "replace": "Space"})
    assert fake.requests[-1] == call(
        "mcp:replace-texts", [["1A", None, None, "Room 1", "Space 1"], ["2B", 1, 0, "Room", "Space"]]
    )
    assert result.structured_content["occurrences"] == 2


async def test_dry_run_changes_nothing(started, fake):
    fake.responses["mcp:find-text"] = found(item("1A", "TEXT", "Room 1"))
    result = await started.call_tool("bricscad_replace_text", {"find": "Room", "replace": "Space", "dry_run": True})
    assert not any(request.startswith("(mcp:replace-texts") for request in fake.requests)
    assert result.structured_content["changes"][0]["text"] == "Space 1"


async def test_replace_keeps_to_the_layout(started, fake):
    fake.responses["mcp:find-text"] = found(item("1A", "TEXT", "Room", layout="A1"), item("2B", "TEXT", "Room"))
    fake.responses["mcp:replace-texts"] = {"changed": 1}
    await started.call_tool("bricscad_replace_text", {"find": "Room", "replace": "X", "layout": "a1"})
    assert fake.requests[-1] == call("mcp:replace-texts", [["1A", None, None, "Room", "X"]])


async def test_replace_skips_matches_only_in_codes(started, fake):
    fake.responses["mcp:find-text"] = found(item("1A", "MTEXT", "a\\Pb"))
    result = await started.call_tool("bricscad_replace_text", {"find": "p", "replace": "x"})
    assert result.structured_content["entities"] == 0
    assert not any(request.startswith("(mcp:replace-texts") for request in fake.requests)


@pytest.mark.parametrize("kind", ["TEXT", "ATTRIB"])
async def test_replace_refuses_a_line_break_in_one_line_text(started, fake, kind):
    fake.responses["mcp:find-text"] = found(item("1A", kind, "a"))
    result = await started.call_tool("bricscad_replace_text", {"find": "a", "replace": "b\nc"})
    assert result.is_error
    assert not any(request.startswith("(mcp:replace-texts") for request in fake.requests)


async def test_replace_refuses_emptying_text(started, fake):
    fake.responses["mcp:find-text"] = found(item("1A", "TEXT", "a"))
    result = await started.call_tool("bricscad_replace_text", {"find": "a", "replace": ""})
    assert result.is_error


async def test_replace_reads_every_page(started, fake):
    pages = iter([found(item("1A", "TEXT", "a"), total=2), found(item("2B", "TEXT", "a"), total=2)])
    fake.responses["mcp:find-text"] = lambda expr: next(pages)
    fake.responses["mcp:replace-texts"] = {"changed": 2}
    result = await started.call_tool("bricscad_replace_text", {"find": "a", "replace": "b"})
    assert result.structured_content["entities"] == 2


async def test_replace_refuses_an_empty_search(started, fake):
    await refused(started, fake, "bricscad_replace_text", {"find": "", "replace": "x"})
