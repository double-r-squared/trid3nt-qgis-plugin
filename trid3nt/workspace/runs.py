"""The run log: one ``runs/<run_id>/log.jsonl`` per run, a ``RunEvent`` per line, written by whatever runs it.

The log is always written and never filtered; the printer reads the same events and shows those at or below the
VERBOSE setting. A log opened before its run has an id holds its events until ``name`` gives it one.
"""

from __future__ import annotations

import contextvars
import logging
import threading
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterator

from trid3nt.errors import DeclarationError

from .run_messages import LEVELS, RunEvent

logger = logging.getLogger("trid3nt.workspace.runs")

__all__ = ["RunLog", "Runs", "close", "logging_run", "name", "record", "say", "show", "submit"]

#: Seconds the writer waits after a write, so a burst of events lands as one object.
_COALESCE_S = 0.5

_LOG: contextvars.ContextVar["RunLog | None"] = contextvars.ContextVar("trid3nt_run_log", default=None)
_PRINT: contextvars.ContextVar[bool] = contextvars.ContextVar("trid3nt_run_print", default=False)


class RunLog:
    """The events of one run, written whole to its ``log.jsonl`` by a thread of their own; a run that has no id yet
    holds them in memory, and one that already has a log continues it."""

    def __init__(self) -> None:
        self.run_id: str | None = None
        self.closed = False
        self._lines: list[str] = []
        self._noted: set[str] = set()
        self._dirty = False
        self._store: Any = None
        self._bucket = ""
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        #: Where every event is also handed as it is added: a runner's child tells its runner over its channel.
        self.tap: Any = None

    def name(self, run_id: str | None) -> None:
        """Give the log its run: from here it is written, after what the run's log already holds."""
        if not run_id or self.run_id is not None or self.closed:
            return
        from trid3nt.store import objects as storage

        try:
            self._store, self._bucket = storage.client(), storage.runs_bucket()
            held = _stored(self._store, self._bucket, run_id)
        except Exception as exc:  # noqa: BLE001 - a log never fails the run it records
            logger.warning("run %s: log not written (%s)", run_id, exc)
            held = []
        with self._lock:
            self.run_id = run_id
            self._lines[:0] = held
            self._dirty = self._store is not None
        if self._store is not None:
            self._thread = threading.Thread(target=self._drain, name=f"run-log-{run_id}", daemon=True)
            self._thread.start()
            self._wake.set()

    def add(self, line: str) -> None:
        with self._lock:
            self._lines.append(line)
            self._dirty = True
        self._wake.set()

    def held(self) -> list[str]:
        """The lines a log that has no run yet holds, for the process that takes the run on to continue."""
        with self._lock:
            return list(self._lines) if self.run_id is None else []

    def hold(self, lines: list[str]) -> None:
        """Begin with ``lines`` another process held before it handed the run on."""
        with self._lock:
            self._lines[:0] = lines
            self._dirty = self._dirty or bool(lines)

    def close(self) -> None:
        """Write what is held and end the writer; later events are dropped."""
        self.closed = True
        self._stop.set()
        self._wake.set()
        if self._thread is not None:
            self._thread.join(timeout=30)
        self._write()
        if self.run_id is None and self._lines:
            logger.debug("run log dropped: no run was named (%d events)", len(self._lines))

    def _drain(self) -> None:
        while not self._stop.is_set():
            self._wake.wait()
            self._wake.clear()
            self._write()
            self._stop.wait(_COALESCE_S)

    def _write(self) -> None:
        if self._store is None or self.run_id is None:
            return
        with self._lock:
            if not self._dirty:
                return
            body = ("\n".join(self._lines) + "\n").encode("utf-8")
            self._dirty = False
        try:
            self._store.put_object(Bucket=self._bucket, Key=f"{self.run_id}/log.jsonl", Body=body,
                                   ContentType="application/x-ndjson")
        except Exception as exc:  # noqa: BLE001 - a log never fails the run it records
            self._dirty = True
            logger.warning("run %s: log not written (%s)", self.run_id, exc)


def _stored(store: Any, bucket: str, run_id: str) -> list[str]:
    """The lines a run's log already holds in the store; none where it holds no log."""
    try:
        body = store.get_object(Bucket=bucket, Key=f"{run_id}/log.jsonl")["Body"]
        with body:
            return body.read().decode("utf-8").splitlines()
    except Exception:  # noqa: BLE001 - no log yet, or none that can be read
        return []


