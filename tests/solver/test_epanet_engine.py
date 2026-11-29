"""The EPANET engine file and its worker's manifest contract.

The registry rows (local-solver spec, engine paths), the exit verdict off the worker's metrics, the
launch line, and the entrypoint's strict gate and success convention - every one offline; the image and
a real runepanet solve are the live gate, not this file."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

from trid3nt.engines.epanet.engine import (
    DEFAULT_EPANET_IMAGE,
    EPANET_SOLVER_NAME,
    _build_argv,
    classify_exit,
)
from trid3nt.solver.code_provenance import engine_paths, resolve_engine
from trid3nt.solver.solver import LOCAL_SOLVER_SPEC_REGISTRY

_WORKER = Path(__file__).resolve().parents[2] / "workers" / "epanet" / "entrypoint.py"


def _entrypoint():
    spec = importlib.util.spec_from_file_location("epanet_worker_entrypoint", _WORKER)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_engine_holds_its_registry_rows():
    assert EPANET_SOLVER_NAME in LOCAL_SOLVER_SPEC_REGISTRY
    assert resolve_engine("epanet") == "epanet"
    assert engine_paths("epanet") == ("workers/epanet/", "trid3nt/engines/epanet/", "trid3nt/templates/epanet/")


def test_the_spec_is_local_docker_with_network_none():
    spec = LOCAL_SOLVER_SPEC_REGISTRY[EPANET_SOLVER_NAME]()
    assert (spec.solver, spec.network, spec.args_key) == ("epanet", "none", "epanet_args")
    assert spec.classify_exit is classify_exit
    assert spec.log_name == "epanet.rpt"


def test_the_launch_line_mounts_the_rundir_and_appends_args(tmp_path, monkeypatch):
    monkeypatch.delenv("TRID3NT_EPANET_IMAGE", raising=False)
    assert _build_argv("run1", tmp_path, []) == [
        "docker", "run", "--rm", "--name", "run1", "-v", f"{tmp_path}:/data", "-w", "/data", DEFAULT_EPANET_IMAGE]
    monkeypatch.setenv("TRID3NT_EPANET_IMAGE", "epanet:test")
    assert _build_argv("run1", tmp_path, ["--x"])[-2:] == ["epanet:test", "--x"]


def test_a_clean_exit_with_a_completed_analysis_is_ok(tmp_path):
    (tmp_path / "epanet_metrics.json").write_text(json.dumps({"module": "epanet", "correct_end": True}))
    status, code, error, extra = classify_exit(tmp_path, 0)
    assert (status, code, error) == ("ok", 0, None) and extra["module"] == "epanet"


def test_a_clean_exit_that_never_completed_is_an_error(tmp_path):
    (tmp_path / "epanet_metrics.json").write_text(json.dumps(
        {"module": "epanet", "correct_end": False, "error": "report never closed"}))
    assert classify_exit(tmp_path, 0)[:3] == ("error", 2, "report never closed")
    assert classify_exit(tmp_path / "absent", 0)[0] == "error"


def test_a_nonzero_exit_is_an_error_naming_the_workers_words(tmp_path):
    (tmp_path / "epanet_metrics.json").write_text(json.dumps({"error": "runepanet exited with code 100"}))
    assert classify_exit(tmp_path, 1) == ("error", 1, "runepanet exited with code 100",
                                          {"error": "runepanet exited with code 100"})


def test_the_worker_refuses_a_case_field_it_does_not_read():
    entry = _entrypoint()
    with pytest.raises(entry.UnknownManifestFieldError) as refusal:
        entry._strict_section("case", {"module": "epanet", "bogus_key": 1}, entry._CASE_FIELDS)
    assert refusal.value.error_code == "EPANET_MANIFEST_UNKNOWN_FIELD"


def _case(steering="run.inp"):
    return {"module": "epanet", "steering": steering, "results": ["epanet.rpt", "epanet.out"],
            "server_facts": {"name": "t"}}


def _worker_run(entry, monkeypatch, tmp_path, *, code=0, report="  Analysis ended Sat\n", out=b"\x01\x02"):
    (tmp_path / "run.inp").write_text("[END]\n")

    def fake(data_dir, steering):
        (data_dir / "epanet.rpt").write_text(report)
        if out is not None:
            (data_dir / "epanet.out").write_bytes(out)
        return code, "... Running EPANET Version 2.2.0\n"

    monkeypatch.setattr(entry, "_run_epanet", fake)
    return entry._solve_case(tmp_path, _case(), "r1")


def test_the_worker_reports_success_only_with_exit_marker_and_output(monkeypatch, tmp_path):
    metrics = _worker_run(_entrypoint(), monkeypatch, tmp_path)
    assert metrics["correct_end"] is True and metrics["engine_version"] == "2.2.0"
    assert metrics["output_bytes"] == 2 and metrics["warning_count"] == 0


def test_the_worker_counts_the_reports_warnings(monkeypatch, tmp_path):
    report = "  WARNING: Negative pressures at 0:00:00 hrs.\n  WARNING: Negative pressures at 1:00:00 hrs.\n  Analysis ended x\n"
    assert _worker_run(_entrypoint(), monkeypatch, tmp_path, report=report)["warning_count"] == 2


@pytest.mark.parametrize(("kwargs", "code"), [
    ({"code": 100, "report": "  Error 224"}, "EPANET_SOLVE_FAILED"),
    ({"report": "  Page 1\n"}, "EPANET_NO_COMPLETION"),
    ({"out": b""}, "EPANET_OUTPUT_EMPTY"),
    ({"out": None}, "EPANET_OUTPUT_EMPTY"),
])
def test_the_worker_refuses_a_run_that_lacks_any_of_the_three_proofs(monkeypatch, tmp_path, kwargs, code):
    metrics = _worker_run(_entrypoint(), monkeypatch, tmp_path, **kwargs)
    assert metrics["correct_end"] is False and metrics["error_code"] == code


def test_the_worker_refuses_a_steering_that_is_not_a_staged_inp(tmp_path):
    entry = _entrypoint()
    with pytest.raises(entry.CaseError) as refusal:
        entry._solve_case(tmp_path, _case("../run.inp"), None)
    assert refusal.value.error_code == "EPANET_CASE_STEERING_UNREAD"
    with pytest.raises(entry.CaseError) as refusal:
        entry._solve_case(tmp_path, _case(), None)
    assert refusal.value.error_code == "EPANET_CASE_NETWORK_MISSING"
