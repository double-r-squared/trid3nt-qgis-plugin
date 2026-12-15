"""The open case's case.py watched for edits made outside the daemon: a change plans the case again.

A person, a notebook or an outside agent edits case.py in the folder; the daemon runs the plan the chat's ``pick`` and
``run`` run and the products it fetches reach the map by the session's emitter, as a fetch in a turn does.
"""

from __future__ import annotations

import asyncio
import logging
import time
from hashlib import sha256
from pathlib import Path
from typing import Any

from trid3nt_server.server.dispatch.emitter import _ensure_emitter
from trid3nt_server.server.session.state import SessionState

logger = logging.getLogger("trid3nt_server.server")

__all__ = ["watch_case"]

#: Seconds between looks at case.py; a change is planned once it has held still for one more.
_POLL_S = 1.0

#: case id -> the task watching its case.py. One watcher per case: the connection that opened it last owns it.
_WATCHES: dict[str, tuple[SessionState, asyncio.Task]] = {}


def _read(path: Path, seen: tuple[int, str] | None) -> tuple[int, str] | None:
    """The (mtime, sha256) of case.py, hashed only when its mtime moved; ``None`` when there is no file."""
    try:
        mtime = path.stat().st_mtime_ns
        if seen is not None and seen[0] == mtime:
            return seen
        return mtime, sha256(path.read_bytes()).hexdigest()
    except OSError:
        return None


async def _plan(state: SessionState, case_id: str, path: Path) -> str:
    """Plan the case.py now on disk with the session's emitter bound -> the checklist text."""
    from trid3nt.assist.pick import _plan_settings
    from trid3nt.assist.source import Source, _bytes
    from trid3nt.render.emission import _CURRENT_EMITTER, bind_turn_case

    body = _bytes(path)
    if body is None:
        return "case.py is gone"
    source = Source(path, body, body)
    bind_turn_case(case_id)
    token = _CURRENT_EMITTER.set(state.emitter)
    try:
        result = await source.model()._run(plan=True, settings=_plan_settings(source), source=source)
    finally:
        _CURRENT_EMITTER.reset(token)
    return repr(result.form) if result.form is not None else result.sentence


async def _watch(websocket: Any, state: SessionState, case_id: str, path: Path) -> None:
    seen = await asyncio.to_thread(_read, path, None)
    quiet_until = 0.0
    while state.active_case_id == case_id and websocket.close_code is None:
        await asyncio.sleep(_POLL_S)
        now = await asyncio.to_thread(_read, path, seen)
        if now == seen:
            continue
        # A turn edits case.py itself (pick, run): its edits are the baseline, and so are those that land as it ends.
        if state.inflight_tasks:
            quiet_until = time.monotonic() + 2 * _POLL_S
        if now is None or (seen is not None and now[1] == seen[1]) or time.monotonic() < quiet_until:
            seen = now
            continue
        again = await asyncio.to_thread(_read, path, now)
        if again != now:
            seen = now
            continue
        logger.info("case.py of %s changed outside the daemon; planning it", case_id)
        try:
            logger.info("case %s plan after an outside edit:\n%s", case_id, await _plan(state, case_id, path))
        except Exception:  # noqa: BLE001 - case.py is the person's Python; a plan that fails leaves the watch running
            logger.exception("the plan of the outside edit of %s failed", case_id)
        seen = await asyncio.to_thread(_read, path, None)
    if _WATCHES.get(case_id, (None, None))[1] is asyncio.current_task():
        _WATCHES.pop(case_id, None)


def watch_case(websocket: Any, state: SessionState) -> None:
    """Watch the connection's active case's case.py, replacing any watcher another connection holds; a no-op when
    this connection already watches it, or the case has no folder."""
    from trid3nt_server.server.dispatch.case_script import case_root

    case_id = state.active_case_id
    root = case_root(case_id)
    if root is None:
        return
    held = _WATCHES.get(case_id)
    if held is not None and held[0] is state and not held[1].done():
        return
    if held is not None:
        held[1].cancel()
    _ensure_emitter(websocket, state)
    task = asyncio.create_task(_watch(websocket, state, case_id, root / "case.py"))
    task.add_done_callback(lambda done: done.cancelled() or done.exception())
    _WATCHES[case_id] = (state, task)
