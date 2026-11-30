"""The TELEMAC worker: one manifest in, one solved run directory out.

The launcher bind-mounts the run directory at ``/data`` with ``manifest.json``
and every input staged beside it; this reads the manifest, runs ONE dispatch and
writes the module's metrics back. No network, no object-store I/O, no authoring.
"""

from __future__ import annotations

import argparse
import importlib
import json
import logging
import os
import re
import signal
import subprocess
import sys
import time
from pathlib import Path
from threading import Event, Thread
from typing import Any, Callable, Collection, Sequence

LOG = logging.getLogger("trid3nt.worker.telemac")
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s - %(message)s",
)

#: Where the launcher bind-mounts the run directory (``docker run -w /data``).
DEFAULT_DATA_DIR = "/data"

#: The run summary the server's exit classifier reads out of the run directory.
METRICS_FILENAME = "telemac_metrics.json"
_MASCARET_METRICS = "mascaret_metrics.json"
_MASCARET_COMPLETE = "FIN CORRECTE DU CALCUL"
_MASCARET_READ_ERROR = re.compile(r"Error opening file\s+([\w.-]+)\s+for reading")

#: The file the worker leaves in the run directory to end the stepped solve between two steps.
STOP_FILENAME = "trid3nt.stop"

#: The solver listing, teed off the child's stdout. Diagnostics parse it.
LISTING_FILENAME = "full_listing.log"

#: How much of the listing rides into the metrics when a run fails - enough for
#: the Fortran error block, not so much that the summary becomes the listing.
_LISTING_TAIL_CHARS = 4000

#: Bump on a manifest-contract change. The stamp is named in the strict-gate
#: refusal, so a stale image surfaces as a drifted version rather than as a knob
#: that silently did nothing.
_PARSER_VERSION = "telemac-case-5"

#: The telapy class per engine a case may name, imported in the CHILD only:
#: telapy exists inside this image and nowhere else.
_MODULES: dict[str, tuple[str, str]] = {
    "telemac2d": ("telapy.api.t2d", "Telemac2d"),
    "telemac3d": ("telapy.api.t3d", "Telemac3d"),
    "tomawac": ("telapy.api.wac", "Tomawac"),
    "artemis": ("telapy.api.art", "Artemis"),
}

#: The keys a ``case`` section carries.
_CASE_FIELDS = frozenset((
    "module", "steering", "user_fortran", "results", "server_facts",
    "coupling", "continue_from", "cores"))

#: The couplings telapy's API arm cannot drive, so their cases go through the
#: engine's OWN CLI launcher instead - the same runner seam, the same manifest,
#: the same success convention, one process deeper. WAQTEL: telapy never
#: allocates its arrays, so a coupled case reaches iteration 0 and stops inside
#: BIEF with OS OBJECT TYPE NOT IMPLEMENTED. GAIA: the time loop runs to the end
#: and the FINALIZE fails, closing a boundary file the API arm never opened
#: (HERMES_FILE_NOT_OPENED_ERR), so the results never land. KHIONE: telapy ships
#: no API class for it at all, so the arm has nothing to allocate its steering
#: file against. TOMAWAC: telapy's t2d arm declares the coupled code but never
#: calls LECDON_TOMAWAC or POINT_TOMAWAC - only the module's own homere does -
#: so a coupled case would reach the wave step with nothing allocated. A SCOPED
#: DEVIATION that dies the day telapy drives them; every other class stays on
#: the API arm.
#: The per-step point is not available behind it.
_LAUNCHER_COUPLINGS = frozenset(("waqtel", "gaia", "khione", "tomawac"))


class UnknownManifestFieldError(ValueError):
    """A manifest section carries a key this parser does not read."""

    error_code = "TELEMAC_MANIFEST_UNKNOWN_FIELD"


class CaseError(RuntimeError):
    """The case names a run this worker cannot start."""

    def __init__(self, error_code: str, message: str) -> None:
        super().__init__(message)
        self.error_code = error_code


