"""Blocks: define, explode, dynamic block properties, and renaming and purging named things."""

import re
from typing import Annotated, Any, Literal

from pydantic import Field

from ..bridge import Bridge
from ..errors import BricsCADError
from ..lispgen import call
from ..server import mcp
from . import CHANGES_STATE, DESTRUCTIVE, MAX_LIMIT, READ_ONLY
from .edit import _validated, check_handles
from .read import _run
from .shapes import Point, Strict, point3

_NAME_FORBIDDEN = set('<>/\\":;?*|,=`')

TABLES = {
    "block": "BLOCK",
    "layer": "LAYER",
    "linetype": "LTYPE",
    "text_style": "STYLE",
    "dimension_style": "DIMSTYLE",
}
# The -PURGE option for each table.
PURGE_OPTIONS = {
    "blocks": ("BLOCK", "_Blocks"),
    "layers": ("LAYER", "_LAyers"),
    "linetypes": ("LTYPE", "_LTypes"),
    "text_styles": ("STYLE", "_STyles"),
    "dimension_styles": ("DIMSTYLE", "_Dimstyles"),
}
PurgeKind = Literal["blocks", "layers", "linetypes", "text_styles", "dimension_styles"]
NameKind = Literal["block", "layer", "linetype", "text_style", "dimension_style"]
PropertyValue = str | float | int


def check_name(name: str, what: str = "name") -> str:
    if not name or name != name.strip() or _NAME_FORBIDDEN.intersection(name):
        raise BricsCADError(
            f"Not a valid {what}: {name!r}. It cannot be empty, start or end with a space, "
            "or hold any of < > / \\ \" : ; ? * | , = `"
        )
    return name


def define_block(
    bridge: Bridge,
    name: str,
    handles: list[str],
    base_point: list[float],
    keep: Literal["convert", "keep", "erase"] = "convert",
    redefine: bool = False,
    layer: str | None = None,
    timeout: float = 30.0,
) -> dict[str, Any]:
    check_name(name, "block name")
    cleaned = check_handles(handles)
    if keep not in ("convert", "keep", "erase"):
        raise BricsCADError("keep must be convert, keep or erase.")
    base = point3(_validated(Point, base_point))
    return bridge.send(call("mcp:define-block", name, cleaned, base, keep, redefine, layer), timeout)


@mcp.tool(annotations=DESTRUCTIVE)
async def bricscad_define_block(
    name: str,
    handles: list[str],
    base_point: Point,
    keep: Literal["convert", "keep", "erase"] = "convert",
    redefine: bool = False,
    layer: str | None = None,
    timeout: float = 30.0,
) -> dict[str, Any]:
    """Make a block from entities on the current layout, as one undo step.

    base_point: the point that becomes the block's insertion point.
    keep: convert (default) replaces the entities with an insert of the new block at base_point,
      on layer, or 0. keep leaves them as they are; erase removes them.
    redefine: true replaces the contents of an existing block, which changes every insert of it.
    Refuses locked layers and entities on another layout.
    """
    return await _run(define_block, name, handles, base_point, keep, redefine, layer, timeout)


def explode_entities(bridge: Bridge, handles: list[str], timeout: float = 30.0) -> dict[str, Any]:
    return bridge.send(call("mcp:explode-entities", check_handles(handles)), timeout)


@mcp.tool(annotations=DESTRUCTIVE)
async def bricscad_explode_entities(handles: list[str], timeout: float = 30.0) -> dict[str, Any]:
    """Explode block inserts, polylines, dimensions, hatches and other compound entities, one level deep.

    All of them or none, as one undo step. Returns the new handles for each.
    An insert's attributes become attribute definitions, as with EXPLODE.
    """
    return await _run(explode_entities, handles, timeout)


def rename(bridge: Bridge, kind: str, name: str, new_name: str, timeout: float = 30.0) -> dict[str, Any]:
    if kind not in TABLES:
        raise BricsCADError(f"kind must be one of {', '.join(TABLES)}.")
    check_name(new_name, "new name")
    if not name or name.startswith("*") or "|" in name:
        raise BricsCADError(f"{name!r} cannot be renamed: anonymous and xref names belong to BricsCAD.")
    if kind == "layer" and name.upper() in ("0", "DEFPOINTS"):
        raise BricsCADError(f"Layer {name} cannot be renamed.")
    if kind == "linetype" and name.upper() in ("BYLAYER", "BYBLOCK", "CONTINUOUS"):
        raise BricsCADError(f"Linetype {name} cannot be renamed.")
    return bridge.send(call("mcp:rename", TABLES[kind], name, new_name), timeout)


