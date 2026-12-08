import math

import pytest
from pydantic import TypeAdapter, ValidationError

from bricscad_mcp.errors import BricsCADError
from bricscad_mcp.tools import edit
from bricscad_mcp.tools.shapes import CLOUD_BULGE, Entity

pytestmark = pytest.mark.anyio


def wire(item):
    return TypeAdapter(Entity).validate_python(item).to_wire()


def test_ellipse_stores_axis_and_ratio():
    kind, _, center, axis, ratio, start, end = wire(
        {"type": "ellipse", "center": [1, 2], "major_radius": 10, "minor_radius": 5, "rotation": 90}
    )
    assert kind == "ellipse" and center == [1.0, 2.0, 0.0]
    assert axis == pytest.approx([0, 10, 0], abs=1e-9) and ratio == 0.5
    assert (start, end) == pytest.approx((0, 2 * math.pi))


def test_ellipse_with_a_longer_minor_radius_turns_its_axis():
    _, _, _, axis, ratio, start, end = wire(
        {"type": "ellipse", "center": [0, 0], "major_radius": 5, "minor_radius": 10, "start_angle": 90, "end_angle": 180}
    )
    assert axis == pytest.approx([0, 10, 0], abs=1e-9) and ratio == 0.5
    assert (start, end) == pytest.approx((0, math.pi / 2))


def test_spline_flattens_fit_points():
    assert wire({"type": "spline", "fit_points": [[0, 0], [1, 1], [2, 0, 3]]})[2] == [0, 0, 0, 1, 1, 0, 2, 0, 3]


def test_multileader_turns_line_breaks_into_codes():
    assert wire({"type": "multileader", "points": [[0, 0], [5, 5]], "text": "a\nb"})[3] == "a\\Pb"


def test_diameter_dimension_finds_the_opposite_point():
    assert wire({"type": "diameter_dimension", "center": [10, 0], "chord_point": [15, 0]}) == [
        "diameter-dimension", "0", [15.0, 0.0, 0.0], [5.0, 0.0, 0.0], 0.0,
    ]


def test_table_pads_short_rows():
    item = {"type": "table", "position": [0, 0], "cells": [["a", "b"], ["c"]], "row_height": 8, "column_width": 30}
    assert wire(item)[2:7] == [[0.0, 0.0, 0.0], 2, 2, 8.0, 30.0]
    assert wire(item)[7] == [["a", "b"], ["c", ""]]


def test_revision_cloud_bulges_outwards():
    kind, _, vertices, bulges, closed, _ = wire(
        {"type": "revision_cloud", "points": [[0, 0], [10, 0], [10, 10], [0, 10]], "arc_length": 2.5}
    )
    assert kind == "polyline" and closed and len(vertices) == 16
    assert bulges == [CLOUD_BULGE] * 16
    clockwise = wire({"type": "revision_cloud", "points": [[0, 0], [0, 10], [10, 10], [10, 0]], "arc_length": 5})
    assert clockwise[3][0] == -CLOUD_BULGE


@pytest.mark.parametrize(
    "item",
    [
        {"type": "spline", "fit_points": [[0, 0], [1, 1]]},
        {"type": "ellipse", "center": [0, 0], "major_radius": 0, "minor_radius": 1},
        {"type": "multileader", "points": [[0, 0]], "text": "a"},
        {"type": "table", "position": [0, 0], "cells": [], "row_height": 1, "column_width": 1},
        {"type": "wipeout", "points": [[0, 0], [1, 1]]},
    ],
)
def test_bad_shapes_are_refused(item):
    with pytest.raises(ValidationError):
        TypeAdapter(Entity).validate_python(item)


@pytest.mark.parametrize(
    "item",
    [
        {"type": "revision_cloud", "points": [[0, 0], [1, 1], [2, 2]], "arc_length": 1},
        {"type": "revision_cloud", "points": [[0, 0], [1000, 0], [1000, 1000]], "arc_length": 0.1},
        {"type": "radial_dimension", "center": [0, 0], "chord_point": [0, 0]},
    ],
)
def test_impossible_shapes_are_tool_errors(item):
    with pytest.raises(BricsCADError, match="Invalid input"):
        edit.create_entities(None, [item])


async def test_new_types_reach_lisp(client, fake):
    await client.call_tool("bricscad_start", {})
    fake.responses["mcp:create-entities"] = {"created": [], "count": 1}
    await client.call_tool("bricscad_create_entities", {"entities": [{"type": "point", "position": [1, 2]}]})
    assert fake.requests[-1] == '(mcp:create-entities nil (list (list "point" "0" (list 1.0 2.0 0.0))))'
