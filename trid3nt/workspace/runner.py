"""The runner: one process per run that supervises its solve in a child interpreter of its own.

The child runs the reviewed script (a chat run) or the handed deck (an SDK run) and says each event over a private
channel; the runner relays them, bounds the wait by the run's budget and stops the child on a cancel. The daemon and
the remote runner call ``run_child`` in their own process; an SDK run starts its runner detached, so the run outlives
the caller, who waits on the run's lease and log and may re-attach.
"""

from __future__ import annotations

import asyncio
import hashlib
import os
import runpy
import signal
import socket
import sys
from multiprocessing.connection import Connection
from pathlib import Path
from typing import Any

from trid3nt.errors import DeclarationError, DeclarativeError
from trid3nt.mesh.session import _THREAD_VARIABLES
from trid3nt.runtime.script import Executed
from trid3nt.runtime.workflow import RunResult
from trid3nt.solver.solver import DOCKER_KILL_TIMEOUT_S, cancel
from trid3nt.solver.stop import Stopped, finish

from . import runs
from .run_messages import RunEvent, RunInstruction
from .script_run import _ACTIVE, ReviewedRun, ReviewRequest, ReviewResponse

_BOOT = "from trid3nt.workspace.runner import main; main()"


def _refusal(code: str, message: str = "The reviewed script could not finish.") -> DeclarationError:
    return DeclarationError(message, error_code=code)


def main() -> None:
    """Bootstrap the private channel before running the same script a person downloads."""
    descriptor = int(sys.argv[1])
    os.set_inheritable(descriptor, False)
    with Connection(descriptor) as channel:
        handoff = channel.recv()
        if "template" in handoff:
            # An SDK run hands its deck and the template it was filled from, never a script.
            return _solve_handed(channel, handoff)
        instruction = RunInstruction.model_validate(handoff["instruction"])
        active = ReviewedRun(channel, handoff)
        if (pins := handoff.get("remote_inputs")) is not None:
            from trid3nt.workspace.run_store import bind_verified_store

            bind_verified_store(pins, Path(handoff["store"]), Path.cwd())
        elif store := handoff.get("store"):
            from trid3nt.store import objects

            objects.bind_store(objects.FileStore(store))
        _ACTIVE.set(active)
        from trid3nt.mesh.session import _limit_to_cores

        _limit_to_cores(active.handoff["cores"])
        with runs.logging_run(instruction.run_id):
            _run_script(active, instruction)


def _run_script(active: ReviewedRun, instruction: RunInstruction) -> None:
    try:
        receipt = active.handoff["receipt"]
        if expected := receipt.get("script_sha256"):
            path = Path(instruction.script).resolve()
            body = path.read_bytes()
            if hashlib.sha256(body).hexdigest() != expected:
                raise _refusal("SCRIPT_DECK_STALE")
            active.verify_inputs(path.parent)
            exec(compile(body, str(path), "exec"), {"__name__": "__main__", "__file__": str(path)})  # noqa: S102
        else:
            runpy.run_path(instruction.script, run_name="__main__")
    except Stopped as stop:
        active.event("stopped", stop.value, stop.why, active.record)
    except DeclarativeError as exc:
        args = (str(exc),) if exc.error_code == "ENGINE_IMAGE_MISSING" else ()
        active.event("refused", exc.error_code, *args)
    except Exception as exc:
        if not getattr(exc, "error_code", None):
            raise
        active.event("refused", exc.error_code, str(exc))
    except SystemExit as exc:
        if active.failure is not None:
            active.event("refused", *active.failure)
        else:
            active.event("refused", str(exc.code))
    else:
        active.event("complete", active.value, active.record)


async def _stop(process: Any, reader: Any, relay: Any, run_id: str) -> Stopped | None:
    relay.cancel_review()
    run_id = relay.run_id or run_id
    ended = await _end(process, reader, run_id, cancelling=relay.cancelling)
    if ended is not None and ended[0] == "stopped":
        _, value, reason, record = ended
        if record is not None:
            await relay.publish(record)
        return Stopped(RunResult(value=value), value, reason, recorded=True)
    if ended is None:
        await asyncio.to_thread(cancel, relay.run_id or run_id, force=True, reason="SCRIPT_CHILD_STOPPED")
    await relay.abort("SCRIPT_CHILD_STOPPED", cancelled=True)
    return None


