"""LISP calls that BricsCAD V25 lacks, so the listener runs on V25 and V26 alike.

On V25 the symbol-table collections (Layers, Linetypes, Blocks, TextStyles, DimStyles)
come back as a plain IAcadObject: Item works on them, but Add and Load fail with
DISP_E_UNKNOWNNAME. V25 also has no Path property on a block, so no vla-put-path,
and it crashes when the array from GetAttributes is turned into a list.
"""

import re
from pathlib import Path

import pytest

LISP_DIR = Path(__file__).parent.parent / "src" / "bricscad_mcp" / "lisp"
SOURCES = sorted(LISP_DIR.glob("*.lsp")) + sorted((Path(__file__).parent / "real").glob("*.py"))
TABLES = "layers|linetypes|blocks|textstyles|dimstyles"


@pytest.mark.parametrize("path", SOURCES, ids=lambda path: path.name)
def test_no_method_is_called_on_a_symbol_table_collection(path):
    text = path.read_text(encoding="utf-8")
    calls = re.findall(rf"\(\s*vla-(?!item\b)[a-z-]+\s+\(\s*vla-get-(?:{TABLES})\b", text, re.IGNORECASE)
    calls += re.findall(rf"'vla-(?!item\b)[a-z-]+\s+\(list\s+\(\s*vla-get-(?:{TABLES})\b", text, re.IGNORECASE)
    assert calls == []


@pytest.mark.parametrize("path", SOURCES, ids=lambda path: path.name)
def test_no_block_path_property(path):
    assert re.findall(r"vla-(?:put|get)-path\b", path.read_text(encoding="utf-8"), re.IGNORECASE) == []


@pytest.mark.parametrize("path", sorted(LISP_DIR.glob("*.lsp")), ids=lambda path: path.name)
def test_attributes_are_not_read_as_a_com_array(path):
    """Turning GetAttributes into a list crashes BricsCAD V25. Walk the ATTRIB entities instead."""
    text = path.read_text(encoding="utf-8")
    assert re.findall(r"getattributes|safearray->list", text, re.IGNORECASE) == []


def test_no_function_is_defined_twice():
    """The files load one after another, so a second defun silently replaces the first."""
    names = []
    for path in sorted(LISP_DIR.glob("*.lsp")):
        names += re.findall(r"\(defun\s+([^\s()]+)", path.read_text(encoding="utf-8"), re.IGNORECASE)
    assert sorted({name for name in names if names.count(name) > 1}) == []
