"""Starts and stops the one BricsCAD process this server owns."""

import atexit
import codecs
import shutil
import threading
import time
import uuid
from pathlib import Path

from . import connect
from .bridge import ENCODING, Bridge
from .errors import BricsCADError, BridgeTimeout, NotRunning, ProcessDied, SafetyRefused
from .lispgen import call, lisp_path, lisp_str
from .platforms import select_installation
from .platforms.base import Platform, is_alive, terminate

LISP_DIR = connect.LISP_DIR

# A listener writes its heartbeat about twice a second, and not while it runs a request.
LISTENING_HEARTBEAT_SECONDS = 3.0
GONE_HEARTBEAT_SECONDS = 10.0

OWN = "own"
CONNECTED = "connected"
CONNECTING = "connecting"


class Session:
    def __init__(self, platform: Platform, base_dir: Path | None = None, connect_dir: Path | None = None):
        self._platform = platform
        self._base_dir = Path(base_dir) if base_dir else platform.state_dir() / "sessions"
        self._connect_dir = Path(connect_dir) if connect_dir else platform.state_dir() / "connect"
        self._bridge: Bridge | None = None
        self._pid: int | None = None
        self._version: str | None = None
        self._mode: str | None = None
        self._stop_alive = threading.Event()
        self.stop_wait_seconds = 15.0
        self.unsaved_check_timeout = 10.0
        self.status_timeout = 5.0
        self.alive_interval_seconds = 30.0
        atexit.register(self.close)

    @property
    def platform(self) -> Platform:
        return self._platform

    @property
    def bridge(self) -> Bridge | None:
        return self._bridge

    @property
    def pid(self) -> int | None:
        return self._pid

    @property
    def mode(self) -> str | None:
        """OWN for the copy this server started, CONNECTED for the user's own BricsCAD."""
        return self._mode

    @property
    def connect_dir(self) -> Path:
        return self._connect_dir

    def start(self, version: str | None = None, timeout: float = 120.0) -> dict:
        """Start a new BricsCAD process and wait for its listener."""
        if self._pid is not None and is_alive(self._pid):
            raise BricsCADError(f"BricsCAD is already running as process {self._pid}. Use bricscad_stop first.")
        if self._mode in (CONNECTED, CONNECTING):
            raise BricsCADError("This server is connected to your own BricsCAD. Use bricscad_disconnect first.")
        self._clear()

        installation = select_installation(self._platform, version)
        running = self._platform.running_pids(installation)
        if running:
            raise BricsCADError(
                f"BricsCAD V{installation.version} is already running as process "
                f"{', '.join(str(pid) for pid in sorted(running))}. A second copy of the same version "
                "does not start its listener. Close that copy first, or choose another version."
            )
        self._base_dir.mkdir(parents=True, exist_ok=True)
        self._remove_old_sessions()
        # The startup script stays out of the queue, or the listener would run it as a request.
        folder = self._base_dir / uuid.uuid4().hex
        folder.mkdir(mode=0o700)
        queue = folder / "queue"
        queue.mkdir(mode=0o700)

        bridge = Bridge(queue, alive_check=lambda: self._pid is not None and is_alive(self._pid))
        bridge.touch_alive()
        script = folder / "bootstrap.lsp"
        script.write_text(_bootstrap(queue), encoding="utf-8")

        self._pid = self._platform.start(installation, script)
        self._version = installation.version
        self._bridge = bridge
        self._mode = OWN
        (folder / "pid").write_text(str(self._pid), encoding="utf-8")
        self._start_alive_thread(bridge)
        self._wait_for_listener(bridge, timeout)
        bridge.reply_encoding = _lisp_text_encoding(bridge)
        return {"pid": self._pid, "version": self._version, "executable": str(installation.executable)}

    def stop(self, discard: bool = False) -> dict:
        """Close the process this session started. Refuses to lose work unless told to.

        Connected to the user's own BricsCAD, it only disconnects: that BricsCAD stays open.
        """
        if self._mode in (CONNECTED, CONNECTING):
            return self.disconnect()
        bridge = self.require_bridge()
        if not discard:
            self._refuse_if_unsaved(bridge)
        if discard:
            (bridge.queue_dir / "discard.flag").touch()
        (bridge.queue_dir / "quit.flag").touch()

        pid = self._pid
        deadline = time.monotonic() + self.stop_wait_seconds
        while is_alive(pid) and time.monotonic() < deadline:
            time.sleep(0.05)
        forced = is_alive(pid)
        if forced:
            terminate(pid)
        self._clear()
        return {"stopped": True, "forced": forced}

    def status(self) -> dict:
        if self._mode in (CONNECTED, CONNECTING):
            return self._connected_status()
        running = self._pid is not None and is_alive(self._pid)
        status = {
            "mode": OWN if running else None,
            "running": running,
            "pid": self._pid if running else None,
            "version": self._version if running else None,
            "heartbeat_age": None,
            "drawing": None,
        }
        if running:
            status["heartbeat_age"] = self._bridge.heartbeat_age()
            try:
                status["drawing"] = self._bridge.send(call("mcp:current-drawing"), timeout=self.status_timeout)
            except BricsCADError:
                pass
        return status

    def require_bridge(self) -> Bridge:
        if self._mode == CONNECTING:
            self._finish_connecting()
        if self._mode == CONNECTED:
            if not self._listener_alive():
                self._end_connection()
                raise NotRunning(
                    "Your BricsCAD is no longer listening: a minute passed without a request, Esc was "
                    "pressed, or it closed. Ask the user to type MCPCONNECT in BricsCAD, "
                    "then call bricscad_connect."
                )
            return self._bridge
        if self._pid is None:
            raise NotRunning(
                "BricsCAD is not running. Start it with bricscad_start, or work in the user's own "
                "BricsCAD with bricscad_connect."
            )
        if not is_alive(self._pid):
            self._clear()
            raise ProcessDied("The BricsCAD process has stopped. Start a new one with bricscad_start.")
        return self._bridge

    def close(self) -> None:
        """Called when the server exits: ask the listener to stop, keeping any unsaved work.

        The user's own BricsCAD only stops listening and gets its window back.
        """
        self._stop_alive.set()
        if self._bridge is not None and self._bridge.queue_dir.is_dir():
            (self._bridge.queue_dir / "quit.flag").touch()
        if self._mode in (CONNECTED, CONNECTING):
            connect.release(self._connect_dir)

    # ---- Connect mode: the user's own BricsCAD ----

    def connect(self, wait_seconds: float = 3.0) -> dict:
        """Work in the BricsCAD the user already has open, through its MCPCONNECT command.

        If it is not listening yet, the result says what the user should type. Once they have,
        the next call to any tool finishes connecting.
        """
        if self._mode == OWN and self._pid is not None and is_alive(self._pid):
            raise BricsCADError(
                "This server is running its own BricsCAD. Close it with bricscad_stop before connecting to yours."
            )
        if self._mode == CONNECTED and self._listener_alive():
            return self._connected_result()
        if self._mode != CONNECTING:
            self._clear()
            connect.claim(self._connect_dir)
            queue = connect.prepare(self._connect_dir)
            bridge = Bridge(
                queue,
                alive_check=self._listener_alive,
                dead_message=(
                    "Your BricsCAD stopped listening. Ask the user to type MCPCONNECT in BricsCAD, "
                    "then call bricscad_connect."
                ),
            )
            bridge.touch_alive()
            self._bridge = bridge
            self._mode = CONNECTING
            self._start_alive_thread(bridge)

        deadline = time.monotonic() + max(0.0, wait_seconds)
        while not self._listening():
            if time.monotonic() >= deadline:
                return {
                    "connected": False,
                    "load_once": connect.load_line(self._connect_dir),
                    "instructions": (
                        "BricsCAD is not listening yet. Ask the user to type MCPCONNECT in BricsCAD, in the "
                        "drawing to work in. If BricsCAD says the command is unknown, they first type the "
                        "load_once line on its command line, or add that file to APPLOAD's Startup Suite to "
                        "have MCPCONNECT every time. Then call bricscad_connect again, or any other tool."
                    ),
                }
            time.sleep(0.1)
        self._finish_connecting()
        return self._connected_result()

    def disconnect(self) -> dict:
        """Give the user's BricsCAD its window back. It stays open with everything in it."""
        if self._mode not in (CONNECTED, CONNECTING):
            raise NotRunning("Not connected to your BricsCAD. Connect with bricscad_connect.")
        bridge = self._bridge
        was_listening = self._listener_alive()
        (bridge.queue_dir / "quit.flag").touch()
        deadline = time.monotonic() + self.stop_wait_seconds
        while was_listening and bridge.heartbeat_age() is not None and time.monotonic() < deadline:
            time.sleep(0.05)
        stopped = bridge.heartbeat_age() is None
        if not was_listening:
            # Nobody to read it: a later MCPCONNECT clears the queue anyway.
            (bridge.queue_dir / "quit.flag").unlink(missing_ok=True)
        self._end_connection()
        return {"disconnected": True, "listener_stopped": stopped or not was_listening}

    def _finish_connecting(self) -> None:
        if not self._listening():
            raise NotRunning(
                "Your BricsCAD is not listening yet. Ask the user to type MCPCONNECT in BricsCAD, "
                f"after loading it once with {connect.load_line(self._connect_dir)} if it is unknown. "
                "Then try again."
            )
        self._mode = CONNECTED
        self._bridge.reply_encoding = _lisp_text_encoding(self._bridge)

    def _connected_result(self) -> dict:
        drawing = None
        try:
            drawing = self._bridge.send(call("mcp:current-drawing"), timeout=self.status_timeout)
        except BricsCADError:
            pass
        return {
            "connected": True,
            "drawing": drawing,
            "note": (
                "Working in the user's own BricsCAD. They cannot use it while connected, so call "
                "bricscad_disconnect as soon as this task's drawing work is done. It also lets go "
                "after a minute without a request. Each edit is one undo step there, and nothing is "
                "saved unless asked."
            ),
        }

    def _connected_status(self) -> dict:
        listening = self._listening() or (self._mode == CONNECTED and self._listener_alive())
        status = {
            "mode": self._mode,
            "running": listening,
            "pid": None,
            "version": None,
            "heartbeat_age": self._bridge.heartbeat_age(),
            "drawing": None,
        }
        if listening and self._mode == CONNECTED:
            try:
                status["drawing"] = self._bridge.send(call("mcp:current-drawing"), timeout=self.status_timeout)
            except BricsCADError:
                pass
        return status

    def _listening(self) -> bool:
        """A listener reported in just now."""
        age = self._bridge.heartbeat_age() if self._bridge else None
        return age is not None and age < LISTENING_HEARTBEAT_SECONDS

    def _listener_alive(self) -> bool:
        """The listener is still there, perhaps busy with a long request."""
        if self._bridge is None:
            return False
        age = self._bridge.heartbeat_age()
        if age is None:
            return False
        return age < GONE_HEARTBEAT_SECONDS or any(self._bridge.queue_dir.glob("*.run"))

    def _end_connection(self) -> None:
        connect.release(self._connect_dir)
        self._clear()

    def _refuse_if_unsaved(self, bridge: Bridge) -> None:
        try:
            unsaved = bridge.send(call("mcp:unsaved-count"), timeout=self.unsaved_check_timeout)
        except BridgeTimeout:
            raise SafetyRefused(
                "Could not check for unsaved changes because BricsCAD is not answering. "
                "Check its window, or pass discard=true to close it and lose any changes."
            ) from None
        if unsaved:
            raise SafetyRefused(
                f"{unsaved} open drawing(s) have unsaved changes. Save them, or pass discard=true to lose them."
            )

    def _wait_for_listener(self, bridge: Bridge, timeout: float) -> None:
        deadline = time.monotonic() + timeout
        while bridge.heartbeat_age() is None:
            if not is_alive(self._pid):
                self._clear()
                raise ProcessDied("BricsCAD exited during startup. Check its licence and try bricscad_start again.")
            if time.monotonic() >= deadline:
                # This copy was started moments ago for the server, so it holds no work.
                terminate(self._pid)
                self._clear()
                raise BridgeTimeout(
                    f"BricsCAD started, but its listener did not report within {timeout:g} seconds, "
                    "so that copy was closed. A dialog may have been blocking it, such as a licence "
                    "prompt. Open BricsCAD by hand to check, close it, then try bricscad_start again."
                )
            time.sleep(0.1)

    def _start_alive_thread(self, bridge: Bridge) -> None:
        self._stop_alive = threading.Event()
        stop = self._stop_alive

        def keep_alive() -> None:
            while not stop.wait(self.alive_interval_seconds):
                try:
                    bridge.touch_alive()
                except OSError:
                    return

        threading.Thread(target=keep_alive, daemon=True).start()

    def _remove_old_sessions(self) -> None:
        for folder in self._base_dir.iterdir():
            if folder.is_dir() and not _has_live_process(folder):
                shutil.rmtree(folder, ignore_errors=True)

    def _clear(self) -> None:
        self._stop_alive.set()
        self._bridge = None
        self._pid = None
        self._version = None
        self._mode = None


def _has_live_process(folder: Path) -> bool:
    try:
        return is_alive(int((folder / "pid").read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return False


def _lisp_text_encoding(bridge: Bridge) -> str:
    """Return the encoding LISP writes replies in.

    LISP with Unicode support writes UTF-8. LISP without it, as BricsCAD runs on Windows,
    holds text in the system code page and writes those bytes unchanged.
    """
    try:
        probe = bridge.send(call("mcp:text-encoding"), timeout=10.0)
        code, codepage = probe
    except (BricsCADError, TypeError, ValueError):
        return ENCODING
    if not isinstance(code, int) or code > 255:
        return ENCODING
    number = str(codepage).upper().removeprefix("ANSI_")
    if not number.isdigit():
        return ENCODING
    try:
        codecs.lookup(f"cp{number}")
    except LookupError:
        return ENCODING
    return f"cp{number}"


def _bootstrap(queue: Path) -> str:
    loads = "".join(f"(load {lisp_path(LISP_DIR / name)})\n" for name in connect.lisp_files())
    return f"{loads}(mcp:listen {lisp_str(queue.as_posix() + '/')})\n"
