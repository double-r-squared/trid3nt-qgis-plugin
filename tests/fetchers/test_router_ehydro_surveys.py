"""``usace.ehydro.survey_data``: a record of the survey packages' own soundings, every field as the package holds it.

The row declares an index of items, the package each links and the layer read in it; what the soundings are measured from
(the datum, the unit) is read off each point by the members the row maps, and what a survey's own metadata says stays in the
sidecar. The refusals for an extent with no survey, a window newer than every survey and a package missing the value are
the features executor's, tested there."""

from __future__ import annotations

import io
from pathlib import Path

import geopandas as gpd
import pyogrio
import pytest

from trid3nt.sources._router import router
from trid3nt.sources._router.spec import compose_specs_from_tree

_PACKAGES = Path(__file__).resolve().parents[1] / "fixtures" / "ehydro"


@pytest.fixture(scope="module")
def spec():
    return compose_specs_from_tree()["usace.ehydro.survey_data"]


def _written(spec, name: str) -> bytes:
    from trid3nt.sources._router.executors.vector_fgb import features_to_fgb_bytes

    frame = gpd.read_file(_PACKAGES / f"{name}_SurveyPoint_head20.fgb")
    return features_to_fgb_bytes(
        [{"type": "Feature", "geometry": g.__geo_interface__, "properties": p}
         for g, p in zip(frame.geometry, frame.drop(columns="geometry").to_dict("records"))], spec, {})


def test_the_row_reads_its_items_packages_and_states_no_datum_of_its_own(spec):
    # A consumer asking this source for ONE datum is refused by name rather than handed the first survey's.
    assert spec.vertical_datum is None
    assert (spec.ingest or {})["access"] == "features" and spec.hooks is None
    assert spec.items.link_field == "sourcedatalocation" and spec.items.datetime_field == "surveydateend"
    assert (spec.ingest["features"]["read"]["container"], spec.ingest["features"]["read"]["layer"]) == (".gdb", "SurveyPoint")


def test_the_value_and_the_datum_are_the_packages_own_fields(spec):
    value, datum = spec.fields["value"], spec.fields["datum"]
    assert (value.field, value.unit.field, datum.field) == ("Z_depth", "elevationUOM", "elevationDatum")
    assert spec.output.style["kind"] == "continuous"


def test_the_layer_states_the_datum_every_point_states(spec):
    survey = "SP_01_SPH_20261015_CS_2026_180_HF"
    assert router._stated_by_records(_written(spec, survey), spec) == {"vertical_datum": "MLLW"}


def test_two_datums_over_one_layer_state_none(spec):
    survey = "SP_01_SPH_20261015_CS_2026_180_HF"
    frame = pyogrio.read_dataframe(io.BytesIO(_written(spec, survey)))
    frame.loc[frame.index[0], "elevationDatum"] = "NAVD88"
    buffer = io.BytesIO()
    pyogrio.write_dataframe(frame, buffer, driver="FlatGeobuf")
    assert router._stated_by_records(buffer.getvalue(), spec) == {}


def test_the_survey_is_found_through_its_class(class_routes_to_the_match):
    """A covered fetcher carries no corpus: its class is the door."""
    class_routes_to_the_match("bathymetry", "usace.ehydro.survey_data")
