"""The user's selection, when working in their own BricsCAD (connect mode)."""

from typing import Any

from ..bridge import Bridge
from ..lispgen import call
from ..server import mcp
from . import CHANGES_STATE, READ_ONLY
from .edit import check_handles
from .read import _run


def user_selection(bridge: Bridge, timeout: float = 30.0) -> dict[str, Any]:
    return bridge.send(call("mcp:user-selection"), timeout)


@mcp.tool(annotations=READ_ONLY)
async def bricscad_get_selection(timeout: float = 30.0) -> dict[str, Any]:
    """Return what the user had selected when they typed MCPCONNECT, so they can point at what to work on.

    Each item has its handle, type, layer, layout and bounding box. gone lists handles erased since.
    The window cannot be used while connected, so the user selects first, then types MCPCONNECT.
    In BricsCAD's own window (bricscad_start) there is never a selection.
    """
    return await _run(user_selection, timeout)


def select_on_disconnect(bridge: Bridge, handles: list[str], timeout: float = 30.0) -> dict[str, Any]:
    return bridge.send(call("mcp:select-on-exit", check_handles(handles)), timeout)


@mcp.tool(annotations=CHANGES_STATE)
async def bricscad_select_on_disconnect(handles: list[str], timeout: float = 30.0) -> dict[str, Any]:
    """Have these entities selected in the user's BricsCAD when it is handed back, so they see what changed.

    Only after bricscad_connect. A later call replaces the list. Entities erased by then are skipped.
    """
    return await _run(select_on_disconnect, handles, timeout)
