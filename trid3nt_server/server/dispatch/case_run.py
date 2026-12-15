"""Chat ``run`` and ``wait``: the open case's case.py planned, asked once, snapshotted and started under the runner."""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

from trid3nt_contracts.tool_registry import AtomicToolMetadata

from trid3nt.errors import DeclarationError
from trid3nt.render.emission import _CURRENT_EMITTER, current_turn_case
from trid3nt.tools import register_tool

logger = logging.getLogger(__name__)

#: run_id -> the daemon task holding that run; a finished run's task stays until its ``wait`` collects it.
_RUNS: dict[str, asyncio.Task] = {}


@dataclass(frozen=True)
class Reviewed:
    """Exact case bytes and staged identity the run gate approved."""

    source: bytes
    lock: bytes
    model: str
    inputs_sha256: str
    deck_sha256: str
    files: Mapping[str, str]

    @property
    def script_sha256(self) -> str:
        return hashlib.sha256(self.source).hexdigest()


def _root() -> Path:
    from .case_script import case_root

    root = case_root(current_turn_case())
    if root is None:
        raise DeclarationError("Open a case to run it.", error_code="CASE_SCRIPT_REQUIRED")
    return root


async def run_case(state: Any) -> str:
    """Plan the case's case.py, ask the run gate, start the run -> the text naming its run id.

    ``state`` is the session whose turn calls it: it supplies the emitter the run's cards and layers reach the map by."""
    from trid3nt_server.server.session.case_state import _turn_case_id
    from trid3nt.render.emission import bind_turn_case

    bind_turn_case(_turn_case_id(state))
    token = _CURRENT_EMITTER.set(state.emitter)
    try:
        return await _start()
    finally:
        _CURRENT_EMITTER.reset(token)


async def _start() -> str:
    from trid3nt import case
    from trid3nt.assist.pick import _plan_settings
    from trid3nt.assist.source import Source, _bytes
    from trid3nt.inputs.review import confirm_run
    from trid3nt.settings import setting
    from trid3nt.solver.staging import discard_run
    from trid3nt.workspace.case import pinned_files
    from trid3nt.workspace.lock import Lock, _held
    from trid3nt.workspace.model import _deck
    from trid3nt.workspace.script_run import input_identity

    c = case(_root(), strict=True)
    path = c.root / "case.py"
    prepared: list[Any] = []

    async def abandon() -> None:
        if not prepared:
            return
        deck, staged, reviewed, key = prepared.pop()
        await asyncio.to_thread(discard_run, deck.run_id, deck.prefix, stem=deck.state.workflow.engine)
        with Lock.edited(c.root) as lock:
            row = lock.data["models"].get(key, {})
            if row.get("model") == reviewed.model and (row.get("deck") or {}).get("sha256") == staged.sha256:
                row["deck"] = None

    async def plan() -> list[str]:
        """Plan case.py and stage its deck -> the lines the run gate shows."""
        for _attempt in range(int(setting("MAX_ROUNDS"))):
            current = _bytes(path)
            if current is None:
                raise DeclarationError("The case holds no case.py: pick a model into it first.",
                                       error_code="CASE_SCRIPT_REQUIRED")
            source = Source(path, current, current)
            model = source.model()
            result = await model._run(plan=True, settings=_plan_settings(source), source=source)
            if result.code:
                raise DeclarationError(f"{result.sentence}\n{result.form!r}" if result.form is not None
                                       else result.sentence, error_code=result.code)
            staged = result.form.deck
            if staged is None or model._written is None:
                raise DeclarationError("The run requires a checked deck.", error_code="CODEGEN_DECK_MISSING")
            deck, key = model._written.deck, model._template.key
            kept = False
            try:
                body = _bytes(path)
                if body != source.body:
                    if body is None:
                        continue
                    if Source(path, body, body).model().version != model.version:
                        continue
                    source = Source(path, body, body)
                lock = Lock(c.root)
                reviewed = Reviewed(source.body, lock.path.read_bytes(), model.version, input_identity(lock, key),
                                    staged.sha256, pinned_files(lock))
                prepared.append((deck, staged, reviewed, key))
                kept = True
                return [f"{name} = {verdict.value}" for name, verdict in deck.state.inputs.items()
                        if isinstance(verdict.value, (int, float, str, bool))]
            finally:
                if not kept:
                    await asyncio.to_thread(discard_run, deck.run_id, deck.prefix, stem=deck.state.workflow.engine)
        raise DeclarationError("The case changed while it was being planned.", error_code="CASE_REVIEW_EXHAUSTED")

    async def unchanged() -> bool:
        """Whether case.py, its lock and the staged deck are still what the gate was asked about."""
        deck, staged, reviewed, _key = prepared[-1]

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

    started = False
    try:
        for _attempt in range(int(setting("MAX_ROUNDS"))):
            details = await plan()
            deck, _staged, reviewed, key = prepared[-1]
            await confirm_run(f"Run {key}?", details=details)
            if not await unchanged():
                await abandon()
                continue
            from .case_script import publish_reviewed
            from .script_child import run

            try:
                script, receipt = await asyncio.to_thread(publish_reviewed, c.root, reviewed, deck)
            except DeclarationError as refused:
                if refused.error_code != "SCRIPT_DECK_STALE":
                    raise
                await abandon()
                continue
            task = asyncio.create_task(run(script, deck, receipt))
            task.add_done_callback(lambda done: done.cancelled() or done.exception())
            _RUNS[deck.run_id] = task
            started = True
            logger.info("run %s started from case.py of %s", deck.run_id, c.name)
            return (f"Run {deck.run_id} started. Call wait with run_id {deck.run_id} to follow it to its end; "
                    "its layers reach the map as they are produced.")
    finally:
        if not started:
            await abandon()
    raise DeclarationError("The case changed before approval. Run it again.", error_code="CASE_REVIEW_EXHAUSTED")


