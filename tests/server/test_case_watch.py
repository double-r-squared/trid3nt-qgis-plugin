"""An edit of the open case's case.py made outside the daemon is planned once; the daemon's own edits are not."""

import asyncio
import types

from trid3nt_server.server.dispatch import case_script
from trid3nt_server.server.session import case_watch
from trid3nt_server.server.session.state import SessionState


def _watched(tmp_path, monkeypatch, seen):
    monkeypatch.setattr(case_script, "case_root", lambda case_id: tmp_path)
    monkeypatch.setattr(case_watch, "_POLL_S", 0.05)
    monkeypatch.setattr(case_watch, "_ensure_emitter", lambda websocket, state: None)

    async def planned(state, case_id, path):
        seen.append(path.read_text())
        return "checklist"

    monkeypatch.setattr(case_watch, "_plan", planned)
    state = SessionState(session_id="s")
    state.active_case_id = "case-1"
    return state, types.SimpleNamespace(close_code=None)


def test_an_outside_edit_is_planned_once_and_a_touch_or_a_turn_edit_is_not(tmp_path, monkeypatch):
    seen = []
    state, socket = _watched(tmp_path, monkeypatch, seen)
    path = tmp_path / "case.py"
    path.write_text("m = 1\n")

    async def drive():
        case_watch.watch_case(socket, state)
        await asyncio.sleep(0.2)
        path.write_text("m = 1\n")
        await asyncio.sleep(0.3)
        assert seen == []
        path.write_text("m = 2\n")
        await asyncio.sleep(0.4)
        assert seen == ["m = 2\n"]
        state.inflight_tasks["case-1"] = object()
        path.write_text("m = 3\n")
        await asyncio.sleep(0.3)
        state.inflight_tasks.clear()
        await asyncio.sleep(0.3)
        assert seen == ["m = 2\n"]
        socket.close_code = 1000
        await asyncio.sleep(0.2)
        assert "case-1" not in case_watch._WATCHES

    asyncio.run(drive())
