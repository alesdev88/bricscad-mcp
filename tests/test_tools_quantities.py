import csv

import pytest

from bricscad_mcp.tools import quantities

pytestmark = pytest.mark.anyio

STATE = {"path": "", "titled": 0, "read_only": False, "other_open": []}


@pytest.fixture
async def started(client, fake):
    await client.call_tool("bricscad_start", {})
    fake.responses["mcp:save-state"] = STATE
    fake.requests.clear()
    return client


def measured(*items, skipped=0, units=4):
    return {"items": list(items), "skipped": skipped, "units": units}


def item(handle, kind="LWPOLYLINE", layer="0", layout="Model", length=None, area=None, closed=False):
    return {"handle": handle, "type": kind, "layer": layer, "layout": layout, "length": length, "area": area, "closed": closed}


async def test_quantities_add_up_by_layer(started, fake):
    fake.responses["mcp:measure-entities"] = measured(
        item("1", layer="A", length=10.0, area=6.0, closed=True),
        item("2", layer="A", kind="HATCH", area=4.0, closed=True),
        item("3", layer="B", kind="LINE", length=2.5),
        skipped=3,
    )
    result = (await started.call_tool("bricscad_quantities", {"types": ["lwpolyline", "hatch"]})).structured_content
    assert fake.requests[-1] == '(mcp:measure-entities "LWPOLYLINE,HATCH" nil nil nil)'
    assert result["units"] == "millimeters" and result["skipped"] == 3
    assert result["area"] == 10.0 and result["length"] == 12.5
    assert result["groups"] == [
        {"layer": "A", "count": 2, "length": 10.0, "area": 10.0, "closed": 2},
        {"layer": "B", "count": 1, "length": 2.5, "area": 0.0, "closed": 0},
    ]


async def test_quantities_write_csv(started, fake, tmp_path):
    fake.responses["mcp:measure-entities"] = measured(item("1", layer="Č", length=1.5, area=2.0, closed=True))
    target = tmp_path / "q.csv"
    result = (
        await started.call_tool("bricscad_quantities", {"csv_path": str(target), "delimiter": ";", "group_by": "none"})
    ).structured_content
    assert result["csv"]["rows"] == 1 and result["groups"][0]["none"] == "all"
    raw = target.read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf")
    rows = list(csv.reader(raw.decode("utf-8-sig").splitlines(), delimiter=";"))
    assert rows == [["handle", "type", "layer", "layout", "closed", "length", "area"], ["1", "LWPOLYLINE", "Č", "Model", "True", "1.5", "2.0"]]


async def test_quantities_refuse_to_overwrite_csv(started, fake, tmp_path):
    fake.responses["mcp:measure-entities"] = measured()
    target = tmp_path / "q.csv"
    target.write_text("keep")
    result = await started.call_tool("bricscad_quantities", {"csv_path": str(target)})
    assert result.is_error and target.read_text() == "keep"


@pytest.mark.parametrize("arguments", [{"group_by": "color"}, {"bbox": [1, 1, 0, 0]}])
async def test_quantities_refuse_bad_input(started, fake, arguments):
    result = await started.call_tool("bricscad_quantities", arguments)
    assert result.is_error


def insert(handle, block, layer="0", **attributes):
    return {"handle": handle, "block": block, "layer": layer, "layout": "Model", "position": [1.0, 2.0, 0.0],
            "rotation": 0.0, "scale": [1.0, 1.0], "attributes": attributes}