@contextmanager
def logging_run(run_id: str | None = None, *, printer: bool = False) -> Iterator[RunLog]:
    """Open the run log of this task, named by ``run_id`` where it is known; inside an open log it is that log.

    ``printer`` shows the run's events as they happen, as far as VERBOSE says; only a run in the caller's own
    process asks it, as nothing reads what a daemon or a run's child prints."""
    from trid3nt.inputs.review import bind_warnings, unbind_warnings

    held = _LOG.get()
    log = held if held is not None and not held.closed else RunLog()
    token = _LOG.set(log) if log is not held else None
    shown = _PRINT.set(True) if printer else None
    fed = bind_warnings() if token is not None else None
    log.name(run_id)
    try:
        yield log
    finally:
        if fed is not None:
            unbind_warnings(fed)
        if shown is not None:
            _PRINT.reset(shown)
        if token is not None:
            _LOG.reset(token)
            log.close()


def name(run_id: str | None) -> None:
    """Name the open log of this task, where it has none yet."""
    log = _LOG.get()
    if log is not None:
        log.name(run_id)


def close() -> None:
    """Write and end the open log of this task: another process takes the run on from the object."""
    log = _LOG.get()
    if log is not None:
        log.close()


def record(kind: str, *args: Any) -> None:
    """State one event of the run in progress: into its log, and onto the printer where one is open."""
    if _LOG.get() is None and not _PRINT.get():
        return
    try:
        submit(RunEvent.event(kind, *args))
    except Exception as exc:  # noqa: BLE001 - a log never fails the run it records
        logger.warning("run event %s not recorded (%s)", kind, exc)


def submit(event: RunEvent) -> None:
    """Take an event that is already built into the open log and the printer."""
    log = _LOG.get()
    # A fill said again by the launch's restate states each note again; a run says it once.
    if log is not None and event.kind == "note":
        if event.args[0] in log._noted:
            return
        log._noted.add(event.args[0])
    if log is not None and not log.closed:
        log.add(event.model_dump_json())
        if log.tap is not None:
            log.tap(event)
    if _PRINT.get():
        show(event)


def show(event: RunEvent) -> None:
    """Print one event where VERBOSE reaches its level."""
    if LEVELS.get(event.kind, 1) <= _verbose():
        say(event_line(event))


def say(text: str) -> None:
    """Print one line of the run to the person who started or waits on it."""
    print(f"[trid3nt] {text}", flush=True)


def _verbose() -> int:
    from trid3nt.settings.reader import resolve

    try:
        return int(resolve("VERBOSE")[0])
    except Exception:  # noqa: BLE001 - a printer never fails the run it shows
        return 1


def event_line(event: RunEvent) -> str:
    """One event as the line the printer shows."""
    args = event.args
    kind = event.kind
    if kind == "stage-start":
        return f"{args[0]} ..."
    if kind == "stage-end":
        return f"  {args[0]}" + (f" {args[1]}" if len(args) > 1 and args[1] else "")
    if kind == "dispatch":
        return f"dispatch {args[0]} run {args[2].get('run_id', '')} on {args[3]} cores"
    if kind == "terminal":
        return f"solve {(args[0] or {}).get('status', 'cancelled')}"
    if kind == "progress":
        payload = args[0]
        return f"{payload.get('step') or 'solving'} ({payload.get('elapsed_seconds', 0):.0f} s)"
    if kind == "note":
        return str(args[0])
    if kind == "warning":
        return f"warning {args[0]}" + (f": {args[1]}" if len(args) > 1 else "")
    if kind == "refused":
        return f"refused {args[0]}" + (f": {args[1]}" if len(args) > 1 else "")
    return kind


def prune_state(case_root: str | Path, record: dict[str, Any]) -> dict[str, Any]:
    """The segment record about to be written, with the continuation states ``RETENTION`` does not keep deleted
    from the case folder: 0 deletes this segment's own state and drops it from the record, 1 deletes the older
    segments' states of the same model and engine, 2 keeps them all. Only state files are touched, never products;
    a state a later record still names reads back as ``RUN_STATE_GONE``."""
    from trid3nt.settings import setting
    from trid3nt.store.journal import read_records

    mode = int(setting("RETENTION"))
    held = record.get("state")
    if not held or mode >= 2:
        return record
    root = Path(case_root)
    if mode == 0:
        _delete_state(root, held)
        return {key: value for key, value in record.items() if key != "state"}
    for earlier in read_records(root / "runs" / "run_journal.jsonl"):
        if (earlier.get("state") and earlier.get("model") == record.get("model")
                and earlier.get("engine") == record.get("engine")):
            _delete_state(root, earlier["state"])
    return record


