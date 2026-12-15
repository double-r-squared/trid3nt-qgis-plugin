"""The OpenQuake engine file and its worker's manifest contract.

The registry rows (local-solver spec, engine paths), the exit verdict off the worker's metrics, the launch line, and
the entrypoint's strict gate and success convention - every one offline; the image and a real ``oq run`` are the live
gate (the worker image's own build-time smoke and the canaries), not this file."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

from trid3nt.engines.openquake.engine import (
    DEFAULT_OPENQUAKE_IMAGE,
    OPENQUAKE_SOLVER_NAME,
    _build_argv,
    classify_exit,
)
from trid3nt.solver.code_provenance import engine_paths, resolve_engine
from trid3nt.solver.solver import LOCAL_SOLVER_SPEC_REGISTRY

_WORKER = Path(__file__).resolve().parents[2] / "workers" / "openquake" / "entrypoint.py"


def _entrypoint():
    spec = importlib.util.spec_from_file_location("openquake_worker_entrypoint", _WORKER)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_engine_holds_its_registry_rows():
    assert OPENQUAKE_SOLVER_NAME in LOCAL_SOLVER_SPEC_REGISTRY
    assert resolve_engine("openquake") == "openquake"
    assert engine_paths("openquake") == ("workers/openquake/", "trid3nt/engines/openquake/", "trid3nt/templates/openquake/")


def test_the_spec_is_local_docker_with_network_none():
    spec = LOCAL_SOLVER_SPEC_REGISTRY[OPENQUAKE_SOLVER_NAME]()
    assert (spec.solver, spec.network, spec.args_key) == ("openquake", "none", "openquake_args")
    assert spec.classify_exit is classify_exit


def test_the_launch_line_mounts_the_rundir_and_appends_args(tmp_path, monkeypatch):
    monkeypatch.delenv("TRID3NT_OPENQUAKE_IMAGE", raising=False)
    assert _build_argv("run1", tmp_path, []) == [
        "docker", "run", "--rm", "--name", "run1", "-v", f"{tmp_path}:/data", "-w", "/data", DEFAULT_OPENQUAKE_IMAGE]
    monkeypatch.setenv("TRID3NT_OPENQUAKE_IMAGE", "openquake:test")
    assert _build_argv("run1", tmp_path, ["--x"])[-2:] == ["openquake:test", "--x"]


def _metrics(tmp_path, **fields):
    (tmp_path / "openquake_metrics.json").write_text(json.dumps(fields))


def test_a_clean_exit_that_reached_a_correct_end_is_ok(tmp_path):
    _metrics(tmp_path, correct_end=True, engine_version="3.23.5")
    status, code, error, extra = classify_exit(tmp_path, 0)
    assert (status, code, error) == ("ok", 0, None) and extra["engine_version"] == "3.23.5"


def test_a_clean_exit_that_never_reached_a_correct_end_is_an_error(tmp_path):
    _metrics(tmp_path, correct_end=False, error="oq run exited cleanly but wrote no non-empty file")
    assert classify_exit(tmp_path, 0)[:3] == ("error", 2, "oq run exited cleanly but wrote no non-empty file")
    assert classify_exit(tmp_path / "absent", 0)[:2] == ("error", 2)


def test_a_nonzero_exit_is_an_error_naming_the_workers_words(tmp_path):
    _metrics(tmp_path, error="oq run exited with code 1: ValueError: Unknown GSIM: NoSuchGmpe")
    status, code, error, _ = classify_exit(tmp_path, 1)
    assert (status, code) == ("error", 1) and "Unknown GSIM" in error


def test_the_worker_refuses_a_case_field_it_does_not_read():
    entry = _entrypoint()
    with pytest.raises(entry.UnknownManifestFieldError, match="bogus"):
        entry._strict_section("case", {"module": "openquake", "bogus": 1}, entry._CASE_FIELDS)


def _worker_run(entry, monkeypatch, tmp_path, *, code=0, written=("avg_gmf_1.csv",), results=("avg_gmf_*.csv",), output="done\n"):
    (tmp_path / "job.ini").write_text("[job]\n")
    for name in written:
        (tmp_path / name).write_text("lon,lat\n0,0\n")
    monkeypatch.setattr(entry, "_run_oq", lambda data_dir, steering: (code, output))
    monkeypatch.setattr(entry, "_engine_version", lambda: "3.23.5")
    return entry._solve_case(tmp_path, {"module": "openquake", "steering": "job.ini", "results": list(results),
                                        "server_facts": {"name": "case"}}, "run1")


def test_the_worker_reports_success_only_with_a_clean_exit_and_every_result(monkeypatch, tmp_path):
    metrics = _worker_run(_entrypoint(), monkeypatch, tmp_path)
    assert metrics["correct_end"] is True and metrics["name"] == "case" and metrics["engine_version"] == "3.23.5"


@pytest.mark.parametrize(("kwargs", "code"), [
    ({"code": 1, "output": "Traceback\nValueError: no\n"}, "OPENQUAKE_SOLVE_FAILED"),
    ({"written": ()}, "OPENQUAKE_RESULTS_MISSING"),
])
def test_the_worker_refuses_a_run_that_lacks_either_proof(monkeypatch, tmp_path, kwargs, code):
    metrics = _worker_run(_entrypoint(), monkeypatch, tmp_path, **kwargs)
    assert metrics["correct_end"] is False and metrics["error_code"] == code
    if code == "OPENQUAKE_SOLVE_FAILED":
        assert metrics["error"].endswith("ValueError: no")


def test_an_empty_export_is_not_a_result(monkeypatch, tmp_path):
    entry = _entrypoint()
    monkeypatch.setattr(entry, "_run_oq", lambda data_dir, steering: (0, ""))
    monkeypatch.setattr(entry, "_engine_version", lambda: None)
    (tmp_path / "job.ini").write_text("[job]\n")
    (tmp_path / "avg_gmf_1.csv").write_text("")
    metrics = entry._solve_case(tmp_path, {"module": "openquake", "steering": "job.ini", "results": ["avg_gmf_*.csv"]}, None)
    assert metrics["error_code"] == "OPENQUAKE_RESULTS_MISSING"


def test_the_worker_refuses_a_steering_that_is_not_a_staged_job(tmp_path):
    entry = _entrypoint()
    with pytest.raises(entry.CaseError) as refusal:
        entry._solve_case(tmp_path, {"module": "openquake", "steering": "../job.ini"}, None)
    assert refusal.value.error_code == "OPENQUAKE_CASE_STEERING_UNREAD"
    with pytest.raises(entry.CaseError) as missing:
        entry._solve_case(tmp_path, {"module": "openquake", "steering": "job.ini"}, None)
    assert missing.value.error_code == "OPENQUAKE_CASE_JOB_MISSING"
    with pytest.raises(entry.CaseError) as wrong:
        entry._solve_case(tmp_path, {"module": "telemac2d", "steering": "job.ini"}, None)
    assert wrong.value.error_code == "OPENQUAKE_CASE_MODULE_UNKNOWN"
