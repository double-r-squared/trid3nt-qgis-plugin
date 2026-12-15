"""The PEST++ study route: capture a study run's call so the host can publish its own script and start it."""

from __future__ import annotations

import asyncio
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable, Iterator, Mapping

from trid3nt.errors import DeclarationError
from trid3nt.sources._router.router import bind_pin, reset_pin

_HOST: Callable[[], Host | Callable[..., dict[str, Any]] | None] | None = None
_RUN: Callable[..., Awaitable[Executed]] | None = None
_REMOTE_REQUIRED: Callable[[], bool] | None = None
_CURRENT: ContextVar[Capture | None] = ContextVar("workflow_script_capture", default=None)


@dataclass
class Host:
    """The live case directory and the deployment's publication hook."""

    root: Path
    archive: Callable[..., dict[str, Any]]


@dataclass
class Capture:
    wire: dict[str, Any]
    save: Callable[..., dict[str, Any]]
    fetched: list[str] = field(default_factory=list)
    receipt: dict[str, Any] | None = None
    path: Path | None = None
    host: Host | None = None

    def fetch(self, name: str, request: dict[str, Any], fetch: Callable[[], Any]) -> Any:
        """A fetch read through the live case's lock, as the SDK reads it: pinned into its ``data/``."""
        if self.host is None:
            return fetch()
        from trid3nt.workspace.lock import Lock, request_key

        self.fetched.append(request_key(name, request))
        (self.host.root / "data").mkdir(parents=True, exist_ok=True)
        return Lock(self.host.root).pin(name, request, fetch)


@dataclass(frozen=True)
class Executed:
    """A reviewed script returned a value and already wrote its run record."""

    value: Any
    record: dict[str, Any] | None = None


def register(host: Callable[[], Host | Callable[..., dict[str, Any]] | None],
             run: Callable[..., Awaitable[Executed]] | None = None,
             *, remote_required: Callable[[], bool] | None = None) -> None:
    """The server supplies the archive writer and runner for a live case turn."""
    global _HOST, _RUN, _REMOTE_REQUIRED
    _HOST, _RUN, _REMOTE_REQUIRED = host, run, remote_required


def current() -> Capture | None:
    return _CURRENT.get()


@contextmanager
def capture(wire: Mapping[str, Any]) -> Iterator[Capture | None]:
    save = _HOST() if _HOST is not None else None
    if save is None:
        yield None
        return
    active = (Capture(dict(wire), save.archive, host=save)
              if isinstance(save, Host) else Capture(dict(wire), save))
    token = _CURRENT.set(active)
    pin = bind_pin(active.fetch)
    try:
        yield active
    finally:
        reset_pin(pin)
        _CURRENT.reset(token)


async def archive(deck: Any) -> None:
    active = current()
    if active is None:
        return
    try:
        active.receipt = await asyncio.to_thread(active.save, active, deck)
    except OSError as error:
        raise DeclarationError("The reviewed script could not be published.", error_code="CODEGEN_WRITE_ERROR") from error
    if active.path is None or "uri" not in active.receipt:
        raise DeclarationError("The case script was refused.", error_code=active.receipt["code"])


async def execute(deck: Any) -> Executed | None:
    active = current()
    if _RUN is not None and active is not None and active.path is not None and active.receipt:
        return await _RUN(active.path, deck, active.receipt)
    if active is not None:
        raise DeclarationError("The run has no reviewed script.", error_code="CASE_SCRIPT_REQUIRED")
    if _REMOTE_REQUIRED is not None and _REMOTE_REQUIRED():
        from trid3nt.render.emission import current_emitter

        if current_emitter() is not None:
            raise DeclarationError("The remote run has no reviewed script.", error_code="REMOTE_SCRIPT_REQUIRED")
    return None