def _text(run_id: str, record: Mapping[str, Any]) -> str:
    lines = [f"Run {run_id} complete."]
    for row in record.get("outputs") or ():
        lines.append(f"- {row.get('name')} ({row.get('layer_type')}) handle {row.get('layer_id')}")
    return "\n".join(lines)


async def wait_case(run_id: str) -> str:
    """Block until the run ends -> its Result text; a stop of the wait stops the run."""
    from trid3nt.workspace.runner import finished

    task = _RUNS.get(run_id)
    if task is None:
        value, record = await asyncio.to_thread(finished, _root(), run_id)
        if not record and value is None:
            raise DeclarationError(f"The case holds no run {run_id} that is under way or complete.",
                                   error_code="RUN_NOT_FOUND")
        return _text(run_id, record)
    try:
        executed = await asyncio.shield(task)
    except asyncio.CancelledError:
        task.cancel()
        with contextlib.suppress(BaseException):
            await task
        _RUNS.pop(run_id, None)
        raise
    except BaseException:
        _RUNS.pop(run_id, None)
        raise
    _RUNS.pop(run_id, None)
    return _text(run_id, executed.record or {})


_RUN_METADATA = AtomicToolMetadata(name="run", ttl_class="live-no-cache", source_class="solver_dispatch")
_WAIT_METADATA = AtomicToolMetadata(name="wait", ttl_class="live-no-cache", source_class="solver_dispatch")


@register_tool(_RUN_METADATA)
async def run(**_extra_ignored: Any) -> str:
    """Run the open case's case.py: plan it, ask the person once (yes/no; AUTO answers yes), then start the solve.

    Use this when: the plan after your last pick lists every slot resolved and the model is ready to solve.
    Do NOT use this to preview a choice: every pick already plans.

    Takes no arguments: what runs is exactly the case.py on disk, so a value or a source is changed with pick, never
    here. Returns the run id as soon as the run has started; follow it to its end with wait. A plan that still has an
    open slot refuses with the checklist instead of starting."""
    return await _start()


@register_tool(_WAIT_METADATA)
async def wait(run_id: str, **_extra_ignored: Any) -> str:
    """Wait for a started run to end -> its Result: the run id and the layers it published.

    Use this when: run returned a run id and the answer needs the finished run. Params: ``run_id`` from run.
    Stopping the wait (the user's cancel) stops the run. A refused or failed run raises its typed error."""
    return await wait_case(run_id)