def _strict_section(section: str, body: Any, valid: Collection[str], *,
                    drop: tuple[str, ...] = ()) -> dict[str, Any]:
    """The manifest's only gate: every key is known, or the run refuses. A
    dropped key silently no-ops the knob the caller meant to set, and reads
    afterwards as a solve that ignored its input."""
    clean: dict[str, Any] = {}
    unknown: list[str] = []
    for key, value in dict(body or {}).items():
        if key in drop:
            continue
        if key in valid:
            clean[key] = value
        else:
            unknown.append(key)
    if unknown:
        raise UnknownManifestFieldError(
            f"manifest.json[{section!r}] carries unknown field(s) "
            f"{sorted(unknown)} that parser {_PARSER_VERSION} does not read. "
            f"Either the caller has a typo or this worker image is stale. "
            f"Known fields: {sorted(valid)}.")
    return clean


def _write_metrics(data_dir: Path, payload: dict[str, Any],
                   filename: str = METRICS_FILENAME) -> Path:
    path = data_dir / filename
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    LOG.info("telemac metrics -> %s", path)
    return path


def _listing_tail(data_dir: Path) -> dict[str, str]:
    """The end of the listing, which is where a Fortran STOP says why."""
    try:
        text = (data_dir / LISTING_FILENAME).read_text(
            encoding="utf-8", errors="replace")
    except OSError:
        return {}
    return {"listing_tail": text[-_LISTING_TAIL_CHARS:]} if text else {}


def _measure_ntimestep(data_dir: Path, result_slf: str) -> dict[str, Any]:
    """How many records the result the server named actually carries, MEASURED off
    the file this run wrote. Unmeasurable is the ABSENCE of the key, never a
    zero: no frames and unreadable are not the same finding."""
    # Never derived from the steering: a count computed from DURATION over the
    # graphic period is an assertion about a file nobody opened, and it is
    # exactly the assertion that stays right while the solve stops short.
    if not result_slf:
        return {}
    try:
        from data_manip.extraction.telemac_file import TelemacFile

        study = TelemacFile(str(data_dir / result_slf))
        try:
            return {"ntimestep": int(study.ntimestep)}
        finally:
            study.close()
    except Exception as exc:  # noqa: BLE001 -- an unreadable result is not a failed solve
        LOG.warning("ntimestep unmeasurable on %s: %s", result_slf, exc)
        return {}


def _on_step(study: Any, step: int, steps: int) -> None:
    """The ONE point a run can be observed or steered from, once per step. A
    no-op: it exists as STRUCTURE, so emitting frames, reporting progress or
    steering a boundary mid-solve attaches here rather than rewriting the runner."""


def _step_count(study: Any) -> int:
    """How many steps the study's own steering file says this run takes, read the
    way the engine reads it. A module with no time loop at all - an elliptic
    steady solve - reports NO step count, and one call IS its whole run."""
    # A finite-volume run advances its whole time loop inside one call, so it
    # counts as one step; a module whose steering names no equation keyword
    # counts its steps plainly.
    try:
        steps = int(study.get("MODEL.NTIMESTEPS"))
    except Exception:  # noqa: BLE001 -- no step keyword => a steady solve, one call
        return 1
    try:
        equation = str(study.get("MODEL.EQUATION"))
    except Exception:  # noqa: BLE001 -- no equation keyword => not finite volume
        return steps
    return 1 if ("VF" in equation or "FV" in equation) else steps


def _solve_in_process(module: str, steering: str,
                      user_fortran: str | None) -> int:
    """Drive ONE telapy study to the end of its time loop, in THIS process. The
    listing is Fortran unit 6, so it arrives on this process's stdout and the
    parent tees it to the listing file."""
    # The loop is the ENGINE'S OWN per-step call, driven one step at a time
    # rather than handed to the whole-run wrapper. The two are the same
    # computation - the wrapper is this loop - and stepping it here is what gives
    # the run a point between steps at all. Every class in _MODULES inherits the
    # step call from telapy's ApiModule; one that did not would keep the wrapper
    # and run with no per-step point.
    path, name = _MODULES[module]
    study = getattr(importlib.import_module(path), name)(
        steering, user_fortran=user_fortran)
    study.set_case()
    study.init_state_default()
    if hasattr(study, "run_one_time_step"):
        steps = _step_count(study)
        for step in range(1, steps + 1):
            if Path(STOP_FILENAME).exists():
                break
            study.run_one_time_step()
            _on_step(study, step, steps)
    else:
        study.run_all_time_steps()
    study.finalize()
    return 0