async def _messages(channel: Connection, process: Any, relay: Any, handoff: dict) -> Any:
    await asyncio.to_thread(channel.send, handoff)
    result = None
    while True:
        try:
            kind, *args = RunEvent.model_validate(await asyncio.to_thread(channel.recv)).unpack()
        except EOFError:
            break
        if kind == "review":
            request = ReviewRequest.model_validate(args[0])
            relay.review = asyncio.create_task(relay.answer(request))
            try:
                outcome = await relay.review
            except asyncio.CancelledError:
                outcome = ReviewResponse(id=request.id, proceed=False, entries=request.entries,
                                         params=request.params, cancelled=True).outcome()
            finally:
                relay.review = None
            response = ReviewResponse.from_outcome(request.id, outcome)
            await asyncio.to_thread(channel.send, response.model_dump(mode="json"))
            continue
        found = await relay.event(kind, *args)
        if found is not None:
            result = found
    if await process.wait() != 0:
        return None
    return result


def _signal(process: Any, number: int) -> None:
    if process.returncode is None:
        try:
            os.killpg(process.pid, number)
        except ProcessLookupError:
            pass


async def _end(process: Any, reader: Any, run_id: str, *,
               cancelling: asyncio.Event | None = None, signum: int = signal.SIGTERM) -> Any:
    """Bound the wait for native cancellation to start. Let it collect partial products once it has started."""
    _signal(process, signum)
    acknowledgment = None
    try:
        if cancelling is not None:
            acknowledgment = asyncio.create_task(cancelling.wait())
            ready, _ = await asyncio.wait((reader, acknowledgment), timeout=DOCKER_KILL_TIMEOUT_S,
                                          return_when=asyncio.FIRST_COMPLETED)
            if ready:
                return await reader
            raise TimeoutError
        return await asyncio.wait_for(asyncio.shield(reader), DOCKER_KILL_TIMEOUT_S)
    except Exception:  # noqa: BLE001 - broken relay or expired cleanup requires a hard stop
        _signal(process, signal.SIGKILL)
        await process.wait()
        await asyncio.to_thread(cancel, run_id, force=True, reason="SCRIPT_CHILD_KILLED")
        try:
            await reader
        except Exception:  # noqa: BLE001 - the owner already handles the failed relay
            pass
        return None
    finally:
        if acknowledgment is not None:
            acknowledgment.cancel()


async def run_child(path: Path, handoff: dict, relay: Any, run_id: str, budget: float | None) -> Executed:
    ours, theirs = socket.socketpair()
    env = {**os.environ, **dict.fromkeys(_THREAD_VARIABLES, str(handoff["cores"]))}
    if handoff.get("remote_inputs") is not None:
        from trid3nt.credentials.resolver import REMOTE_RUNNER_TOKEN_ENV

        env.pop(REMOTE_RUNNER_TOKEN_ENV, None)
    with ours, theirs, Connection(ours.detach()) as channel:
        try:
            process = await asyncio.create_subprocess_exec(
                sys.executable, "-c", _BOOT, str(theirs.fileno()),
                cwd=path.parent, env=env, pass_fds=(theirs.fileno(),), start_new_session=True)
        except OSError as exc:
            raise _refusal("SCRIPT_CHILD_START_FAILED") from exc
        theirs.close()
        reader = asyncio.create_task(_messages(channel, process, relay, handoff))
        try:
            ended = await asyncio.wait_for(asyncio.shield(reader), budget)
        except asyncio.CancelledError:
            stopped = await finish(_stop(process, reader, relay, run_id))
            if stopped is not None:
                raise stopped from None
            raise
        except TimeoutError:
            relay.cancel_review()
            ended = await finish(_end(process, reader, relay.run_id or run_id, signum=signal.SIGUSR1))
            if ended is not None and ended[0] == "stopped":
                _, value, why, record = ended
                if record is not None:
                    await relay.publish(record)
                raise Stopped(RunResult(value=value), value, why, recorded=record is not None,
                              reason="time_limit", stop=(record or {}).get("stop")) from None
            await relay.abort("SCRIPT_TIME_BUDGET", cancelled=False)
            raise _refusal("SCRIPT_TIME_BUDGET") from None
        except Exception as exc:  # noqa: BLE001 - reap the child even when the relay fails
            await finish(_end(process, reader, relay.run_id or run_id))
            await relay.abort("SCRIPT_CHILD_DIED", cancelled=False)
            raise _refusal("SCRIPT_CHILD_DIED") from exc
    if ended is None:
        await asyncio.to_thread(cancel, relay.run_id or run_id, force=True, reason="SCRIPT_CHILD_DIED")
        await relay.abort("SCRIPT_CHILD_DIED", cancelled=False)
        raise _refusal("SCRIPT_CHILD_DIED")
    if ended[0] == "refused":
        await relay.abort(ended[1], cancelled=False)
        raise _refusal(*ended[1:])
    _, value, record = ended
    if not record or not relay.checked:
        raise _refusal("SCRIPT_RECORD_MISSING")
    await relay.publish(record)
    return Executed(value, record)


