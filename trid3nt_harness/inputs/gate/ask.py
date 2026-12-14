"""Show one gate to the person on the session's wire and wait for the answer.

This is the host the daemon registers on ``trid3nt/inputs/review.py``: a ``gate-request`` goes out on the turn's
emitter and the turn parks until the matching ``gate-answer`` returns. Nothing here decides anything - the answer is
one of the options the request carried.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Sequence

from trid3nt_contracts import new_ulid
from trid3nt_contracts.gate import GateAnswerPayload, GateRequestPayload, GateWarning

from trid3nt.errors import DeclarationError
from trid3nt.inputs.review import Caution
from trid3nt.settings import setting
from trid3nt_harness.inputs.gate.confirm import _gate_wait_timeout
from trid3nt_harness.inputs.gate.errors import GateConfirmationTimeoutError
from trid3nt_harness.inputs.gate.pending import _PENDING_CONFIRMATIONS

logger = logging.getLogger("trid3nt_harness.inputs.gate.ask")

__all__ = ["show_gate"]


async def show_gate(question: str, options: Sequence[str], warnings: Sequence[Caution]) -> str:
    """Send the gate to the person and return the option they chose.

    No live session to show it on refuses ``NO_SESSION``; an unanswered gate raises the typed timeout."""
    from trid3nt.render.emission import current_emitter

    emitter = current_emitter()
    if emitter is None:
        raise DeclarationError(
            f"{question} No session is open to ask a person.", error_code="NO_SESSION",
            hint="Open a session, or turn AUTO on in Settings to answer yes/no gates yes.")
    ttl = int(setting("TTL_S"))
    request = GateRequestPayload(
        gate_id=new_ulid(), question=question, options=list(options), ttl_seconds=ttl,
        warnings=[GateWarning(text=caution.text, hint=caution.hint) for caution in warnings])
    logger.info("gate emitted session=%s gate_id=%s options=%s", emitter.session_id, request.gate_id, list(options))
    try:
        answer: GateAnswerPayload = await _PENDING_CONFIRMATIONS.park(
            emitter.session_id, request.gate_id, lambda: emitter.send_envelope("gate-request", request), _gate_wait_timeout())
    except asyncio.TimeoutError:
        logger.warning("gate timeout session=%s gate_id=%s", emitter.session_id, request.gate_id)
        raise GateConfirmationTimeoutError("gate", question, _gate_wait_timeout()) from None
    logger.info("gate answered session=%s gate_id=%s answer=%s", emitter.session_id, request.gate_id, answer.answer)
    return answer.answer