@mcp.tool(annotations=CHANGES_STATE)
async def bricscad_rename(kind: NameKind, name: str, new_name: str, timeout: float = 30.0) -> dict[str, Any]:
    """Rename a block, layer, linetype, text style or dimension style. One undo step.

    Inserts, entities and styles that use it follow the new name.
    """
    return await _run(rename, kind, name, new_name, timeout)


def purge(
    bridge: Bridge,
    kinds: list[str] | None = None,
    pattern: str = "*",
    dry_run: bool = False,
    timeout: float = 60.0,
) -> dict[str, Any]:
    chosen = list(dict.fromkeys(kinds)) if kinds else list(PURGE_OPTIONS)
    unknown = [kind for kind in chosen if kind not in PURGE_OPTIONS]
    if unknown:
        raise BricsCADError(f"Unknown kind {unknown[0]!r}. Choose from {', '.join(PURGE_OPTIONS)}.")
    if not pattern or re.search(r'[<>/\\":;|=`]', pattern):
        raise BricsCADError("pattern is a name, which may use the wildcards * and ?.")
    wire = [list(PURGE_OPTIONS[kind]) for kind in chosen]
    purged = bridge.send(call("mcp:purge", [[table, option] for table, option in wire], pattern, dry_run), timeout)
    names = {kind: purged.get(PURGE_OPTIONS[kind][0], []) for kind in chosen}
    return {"dry_run": dry_run, "purged": names, "count": sum(len(found) for found in names.values())}


@mcp.tool(annotations=DESTRUCTIVE)
async def bricscad_purge(
    kinds: list[PurgeKind] | None = None,
    pattern: str = "*",
    dry_run: bool = False,
    timeout: float = 60.0,
) -> dict[str, Any]:
    """Remove unused blocks, layers, linetypes, text styles and dimension styles. One undo step.

    kinds: which to purge. All of them by default.
    pattern: names to consider, with the wildcards * and ?.
    dry_run: true reports what would go and keeps everything.
    Blocks used only inside other unused blocks go too. Returns the purged names by kind.
    """
    return await _run(purge, kinds, pattern, dry_run, timeout)


def block_properties(bridge: Bridge, handle: str, timeout: float = 30.0) -> dict[str, Any]:
    return bridge.send(call("mcp:block-properties", check_handles([handle])[0]), timeout)


@mcp.tool(annotations=READ_ONLY)
async def bricscad_get_block_properties(handle: str, timeout: float = 30.0) -> dict[str, Any]:
    """Read a block insert's dynamic block properties, such as visibility state, distances and flips.

    Returns the block's own name, whether it is dynamic, and each shown property with its value,
    whether it is read-only, and its allowed values where it has a list. An ordinary block has none.
    BricsCAD's own parametric blocks keep their parameters elsewhere and show none.
    """
    return await _run(block_properties, handle, timeout)


class PropertyUpdate(Strict):
    handle: str
    properties: Annotated[dict[str, PropertyValue], Field(min_length=1)]


def set_block_properties(
    bridge: Bridge, updates: list[PropertyUpdate | dict[str, Any]], timeout: float = 30.0
) -> dict[str, Any]:
    checked: list[PropertyUpdate] = _validated(list[PropertyUpdate], updates)
    if not checked:
        raise BricsCADError("No updates given.")
    if len(checked) > MAX_LIMIT:
        raise BricsCADError(f"At most {MAX_LIMIT} inserts per call.")
    wire = [
        [check_handles([update.handle])[0], [[name, value] for name, value in update.properties.items()]]
        for update in checked
    ]
    return bridge.send(call("mcp:set-block-properties", wire), timeout)


@mcp.tool(annotations=DESTRUCTIVE)
async def bricscad_set_block_properties(updates: list[PropertyUpdate], timeout: float = 30.0) -> dict[str, Any]:
    """Set dynamic block properties on inserts, such as a visibility state or a stretch distance.

    updates: [{"handle": insert handle, "properties": {name: value}}]. Names match whatever their
    case; read them with bricscad_get_block_properties. All of them or none, as one undo step.
    """
    return await _run(set_block_properties, updates, timeout)