_SERVE = "from trid3nt.workspace.runner import serve; serve()"

#: Seconds between two beats: the runner's on its lease, and the waiter's where the run is EPHEMERAL.
BEAT_S = 2.0

#: Seconds between two reads of a waited run's lease and log.
_POLL_S = 0.5

#: Seconds a lease that names no live pid yet stands as starting before its run counts as never started.
_START_S = 60.0

#: The lease states of a run that is still under way.
_UNDER_WAY = ("starting", "running")


class Lease:
    """``runs/<run_id>/runner.json`` of one SDK run: the runner's pid and beat, the model version and deck sha256 it
    solves, whether it is ephemeral, and once it ends its status (``complete``, ``refused``, ``stopped``, ``died``)
    with the code and sentence it ended on."""

    def __init__(self, root: str | Path, run_id: str) -> None:
        self.root = Path(root)
        self.run_id = run_id
        self.path = self.root / "runs" / run_id / "runner.json"

    def read(self) -> dict[str, Any] | None:
        import json

        try:
            return json.loads(self.path.read_text(encoding="utf-8"))
        except (FileNotFoundError, ValueError):
            return None

    def write(self, **fields: Any) -> None:
        import json

        self.path.parent.mkdir(parents=True, exist_ok=True)
        held = {**(self.read() or {}), **fields}
        part = self.path.with_name(f".{self.path.name}.part")
        part.write_text(json.dumps(held, sort_keys=True), encoding="utf-8")
        part.replace(self.path)

    def live(self, process: Any = None) -> bool:
        """Whether the run is still under way: its runner's process is up and beating."""
        import time

        held = self.read() or {}
        if held.get("status") not in _UNDER_WAY:
            return False
        if process is not None:
            return process.poll() is None
        pid = held.get("pid")
        if pid is None:
            return held.get("status") == "starting" and time.time() - float(held.get("beat") or 0) < _START_S
        try:
            os.kill(int(pid), 0)
        except (ProcessLookupError, PermissionError):
            return False
        return time.time() - float(held.get("beat") or 0) < 5 * BEAT_S

    def beat_caller(self) -> None:
        """The waiter's beat: an EPHEMERAL run stops once these stop."""
        beat = self.path.with_name("caller.beat")
        beat.parent.mkdir(parents=True, exist_ok=True)
        beat.touch()

    def caller_quiet(self) -> float:
        """Seconds since the waiter last beat."""
        import time

        try:
            return time.time() - self.path.with_name("caller.beat").stat().st_mtime
        except FileNotFoundError:
            return float("inf")

    def ask(self, reason: str, *, force: bool = False) -> None:
        """Ask the run to stop for ``reason``: its child stops the container with this reason and strength."""
        import json

        asked = self.path.with_name("cancel.json")
        asked.parent.mkdir(parents=True, exist_ok=True)
        asked.write_text(json.dumps({"reason": reason, "force": force}), encoding="utf-8")

    def asked(self) -> tuple[str, bool]:
        import json

        try:
            held = json.loads(self.path.with_name("cancel.json").read_text(encoding="utf-8"))
        except (FileNotFoundError, ValueError):
            return "USER_STOP", False
        return str(held.get("reason") or "USER_STOP"), bool(held.get("force"))


def _handoff_path(root: Path, run_id: str) -> Path:
    return root / "cache" / "runner" / f"{run_id}.handoff"


def start(handoff: dict[str, Any]) -> Any:
    """Start the runner of one SDK run in a session of its own, so the run outlives its caller -> its process.
    The handoff is held under the case's cache until the runner reads it."""
    import pickle
    import time

    root, run_id = Path(handoff["root"]), handoff["run_id"]
    held = _handoff_path(root, run_id)
    held.parent.mkdir(parents=True, exist_ok=True)
    held.write_bytes(pickle.dumps(handoff, protocol=pickle.HIGHEST_PROTOCOL))
    lease = Lease(root, run_id)
    lease.write(status="starting", pid=None, beat=time.time(), model=handoff["model"], deck=handoff["deck_sha256"],
                ephemeral=handoff["ephemeral"], settings_id=handoff.get("settings_id"))
    if handoff["ephemeral"]:
        lease.beat_caller()
    return _spawn(root, run_id)


