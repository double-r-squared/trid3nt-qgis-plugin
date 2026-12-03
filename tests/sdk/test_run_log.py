"""The run log: written into the case by whoever runs it, read back by level, printed as far as VERBOSE says."""

from __future__ import annotations

import asyncio

import pytest

from trid3nt import case
from trid3nt.errors import DeclarationError
from trid3nt.inputs.run_notes import journal_note
from trid3nt.render.emission import substep
from trid3nt.runtime.workflow import RunResult, Workflow
from trid3nt.engines.telemac.workflow import TelemacWorkflow
from trid3nt.store import objects as storage
from trid3nt.workspace import runs
from trid3nt.workspace.run_messages import RunEvent

from .test_model import _ZERO_FETCH, _Published

RUN = "01ARZ3NDEKTSV4RRFFQ69G5FAV"

#: Each run here stubs its workflow, so its runner solves in this process.
pytestmark = pytest.mark.usefixtures("inline_runner")


def _launch_that_speaks(monkeypatch):
    async def launch(self, state):
        async with substep(None, "mesh"):
            journal_note("a note the run states")
        runs.record("progress", {"step": "step 3 of 9", "elapsed_seconds": 12.0})
        runs.record("warning", "VIEW_NOT_WRITTEN", "depth")
        return RunResult(value=_Published(), results={})

    monkeypatch.setattr(TelemacWorkflow, "prepare", Workflow.prepare)
    monkeypatch.setattr(TelemacWorkflow, "solve", Workflow.solve)
    monkeypatch.setattr(TelemacWorkflow, "launch", launch)


def test_a_run_in_the_sdk_writes_every_event_to_its_log_in_the_case(monkeypatch, tmp_path, capsys, user_settings):
    user_settings(VERBOSE=0)
    _launch_that_speaks(monkeypatch)
    c = case(tmp_path / "log-case")
    result = c.model('telemac_dye_release', **_ZERO_FETCH).run()
    events = c.runs.log(result.run_id)
    assert [e.kind for e in events[-6:]] == ["stage-start", "note", "stage-end", "progress", "warning", "complete"]
    assert {e.kind for e in events[:-6]} == {"note"}
    assert events[-6].args == ["mesh"] and events[-5].args == ["a note the run states"]
    assert all(e.at for e in events)
    assert (tmp_path / "log-case" / "runs" / result.run_id / "log.jsonl").is_file()
    assert [e.kind for e in c.runs.log(result.run_id, level=0)] == ["complete"]
    assert [e.kind for e in c.runs.log(result.run_id, level=1)[-5:]] == [
        "stage-start", "note", "stage-end", "warning", "complete"]
    assert capsys.readouterr().out == "[trid3nt] complete\n"


@pytest.mark.parametrize("level, shown", [
    (1, ["mesh ...", "a note the run states", "  complete", "warning VIEW_NOT_WRITTEN: depth", "complete"]),
    (2, ["mesh ...", "a note the run states", "  complete", "step 3 of 9 (12 s)", "warning VIEW_NOT_WRITTEN: depth",
         "complete"]),
])
def test_the_printer_shows_what_the_users_verbose_allows(monkeypatch, tmp_path, capsys, user_settings, level, shown):
    user_settings(VERBOSE=level)
    _launch_that_speaks(monkeypatch)
    case(tmp_path / "print-case").model('telemac_dye_release', **_ZERO_FETCH).run()
    assert capsys.readouterr().out.splitlines()[-len(shown):] == [f"[trid3nt] {line}" for line in shown]


def test_a_run_that_states_verbose_over_the_users_is_printed_at_its_own_level(capsys, user_settings):
    from trid3nt.settings import bind_run, reset_run

    user_settings(VERBOSE=0)
    token = bind_run({"VERBOSE": 2})
    try:
        with runs.logging_run(printer=True):
            runs.record("progress", {"step": "step 1 of 9", "elapsed_seconds": 1.0})
    finally:
        reset_run(token)
    assert capsys.readouterr().out == "[trid3nt] step 1 of 9 (1 s)\n"


def test_a_log_named_late_keeps_what_came_before_and_continues_the_log_a_run_already_holds(tmp_path):
    token = storage.bind_store(storage.FileStore(tmp_path))
    try:
        with runs.logging_run():
            runs.record("stage-start", "fetch")
            runs.name(RUN)
            runs.record("stage-end", "complete")
        with runs.logging_run(RUN):
            runs.record("complete", None, {})
    finally:
        storage.reset_store(token)
    assert [e.kind for e in runs.Runs(tmp_path).log(RUN)] == ["stage-start", "stage-end", "complete"]


def test_an_event_with_no_log_open_and_no_printer_is_dropped():
    runs.record("note", "nobody reads this")


def test_a_run_with_no_log_and_a_level_outside_zero_to_two_refuse_by_name(tmp_path):
    with pytest.raises(DeclarationError) as missing:
        runs.Runs(tmp_path).log(RUN)
    assert missing.value.error_code == "RUN_LOG_MISSING"
    with pytest.raises(DeclarationError) as bad:
        runs.Runs(tmp_path).log(RUN, level=3)
    assert bad.value.error_code == "RUN_LOG_LEVEL"


def test_a_cancelled_and_a_failed_stage_are_events_of_the_log(tmp_path):
    async def body():
        with runs.logging_run(RUN):
            with pytest.raises(ValueError):
                async with substep(None, "solve"):
                    raise ValueError("boom")
            with pytest.raises(asyncio.CancelledError):
                async with substep(None, "post"):
                    raise asyncio.CancelledError

    token = storage.bind_store(storage.FileStore(tmp_path))
    try:
        asyncio.run(body())
    finally:
        storage.reset_store(token)
    events = runs.Runs(tmp_path).log(RUN)
    assert [(e.kind, e.args) for e in events] == [
        ("stage-start", ["solve"]), ("stage-end", ["failed", None, "boom"]),
        ("stage-start", ["post"]), ("stage-end", ["cancelled"])]


def test_the_event_the_child_sends_is_the_line_the_log_holds(tmp_path):
    from multiprocessing import Pipe

    from trid3nt.workspace.script_run import ReviewedRun

    near, far = Pipe()
    child = ReviewedRun(near, {})
    token = storage.bind_store(storage.FileStore(tmp_path))
    try:
        with runs.logging_run(RUN):
            child.event("stage-start", "mesh")
    finally:
        storage.reset_store(token)
    sent = RunEvent.model_validate(far.recv())
    assert sent == runs.Runs(tmp_path).log(RUN)[0]
