"""Find and replace text across the drawing, as one all-or-nothing undo step.

Python finds the matches through mcp:find-text and works out the new text, so MTEXT format
codes such as \\P or \\fArial|b0; are never matched or broken. LISP then sets every text,
checking first that each still reads as it did when searched.
"""

import re
from typing import Any

from ..bridge import Bridge
from ..errors import BricsCADError
from ..lispgen import call
from ..server import mcp
from . import DESTRUCTIVE, MAX_LIMIT
from .read import _run, find_text
from .shapes import line_breaks

# Types that store MTEXT format codes. A table cell is reported with its table's type.
FORMATTED = {"MTEXT", "MULTILEADER", "ACAD_TABLE"}
ONE_LINE = {"TEXT", "ATTRIB"}
# These codes take a value that ends at a semicolon, such as \H2.5; or \fArial|b0;.
_CODES_WITH_VALUE = set("ACcFfHQTWpS")
MAX_REPORTED = 200


def mtext_pieces(raw: str) -> list[tuple[bool, str]]:
    """Split MTEXT into (is_text, piece). Pieces that are not text are format codes."""
    pieces: list[tuple[bool, str]] = []
    index = 0
    while index < len(raw):
        char = raw[index]
        if char == "\\" and index + 1 < len(raw):
            code = raw[index + 1]
            if code in _CODES_WITH_VALUE:
                end = raw.find(";", index + 2)
                end = len(raw) if end < 0 else end + 1
            elif code == "U" and raw[index + 2 : index + 3] == "+":
                end = index + 7
            else:
                end = index + 2
            pieces.append((False, raw[index:end]))
            index = end
        elif char in "{}":
            pieces.append((False, char))
            index += 1
        else:
            if pieces and pieces[-1][0]:
                pieces[-1] = (True, pieces[-1][1] + char)
            else:
                pieces.append((True, char))
            index += 1
    return pieces


def escape_mtext(text: str) -> str:
    """Make plain text safe to put into MTEXT, with line breaks as \\P."""
    escaped = text.replace("\\", "\\\\").replace("{", "\\{").replace("}", "\\}")
    return line_breaks(escaped)


def replace_in(raw: str, kind: str, pattern: re.Pattern[str], replacement: str) -> tuple[str, int]:
    """Replace every match outside format codes. Returns the new text and the count."""
    if kind not in FORMATTED:
        return pattern.subn(lambda _: replacement, raw)
    pieces = []
    count = 0
    insert = escape_mtext(replacement)
    for is_text, piece in mtext_pieces(raw):
        if is_text:
            piece, found = pattern.subn(lambda _: insert, piece)
            count += found
        pieces.append(piece)
    return "".join(pieces), count


def _all_matches(bridge: Bridge, find: str, case_sensitive: bool, timeout: float) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    while True:
        page = find_text(bridge, find, case_sensitive, MAX_LIMIT, len(items), timeout)
        items += page["items"]
        if not page["items"] or len(items) >= page["total"]:
            return items


def plan_replacements(
    items: list[dict[str, Any]], find: str, replace: str, case_sensitive: bool, layout: str | None
) -> tuple[list[dict[str, Any]], int]:
    """The changes for the matches find_text returned, and how many matches they make."""
    pattern = re.compile(re.escape(find), 0 if case_sensitive else re.IGNORECASE)
    changes = []
    occurrences = 0
    for item in items:
        if layout is not None and item["layout"].casefold() != layout.casefold():
            continue
        new, count = replace_in(item["text"], item["type"], pattern, replace)
        if not count:
            continue
        if item["type"] in ONE_LINE and ("\n" in new or "\r" in new):
            raise BricsCADError(f"{item['handle']} is {item['type']}, which holds one line. Leave line breaks out of replace.")
        if item["type"] == "TEXT" and not new.strip():
            raise BricsCADError(f"Replacing would leave TEXT {item['handle']} empty. Erase it instead.")
        occurrences += count
        changes.append({**item, "before": item["text"], "text": new, "occurrences": count})
    return changes, occurrences


def updates_for(changes: list[dict[str, Any]]) -> list[list[Any]]:
    return [[change["handle"], change.get("row"), change.get("column"), change["before"], change["text"]] for change in changes]


def report(changes: list[dict[str, Any]], occurrences: int, dry_run: bool) -> dict[str, Any]:
    return {
        "dry_run": dry_run,
        "entities": len(changes),
        "occurrences": occurrences,
        "changes": [
            {key: change[key] for key in ("handle", "type", "layer", "layout", "before", "text", "row", "column") if key in change}
            for change in changes[:MAX_REPORTED]
        ],
    }


def replace_text(
    bridge: Bridge,
    find: str,
    replace: str,
    case_sensitive: bool = False,
    layout: str | None = None,
    dry_run: bool = False,
    timeout: float = 30.0,
) -> dict[str, Any]:
    if not find:
        raise BricsCADError("The search text is empty.")
    changes, occurrences = plan_replacements(_all_matches(bridge, find, case_sensitive, timeout), find, replace, case_sensitive, layout)
    if not dry_run and changes:
        bridge.send(call("mcp:replace-texts", updates_for(changes)), timeout)
    return report(changes, occurrences, dry_run)


@mcp.tool(annotations=DESTRUCTIVE)
async def bricscad_replace_text(
    find: str,
    replace: str,
    case_sensitive: bool = False,
    layout: str | None = None,
    dry_run: bool = False,
    timeout: float = 30.0,
) -> dict[str, Any]:
    """Replace literal text in TEXT, MTEXT, MULTILEADER, table cells and block attributes.

    Changes every match or none, as one undo step. MTEXT format codes are never matched or
    changed, and replace is plain text: a line break in it becomes a new line in MTEXT.
    layout: "Model" or a sheet name, to change only there.
    dry_run: true reports what would change and changes nothing.
    Returns how many entities and matches, and up to 200 changes with their text before and after.
    Refuses if any match is on a locked layer.
    """
    return await _run(replace_text, find, replace, case_sensitive, layout, dry_run, timeout)
