"""An SDK run solves under a runner process of its own: it outlives its waiter, re-attaches, ends on an outside cancel,
a lapsed ephemeral waiter or its budget, and the case lock holds between processes."""

from __future__ import annotations

import asyncio
import contextvars
import json
import subprocess
import sys
import threading
import time
from contextlib import suppress
from pathlib import Path

import pytest

from trid3nt import case
from trid3nt.workspace import runner
from trid3nt.workspace.lock import Lock

from .test_fill_deck import _ZERO_FETCH, _stubbed

#: What the runner's child holds instead of the engine: a solve that sleeps for RUNNER_TEST_SOLVE_S seconds, and the
#: stubbed mesh kept as it is.
_CHILD = r"""
import asyncio, os
from trid3nt.engines.telemac import workflow as tw
from trid3nt.engines.telemac.authoring import initial_state
initial_state.saved_time = lambda uri: 3600.0

async def run_sheet(*_args, **kwargs):
    await asyncio.sleep(float(os.environ["RUNNER_TEST_SOLVE_S"]))
    return {"run_id": kwargs["staged"]["run_id"]}

class Published:
    run_id = "RUNFILLDECK"

    def model_copy(self, update):
        return self

async def publish_outputs(*_args, **_kwargs):
    return Published()

async def keep_mesh(*_args, **_kwargs):
    return {"name": "keep"}

tw.run_sheet, tw.publish_outputs = run_sheet, publish_outputs
from trid3nt.mesh import step as mesh_step
mesh_step.keep_mesh = keep_mesh
"""


@pytest.fixture
def detached(monkeypatch):
    """The fill stubbed in this process; the run solved by a real runner process whose child sleeps instead."""
    monkeypatch.setattr(runner, "_SERVE", "from trid3nt.workspace import runner\nrunner._BOOT = "
                        + repr(_CHILD + "\n" + runner._BOOT) + "\n" + runner._SERVE)
    monkeypatch.setattr(runner, "_POLL_S", 0.1)
    return _stubbed(monkeypatch)


def _until(predicate, timeout_s=60.0):
    deadline = time.monotonic() + timeout_s
    while not predicate():
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.1)


def _running(root: Path) -> runner.Lease | None:
    for path in (root / "runs").glob("*/runner.json"):
        lease = runner.Lease(root, path.parent.name)
        if (lease.read() or {}).get("status") == "running":
            return lease
    return None


def _interrupted(model) -> str:
    """Start ``model.run()`` and interrupt its wait once its runner is up -> the run's id."""
    async def body():
        task = asyncio.create_task(model._run())
        while _running(model._case.root) is None:
            assert not task.done(), task.result()
            await asyncio.sleep(0.1)
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task

    asyncio.run(body())
    return _running(model._case.root).run_id


def test_an_interrupted_wait_leaves_the_run_going_and_an_unchanged_model_re_attaches_then_returns_it(
        detached, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("RUNNER_TEST_SOLVE_S", "3")
    c = case(tmp_path / "detached")
    m = c.model('telemac_dye_release', **_ZERO_FETCH)
    run_id = _interrupted(m)
    assert f"stopped waiting on run {run_id}; it goes on" in capsys.readouterr().out
    assert runner.Lease(c.root, run_id).live()
    detached.clear()
    attached = m.run()
    said = capsys.readouterr().out
    assert f"run {run_id} is solving this model unchanged; waiting on it" in said and "[trid3nt] complete" in said
    assert attached.record["model"] == "telemac_dye_release" and attached.record["version"] == m.version
    assert "solve" not in detached and "mesh" not in detached
    again = m.run()
    assert capsys.readouterr().out == f"[trid3nt] nothing changed since run {run_id}; change an input to re-solve\n"
    assert again.record == attached.record and not detached
    assert [e.kind for e in c.runs.log(run_id, level=0)] == ["complete"]


def test_an_ephemeral_run_whose_waiter_stops_beating_stops_gracefully_for_that_reason(
        detached, tmp_path, monkeypatch, user_settings):
    user_settings(EPHEMERAL=True, EPHEMERAL_BEATS=1)
    monkeypatch.setenv("RUNNER_TEST_SOLVE_S", "60")
    c = case(tmp_path / "ephemeral")
    run_id = _interrupted(c.model('telemac_dye_release', **_ZERO_FETCH))
    lease = runner.Lease(c.root, run_id)
    _until(lambda: not lease.live(), timeout_s=40)
    held = lease.read()
    assert (held["status"], held["code"]) == ("stopped", "ephemeral_lapsed")


def test_a_cancel_from_outside_the_script_ends_the_waited_run_as_that_cancel(detached, tmp_path, monkeypatch):
    monkeypatch.setenv("RUNNER_TEST_SOLVE_S", "60")
    c = case(tmp_path / "cancelled")
    m = c.model('telemac_dye_release', **_ZERO_FETCH)
    ran = {}
    waiter = threading.Thread(target=lambda: ran.setdefault("result", m.run()))
    waiter.start()
    _until(lambda: _running(c.root) is not None)
    run_id = _running(c.root).run_id
    stopped = case(c.root).runs.cancel(run_id)
    waiter.join(timeout=60)
    assert (stopped.run_id, stopped.reason, stopped.strength) == (run_id, "USER_STOP", "graceful")
    assert ran["result"].code == "USER_STOP"
    with pytest.raises(Exception) as unknown:
        c.runs.cancel("01ARZ3NDEKTSV4RRFFQ69G5FAV")
    assert unknown.value.error_code == "RUN_UNKNOWN"


def test_a_run_past_its_time_limit_stops_with_the_limit_as_its_reason(detached, tmp_path, monkeypatch):
    monkeypatch.setenv("RUNNER_TEST_SOLVE_S", "60")
    failed = case(tmp_path / "budget").model('telemac_dye_release', **_ZERO_FETCH).run(time_limit=2)
    assert failed.code == "SCRIPT_TIME_BUDGET"


_COUNT = r"""
import sys
from pathlib import Path
from trid3nt.workspace.lock import Lock
root = Path(sys.argv[1])
for _ in range(40):
    with Lock.edited(root) as lock:
        lock.data["count"] = lock.data.get("count", 0) + 1
"""


def test_two_processes_writing_the_case_lock_lose_no_update(tmp_path):
    root = tmp_path / "locked"
    root.mkdir()
    writers = [subprocess.Popen([sys.executable, "-c", _COUNT, str(root)]) for _ in range(3)]
    assert [writer.wait(timeout=120) for writer in writers] == [0, 0, 0]
    assert Lock(root).data["count"] == 120


_HELD = contextvars.ContextVar("held", default=None)


def test_a_blocking_entry_inside_a_running_loop_runs_on_its_own_loop_with_this_context():
    async def work():
        await asyncio.sleep(0)
        return _HELD.get()

    async def cell():
        _HELD.set("from the cell")
        return runner.blocking(work)

    assert asyncio.run(cell()) == "from the cell"


def test_the_persons_binding_wins_over_the_runs_own_statements_through_the_fill(
        monkeypatch, tmp_path, capsys, user_settings):
    from trid3nt.settings import bind_run, reset_run

    _stubbed(monkeypatch)
    user_settings(VERBOSE=0)
    token = bind_run({"VERBOSE": 2})
    try:
        case(tmp_path / "verbose").model('telemac_dye_release', **_ZERO_FETCH).run(plan=True).form
    finally:
        reset_run(token)
    assert "[trid3nt] mesh ..." in capsys.readouterr().out