def _spawn(root: Path, run_id: str) -> Any:
    import subprocess

    out = root / "cache" / "runner" / f"{run_id}.out"
    with out.open("ab") as written:
        return subprocess.Popen(  # noqa: S603 - this interpreter, argv list
            [sys.executable, "-c", _SERVE, str(root), run_id], cwd=root, stdin=subprocess.DEVNULL,
            stdout=written, stderr=subprocess.STDOUT, start_new_session=True, close_fds=True)


def serve() -> None:
    """The runner process of one SDK run: ``argv`` names the case root and the run."""
    _serve(Path(sys.argv[1]), sys.argv[2])


def _serve(root: Path, run_id: str, supervise: Any = None) -> None:
    import pickle
    import threading
    import time

    lease = Lease(root, run_id)
    held = _handoff_path(root, run_id)
    try:
        handoff = pickle.loads(held.read_bytes())
    except (OSError, pickle.PickleError, EOFError):
        lease.write(status="died", code="RUNNER_HANDOFF_MISSING", sentence="The runner found no run to supervise.")
        return
    held.unlink(missing_ok=True)
    lease.write(status="running", pid=os.getpid(), beat=time.time())
    done = threading.Event()
    outcome: dict[str, Any] = {"status": "died", "code": "RUNNER_DIED", "sentence": "The runner ended unexpectedly."}
    try:
        outcome = asyncio.run(_supervised(lease, handoff, supervise or _child, done))
    finally:
        done.set()
        lease.write(**outcome, beat=time.time())


async def _supervised(lease: Lease, handoff: dict[str, Any], supervise: Any, done: Any) -> dict[str, Any]:
    """The run under its runner: beaten on its lease, bounded by its budget, stopped on SIGTERM or a lapsed waiter."""
    import threading

    from trid3nt.runtime.errors import said

    loop = asyncio.get_running_loop()
    task = asyncio.current_task()

    def stop(reason: str | None = None) -> None:
        if reason is not None:
            lease.ask(reason)
        loop.call_soon_threadsafe(task.cancel)

    main = threading.current_thread() is threading.main_thread()
    if main:
        loop.add_signal_handler(signal.SIGTERM, task.cancel)
    beating = threading.Thread(target=_beat, args=(lease, handoff, done, stop), name=f"runner-beat-{lease.run_id}",
                               daemon=True)
    beating.start()
    budget = handoff.get("budget")
    timer = loop.call_later(budget, stop, "SCRIPT_TIME_BUDGET") if budget else None
    try:
        executed = await supervise(lease.root, handoff)
        record = executed.record or {}
        return {"status": "complete", "run": record.get("run_id") or lease.run_id}
    except Stopped as stopped:
        return {"status": "stopped", "code": lease.asked()[0], "sentence": stopped.why}
    except asyncio.CancelledError:
        return {"status": "stopped", "code": lease.asked()[0], "sentence": "stopped with nothing of the run recorded"}
    except DeclarativeError as refused:
        return {"status": "refused", "code": refused.error_code, "sentence": said(refused)}
    finally:
        if timer is not None:
            timer.cancel()
        done.set()
        # The beat writes the lease too: it ends before the runner writes how the run ended.
        beating.join(2 * BEAT_S)
        if main:
            loop.remove_signal_handler(signal.SIGTERM)


def _beat(lease: Lease, handoff: dict[str, Any], done: Any, stop: Any) -> None:
    import time

    lapse = int(handoff.get("beats") or 1) * BEAT_S
    while not done.wait(BEAT_S):
        lease.write(beat=time.time())
        if handoff.get("ephemeral") and lease.caller_quiet() > lapse:
            stop("ephemeral_lapsed")
            return


async def _child(root: Path, handoff: dict[str, Any]) -> Executed:
    from .lock import LOCK_FILENAME

    return await run_child(root / LOCK_FILENAME, handoff, _Watch(), handoff["run_id"], None)


