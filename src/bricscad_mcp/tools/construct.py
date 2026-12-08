"""Copy, mirror, array, offset, trim, extend and fillet. Each call is one all-or-nothing undo step."""

import math
from typing import Annotated, Any

from pydantic import Field, model_validator

from ..bridge import Bridge
from ..errors import BricsCADError
from ..lispgen import call
from ..server import mcp
from . import CHANGES_STATE, DESTRUCTIVE, MAX_LIMIT
from .edit import _validated, check_handles
from .read import _run
from .shapes import Number, Point, Positive, Strict, point3


class Grid(Strict):
    rows: Annotated[int, Field(ge=1)]
    columns: Annotated[int, Field(ge=1)]
    row_spacing: Number = 0.0
    column_spacing: Number = 0.0

    @model_validator(mode="after")
    def makes_copies(self) -> "Grid":
        if self.rows * self.columns < 2:
            raise ValueError("a grid needs at least two cells")
        return self

    def displacements(self) -> list[list[float]]:
        return [
            [column * float(self.column_spacing), row * float(self.row_spacing), 0.0]
            for row in range(self.rows)
            for column in range(self.columns)
            if row or column
        ]


class Polar(Strict):
    count: Annotated[int, Field(ge=2)]
    center: Point
    angle: Annotated[float, Field(allow_inf_nan=False, ge=-360, le=360)] = 360.0
    rotate_items: bool = True

    @model_validator(mode="after")
    def turns(self) -> "Polar":
        if self.angle == 0:
            raise ValueError("angle cannot be 0")
        return self

    def angles(self) -> list[float]:
        """A full circle spreads the items evenly; a part fills it from end to end."""
        step = self.angle / self.count if abs(self.angle) == 360 else self.angle / (self.count - 1)
        return [math.radians(step * index) for index in range(1, self.count)]


class Pick(Strict):
    handle: str
    point: Point

    def to_wire(self) -> list[Any]:
        return [check_handles([self.handle])[0], point3(self.point)]


class Offset(Strict):
    handle: str
    distance: Positive
    toward: Point

    def to_wire(self) -> list[Any]:
        return [check_handles([self.handle])[0], float(self.distance), point3(self.toward)]


def _check_count(handles: list[str], copies: int) -> None:
    if copies * len(handles) > MAX_LIMIT:
        raise BricsCADError(f"That would make {copies * len(handles)} entities. At most {MAX_LIMIT} per call.")


def copy_entities(
    bridge: Bridge,
    handles: list[str],
    displacements: list[list[float]] | None = None,
    grid: Grid | dict[str, Any] | None = None,
    polar: Polar | dict[str, Any] | None = None,
    timeout: float = 30.0,
) -> dict[str, Any]:
    cleaned = check_handles(handles)
    given = [value is not None for value in (displacements, grid, polar)]
    if sum(given) != 1:
        raise BricsCADError("Give exactly one of displacements, grid or polar.")
    if polar is not None:
        ring: Polar = _validated(Polar, polar)
        angles = ring.angles()
        _check_count(cleaned, len(angles))
        return bridge.send(
            call("mcp:polar-copies", cleaned, point3(ring.center), angles, ring.rotate_items), timeout
        )
    if grid is not None:
        moves = _validated(Grid, grid).displacements()
    else:
        moves = [point3(point) for point in _validated(list[Point], displacements)]
        if not moves:
            raise BricsCADError("No displacements given.")
    _check_count(cleaned, len(moves))
    return bridge.send(call("mcp:copy-entities", cleaned, moves), timeout)


@mcp.tool(annotations=CHANGES_STATE)
async def bricscad_copy_entities(
    handles: list[str],
    displacements: list[Point] | None = None,
    grid: Grid | None = None,
    polar: Polar | None = None,
    timeout: float = 30.0,
) -> dict[str, Any]:
    """Copy entities, once or as an array. Copies all of them or none, as one undo step.

    Give exactly one of:
    displacements: one copy per displacement, [dx, dy] or [dx, dy, dz].
    grid: a rectangular array, {"rows", "columns", "row_spacing", "column_spacing"}. The
      originals are the first cell; rows go up the Y axis and columns along X.
    polar: a polar array, {"count", "center", "angle", "rotate_items"}. count includes the
      originals. angle is the degrees to fill, 360 by default, negative for clockwise.
      rotate_items false carries each copy round without turning it.
    Returns copies: one list of new handles per copy, in the order of handles.
    Refuses locked layers. At most 2000 new entities per call.
    """
    return await _run(copy_entities, handles, displacements, grid, polar, timeout)


