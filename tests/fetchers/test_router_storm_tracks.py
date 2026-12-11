"""``fetch_storm_tracks_ibtracs`` and ``fetch_storm_tracks_nhc_current``: records of the fixes each publisher states.

The rows declare where their features come from (files stated over the ground they hold, an index of storms under advisory)
and the clauses an ask states; the reading is the features executor's, tested beside it. What these rows state is that the
fix is the publisher's own record, with no field computed beside it."""

from __future__ import annotations

import pytest

from trid3nt.entries import CATALOGS
from trid3nt.sources._router.registration import get_spec

SOURCE_ENTRIES = CATALOGS["source"]


def test_storm_tracks_registered_with_expected_metadata() -> None:
    for name in ("fetch_storm_tracks_ibtracs", "fetch_storm_tracks_nhc_current"):
        md = SOURCE_ENTRIES[name].metadata
        assert (md.ttl_class, md.source_class, md.cacheable) == ("dynamic-1h", "storm_tracks", True)


def test_the_historical_row_states_its_files_over_the_ground_they_hold() -> None:
    spec = get_spec("fetch_storm_tracks_ibtracs")
    assert spec.hooks is None and spec.ingest["access"] == "features"
    files = spec.ingest["features"]["files"]
    assert {_file_name(f["url"]) for f in files} == {
        "ibtracs.last3years.list.v04r01.csv", *(f"ibtracs.{b}.list.v04r01.csv" for b in ("NA", "EP", "WP", "NI", "SI", "SP", "SA"))}
    assert spec.ingest["features"]["read"]["whole_groups"] == "SID"
    assert spec.params["bbox"].required is True
    assert "geometry" not in spec.params


def test_the_active_row_reads_the_feed_and_the_points_layer_of_each_forecast() -> None:
    spec = get_spec("fetch_storm_tracks_nhc_current")
    index = spec.ingest["features"]["index"]
    assert spec.hooks is None and (index["records"], index["link"]) == ("activeStorms", "forecastTrack.zipFile")
    assert spec.ingest["features"]["read"]["layer_suffix"] == "_pts"
    assert spec.params["bbox"].required is False


def test_the_window_is_the_callers_and_a_missing_bbox_refuses_before_any_read() -> None:
    from trid3nt.sources._router.router import validate_params
    from trid3nt.sources._router.errors import RouterInputError

    with pytest.raises(RouterInputError):
        validate_params(get_spec("fetch_storm_tracks_ibtracs"), {"storm_name": "IKE"})


def _file_name(url: str) -> str:
    return url.rsplit("/", 1)[1]