class _Watch:
    """What a runner hears from its SDK child: the container's name, a stop under way, and the run's ending."""

    def __init__(self) -> None:
        self.run_id: str | None = None
        self.cancelling = asyncio.Event()
        self.checked = True
        self.review: asyncio.Task | None = None

    async def event(self, kind: str, *args: Any) -> Any:
        if kind == "dispatch":
            self.run_id = getattr(args[2], "run_id", self.run_id)
        elif kind == "terminal" and args[0] is None:
            self.cancelling.set()
        elif kind in {"complete", "stopped", "refused"}:
            return (kind, *args)
        return None

    async def answer(self, request: ReviewRequest) -> Any:
        from trid3nt.inputs.review import gate_input_review, unattended

        with unattended():
            return await gate_input_review(tool_name=request.tool_name, entries=request.entries,
                                           params=request.params, mode=request.mode)

    def cancel_review(self) -> None:
        if self.review is not None:
            self.review.cancel()

    async def publish(self, record: dict) -> None:
        return None

    async def abort(self, code: str, cancelled: bool) -> None:
        return None


def _solve_handed(channel: Connection, handoff: dict[str, Any]) -> None:
    from trid3nt.mesh.session import _limit_to_cores

    def tell(event: RunEvent) -> None:
        # The value of an ending stays in the log; the runner reads only how the run ended.
        if event.kind in {"complete", "stopped"}:
            event = event.model_copy(update={"args": [None, *event.args[1:]]})
        channel.send(event.model_dump(mode="json"))

    _limit_to_cores(handoff["cores"])
    asyncio.run(solve(handoff, tell))


async def solve(handoff: dict[str, Any], tell: Any) -> None:
    """Solve the deck an SDK run handed over, in its case, under its settings; every event goes to the run's log and
    to ``tell``, ending with ``complete``, ``refused`` or ``stopped``."""
    from trid3nt.inputs.coverage import strictness
    from trid3nt.inputs.review import unattended
    from trid3nt.render.emission import bind_turn_case

    from .case import Case
    from .model import Model, _executed
    from .script_run import load_deck

    case = Case(handoff["root"])
    template = handoff["template"]
    workflow = case._pinned(template)
    if configuration := handoff.get("configuration"):
        from trid3nt.inputs.link_values import restore_scientific

        model = Model(case, workflow, restore_scientific(configuration["inputs"], case), template=template)
        model._restore_configuration(configuration)
        workflow = model._workflow
    deck = load_deck(handoff["deck"], workflow)
    deck.state.settings = handoff["settings"]
    bind_turn_case(case.name)
    named = handoff["run_id"] if handoff.get("staged") else None
    with case.bound(), unattended(), strictness(handoff["strict"]), runs.logging_run(named) as log, \
            _stoppable(case.root, handoff["run_id"]):
        log.hold(handoff.get("log") or [])
        log.tap = tell
        await _executed(case, handoff["template"].key, handoff["named"], deck)


def _stoppable(root: Path, run_id: str) -> Any:
    """On SIGTERM the run stops with the reason and strength its lease was asked; outside the main thread, no handler."""
    import threading
    from contextlib import contextmanager

    from trid3nt.solver.solver import ask_cancel

    @contextmanager
    def held() -> Any:
        if threading.current_thread() is not threading.main_thread():
            yield
            return
        loop = asyncio.get_running_loop()
        task = asyncio.current_task()

        def stop() -> None:
            reason, force = Lease(root, run_id).asked()
            ask_cancel(reason, force=force)
            task.cancel()

        loop.add_signal_handler(signal.SIGTERM, stop)
        try:
            yield
        finally:
            loop.remove_signal_handler(signal.SIGTERM)

    return held()


async def wait(root: Path, run_id: str, *, process: Any = None, shown: int = 0) -> dict[str, Any]:
    """Wait on an SDK run's lease to its end, beating it where the run is ephemeral and printing its log's new
    events as far as VERBOSE says -> the lease as it ended. A cancel of the wait stops waiting, never the run."""
    lease = Lease(root, run_id)
    log = root / "runs" / run_id / "log.jsonl"
    ephemeral = bool((lease.read() or {}).get("ephemeral"))
    try:
        while True:
            if ephemeral:
                lease.beat_caller()
            shown = _shown(log, shown)
            held = lease.read() or {}
            if held.get("status") not in _UNDER_WAY:
                break
            if not lease.live(process):
                held = lease.read() or {}
                if held.get("status") in _UNDER_WAY:
                    lease.write(status="died", code="RUNNER_DIED",
                                sentence=f"The run's runner ended without an outcome; cache/runner/{run_id}.out "
                                         "holds what it printed.")
                    held = lease.read() or {}
                break
            await asyncio.sleep(_POLL_S)
    except asyncio.CancelledError:
        runs.say(f"stopped waiting on run {run_id}; it goes on: m.run() again re-attaches, and "
                 f"case.runs.cancel({run_id!r}) stops it")
        raise
    _shown(log, shown)
    if held.get("run") and held["run"] != run_id and not log.is_file():
        _shown(root / "runs" / held["run"] / "log.jsonl", shown)
    return held


