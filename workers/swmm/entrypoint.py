"""The SWMM worker: one manifest in, one solved run directory out.

The launcher bind-mounts the run directory at ``/data`` with ``manifest.json`` and the
staged ``.inp`` beside it; this reads the manifest, runs ``runswmm`` once and writes
``swmm_metrics.json`` back. No network, no object-store I/O, no authoring.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import re
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Callable, Collection

LOG = logging.getLogger("trid3nt.worker.swmm")
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s - %(message)s",
)

#: Where the launcher bind-mounts the run directory (``docker run -w /data``).
DEFAULT_DATA_DIR = "/data"

#: The run summary the server's exit classifier reads out of the run directory.
METRICS_FILENAME = "swmm_metrics.json"

#: The report and the binary output the engine writes; the server reads both by these names.
REPORT_FILENAME = "swmm.rpt"
OUTPUT_FILENAME = "swmm.out"

#: How much of the report rides into a failed run's metrics: where the engine says why.
_REPORT_TAIL_CHARS = 4000

#: Bump on a manifest-contract change; the stamp is named in the strict-gate refusal so a stale image surfaces as a drifted version.
_PARSER_VERSION = "swmm-case-1"

#: The keys a ``case`` section carries.
_CASE_FIELDS = frozenset(("module", "results", "server_facts", "steering"))

#: The console's closing sentence; it prints on every run, error or not, so the verdict is what follows it.
_CLOSING = re.compile(r"EPA SWMM completed in [\d.]+ seconds\.(?P<verdict> There are (?:errors|warnings)\.)?")

#: The banner the engine prints first: ``... EPA SWMM 5.2 (Build 5.2.4)``.
_BANNER = re.compile(r"EPA SWMM \d+\.\d+ \(Build (\d+\.\d+\.\d+)\)")

#: One report line per engine error and per engine warning (``ERROR 211: ...``, ``WARNING 04: ...``).
_ERROR = re.compile(r"^\s*ERROR \d+", re.MULTILINE)
_WARNING = re.compile(r"^\s*WARNING \d+", re.MULTILINE)

#: A report section's title, and the continuity line the engine prints beneath it.
_CONTINUITY_TITLE = re.compile(r"^\s*(\w[\w ]*? Continuity)\b")
_CONTINUITY_ERROR = re.compile(r"^\s*Continuity Error \(%\) \.+\s*(.*?)\s*$")


class UnknownManifestFieldError(ValueError):
    """A manifest section carries a key this parser does not read."""

    error_code = "SWMM_MANIFEST_UNKNOWN_FIELD"


class CaseError(RuntimeError):
    """The case names a run this worker cannot start."""

    def __init__(self, error_code: str, message: str) -> None:
        super().__init__(message)
        self.error_code = error_code


def _strict_section(section: str, body: Any, valid: Collection[str]) -> dict[str, Any]:
    """Every key is known, or the run refuses: a dropped key would silently no-op the knob the caller set."""
    clean: dict[str, Any] = {}
    unknown: list[str] = []
    for key, value in dict(body or {}).items():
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


def _write_metrics(data_dir: Path, payload: dict[str, Any]) -> Path:
    path = data_dir / METRICS_FILENAME
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    LOG.info("swmm metrics -> %s", path)
    return path


def _report_text(data_dir: Path) -> str:
    try:
        return (data_dir / REPORT_FILENAME).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _report_tail(data_dir: Path) -> dict[str, str]:
    text = _report_text(data_dir)
    return {"report_tail": text[-_REPORT_TAIL_CHARS:]} if text else {}


def _verdict(stdout: str) -> str | None:
    """The engine's closing verdict off the console: ``errors``, ``warnings``, ``clean``, or ``None`` when it never closed."""
    closing = _CLOSING.search(stdout)
    if closing is None:
        return None
    said = closing.group("verdict")
    return "clean" if said is None else ("errors" if "errors" in said else "warnings")


def _continuity(report: str) -> list[dict[str, str]]:
    """Each continuity error the report prints, under the continuity table it closes, the figures as printed."""
    found: list[dict[str, str]] = []
    table = ""
    for line in report.splitlines():
        title = _CONTINUITY_TITLE.match(line)
        if title is not None and "Error" not in line:
            table = title.group(1)
            continue
        printed = _CONTINUITY_ERROR.match(line)
        if printed is not None:
            found.append({"table": table, "error_percent": printed.group(1)})
    return found


def _output_bytes(data_dir: Path) -> int:
    try:
        return (data_dir / OUTPUT_FILENAME).stat().st_size
    except OSError:
        return 0


