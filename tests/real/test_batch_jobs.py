"""The batch job types that change drawings, schedule blocks or measure, on temporary drawings."""

import hashlib

import pytest

from bricscad_mcp.lispgen import call
from bricscad_mcp.tools import batch, edit, read
from bricscad_mcp.tools.drawing import open_drawing
from real.helpers import make_block_with_attributes, save_as, text_at

pytestmark = pytest.mark.bricscad


def digests(folder):
    return {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(folder.iterdir())}


@pytest.fixture
def sources(real_session, tmp_path):
    """Two drawings in tmp_path/src, each with a title block TB (REV A), the text Soba 1,
    a layer OLD and an unused block SPARE."""
    folder = tmp_path / "src"
    folder.mkdir()
    bridge = real_session.bridge
    for name in ("a.dwg", "b.dwg"):
        bridge.send('(progn (vla-activate (vla-add (mcp:documents))) (getvar "DWGNAME"))')
        make_block_with_attributes(real_session, "TB", {"REV": "A", "NAME": name})
        text_at(real_session, 0, 10, "Soba 1")
        edit.set_layer(bridge, "OLD")
        bridge.send("(entmake '((0 . \"LINE\") (8 . \"OLD\") (10 0.0 0.0 0.0) (11 1.0 0.0 0.0)))")
        bridge.send("(entmake '((0 . \"BLOCK\") (2 . \"SPARE\") (70 . 0) (10 0.0 0.0 0.0)))")
        bridge.send("(entmake '((0 . \"LINE\") (10 0.0 0.0 0.0) (11 1.0 0.0 0.0)))")
        bridge.send("(entmake '((0 . \"ENDBLK\")))")
        save_as(real_session, folder / name)
        bridge.send(call("mcp:close-drawing"))
    return folder


@pytest.fixture
def out(tmp_path):
    folder = tmp_path / "out"
    folder.mkdir()
    return folder


def run(session, job, **arguments):
    return batch.batch_run(session.bridge, batch.parse_job(job), **arguments)


def look_inside(session, path, check):
    """Open a written drawing read-only, run check on its bridge, and close it."""
    open_drawing(session.bridge, str(path))
    try:
        return check(session.bridge)
    finally:
        session.bridge.send(call("mcp:close-drawing"))


def test_set_attributes_in_every_title_block(real_session, sources, out):
    before = digests(sources)
    result = run(real_session, {"type": "set_attributes", "block": "TB", "values": {"rev": "B"}},
                 folder=str(sources), output_folder=str(out))
    assert result["succeeded"] == 2, result
    assert result["files"][0]["result"] == {"inserts": 1, "attributes": 1}
    assert digests(sources) == before
    revisions = look_inside(real_session, out / "a.dwg", lambda bridge: read.read_attributes(bridge)["items"][0]["attributes"])
    assert revisions == {"REV": "B", "NAME": "a.dwg"}


def test_set_attributes_fails_a_file_missing_the_tag(real_session, sources, out):
    result = run(real_session, {"type": "set_attributes", "block": "TB", "values": {"NOPE": "x"}},
                 folder=str(sources), output_folder=str(out))
    assert result["failed"] == 2 and "NOPE" in result["files"][0]["error"]
    assert list(out.iterdir()) == []


def test_replace_text_across_files(real_session, sources, out):
    result = run(real_session, {"type": "replace_text", "find": "soba", "replace": "Prostor"},
                 folder=str(sources), output_folder=str(out))
    assert result["succeeded"] == 2 and result["files"][1]["result"]["occurrences"] == 1
    found = look_inside(real_session, out / "b.dwg", lambda bridge: read.find_text(bridge, "Prostor 1")["total"])
    assert found == 1


def test_rename_layers_skips_missing_ones(real_session, sources, out):
    result = run(real_session, {"type": "rename_layers", "renames": {"OLD": "NEW", "ABSENT": "X"}},
                 files=[str(sources / "a.dwg")], output_folder=str(out))
    assert result["files"][0]["result"] == {"renamed": ["OLD"], "missing": ["ABSENT"]}
    layers = look_inside(real_session, out / "a.dwg", lambda bridge: [item["name"] for item in read.list_layers(bridge)["items"]])
    assert "NEW" in layers and "OLD" not in layers


def test_purge_across_files(real_session, sources, out):
    result = run(real_session, {"type": "purge", "kinds": ["blocks"]}, folder=str(sources), output_folder=str(out))
    assert result["files"][0]["result"] == {"blocks": ["SPARE"]}
    names = look_inside(real_session, out / "a.dwg", lambda bridge: [b["name"] for b in read.list_blocks(bridge)["items"]])
    assert names == ["TB"]


def test_edits_can_replace_sources_only_when_asked(real_session, sources):
    refused = run(real_session, {"type": "purge"}, folder=str(sources), output_folder=str(sources))
    assert refused["refused"] == 2
    done = run(real_session, {"type": "purge", "kinds": ["blocks"]}, folder=str(sources), output_folder=str(sources),
               overwrite=True)
    assert done["succeeded"] == 2


def test_block_schedule_and_quantities_write_nothing(real_session, sources):
    before = digests(sources)
    schedule = run(real_session, {"type": "block_schedule", "attributes": ["REV"]}, folder=str(sources))
    assert schedule["files"][0]["result"]["rows"] == [{"block": "TB", "attributes": {"REV": "A"}, "count": 1}]
    totals = run(real_session, {"type": "quantities", "types": ["LINE"]}, folder=str(sources))
    assert totals["files"][0]["result"]["count"] == 1 and totals["files"][0]["result"]["length"] == pytest.approx(1)
    assert digests(sources) == before
