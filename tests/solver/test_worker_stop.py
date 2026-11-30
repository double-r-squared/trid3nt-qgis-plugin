"""Each worker entrypoint turns the container's stop into its engine's own and records the stop in its metrics."""

from __future__ import annotations

import importlib.util
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

_WORKERS = Path(__file__).resolve().parents[2] / "workers"

#: A child that says it is up, then ends itself on the signal or file its engine is asked with.
_ON_SIGTERM = ("import signal, sys, time\n"
               "signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))\n"
               "print('up', flush=True)\n"
               "time.sleep(60)\n")
_ON_FILE = ("import os, sys, time\n"
            "print('up', flush=True)\n"
            "while not os.path.exists('{name}'):\n"
            "    time.sleep(0.05)\n"
            "sys.exit(0)\n")


def _load(engine: str):
    spec = importlib.util.spec_from_file_location(f"{engine}_worker_stop", _WORKERS / engine / "entrypoint.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _stop_after_up(module, started: threading.Event | None = None, delay: float = 0.6) -> threading.Thread:
    """Deliver the container's stop to the handler once the child has had time to start."""
    thread = threading.Thread(target=lambda: (time.sleep(delay), module._on_stop(signal.SIGTERM, None)))
    thread.start()
    return thread


def _child_running(monkeypatch, module, script: str) -> None:
    """Every engine process the worker starts is this script instead."""
    real = subprocess.Popen
    monkeypatch.setattr(module.subprocess, "Popen",
                        lambda argv, **kw: real([sys.executable, "-c", script, *argv[1:2]], **kw))


@pytest.mark.parametrize("engine, runner, action", [
    ("modflow", lambda m, d: m._run_mf6(d, "solve"), "SIGTERM"),
    ("swmm", lambda m, d: m._run_swmm(d, "m.inp")[0], "SIGTERM"),
    ("epanet", lambda m, d: m._run_epanet(d, "m.inp")[0], "SIGTERM"),
])
def test_an_engine_with_no_stop_of_its_own_is_sent_sigterm_and_waited_for(engine, runner, action, tmp_path, monkeypatch):
    module = _load(engine)
    _child_running(monkeypatch, module, _ON_SIGTERM)
    thread = _stop_after_up(module)
    started = time.monotonic()
    assert runner(module, tmp_path) == 0
    thread.join()
    assert module._STOP["action"] == action and time.monotonic() - started < 10


def test_geoclaw_is_stopped_by_the_stop_file_in_its_run_directory_and_the_file_is_removed_after(tmp_path, monkeypatch):
    module = _load("geoclaw")
    real = subprocess.Popen
    monkeypatch.setattr(module.subprocess, "Popen", lambda argv, **kw: real(
        [sys.executable, "-c", _ON_FILE.format(name="STOP")], **kw))
    thread = _stop_after_up(module)
    code, said = module._run_engine(tmp_path, ["xgeoclaw"])
    thread.join()
    assert (code, said.strip(), module._STOP["action"]) == (0, "up", "STOP file")
    assert not (tmp_path / "STOP").exists()


def test_telemac_ends_the_stepped_arm_by_a_stop_file_in_its_run_directory_and_removes_it_after(tmp_path, monkeypatch):
    module = _load("telemac")
    real = subprocess.Popen
    monkeypatch.setattr(module.subprocess, "Popen", lambda argv, **kw: real(
        [sys.executable, "-c", _ON_FILE.format(name=module.STOP_FILENAME)], **kw))
    thread = _stop_after_up(module)
    assert module._run_child(tmp_path, [sys.executable, "--solve"]) == 0
    thread.join()
    assert module._STOP["action"] == "stop file" and not (tmp_path / module.STOP_FILENAME).exists()


def test_the_stepped_arm_stops_between_two_steps_and_still_closes_its_results(tmp_path, monkeypatch):
    module = _load("telemac")
    monkeypatch.chdir(tmp_path)
    calls: list[str] = []

    class Study:
        def __init__(self, steering, user_fortran=None):
            pass

        def get(self, name):
            return 5 if name == "MODEL.NTIMESTEPS" else "FE"

        def set_case(self): calls.append("set_case")

        def init_state_default(self): calls.append("init")

        def run_one_time_step(self):
            calls.append("step")
            if calls.count("step") == 2:
                (tmp_path / module.STOP_FILENAME).touch()

        def finalize(self): calls.append("finalize")

    monkeypatch.setattr(module.importlib, "import_module", lambda path: type("M", (), {"Telemac2d": Study}))
    assert module._solve_in_process("telemac2d", "t2d.cas", None) == 0
    assert calls == ["set_case", "init", "step", "step", "finalize"]


def test_telemac_signals_the_compiled_engine_under_a_launcher_never_the_launcher_script():
    module = _load("telemac")
    launcher = subprocess.Popen([sys.executable, "-c",
                                 "import subprocess, time; subprocess.Popen(['sleep', '30']); time.sleep(30)"])
    try:
        found = []
        for _ in range(100):
            found = module._engine_pids(launcher.pid, False)
            if found:
                break
            time.sleep(0.05)
        assert launcher.pid not in found and len(found) == 1
        assert Path(f"/proc/{found[0]}/comm").read_text().strip() == "sleep"
        assert module._engine_pids(launcher.pid, True) == [launcher.pid]
    finally:
        launcher.kill()
        subprocess.run(["pkill", "-P", str(launcher.pid), "sleep"], check=False)


def test_pestpp_writes_the_stop_file_the_manager_polls_and_removes_it_after(tmp_path, monkeypatch):
    module = _load("pestpp")
    data, work = tmp_path / "data", tmp_path / "work"
    data.mkdir()
    work.mkdir()
    (data / "pestpp.pst").write_text("pcf\n")
    _child_running(monkeypatch, module, _ON_FILE.format(name="pest.stp"))
    thread = _stop_after_up(module)
    metrics = module._solve_case(data, work, {"module": "glm", "steering": "pestpp.pst"})
    thread.join()
    assert module._STOP["action"] == "pest.stp" and metrics["error_code"] == "PESTPP_INCOMPLETE"
    assert not (data / "pest.stp").exists()


def test_a_stop_that_arrives_before_the_engine_starts_is_asked_the_moment_it_does(tmp_path, monkeypatch):
    module = _load("modflow")
    module._on_stop(signal.SIGTERM, None)
    assert module._STOP["action"] is None
    _child_running(monkeypatch, module, _ON_SIGTERM)
    module._run_mf6(tmp_path, "solve")
    assert module._STOP["action"] == "SIGTERM"


def test_pelicun_ends_its_in_process_assessment_on_the_stop_and_records_it(tmp_path, monkeypatch):
    module = _load("pelicun")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(module, "_json_object", lambda *_: (_ for _ in ()).throw(module.Stopped()))
    assert module.main() == 1
    import json

    metrics = json.loads((tmp_path / "pelicun_metrics.json").read_text())
    assert (metrics["error_code"], metrics["stopped"]) == ("PELICUN_STOPPED", "SIGTERM")
