"""Run a staged MASCARET deck in the shared TELEMAC worker image.

The worker runs without network access and records the engine's own verdict.
A successful process must also have a successful worker metrics record.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
from pathlib import Path
from typing import Any

from trid3nt.solver.solver import (
    LOCAL_DOCKER_WORKFLOW_NAME,
    LocalSolverSpec,
    dispatch_and_wait,
    register_local_solver_spec,
)
from trid3nt.solver.stop import SolveStopped
from trid3nt.store import objects as storage

from .errors import MascaretError

logger = logging.getLogger(__name__)

MASCARET_SOLVER_NAME = "mascaret"
_METRICS_FILENAME = "mascaret_metrics.json"
_NATIVE_SUCCESS = "FIN CORRECTE DU CALCUL"
_BUILD_COMMAND = "docker build -t trid3nt-local/telemac:latest workers/telemac/"


def _worker_image() -> str:
    return os.environ.get("TRID3NT_TELEMAC_IMAGE") or "trid3nt-local/telemac:latest"


def _image(rundir: Path) -> tuple[str, str]:
    return _worker_image(), _BUILD_COMMAND


def _build_argv(run_id: str, rundir: Path, args: list[str]) -> list[str]:
    return ["docker", "run", "--rm", "--name", run_id,
            "-v", f"{rundir}:/data", "-w", "/data", _worker_image(), *args]


def classify_exit(rundir: Path, exit_code: int) -> tuple[str, int, str | None, dict[str, Any]]:
    """Return the worker's outcome and metrics to the local supervisor."""
    metrics = {}
    try:
        loaded = json.loads((rundir / _METRICS_FILENAME).read_text(encoding="utf-8"))
        if isinstance(loaded, dict):
            metrics = loaded
    except (OSError, ValueError):
        logger.debug("MASCARET worker metrics unreadable", exc_info=True)

    if exit_code != 0:
        return "error", exit_code, metrics.get("error") or f"MASCARET worker exited with code {exit_code}.", metrics
    if (metrics.get("status") != "ok" or metrics.get("correct_end") is not True
            or metrics.get("verdict") != _NATIVE_SUCCESS):
        return "error", 2, "MASCARET worker did not record FIN CORRECTE DU CALCUL.", metrics
    return "ok", 0, None, metrics


def _spec() -> LocalSolverSpec:
    return LocalSolverSpec(
        solver=MASCARET_SOLVER_NAME,
        workflow_name=LOCAL_DOCKER_WORKFLOW_NAME,
        args_key="mascaret_args",
        build_argv=_build_argv,
        image=_image,
        network="none",
        stdout_name="mascaret.stdout",
        stderr_name="mascaret.stderr",
        stdout_uri_field="mascaret_stdout_uri",
        stderr_uri_field="mascaret_stderr_uri",
        classify_exit=classify_exit,
    )


def read_run_metrics(run_id: str) -> dict[str, Any]:
    """Read the worker's uploaded metrics, returning an empty mapping on a miss."""
    try:
        obj = storage.client().get_object(
            Bucket=storage.runs_bucket(), Key=f"{run_id}/{_METRICS_FILENAME}")
        loaded = json.loads(obj["Body"].read())
        return loaded if isinstance(loaded, dict) else {}
    except Exception:
        logger.info("MASCARET run metrics unavailable for %s", run_id, exc_info=True)
        return {}


def _result_uri(run_id: str, run: dict[str, Any]) -> str:
    return f"s3://{storage.runs_bucket()}/{run_id}/{run['result_basename']}"


async def solve_case(*, run: dict[str, Any], cores: int) -> dict[str, Any]:
    """Dispatch a staged manifest and return the result URI and worker metrics."""
    case = run["case"]
    try:
        result, run_id = await dispatch_and_wait(
            solver=MASCARET_SOLVER_NAME, manifest_uri=run["manifest_uri"],
            cores=cores, module=case["module"], label=case["server_facts"]["name"],
            sheet=run["sheet"], run_id=run["run_id"])
    except SolveStopped as stop:
        stop.solved = {"run_id": stop.run_id, "uri": _result_uri(stop.run_id, run),
                       "utm_epsg": None, "metrics": {}, "started_at": stop.started_at,
                       "stopped": True}
        raise
    if result is None or result.status != "complete":
        raise MascaretError(
            getattr(result, "error_message", None) or "The MASCARET solve did not complete.",
            error_code=getattr(result, "error_code", None) or MascaretError.error_code)
    started_at = result.started_at
    return {
        "run_id": run_id,
        "uri": _result_uri(run_id, run),
        "utm_epsg": None,
        "metrics": await asyncio.to_thread(read_run_metrics, run_id),
        "started_at": started_at.isoformat() if started_at else None,
    }


register_local_solver_spec(MASCARET_SOLVER_NAME, _spec)
