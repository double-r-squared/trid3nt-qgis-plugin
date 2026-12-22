"""The SWMM engine file and its worker's manifest contract.

The registry rows (local-solver spec, engine paths), the exit verdict off the worker's metrics, the
launch line, and the entrypoint's strict gate and success convention - every one offline; the image and
a real runswmm solve are the live gate, not this file."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

from trid3nt.solver.code_provenance import engine_paths, resolve_engine
from trid3nt.solver.solver import LOCAL_SOLVER_SPEC_REGISTRY
from trid3nt.engines.swmm.engine import (
    DEFAULT_SWMM_IMAGE,
    SWMM_SOLVER_NAME,
    _build_argv,
    classify_exit,
)

_WORKER = Path(__file__).resolve().parents[2] / "workers" / "swmm" / "entrypoint.py"

_CLOSED = "\n... EPA SWMM 5.2 (Build 5.2.4)\n\n\n... EPA SWMM completed in 0.00 seconds.{}\n"
_REPORT = (
    "  Runoff Quantity Continuity     acre-feet        inches\n"
    "  Continuity Error (%) .....        -0.011\n\n"
    "  Flow Routing Continuity        acre-feet      10^6 gal\n"
    "  Continuity Error (%) .....        -0.044\n")


def _entrypoint():
    spec = importlib.util.spec_from_file_location("swmm_worker_entrypoint", _WORKER)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_engine_holds_its_registry_rows():
    assert SWMM_SOLVER_NAME in LOCAL_SOLVER_SPEC_REGISTRY
    assert resolve_engine("swmm") == "swmm"
    assert engine_paths("swmm") == ("workers/swmm/", "trid3nt/engines/swmm/", "trid3nt/templates/swmm/")


def test_the_spec_is_local_docker_with_network_none():
    spec = LOCAL_SOLVER_SPEC_REGISTRY[SWMM_SOLVER_NAME]()
    assert (spec.solver, spec.network, spec.args_key) == ("swmm", "none", "swmm_args")
    assert spec.classify_exit is classify_exit
    assert spec.log_name == "swmm.rpt"


def test_the_launch_line_mounts_the_rundir_and_appends_args(tmp_path, monkeypatch):
    monkeypatch.delenv("TRID3NT_SWMM_IMAGE", raising=False)
    assert _build_argv("run1", tmp_path, []) == [
        "docker", "run", "--rm", "--name", "run1", "-v", f"{tmp_path}:/data", "-w", "/data", DEFAULT_SWMM_IMAGE]
    monkeypatch.setenv("TRID3NT_SWMM_IMAGE", "swmm:test")
    assert _build_argv("run1", tmp_path, ["--x"])[-2:] == ["swmm:test", "--x"]


def test_a_clean_exit_with_a_completed_analysis_is_ok(tmp_path):
    (tmp_path / "swmm_metrics.json").write_text(json.dumps({"module": "swmm", "correct_end": True}))
    status, code, error, extra = classify_exit(tmp_path, 0)
    assert (status, code, error) == ("ok", 0, None) and extra["module"] == "swmm"


def test_a_clean_exit_that_never_completed_is_an_error(tmp_path):
    (tmp_path / "swmm_metrics.json").write_text(json.dumps(
        {"module": "swmm", "correct_end": False, "error": "no closing sentence"}))
    assert classify_exit(tmp_path, 0)[:3] == ("error", 2, "no closing sentence")
    assert classify_exit(tmp_path / "absent", 0)[0] == "error"


def test_a_nonzero_exit_is_an_error_naming_the_workers_words(tmp_path):
    (tmp_path / "swmm_metrics.json").write_text(json.dumps({"error": "runswmm exited with code 1"}))
    assert classify_exit(tmp_path, 1) == ("error", 1, "runswmm exited with code 1",
                                          {"error": "runswmm exited with code 1"})


def test_the_worker_refuses_a_case_field_it_does_not_read():
    entry = _entrypoint()
    with pytest.raises(entry.UnknownManifestFieldError) as refusal:
        entry._strict_section("case", {"module": "swmm", "bogus_key": 1}, entry._CASE_FIELDS)
    assert refusal.value.error_code == "SWMM_MANIFEST_UNKNOWN_FIELD"


def _case(steering="run.inp"):
    return {"module": "swmm", "steering": steering, "results": ["swmm.rpt", "swmm.out"],
            "server_facts": {"name": "t"}}


def _worker_run(entry, monkeypatch, tmp_path, *, code=0, report=_REPORT, out=b"\x01\x02", said=""):
    (tmp_path / "run.inp").write_text("[END]\n")

    def fake(data_dir, steering):
        (data_dir / "swmm.rpt").write_text(report)
        if out is not None:
            (data_dir / "swmm.out").write_bytes(out)
        return code, _CLOSED.format(said)

    monkeypatch.setattr(entry, "_run_swmm", fake)
    return entry._solve_case(tmp_path, _case(), "r1")


def test_the_worker_reports_success_only_with_a_clean_verdict_and_output(monkeypatch, tmp_path):
    metrics = _worker_run(_entrypoint(), monkeypatch, tmp_path)
    assert metrics["correct_end"] is True and metrics["engine_version"] == "5.2.4"
    assert metrics["verdict"] == "clean" and metrics["output_bytes"] == 2


def test_the_worker_states_the_continuity_errors_as_printed(monkeypatch, tmp_path):
    metrics = _worker_run(_entrypoint(), monkeypatch, tmp_path)
    assert metrics["continuity"] == [
        {"table": "Runoff Quantity Continuity", "error_percent": "-0.011"},
        {"table": "Flow Routing Continuity", "error_percent": "-0.044"}]


def test_a_warning_verdict_still_completes_and_the_warnings_are_counted(monkeypatch, tmp_path):
    report = "  WARNING 04: minimum elevation drop used for Conduit C1\n" + _REPORT
    metrics = _worker_run(_entrypoint(), monkeypatch, tmp_path, report=report, said=" There are warnings.")
    assert metrics["correct_end"] is True and metrics["verdict"] == "warnings" and metrics["warning_count"] == 1


@pytest.mark.parametrize(("kwargs", "code"), [
    ({"code": 1}, "SWMM_SOLVE_FAILED"),
    ({"report": "  ERROR 211: invalid number\n", "said": " There are errors."}, "SWMM_INPUT_OR_RUN_ERROR"),
    ({"out": b""}, "SWMM_OUTPUT_EMPTY"),
    ({"out": None}, "SWMM_OUTPUT_EMPTY"),
])
def test_the_worker_refuses_a_run_that_lacks_any_of_the_proofs(monkeypatch, tmp_path, kwargs, code):
    metrics = _worker_run(_entrypoint(), monkeypatch, tmp_path, **kwargs)
    assert metrics["correct_end"] is False and metrics["error_code"] == code


def test_a_run_that_never_printed_its_closing_sentence_is_no_completion(monkeypatch, tmp_path):
    entry = _entrypoint()
    (tmp_path / "run.inp").write_text("[END]\n")
    monkeypatch.setattr(entry, "_run_swmm", lambda data_dir, steering: (0, "... EPA SWMM 5.2 (Build 5.2.4)\n"))
    metrics = entry._solve_case(tmp_path, _case(), "r1")
    assert metrics["correct_end"] is False and metrics["error_code"] == "SWMM_NO_COMPLETION"


def test_the_worker_refuses_a_steering_that_is_not_a_staged_inp(tmp_path):
    entry = _entrypoint()
    with pytest.raises(entry.CaseError) as refusal:
        entry._solve_case(tmp_path, _case("../run.inp"), None)
    assert refusal.value.error_code == "SWMM_CASE_STEERING_UNREAD"
    with pytest.raises(entry.CaseError) as refusal:
        entry._solve_case(tmp_path, _case(), None)
    assert refusal.value.error_code == "SWMM_CASE_NETWORK_MISSING"
