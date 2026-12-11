"""``fetch_glm_lightning``: a record of the lightning groups of a window, each with the product's own variables.

The reading is the features executor's (tested beside it over a recorded-shape granule); what this row states is the request,
the output and the partitioning of the archive. A density is the ``grid_points`` operation over the points."""

from __future__ import annotations

import pytest

from trid3nt.entries import CATALOGS
from trid3nt.sources._router.errors import RouterInputError
from trid3nt.sources._router.registration import get_spec
from trid3nt.sources._router.router import validate_params


def test_the_record_states_its_request_and_its_output():
    spec = get_spec("fetch_glm_lightning")
    assert spec.hooks is None and spec.shape == "vector-fgb" and spec.output.layer_type == "vector"
    assert (spec.params["bbox"].required, spec.params["window"].required, spec.params["window"].type) == (True, True, "datetime_range")
    assert spec.params["satellite"].values == ["goes-16", "goes-17", "goes-18", "goes-19"]
    assert not {"accumulation_window_s", "start_utc", "end_utc"} & set(spec.params)
    part = spec.ingest["features"]["partitions"]
    assert part["buckets"]["goes-19"] == "noaa-goes19" and part["max_files"] == 180 and part["max_window_minutes"] == 20
    assert spec.ingest["features"]["read"]["netcdf"] == {"dimension": "number_of_groups", "x": "group_lon", "y": "group_lat"}
    assert CATALOGS["source"]["fetch_glm_lightning"].metadata.cacheable is True


def test_no_window_is_assumed_and_a_malformed_one_refuses_before_any_read():
    spec = get_spec("fetch_glm_lightning")
    with pytest.raises(RouterInputError):
        validate_params(spec, {"bbox": [-82.5, 27.0, -80.5, 29.0]})
    with pytest.raises(RouterInputError):
        validate_params(spec, {"bbox": [-82.5, 27.0, -80.5, 29.0], "window": ["2025-07-15T20:00:00Z"]})


def test_the_purple_ramp_is_a_render_style_not_pixels_baked_into_the_data():
    from trid3nt.render.presets import ramp_stops

    assert ramp_stops("purples")[-1] == "#3f007d"
