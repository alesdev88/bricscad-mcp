"""Quantities, block schedules and comparing drawings. Nothing here changes a drawing.

LISP measures and lists; Python adds up, groups, compares and writes CSV, so the totals and the
file follow rules that are easy to test.
"""

import csv
import io
import math
from collections import Counter
from pathlib import Path
from typing import Any, Literal

from ..bridge import Bridge
from ..errors import BricsCADError, SafetyRefused
from ..lispgen import call
from ..server import mcp
from . import CHANGES_STATE, READ_ONLY
from .edit import is_same_file
from .export import check_output_target, write_through_temporary
from .read import _checked_bbox, _run

UNITS = {
    0: "unitless", 1: "inches", 2: "feet", 3: "miles", 4: "millimeters", 5: "centimeters", 6: "meters",
    7: "kilometers", 8: "microinches", 9: "mils", 10: "yards", 11: "angstroms", 12: "nanometers",
    13: "microns", 14: "decimeters", 15: "decameters", 16: "hectometers", 17: "gigameters",
    18: "astronomical units", 19: "light years", 20: "parsecs",
}
GroupBy = Literal["layer", "type", "layout", "none"]
MAX_REPORTED = 200


def write_csv(bridge: Bridge, path: str, header: list[str], rows: list[list[Any]], overwrite: bool, delimiter: str) -> dict[str, Any]:
    """Write rows as UTF-8 CSV with a byte order mark, so Excel reads č and ž, through a temporary file."""
    if delimiter not in (",", ";", "\t"):
        raise BricsCADError("delimiter must be a comma, a semicolon or a tab.")
    target = check_output_target(path, ".csv", bridge.send(call("mcp:save-state")), overwrite)
    buffer = io.StringIO()
    writer = csv.writer(buffer, delimiter=delimiter, lineterminator="\r\n")
    writer.writerow(header)
    writer.writerows([["" if value is None else value for value in row] for row in rows])
    data = buffer.getvalue().encode("utf-8-sig")
    result = write_through_temporary(target, lambda temporary: temporary.write_bytes(data))
    return {**result, "rows": len(rows)}


# ---- Quantities ----


def quantities(
    bridge: Bridge,
    types: list[str] | None = None,
    layer: str | None = None,
    bbox: list[float] | None = None,
    layout: str | None = None,
    group_by: str = "layer",
    csv_path: str | None = None,
    overwrite: bool = False,
    delimiter: str = ",",
    timeout: float = 120.0,
) -> dict[str, Any]:
    if group_by not in ("layer", "type", "layout", "none"):
        raise BricsCADError("group_by must be layer, type, layout or none.")
    joined = ",".join(name.upper() for name in types) if types else None
    measured = bridge.send(call("mcp:measure-entities", joined, layer, _checked_bbox(bbox), layout), timeout)
    result = summarise(measured, group_by)
    if csv_path is not None:
        header = ["handle", "type", "layer", "layout", "closed", "length", "area"]
        rows = [[item[key] for key in header] for item in measured["items"]]
        result["csv"] = write_csv(bridge, csv_path, header, rows, overwrite, delimiter)
    return result


def summarise(measured: dict[str, Any], group_by: str) -> dict[str, Any]:
    """Totals and per-group totals for what mcp:measure-entities returned."""
    items = measured["items"]
    groups: dict[str, dict[str, Any]] = {}
    for item in items:
        key = "all" if group_by == "none" else item[group_by]
        group = groups.setdefault(key, {group_by: key, "count": 0, "length": 0.0, "area": 0.0, "closed": 0})
        group["count"] += 1
        group["length"] += item["length"] or 0.0
        group["area"] += item["area"] or 0.0
        group["closed"] += bool(item["closed"])
    result: dict[str, Any] = {
        "units": UNITS.get(measured["units"], f"code {measured['units']}"),
        "count": len(items),
        "skipped": measured["skipped"],
        "length": math.fsum(item["length"] or 0.0 for item in items),
        "area": math.fsum(item["area"] or 0.0 for item in items),
        "groups": sorted(groups.values(), key=lambda group: str(group[group_by])),
        "items": items[:MAX_REPORTED],
    }
    return result


@mcp.tool(annotations=CHANGES_STATE)
async def bricscad_quantities(
    types: list[str] | None = None,
    layer: str | None = None,
    bbox: list[float] | None = None,
    layout: str | None = None,
    group_by: GroupBy = "layer",
    csv_path: str | None = None,
    overwrite: bool = False,
    delimiter: str = ",",
    timeout: float = 120.0,
) -> dict[str, Any]:
    """Measure lengths and areas: totals and totals per layer, type or layout. The drawing is not changed.

    Lines, arcs, circles, ellipses, splines and polylines give their length, and closed ones their
    area too. Hatches give their area, regions their area and perimeter. Other entities are skipped
    and counted. Areas are in square drawing units, and units names them.
    types, layer, bbox, layout: as for bricscad_query_entities.
    csv_path: also write one row per measured entity to this .csv file. delimiter: "," by default,
      ";" for Excel where the decimal mark is a comma. overwrite: true replaces an existing file.
    Returns up to 200 items; the totals and the CSV cover all of them.
    """
    return await _run(quantities, types, layer, bbox, layout, group_by, csv_path, overwrite, delimiter, timeout)