async def test_schedule_groups_by_attribute_values(started, fake, tmp_path):
    fake.responses["mcp:block-inserts"] = {"items": [
        insert("1", "Door", TYPE="D1", width="900"),
        insert("2", "Door", TYPE="D1", WIDTH="900"),
        insert("3", "Door", TYPE="D2", WIDTH="800"),
        insert("4", "Chair"),
    ]}
    target = tmp_path / "s.csv"
    result = (await started.call_tool("bricscad_block_schedule", {"csv_path": str(target)})).structured_content
    assert result["attributes"] == ["TYPE", "WIDTH"]
    assert result["blocks"] == {"Chair": 1, "Door": 3}
    assert [(row["block"], row["attributes"], row["count"]) for row in result["rows"]] == [
        ("Chair", {"TYPE": None, "WIDTH": None}, 1),
        ("Door", {"TYPE": "D1", "WIDTH": "900"}, 2),
        ("Door", {"TYPE": "D2", "WIDTH": "800"}, 1),
    ]
    rows = list(csv.reader(target.read_text(encoding="utf-8-sig").splitlines()))
    assert rows[0] == ["block", "TYPE", "WIDTH", "count"] and rows[2] == ["Door", "D1", "900", "2"]


async def test_schedule_per_insert(started, fake):
    fake.responses["mcp:block-inserts"] = {"items": [insert("1", "Door", TYPE="D1", WIDTH="900")]}
    result = (
        await started.call_tool("bricscad_block_schedule", {"block": "Door", "group": False, "attributes": ["width"]})
    ).structured_content
    assert fake.requests[-1] == '(mcp:block-inserts "Door" nil)'
    assert result["rows"][0]["attributes"] == {"WIDTH": "900"} and result["rows"][0]["handle"] == "1"


def signatures(drawing, *entities, layers=("0",), blocks=()):
    return {"drawing": drawing, "entities": [list(entity) for entity in entities], "layers": list(layers), "blocks": list(blocks)}


def line(handle, start, layer="0"):
    return [handle, "LINE", layer, "Model", [[0, "LINE"], [8, layer], [10, *start], [11, 5.0, 5.0, 0.0]]]


def test_compare_finds_added_removed_and_changed():
    current = signatures("a.dwg", line("1A", [0.0, 0.0, 0.0]), line("2B", [1.0, 0.0, 0.0]), line("3C", [2.0, 0.0, 0.0]),
                         layers=("0", "OLD"), blocks=("Door",))
    other = signatures("b.dwg", line("1A", [0.0, 0.0, 0.0]), line("2B", [1.5, 0.0, 0.0]), line("4D", [9.0, 0.0, 0.0]),
                       layers=("0", "NEW"), blocks=("Door", "Window"))
    result = quantities.compare(current, other)
    assert result["unchanged"] == 1
    assert result["changed"]["count"] == 1 and result["changed"]["items"][0]["codes"] == [10]
    assert [item["handle"] for item in result["added"]["items"]] == ["4D"]
    assert [item["handle"] for item in result["removed"]["items"]] == ["3C"]
    assert result["layers"] == {"added": ["NEW"], "removed": ["OLD"]}
    assert result["blocks"] == {"added": ["Window"], "removed": []}


def test_compare_ignores_tiny_differences_and_new_handles_for_the_same_thing():
    current = signatures("a.dwg", line("1A", [0.0, 0.0, 0.0]), line("2B", [1.0, 0.0, 0.0]))
    other = signatures("b.dwg", line("1A", [0.0000001, 0.0, 0.0]), line("9F", [1.0, 0.0, 0.0]))
    result = quantities.compare(current, other)
    assert result["unchanged"] == 2
    assert result["added"]["count"] == result["removed"]["count"] == result["changed"]["count"] == 0


async def test_compare_refuses_a_drawing_that_is_open(started, fake, tmp_path):
    other = tmp_path / "b.dwg"
    other.write_bytes(b"x")
    fake.responses["mcp:save-state"] = STATE | {"other_open": [other.as_posix()]}
    result = await started.call_tool("bricscad_compare_drawings", {"other_path": str(other)})
    assert result.is_error and "open in BricsCAD" in result.content[0].text


async def test_compare_refuses_a_missing_file(started, fake, tmp_path):
    result = await started.call_tool("bricscad_compare_drawings", {"other_path": str(tmp_path / "none.dwg")})
    assert result.is_error and fake.requests == []
