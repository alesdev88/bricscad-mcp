"""Sheets: layouts, viewports, page setups, xrefs and drawing properties."""

from pathlib import Path
from typing import Any, Literal

from ..bridge import Bridge
from ..errors import BricsCADError
from ..lispgen import call
from ..server import mcp
from . import CHANGES_STATE, DESTRUCTIVE, READ_ONLY
from .blocks import check_name
from .edit import _switch, _validated, check_handles
from .read import _run
from .shapes import Point, point3

LayoutAction = Literal["create", "copy", "rename", "delete", "activate"]
XrefAction = Literal["attach", "overlay", "detach", "reload", "unload", "repath", "bind"]
FIELDS = {"title": "Title", "subject": "Subject", "author": "Author", "keywords": "Keywords", "comments": "Comments"}


def _drawing_file(path: str) -> str:
    target = Path(path).expanduser().absolute()
    if target.suffix.lower() not in (".dwg", ".dxf"):
        raise BricsCADError(f"Not a DWG or DXF file: {target}")
    if not target.is_file():
        raise BricsCADError(f"The file does not exist: {target}")
    return target.as_posix()


# ---- Layouts ----


def layout_action(bridge: Bridge, action: str, name: str, new_name: str | None = None, timeout: float = 30.0) -> dict[str, Any]:
    if action not in ("create", "copy", "rename", "delete", "activate"):
        raise BricsCADError("action must be create, copy, rename, delete or activate.")
    check_name(name, "layout name")
    if action in ("copy", "rename"):
        if not new_name:
            raise BricsCADError(f"{action} needs new_name.")
        check_name(new_name, "layout name")
    sheet_names = [name] if action != "activate" else []
    if new_name:
        sheet_names.append(new_name)
    if any(sheet.casefold() == "model" for sheet in sheet_names):
        raise BricsCADError("The model is not a sheet. Choose another name.")
    return bridge.send(call("mcp:layout-action", action, name, new_name), timeout)


@mcp.tool(annotations=DESTRUCTIVE)
async def bricscad_layout(action: LayoutAction, name: str, new_name: str | None = None, timeout: float = 30.0) -> dict[str, Any]:
    """Create, copy, rename, delete or make current a sheet (paper space layout). One undo step.

    create: a new empty sheet called name. copy: a copy of name called new_name, with its
    viewports. rename: name becomes new_name. delete: removes the sheet and everything on it;
    the last sheet cannot go. activate: makes name current; "Model" goes back to the model.
    Returns every sheet name and the current layout.
    """
    return await _run(layout_action, action, name, new_name, timeout)


# ---- Viewports ----


def list_viewports(bridge: Bridge, layout: str | None = None, timeout: float = 30.0) -> dict[str, Any]:
    return bridge.send(call("mcp:list-viewports", layout), timeout)


@mcp.tool(annotations=READ_ONLY)
async def bricscad_list_viewports(layout: str | None = None, timeout: float = 30.0) -> dict[str, Any]:
    """List the viewports on sheets: handle, sheet, layer, center, size, scale, the model point at
    their middle, and whether they are locked and on. scale is paper units per model unit.

    layout: one sheet. Every sheet by default.
    """
    return await _run(list_viewports, layout, timeout)


def _scale(scale: float | None) -> float | None:
    if scale is not None and not 0 < scale < 1e9:
        raise BricsCADError("scale must be above 0: paper units per model unit, such as 0.01 for 1:100.")
    return None if scale is None else float(scale)


def _view_center(view_center: list[float] | None) -> list[float] | None:
    return None if view_center is None else point3(_validated(Point, view_center))


def add_viewport(
    bridge: Bridge,
    layout: str,
    center: list[float],
    width: float,
    height: float,
    view_center: list[float] | None = None,
    scale: float | None = None,
    layer: str | None = None,
    locked: bool = True,
    timeout: float = 30.0,
) -> dict[str, Any]:
    if not (width > 0 and height > 0):
        raise BricsCADError("width and height must be above 0.")
    return bridge.send(
        call(
            "mcp:add-viewport", layout, point3(_validated(Point, center)), float(width), float(height),
            _view_center(view_center), _scale(scale), layer, locked,
        ),
        timeout,
    )


@mcp.tool(annotations=CHANGES_STATE)
async def bricscad_add_viewport(
    layout: str,
    center: Point,
    width: float,
    height: float,
    view_center: Point | None = None,
    scale: float | None = None,
    layer: str | None = None,
    locked: bool = True,
    timeout: float = 30.0,
) -> dict[str, Any]:
    """Add a viewport to a sheet, showing the model. One undo step.

    center, width, height: where it sits on the sheet, in paper units.
    view_center: the model point at its middle. scale: paper units per model unit, so 0.01 for
    1:100 when both are millimeters. locked: true (default) keeps the view from being zoomed.
    """
    return await _run(add_viewport, layout, center, width, height, view_center, scale, layer, locked, timeout)


def set_viewport(
    bridge: Bridge,
    handle: str,
    view_center: list[float] | None = None,
    scale: float | None = None,
    locked: bool | None = None,
    timeout: float = 30.0,
) -> dict[str, Any]:
    if view_center is None and scale is None and locked is None:
        raise BricsCADError("Nothing to change. Give view_center, scale or locked.")
    return bridge.send(
        call("mcp:set-viewport", check_handles([handle])[0], _view_center(view_center), _scale(scale), _switch(locked)),
        timeout,
    )