# ---- Block schedules ----


def block_schedule(
    bridge: Bridge,
    block: str | None = None,
    layout: str | None = None,
    attributes: list[str] | None = None,
    group: bool = True,
    csv_path: str | None = None,
    overwrite: bool = False,
    delimiter: str = ",",
    timeout: float = 120.0,
) -> dict[str, Any]:
    inserts = bridge.send(call("mcp:block-inserts", block, layout), timeout)["items"]
    result, header, table = schedule(inserts, attributes, group)
    if csv_path is not None:
        result["csv"] = write_csv(bridge, csv_path, header, table, overwrite, delimiter)
    return result


def schedule(
    inserts: list[dict[str, Any]], attributes: list[str] | None, group: bool
) -> tuple[dict[str, Any], list[str], list[list[Any]]]:
    """The schedule for what mcp:block-inserts returned, with a CSV header and rows."""
    if attributes is None:
        tags = list(dict.fromkeys(tag.upper() for item in inserts for tag in item["attributes"]))
    else:
        tags = list(dict.fromkeys(tag.upper() for tag in attributes))

    def values(item: dict[str, Any]) -> list[str | None]:
        upper = {tag.upper(): value for tag, value in item["attributes"].items()}
        return [upper.get(tag) for tag in tags]

    if group:
        counts: Counter[tuple[Any, ...]] = Counter((item["block"], *values(item)) for item in inserts)
        rows = [
            {"block": key[0], "attributes": dict(zip(tags, key[1:])), "count": count}
            for key, count in sorted(counts.items(), key=lambda pair: tuple("" if v is None else str(v) for v in pair[0]))
        ]
        header = ["block", *tags, "count"]
        table = [[row["block"], *row["attributes"].values(), row["count"]] for row in rows]
    else:
        rows = [
            {key: item[key] for key in ("handle", "block", "layer", "layout", "position", "rotation", "scale")}
            | {"attributes": dict(zip(tags, values(item)))}
            for item in inserts
        ]
        header = ["handle", "block", "layer", "layout", "x", "y", "rotation", *tags]
        table = [
            [row["handle"], row["block"], row["layer"], row["layout"], row["position"][0], row["position"][1],
             math.degrees(row["rotation"] or 0.0), *row["attributes"].values()]
            for row in rows
        ]
    result: dict[str, Any] = {
        "inserts": len(inserts),
        "blocks": dict(sorted(Counter(item["block"] for item in inserts).items())),
        "attributes": tags,
        "rows": rows[:MAX_REPORTED],
        "row_count": len(rows),
    }
    return result, header, table


@mcp.tool(annotations=CHANGES_STATE)
async def bricscad_block_schedule(
    block: str | None = None,
    layout: str | None = None,
    attributes: list[str] | None = None,
    group: bool = True,
    csv_path: str | None = None,
    overwrite: bool = False,
    delimiter: str = ",",
    timeout: float = 120.0,
) -> dict[str, Any]:
    """Count block inserts with their attribute values, as a schedule of doors, windows or equipment.

    block: a name, which may use the wildcards * and ?. A dynamic block goes by its own name.
    attributes: the tags to include, in order. All tags found by default.
    group: true (default) gives one row per block and set of attribute values, with a count.
      false gives one row per insert with its handle, layer, layout, position and rotation.
    csv_path, delimiter, overwrite: also write the rows to a .csv file, as in bricscad_quantities.
    Xrefs and BricsCAD's anonymous blocks are left out. The drawing is not changed.
    Returns up to 200 rows; the CSV has all of them.
    """
    return await _run(block_schedule, block, layout, attributes, group, csv_path, overwrite, delimiter, timeout)


# ---- Comparing drawings ----


def _normalise(value: Any, places: int) -> Any:
    if isinstance(value, float):
        rounded = round(value, places)
        return 0.0 if rounded == 0 else rounded
    if isinstance(value, list):
        return tuple(_normalise(item, places) for item in value)
    return value


def _index(signatures: dict[str, Any], places: int) -> dict[str, dict[str, Any]]:
    out = {}
    for handle, kind, layer, layout, data in signatures["entities"]:
        out[handle] = {
            "handle": handle, "type": kind, "layer": layer, "layout": layout,
            "data": tuple(_normalise(pair, places) for pair in data),
        }
    return out


