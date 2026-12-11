"""The features executor: published features read through GDAL, every field verbatim.

Offline over the recorded IBTrACS excerpt, a recorded eHydro package and the recorded Port Huron index: where a source's
features come from (items, files, an index), what is asked of a read (the declared clauses, whole groups), and that the
sidecar holds each used item and its package text as the source returned them."""

from __future__ import annotations

import datetime as _dt
import io
import json
from pathlib import Path

import geopandas as gpd
import pyogrio
import pytest
from shapely.geometry import Point, box, mapping

from trid3nt.sources._router import registration
from trid3nt.sources._router.errors import RouterEmptyError, RouterInputError
from trid3nt.sources._router.executors import features

_FIX = Path(__file__).resolve().parents[1] / "fixtures"
_IBTRACS = _FIX / "fetcher_fields" / "ibtracs_idalia_2023_excerpt.csv"
_NA = (-90.0, 16.0, -80.0, 30.0)


def _frame(data: bytes) -> gpd.GeoDataFrame:
    """The FlatGeobuf as written; its spatial index reorders the rows, so a test reads them sorted by what names them."""
    return pyogrio.read_dataframe(io.BytesIO(data))


@pytest.fixture
def ibtracs(monkeypatch):
    """The IBTrACS row reading the recorded excerpt where it would reach the NCEI file."""
    monkeypatch.setattr(features, "_path", lambda _spec, _read, url: str(_IBTRACS))
    return registration.get_spec("fetch_storm_tracks_ibtracs")


def test_a_best_track_fix_keeps_every_column_the_publisher_wrote(ibtracs):
    frame = _frame(features.execute(ibtracs, {"bbox": _NA, "start_year": 2023, "end_year": 2023}))
    assert len(frame) == 9
    assert list(frame["SID"].unique()) == ["2023239N21274"]
    assert {"DIST2LAND", "WMO_AGENCY", "LANDFALL", "IFLAG", "TRACK_TYPE"} <= set(frame.columns)
    assert not {"wind_kt", "pres_mb", "category_label"} & set(frame.columns)
    assert str(frame.crs) == "EPSG:4326"
    first = frame.sort_values("ISO_TIME").iloc[0]
    assert (first.geometry.y, first.geometry.x) == (21.1, -86.1)


def test_a_blank_cell_is_null_and_a_numeric_column_is_a_number(ibtracs):
    frame = _frame(features.execute(ibtracs, {"bbox": _NA, "start_year": 2023, "end_year": 2023}))
    assert frame["WMO_WIND"].isna().sum() == 5 and sorted(frame["WMO_WIND"].dropna()) == [25.0, 30.0, 30.0, 35.0]
    assert frame["SEASON"].dtype.kind in "iu" and frame["NUMBER"].dtype.kind in "iu"
    assert frame["NAME"].iloc[0] == "IDALIA"


def test_the_units_row_under_the_header_is_no_fix(ibtracs):
    frame = _frame(features.execute(ibtracs, {"bbox": _NA, "storm_name": "idalia"}))
    assert len(frame) == 9 and "degrees_north" not in set(frame["NAME"].astype(str))


@pytest.mark.parametrize("asked, left", [({"storm_name": "OTHER"}, "named"), ({"start_year": 2024}, "season"),
                                         ({"end_year": 2022}, "season")])
def test_a_clause_the_ask_states_filters_and_nothing_left_is_empty(ibtracs, asked, left):
    with pytest.raises(RouterEmptyError) as refused:
        features.execute(ibtracs, {"bbox": _NA, **asked})
    assert refused.value.error_code == "STORM_TRACKS_EMPTY"


def test_a_clause_whose_param_is_unstated_is_not_asked(ibtracs):
    read = ibtracs.ingest["features"]["read"]
    assert features._where(read, {"bbox": _NA}) == "TRACK_TYPE NOT LIKE 'spur%'"
    asked = features._where(read, {"start_year": 2020, "end_year": 2023, "storm_name": "o'neil"})
    assert asked == ("TRACK_TYPE NOT LIKE 'spur%' AND CAST(SEASON AS integer) >= 2020 AND CAST(SEASON AS integer) <= 2023"
                     " AND NAME = 'O''NEIL'")


def test_a_storm_touching_the_bbox_is_returned_whole_and_one_that_does_not_is_not():
    def fix(sid, lon, lat):
        return {"type": "Feature", "geometry": mapping(Point(lon, lat)), "properties": {"SID": sid}}

    found = features._whole_groups(
        [fix("a", -85, 20), fix("a", -60, 25), fix("b", -60, 25), fix("b", -50, 30)], "SID", (-90, 16, -80, 30))
    assert [(f["properties"]["SID"], f["geometry"]["coordinates"][0]) for f in found] == [("a", -85), ("a", -60)]