def _run_swmm(data_dir: Path, steering: str) -> tuple[int, str]:
    """Run ``runswmm`` in the run directory -> (its exit code, its stdout).

    The run lasts until the engine exits or the container is stopped from outside."""
    child = subprocess.Popen(
        ["runswmm", steering, REPORT_FILENAME, OUTPUT_FILENAME], cwd=str(data_dir), text=True, bufsize=1,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    def _ask() -> str:
        child.terminate()
        return "SIGTERM"

    _arm(_ask)
    lines: list[str] = []
    for line in child.stdout:
        lines.append(line)
        sys.stdout.write(line)
        sys.stdout.flush()
    child.stdout.close()
    code = child.wait()
    _STOP["ask"] = None
    return code, "".join(lines)


def _solve_case(data_dir: Path, body: Any, run_id: str | None) -> dict[str, Any]:
    """Run what the server authored and check it produced what it promised: success is a clean exit AND the
    engine's own closing verdict free of errors AND a non-empty binary output AND every declared result file on disk."""
    case = _strict_section("case", body, _CASE_FIELDS)
    module = str(case.get("module") or "")
    if module != "swmm":
        raise CaseError("SWMM_CASE_MODULE_UNKNOWN", f"case.module {module!r} is not 'swmm'.")
    steering = str(case.get("steering") or "")
    if not steering.endswith(".inp") or Path(steering).name != steering:
        raise CaseError("SWMM_CASE_STEERING_UNREAD",
                        f"case.steering {steering!r} is not an .inp file in the run directory.")
    if not (data_dir / steering).is_file():
        raise CaseError("SWMM_CASE_NETWORK_MISSING",
                        f"{steering} is not in the run directory; the model the run is supposed to solve was never staged.")
    results = [str(name) for name in (case.get("results") or [])]

    LOG.info("swmm case steering=%s results=%s", steering, results)
    code, stdout = _run_swmm(data_dir, steering)
    report = _report_text(data_dir)
    verdict = _verdict(stdout)
    errors = len(_ERROR.findall(report))
    size = _output_bytes(data_dir)
    missing = [name for name in results if not (data_dir / name).exists()]
    banner = _BANNER.search(stdout)
    # server_facts is copied into the metrics verbatim: a fact re-derived in the container is a second answer.
    metrics: dict[str, Any] = {
        **dict(case.get("server_facts") or {}),
        "module": module,
        "engine_version": banner.group(1) if banner else None,
        "exit_code": code,
        "verdict": verdict,
        "error_count": errors,
        "warning_count": len(_WARNING.findall(report)),
        "continuity": _continuity(report),
        "output_bytes": size,
        "correct_end": code == 0 and verdict in ("clean", "warnings") and errors == 0 and size > 0 and not missing,
    }
    if code != 0:
        metrics["error_code"] = "SWMM_SOLVE_FAILED"
        metrics["error"] = f"runswmm exited with code {code}"
    elif verdict is None:
        metrics["error_code"] = "SWMM_NO_COMPLETION"
        metrics["error"] = "runswmm exited cleanly but never printed its closing sentence"
    elif verdict == "errors" or errors:
        metrics["error_code"] = "SWMM_INPUT_OR_RUN_ERROR"
        metrics["error"] = f"the engine reported {errors} error line(s) in {REPORT_FILENAME}"
    elif size == 0:
        metrics["error_code"] = "SWMM_OUTPUT_EMPTY"
        metrics["error"] = f"runswmm exited cleanly but {OUTPUT_FILENAME} is empty"
    elif missing:
        metrics["error_code"] = "SWMM_RESULTS_MISSING"
        metrics["error"] = f"runswmm exited cleanly but did not write {missing}"
    return metrics


#: Manifest section -> what runs it. The section a manifest carries IS the routing decision.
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
        prog="trid3nt-swmm-entrypoint",
        description="The TRID3NT SWMM worker (manifest in, run dir out).")
    p.add_argument(
        "--manifest",
        default=os.environ.get("TRID3NT_MANIFEST_PATH", "").strip(),
        help="Path to the worker manifest (default <data-dir>/manifest.json).")
    p.add_argument(
        "--data-dir",
        default=os.environ.get("TRID3NT_SWMM_DATA_DIR", DEFAULT_DATA_DIR).strip(),
        help="Working/output dir (the bind-mounted rundir; default /data).")
    p.add_argument(
        "--run-id", default=os.environ.get("TRID3NT_RUN_ID", "").strip(),
        help="Run identifier (echoed into swmm_metrics.json).")
    return p


def main(argv: list[str] | None = None) -> int:
    args = _build_argv_parser().parse_args(argv)
    signal.signal(signal.SIGTERM, _on_stop)
    data_dir = Path(args.data_dir or DEFAULT_DATA_DIR)
    data_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = Path(args.manifest) if args.manifest else data_dir / "manifest.json"
    LOG.info("trid3nt-swmm worker starting data_dir=%s manifest=%s", data_dir, manifest_path)

    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        if not isinstance(manifest, dict):
            raise ValueError("manifest must be a JSON object")
        section = next((s for s in _DISPATCH if manifest.get(s) is not None), None)
        if section is None:
            raise ValueError(f"manifest names no runnable section (one of {sorted(_DISPATCH)})")
    except Exception as exc:  # noqa: BLE001 -- a bad manifest is a typed metrics error
        LOG.exception("swmm manifest read failed")
        _write_metrics(data_dir, {
            "status": "error", "correct_end": False,
            "error_code": "SWMM_MANIFEST_INVALID",
            "error": f"manifest read failed: {type(exc).__name__}: {exc}"})
        return 2

    run_id = args.run_id or manifest.get("run_id") or None
    started = time.time()
    try:
        metrics = _DISPATCH[section](data_dir, manifest[section], run_id)
    except Exception as exc:  # noqa: BLE001 -- any refusal is a typed metrics error
        error_code = getattr(exc, "error_code", None)
        LOG.exception("swmm %s dispatch failed", section)
        _write_metrics(data_dir, {
            "status": "error", "correct_end": False, "run_id": run_id,
            "wall_s": round(time.time() - started, 2),
            **({"error_code": error_code} if error_code else {}),
            "error": f"{type(exc).__name__}: {exc}",
            **_report_tail(data_dir)})
        return 5 if error_code else 1

    ok = bool(metrics.get("correct_end"))
    payload = {**metrics, "status": "ok" if ok else "error", "correct_end": ok,
               "run_id": run_id, "wall_s": round(time.time() - started, 2)}
    if not ok:
        payload.update(_report_tail(data_dir))
    if _STOP["action"]:
        payload["stopped"] = _STOP["action"]
    _write_metrics(data_dir, payload)
    LOG.info("trid3nt-swmm worker done section=%s status=%s wall_s=%s",
             section, payload["status"], payload["wall_s"])
    return 0 if ok else 1


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
