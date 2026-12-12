"""A user-drawn LineString from ``request_spatial_input(purpose="line")``.

A ``role=="line"`` LineString parses to plain coordinates and is surfaced as the
result's ``line`` and ``linestring`` fields; a malformed line raises the typed
parse error; an AOI-only reply carries no line keys; the surfaced value resolves
in the terrain-profile consumer; an invalid purpose is a typed param error."""

from __future__ import annotations

from typing import Any

import pytest

from trid3nt_harness.inputs.gate.spatial_roles import (
    SpatialInputParseError,
    parse_drawn_roles,
    split_features_by_role,
)




def _line_feature() -> dict[str, Any]:
    """A drawn NEUTRAL elevation/section line (role=='line')."""
    return {
        "type": "Feature",
        "properties": {"role": "line"},
        "geometry": {
            "type": "LineString",
            "coordinates": [[-85.31, 35.04], [-85.30, 35.05], [-85.29, 35.06]],
        },
    }


def _line_fc() -> dict[str, Any]:
    return {"type": "FeatureCollection", "features": [_line_feature()]}




def test_split_features_by_role_buckets_line_role():
    buckets = split_features_by_role(_line_fc())
    assert len(buckets["line"]) == 1
    assert len(buckets["aoi"]) == 0


def test_parse_neutral_line_produces_line_coords():
    parsed = parse_drawn_roles(_line_fc())
    assert parsed.line_coords == [[-85.31, 35.04], [-85.30, 35.05], [-85.29, 35.06]]
    assert parsed.n_lines == 1
    assert parsed.aoi_bbox is None


def test_parse_line_too_short_raises_typed():
    feat = _line_feature()
    feat["geometry"]["coordinates"] = [[-85.31, 35.04]]  # only 1 position
    with pytest.raises(SpatialInputParseError) as ei:
        parse_drawn_roles(
            {"type": "FeatureCollection", "features": [feat]}
        )
    assert ei.value.error_code == "SPATIAL_INPUT_LINE_TOO_SHORT"


def test_parse_line_not_linestring_raises_typed():
    feat = _line_feature()
    feat["geometry"] = {"type": "Point", "coordinates": [-85.3, 35.05]}
    with pytest.raises(SpatialInputParseError) as ei:
        parse_drawn_roles(
            {"type": "FeatureCollection", "features": [feat]}
        )
    assert ei.value.error_code == "SPATIAL_INPUT_LINE_NOT_LINESTRING"


def test_line_and_aoi_coexist():
    """A neutral line can ride alongside an AOI (no role collision)."""
    aoi = {
        "type": "Feature",
        "properties": {"role": "aoi"},
        "geometry": {
            "type": "Polygon",
            "coordinates": [
                [[-85.32, 35.03], [-85.28, 35.03], [-85.28, 35.07], [-85.32, 35.07], [-85.32, 35.03]]
            ],
        },
    }
    parsed = parse_drawn_roles(
        {"type": "FeatureCollection", "features": [aoi, _line_feature()]}
    )
    assert parsed.aoi_bbox is not None
    assert parsed.line_coords is not None
    assert parsed.n_lines == 1








# 3. The surfaced line geometry resolves in the LINE slot's own ingestion,
# which is what every question that follows a line reads it through.












