"""MCP resources for the current drawing, and prompts for common drawing workflows.

Resources read the current drawing and change nothing. Prompts are step-by-step instructions
a client can offer as commands; they call only tools this server has.
"""

from typing import Any

from ..lispgen import call
from ..server import mcp, session
from . import MAX_LIMIT, in_thread
from .read import get_entity

# ---- Resources ----


async def _send(expr: str) -> Any:
    return await in_thread(lambda: session().require_bridge().send(expr))


async def _all(function: str) -> list[Any]:
    """Every item of a paged LISP list, such as mcp:list-layers."""
    items: list[Any] = []
    while True:
        page = await _send(call(function, MAX_LIMIT, len(items)))
        items += page["items"]
        if not page["items"] or len(items) >= page["total"]:
            return items


@mcp.resource("bricscad://status", name="status", mime_type="application/json")
async def status_resource() -> dict[str, Any]:
    """Whether BricsCAD is running or connected, and the current drawing."""
    return await in_thread(lambda: session().status())


@mcp.resource("bricscad://drawing", name="drawing", mime_type="application/json")
async def drawing_resource() -> dict[str, Any]:
    """The current drawing: name, path, state, units, entity count and layouts."""
    return await _send(call("mcp:drawing-info"))


@mcp.resource("bricscad://drawing/layers", name="layers", mime_type="application/json")
async def layers_resource() -> list[Any]:
    """Every layer of the current drawing with its state, color and linetype."""
    return await _all("mcp:list-layers")


@mcp.resource("bricscad://drawing/blocks", name="blocks", mime_type="application/json")
async def blocks_resource() -> list[Any]:
    """Every named block of the current drawing with its insert count."""
    items: list[Any] = []
    while True:
        page = await _send(call("mcp:list-blocks", False, MAX_LIMIT, len(items)))
        items += page["items"]
        if not page["items"] or len(items) >= page["total"]:
            return items


@mcp.resource("bricscad://drawing/layouts", name="layouts", mime_type="application/json")
async def layouts_resource() -> list[Any]:
    """The model and every sheet of the current drawing, with entity counts."""
    return await _all("mcp:list-layouts")


@mcp.resource("bricscad://drawing/xrefs", name="xrefs", mime_type="application/json")
async def xrefs_resource() -> list[Any]:
    """The external references of the current drawing and whether each is found."""
    return await _all("mcp:list-xrefs")


@mcp.resource("bricscad://entity/{handle}", name="entity", mime_type="application/json")
async def entity_resource(handle: str) -> dict[str, Any]:
    """One entity of the current drawing, with all its DXF group codes."""
    return await in_thread(lambda: get_entity(session().require_bridge(), handle.upper()))


# ---- Prompts ----


@mcp.prompt(title="Update the title block revision")
def title_block_revision(revision: str, block: str = "", folder: str = "", output_folder: str = "") -> str:
    """Set a new revision in the title block, in the current drawing or across a folder of sheets."""
    target = (
        f"every drawing in {folder}, writing the results to {output_folder or 'an output folder I choose'}"
        if folder else "the current drawing"
    )
    named = f"the block {block}" if block else "the title block (find it with bricscad_list_blocks and bricscad_read_attributes)"
    return f"""Update the revision to {revision} in {named}, in {target}.

1. Read the title block's attributes with bricscad_read_attributes to find the revision tag and any
   date or description tags. Ask me before changing any tag other than the revision.
2. For the current drawing, set the values with bricscad_set_attributes and read them back.
3. For a folder, run bricscad_batch_run with a set_attributes job and dry_run=true first, show me
   the plan, then run it for real. Report any file that failed and why.
4. Do not save over any source drawing unless I ask."""