def _solve_argv(module: str, steering: str, user_fortran: Sequence[str],
                coupling: str, cores: int = 1) -> list[str]:
    """The command ONE case solves under: the telapy arm, or the module's own CLI
    launcher, which the image puts on PATH under the module's name and which
    reads the steering file for everything else, the user Fortran every deck of
    the run names included.

    A PARTITIONED solve takes the launcher arm whatever it couples: the telapy
    arm drives one process with no partitioner behind it, so a core count on it
    would be a number the steering file states and the run never gets."""
    if cores > 1:
        return [f"{module}.py", steering, "--ncsize", str(int(cores))]
    if coupling in _LAUNCHER_COUPLINGS:
        return [f"{module}.py", steering]
    argv = [sys.executable, os.path.abspath(__file__),
            "--solve", module, "--steering", steering]
    return argv + (["--user-fortran", str(user_fortran[0])]
                   if user_fortran else [])


def _engine_pids(root: int, is_engine: bool) -> list[int]:
    """The processes that run the solve under ``root``: ``root`` itself when it is the engine (the telapy arm), else every
    descendant that is not an interpreter or a shell - the launcher scripts, which a signal would end."""
    if is_engine:
        return [root]
    parents: dict[int, tuple[int, str]] = {}
    for entry in os.listdir("/proc"):
        if entry.isdigit():
            try:
                stat = Path("/proc", entry, "stat").read_text(encoding="utf-8")
            except OSError:
                continue
            head, _, tail = stat.rpartition(")")
            parents[int(entry)] = (int(tail.split()[1]), head.partition("(")[2])
    found, frontier = [], [root]
    while frontier:
        parent = frontier.pop()
        for pid, (ppid, name) in parents.items():
            if ppid == parent:
                frontier.append(pid)
                if not name.startswith(("python", "sh", "bash", "make")):
                    found.append(pid)
    return found


def _stop_telemac2d(root: int, finished: Event) -> None:
    # Before TRAPSIG runs, SIGUSR1 would kill a rank. Keep the request pending
    # while the launcher compiles or partitions, without blocking its listing.
    signal_mask = 1 << (signal.SIGUSR1 - 1)
    while not finished.wait(0.1):
        if not _STOP["wanted"]:
            continue
        for pid in _engine_pids(root, False):
            proc = Path("/proc", str(pid))
            try:
                if proc.joinpath("exe").readlink().name not in {"out_telemac2d", "out_user_fortran"}:
                    continue
                status = proc.joinpath("status").read_text(encoding="utf-8")
                caught = next(line.split()[1] for line in status.splitlines() if line.startswith("SigCgt:"))
                if int(caught, 16) & signal_mask:
                    os.kill(pid, signal.SIGUSR1)
                    _STOP["action"] = "SIGUSR1"
            except (FileNotFoundError, ProcessLookupError):
                continue
        # The time-step collective propagates even one rank's stop to all ranks.
        if _STOP["action"]:
            return


def _run_child(data_dir: Path, argv: list[str]) -> int:
    """Solve in a child process, teeing its listing; return the child's code. The
    solve runs until the child exits or the container is stopped from outside."""
    # A CHILD because a Fortran STOP kills the process it runs in, and the
    # metrics file is the only channel the server has for reading what went
    # wrong: the write has to outlive the solve.
    # The tee is two writes rather than a redirect because both readers are
    # real - the listing file is the run's evidence, and the container's own
    # stdout is where a watching human sees the time loop advance.
    with (data_dir / LISTING_FILENAME).open("w", encoding="utf-8") as listing:
        child = subprocess.Popen(argv, cwd=str(data_dir), text=True, bufsize=1,
                                 stdout=subprocess.PIPE,
                                 stderr=subprocess.STDOUT)

        def _ask() -> str:
            if "--solve" in argv:
                # The stepped telapy arm ends its time loop between two steps and closes its results; a signal reaches
                # no step check there.
                (data_dir / STOP_FILENAME).touch()
                return "stop file"
            for pid in _engine_pids(child.pid, False):
                try:
                    os.kill(pid, signal.SIGTERM)
                except ProcessLookupError:
                    continue
            return "SIGTERM"

        finished = Event()
        stop_thread = None
        if argv[0] == "telemac2d.py":
            stop_thread = Thread(target=_stop_telemac2d, args=(child.pid, finished))
            stop_thread.start()
        else:
            _arm(_ask)
        try:
            with child.stdout:
                for line in child.stdout:
                    listing.write(line)
                    sys.stdout.write(line)
                    sys.stdout.flush()
            return child.wait()
        finally:
            finished.set()
            if stop_thread is not None:
                stop_thread.join()
            _STOP["ask"] = None
            (data_dir / STOP_FILENAME).unlink(missing_ok=True)


