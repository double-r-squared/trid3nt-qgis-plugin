"""Solver dispatch atomic tools: ``run_solver`` and ``wait_for_completion``.

Both dispatch to the local solver backend through the executor in ``trid3nt.solver.solver``; both are uncacheable.
"""

from __future__ import annotations

from typing import Any

from trid3nt_contracts.execution import ExecutionHandle, RunResult
from trid3nt_contracts.tool_registry import AtomicToolMetadata

from trid3nt.tools import register_tool

from .solver import (
    DEFAULT_POLL_INTERVAL_S,
    submit_solver,
    wait_for_run,
)

__all__ = ["run_solver", "wait_for_completion"]


_RUN_SOLVER_METADATA = AtomicToolMetadata(
    name="run_solver",
    ttl_class="live-no-cache",
    source_class="solver_dispatch",
)


@register_tool(
    _RUN_SOLVER_METADATA,
    # Annotations: not read-only (submits a run writing to the runs bucket), closed-world, non-destructive (new runs/ prefix), non-idempotent.
    read_only_hint=False,
    open_world_hint=False,
    destructive_hint=False,
    idempotent_hint=False,
)
def run_solver(
    solver: str,
    model_setup_uri: str,
    cores: int = 1,
    # Absorbs kwargs the model invents; the normalizer catches these upstream too.
    **_extra_ignored: Any,
) -> ExecutionHandle:
    """Submit a solver execution to the local solver backend.

    Use this when: an engine template has already staged a model setup and the
    solve has to be dispatched. Returns an ``ExecutionHandle`` that is also the
    cancellation seam - feed it to ``wait_for_completion`` for the ``RunResult``.

    Do NOT use this for: cancelling a running execution (the cancel envelope
    reaches the run through ``wait_for_completion``); polling one (use
    ``wait_for_completion``); inspecting a completed run's outputs (they land in
    ``RunResult.output_uri``).

    Params: ``solver`` a lowercase identifier registered in
    ``LOCAL_SOLVER_SPEC_REGISTRY``; ``model_setup_uri`` the ``s3://`` manifest the
    engine template composed; ``cores`` the partition the staged deck states.

    Returns an ``ExecutionHandle`` whose ``workflow_name`` pins the backend and
    whose ``run_id`` is what a cancel terminates. An unregistered solver raises
    ``SolverNotRegisteredError``; a failed dispatch ``SolverDispatchError``.
    """
    return submit_solver(solver, model_setup_uri, cores)


_WAIT_FOR_COMPLETION_METADATA = AtomicToolMetadata(
    name="wait_for_completion",
    ttl_class="live-no-cache",
    source_class="solver_dispatch",
)


@register_tool(
    _WAIT_FOR_COMPLETION_METADATA,
    # Annotations: not read-only (blocks on a live run), closed-world, non-destructive, non-idempotent.
    read_only_hint=False,
    open_world_hint=False,
    destructive_hint=False,
    idempotent_hint=False,
)
async def wait_for_completion(
    handle: ExecutionHandle,
    poll_interval_s: int = DEFAULT_POLL_INTERVAL_S,
    # Absorbs kwargs the model invents; the normalizer catches these upstream too.
    **_extra_ignored: Any,
) -> RunResult:
    """Poll the solver run backing ``handle`` until terminal.

    Use this when: the agent holds an ``ExecutionHandle`` from ``run_solver`` and
    needs the ``RunResult`` (and its ``output_uri``) before continuing. It blocks
    while the solver runs, and is cancellable through the cancel chain.

    Do NOT use this for: starting a new run (use ``run_solver``); short
    synchronous tool calls - atomic tools are sub-second, this is the
    solver-class blocking pattern.

    Params: ``handle`` from ``run_solver`` (its ``workflow_name`` pins the
    backend); ``poll_interval_s``. The wait has no time limit: it ends when the
    run does or when the user cancels.

    Returns the terminal ``RunResult``: ``status="complete"`` carries the
    ``output_uri``, ``"failed"`` an error code and message, ``"cancelled"`` a
    reason. On cancellation the backend terminates the live run BEFORE
    re-raising, so the kill is initiated with the cancel rather than after it.
    """
    return await wait_for_run(handle, poll_interval_s)
