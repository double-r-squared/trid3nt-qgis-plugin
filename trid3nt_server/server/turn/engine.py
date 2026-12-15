"""Turn orchestration: candidate emission, routing/stage labels, per-turn dispatch + persist."""

from __future__ import annotations

import asyncio
import logging
from trid3nt_contracts import new_ulid
from trid3nt_contracts.ws import AgentMessageChunkPayload, SessionStatePayload
from trid3nt.settings import setting
from trid3nt_server.server.dispatch.emitter import _ensure_emitter
from trid3nt_server.server.dispatch.persist import _persist_chat_turn
from trid3nt_server.server.session.case_state import _persist_session_active_case
from trid3nt_server.server.session.state import SessionState, _CASE_SYNC_NEVER
from trid3nt_server.server.turn.cases import _auto_create_case_from_root, _emit_auto_case_open, _sync_case_context
from trid3nt_server.server.turn.wire import _new_envelope, _session_safe_send
from typing import Any
from websockets.asyncio.server import ServerConnection

logger = logging.getLogger("trid3nt_server.server")

# Turn config seams. Every mechanism here carries an env kill-switch, so a live
# regression can be flipped off without a code change.


#: Continuation nudge, injected at most ONCE per turn as user-role content when
#: a turn ends with tool results but no assistant text since the last tool
#: round, or only geocoded while the user asked for data or analysis.
_CONTINUATION_NUDGE: str = (
    "You have tool results but have not answered the user yet. Summarize "
    "the results for the user now, and if their requested data or analysis "
    "is not complete, continue with the appropriate tool calls."
)

async def _handle_max_turns_reached(
    websocket: ServerConnection, state: SessionState
) -> None:
    """Emit the cap-hit envelopes - the session state carrying the cap status, then a closing
    message - instead of dispatching, once the session's turn count exceeds the limit. No tool
    call runs."""
    _ensure_emitter(websocket, state)
    closing_payload = SessionStatePayload(
        chat_history=state.chat_history,
        status="max_turns_reached",
    )
    await websocket.send(
        _new_envelope("session-state", state.session_id, closing_payload)
    )
    message_id = new_ulid()
    limit = setting("MAX_TURNS_PER_SESSION")
    closing_text = (
        "This session has reached its turn limit "
        f"({limit} turns). "
        "No further tool calls will be dispatched. "
        "Start a new session to continue working."
    )
    await websocket.send(
        _new_envelope(
            "agent-message-chunk",
            state.session_id,
            AgentMessageChunkPayload(
                message_id=message_id, delta=closing_text, done=False
            ),
        )
    )
    await websocket.send(
        _new_envelope(
            "agent-message-chunk",
            state.session_id,
            AgentMessageChunkPayload(message_id=message_id, delta="", done=True),
        )
    )
    logger.info(
        "max-turns-reached session=%s turn_count=%d limit=%d",
        state.session_id,
        state.turn_count,
        limit,
    )

async def _prepare_user_turn(
    websocket: ServerConnection,
    state: SessionState,
    text: str,
    *,
    client_case_id: str | None = None,
) -> None:
    """Pre-dispatch sequence for one user message; it runs BEFORE the turn task
    is created, so the turn observes the final Case context."""
    # The order is load-bearing: rebind the active-Case pointer to the client's stamp, sync this
    # connection to that Case, auto-create a Case for a prompt that has none, pin the turn, persist
    # the user row, and only then emit the open for an auto-created Case. The client's stamped Case
    # is the authority: it is rebound before anything reads the pointer, the sync marker is
    # invalidated so history and layers reload, and the pointer is persisted for restarts.
    if client_case_id is not None and client_case_id != state.active_case_id:
        logger.info(
            "user-message re-binding active case session=%s server=%s client=%s",
            state.session_id,
            state.active_case_id,
            client_case_id,
        )
        state.active_case_id = client_case_id
        state.case_context_synced_to = _CASE_SYNC_NEVER
        await _persist_session_active_case(state, client_case_id)
    await _sync_case_context(websocket, state)
    auto_case_id: str | None = None
    if state.active_case_id is None:
        auto_case_id = await _auto_create_case_from_root(
            websocket, state, text
        )
    # Pin the turn's Case binding NOW, after the auto-create hand-off and
    # before the first write: everything this turn persists follows the pin, and
    # a mid-stream case switch must not re-aim it.
    state.current_turn_case_id = state.active_case_id
    await _persist_chat_turn(state, role="user", content=text)
    if auto_case_id is not None:
        await _emit_auto_case_open(websocket, state, auto_case_id)