def mirror_entities(
    bridge: Bridge,
    handles: list[str],
    line: list[list[float]],
    keep_source: bool = True,
    mirror_text: bool = False,
    timeout: float = 30.0,
) -> dict[str, Any]:
    cleaned = check_handles(handles)
    first, second = (point3(point) for point in _validated(Annotated[list[Point], Field(min_length=2, max_length=2)], line))
    if first[:2] == second[:2]:
        raise BricsCADError("The two points of the mirror line are the same.")
    return bridge.send(call("mcp:mirror-entities", cleaned, first, second, keep_source, mirror_text), timeout)


@mcp.tool(annotations=DESTRUCTIVE)
async def bricscad_mirror_entities(
    handles: list[str],
    line: list[Point],
    keep_source: bool = True,
    mirror_text: bool = False,
    timeout: float = 30.0,
) -> dict[str, Any]:
    """Mirror entities about a line, as one undo step. Returns the mirrored handles.

    line: two points, [[x1, y1], [x2, y2]].
    keep_source: false erases the originals, which mirrors them in place.
    mirror_text: true mirrors text too. By default text keeps reading forwards.
    Refuses locked layers.
    """
    return await _run(mirror_entities, handles, line, keep_source, mirror_text, timeout)


def offset_entities(bridge: Bridge, offsets: list[Offset | dict[str, Any]], timeout: float = 30.0) -> dict[str, Any]:
    checked: list[Offset] = _validated(list[Offset], offsets)
    if not checked:
        raise BricsCADError("No offsets given.")
    if len(checked) > MAX_LIMIT:
        raise BricsCADError(f"At most {MAX_LIMIT} offsets per call.")
    return bridge.send(call("mcp:offset-entities", [item.to_wire() for item in checked]), timeout)


@mcp.tool(annotations=CHANGES_STATE)
async def bricscad_offset_entities(offsets: list[Offset], timeout: float = 30.0) -> dict[str, Any]:
    """Offset lines, arcs, circles, polylines, ellipses and splines. All of them or none, as one undo step.

    offsets: [{"handle", "distance", "toward"}], where toward is any point on the side to
    offset to. Returns offsets: the new handles for each item, in order.
    A distance an arc or circle cannot take on that side, such as more than its radius
    inwards, is refused. The new entity takes its source's layer.
    """
    return await _run(offset_entities, offsets, timeout)


def trim_entities(
    bridge: Bridge,
    picks: list[Pick | dict[str, Any]],
    edges: list[str] | None = None,
    extend: bool = False,
    timeout: float = 30.0,
) -> dict[str, Any]:
    checked: list[Pick] = _validated(list[Pick], picks)
    if not checked:
        raise BricsCADError("No picks given.")
    if len(checked) > MAX_LIMIT:
        raise BricsCADError(f"At most {MAX_LIMIT} picks per call.")
    edge_handles = check_handles(edges) if edges else []
    return bridge.send(call("mcp:trim-entities", edge_handles, [pick.to_wire() for pick in checked], extend), timeout)


@mcp.tool(annotations=DESTRUCTIVE)
async def bricscad_trim_entities(
    picks: list[Pick],
    edges: list[str] | None = None,
    extend: bool = False,
    timeout: float = 30.0,
) -> dict[str, Any]:
    """Trim entities at their edges, or extend them to the edges. All picks or none, as one undo step.

    picks: [{"handle", "point"}]. To trim, the point is on the part to cut away. To extend,
      it is near the end to lengthen. It is moved onto the entity, so it need not be exact.
    edges: handles of the cutting or boundary entities. Leave out to use every entity.
    extend: true extends instead of trimming.
    Returns, for each pick, whether its entity changed or was erased, and the handles of any
    piece split off it. Trimming the middle of an entity splits it in two. A pick with no
    edge to work against is refused. Picks run in order, against the drawing as each leaves it.
    """
    return await _run(trim_entities, picks, edges, extend, timeout)


def fillet_entities(
    bridge: Bridge,
    first: Pick | dict[str, Any],
    second: Pick | dict[str, Any],
    radius: float = 0.0,
    timeout: float = 30.0,
) -> dict[str, Any]:
    one: Pick = _validated(Pick, first)
    two: Pick = _validated(Pick, second)
    if one.to_wire()[0] == two.to_wire()[0]:
        raise BricsCADError("Give two different entities.")
    if not math.isfinite(radius) or radius < 0:
        raise BricsCADError("radius must be 0 or more.")
    return bridge.send(call("mcp:fillet-entities", one.to_wire(), two.to_wire(), float(radius)), timeout)


@mcp.tool(annotations=DESTRUCTIVE)
async def bricscad_fillet_entities(
    first: Pick,
    second: Pick,
    radius: float = 0.0,
    timeout: float = 30.0,
) -> dict[str, Any]:
    """Join two entities with an arc, trimming or extending both to meet it. One undo step.

    first, second: {"handle", "point"}, each point on the part of its entity to keep.
    radius: 0, the default, makes a sharp corner and no arc.
    Returns the new arc's handle in created.
    """
    return await _run(fillet_entities, first, second, radius, timeout)
