"""State retention: RETENTION says how many continuation states a case keeps; products are never touched."""

from __future__ import annotations

import json

import pytest

from trid3nt.errors import DeclarationError
from trid3nt.runtime.journal import append_record
from trid3nt.settings.reader import bind_run, reset_run
from trid3nt.store import objects as storage
from trid3nt.workspace.runs import Runs


def _segment(root, run_id, *, model="m"):
    folder = root / "runs" / run_id
    folder.mkdir(parents=True)
    (folder / "restart_domain.slf").write_bytes(b"state")
    (folder / "result.nc").write_bytes(b"product")
    return {"run_id": run_id, "engine": "telemac", "model": model, "stop": {"reason": "end"},
            "state": {"uri": f"s3://runs/{run_id}/restart_domain.slf", "at_time": 10.0}}


def _write(tmp_path, mode, count=2):
    token = storage.bind_store(storage.FileStore(tmp_path))
    held = bind_run({"RETENTION": mode})
    try:
        for index in range(count):
            append_record(_segment(tmp_path, f"run{index}"))
    finally:
        reset_run(held)
        storage.reset_store(token)


def _lines(tmp_path):
    return [json.loads(line) for line in (tmp_path / "runs" / "run_journal.jsonl").read_text().splitlines()]


def _state_files(tmp_path):
    return sorted(path.parent.name for path in (tmp_path / "runs").glob("*/restart_domain.slf"))


def test_mode_two_keeps_every_state(tmp_path):
    _write(tmp_path, 2)
    assert _state_files(tmp_path) == ["run0", "run1"]
    assert Runs(tmp_path)[0].state().run_id == "run0"


def test_mode_one_keeps_the_newest_state_of_a_model(tmp_path):
    _write(tmp_path, 1)
    assert _state_files(tmp_path) == ["run1"]
    assert Runs(tmp_path)[1].state().run_id == "run1"
    with pytest.raises(DeclarationError) as gone:
        Runs(tmp_path)[0].state()
    assert gone.value.error_code == "RUN_STATE_GONE"


def test_mode_zero_keeps_no_state_and_drops_it_from_the_record(tmp_path):
    _write(tmp_path, 0)
    assert _state_files(tmp_path) == []
    assert all("state" not in record for record in _lines(tmp_path))


def test_products_are_never_touched(tmp_path):
    _write(tmp_path, 0)
    assert sorted(path.parent.name for path in (tmp_path / "runs").glob("*/result.nc")) == ["run0", "run1"]