@mcp.prompt(title="Check a drawing before issue")
def pre_issue_check(allowed_layers: str = "") -> str:
    """Audit the current drawing before it is sent out, and list what to fix. Changes nothing."""
    layers = f" Layers must be one of: {allowed_layers}." if allowed_layers else ""
    return f"""Check the current drawing before it is issued, and change nothing.{layers}

1. bricscad_drawing_info and bricscad_get_drawing_properties: name, units, sheets and properties.
2. bricscad_audit_report{' with allowed_layers' if allowed_layers else ''}: empty layers, unused blocks, missing xrefs,
   raised entities and off-standard layer names.
3. bricscad_list_xrefs: any not found.
4. bricscad_purge with dry_run=true: what could be purged.
5. bricscad_find_text for placeholders such as XX, TODO, ??? and TBD.
6. bricscad_read_attributes on the title block: empty fields, and whether revision and date agree
   across sheets.
7. bricscad_preview_image of each sheet, to look for anything off the paper.
Give me a short list of problems, most important first, each with the tool call that would fix it."""


@mcp.prompt(title="Room areas")
def room_areas(layer: str, csv_path: str = "") -> str:
    """Measure the rooms drawn as closed polylines or hatches on a layer."""
    csv = f" and write them to {csv_path} with delimiter \";\"" if csv_path else ""
    return f"""Measure the room areas on layer {layer}{csv}.

1. bricscad_quantities with layer="{layer}" and types ["LWPOLYLINE", "POLYLINE", "HATCH"], group_by "none".
   Say which units the drawing uses, and give areas in square meters.
2. If rooms are named by text inside them, use bricscad_query_entities with each room's
   bounding box and bricscad_find_text to pair each area with its name.
3. List open polylines on the layer separately: they have no area and may be drawing errors.
4. Give a table of room, area and perimeter, and the total."""


@mcp.prompt(title="Door and window schedule")
def door_window_schedule(block: str = "*", csv_path: str = "") -> str:
    """Count doors, windows or other blocks with their attribute values."""
    csv = f", and write it to {csv_path}" if csv_path else ""
    return f"""Make a schedule of the blocks matching {block!r}{csv}.

1. bricscad_list_blocks to see which blocks match and how often each is inserted.
2. bricscad_block_schedule with block={block!r}, grouped by attribute values{', with csv_path' if csv_path else ''}.
3. For dynamic blocks, read sizes with bricscad_get_block_properties on one insert of each type.
4. Give me the schedule as a table: block, type, size and count, and point out inserts with
   empty or unusual attribute values."""


@mcp.prompt(title="Compare with an earlier revision")
def compare_revisions(other_path: str) -> str:
    """Report what changed in the current drawing since another revision."""
    return f"""Compare the current drawing with {other_path}, the earlier revision.

1. bricscad_compare_drawings with other_path set to it.
2. Summarise what was added, removed and changed, by layer and type.
3. For the most important changes, use bricscad_get_entity or bricscad_preview_image with a
   window around them to describe what they are, such as a moved wall or new dimension text.
4. Keep it short: what a reviewer needs to check, not every entity."""


@mcp.prompt(title="Work in my open drawing")
def work_in_my_drawing(task: str) -> str:
    """Do a task in the drawing open in the user's own BricsCAD, then hand the window back."""
    return f"""Do this in the drawing I have open in BricsCAD: {task}

1. bricscad_connect. If it gives me a line to type, wait until I say I have.
2. If the task is about what I selected, start with bricscad_get_selection.
3. Do the drawing work with the edit tools. Each call is one undo step for me.
4. bricscad_select_on_disconnect with the handles you made or changed, so I see them.
5. bricscad_disconnect as soon as the drawing work is done: my window is frozen until then.
6. Tell me what changed. Nothing is saved unless I ask."""


@mcp.prompt(title="Plot a set of drawings")
def plot_set(folder: str, output_folder: str, paper: str = "") -> str:
    """Plot every sheet of every drawing in a folder to PDF."""
    paper_text = f' with paper "{paper}"' if paper else ""
    return f"""Plot every sheet of every drawing in {folder} to PDF in {output_folder}{paper_text}.

1. bricscad_batch_run with a plot_pdf job, layout "*"{', paper ' + repr(paper) if paper else ''}, and dry_run=true. Show me
   the plan and any refusals.
2. Run it for real. Report each drawing's sheets, and any failure with its reason.
3. Do not overwrite existing PDFs unless I ask."""
