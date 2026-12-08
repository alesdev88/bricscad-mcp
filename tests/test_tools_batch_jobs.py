"""The batch job types that change drawings, schedule blocks or measure."""

import pytest

from bricscad_mcp.lispgen import call

pytestmark = pytest.mark.anyio


def drawing(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"AC1032" + b"\0" * 64)
    return path


@pytest.fixture
def src(tmp_path):
    drawing(tmp_path / "src" / "a.dwg")
    return tmp_path / "src"


@pytest.fixture
async def started(client, fake):
    await client.call_tool("bricscad_start", {})
    fake.responses["mcp:save-state"] = {"path": "/x/Drawing1.dwg", "titled": 0, "read_only": False, "other_open": []}
    fake.requests.clear()
    return client


def batch_calls(fake):
    return [r for r in fake.requests if r.startswith("(mcp:batch-file")]


def saving(expr):
    """The fake BricsCAD writes the temporary file a save worker names, as BricsCAD would."""
    path = expr.rsplit('"', 2)[-2]
    with open(path, "wb") as file:
        file.write(b"AC1032")
    return {"inserts": 1, "attributes": 1}


@pytest.mark.parametrize(
    "job",
    [
        {"type": "set_attributes", "block": "TB", "values": {"REV": "B"}},
        {"type": "replace_text", "find": "a", "replace": "b"},
        {"type": "rename_layers", "renames": {"old": "new"}},
        {"type": "purge"},
    ],
)
async def test_edit_jobs_need_an_output_folder(started, src, job):
    result = await started.call_tool("bricscad_batch_run", {"job": job, "folder": str(src), "dry_run": True})
    assert result.is_error and "output_folder" in result.content[0].text


async def test_edit_jobs_plan_a_dwg(started, src, tmp_path):
    out = tmp_path / "out"
    out.mkdir()
    result = await started.call_tool(
        "bricscad_batch_run",
        {"job": {"type": "purge"}, "folder": str(src), "output_folder": str(out), "dry_run": True},
    )
    assert result.structured_content["files"][0]["outputs"] == [(out / "a.dwg").as_posix()]


@pytest.mark.parametrize(
    "job",
    [
        {"type": "set_attributes", "block": "TB", "values": {}},
        {"type": "set_attributes", "block": "TB", "values": {"A": "x\ny"}},
        {"type": "rename_layers", "renames": {"0": "x"}},
        {"type": "rename_layers", "renames": {"a": "b*"}},
        {"type": "purge", "kinds": ["views"]},
        {"type": "replace_text", "find": "", "replace": "b"},
    ],
)
async def test_bad_jobs_are_refused(started, fake, src, tmp_path, job):
    result = await started.call_tool(
        "bricscad_batch_run", {"job": job, "folder": str(src), "output_folder": str(tmp_path), "dry_run": True}
    )
    assert result.is_error


async def test_set_attributes_sends_the_worker_and_saves(started, fake, src, tmp_path):
    out = tmp_path / "out"
    out.mkdir()
    fake.responses["mcp:batch-file"] = saving
    result = await started.call_tool(
        "bricscad_batch_run",
        {"job": {"type": "set_attributes", "block": "TB*", "values": {"REV": "B"}}, "folder": str(src),
         "output_folder": str(out)},
    )
    assert result.structured_content["succeeded"] == 1, result.structured_content
    (sent,) = batch_calls(fake)
    assert sent.startswith(call("mcp:batch-file", (src / "a.dwg").as_posix(), "mcp:batch-edit-save")[:-1])
    assert '"mcp:batch-set-attributes" (list "TB*" nil (list (list "REV" "B")))' in sent
    assert (out / "a.dwg").exists()
    assert result.structured_content["files"][0]["result"] == {"inserts": 1, "attributes": 1}


async def test_replace_text_reads_then_saves(started, fake, src, tmp_path):
    out = tmp_path / "out"
    out.mkdir()
    answers = iter([
        {"items": [{"handle": "1A", "type": "TEXT", "text": "Room", "layer": "0", "layout": "Model", "position": [0, 0, 0]}],
         "total": 1, "limit": 1000000, "offset": 0},
        None,
    ])

    def respond(expr):
        value = next(answers)
        if value is None:
            return saving(expr)
        return value

    fake.responses["mcp:batch-file"] = respond
    result = await started.call_tool(
        "bricscad_batch_run",
        {"job": {"type": "replace_text", "find": "room", "replace": "Space"}, "folder": str(src), "output_folder": str(out)},
    )
    entry = result.structured_content["files"][0]
    assert entry["status"] == "ok" and entry["result"]["occurrences"] == 1
    first, second = batch_calls(fake)
    assert '"mcp:find-text" (list "room" nil 1000000 0)' in first
    assert '"mcp:replace-texts-now" (list (list (list "1A" nil nil "Room" "Space")))' in second


async def test_block_schedule_job_groups_per_file(started, fake, src):
    fake.responses["mcp:batch-file"] = {"items": [
        {"handle": "1", "block": "Door", "layer": "0", "layout": "Model", "position": [0, 0, 0], "rotation": 0.0,
         "scale": [1, 1], "attributes": {"TYPE": "D1"}},
        {"handle": "2", "block": "Door", "layer": "0", "layout": "Model", "position": [0, 0, 0], "rotation": 0.0,
         "scale": [1, 1], "attributes": {"TYPE": "D1"}},
    ]}
    result = await started.call_tool("bricscad_batch_run", {"job": {"type": "block_schedule"}, "folder": str(src)})
    (row,) = result.structured_content["files"][0]["result"]["rows"]
    assert row == {"block": "Door", "attributes": {"TYPE": "D1"}, "count": 2}


async def test_quantities_job_adds_up_per_file(started, fake, src):
    fake.responses["mcp:batch-file"] = {"items": [
        {"handle": "1", "type": "HATCH", "layer": "A", "layout": "Model", "length": None, "area": 3.0, "closed": True},
    ], "skipped": 0, "units": 6}
    result = await started.call_tool("bricscad_batch_run", {"job": {"type": "quantities", "types": ["hatch"]}, "folder": str(src)})
    totals = result.structured_content["files"][0]["result"]
    assert totals["area"] == 3.0 and totals["units"] == "meters"
    assert '"mcp:measure-entities" (list "HATCH" nil nil nil)' in batch_calls(fake)[0]