def test_the_files_whose_stated_ground_meets_the_bbox_are_read_and_two_is_the_most(ibtracs):
    names = lambda bbox, **ask: [u["url"].rsplit("/", 1)[1] for u in features.locate(ibtracs, {"bbox": bbox, **ask})]  # noqa: E731
    assert names(_NA, start_year=2000) == ["ibtracs.NA.list.v04r01.csv"]
    # The Gulf of Mexico reaches the North Atlantic file only; the east Pacific coast of Mexico adds its own.
    assert names((-110.0, 10.0, -85.0, 25.0)) == ["ibtracs.EP.list.v04r01.csv", "ibtracs.NA.list.v04r01.csv"]
    with pytest.raises(RouterInputError) as wide:
        features.locate(ibtracs, {"bbox": (-180.0, -50.0, 180.0, 50.0)})
    assert "Narrow the bbox" in str(wide.value)


def test_a_window_inside_the_last_seasons_reads_the_one_file_that_holds_them(ibtracs):
    year = _dt.datetime.now(_dt.timezone.utc).year
    urls = [u["url"].rsplit("/", 1)[1] for u in features.locate(ibtracs, {"bbox": _NA, "start_year": year - 1})]
    assert urls == ["ibtracs.last3years.list.v04r01.csv"]


def test_a_bbox_no_file_covers_refuses_by_name(ibtracs):
    with pytest.raises(RouterEmptyError):
        features.locate(ibtracs, {"bbox": (0.0, 70.0, 10.0, 80.0)})


# ---------------------------------------------------------------- items

_PORT_HURON = (-82.475404, 42.886362, -82.404648, 42.99302)


def _items(monkeypatch, rows):
    """The item index answering with ``rows`` of (end date, id, extent)."""
    raw = [{"type": "Feature", "geometry": mapping(box(*extent)), "properties": {
        "surveyjobidpk": sid, "surveydateend": _dt.datetime.fromisoformat(day).replace(
            tzinfo=_dt.timezone.utc).timestamp() * 1000.0, "sourcedatalocation": f"https://example/{sid}.ZIP"}}
        for day, sid, extent in rows]
    monkeypatch.setattr("trid3nt.sources.catalog.cached_items",
                        lambda _spec, _bounds: ([box(*extent) for _d, _s, extent in rows], [], [r["properties"]["sourcedatalocation"] for r in raw], raw))
    return registration.get_spec("fetch_ehydro_surveys")


def _ids(units):
    return [u["item"]["properties"]["surveyjobidpk"] for u in units]


def test_the_newest_item_over_each_part_of_the_bbox_is_the_one_taken(monkeypatch):
    spec = _items(monkeypatch, [("2024-01-01", "old", (-180, -85, 180, 85)), ("2026-09-09", "new", (-180, -85, 180, 85)),
                                ("2026-01-01", "mid", (-180, -85, 180, 85))])
    assert _ids(features.locate(spec, {"bbox": (-122.7, 45.5, -122.6, 45.6)})) == ["new"]


def test_an_older_item_enters_where_nothing_newer_reached_and_a_contained_one_buys_nothing(monkeypatch):
    spec = _items(monkeypatch, [
        ("2026-06-16", "north_new", (-82.4581, 42.9726, -82.4186, 43.0178)),
        ("2025-08-28", "north_again", (-82.4581, 42.9726, -82.4186, 43.0178)),
        ("2021-11-30", "south_2021", (-82.4851, 42.8197, -82.4121, 42.9768)),
        ("2020-07-27", "south_2020", (-82.4747, 42.8699, -82.4122, 42.9793))])
    taken = _ids(features.locate(spec, {"bbox": _PORT_HURON}))
    assert taken[0] == "north_new" and "south_2021" in taken and "north_again" not in taken


def test_a_stated_since_is_the_callers_own_filter(monkeypatch):
    spec = _items(monkeypatch, [("2026-06-16", "new", (-82.5, 42.8, -82.4, 43.0)), ("2021-11-30", "old", (-82.5, 42.8, -82.4, 43.0))])
    assert _ids(features.locate(spec, {"bbox": _PORT_HURON, "since": "2025-01-01"})) == ["new"]
    with pytest.raises(RouterEmptyError) as newer:
        features.locate(spec, {"bbox": _PORT_HURON, "since": "2027-01-01"})
    assert "2026-06-16" in str(newer.value)
    with pytest.raises(RouterInputError):
        features.locate(spec, {"bbox": _PORT_HURON, "since": "last week"})


def test_an_extent_with_no_item_or_none_that_adds_ground_refuses_by_name(monkeypatch):
    spec = _items(monkeypatch, [])
    with pytest.raises(RouterEmptyError) as none:
        features.locate(spec, {"bbox": _PORT_HURON})
    assert "federal navigation channels" in str(none.value)
    spec = _items(monkeypatch, [("2026-01-01", "far", (-70.0, 40.0, -69.9, 40.1))])
    with pytest.raises(RouterEmptyError):
        features.locate(spec, {"bbox": _PORT_HURON})


