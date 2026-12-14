"""Capture the evidence a live workflow host needs to publish its reviewed script."""

from __future__ import annotations

import asyncio
import hashlib
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field, replace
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
    """The live case directory and the deployment's pin and publication hooks."""

    root: Path
    declarations: Callable[..., Any]
    archive: Callable[..., dict[str, Any]]


@dataclass
class Capture:
    wire: dict[str, Any]
    save: Callable[..., dict[str, Any]]
    fetched: list[str] = field(default_factory=list)
    params: dict[str, Any] = field(default_factory=dict)
    keywords: dict[str, Any] = field(default_factory=dict)
    seeds: dict[str, str] = field(default_factory=dict)
    banks: Any = None
    receipt: dict[str, Any] | None = None
    path: Path | None = None
    host: Host | None = None
    managed: bool = False
    reviewed: Any = None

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


@dataclass(frozen=True)
class Reviewed:
    """Exact case bytes and staged identity that a review may approve."""

    source: bytes
    lock: bytes
    model: str
    inputs_sha256: str
    deck_sha256: str
    files: Mapping[str, str]

    @property
    def script_sha256(self) -> str:
        return hashlib.sha256(self.source).hexdigest()


async def review_coverage(model: Any, source: Any, shortfall: Any) -> None:
    """Offer the ranked repairs for an observed link result as a choice, and write the pick before planning again."""
    from trid3nt.assist.source import _bytes
    from trid3nt.inputs.review import gate

    lock = _bytes(source.path.parent / "trid3nt.lock")
    options = [f"{rank}. {repair.summary}"[:200] for rank, repair in enumerate(shortfall.repairs, 1)]
    need = (f"{shortfall.input} has {shortfall.cells} unmeasured wet cells." if shortfall.cells
            else f"{shortfall.input} needs a datum move." if shortfall.repairs[0].operation == "to_datum"
            else f"{shortfall.input} needs conversion to elevation." if shortfall.repairs[0].operation == "to_elevation"
            else f"{shortfall.input} needs a grid of its measured survey points.")
    rank = options.index(await gate(f"{need} Choose a coverage repair.", options,
                                    line=f"the {shortfall.input} line of case.py")) + 1
    source.apply_coverage(model, shortfall, shortfall.repairs[rank - 1], rank, len(options))
    source.model(model._template.key)
    source.write(lock_revision=lock)


