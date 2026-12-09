import math

import pytest

from bricscad_mcp.errors import LispError
from bricscad_mcp.tools import edit, read
from real.helpers import dxf_value, entity_count

pytestmark = pytest.mark.bricscad


def create(session, *items, layout=None):
    return edit.create_entities(session.bridge, list(items), layout=layout)["created"]


def measured(session, handle):
    return dxf_value(session, handle, 42)


def test_ellipse(real_session, blank):
    (made,) = create(
        real_session, {"type": "ellipse", "center": [0, 0], "major_radius": 10, "minor_radius": 4, "rotation": 30}
    )
    assert made["type"] == "ELLIPSE"
    assert dxf_value(real_session, made["handle"], 40) == pytest.approx(0.4)
    axis = dxf_value(real_session, made["handle"], 11)
    assert axis == pytest.approx([10 * math.cos(math.radians(30)), 5.0, 0.0])


def test_spline_point_and_multileader(real_session, blank):
    spline, point, leader = create(
        real_session,
        {"type": "spline", "fit_points": [[0, 0], [5, 5], [10, 0]]},
        {"type": "point", "position": [1, 2]},
        {"type": "multileader", "points": [[0, 0], [5, 5]], "text": "Note\nsecond line"},
    )
    assert [spline["type"], point["type"], leader["type"]] == ["SPLINE", "POINT", "MULTILEADER"]
    assert read.find_text(real_session.bridge, "second line")["items"][0]["handle"] == leader["handle"]


def test_dimensions_measure(real_session, blank):
    angular, radial, diameter = create(
        real_session,
        {"type": "angular_dimension", "center": [0, 0], "start": [10, 0], "end": [0, 10], "line_point": [5, 5]},
        {"type": "radial_dimension", "center": [20, 0], "chord_point": [25, 0]},
        {"type": "diameter_dimension", "center": [40, 0], "chord_point": [40, 3]},
    )
    assert measured(real_session, angular["handle"]) == pytest.approx(math.pi / 2)
    assert measured(real_session, radial["handle"]) == pytest.approx(5)
    assert measured(real_session, diameter["handle"]) == pytest.approx(6)


def test_table_fills_cells(real_session, blank):
    (table,) = create(
        real_session,
        {"type": "table", "position": [0, 0], "cells": [["Room", "Area"], ["Kitchen", "12.5"]],
         "row_height": 8, "column_width": 30, "text_height": 2.5},
    )
    found = read.find_text(real_session.bridge, "Kitchen")["items"]
    assert [(item["handle"], item["row"], item["column"]) for item in found] == [(table["handle"], 1, 0)]


def test_wipeout_replaces_its_outline(real_session, blank):
    edit.set_layer(real_session.bridge, "MASK")
    before = entity_count(real_session)
    (made,) = create(real_session, {"type": "wipeout", "layer": "MASK", "points": [[0, 0], [10, 0], [10, 10]]})
    assert made["type"] == "WIPEOUT" and made["layer"] == "MASK"
    assert entity_count(real_session) == before + 1


def test_wipeout_refuses_another_layout(real_session, blank):
    before = entity_count(real_session)
    with pytest.raises(LispError, match="current layout"):
        create(real_session, {"type": "wipeout", "points": [[0, 0], [10, 0], [10, 10]]}, layout="Layout1")
    assert entity_count(real_session) == before


def test_revision_cloud_is_a_closed_polyline_of_arcs(real_session, blank):
    (cloud,) = create(
        real_session, {"type": "revision_cloud", "points": [[0, 0], [10, 0], [10, 10], [0, 10]], "arc_length": 2.5}
    )
    assert cloud["type"] == "LWPOLYLINE"
    low, high = cloud["bbox"]
    assert low[0] < 0 and high[0] > 10  # the arcs bulge outwards


def test_a_failed_item_leaves_nothing(real_session, blank):
    before = entity_count(real_session)
    with pytest.raises(LispError):
        create(
            real_session,
            {"type": "point", "position": [0, 0]},
            {"type": "wipeout", "points": [[0, 0], [10, 0], [10, 10]]},
            layout="Layout1",
        )
    assert entity_count(real_session) == before
