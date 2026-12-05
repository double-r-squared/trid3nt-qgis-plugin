"""Run a generated script with an already reviewed deck from the daemon."""

from __future__ import annotations

import asyncio
import io
import pickle
import signal
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import asdict, dataclass
from multiprocessing.connection import Connection
from types import MappingProxyType
from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel
from trid3nt_contracts.common import SyntheticInput

from trid3nt.errors import DeclarationError
from trid3nt.inputs import slots
from trid3nt.inputs.review import InputGateMode, ReviewOutcome
from trid3nt.inputs.temporal import Series
from trid3nt.workspace import runs
from trid3nt.workspace.run_messages import RunEvent
from trid3nt.runtime import module

_ACTIVE: ContextVar[ReviewedRun | None] = ContextVar("reviewed_script_run", default=None)


def _slots() -> dict[str, slots.Slot]:
    return {value.name: value for value in vars(slots).values() if isinstance(value, slots.Slot)}


class _DeckWriter(pickle.Pickler):
    """Keep references to the pinned template and to the SDK's shared declarations."""

    def __init__(self, file: io.BytesIO, workflow: Any) -> None:
        super().__init__(file, protocol=pickle.HIGHEST_PROTOCOL)
        self.workflow = workflow

    def persistent_id(self, item: Any) -> tuple[str, Any] | None:
        if item is self.workflow:
            return ("workflow", None)
        if isinstance(item, slots.Slot):
            return ("slot", item.name)
        if item is module.UNSET:
            return ("unset", None)
        if isinstance(item, type) and hasattr(item, "MODULE_INPUT"):
            steering = self.workflow.steering
            if item is steering or item.__name__ == steering.__name__:
                return ("steering", item.MODULE)
        return None

    def reducer_override(self, obj: Any) -> Any:
        if isinstance(obj, MappingProxyType):
            return (_readonly, (dict(obj),))
        if type(obj) is Series:
            return (_series, (obj.times_s, obj.values, obj.units))
        return NotImplemented


def _readonly(values: dict) -> MappingProxyType:
    return MappingProxyType(values)


def _series(times_s: tuple[float, ...], values: tuple[float, ...], units: str) -> Series:
    # Run the constructor's checks instead of assigning frozen slots during unpickling.
    return Series(times_s, values, units=units)


class _DeckReader(pickle.Unpickler):
    def __init__(self, file: io.BytesIO, workflow: Any) -> None:
        super().__init__(file)
        self.workflow = workflow
        self.slots = _slots()

    def persistent_load(self, key: tuple[str, Any]) -> Any:
        kind, name = key
        if kind == "workflow":
            return self.workflow
        if kind == "slot":
            return self.slots[name]
        if kind == "unset":
            return module.UNSET
        if kind == "steering":
            steering = self.workflow.steering
            if steering.MODULE == name:
                return steering
            from trid3nt.engines.geoclaw.modules import body_on

            return body_on(steering, name)
        raise pickle.UnpicklingError("Unknown reviewed deck reference.")


def save_deck(deck: Any) -> bytes:
    """Encode typed launch state for a privately inherited process channel."""
    data = io.BytesIO()
    _DeckWriter(data, deck.state.workflow).dump(deck)
    return data.getvalue()


def load_deck(data: bytes, workflow: Any) -> Any:
    """Restore the launch using the workflow loaded from the script's template pin."""
    return _DeckReader(io.BytesIO(data), workflow).load()


class ReviewRequest(BaseModel):
    """A request for the host to render an input review card."""

    kind: Literal["review-request"] = "review-request"
    id: str
    tool_name: str
    entries: list[SyntheticInput]
    params: dict[str, Any]
    mode: InputGateMode | None = None


class ReviewResponse(BaseModel):
    """The host's recorded decision for one review request."""

    kind: Literal["review-response"] = "review-response"
    id: str
    proceed: bool
    entries: list[SyntheticInput]
    params: dict[str, Any]
    cancelled: bool = False
    cancel_reason: str | None = None
    cancel_code: str | None = None
    mode: InputGateMode = "auto"
    rounds_used: int = 0

    @classmethod
    def from_outcome(cls, id: str, result: ReviewOutcome) -> ReviewResponse:
        return cls(id=id, **asdict(result))

    def outcome(self) -> ReviewOutcome:
        return ReviewOutcome(proceed=self.proceed, entries=self.entries, params=self.params,
                             cancelled=self.cancelled, cancel_reason=self.cancel_reason,
                             cancel_code=self.cancel_code, mode=self.mode, rounds_used=self.rounds_used)


async def study_review(**card: Any) -> ReviewOutcome:
    """Ask the host when a reviewed study has deferred a card to its execution."""
    if (child := current()) is None:
        from trid3nt.inputs.review import gate_input_review

        return await gate_input_review(**card)
    request = ReviewRequest(id=uuid4().hex, **card)
    child.event("review", request.model_dump(mode="json"))
    response = ReviewResponse.model_validate(await asyncio.to_thread(child.channel.recv))
    if response.id != request.id:
        raise DeclarationError("The study review reply did not match its card.", error_code="SCRIPT_REVIEW_MISMATCH")
    return response.outcome()


@dataclass
class ReviewedRun:
    channel: Connection
    handoff: dict[str, Any]
    record: dict[str, Any] | None = None
    value: Any = None
    failure: tuple[str, str] | None = None
    checked: bool = False

    def event(self, kind: str, *values: Any) -> None:
        event = RunEvent.event(kind, *values)
        runs.submit(event)
        self.channel.send(event.model_dump(mode="json"))

    def verify(self) -> None:
        self.checked = True
        self.event("checked")

    def verify_inputs(self, root: Any) -> None:
        """Verify the approved input graph before running the script and before using its deck."""
        from .lock import Lock

        digest = self.handoff["receipt"].get("inputs_sha256")
        if digest is None:
            return
        lock = Lock(root)
        name = self.handoff.get("model_name")
        if name not in lock.data["models"] or input_identity(lock, name) != digest:
            raise DeclarationError("The reviewed input graph changed before launch.", error_code="SCRIPT_DECK_STALE")

    def receipt(self) -> dict[str, Any]:
        return {**self.handoff["receipt"], "code": "CODEGEN_CHECKED", "checked": self.checked}


def current() -> ReviewedRun | None:
    return _ACTIVE.get()


@contextmanager
def interruptible():
    """Let the existing cancelled-task solver path kill the box and finish its record."""
    loop = asyncio.get_running_loop()
    task = asyncio.current_task()
    from trid3nt.solver.solver import ask_cancel

    def timed_out() -> None:
        ask_cancel("SCRIPT_TIME_BUDGET")
        task.cancel()

    loop.add_signal_handler(signal.SIGTERM, task.cancel)
    loop.add_signal_handler(signal.SIGUSR1, timed_out)
    try:
        yield
    finally:
        loop.remove_signal_handler(signal.SIGTERM)
        loop.remove_signal_handler(signal.SIGUSR1)


def input_identity(lock: Any, template: str) -> str:
    """Hash the model row and its link graph across packing and serving."""
    from trid3nt.workspace.link_lock import digest, graphs

    def relative(entry: Mapping[str, Any]) -> dict[str, Any]:
        return {**entry, "uri": lock.relative(entry["uri"])} if "uri" in entry else dict(entry)

    row = dict(lock.data["models"][template])
    row["inputs"] = {name: relative(entry) for name, entry in row.get("inputs", {}).items()}
    return digest({"row": row, "graph": graphs(lock.data).get(template),
                   "fetched": {name: relative(entry) for name, entry in lock.data["fetched"].items()}})
