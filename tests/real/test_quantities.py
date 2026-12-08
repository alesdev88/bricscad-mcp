import csv

import pytest

from bricscad_mcp.tools import edit, quantities
from real.helpers import circle_at, line_at, make_block_with_attributes, save_as, text_at

pytestmark = pytest.mark.bricscad


def rectangle(session, x, y, width, height, layer="0"):
    return edit.create_entities(
        session.bridge,
        [{"type": "polyline", "layer": layer, "closed": True,
          "vertices": [[x, y], [x + width, y], [x + width, y + height], [x, y + height]]}],
    )["created"][0]["handle"]


def test_quantities_measure_rooms_and_lines(real_session, blank):
    edit.set_layer(real_session.bridge, "ROOMS")
    rectangle(real_session, 0, 0, 4, 5, layer="ROOMS")
    rectangle(real_session, 10, 0, 3, 3, layer="ROOMS")
    edit.create_entities(real_session.bridge, [{"type": "hatch", "points": [[0, 10], [2, 10], [2, 12], [0, 12]]}])
    line_at(real_session, 20, 0)
    text_at(real_session, 0, 0, "skipped")
    result = quantities.quantities(real_session.bridge)
    rooms = next(group for group in result["groups"] if group["layer"] == "ROOMS")
    assert rooms["count"] == 2 and rooms["area"] == pytest.approx(29) and rooms["length"] == pytest.approx(30)
    assert result["skipped"] == 1
    zero = next(group for group in result["groups"] if group["layer"] == "0")
    assert zero["area"] == pytest.approx(4) and zero["length"] == pytest.approx(2 ** 0.5)


def test_circle_area(real_session, blank):
    circle_at(real_session, 0, 0, radius=2)
    result = quantities.quantities(real_session.bridge, types=["CIRCLE"], group_by="none")
    assert result["area"] == pytest.approx(3.141592653589793 * 4)


def test_quantities_csv(real_session, blank, tmp_path):
    rectangle(real_session, 0, 0, 2, 2)
    target = tmp_path / "areas.csv"
    quantities.quantities(real_session.bridge, csv_path=str(target), delimiter=";")
    rows = list(csv.reader(target.read_text(encoding="utf-8-sig").splitlines(), delimiter=";"))
    assert rows[1][1] == "LWPOLYLINE" and float(rows[1][6]) == pytest.approx(4)


def test_block_schedule_counts_attribute_values(real_session, blank):
    make_block_with_attributes(real_session, "DOOR", {"TYPE": "D1"}, inserts=2)
    make_block_with_attributes(real_session, "WIN", {"TYPE": "W1"})
    result = quantities.block_schedule(real_session.bridge)
    assert result["blocks"] == {"DOOR": 2, "WIN": 1}
    assert [(row["block"], row["attributes"]["TYPE"], row["count"]) for row in result["rows"]] == [
        ("DOOR", "D1", 2), ("WIN", "W1", 1),
    ]


def test_block_schedule_lists_inserts(real_session, blank):
    make_block_with_attributes(real_session, "DOOR", {"TYPE": "D1"})
    (row,) = quantities.block_schedule(real_session.bridge, block="DOOR", group=False)["rows"]
    assert row["layer"] == "0" and row["position"] == [0.0, 0.0, 0.0]


def test_compare_with_an_earlier_revision(real_session, blank, tmp_path):
    keep = line_at(real_session, 0, 0)
    move = line_at(real_session, 5, 0)
    gone = line_at(real_session, 10, 0)
    edit.set_layer(real_session.bridge, "OLD")
    earlier = tmp_path / "rev-a.dwg"
    save_as(real_session, earlier)
    save_as(real_session, tmp_path / "rev-b.dwg")  # rev-a stays on disk, closed
    edit.modify_entities(real_session.bridge, [move], move=[0, 3])
    edit.erase_entities(real_session.bridge, [gone])
    circle_at(real_session, 20, 0)
    result = quantities.compare_drawings(real_session.bridge, str(earlier))
    assert result["unchanged"] == 1
    assert [item["handle"] for item in result["changed"]["items"]] == [move]
    assert result["removed"]["by_type"] == {"LINE": 1} and result["removed"]["items"][0]["handle"] == gone
    assert result["added"]["by_type"] == {"CIRCLE": 1}
    assert result["layers"] == {"added": [], "removed": []}
    assert keep not in [item["handle"] for item in result["changed"]["items"]]
    assert result["current_drawing_now"].endswith("rev-b.dwg")
