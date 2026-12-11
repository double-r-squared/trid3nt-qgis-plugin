"""``fetch_noaa_nwm_streamflow``: a table of the model's streamflow for the stated reaches at a stated instant.

The reaches are another record (NLDI); a join puts the two together. What this row states is the request, the file each
product and instant names, and the members the table is read by; the reading is the features executor's."""

from __future__ import annotations

import pytest

from trid3nt.sources._router.errors import RouterInputError
from trid3nt.sources._router.registration import get_spec
from trid3nt.sources._router.router import validate_params


def test_the_record_states_the_reaches_and_the_instant_it_is_asked_for():
    spec = get_spec("fetch_noaa_nwm_streamflow")
    assert spec.hooks is None and spec.output.keep_null_geometry and spec.output.layer_type == "vector"
    assert (spec.params["feature_ids"].required, spec.params["valid_time"].required) == (True, True)
    assert "bbox" not in spec.params and spec.params["product"].values == ["analysis_assim", "short_range"]
    assert spec.ingest["features"]["read"]["netcdf"]["select"] == {"param": "feature_ids", "variable": "feature_id"}
    assert spec.coverage == []


def test_the_members_a_reader_finds_the_values_by_are_the_files_own_names():
    spec = get_spec("fetch_noaa_nwm_streamflow")
    assert (spec.fields["site"].field, spec.fields["value"].field, spec.fields["value"].unit, spec.fields["time"].field) == (
        "feature_id", "streamflow", "m3/s", "time")


@pytest.mark.parametrize("asked", [{"valid_time": "2026-12-10T12:00:00Z"}, {"feature_ids": [1.0]},
                                   {"feature_ids": [1.0], "valid_time": "x", "forecast_hour": 40}])
def test_a_request_missing_what_names_the_rows_refuses_before_any_read(asked):
    with pytest.raises(RouterInputError):
        validate_params(get_spec("fetch_noaa_nwm_streamflow"), asked)
