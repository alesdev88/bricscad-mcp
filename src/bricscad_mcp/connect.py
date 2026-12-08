"""The fixed folder through which this server works in the user's own BricsCAD.

The user loads `mcp-connect.lsp` once and types MCPCONNECT. That runs the same listener as
the server's own copy, on `queue/`, until Claude is done. The LISP is copied here, so the command keeps
working after the package moves, and MCPCONNECT reloads it each time, so it stays current.
"""

import os
import shutil
from pathlib import Path

import psutil

from .errors import BricsCADError
from .lispgen import lisp_str

LISP_DIR = Path(__file__).parent / "lisp"
LISP_FIRST = ["json.lsp", "listener.lsp"]
LOADER = "mcp-connect.lsp"


def lisp_files() -> list[str]:
    """The package's LISP files, in the order they must load."""
    others = sorted(p.name for p in LISP_DIR.glob("*.lsp") if p.name not in LISP_FIRST)
    return [*LISP_FIRST, *others]


def prepare(folder: Path) -> Path:
    """Write the loader, the LISP and an empty queue. Returns the queue."""
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    lisp = folder / "lisp"
    lisp.mkdir(mode=0o700, exist_ok=True)
    names = lisp_files()
    for name in names:
        shutil.copyfile(LISP_DIR / name, lisp / name)
    loads = "".join(f"(load (strcat *mcp-connect-root* {lisp_str('lisp/' + name)}))\n" for name in names)
    (lisp / "load-all.lsp").write_text(loads, encoding="utf-8")
    (folder / LOADER).write_text(_loader(folder), encoding="utf-8")
    queue = folder / "queue"
    queue.mkdir(mode=0o700, exist_ok=True)
    return queue


def load_line(folder: Path) -> str:
    """What the user types once in BricsCAD to make MCPCONNECT available."""
    return f"(load {lisp_str((folder / LOADER).as_posix())})"


def claim(folder: Path) -> None:
    """Make this server the only one using the queue. Replies there are cleared per request,
    so two servers would lose each other's."""
    owner = folder / "owner"
    other = _read_pid(owner)
    if other is not None and other != os.getpid() and _alive(other):
        raise BricsCADError(
            f"Another MCP server (process {other}) is connected to your BricsCAD, probably from "
            "another Claude session. Disconnect it there with bricscad_disconnect first."
        )
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    owner.write_text(str(os.getpid()), encoding="utf-8")


def release(folder: Path) -> None:
    owner = folder / "owner"
    if _read_pid(owner) == os.getpid():
        owner.unlink(missing_ok=True)


def _read_pid(path: Path) -> int | None:
    try:
        return int(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _alive(pid: int) -> bool:
    try:
        return psutil.Process(pid).status() != psutil.STATUS_ZOMBIE
    except psutil.NoSuchProcess:
        return False


def _loader(folder: Path) -> str:
    root = lisp_str(folder.as_posix() + "/")
    return f""";; BricsCAD MCP. Loading this file adds the MCPCONNECT command. The server rewrites it.
(setq *mcp-connect-root* {root})

;; Lets Claude work in the current drawing until it is done. BricsCAD stays yours: nothing is closed.
(defun c:MCPCONNECT (/ *error* state)
  (defun *error* (message)
    (if mcp:connect-end (mcp:connect-end))
    (princ "\\nMCP disconnected. You have control again.")
    (princ)
  )
  (load (strcat *mcp-connect-root* "lisp/load-all.lsp"))
  (princ "\\nMCP connected: Claude is working in this drawing. BricsCAD is busy until Claude is done, or a minute after its last request.")
  (setq state (mcp:connect-listen (strcat *mcp-connect-root* "queue/")))
  (princ
    (cond
      ((= state 'quit) "\\nMCP disconnected by Claude. You have control again.")
      ((= state 'quiet) "\\nMCP disconnected: the MCP server stopped answering.")
      ((= state 'idle) "\\nMCP disconnected after a minute without a request. Type MCPCONNECT to connect again.")
      (T "\\nMCP disconnected.")
    )
  )
  (princ)
)

(princ "\\nBricsCAD MCP loaded. Type MCPCONNECT to let Claude work in the current drawing.")
(princ)
"""