def _lines(log: Path) -> list[str]:
    try:
        return [line for line in log.read_text(encoding="utf-8").splitlines() if line]
    except FileNotFoundError:
        return []


def _shown(log: Path, shown: int) -> int:
    """Print the log's events past the first ``shown`` -> how many it holds now."""
    lines = _lines(log)
    for line in lines[shown:]:
        try:
            runs.show(RunEvent.model_validate_json(line))
        except ValueError:
            continue
    return len(lines)


def finished(root: Path, run_id: str) -> tuple[Any, dict[str, Any]]:
    """The value and record a complete run's log ends on; a value of a kind the log cannot carry reads ``None``."""
    for line in reversed(_lines(root / "runs" / run_id / "log.jsonl")):
        event = RunEvent.model_validate_json(line)
        if event.kind != "complete":
            continue
        try:
            _, value, record = event.unpack()
        except Exception:  # noqa: BLE001 - a value the log holds but no type reads back stays as the log holds it
            value, record = event.args[0], event.args[1]
        return value, dict(record or {})
    return None, {}


def ran_before(root: Path, version: str, deck: str | None, settings_id: str | None = None) -> Lease | None:
    """Find the newest completed or live run with this model, deck and explicit run settings."""
    if deck is None:
        return None
    for path in sorted((root / "runs").glob("*/runner.json"), reverse=True):
        lease = Lease(root, path.parent.name)
        held = lease.read() or {}
        if held.get("model") != version or held.get("deck") != deck or held.get("settings_id") != settings_id:
            continue
        if held.get("status") == "complete" or lease.live():
            return lease
    return None


def cancel_run(root: Path, run_id: str, *, force: bool = False, reason: str = "USER_STOP") -> Any:
    """Stop an SDK run from outside the script that started it -> its ``Cancelled`` once it has ended.
    A run whose runner is gone has its container stopped by name."""
    import json
    import time

    from trid3nt.solver.solver import GRACEFUL_STOP_S
    from trid3nt.solver.stop import Cancelled

    lease = Lease(root, run_id)
    held = lease.read()
    if held is None:
        raise DeclarationError(f"the case holds no run {run_id} started from plain Python.",
                               error_code="RUN_UNKNOWN")
    if not lease.live():
        return cancel(run_id, force=force, reason=reason)
    lease.ask(reason, force=force)
    if held.get("pid"):
        os.kill(int(held["pid"]), signal.SIGTERM)
    deadline = time.monotonic() + GRACEFUL_STOP_S + 3 * DOCKER_KILL_TIMEOUT_S
    while lease.live() and time.monotonic() < deadline:
        time.sleep(_POLL_S)
    try:
        done = json.loads((root / "runs" / run_id / "completion.json").read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        done = {}
    strength = done.get("cancel_strength") or ("forced" if force else "graceful")
    return Cancelled(run_id, reason, strength)


def blocking(work: Any) -> Any:
    """Run the coroutine ``work()`` makes to its end from synchronous code -> its value. With a loop already running
    in this thread (a notebook cell), it runs on a private loop in a worker thread with this context copied; an
    interrupt cancels it there and is raised here once it has ended."""
    import contextvars
    import threading

    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(work())
    held: dict[str, Any] = {}
    started = threading.Event()

    def body() -> None:
        loop = asyncio.new_event_loop()
        try:
            held["task"] = loop.create_task(work())
            held["loop"] = loop
            started.set()
            held["value"] = loop.run_until_complete(held["task"])
        except BaseException as error:  # noqa: BLE001 - raised again in the caller's thread
            held["error"] = error
        finally:
            started.set()
            loop.close()

    context = contextvars.copy_context()
    thread = threading.Thread(target=context.run, args=(body,), name="trid3nt-blocking", daemon=True)
    thread.start()
    try:
        while thread.is_alive():
            thread.join(0.1)
    except KeyboardInterrupt:
        started.wait()
        if "loop" in held and not held["task"].done():
            held["loop"].call_soon_threadsafe(held["task"].cancel)
        thread.join()
        raise
    if "error" in held:
        raise held["error"]
    return held.get("value")
