"""The AGENT consuming a drawn FeatureCollection.

The pure parse splits a role-tagged collection into an AOI bbox and a point list
and degrades every malformed shape to a TYPED error rather than a fabricated
geometry; the pending registry refuses a cross-session resolve."""

from __future__ import annotations

import asyncio
import math
from typing import Any

import pytest

from trid3nt_server.server import (
    SessionState,
)
from trid3nt_harness.inputs.gate.pending import _PENDING_SPATIAL_INPUTS

from trid3nt_harness.inputs.gate.spatial_roles import (
    DrawnRoles,
    SpatialInputParseError,
    parse_drawn_roles,
    split_features_by_role,
)
from trid3nt_contracts.common import new_ulid
from trid3nt_contracts.ws import (
    AGENT_TO_CLIENT_PAYLOADS,
    CLIENT_TO_AGENT_PAYLOADS,
    SpatialInputResponsePayload,
)


@pytest.fixture(autouse=True)
def _cap_gate_waits(monkeypatch):
    """Cap every user-decision gate wait so a headless run never hangs.

    Production leaves ``GATE_WAIT_CAP_S`` unset; the emit-and-await timeout
    test tightens the cap so it reaches the honest None-return path fast."""
    monkeypatch.setattr("trid3nt_harness.inputs.gate.confirm.GATE_WAIT_CAP_S", 5)




def _aoi_feature() -> dict[str, Any]:
    """A drawn rectangle AOI (role=='aoi')."""
    return {
        "type": "Feature",
        "properties": {"role": "aoi"},
        "geometry": {
            "type": "Polygon",
            "coordinates": [
                [
                    [-85.31, 35.04],
                    [-85.29, 35.04],
                    [-85.29, 35.06],
                    [-85.31, 35.06],
                    [-85.31, 35.04],
                ]
            ],
        },
    }


def _line_feature() -> dict[str, Any]:
    """A drawn NEUTRAL section line (role=='line')."""
    return {
        "type": "Feature",
        "properties": {"role": "line"},
        "geometry": {
            "type": "LineString",
            "coordinates": [[-85.305, 35.045], [-85.305, 35.055]],
        },
    }


def _point_feature() -> dict[str, Any]:
    return {
        "type": "Feature",
        "properties": {"role": "point"},
        "geometry": {"type": "Point", "coordinates": [-85.300, 35.050]},
    }


def _full_drawn_fc() -> dict[str, Any]:
    """A complete drawn FeatureCollection: AOI + section line + point."""
    return {
        "type": "FeatureCollection",
        "features": [_aoi_feature(), _line_feature(), _point_feature()],
    }




def test_split_features_by_role_buckets_all_roles():
    buckets = split_features_by_role(_full_drawn_fc())
    assert len(buckets["aoi"]) == 1
    assert len(buckets["line"]) == 1
    assert len(buckets["point"]) == 1


def test_parse_full_drawn_fc_produces_engine_inputs():
    parsed = parse_drawn_roles(_full_drawn_fc())
    assert isinstance(parsed, DrawnRoles)
    # the neutral section line rides through as bare vertices.
    assert parsed.n_lines == 1
    assert parsed.line_coords == [[-85.305, 35.045], [-85.305, 35.055]]
    # AOI bbox derived from the polygon ring.
    assert parsed.aoi_bbox is not None
    assert math.isclose(parsed.aoi_bbox[0], -85.31)
    assert math.isclose(parsed.aoi_bbox[1], 35.04)
    assert math.isclose(parsed.aoi_bbox[2], -85.29)
    assert math.isclose(parsed.aoi_bbox[3], 35.06)
    # one drawn point.
    assert parsed.points == [[-85.300, 35.050]]


# --- malformed -> TYPED error (honesty floor; never a silent success) ------- #


def test_not_a_feature_collection_raises():
    with pytest.raises(SpatialInputParseError) as ei:
        parse_drawn_roles({"type": "Polygon", "coordinates": []})
    assert ei.value.error_code == "SPATIAL_INPUT_NOT_FEATURECOLLECTION"


def test_features_not_a_list_raises():
    with pytest.raises(SpatialInputParseError) as ei:
        parse_drawn_roles({"type": "FeatureCollection", "features": {}})
    assert ei.value.error_code == "SPATIAL_INPUT_NO_FEATURES"


def test_unknown_role_raises():
    feat = _line_feature()
    feat["properties"]["role"] = "river"  # not a canonical role
    with pytest.raises(SpatialInputParseError) as ei:
        parse_drawn_roles(
            {"type": "FeatureCollection", "features": [feat]}
        )
    assert ei.value.error_code == "SPATIAL_INPUT_BAD_ROLE"


def test_point_wrong_geometry_raises():
    feat = _point_feature()
    feat["geometry"] = {"type": "LineString", "coordinates": [[1, 2], [3, 4]]}
    with pytest.raises(SpatialInputParseError) as ei:
        parse_drawn_roles(
            {"type": "FeatureCollection", "features": [feat]}
        )
    assert ei.value.error_code == "SPATIAL_INPUT_POINT_NOT_POINT"












def test_response_malformed_features_rejected_at_contract_boundary():
    """The contract validator REJECTS an unknown role at construction - the
    first line of the honesty floor (a malformed draw never even reaches the
    result mapper; the inbound handler returns TOOL_PARAMS_INVALID)."""
    bad = _full_drawn_fc()
    bad["features"][1]["properties"]["role"] = "levee"  # not a canonical role
    with pytest.raises(Exception) as ei:  # pydantic ValidationError
        SpatialInputResponsePayload(
            request_id=new_ulid(),
            geometry_type="vector_draw",
            features=bad,
        )
    assert "role" in str(ei.value)






def test_registration_in_ws_routing_registries():
    assert "spatial-input-request" in {
        p.MESSAGE_TYPE for p in AGENT_TO_CLIENT_PAYLOADS.values()
    } or "spatial-input-request" in AGENT_TO_CLIENT_PAYLOADS
    assert "spatial-input-response" in CLIENT_TO_AGENT_PAYLOADS


def test_resolve_unknown_request_id_is_noop():
    state = SessionState(session_id=new_ulid())
    resp = SpatialInputResponsePayload(request_id=new_ulid(), cancelled=True)
    assert _PENDING_SPATIAL_INPUTS.resolve(state.session_id, resp.request_id, resp) is False


def test_resolve_cross_session_refused():
    """A response from a non-owner session is refused."""
    async def _run() -> tuple[bool, bool]:
        owner = new_ulid()
        loop = asyncio.get_running_loop()
        fut: asyncio.Future = loop.create_future()
        req_id = new_ulid()
        _PENDING_SPATIAL_INPUTS.register(owner, req_id, fut)
        try:
            resp = SpatialInputResponsePayload(request_id=req_id, cancelled=True)
            refused = _PENDING_SPATIAL_INPUTS.resolve("some-other-session", req_id, resp)
            accepted = _PENDING_SPATIAL_INPUTS.resolve(owner, req_id, resp)
            return refused, accepted
        finally:
            _PENDING_SPATIAL_INPUTS.pop(req_id, None)

    refused, accepted = asyncio.run(_run())
    assert refused is False, "cross-session response must be refused"
    assert accepted is True, "owner-session response must resolve the future"
















