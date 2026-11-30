"""Register the Pelicun worker and check its native completion artifacts.

The solver backs the container with a staged local run directory and
disables networking. Successful execution requires Pelicun's loss verdict
and its persisted sample.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from trid3nt.solver.solver import (
    LOCAL_DOCKER_WORKFLOW_NAME,
    LocalSolverSpec,
    register_local_solver_spec,
)

from .errors import PelicunError

PELICUN_SOLVER_NAME = "pelicun"
DEFAULT_IMAGE = "trid3nt-local/pelicun:latest"
_METRICS = "pelicun_metrics.json"
_LOSSES = "pelicun_losses.csv"
_REPORT = "pelicun.log"
_BUILD_COMMAND = (
    'docker build -t trid3nt-local/pelicun:latest -f "$PWD/workers/pelicun/Dockerfile" "$PWD/workers/pelicun"'
)


def _image(rundir: Path) -> tuple[str, str]:
    return os.environ.get("TRID3NT_PELICUN_IMAGE") or DEFAULT_IMAGE, _BUILD_COMMAND


def _build_argv(run_id: str, rundir: Path, args: list[str]) -> list[str]:
    image, _ = _image(rundir)
    return ["docker", "run", "--rm", "--name", run_id, "-v", f"{rundir}:/data", "-w", "/data", image, *args]


def _read_metrics(rundir: Path) -> dict[str, Any]:
    try:
        metrics = json.loads((rundir / _METRICS).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise PelicunError("Pelicun did not write readable metrics.", error_code="PELICUN_METRICS_UNREAD") from exc
    if not isinstance(metrics, dict) or metrics.get("module") != PELICUN_SOLVER_NAME:
        raise PelicunError("Pelicun metrics did not identify the engine.", error_code="PELICUN_METRICS_INVALID")
    return metrics


def classify_exit(rundir: Path, exit_code: int) -> tuple[str, int, str | None, dict[str, Any]]:
    """Read the completion verdict and the loss sample from the run directory."""
    try:
        metrics = _read_metrics(rundir)
    except PelicunError as exc:
        return "error", exit_code or 2, str(exc), {"error_code": exc.error_code}
    if exit_code or metrics.get("status") != "ok" or metrics.get("correct_end") is not True:
        return "error", exit_code or 2, metrics.get("error") or "Pelicun did not complete the assessment.", metrics
    try:
        has_losses = (rundir / _LOSSES).stat().st_size > 0
    except OSError:
        has_losses = False
    if not has_losses:
        return "error", 2, "Pelicun did not write the loss sample.", {**metrics, "error_code": "PELICUN_LOSS_SAMPLE_MISSING"}
    return "ok", 0, None, metrics


def _spec() -> LocalSolverSpec:
    return LocalSolverSpec(
        solver=PELICUN_SOLVER_NAME,
        workflow_name=LOCAL_DOCKER_WORKFLOW_NAME,
        args_key="pelicun_args",
        build_argv=_build_argv,
        image=_image,
        network="none",
        stdout_name="pelicun.stdout",
        stderr_name="pelicun.stderr",
        stdout_uri_field="pelicun_stdout_uri",
        stderr_uri_field="pelicun_stderr_uri",
        classify_exit=classify_exit,
        log_name=_REPORT,
    )


register_local_solver_spec(PELICUN_SOLVER_NAME, _spec)
