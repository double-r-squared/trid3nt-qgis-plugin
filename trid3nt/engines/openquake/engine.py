"""The engine: its image, its verdict on an exit, and the one run path.

Status is the worker's exit code AND its metrics verdict together: a clean process whose exports
never appeared is an error. The worker runs ``--network none``, so everything it reads is staged.
The wait has no time limit: it ends when the container exits or the user cancels.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
from pathlib import Path
from typing import Any

from trid3nt.store import objects as storage
from trid3nt.solver.solver import (
    LOCAL_DOCKER_WORKFLOW_NAME,
    LocalSolverSpec,
    dispatch_and_wait,
    register_local_solver_spec,
)
from trid3nt.solver.stop import SolveStopped

from .errors import OpenquakeError

logger = logging.getLogger("trid3nt.engines.openquake.engine")

__all__ = ["OPENQUAKE_SOLVER_NAME", "classify_exit", "read_run_metrics",
           "register_openquake_solver", "solve_case"]

#: The solver identifier IS the engine name: one registration per engine, keyed in ``LOCAL_SOLVER_SPEC_REGISTRY``.
OPENQUAKE_SOLVER_NAME: str = "openquake"

#: Default worker image (override via env TRID3NT_OPENQUAKE_IMAGE).
DEFAULT_OPENQUAKE_IMAGE: str = "trid3nt-local/openquake:latest"

#: The metrics filename the worker writes into the mounted rundir and uploads under the run prefix.
_METRICS_FILENAME: str = "openquake_metrics.json"

#: The command that builds the engine's image, run from the repository root.
BUILD_COMMAND: str = ('docker build -t trid3nt-local/openquake:latest -f "$PWD/workers/openquake/Dockerfile" '
                      '"$PWD/workers/openquake"')


def _openquake_image() -> str:
    """The OpenQuake worker image every run of the engine uses."""
    return os.environ.get("TRID3NT_OPENQUAKE_IMAGE") or DEFAULT_OPENQUAKE_IMAGE


def _image(rundir: Path) -> tuple[str, str]:
    return _openquake_image(), BUILD_COMMAND


def _build_argv(run_id: str, rundir: Path, args: list[str]) -> list[str]:
    """The volume-mount launch line; the image CMD drives the entrypoint and anything in ``args`` follows the image."""
    return ["docker", "run", "--rm", "--name", run_id,
            "-v", f"{rundir}:/data", "-w", "/data", _openquake_image(), *args]


def _metrics(rundir: Path) -> dict[str, Any]:
    """What the worker wrote, or ``{}``: a bad metrics file must not kill the write."""
    path = rundir / _METRICS_FILENAME
    try:
        if path.exists():
            loaded = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                return loaded
    except Exception as exc:  # noqa: BLE001
        logger.warning("openquake classify_exit: metrics read failed %s: %s", path, exc)
    return {}


def classify_exit(rundir: Path, exit_code: int) -> tuple[str, int, str | None, dict[str, Any]]:
    """The post-exit verdict -> ``(status, exit_code, error, extra)``; the whole metrics file is the completion's extra."""
    metrics = _metrics(rundir)
    if exit_code != 0:
        said = str(metrics.get("error") or f"openquake exited with non-zero code {exit_code}")
        return ("error", exit_code, said, metrics)
    if not metrics or not bool(metrics.get("correct_end")):
        said = str(metrics.get("error") or "openquake did not reach a correct end")
        return ("error", 2, said, metrics)
    return "ok", 0, None, metrics


def _spec() -> LocalSolverSpec:
    """The engine's one ``LocalSolverSpec``."""
    return LocalSolverSpec(
        solver=OPENQUAKE_SOLVER_NAME,
        workflow_name=LOCAL_DOCKER_WORKFLOW_NAME,
        args_key="openquake_args",
        build_argv=_build_argv,
        image=_image,
        network="none",
        stdout_name=f"{OPENQUAKE_SOLVER_NAME}.stdout",
        stderr_name=f"{OPENQUAKE_SOLVER_NAME}.stderr",
        stdout_uri_field=f"{OPENQUAKE_SOLVER_NAME}_stdout_uri",
        stderr_uri_field=f"{OPENQUAKE_SOLVER_NAME}_stderr_uri",
        classify_exit=classify_exit,
        log_name=f"{OPENQUAKE_SOLVER_NAME}.stdout",
    )


def register_openquake_solver() -> None:
    """Register the engine in the local-spec registry. Idempotent. OpenQuake is local-docker only."""
    register_local_solver_spec(OPENQUAKE_SOLVER_NAME, _spec)


def read_run_metrics(run_id: str) -> dict[str, Any]:
    """Best-effort read of the run's metrics file; ``{}`` on any miss. Uploaded even on a FAILED run."""
    try:
        obj = storage.client().get_object(
            Bucket=storage.runs_bucket(), Key=f"{run_id}/{_METRICS_FILENAME}")
        loaded = json.loads(obj["Body"].read().decode("utf-8"))
        return loaded if isinstance(loaded, dict) else {}
    except Exception as exc:  # noqa: BLE001 -- absence => no typed gate to surface
        logger.info("openquake: run metrics read miss for %s: %s", run_id, exc)
        return {}


def _run_start_iso(run_result: Any) -> str | None:
    started = getattr(run_result, "started_at", None)
    return started.isoformat() if started is not None else None


def _result_uri(run_id: str, run: dict[str, Any]) -> str:
    return f"s3://{storage.runs_bucket()}/{run_id}/{run['result_basename']}"


async def solve_case(*, run: dict[str, Any], cores: int) -> dict[str, Any]:
    """Dispatch the staged case to the worker and wait -> the run handle; ``uri`` is the site table the exports are read against."""
    facts = run["case"]["server_facts"]
    try:
        run_result, batch_run_id = await dispatch_and_wait(
            solver=OPENQUAKE_SOLVER_NAME, manifest_uri=run["manifest_uri"],
            cores=cores, module=str(run["case"]["module"]),
            label=str(facts["name"]), sheet=run["sheet"],
            run_id=run["run_id"], grid_resolution_m=None, active_cell_count=None)
    except SolveStopped as stop:
        stop.solved = {"run_id": stop.run_id, "uri": _result_uri(stop.run_id, run), "utm_epsg": None,
                       "metrics": {}, "started_at": stop.started_at, "stopped": True}
        raise
    if run_result is None or run_result.status != "complete":
        raise OpenquakeError(
            f"the {facts['name']} solve did not complete "
            f"(status={getattr(run_result, 'status', None)}, "
            f"error_code={getattr(run_result, 'error_code', None)}): "
            f"{getattr(run_result, 'error_message', '') or ''}",
            error_code="OPENQUAKE_RUN_FAILED")
    metrics = await asyncio.to_thread(read_run_metrics, batch_run_id)
    return {
        "run_id": batch_run_id,
        "uri": _result_uri(batch_run_id, run),
        "utm_epsg": None,
        "metrics": metrics,
        "started_at": _run_start_iso(run_result),
    }


register_openquake_solver()