def _delete_state(root: Path, held: dict[str, Any]) -> None:
    from trid3nt.store.objects import FileStore, split_object_uri

    uri = str(held.get("uri") or "")
    if uri.startswith("runs/"):
        uri = f"s3://{uri}"
    try:
        _, bucket, key = split_object_uri(uri)
    except Exception:  # noqa: BLE001 - a uri that names no object holds nothing to delete
        return
    if bucket == "runs":
        FileStore(root).path("runs", key).unlink(missing_ok=True)


@dataclass(frozen=True)
class State:
    """A continuation state on its engine's absolute model clock."""

    engine: str
    uri: str
    at_time: float
    run_id: str = ""


@dataclass(frozen=True)
class Run:
    """A recorded segment of this case."""

    record: dict[str, Any]
    root: Path

    def state(self) -> State:
        """The segment's saved continuation state, when the stop permits one."""
        reason = (self.record.get("stop") or {}).get("reason")
        held = self.record.get("state") or {}
        if reason not in {"end", "until_step", "until_time"} or not held.get("uri") or held.get("at_time") is None:
            raise DeclarationError(f"The run has no continuation state for stop reason {reason}.",
                                   error_code="RUN_STATE_UNAVAILABLE")
        from trid3nt.store.objects import FileStore, served_client, split_object_uri

        uri = str(held["uri"])
        if uri.startswith("runs/"):
            uri = f"s3://{uri}"
        try:
            _, bucket, key = split_object_uri(uri)
            client = FileStore(self.root) if bucket == "runs" else served_client()
            client.head_object(Bucket=bucket, Key=key)
        except Exception as exc:  # noqa: BLE001 - the named state is unavailable
            raise DeclarationError(f"The saved state for run {self.record['run_id']} is no longer held.",
                                   error_code="RUN_STATE_GONE") from exc
        return State(str(self.record["engine"]), uri, float(held["at_time"]), str(self.record["run_id"]))


class Runs:
    """The runs of one case directory: each read back from its log, and stopped from outside its script."""

    def __init__(self, root: str | Path) -> None:
        self.root = Path(root)

    def __getitem__(self, index: int | str) -> Run:
        from trid3nt.store.journal import read_records

        records = read_records(self.root / "runs" / "run_journal.jsonl")
        if isinstance(index, str):
            record = next((record for record in reversed(records) if record.get("run_id") == index), None)
            if record is None:
                raise DeclarationError(f"This case has no recorded run {index}.", error_code="RUN_UNKNOWN")
            return Run(record, self.root)
        return Run(records[index], self.root)

    def __iter__(self) -> Iterator[Run]:
        from trid3nt.store.journal import read_records

        return iter([Run(record, self.root) for record in read_records(self.root / "runs" / "run_journal.jsonl")])

    def log(self, run_id: str, level: int = 2) -> list[RunEvent]:
        """The events of ``run_id`` at or below VERBOSE ``level``, in the order they happened (0 the result and
        refusals, 1 with stages, dispatch, warnings and notes, 2 with every progress step); a run with no log refuses."""
        from trid3nt.store.objects import FileStore

        if level not in (0, 1, 2):
            raise DeclarationError(f"a log level is 0, 1 or 2, not {level!r}.", error_code="RUN_LOG_LEVEL")
        path = FileStore(self.root).path("runs", f"{run_id}/log.jsonl")
        if not path.is_file():
            raise DeclarationError(f"the case holds no log for run {run_id}.", error_code="RUN_LOG_MISSING")
        events = (RunEvent.model_validate_json(line) for line in path.read_text("utf-8").splitlines() if line)
        return [event for event in events if LEVELS.get(event.kind, 1) <= level]

    def cancel(self, run_id: str, force: bool = False) -> Any:
        """Stop a run started from plain Python, from outside the script that started it -> how it ended, once it has:
        graceful lets the engine stop itself and keep what it wrote, ``force`` kills its container. A run whose
        runner is gone has its container stopped by name; a run the case never started refuses ``RUN_UNKNOWN``."""
        from .runner import cancel_run

        return cancel_run(self.root, run_id, force=force)