def _case_basename(name: Any) -> bool:
    return (isinstance(name, str) and bool(name) and Path(name).name == name
            and name != ".." and not name.startswith("-") and "\x00" not in name)


def _solve_mascaret(data_dir: Path, body: dict[str, Any]) -> dict[str, Any]:
    case = _strict_section("case", body, {"module", "steering", "results", "server_facts"})
    steering = case.get("steering")
    if not _case_basename(steering) or not steering.endswith(".xcas"):
        raise CaseError("MASCARET_STEERING_INVALID", "case.steering must name a staged .xcas file.")
    if not (data_dir / steering).is_file():
        raise CaseError("MASCARET_STEERING_MISSING", "The .xcas named in case.steering is missing.")
    results = case.get("results")
    if not isinstance(results, list) or not results or not all(map(_case_basename, results)):
        raise CaseError("MASCARET_RESULTS_INVALID", "case.results must name at least one result file.")
    occupied = sum((data_dir / name).exists() or name in {LISTING_FILENAME, _MASCARET_METRICS}
                   for name in results)
    if occupied:
        raise CaseError("MASCARET_RESULTS_OCCUPIED", f"{occupied} result paths are already occupied or reserved.")

    launcher = Path(os.environ["HOMETEL"]) / "scripts" / "python3" / "mascaret.py"
    code = _run_child(data_dir, [sys.executable, str(launcher), steering])
    verdict = None
    unreadable_input = None
    with (data_dir / LISTING_FILENAME).open(encoding="utf-8", errors="replace") as listing:
        for line in listing:
            line = line.strip()
            if line == _MASCARET_COMPLETE:
                verdict = line
            elif match := _MASCARET_READ_ERROR.fullmatch(line):
                unreadable_input = match[1]
    missing = sum(not (data_dir / name).is_file() or (data_dir / name).stat().st_size == 0
                  for name in results)
    metrics = {"module": "mascaret", "verdict": verdict,
               "correct_end": code == 0 and verdict is not None and not missing and unreadable_input is None}
    if unreadable_input is not None:
        metrics.update(error_code="MASCARET_INPUT_UNREADABLE", input_file=unreadable_input,
                       error=f"MASCARET could not read input {unreadable_input}.")
    elif code:
        metrics.update(error_code="MASCARET_SOLVE_FAILED", error=f"MASCARET exited with code {code}.")
    elif verdict is None:
        metrics.update(error_code="MASCARET_END_MISSING", error="MASCARET did not report FIN CORRECTE DU CALCUL.")
    elif missing:
        metrics.update(error_code="MASCARET_RESULTS_MISSING", error=f"{missing} MASCARET results are missing or empty.")
    return metrics


def _is_mascaret(body: Any) -> bool:
    return isinstance(body, dict) and body.get("module") == "mascaret"


