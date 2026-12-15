"""The session processing pair and the code approval card round-trip, refuse a
body that does not match its kind, and sit on the right side of the wire."""

from __future__ import annotations

import json

import pytest
from pydantic import ValidationError

from trid3nt_contracts import ws
from trid3nt_contracts.common import new_ulid
from trid3nt_contracts.processing_contracts import (
    PROCESSING_AGENT_TO_CLIENT_PAYLOADS,
    PROCESSING_CLIENT_TO_AGENT_PAYLOADS,
    ProcessingRequestPayload,
    ProcessingResponsePayload,
)


def test_algorithm_request_names_its_algorithm() -> None:
    p = ProcessingRequestPayload(
        request_id=new_ulid(), kind="algorithm", algorithm="native:slope",
        params={"INPUT": "DEM"},
    )
    back = ProcessingRequestPayload.model_validate(json.loads(p.model_dump_json()))
    assert back == p
    with pytest.raises(ValidationError):
        ProcessingRequestPayload(request_id=new_ulid(), kind="algorithm")


def test_response_round_trips_and_status_is_closed() -> None:
    p = ProcessingResponsePayload(
        request_id=new_ulid(), status="ok", result={"layer_name": "Slope"}
    )
    back = ProcessingResponsePayload.model_validate(json.loads(p.model_dump_json()))
    assert back == p
    with pytest.raises(ValidationError):
        ProcessingResponsePayload(request_id=new_ulid(), status="blocked")  # type: ignore[arg-type]


def test_wire_sides() -> None:
    assert set(PROCESSING_AGENT_TO_CLIENT_PAYLOADS) == {"processing-request"}
    assert set(PROCESSING_CLIENT_TO_AGENT_PAYLOADS) == {"processing-response"}
    assert ws.AGENT_TO_CLIENT_PAYLOADS["processing-request"] is ProcessingRequestPayload
    assert ws.CLIENT_TO_AGENT_PAYLOADS["processing-response"] is ProcessingResponsePayload
    assert "code-exec-request" not in ws.ALL_PAYLOADS
    for model in (ProcessingRequestPayload, ProcessingResponsePayload):
        assert model.model_json_schema()