@mcp.tool(annotations=CHANGES_STATE)
async def bricscad_set_viewport(
    handle: str,
    view_center: Point | None = None,
    scale: float | None = None,
    locked: bool | None = None,
    timeout: float = 30.0,
) -> dict[str, Any]:
    """Change a viewport's scale, the model point at its middle, or its lock. One undo step.

    scale: paper units per model unit. Works on locked viewports too.
    """
    return await _run(set_viewport, handle, view_center, scale, locked, timeout)


# ---- Page setups ----


def page_setups(
    bridge: Bridge,
    action: str = "list",
    name: str | None = None,
    layouts: list[str] | None = None,
    source_path: str | None = None,
    replace: bool = False,
    timeout: float = 60.0,
) -> dict[str, Any]:
    if action == "list":
        return bridge.send(call("mcp:page-setups"), timeout)
    if not name:
        raise BricsCADError(f"{action} needs the page setup's name.")
    if action == "apply":
        return bridge.send(call("mcp:apply-page-setup", name, layouts or None), timeout)
    if action == "import":
        if not source_path:
            raise BricsCADError("import needs source_path, the drawing to take the page setup from.")
        return bridge.send(call("mcp:import-page-setup", _drawing_file(source_path), name, replace), timeout)
    raise BricsCADError("action must be list, apply or import.")


@mcp.tool(annotations=CHANGES_STATE)
async def bricscad_page_setups(
    action: Literal["list", "apply", "import"] = "list",
    name: str | None = None,
    layouts: list[str] | None = None,
    source_path: str | None = None,
    replace: bool = False,
    timeout: float = 60.0,
) -> dict[str, Any]:
    """List named page setups, apply one to sheets, or import one from another drawing.

    apply: copies page setup name onto layouts, or every sheet. One undo step.
    import: takes page setup name from source_path, a DWG such as an office template.
      replace: true replaces a page setup of the same name.
    """
    return await _run(page_setups, action, name, layouts, source_path, replace, timeout)


# ---- Xrefs ----


def xref_action(
    bridge: Bridge,
    action: str,
    name: str | None = None,
    path: str | None = None,
    position: list[float] | None = None,
    scale: float = 1.0,
    rotation: float = 0.0,
    timeout: float = 60.0,
) -> dict[str, Any]:
    if action not in ("attach", "overlay", "detach", "reload", "unload", "repath", "bind"):
        raise BricsCADError("action must be attach, overlay, detach, reload, unload, repath or bind.")
    if action in ("attach", "overlay", "repath"):
        if not path:
            raise BricsCADError(f"{action} needs path.")
        path = _drawing_file(path)
        if Path(path).suffix.lower() != ".dwg":
            raise BricsCADError("An xref must be a DWG.")
    if action not in ("attach", "overlay"):
        if not name or any(char in name for char in "*?"):
            raise BricsCADError(f"{action} needs the xref's name, without wildcards.")
    if not scale > 0:
        raise BricsCADError("scale must be above 0.")
    point = point3(_validated(Point, position if position is not None else [0, 0]))
    return bridge.send(call("mcp:xref-action", action, name, path, point, float(scale), float(rotation)), timeout)


@mcp.tool(annotations=DESTRUCTIVE)
async def bricscad_xref(
    action: XrefAction,
    name: str | None = None,
    path: str | None = None,
    position: Point | None = None,
    scale: float = 1.0,
    rotation: float = 0.0,
    timeout: float = 60.0,
) -> dict[str, Any]:
    """Attach, overlay, detach, reload, unload, repath or bind an external reference. One undo step.

    attach, overlay: path to a DWG, placed at position (the origin by default) with scale and
      rotation in degrees, in the current layout. Its name is the file name.
    detach, reload, unload, bind: name, as bricscad_list_xrefs gives it. bind makes it a block.
    repath: name and its new path, which must exist.
    """
    return await _run(xref_action, action, name, path, position, scale, rotation, timeout)


# ---- Drawing properties ----


def drawing_properties(bridge: Bridge, timeout: float = 30.0) -> dict[str, Any]:
    return bridge.send(call("mcp:drawing-properties"), timeout)


@mcp.tool(annotations=READ_ONLY)
async def bricscad_get_drawing_properties(timeout: float = 30.0) -> dict[str, Any]:
    """Read the drawing's properties (DWGPROPS): title, subject, author, keywords, comments and custom properties."""
    return await _run(drawing_properties, timeout)


def set_drawing_properties(
    bridge: Bridge,
    title: str | None = None,
    subject: str | None = None,
    author: str | None = None,
    keywords: str | None = None,
    comments: str | None = None,
    custom: dict[str, str | None] | None = None,
    timeout: float = 30.0,
) -> dict[str, Any]:
    given = {"title": title, "subject": subject, "author": author, "keywords": keywords, "comments": comments}
    fields = [[FIELDS[key], value] for key, value in given.items() if value is not None]
    pairs = [[key, value] for key, value in (custom or {}).items()]
    if not fields and not pairs:
        raise BricsCADError("Nothing to change.")
    for key, _ in pairs:
        if not key or key != key.strip():
            raise BricsCADError(f"Not a valid custom property name: {key!r}")
    return bridge.send(call("mcp:set-drawing-properties", fields, pairs), timeout)


@mcp.tool(annotations=CHANGES_STATE)
async def bricscad_set_drawing_properties(
    title: str | None = None,
    subject: str | None = None,
    author: str | None = None,
    keywords: str | None = None,
    comments: str | None = None,
    custom: dict[str, str | None] | None = None,
    timeout: float = 30.0,
) -> dict[str, Any]:
    """Set the drawing's properties (DWGPROPS). Fields left out stay as they are.

    custom: {name: value} adds or changes custom properties, which fields in a title block can
    show; a null value removes one. Returns all the properties afterwards.
    """
    return await _run(set_drawing_properties, title, subject, author, keywords, comments, custom, timeout)
