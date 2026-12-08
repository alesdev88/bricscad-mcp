"""Connect mode against a real BricsCAD that stands in for the user's own.

Its startup script plays the user: it draws a line after an undo mark of its own, then types
MCPCONNECT, and types it again each time the listener stops. Esc can only be tested by hand,
and on macOS it does not reach the listener.
"""

import time

import pytest

from bricscad_mcp import connect
from bricscad_mcp.errors import NotRunning
from bricscad_mcp.lispgen import lisp_path
from bricscad_mcp.platforms import get_platform, select_installation
from bricscad_mcp.platforms.base import is_alive, terminate
from bricscad_mcp.session import CONNECTED, Session
from bricscad_mcp.tools import edit, selection
from real.helpers import entity_count, wait_until

pytestmark = pytest.mark.bricscad

# Before each MCPCONNECT the user selects their own line, unless something is selected already.
USER_SCRIPT = """(command "_.UNDO" "_Mark")
(command "_.LINE" '(0 0) '(5 5) "")
(setq test:own-line (entlast))
(load {loader})
(repeat 50
  (if (null (ssget "_I")) (sssetfirst nil (ssadd test:own-line)))
  (c:MCPCONNECT)
  (sleep 2000))
"""

LINE = {"type": "line", "start": [10, 0], "end": [11, 1]}


@pytest.fixture(scope="module")
def user_bricscad(no_shared_session_in_module, tmp_path_factory):
    """A BricsCAD started by hand, as far as the server knows: it only ever connects to it."""
    platform = get_platform()
    installation = select_installation(platform)
    # A copy an earlier test closed can take a few seconds to exit.
    gone = wait_until(lambda: not platform.running_pids(installation), timeout=60)
    assert gone, "Close that BricsCAD version first."
    folder = tmp_path_factory.mktemp("connect")
    connect.prepare(folder)
    script = tmp_path_factory.mktemp("user") / "user.lsp"
    script.write_text(USER_SCRIPT.format(loader=lisp_path(folder / connect.LOADER)), encoding="utf-8")
    pid = platform.start(installation, script)
    yield platform, folder, pid
    terminate(pid)


@pytest.fixture
def connected(user_bricscad):
    platform, folder, pid = user_bricscad
    session = Session(platform, connect_dir=folder)
    result = session.connect(wait_seconds=120)
    assert result["connected"] is True, result
    yield session
    if session.mode is not None:
        session.disconnect()
    session.close()


def test_connects_to_the_drawing_already_open(connected):
    assert connected.mode == CONNECTED
    assert connected.status()["drawing"].startswith("Drawing")


def test_edits_land_in_the_open_drawing(connected):
    before = entity_count(connected)
    edit.create_entities(connected.bridge, [LINE])
    assert entity_count(connected) == before + 1
    edit.undo(connected.bridge)


def test_undo_never_reaches_the_users_own_work(connected):
    before = entity_count(connected)
    edit.create_entities(connected.bridge, [LINE])
    edit.create_entities(connected.bridge, [LINE])
    result = edit.undo(connected.bridge, steps=5)
    assert result["undone"] == 2
    assert entity_count(connected) == before >= 1


def test_idle_polls_leave_no_undo_steps(connected):
    handle = edit.create_entities(connected.bridge, [LINE])["created"][0]["handle"]
    time.sleep(3)  # about six polls
    gone = connected.bridge.send(f'(progn (command "_.U") (null (entget (handent "{handle}"))))')
    assert gone is True


def test_after_disconnect_the_next_undo_step_is_the_last_edit(user_bricscad, connected):
    handle = edit.create_entities(connected.bridge, [LINE])["created"][0]["handle"]
    time.sleep(3)  # idle polls, each a _.DELAY
    connected.disconnect()
    # Its script types MCPCONNECT again two seconds later.
    assert connected.connect(wait_seconds=30)["connected"] is True
    time.sleep(3)
    gone = connected.bridge.send(f'(progn (command "_.U") (null (entget (handent "{handle}"))))')
    assert gone is True


def test_disconnect_closes_nothing(user_bricscad, connected):
    _, _, pid = user_bricscad
    result = connected.disconnect()
    assert result == {"disconnected": True, "listener_stopped": True}
    assert is_alive(pid)
    with pytest.raises(NotRunning):
        connected.require_bridge()


def test_a_new_mcpconnect_starts_a_new_undo_history(user_bricscad, connected):
    edit.create_entities(connected.bridge, [LINE])
    connected.disconnect()
    assert connected.connect(wait_seconds=30)["connected"] is True
    assert edit.undo(connected.bridge, steps=3)["undone"] == 0


def test_quiet_server_hands_the_window_back_and_closes_nothing(user_bricscad, connected):
    _, _, pid = user_bricscad
    connected.bridge.send("(setq *mcp-quiet-polls* 4)")
    connected._stop_alive.set()
    connected.bridge.expire_alive_for_test()
    assert wait_until(lambda: connected.bridge.heartbeat_age() is None, timeout=30)
    assert is_alive(pid)


def test_an_idle_minute_hands_the_window_back(user_bricscad, connected):
    _, _, pid = user_bricscad
    assert connected.bridge.send("*mcp-idle-limit*") == 120  # about a minute
    connected.bridge.send("(setq *mcp-idle-limit* 4)")
    assert wait_until(lambda: connected.bridge.heartbeat_age() is None, timeout=30)
    assert is_alive(pid)


def test_the_users_selection_is_kept(connected):
    result = selection.user_selection(connected.bridge)
    assert result["connected"] is True
    assert [item["type"] for item in result["items"]] == ["LINE"]
    assert result["items"][0]["bbox"][0][:2] == [0, 0]


def test_entities_chosen_by_claude_are_selected_when_handed_back(user_bricscad, connected):
    handle = edit.create_entities(connected.bridge, [LINE])["created"][0]["handle"]
    assert selection.select_on_disconnect(connected.bridge, [handle]) == {"will_select": 1}
    connected.disconnect()
    # The user script keeps a selection it finds, and types MCPCONNECT again.
    assert connected.connect(wait_seconds=30)["connected"] is True
    assert [item["handle"] for item in selection.user_selection(connected.bridge)["items"]] == [handle]
