"""A stopped solve: the user's stop as it travels up from the wait to the workflow that publishes what the run wrote.

The two exceptions ARE cancellations, so everything that handles a cancel still sees one.
"""

from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass
from typing import Any, Awaitable, Literal

__all__ = ["Cancelled", "SolveStopped", "Stopped", "finish"]


@dataclass(frozen=True)
class Cancelled:
    """How a container's stop ended: ``reason`` is the code that asked, ``strength`` whether the worker stopped its engine
    itself within the grace (``graceful``, what the run wrote stays) or the container was killed (``forced``)."""

    run_id: str
    reason: str
    strength: Literal["graceful", "forced"]


class SolveStopped(asyncio.CancelledError):
    """The user stopped the wait on ``run_id`` and the container is down. ``at`` is the engine's last stated
    step (``None`` before it stated one) and ``started_at`` when the solve began, as the run's completion states it; ``solved`` is the run handle of what it wrote, which each layer
    up the stack completes in the shape its normal handle has."""

    def __init__(self, run_id: str, at: str | None, started_at: str | None = None, *, reason: str = "USER_STOP") -> None:
        super().__init__()
        self.run_id = run_id
        self.at = at
        self.started_at = started_at
        self.reason = {"USER_STOP": "cancel", "SCRIPT_TIME_BUDGET": "time_limit",
                       "ephemeral_lapsed": "ephemeral_lapsed"}.get(reason, "cancel")
        self.solved: dict[str, Any] = {}

    def sentence(self) -> str:
        """How every partial product and the run's record say what stopped it."""
        why = {"cancel": "stopped by the user", "time_limit": "stopped at the time limit",
               "ephemeral_lapsed": "stopped because the caller lapsed"}[self.reason]
        return f"{why} at {self.at}" if self.at else f"{why} before the engine stated a step"

    def record(self) -> dict[str, Any]:
        step = re.search(r"\bstep\s+(\d+)", self.at or "", re.IGNORECASE)
        time = re.search(r"\bt\s*=\s*([-+\d.eE]+)\s*s\b", self.at or "", re.IGNORECASE)
        return {"reason": self.reason, "at_step": int(step.group(1)) if step else None,
                "at_time": float(time.group(1)) if time else None}


class Stopped(asyncio.CancelledError):
    """A launch ended by the user's stop, after publishing what the run wrote: ``run`` carries the launch's collected record,
    ``value`` what the partial publish returned (``None`` when it published nothing), ``why`` the stop's sentence."""

    def __init__(self, run: Any, value: Any, why: str, *, recorded: bool = False,
                 reason: str = "cancel", stop: dict[str, Any] | None = None) -> None:
        super().__init__()
        self.run = run
        self.value = value
        self.why = why
        self.recorded = recorded
        self.reason = reason
        self.stop = stop or {"reason": reason, "at_step": None, "at_time": None}


async def finish(work: Awaitable[Any]) -> Any:
    """Await ``work`` to its end though the surrounding task is cancelled again meanwhile; the cancel it absorbed is raised once the work is done."""
    task = asyncio.ensure_future(work)
    cancelled = False
    while True:
        try:
            result = await asyncio.shield(task)
            break
        except asyncio.CancelledError:
            if task.cancelled():
                raise
            cancelled = True
    if cancelled:
        raise asyncio.CancelledError
    return result