def _solve_case(data_dir: Path, body: Any, run_id: str | None) -> dict[str, Any]:
    """Run what the server authored, and check it produced what it promised:
    success is a clean child exit AND every declared result file on disk."""
    # ``server_facts`` is copied into the metrics VERBATIM - a fact re-derived in
    # the container is a second answer that can disagree with the first. What
    # the container adds is what only it can know: the frame count of the file
    # the solve just wrote.
    if _is_mascaret(body):
        return _solve_mascaret(data_dir, body)
    case = _strict_section("case", body, _CASE_FIELDS)
    module = str(case.get("module") or "")
    if module not in _MODULES:
        raise CaseError(
            "TELEMAC_CASE_MODULE_UNKNOWN",
            f"case.module {module!r} is not one of {sorted(_MODULES)}.")
    steering = str(case.get("steering") or "")
    if not (data_dir / steering).exists():
        raise CaseError(
            "TELEMAC_CASE_STEERING_MISSING",
            f"case.steering {steering!r} is not in the run directory; the file "
            "the run is supposed to be was never staged.")
    results = [str(r) for r in (case.get("results") or [])]
    if not results:
        raise CaseError(
            "TELEMAC_CASE_NO_RESULTS",
            "case.results is empty, so the success convention - a clean exit AND "
            "every declared result on disk - reduces to the exit code alone, "
            "which is the convention this worker retired. Declare what the run "
            "must produce.")
    coupling = str(case.get("coupling") or "").lower()
    cores = int(case.get("cores") or 1)
    previous = str(case.get("continue_from") or "")
    if previous:
        # A continuation is the ENGINE'S restart: the steering file names this
        # file and reads its last record as the initial state, so the only thing
        # to check here is that the file it names arrived.
        if coupling in _LAUNCHER_COUPLINGS:
            raise CaseError(
                "TELEMAC_CASE_NOT_CONTINUABLE",
                f"case.continue_from is set on a case coupled with {coupling!r}, "
                "which reads its OWN previous-computation file for its own "
                "state; this case stages the host's alone, so the coupling "
                "would cold-start inside a run reported as continued.")
        if not (data_dir / previous).exists():
            raise CaseError(
                "TELEMAC_CASE_PREVIOUS_MISSING",
                f"case.continue_from {previous!r} is not in the run directory; "
                "the steering file continues from a file that was never "
                "staged.")
    fortran = [str(named) for named in (case.get("user_fortran") or ())]
    if len(fortran) > 1 and cores < 2 and coupling not in _LAUNCHER_COUPLINGS:
        raise CaseError(
            "TELEMAC_CASE_TWO_USER_FORTRAN",
            f"case.user_fortran names {fortran}, and this case runs on the "
            "stepped telapy arm, which compiles ONE directory; the second would "
            "be dropped and the run would report code it never built.")
    argv = _solve_argv(module, steering, fortran, coupling, cores)
    LOG.info("telemac case module=%s steering=%s coupling=%s cores=%d "
             "continue_from=%s results=%s via %s", module, steering,
             coupling or "none", cores, previous or "none", results, argv[0])

    code = _run_child(data_dir, argv)
    missing = [r for r in results if not (data_dir / r).exists()]
    server_facts = dict(case.get("server_facts") or {})
    metrics: dict[str, Any] = {
        **server_facts,
        "module": module,
        "correct_end": code == 0 and not missing,
    }
    if code != 0:
        metrics["error_code"] = "TELEMAC_SOLVE_FAILED"
        metrics["error"] = f"{module} exited with code {code}"
    elif missing:
        metrics["error_code"] = "TELEMAC_RESULTS_MISSING"
        metrics["error"] = (f"{module} exited cleanly but did not write "
                            f"{missing}")
    return metrics


#: Manifest section -> what runs it. The section a manifest carries IS the
#: routing decision; a manifest that names none of them is a refusal.
_DISPATCH = {"case": _solve_case}


#: The container's stop. ``docker stop`` signals this PID 1, which is not the engine, so the handler asks the engine
#: the way it can be asked; ``action`` names what was asked and rides into the metrics.
_STOP: dict[str, Any] = {"wanted": False, "ask": None, "action": None}


def _ask_engine() -> None:
    if _STOP["ask"] is not None and _STOP["action"] is None:
        _STOP["action"] = _STOP["ask"]()


def _on_stop(_signo: int, _frame: Any) -> None:
    _STOP["wanted"] = True
    _ask_engine()


def _arm(ask: Callable[[], str]) -> None:
    """Make ``ask`` what a stop does; a stop that came before the engine started asks it now."""
    _STOP["ask"] = ask
    if _STOP["wanted"]:
        _ask_engine()