async def run_reviewed(workflow: Any, capture: Capture) -> Any:
    """Plan the editable script and run the byte-identical approved snapshot."""
    from trid3nt.inputs.review import confirm_run
    from trid3nt.runtime.fill import production
    from trid3nt.runtime.workflow import Deck
    from trid3nt.solver.staging import discard_run
    from trid3nt import case
    from trid3nt.assist.codegen import _assign_values, draft
    from trid3nt.assist.source import Source, _bytes, _model_conflict
    from trid3nt.workspace import runs
    from trid3nt.workspace.script_run import input_identity
    from trid3nt.workspace.case import pinned_files
    from trid3nt.workspace.lock import Lock, _held
    from trid3nt.workspace.model import _deck, _form

    c = case(capture.host.root, strict=True)
    template = workflow.name
    path = c.root / "case.py"
    original = _bytes(path)
    source = Source(path, original, original) if original is not None else None
    if source is not None and (owner := source.owner()) is not None and owner != template:
        _model_conflict()
    capture.managed = True
    model = c.model(template)
    pins = {}
    if source is None or capture.wire:
        entered = {name: value for name, value in capture.wire.items() if value is not None}
        preliminary = await workflow.filled(entered)
        if preliminary.env is None:
            production(preliminary)
        lock = Lock(c.root)
        form = _form(preliminary, strict=True)
        values, choices, pins = await asyncio.to_thread(
            capture.host.declarations, lock, capture, Deck(preliminary), form.choices)
        lock.save()
        if source is None:
            source = draft(model, values, replace(form, choices=choices))
        else:
            model = source.model(template)
            source.revise(model, _assign_values(model, {name: value for name, value in values.items()
                                                        if value is not None}))
        for name, coverage in form.coverage.items():
            traces = choices.get(name, ())
            if coverage.shortfall is not None and len(traces) == 1 and name not in model._chains:
                source.declare_fetch(name, workflow.input(name).data_class, traces[0])

    recipe = source.recipe
    pending = source
    prepared = None
    from trid3nt.settings import setting

    async def abandon() -> None:
        nonlocal prepared
        if prepared is None:
            return
        deck, staged, reviewed = prepared
        prepared = None
        await asyncio.to_thread(discard_run, deck.run_id, deck.prefix, stem=workflow.engine)
        with Lock.edited(c.root) as lock:
            row = lock.data["models"].get(template, {})
            if row.get("model") == reviewed.model and (row.get("deck") or {}).get("sha256") == staged.sha256:
                row["deck"] = None

    async def plan() -> list[str]:
        """Plan the script and stage its deck -> the lines the run gate shows."""
        nonlocal prepared, pending
        for _attempt in range(int(setting("MAX_ROUNDS"))):
            current = _bytes(path)
            source, pending = pending, None
            if source is None:
                if current is None:
                    raise DeclarationError("Restore case.py and plan it again.", error_code="CASE_SCRIPT_REQUIRED")
                source = Source(path, current, recipe)
            model = source.model(template)
            model._taken.update(pins)
            result = await model._run(plan=True, source=source)
            if result.code:
                short = next((report.shortfall for report in result.form.coverage.values()
                              if report.shortfall is not None and report.shortfall.code == result.code
                              and report.shortfall.repairs), None)
                if short is not None:
                    planned = _bytes(path)
                    if planned is None:
                        raise DeclarationError("Restore case.py and plan it again.", error_code="CASE_SCRIPT_REQUIRED")
                    editable = Source(path, planned, recipe)
                    if editable.model(template).version != model.version:
                        raise DeclarationError("case.py changed during planning.", error_code="CASE_SCRIPT_CHANGED")
                    await review_coverage(model, editable, short)
                    continue
                raise DeclarationError(result.sentence, error_code=result.code)
            staged = result.form.deck
            if staged is None or model._written is None:
                raise DeclarationError("The run requires a checked deck.", error_code="CODEGEN_DECK_MISSING")
            deck = model._written.deck
            try:
                script_bytes = _bytes(path)
                if script_bytes != source.body:
                    if script_bytes is None:
                        continue
                    source = Source(path, script_bytes, recipe)
                    if source.model(template).version != model.version:
                        continue
                lock = Lock(c.root)
                files = pinned_files(lock)
                reviewed = Reviewed(source.body, lock.path.read_bytes(), model.version, input_identity(lock, template),
                                    staged.sha256, files)
                prepared = deck, staged, reviewed
                return [f"{name} = {verdict.value}" for name, verdict in deck.state.inputs.items()
                        if isinstance(verdict.value, (int, float, str, bool))]
            finally:
                if prepared is None:
                    await asyncio.to_thread(discard_run, deck.run_id, deck.prefix, stem=workflow.engine)
        raise DeclarationError("The case changed while it was being planned.", error_code="CASE_REVIEW_EXHAUSTED")

    async def unchanged() -> bool:
        """Whether case.py, its lock and the staged deck are still what the gate was asked about."""
        deck, staged, reviewed = prepared

        def still_reviewed() -> bool:
            with _held(c.root):
                return (_bytes(path) == reviewed.source
                        and _bytes(c.root / "trid3nt.lock") == reviewed.lock
                        and _deck(c.root, deck.staged["inputs"])
                        == {"sha256": reviewed.deck_sha256, "files": dict(staged.files)})

        from botocore.exceptions import ClientError

        try:
            return await asyncio.to_thread(still_reviewed)
        except (OSError, ClientError):
            return False

    try:
        for _attempt in range(int(setting("MAX_ROUNDS"))):
            details = await plan()
            await confirm_run(f"Run {template}?", details=details)
            if not await unchanged():
                await abandon()
                continue
            deck, _staged, reviewed = prepared
            capture.reviewed = reviewed
            try:
                await archive(deck)
                runs.close()
                result = await execute(deck)
                return result.value
            except DeclarationError as refused:
                capture.reviewed = None
                if refused.error_code != "SCRIPT_DECK_STALE":
                    raise
                await abandon()
    finally:
        if capture.reviewed is None:
            await abandon()
    raise DeclarationError("The case changed before approval. Run it again.", error_code="CASE_REVIEW_EXHAUSTED")
