"""Start the reviewed script under the runner and forward its run through the daemon emitter."""

from __future__ import annotations

import asyncio
import logging
import pickle
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from trid3nt_contracts.execution import LayerURI

from trid3nt.errors import DeclarationError
from trid3nt.render.emission import current_emitter, current_turn_case
from trid3nt.render.layer_uri_emit import publish_input_layer
from trid3nt.workspace.lock import Lock
from trid3nt.workspace.run_messages import RunInstruction
from trid3nt.workspace.runner import _refusal, run_child
from trid3nt.workspace.script_run import ReviewRequest, save_deck
from trid3nt.store import objects
from trid3nt.settings import bind_run, clear_session_run, reset_run, run_stated, setting
from trid3nt.runtime.script import Executed
from trid3nt.solver.solve_progress import mint_dispatch_and_sim_cards, route_sim_terminal

logger = logging.getLogger(__name__)


class _Relay:
    def __init__(self, emitter: Any, already_published: int = 0) -> None:
        self.emitter = emitter
        self.already_published = already_published
        self.stage = None
        self.label = ""
        self.checked = False
        self.sim = None
        self.cancelling = asyncio.Event()
        self.pending = None
        self.run_id: str | None = None
        self.review: asyncio.Task | None = None
        self.charts: list[dict] = []

    async def event(self, kind: str, *args: Any) -> Any:
        if kind == "checked":
            self.checked = True
        elif kind == "stage-start":
            self.label, = args
            self.stage = self.emitter.substep(self.label)
            await self.stage.__aenter__()
        elif kind == "stage-end":
            if self.label == "outputs" and args == ("complete",):
                self.pending = args
            else:
                await self.end(*args)
        elif kind == "dispatch":
            solver, module, handle, cores = args
            self.run_id = getattr(handle, "run_id", self.run_id)
            self.sim = await mint_dispatch_and_sim_cards(
                emitter=self.emitter, solver=solver, module=module, handle=handle, cores=cores)
        elif kind == "progress":
            try:
                await self.emitter.emit_solve_progress(args[0])
            except Exception:  # noqa: BLE001 - a progress tick cannot interrupt the solve
                logger.debug("SCRIPT_PROGRESS_UNDELIVERED", exc_info=True)
        elif kind == "terminal":
            if args[0] is None:
                self.cancelling.set()
            await route_sim_terminal(self.emitter, self.sim, run_result=args[0])
            self.sim = None
        elif kind == "chart":
            self.charts.append(args[0])
        elif kind in {"complete", "stopped", "refused"}:
            return (kind, *args)
        return None

    async def end(self, state: str, code: str | None = None, message: str = "") -> None:
        if self.stage is None:
            return
        stage, self.stage = self.stage, None
        error = (asyncio.CancelledError() if state == "cancelled" else
                 DeclarationError(message, error_code=code) if state == "failed" else None)
        await stage.__aexit__(type(error) if error is not None else None, error, None)

    async def publish(self, record: dict) -> None:
        clear_session_run()
        for row in record.get("outputs", ())[self.already_published:]:
            layer = LayerURI.model_validate(row)
            await publish_input_layer(self.emitter, layer, role=layer.role)
        for chart in self.charts:
            await self.emitter.emit_chart(chart)
        if self.pending is not None:
            await self.end(*self.pending)

    async def abort(self, code: str, cancelled: bool) -> None:
        if self.sim is not None:
            await route_sim_terminal(self.emitter, self.sim, run_result=None if cancelled else
                                     SimpleNamespace(status="failed", error_code=code))
        await self.end("cancelled" if cancelled else "failed", code, str(_refusal(code)))

    async def answer(self, request: ReviewRequest) -> Any:
        from trid3nt.inputs.review import gate_input_review

        return await gate_input_review(tool_name=request.tool_name, entries=request.entries,
                                       params=request.params, mode=request.mode)

    def cancel_review(self) -> None:
        if self.review is not None:
            self.review.cancel()


def _handoff(path: Path, deck: Any, receipt: dict, case: str, cores: int) -> dict:
    lock = Lock(path.parent)
    instruction = RunInstruction(case=case, run_id=deck.run_id, script=path.name, served=lock.data.get("served", ""))
    return {"deck": save_deck(deck), "row": lock.data["models"][deck.state.workflow.name],
            "receipt": receipt, "case": case, "cores": cores, "script": path.name,
            "model_name": deck.state.workflow.name,
            "instruction": instruction.model_dump(mode="json")}


def _time_limit(deck: Any) -> float | None:
    from trid3nt.runtime.segment import seconds

    value = deck.state.carried.get("time_limit")
    return seconds(value, "time_limit") if value is not None else None


async def run(path: Path, deck: Any, receipt: dict) -> Executed:
    """Start a new interpreter and its process group for the saved case script."""
    from .remote_run import runner_url, submit

    if url := runner_url():
        return await submit(url, path, deck, receipt, _Relay(current_emitter(), len(deck.said.outputs)))
    token = bind_run(deck.state.settings)
    try:
        cores = int(setting("LOCAL_CORES"))
        budget = _time_limit(deck)
        settings = run_stated()
    finally:
        reset_run(token)
    try:
        handoff = await asyncio.to_thread(_handoff, path, deck, receipt, current_turn_case(), cores)
        handoff["settings"] = settings
        if (held := objects.bound_store()) is not None:
            handoff["store"] = str(held.root)
    except (AttributeError, KeyError, OSError, pickle.PickleError, TypeError, ValueError) as exc:
        raise _refusal("SCRIPT_HANDOFF_FAILED") from exc
    return await run_child(path, handoff, _Relay(current_emitter(), len(deck.said.outputs)),
                           deck.run_id, budget)
