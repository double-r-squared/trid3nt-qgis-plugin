"""The OpenQuake worker: one manifest in, one solved run directory out.

The launcher bind-mounts the run directory at ``/data`` with ``manifest.json``, ``job.ini`` and every
file the job names beside it; this reads the manifest, runs ``oq run`` once with CSV export into the run
directory and writes ``openquake_metrics.json`` back. No network, no object-store I/O, no authoring.
"""

from __future__ import annotations

import argparse
import glob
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

LOG = logging.getLogger("trid3nt.worker.openquake")
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s - %(message)s",
)

#: Where the launcher bind-mounts the run directory (``docker run -w /data``).
DEFAULT_DATA_DIR = "/data"

#: The run summary the server's exit classifier reads out of the run directory.
METRICS_FILENAME = "openquake_metrics.json"

#: How much of the engine's log rides into a failed run's metrics: where the engine says why.
_LOG_TAIL_CHARS = 4000

#: Bump on a manifest-contract change; the stamp is named in the strict-gate refusal so a stale image surfaces as a drifted version.
_PARSER_VERSION = "openquake-case-1"

#: The keys a ``case`` section carries.
_CASE_FIELDS = frozenset(("module", "results", "server_facts", "steering"))

#: The engine's own log line naming what it exported, one per export.
_EXPORTED = re.compile(r"exported (\w+): \[")

#: The engine's own banner on ``oq --version``.
_VERSION = re.compile(r"^\d+(?:\.\d+)+")


class UnknownManifestFieldError(ValueError):
    """A manifest section carries a key this parser does not read."""

    error_code = "OPENQUAKE_MANIFEST_UNKNOWN_FIELD"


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
    LOG.info("openquake metrics -> %s", path)
    return path


def _engine_version() -> str | None:
    """The version the installed engine states about itself."""
    try:
        said = subprocess.run(["oq", "--version"], capture_output=True, text=True, timeout=60).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return None
    return said if _VERSION.match(said) else None


def _run_oq(data_dir: Path, steering: str) -> tuple[int, str]:
    """Run ``oq run`` over the job in the run directory -> (its exit code, its combined output).

    The CSV export lands in the run directory; the run lasts until the engine exits or the container is stopped from outside."""
    child = subprocess.Popen(
        ["oq", "run", steering, "--exports", "csv", "--param", f"export_dir={data_dir}"],
        cwd=str(data_dir), text=True, bufsize=1, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)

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
    """Run what the server authored and check it produced what it promised: success is a clean exit AND every
    declared result pattern matching a non-empty file in the run directory."""
    case = _strict_section("case", body, _CASE_FIELDS)
    module = str(case.get("module") or "")
    if module != "openquake":
        raise CaseError("OPENQUAKE_CASE_MODULE_UNKNOWN", f"case.module {module!r} is not 'openquake'.")
    steering = str(case.get("steering") or "")
    if not steering.endswith(".ini") or Path(steering).name != steering:
        raise CaseError("OPENQUAKE_CASE_STEERING_UNREAD",
                        f"case.steering {steering!r} is not a job .ini file in the run directory.")
    if not (data_dir / steering).is_file():
        raise CaseError("OPENQUAKE_CASE_JOB_MISSING",
                        f"{steering} is not in the run directory; the job the run is supposed to solve was never staged.")
    results = [str(name) for name in (case.get("results") or [])]

    LOG.info("openquake case steering=%s results=%s", steering, results)
    code, output = _run_oq(data_dir, steering)
    missing = [pattern for pattern in results
               if not any(Path(found).stat().st_size > 0 for found in glob.glob(str(data_dir / pattern)))]
    # server_facts is copied into the metrics verbatim: a fact re-derived in the container is a second answer.
    metrics: dict[str, Any] = {
        **dict(case.get("server_facts") or {}),
        "module": module,
        "engine_version": _engine_version(),
        "exit_code": code,
        "exports": sorted(set(_EXPORTED.findall(output))),
        "correct_end": code == 0 and not missing,
    }
    if code != 0:
        metrics["error_code"] = "OPENQUAKE_SOLVE_FAILED"
        said = next((line.strip() for line in reversed(output.splitlines()) if line.strip()), "")
        metrics["error"] = f"oq run exited with code {code}: {said}"
        metrics["log_tail"] = output[-_LOG_TAIL_CHARS:]
    elif missing:
        metrics["error_code"] = "OPENQUAKE_RESULTS_MISSING"
        metrics["error"] = f"oq run exited cleanly but wrote no non-empty file for {missing}"
        metrics["log_tail"] = output[-_LOG_TAIL_CHARS:]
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
        prog="trid3nt-openquake-entrypoint",
        description="The TRID3NT OpenQuake worker (manifest in, run dir out).")
    p.add_argument(
        "--manifest",
        default=os.environ.get("TRID3NT_MANIFEST_PATH", "").strip(),
        help="Path to the worker manifest (default <data-dir>/manifest.json).")
    p.add_argument(
        "--data-dir",
        default=os.environ.get("TRID3NT_OPENQUAKE_DATA_DIR", DEFAULT_DATA_DIR).strip(),
        help="Working/output dir (the bind-mounted rundir; default /data).")
    p.add_argument(
        "--run-id", default=os.environ.get("TRID3NT_RUN_ID", "").strip(),
        help="Run identifier (echoed into openquake_metrics.json).")
    return p


def main(argv: list[str] | None = None) -> int:
    args = _build_argv_parser().parse_args(argv)
    signal.signal(signal.SIGTERM, _on_stop)
    data_dir = Path(args.data_dir or DEFAULT_DATA_DIR)
    data_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = Path(args.manifest) if args.manifest else data_dir / "manifest.json"
    LOG.info("trid3nt-openquake worker starting data_dir=%s manifest=%s", data_dir, manifest_path)

    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        if not isinstance(manifest, dict):
            raise ValueError("manifest must be a JSON object")
        section = next((s for s in _DISPATCH if manifest.get(s) is not None), None)
        if section is None:
            raise ValueError(f"manifest names no runnable section (one of {sorted(_DISPATCH)})")
    except Exception as exc:  # noqa: BLE001 -- a bad manifest is a typed metrics error
        LOG.exception("openquake manifest read failed")
        _write_metrics(data_dir, {
            "status": "error", "correct_end": False,
            "error_code": "OPENQUAKE_MANIFEST_INVALID",
            "error": f"manifest read failed: {type(exc).__name__}: {exc}"})
        return 2

    run_id = args.run_id or manifest.get("run_id") or None
    started = time.time()
    try:
        metrics = _DISPATCH[section](data_dir, manifest[section], run_id)
    except Exception as exc:  # noqa: BLE001 -- any refusal is a typed metrics error
        error_code = getattr(exc, "error_code", None)
        LOG.exception("openquake %s dispatch failed", section)
        _write_metrics(data_dir, {
            "status": "error", "correct_end": False, "run_id": run_id,
            "wall_s": round(time.time() - started, 2),
            **({"error_code": error_code} if error_code else {}),
            "error": f"{type(exc).__name__}: {exc}"})
        return 5 if error_code else 1

    ok = bool(metrics.get("correct_end"))
    payload = {**metrics, "status": "ok" if ok else "error", "correct_end": ok,
               "run_id": run_id, "wall_s": round(time.time() - started, 2)}
    if _STOP["action"]:
        payload["stopped"] = _STOP["action"]
    _write_metrics(data_dir, payload)
    LOG.info("trid3nt-openquake worker done section=%s status=%s wall_s=%s",
             section, payload["status"], payload["wall_s"])
    return 0 if ok else 1


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
