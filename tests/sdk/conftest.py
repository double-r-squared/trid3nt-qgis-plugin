"""The SDK runner in this process for a test that stubs a workflow: the lease, the wait and the log are the product's,
the runner's process and its child are a thread of this one, so a stub the test made reaches the solve."""

from __future__ import annotations

import os
import threading

import pytest


async def _in_process(root, handoff):
    from trid3nt.runtime.script import Executed
    from trid3nt.runtime.workflow import RunResult
    from trid3nt.solver.stop import Stopped
    from trid3nt.workspace import runner

    told = []
    await runner.solve(handoff, told.append)
    kind, *args = next((event.kind, *event.args) for event in reversed(told)
                       if event.kind in {"complete", "refused", "stopped"})
    if kind == "refused":
        raise runner._refusal(*args)
    if kind == "stopped":
        raise Stopped(RunResult(value=None), None, args[1], recorded=True)
    return Executed(None, args[1])


class _Runner:
    """A runner thread standing where the runner's process would."""

    def __init__(self, root, run_id):
        from trid3nt.workspace import runner

        self.pid = os.getpid()
        self.thread = threading.Thread(target=runner._serve, args=(root, run_id, _in_process), daemon=True)
        self.thread.start()

    def poll(self):
        return None if self.thread.is_alive() else 0


@pytest.fixture
def inline_runner(monkeypatch):
    from trid3nt.workspace import runner

    started = []
    monkeypatch.setattr(runner, "_spawn", lambda root, run_id: started.append(_Runner(root, run_id)) or started[-1])
    yield started
    for held in started:
        held.thread.join(timeout=60)