def _position(entry: dict[str, Any]) -> list[float] | None:
    for pair in entry["data"]:
        if pair[0] == 10:
            return list(pair[1:])
    return None


def _brief(entry: dict[str, Any]) -> dict[str, Any]:
    return {key: entry[key] for key in ("handle", "type", "layer", "layout")} | {"position": _position(entry)}


def _changed_codes(old: tuple, new: tuple) -> list[int]:
    before = Counter(old)
    after = Counter(new)
    return sorted({pair[0] for pair in (before - after) + (after - before)})


def compare(base: dict[str, Any], new: dict[str, Any], places: int = 6) -> dict[str, Any]:
    """What changed from base to new. Entities are matched by handle, which a revision of the
    same drawing keeps. One whose handle is new but whose content matches a removed one counts
    as unchanged."""
    first, second = _index(base, places), _index(new, places)
    changed = []
    for handle in first.keys() & second.keys():
        if first[handle]["data"] != second[handle]["data"] or first[handle]["type"] != second[handle]["type"]:
            changed.append(_brief(second[handle]) | {"codes": _changed_codes(first[handle]["data"], second[handle]["data"])})
    removed = [first[handle] for handle in first.keys() - second.keys()]
    added = [second[handle] for handle in second.keys() - first.keys()]
    spare = Counter(entry["data"] for entry in removed)
    matched = Counter()
    still_added = []
    for entry in added:
        if spare[entry["data"]] > matched[entry["data"]]:
            matched[entry["data"]] += 1
        else:
            still_added.append(entry)
    still_removed = []
    for entry in removed:
        if matched[entry["data"]]:
            matched[entry["data"]] -= 1
        else:
            still_removed.append(entry)
    rehandled = len(added) - len(still_added)

    def summary(entries: list[dict[str, Any]]) -> dict[str, Any]:
        return {
            "count": len(entries),
            "by_type": dict(sorted(Counter(entry["type"] for entry in entries).items())),
            "by_layer": dict(sorted(Counter(entry["layer"] for entry in entries).items())),
            "items": sorted(
                (_brief(entry) if "data" in entry else entry for entry in entries), key=lambda item: item["handle"]
            )[:MAX_REPORTED],
        }

    return {
        "base": base["drawing"],
        "new": new["drawing"],
        "unchanged": len(first.keys() & second.keys()) - len(changed) + rehandled,
        "added": summary(still_added),
        "removed": summary(still_removed),
        "changed": summary(changed),
        "layers": {
            "added": sorted(set(new["layers"]) - set(base["layers"])),
            "removed": sorted(set(base["layers"]) - set(new["layers"])),
        },
        "blocks": {
            "added": sorted(set(new["blocks"]) - set(base["blocks"])),
            "removed": sorted(set(base["blocks"]) - set(new["blocks"])),
        },
    }


def compare_drawings(bridge: Bridge, other_path: str, places: int = 6, timeout: float = 300.0) -> dict[str, Any]:
    if not 0 <= places <= 12:
        raise BricsCADError("places must be from 0 to 12.")
    other = Path(other_path).expanduser().absolute()
    if other.suffix.lower() not in (".dwg", ".dxf") or not other.is_file():
        raise BricsCADError(f"Not a DWG or DXF file: {other}")
    state = bridge.send(call("mcp:save-state"))
    open_now = ([state["path"]] if state["titled"] else []) + state["other_open"]
    if any(Path(known).is_absolute() and is_same_file(known, other) for known in open_now):
        raise SafetyRefused(f"{other} is open in BricsCAD. Close it first, or compare against a saved copy.")
    current = bridge.send(call("mcp:drawing-signatures"), timeout)
    signatures = bridge.send(call("mcp:batch-file", other.as_posix(), "mcp:drawing-signatures", None), timeout)
    result = compare(signatures, current, places)
    result["current_drawing_now"] = bridge.send('(strcat (getvar "DWGPREFIX") (getvar "DWGNAME"))')
    return result


@mcp.tool(annotations=READ_ONLY)
async def bricscad_compare_drawings(other_path: str, places: int = 6, timeout: float = 300.0) -> dict[str, Any]:
    """Report what changed in the current drawing since another DWG or DXF, such as an earlier revision.

    Entities are matched by handle, which a drawing keeps from one revision to the next, then by
    content. Returns counts of unchanged, added, removed and changed entities, each by type and
    layer with up to 200 examples (changed ones name the DXF group codes that differ), and the
    layers and blocks added or removed. "added" means in the current drawing only, "removed" in
    the other only.
    places: decimal places coordinates and numbers are rounded to before comparing.
    The other drawing opens read-only and closes again; it must not be open already.
    Afterwards the current drawing may be another open drawing: current_drawing_now names it.
    """
    return await _run(compare_drawings, other_path, places, timeout)
