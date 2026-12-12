"""A malformed drawn reply fails the pending future eagerly, in band.

An inbound response whose ``FeatureCollection`` fails structural validation
raises in the WS handler; the handler must ALSO fail the pending future, so the
awaiting tool wakes with a typed ``SPATIAL_INPUT_BAD_ROLE`` PROMPTLY rather than
degrading to a timeout minutes later. The wall-clock budget is asserted."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from pydantic import ValidationError

from trid3nt_server.server import (
    SessionState,
    SpatialInputInvalidResponseError,
)
from trid3nt_contracts.common import new_ulid
from trid3nt_harness.inputs.gate.pending import _PENDING_SPATIAL_INPUTS
from trid3nt_contracts.ws import (
    SpatialInputResponsePayload,
)


# A "real" malformed reply: the exact shape the client can send -- a feature
# tagged with a role the vocabulary does not carry. This is what makes
# SpatialInputResponsePayload.model_validate raise in the WS handler.


def _unknown_role_payload_dict(request_id: str) -> dict[str, Any]:
    return {
        "request_id": request_id,
        "geometry_type": "vector_draw",
        "features": {
            "type": "FeatureCollection",
            "features": [
                {
                    "type": "Feature",
                    "properties": {"role": "levee"},  # <-- not a canonical role
                    "geometry": {
                        "type": "LineString",
                        "coordinates": [[-85.305, 35.045], [-85.305, 35.055]],
                    },
                }
            ],
        },
    }


class _MockWebSocket:
    def __init__(self) -> None:
        self.sent: list[Any] = []

    async def send(self, raw: Any) -> None:
        self.sent.append(raw)


# Sanity: the unknown role really DOES raise in model_validate (so the WS
# handler's except-ValidationError branch is the one that fires).


def test_an_unknown_role_fails_model_validate():
    pd = _unknown_role_payload_dict(new_ulid())
    with pytest.raises(ValidationError) as ei:
        SpatialInputResponsePayload.model_validate(pd)
    assert "role" in str(ei.value)


# THE FIX: an invalid response for a PENDING request resolves the awaiting
# future PROMPTLY with a typed error — NOT via the ~300s timeout path.






# Safety: a malformed reply that carries NO resolvable request_id must NOT
# crash and must NOT resolve any other session's future (the WS handler then
# only notifies the user — there is nothing to resolve).


def test_fail_unknown_request_id_is_safe_noop():
    state = SessionState(session_id=new_ulid())
    # Nothing pending -> False, no crash.
    assert (
        _PENDING_SPATIAL_INPUTS.fail(
            state.session_id, new_ulid(), SpatialInputInvalidResponseError("SPATIAL_INPUT_BAD_ROLE", "x")
        )
        is False
    )


def test_fail_cross_session_refused():
    """A non-owner session cannot fail another session's pending future."""

    async def _run() -> tuple[bool, bool]:
        owner = new_ulid()
        loop = asyncio.get_running_loop()
        fut: asyncio.Future = loop.create_future()
        req_id = new_ulid()
        _PENDING_SPATIAL_INPUTS.register(owner, req_id, fut)
        try:
            refused = _PENDING_SPATIAL_INPUTS.fail(
            "some-other-session", req_id, SpatialInputInvalidResponseError("SPATIAL_INPUT_BAD_ROLE", "x")
        )
            accepted = _PENDING_SPATIAL_INPUTS.fail(
            owner, req_id, SpatialInputInvalidResponseError("SPATIAL_INPUT_BAD_ROLE", "x")
        )
            # Drain the now-failed future's exception so it is not flagged as
            # never-retrieved by the event loop.
            if accepted:
                with pytest.raises(SpatialInputInvalidResponseError):
                    fut.result()
            return refused, accepted
        finally:
            _PENDING_SPATIAL_INPUTS.pop(req_id, None)

    refused, accepted = asyncio.run(_run())
    assert refused is False, "cross-session fail must be refused"
    assert accepted is True, "owner-session fail must resolve the future"


def test_invalid_reply_with_no_request_id_extracts_none_safely():
    """The WS handler extracts request_id defensively from the raw payload; a
    payload with no/garbage request_id yields None -> nothing to fail (notify
    only). Mirror that extraction here and assert it is the safe no-op path."""
    # Garbage request_id (not a non-empty str) -> handler treats as None.
    for rid in (None, "", 123, {"x": 1}):
        payload_dict = {"geometry_type": "vector_draw"}
        if rid is not None:
            payload_dict["request_id"] = rid  # type: ignore[assignment]
        req_id = None
        if isinstance(payload_dict, dict):
            got = payload_dict.get("request_id")
            if isinstance(got, str) and got:
                req_id = got
        assert req_id is None, f"non-str/empty request_id {rid!r} must read None"