def _build_argv_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="trid3nt-telemac-entrypoint",
        description="The TRID3NT TELEMAC worker (manifest in, run dir out).")
    p.add_argument(
        "--manifest",
        default=os.environ.get("TRID3NT_MANIFEST_PATH", "").strip(),
        help="Path to the worker manifest (default <data-dir>/manifest.json).")
    p.add_argument(
        "--data-dir",
        default=os.environ.get("TRID3NT_TELEMAC_DATA_DIR",
                               DEFAULT_DATA_DIR).strip(),
        help="Working/output dir (the bind-mounted rundir; default /data).")
    p.add_argument(
        "--run-id", default=os.environ.get("TRID3NT_RUN_ID", "").strip(),
        help="Run identifier (echoed into telemac_metrics.json).")
    p.add_argument(
        "--solve", choices=sorted(_MODULES),
        help="CHILD mode: drive this telapy module and exit.")
    p.add_argument("--steering", help="CHILD mode: the steering file to run.")
    p.add_argument("--user-fortran",
                   help="CHILD mode: the user Fortran to compile in.")
    return p


def main(argv: list[str] | None = None) -> int:
    args = _build_argv_parser().parse_args(argv)
    if args.solve:
        return _solve_in_process(args.solve, str(args.steering or ""),
                                 args.user_fortran)

    signal.signal(signal.SIGTERM, _on_stop)

    data_dir = Path(args.data_dir or DEFAULT_DATA_DIR)
    data_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = (Path(args.manifest) if args.manifest
                     else data_dir / "manifest.json")
    LOG.info("trid3nt-telemac worker starting data_dir=%s manifest=%s",
             data_dir, manifest_path)

    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        if not isinstance(manifest, dict):
            raise ValueError("manifest must be a JSON object")
        section = next((s for s in _DISPATCH if manifest.get(s) is not None),
                       None)
        if section is None:
            raise ValueError("manifest names no runnable section (one of "
                             f"{sorted(_DISPATCH)})")
    except Exception as exc:  # noqa: BLE001 -- a bad manifest is a typed metrics error
        LOG.exception("telemac manifest read failed")
        _write_metrics(data_dir, {
            "status": "error", "correct_end": False,
            "error_code": "TELEMAC_MANIFEST_INVALID",
            "error": f"manifest read failed: {type(exc).__name__}: {exc}"})
        return 2

    run_id = args.run_id or manifest.get("run_id") or None
    started = time.time()
    filename = _MASCARET_METRICS if _is_mascaret(manifest[section]) else METRICS_FILENAME
    try:
        metrics = _DISPATCH[section](data_dir, manifest[section], run_id)
    except Exception as exc:  # noqa: BLE001 -- any refusal is a typed metrics error
        error_code = getattr(exc, "error_code", None)
        LOG.exception("telemac %s dispatch failed", section)
        _write_metrics(data_dir, {
            "status": "error", "correct_end": False, "run_id": run_id,
            "wall_s": round(time.time() - started, 2),
            **({"error_code": error_code} if error_code else {}),
            "error": f"{type(exc).__name__}: {exc}",
            **_listing_tail(data_dir)}, filename)
        return 5 if error_code else 1

    ok = bool(metrics.get("correct_end"))
    # THE FRAME COUNT, for whichever leg ran. Every dispatch names the file it
    # wrote its results to, so the count is measured off that name HERE rather
    # than inside one leg: a delivered animation is checked against the run's
    # own metrics, and a leg that measured nothing leaves the reader of the file
    # as the only reader of it. A run that did not reach a correct end wrote no
    # result to count.
    payload = {**metrics,
               **(_measure_ntimestep(data_dir,
                                     str(metrics.get("result_slf") or ""))
                  if ok else {}),
               "status": "ok" if ok else "error",
               "correct_end": ok,
               "run_id": run_id,
               "wall_s": round(time.time() - started, 2)}
    if not ok:
        payload.update(_listing_tail(data_dir))
    if _STOP["action"]:
        payload["stopped"] = _STOP["action"]
    _write_metrics(data_dir, payload, filename)
    LOG.info("trid3nt-telemac worker done section=%s status=%s wall_s=%s",
             section, payload["status"], payload["wall_s"])
    return 0 if ok else 1


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
