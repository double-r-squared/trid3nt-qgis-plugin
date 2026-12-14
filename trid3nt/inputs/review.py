"""The one gate: a question answered yes/no or by one of a list, the warnings that ride with it, and who answers.

Everything a run used to ask is one of three outcomes: a GATE (this module), a WARNING (``warn``: something noticed
and fed forward to the next gate, never stopping anything) or a REFUSAL (a typed error naming what is missing and
carrying a hint). The SDK never prompts: a host registers how a gate is shown (``register_gate``), and with none
registered ``confirm_run`` proceeds - calling ``m.run()`` is the yes to running - AUTO answers yes to a yes/no gate,
and any other gate is a refusal whose hint lists the options.
"""
from __future__ import annotations

import contextvars
import logging
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Awaitable, Callable, Iterator, Literal, Sequence

from trid3nt.errors import DeclarationError
from trid3nt.settings import setting

__all__ = [
    "Caution",
    "InputGateMode",
    "UserDeclinedError",
    "bind_warnings",
    "confirm_run",
    "gate",
    "has_host",
    "is_unattended",
    "no_session",
    "register_gate",
    "resolve_input_gate_mode",
    "take_warnings",
    "unattended",
    "unbind_warnings",
    "warn",
]

logger = logging.getLogger("trid3nt.inputs.review")

#: The mode in force for a gated thing: ``auto`` answers yes/no gates yes, ``user_gated`` shows them.
InputGateMode = Literal["auto", "user_gated"]

#: Set while a caller with no person to ask holds the run; per task, so a session's own turn is never unattended.
_UNATTENDED: contextvars.ContextVar[bool] = contextvars.ContextVar("trid3nt_unattended", default=False)

#: What a host shows a gate with: ``(question, options, warnings) -> the option chosen``; empty until a host registers.
_HOST: dict[str, Callable[[str, tuple[str, ...], tuple["Caution", ...]], Awaitable[str]]] = {}

#: The warnings made since the last gate of this task; ``None`` where no run has opened the channel.
_FED: contextvars.ContextVar[list["Caution"] | None] = contextvars.ContextVar("trid3nt_warnings", default=None)


@dataclass(frozen=True)
class Caution:
    """One warning: what was noticed, and where to look to change it."""

    text: str
    hint: str | None = None


def warn(text: str, hint: str | None = None) -> None:
    """Say something noticed along the way: it lands on the run's journal, and is shown with the next gate of this task.

    A warning never stops anything; the same text in one stretch is shown once."""
    from trid3nt.inputs.run_notes import journal_note

    journal_note(text)
    held = _FED.get()
    caution = Caution(str(text), hint)
    if held is not None and caution not in held:
        held.append(caution)


def bind_warnings() -> contextvars.Token:
    """Open the channel warnings are fed forward on, for one run -> the token that closes it."""
    return _FED.set([])


def unbind_warnings(token: contextvars.Token) -> None:
    _FED.reset(token)


def take_warnings() -> tuple[Caution, ...]:
    """The warnings fed forward since the last gate, drained."""
    held = _FED.get()
    if not held:
        return ()
    taken = tuple(held)
    held.clear()
    return taken


@contextmanager
def unattended() -> Iterator[None]:
    """Hold what runs inside as a caller with no person to ask: nothing is shown, and the person's AUTO setting is never
    read. A run is the caller's own ``m.run()``; a choice among several candidates nobody named refuses naming them."""
    token = _UNATTENDED.set(True)
    try:
        yield
    finally:
        _UNATTENDED.reset(token)


def is_unattended() -> bool:
    """Whether a caller with no person to ask holds this task: a choice among several candidates is then nobody's to take."""
    return _UNATTENDED.get()


def resolve_input_gate_mode() -> InputGateMode:
    """``auto`` while unattended or where the person's AUTO setting is on, else ``user_gated``.

    The setting is the person's alone - no call and no run states it."""
    return "auto" if _UNATTENDED.get() or setting("AUTO") else "user_gated"


def register_gate(*, show: Callable[[str, tuple[str, ...], tuple[Caution, ...]], Awaitable[str]]) -> None:
    """Install how a gate is shown to a person; a later registration replaces the earlier one."""
    _HOST.update(show=show)


def has_host() -> bool:
    """Whether a person can be shown a gate in this task."""
    return not _UNATTENDED.get() and "show" in _HOST


def no_session(tool_name: str) -> str | None:
    """What a run that waits on a person refuses on where none can be shown its gate, or ``None`` where it may launch."""
    from trid3nt.render.emission import current_emitter

    if resolve_input_gate_mode() == "auto" or (current_emitter() is not None and has_host()):
        return None
    return (
        f"NO_SESSION: {tool_name} did not run - it waits for a person to answer its run gate and no session is "
        "open. Open a session to review and launch it, or turn AUTO on in Settings to launch it at once.")


class UserDeclinedError(RuntimeError):
    """The person answered a gate no, so the thing never ran.

    ``declined`` is the marker the emitter, the summarizer and the circuit breaker read
    without importing this module; ``decline_note`` is the words the model relays."""

    declined: bool = True
    retryable: bool = False

    def __init__(self, message: str, decline_note: str) -> None:
        super().__init__(message)
        self.decline_note = decline_note


async def gate(question: str, options: Sequence[str] = ("yes", "no"), *, warnings: Sequence[Caution] = (),
               always: bool = False, line: str | None = None) -> str:
    """Ask ``question`` and return the option chosen: yes/no, or one of a list.

    The warnings fed forward since the last gate are shown with ``warnings``. AUTO (and an unattended caller) answers
    a yes/no gate yes unless ``always``; a choice from a list is never defaulted. With no host to show it to, the gate
    is a refusal ``GATE_ANSWER_REQUIRED`` whose hint lists the options and ``line``, the case.py line that states the
    answer, so the next run carries it."""
    options = tuple(str(option) for option in options)
    if not options:
        raise DeclarationError("A gate needs at least one option.", error_code="GATE_OPTIONS_MISSING")
    shown = (*take_warnings(), *warnings)
    if options == ("yes", "no") and not always and resolve_input_gate_mode() == "auto":
        return "yes"
    show = None if _UNATTENDED.get() else _HOST.get("show")
    if show is None:
        stated = f" Write it at {line}." if line else " Write the answer into case.py."
        raise DeclarationError(
            f"{question} Nothing here can ask a person.", error_code="GATE_ANSWER_REQUIRED",
            hint=f"Answer with one of: {', '.join(options)}.{stated}")
    answer = await show(question, options, shown)
    if answer not in options:
        raise DeclarationError(f"{answer!r} is not one of the options: {', '.join(options)}.",
                               error_code="GATE_ANSWER_UNKNOWN")
    return answer


async def confirm_run(question: str, *, details: Sequence[str] = (), warnings: Sequence[Caution] = ()) -> None:
    """The run gate: returns when the run may go, raises ``USER_INPUT_CANCELLED`` on a no.

    ``details`` are what is about to run, one line each, shown under the question. With no host to show it to - the
    SDK - the run was already asked for by calling ``m.run()``, so it proceeds and its warnings are logged."""
    question = "\n".join([question, *(f"- {line}" for line in details)])
    if not has_host():
        for caution in (*take_warnings(), *warnings):
            logger.warning("%s%s", caution.text, f" ({caution.hint})" if caution.hint else "")
        return
    if await gate(question, warnings=warnings) != "yes":
        raise DeclarationError(f"{question} The person answered no, so it did not run.",
                               error_code="USER_INPUT_CANCELLED")
