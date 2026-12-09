"""Connect mode: working in the user's own BricsCAD through MCPCONNECT, with BricsCAD faked."""

import os
import time

import pytest

from bricscad_mcp import connect
from bricscad_mcp.errors import BricsCADError, NotRunning, ProcessDied
from bricscad_mcp.session import CONNECTED, CONNECTING, Session
from fake_listener import FakeListener


class UserBricsCAD(FakeListener):
    """The user's BricsCAD after MCPCONNECT: answers until quit.flag, then drops its heartbeat."""

    def __init__(self, queue, handler):
        super().__init__(queue, handler)
        self.stopped_by_server = False

    def _run(self) -> None:
        while not self._stop.is_set():
            if (self.queue_dir / "quit.flag").exists():
                (self.queue_dir / "quit.flag").unlink()
                self.stopped_by_server = True
                break
            (self.queue_dir / "heartbeat").write_text("beat", encoding="utf-8")
            for request in sorted(self.queue_dir.glob("*.lsp")):
                self._answer(request)
            time.sleep(0.005)
        (self.queue_dir / "heartbeat").unlink(missing_ok=True)

    def escape(self) -> None:
        """The user presses Esc."""
        self._stop.set()
        self._thread.join(timeout=5)


@pytest.fixture
def user_bricscad(session, fake):
    """Starts listening the way MCPCONNECT does, on the queue the server prepared."""
    started = []

    def start():
        queue = connect.prepare(session.connect_dir)
        listener = UserBricsCAD(queue, fake._handle)
        listener.__enter__()
        started.append(listener)
        return listener

    yield start
    for listener in started:
        listener.escape()


def test_connect_without_a_listener_says_what_to_type(session):
    result = session.connect(wait_seconds=0)
    assert result["connected"] is False
    assert "MCPCONNECT" in result["instructions"]
    loader = session.connect_dir / connect.LOADER
    assert result["load_once"] == f'(load "{loader.as_posix()}")'
    assert loader.is_file() and (session.connect_dir / "queue").is_dir()
    assert session.mode == CONNECTING


def test_connect_folder_is_owner_only(session):
    session.connect(wait_seconds=0)
    if os.name == "posix":
        for folder in (session.connect_dir, session.connect_dir / "queue"):
            assert (folder.stat().st_mode & 0o777) == 0o700


def test_loader_defines_the_command_and_loads_every_lisp_file(session):
    session.connect(wait_seconds=0)
    loader = (session.connect_dir / connect.LOADER).read_text(encoding="utf-8")
    assert "(defun c:MCPCONNECT" in loader
    assert f'(setq *mcp-connect-root* "{session.connect_dir.as_posix()}/")' in loader
    loads = (session.connect_dir / "lisp" / "load-all.lsp").read_text(encoding="utf-8").splitlines()
    names = connect.lisp_files()
    assert names[:2] == ["json.lsp", "listener.lsp"]
    assert loads == [f'(load (strcat *mcp-connect-root* "lisp/{name}"))' for name in names]
    for name in names:
        copied = session.connect_dir / "lisp" / name
        assert copied.read_bytes() == (connect.LISP_DIR / name).read_bytes()


def test_connect_to_a_listening_bricscad(session, fake, user_bricscad):
    fake.drawing = "Načrt.dwg"
    user_bricscad()
    result = session.connect(wait_seconds=2)
    assert result["connected"] is True and result["drawing"] == "Načrt.dwg"
    assert session.mode == CONNECTED
    assert fake.requests[0] == "(mcp:text-encoding)"


def test_any_tool_finishes_connecting_once_the_user_typed_mcpconnect(session, fake, user_bricscad):
    session.connect(wait_seconds=0)
    user_bricscad()
    time.sleep(0.05)
    assert session.require_bridge().send("(mcp:current-drawing)") == "Drawing1.dwg"
    assert session.mode == CONNECTED


def test_a_tool_before_mcpconnect_says_what_to_type(session):
    session.connect(wait_seconds=0)
    with pytest.raises(NotRunning, match="MCPCONNECT"):
        session.require_bridge()
    assert session.mode == CONNECTING


def test_disconnect_stops_listening_and_closes_nothing(session, fake, user_bricscad):
    listener = user_bricscad()
    session.connect(wait_seconds=2)
    # The wait ends as soon as the heartbeat goes; 0.2 seconds was too short on a busy CI runner.
    session.stop_wait_seconds = 10
    result = session.disconnect()
    assert result == {"disconnected": True, "listener_stopped": True}
    assert listener.stopped_by_server and fake.terminated == []
    assert session.mode is None and not (session.connect_dir / "owner").exists()
    assert not any("unsaved" in request for request in fake.requests)


def test_disconnect_before_mcpconnect_leaves_no_quit_flag(session):
    session.connect(wait_seconds=0)
    assert session.disconnect()["disconnected"] is True
    assert not (session.connect_dir / "queue" / "quit.flag").exists()


