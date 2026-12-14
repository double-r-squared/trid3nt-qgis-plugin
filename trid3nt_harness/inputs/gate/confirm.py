"""The code approval gate, which parks a turn on a card.

It blocks on a future the inbound gate-answer handler resolves; a wait that runs out
resolves the parked call with a typed error rather than hanging it.
"""

from __future__ import annotations

import asyncio
import logging
from trid3nt_contracts import new_ulid
from trid3nt_contracts.gate import GateAnswerPayload
from trid3nt_contracts.processing_contracts import CodeExecRequestPayload
from trid3nt_contracts.ws import ErrorPayload
from trid3nt_harness.inputs.gate.pending import _PENDING_CONFIRMATIONS
from trid3nt.settings import setting
from trid3nt_harness.inputs.gate.errors import GateConfirmationTimeoutError
from typing import Any, Awaitable, Callable
from websockets.asyncio.server import ServerConnection

logger = logging.getLogger("trid3nt_server.server")

#: The daemon's send onto a session's wire (the captured socket, then any live sibling), keyed "send";
#: registered at its start-up. Unregistered there is no wire, and a card is dropped as a dead socket's is.
_WIRE: dict[str, Callable[..., Awaitable[bool]]] = {}


def register_wire(send: Callable[..., Awaitable[bool]]) -> None:
    """Install ``send(websocket, session_id, message_type, payload) -> bool``, the one way a card goes out."""
    _WIRE["send"] = send


async def _send(websocket: Any, session_id: str, message_type: str, payload: Any) -> bool:
    send = _WIRE.get("send")
    if send is None:
        logger.debug("gate send: no wire registered; %s for session=%s dropped", message_type, session_id)
        return False
    return await send(websocket, session_id, message_type, payload)


async def _send_error(websocket: Any, session_id: str, code: str, message: str, *,
                      retryable: bool = False) -> None:
    await _send(websocket, session_id, "error",
                ErrorPayload(error_code=code, message=message, retryable=retryable))


def _code_exec_approval_timeout_s() -> float:
    """The code-exec gate's approval window, the CODE_EXEC_APPROVAL_TIMEOUT_S setting.

    An expired card raises ``CodeExecApprovalTimeoutError`` so the turn completes honestly."""
    return setting("CODE_EXEC_APPROVAL_TIMEOUT_S")

# User-decision gates must NOT expire: the user owns the machine, so a gate waits
# indefinitely; 24h is the finite stand-in, so an abandoned process still unwinds its futures.
_LOCAL_GATE_TIMEOUT_SECONDS: int = 24 * 3600

# Test seam: a headless suite exercises the gate-park machinery with no client to answer
# the card, so the local-lane 24h wait would hang the run. A suite sets this, read live, and
# every gate then waits ``min(24h, cap)`` and reaches the honest timeout path. None in the product.
GATE_WAIT_CAP_S: "float | None" = None

def _gate_wait_timeout() -> float:
    """Effective ``asyncio.wait_for`` timeout for a user-decision gate future.

    What the CARD advertises is its own and is not read here."""
    effective = float(_LOCAL_GATE_TIMEOUT_SECONDS)
    if GATE_WAIT_CAP_S is not None:
        return min(effective, GATE_WAIT_CAP_S)
    return effective

async def _gate_on_code_exec(
    websocket: ServerConnection,
    state: Any,
    params: dict,
    *, emit=None,
) -> tuple[bool, dict]:
    """Confirm gate for ``PyQGIS`` -- MANDATORY, fail-closed.

    The user approves the EXACT code first; anything but yes is a decline,
    and a card nobody answers raises the typed timeout."""
    # Returns (should_dispatch, effective_params): on approval, params plus
    # ``confirmed`` and the ``code_exec_id`` the request card carried, so the request
    # and result cards correlate. On cancel the caller raises a typed non-retryable error.
    python_code = params.get("code")
    if not isinstance(python_code, str) or not python_code.strip():
        # No code to confirm -- let the tool body raise its own params error.
        return True, params

    code_exec_id = new_ulid()
    rationale = params.get("rationale")
    request_payload = CodeExecRequestPayload(
        code_exec_id=code_exec_id,
        python_code=python_code,
        rationale=rationale[:512] if isinstance(rationale, str) else None,
    )

    async def report_error(code: str, message: str) -> None:
        if emit is None:
            await _send_error(websocket, state.session_id, code, message)
        else:
            await emit("error", ErrorPayload(error_code=code, message=message, retryable=False))

    logger.info(
        "code-exec-request emitted session=%s code_exec_id=%s code_len=%d",
        state.session_id,
        code_exec_id,
        len(python_code),
    )

    # This wait deliberately bypasses the local-lane 24h override: an
    # unanswerable approval card must resolve the parked tool call with a typed
    # error so the turn COMPLETES instead of hanging on it.
    approval_timeout_s = _code_exec_approval_timeout_s()
    try:
        decision_payload: GateAnswerPayload = (
            await _PENDING_CONFIRMATIONS.park(
                state.session_id, code_exec_id,
                lambda: (emit("code-exec-request", request_payload) if emit is not None else
                         _send(websocket, state.session_id, "code-exec-request", request_payload)),
                approval_timeout_s))
    except asyncio.TimeoutError:
        logger.warning(
            "code-exec confirm gate timeout session=%s code_exec_id=%s "
            "waited=%.0fs (approval card never answered)",
            state.session_id,
            code_exec_id,
            approval_timeout_s,
        )
        await report_error(
            "CONFIRMATION_TIMEOUT",
            f"PyQGIS {code_exec_id!r} approval card was not answered "
            f"within {approval_timeout_s:.0f}s; the code did not run",
        )
        # Typed resolution of the parked tool call: the turn COMPLETES, reading the card
        # as expired rather than as a refusal to run the code.
        raise GateConfirmationTimeoutError(
            "code-approval card", f"PyQGIS {code_exec_id}", approval_timeout_s
        ) from None

    logger.info(
        "code-exec confirm answer session=%s code_exec_id=%s answer=%s",
        state.session_id,
        code_exec_id,
        decision_payload.answer,
    )

    if decision_payload.answer != "yes":
        # Anything but yes is a decline: the gate fails closed.
        await report_error(
            "CODE_EXEC_CANCELLED",
            f"PyQGIS {code_exec_id!r} declined by user "
            f"(answer={decision_payload.answer!r}); the code did not run",
        )
        return False, {**params, "code_exec_id": code_exec_id}

    # Approved: inject the gate-cleared flags so the tool body dispatches with the
    # SAME code_exec_id the request card carried, so the result joins its card.
    approved = dict(params)
    approved["confirmed"] = True
    approved["code_exec_id"] = code_exec_id
    return True, approved


async def approve_session_code(emitter, code: str, rationale: str | None) -> str:
    """Approve the exact source for the current QGIS session."""
    from .errors import CodeExecConfirmationCancelledError

    allowed, result = await _gate_on_code_exec(None, emitter, {"code": code, "rationale": rationale},
                                               emit=emitter.send_envelope)
    if not allowed:
        raise CodeExecConfirmationCancelledError(result["code_exec_id"])
    return result["code_exec_id"]