# ---------------------------------------------------------------- a package

_PACKAGES = _FIX / "ehydro"
_SURVEY = "MO_01_LMR_20260902_CS_58_0_59_0_SORT"


def test_a_package_is_read_layer_by_layer_and_its_text_is_recorded_beside_the_item(monkeypatch):
    from trid3nt.sources import cache

    spec = _items(monkeypatch, [("2026-09-02", _SURVEY, (-180, -85, 180, 85))])
    monkeypatch.setattr(features, "_path", lambda _s, _r, _u: str(_PACKAGES / f"{_SURVEY}_SurveyPoint_head20.fgb"))
    monkeypatch.setattr(features, "_layer", lambda _r, _p: None)
    xml = (_PACKAGES / f"{_SURVEY}.XML").read_text()
    monkeypatch.setattr(features, "_members", lambda _s, _u, _suffixes: {f"{_SURVEY}.XML": xml})
    recorded = {}
    monkeypatch.setattr(cache, "record_item_metadata", lambda items, footprints: recorded.update(items=items, footprints=footprints))
    frame = _frame(features.execute(spec, {"bbox": _PORT_HURON}))
    assert len(frame) == 20 and {"Z_depth", "elevationDatum", "elevationUOM"} <= set(frame.columns)
    assert frame["elevationDatum"].iloc[0] == "mllw" and frame["elevationUOM"].iloc[0] == "usSurveyFoot"
    (item,) = recorded["items"]
    assert item["properties"]["surveyjobidpk"] == _SURVEY and item["package"][f"{_SURVEY}.XML"] == xml
    assert len(recorded["footprints"]) == 1


def test_a_package_without_the_declared_value_is_left_out_and_none_left_refuses(monkeypatch):
    spec = _items(monkeypatch, [("2026-09-02", _SURVEY, (-180, -85, 180, 85))])
    monkeypatch.setattr(features, "_path", lambda _s, _r, _u: str(_PACKAGES / f"{_SURVEY}_SurveyPoint_head20.fgb"))
    monkeypatch.setattr(features, "_layer", lambda _r, _p: None)
    monkeypatch.setattr(features, "_members", lambda *_a: {})
    spec = spec.model_copy(deep=True)
    spec.ingest["features"]["read"]["require"] = ["Z_not_there"]
    with pytest.raises(RouterEmptyError) as refused:
        features.execute(spec, {"bbox": _PORT_HURON})
    assert "Z_not_there" in str(refused.value)


# ---------------------------------------------------------------- an index

def test_each_index_record_is_a_position_and_the_package_it_links_is_read(monkeypatch, tmp_path):
    spec = registration.get_spec("fetch_storm_tracks_nhc_current")
    feed = {"activeStorms": [
        {"id": "al092026", "name": "Ida", "latitudeNumeric": 25.5, "longitudeNumeric": -88.1,
         "forecastTrack": {"zipFile": "https://example/al092026_5day_latest.zip"}},
        {"id": "ep012026", "name": "Ana", "latitudeNumeric": 14.0, "longitudeNumeric": -110.0, "forecastTrack": {}}]}
    monkeypatch.setattr(features, "get_bytes", lambda *_a, **_k: (json.dumps(feed).encode(), "application/json", ""))
    shape = tmp_path / "al092026_5day_pts.shp"
    gpd.GeoDataFrame({"TAU": [12, 24], "STORMNAME": ["Ida", "Ida"]}, geometry=[Point(-88.5, 26.0), Point(-89.0, 27.0)],
                     crs="EPSG:4326").to_file(shape)
    monkeypatch.setattr(features, "_path", lambda _s, _r, url: str(shape) if url.endswith(".zip") else "")
    both = _frame(features.execute(spec, {}))
    assert len(both) == 4 and set(both["name"].dropna()) == {"Ida", "Ana"}
    assert sorted(both["TAU"].dropna().astype(int)) == [12, 24]
    named = _frame(features.execute(spec, {"storm_name": "ida", "bbox": (-100.0, 20.0, -80.0, 30.0)}))
    assert len(named) == 3 and set(named["id"].dropna()) == {"al092026"}


def test_an_index_with_no_matching_record_refuses_by_name(monkeypatch):
    spec = registration.get_spec("fetch_storm_tracks_nhc_current")
    monkeypatch.setattr(features, "get_bytes", lambda *_a, **_k: (b'{"activeStorms": []}', "application/json", ""))
    with pytest.raises(RouterEmptyError) as quiet:
        features.execute(spec, {})
    assert "no record matching" in str(quiet.value)
    monkeypatch.setattr(features, "get_bytes", lambda *_a, **_k: (b'{"other": 1}', "application/json", ""))
    with pytest.raises(Exception) as changed:
        features.execute(spec, {})
    assert "schema may have changed" in str(changed.value)