def test_stop_only_disconnects_even_with_unsaved_work(session, fake, user_bricscad):
    fake.unsaved = 3
    listener = user_bricscad()
    session.connect(wait_seconds=2)
    assert session.stop()["disconnected"] is True
    assert listener.stopped_by_server and fake.terminated == []


def test_esc_in_bricscad_is_reported_with_what_to_do(session, user_bricscad):
    listener = user_bricscad()
    session.connect(wait_seconds=2)
    listener.escape()
    with pytest.raises(NotRunning, match="MCPCONNECT"):
        session.require_bridge()
    assert session.mode is None


def test_a_request_fails_fast_when_the_listener_goes(session, user_bricscad):
    listener = user_bricscad()
    session.connect(wait_seconds=2)
    bridge = session.require_bridge()
    listener.escape()
    started = time.monotonic()
    with pytest.raises(ProcessDied, match="MCPCONNECT"):
        bridge.send("(mcp:current-drawing)", timeout=5)
    assert time.monotonic() - started < 1


def test_a_busy_listener_still_counts_as_there(session, user_bricscad):
    user_bricscad().escape()
    session.connect(wait_seconds=0)
    queue = session.connect_dir / "queue"
    then = time.time() - 60
    (queue / "heartbeat").write_text("beat", encoding="utf-8")
    os.utime(queue / "heartbeat", (then, then))
    assert session._listener_alive() is False
    (queue / "123.run").write_text("(slow)", encoding="utf-8")
    assert session._listener_alive() is True


def test_an_old_heartbeat_is_not_listening(session):
    queue = connect.prepare(session.connect_dir)
    (queue / "heartbeat").write_text("beat", encoding="utf-8")
    then = time.time() - 60
    os.utime(queue / "heartbeat", (then, then))
    assert session.connect(wait_seconds=0)["connected"] is False


def test_start_refuses_while_connected(session, user_bricscad):
    user_bricscad()
    session.connect(wait_seconds=2)
    with pytest.raises(BricsCADError, match="bricscad_disconnect"):
        session.start()


def test_connect_refuses_while_running_its_own_copy(session):
    session.start()
    with pytest.raises(BricsCADError, match="bricscad_stop"):
        session.connect(wait_seconds=0)


def test_connect_refuses_while_another_server_is_connected(session, monkeypatch):
    session.connect_dir.mkdir(parents=True)
    (session.connect_dir / "owner").write_text("999999", encoding="utf-8")
    monkeypatch.setattr("bricscad_mcp.connect._alive", lambda pid: pid == 999999)
    with pytest.raises(BricsCADError, match="Another MCP server"):
        session.connect(wait_seconds=0)


def test_connect_takes_over_from_a_server_that_has_gone(session, monkeypatch):
    session.connect_dir.mkdir(parents=True)
    (session.connect_dir / "owner").write_text("999999", encoding="utf-8")
    monkeypatch.setattr("bricscad_mcp.connect._alive", lambda pid: False)
    session.connect(wait_seconds=0)
    assert (session.connect_dir / "owner").read_text(encoding="utf-8") == str(os.getpid())


def test_server_exit_hands_the_window_back(session, user_bricscad):
    listener = user_bricscad()
    session.connect(wait_seconds=2)
    session.close()
    deadline = time.monotonic() + 2
    while not listener.stopped_by_server and time.monotonic() < deadline:
        time.sleep(0.01)
    assert listener.stopped_by_server
    assert not (session.connect_dir / "owner").exists()


def test_status_while_connected(session, fake, user_bricscad):
    user_bricscad()
    session.connect(wait_seconds=2)
    status = session.status()
    assert status["mode"] == CONNECTED and status["running"] is True
    assert status["pid"] is None and status["drawing"] == "Drawing1.dwg"


def test_status_while_waiting_for_mcpconnect(session):
    session.connect(wait_seconds=0)
    status = session.status()
    assert status["mode"] == CONNECTING and status["running"] is False


def test_reconnecting_after_esc(session, user_bricscad):
    user_bricscad().escape()
    session.connect(wait_seconds=0)
    user_bricscad()
    assert session.connect(wait_seconds=2)["connected"] is True


def test_stop_and_disconnect_when_nothing_is_connected(fake):
    s = Session(fake)
    with pytest.raises(NotRunning):
        s.disconnect()
    s.close()


@pytest.mark.anyio
async def test_connect_and_disconnect_tools(client, fake, tmp_path):
    from bricscad_mcp import server

    s = server.session()
    waiting = await client.call_tool("bricscad_connect", {"wait_seconds": 0})
    assert waiting.structured_content["connected"] is False
    listener = UserBricsCAD(connect.prepare(s.connect_dir), fake._handle)
    with listener:
        connected = await client.call_tool("bricscad_connect", {"wait_seconds": 2})
        assert connected.structured_content["connected"] is True
        disconnected = await client.call_tool("bricscad_disconnect", {})
        assert disconnected.structured_content["disconnected"] is True
    assert listener.stopped_by_server
