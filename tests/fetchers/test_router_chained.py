"""Offline tests for the chained-resolution mode, with no live calls.

Covers the mode primitives - the resolve pre-step, offset paging, and deduped,
bounded, best-effort detail enrichment - and each folded source's build, parse,
resolve and enrich hooks with the transport monkeypatched."""

from __future__ import annotations

import json
import os
import tempfile

import geopandas as gpd
import pytest

from trid3nt_contracts.source_spec import SourceSpec
from trid3nt.sources._router import router as R
from trid3nt.sources._router.errors import (RouterEmptyError,
                                                          RouterInputError,
                                                          RouterUpstreamError)
from trid3nt.sources._router.executors import chained_resolution as C
from trid3nt.sources._router.executors import http_json as _HJ
from trid3nt.sources._router.executors.chained_resolution import DetailResult
from trid3nt.sources._router.hooks import RequestPlan
from trid3nt.sources._router.spec import compose_specs_from_tree

_SPECS = compose_specs_from_tree()


def _spec(name: str) -> SourceSpec:
    return _SPECS[name]


def _run(name: str, raw: dict, url_map) -> gpd.GeoDataFrame:
    """Route the row end-to-end with _get serving canned bytes by URL substring."""
    spec = _spec(name)

    def fake_get(_spec, plan):
        for key, body in url_map.items():
            if key in plan.url:
                if isinstance(body, Exception):
                    raise body
                return body if isinstance(body, bytes) else json.dumps(body).encode()
        raise AssertionError(f"no canned body for {plan.url}")

    orig = C._get
    C._get = _HJ._get = fake_get
    try:
        params = R.validate_params(spec, dict(raw))
        if spec.hooks and spec.hooks.resolve_build:
            params = C.pre_resolve(spec, params)
        data = C.execute(spec, params)
    finally:
        C._get = _HJ._get = orig
    with tempfile.NamedTemporaryFile(suffix=".fgb", delete=False) as f:
        f.write(data)
        p = f.name
    try:
        return gpd.read_file(p)
    finally:
        os.unlink(p)


def _err(name: str, raw: dict, url_map):
    with pytest.raises(Exception) as ei:
        _run(name, raw, url_map)
    return ei.value




@pytest.mark.parametrize("name", [
    "noaa.nws.alerts.active_nationwide", "noaa.nwps.gauges",
])
def test_spec_loads_and_hooks_resolve(name):
    from trid3nt.sources._router.hooks import has_hook
    spec = _spec(name)
    assert spec.hooks is not None
    for pt in ("resolve_build", "resolve_parse", "build_request", "next_page", "enrich_plan", "enrich_merge"):
        hn = getattr(spec.hooks, pt)
        if hn:
            assert has_hook(hn), (name, pt, hn)




def test_fetch_detail_set_dedup_cap_besteffort():
    spec = _spec("noaa.nws.alerts.active_nationwide")
    calls = []

    def fake_get(_spec, plan):
        calls.append(plan.url)
        if "boom" in plan.url:
            raise RouterUpstreamError("upstream")
        return b"{}"

    orig = C._get
    C._get = _HJ._get = fake_get
    try:
        plans = [
            ("a", RequestPlan(url="http://x/a")),
            ("a", RequestPlan(url="http://x/a")),   # dup -> one fetch
            ("boom", RequestPlan(url="http://x/boom")),  # best-effort error, not raised
            ("b", RequestPlan(url="http://x/b")),
            ("c", RequestPlan(url="http://x/c")),   # over cap
        ]
        res = C.fetch_detail_set(spec, plans, cap=3)
    finally:
        C._get = _HJ._get = orig
    assert calls.count("http://x/a") == 1              # deduped
    assert res["a"].body == b"{}" and res["a"].error is None
    assert res["boom"].error is not None                # honest error, kept
    assert res["c"].error == "detail-fetch cap reached"  # capped, not silent-dropped
    assert set(res) == {"a", "boom", "b", "c"}



def _alert(event, geom=None, zones=None, ugc=None):
    props = {"event": event, "headline": "H", "severity": "Severe", "id": event}
    if zones is not None:
        props["affectedZones"] = zones
    if ugc is not None:
        props["geocode"] = {"UGC": ugc}
    return {"type": "Feature", "geometry": geom, "properties": props}


def test_alerts_event_filter_and_inline_geometry():
    fc = {"type": "FeatureCollection", "features": [
        _alert("Flood Warning", geom={"type": "Point", "coordinates": [-80.0, 26.0]}),
        _alert("Heat Advisory", geom={"type": "Point", "coordinates": [-80.0, 26.0]}),
    ]}
    gdf = _run("noaa.nws.alerts.active_nationwide", {"event_types": ["Flood Warning"], "status": "actual"},
               {"/alerts/active": fc})
    assert len(gdf) == 1 and gdf.iloc[0]["event"] == "Flood Warning"


def test_alerts_zone_enrichment_union_and_keep_null():
    zone_geom = {"type": "Polygon", "coordinates": [[[-80, 26], [-79, 26], [-79, 27], [-80, 27], [-80, 26]]]}
    fc = {"type": "FeatureCollection", "features": [
        _alert("Flood Warning", geom=None, zones=["https://api.weather.gov/zones/forecast/FLZ001"]),
        _alert("Flood Warning", geom=None, zones=["https://api.weather.gov/zones/forecast/FLZ999"]),  # unresolved
    ]}
    gdf = _run("noaa.nws.alerts.active_nationwide", {"event_types": ["Flood Warning"]},
               {"/alerts/active": fc,
                "zones/forecast/FLZ001": {"geometry": zone_geom},
                "zones/forecast/FLZ999": RouterUpstreamError("404")})
    # Both rows kept (never silent-drop); one has resolved geometry, one NULL.
    assert len(gdf) == 2
    assert int(gdf.geometry.notna().sum()) == 1
    assert int(gdf.geometry.isna().sum()) == 1


def test_alerts_bad_status_input_invalid():
    e = _err("noaa.nws.alerts.active_nationwide", {"status": "bogus"}, {"/alerts/active": {"type": "FeatureCollection", "features": []}})
    # status is a router enum -> validate_params rejects before the hook.
    assert isinstance(e, RouterInputError) and e.error_code == "NWS_CONUS_INPUT_INVALID"


def test_alerts_bad_area_input_invalid():
    e = _err("noaa.nws.alerts.active_nationwide", {"area": "Atlantis"}, {"/alerts/active": {"type": "FeatureCollection", "features": []}})
    assert isinstance(e, RouterInputError) and e.error_code == "NWS_CONUS_INPUT_INVALID"



def _gauge(lid, lon=-91.0, lat=30.5):
    return {"lid": lid, "name": lid, "latitude": lat, "longitude": lon,
            "status": {"observed": {"primary": 10.0, "floodCategory": "no_flooding"}, "forecast": {}}}


def test_river_bbox_no_gauges_is_an_empty_answer():
    """A box off a forecast reach is the source holding nothing there, not the
    caller asking wrong: a matched slot moves on to the next survivor."""
    e = _err("noaa.nwps.gauges", {"bbox": [-80.0, 24.0, -79.9, 24.1]},
             {"nwps/v1/gauges": {"gauges": []}})
    assert isinstance(e, RouterEmptyError) and e.error_code == "NWS_RIVER_FORECAST_NO_GAUGES"


def test_large_river_bbox_passes_validation():
    assert R.validate_params(_spec("noaa.nwps.gauges"), {"bbox": [-170.0, -80.0, 170.0, 80.0]})["bbox"]


def test_river_missing_selector_input_error():
    e = _err("noaa.nwps.gauges", {}, {"nwps": {"gauges": []}})
    assert isinstance(e, RouterInputError) and e.error_code == "NWS_RIVER_FORECAST_INPUT_ERROR"


def test_river_threshold_enrichment_joins_stages():
    detail = {"flood": {"categories": {"action": {"stage": 5.0}, "minor": {"stage": 8.0},
                                        "moderate": {"stage": 10.0}, "major": {"stage": 12.0}}}}
    gdf = _run("noaa.nwps.gauges",
               {"bbox": [-91.5, 30.0, -90.0, 31.0], "include_thresholds": True},
               {"gauges/ABCI1": detail,  # detail (more specific) checked first
                "v1/gauges": {"gauges": [_gauge("ABCI1")]}})
    row = gdf.iloc[0]
    assert row["flood.categories.action.stage"] == 5.0 and row["flood.categories.major.stage"] == 12.0


def _datums(*entries):
    return {"datums": {"vertical": {"value": [{"abbrev": a, "value": v} for a, v in entries]}}}


_STAGEFLOW = {"observed": {"data": [{"validTime": "2026-11-09T19:00:00Z", "primary": 2.5, "secondary": -999}]},
              "forecast": {"data": [{"validTime": "2026-11-09T20:00:00Z", "primary": 3.0, "secondary": 1.5},
                                     {"validTime": "2026-11-09T21:00:00Z", "primary": 3.5, "secondary": -999}]}}


def test_river_series_are_stamp_value_lines_per_quantity_with_the_gauge_zero():
    gdf = _run("noaa.nwps.gauges",
               {"bbox": [-91.5, 30.0, -90.0, 31.0], "include_series": True},
               {"stageflow": _STAGEFLOW, "gauges/ABCI1": {**_datums(("NGVD29", 1.55))},
                "v1/gauges": {"gauges": [_gauge("ABCI1")]}})
    row = gdf.iloc[0]
    # NWPS's own readings, its -999 gap sentinel read as null; the stage and the flow are two keys of one reading.
    assert json.loads(row["fcst_series"]) == [
        {"validTime": "2026-11-09T20:00:00Z", "primary": 3.0, "secondary": 1.5},
        {"validTime": "2026-11-09T21:00:00Z", "primary": 3.5, "secondary": None}]
    assert json.loads(row["obs_series"]) == [{"validTime": "2026-11-09T19:00:00Z", "primary": 2.5, "secondary": None}]
    assert row["gauge_datum_ft"] == 1.55 and row["vertical_datum"] == "NGVD29"


def test_river_detail_families_reach_every_gauge_in_the_box():
    from trid3nt.sources.noaa.nwps.gauges import hooks as nwps

    features = [{"properties": {"lid": f"G{i:03d}"}} for i in range(75)]
    plans = nwps.enrich_plan(_spec("noaa.nwps.gauges"),
                             {"bbox": [-91.5, 30.0, -90.0, 31.0], "include_thresholds": True,
                              "include_series": True}, features)
    keys = [key for key, _ in plans]
    every = [f"G{i:03d}" for i in range(75)]
    assert [k[4:] for k in keys if k.startswith("thr:")] == every
    assert [k[4:] for k in keys if k.startswith("ser:")] == every


def test_river_observed_series_is_kept_whole():
    observed = {"data": [{"validTime": f"2026-11-01T{i // 60:02d}:{i % 60:02d}:00Z", "primary": 1.0,
                          "secondary": 2.0} for i in range(200)]}
    gdf = _run("noaa.nwps.gauges",
               {"bbox": [-91.5, 30.0, -90.0, 31.0], "include_series": True},
               {"stageflow": {**_STAGEFLOW, "observed": observed}, "gauges/ABCI1": {**_datums(("NGVD29", 1.55))},
                "v1/gauges": {"gauges": [_gauge("ABCI1")]}})
    assert len(json.loads(gdf.iloc[0]["obs_series"])) == 200


def test_river_gauge_zero_is_not_stated_when_the_record_lists_two_frames():
    gdf = _run("noaa.nwps.gauges",
               {"bbox": [-91.5, 30.0, -90.0, 31.0], "include_series": True},
               {"stageflow": _STAGEFLOW, "gauges/ABCI1": _datums(("NGVD29", 1.55), ("NAVD88", 1.2)),
                "v1/gauges": {"gauges": [_gauge("ABCI1")]}})
    row = gdf.iloc[0]
    assert row["gauge_datum_ft"] is None and row["vertical_datum"] is None


def test_river_gauge_id_detail_mode():
    detail = {"lid": "CIDI4", "name": "gauge", "latitude": 30.5, "longitude": -91.0,
              "status": {"observed": {"primary": 3.0, "floodCategory": "action"}, "forecast": {}},
              "flood": {"categories": {"action": {"stage": 2.5}}}}
    gdf = _run("noaa.nwps.gauges", {"gauge_id": "CIDI4"},
               {"nwps/v1/gauges/CIDI4": detail})
    assert len(gdf) == 1
    assert gdf.iloc[0]["lid"] == "CIDI4" and gdf.iloc[0]["flood.categories.action.stage"] == 2.5



from trid3nt.sources.fema.openfema.disaster_declarations_summaries import hooks as _OF
from trid3nt.sources.noaa.ncei.storm_events import hooks as _SE


def _decl(fips_state, fips_county, dnum, itype, dtype="DR", date="2020-06-01T00:00:00.000Z",
          area="Area", ia=True, pa=False):
    return {"fipsStateCode": fips_state, "fipsCountyCode": fips_county, "disasterNumber": dnum,
            "incidentType": itype, "declarationType": dtype, "declarationDate": date,
            "designatedArea": area, "iaProgramDeclared": ia, "paProgramDeclared": pa}


def _fema_page(records):
    return {"DisasterDeclarationsSummaries": records}


_RECORDED_RI = (__import__("pathlib").Path(__file__).parents[1] / "fixtures" / "fetcher_fields"
                / "openfema_declarations_ri.json").read_bytes()


def test_openfema_every_declaration_is_a_row_with_every_field():
    """The recorded Rhode Island answer: six rows in, six rows out, OpenFEMA's own fields, no geometry, no county aggregate."""
    gdf = _run("fema.openfema.disaster_declarations_summaries", {"state_code": "RI"}, {"fema.gov": _RECORDED_RI})
    assert len(gdf) == 6 and gdf.geometry.isna().all()
    assert {"femaDeclarationString", "designatedArea", "fipsCountyCode", "hash"} <= set(gdf.columns)
    assert "county_fips" not in gdf.columns and "n_declarations" not in gdf.columns


def test_openfema_a_statewide_declaration_is_a_row_like_any_other():
    fema = _fema_page([_decl("44", "000", 5000, "Drought"), _decl("44", "001", 4001, "Flood")])
    gdf = _run("fema.openfema.disaster_declarations_summaries", {"state_code": "RI"}, {"fema.gov": fema})
    assert sorted(gdf["fipsCountyCode"]) == ["000", "001"]


def test_openfema_no_declaration_in_scope_is_the_typed_empty():
    exc = _err("fema.openfema.disaster_declarations_summaries", {"state_code": "RI"}, {"fema.gov": _fema_page([])})
    assert exc.error_code == "OPENFEMA_NO_DECLARATIONS"
    assert exc.retryable is False


def test_openfema_a_bbox_selects_the_states_and_clips_nothing():
    fema = _fema_page([_decl("44", "001", 4001, "Flood"), _decl("44", "003", 4003, "Fire")])
    gdf = _run("fema.openfema.disaster_declarations_summaries", {"bbox": [-71.45, 41.55, -71.28, 41.72]}, {"fema.gov": fema})
    assert set(gdf["fipsCountyCode"]) == {"001", "003"}


def test_openfema_build_request_pages_at_the_declared_offset():
    """The selector hook states the filter; the declared pagination states the window."""
    spec = _spec("fema.openfema.disaster_declarations_summaries")
    params = R.validate_params(spec, {"state_code": "RI"})
    plan = _OF.build_request(spec, {**params, "offset": 2000, "page_size": 1000})[0]
    assert plan.params["$skip"] == "2000" and plan.params["$top"] == "1000"
    assert plan.params["$filter"] == "state eq 'RI'"


def test_openfema_input_errors():
    spec = _spec("fema.openfema.disaster_declarations_summaries")
    for raw in ({}, {"state_code": "ZZ"}, {"state_code": "RI", "incident_type": "Frogs"},
                {"state_code": "RI", "start_year": 1800},
                {"bbox": [10.0, 10.0, 11.0, 11.0]}):
        with pytest.raises(RouterInputError) as ei:
            _OF.build_request(spec, R.validate_params(spec, raw))
        assert ei.value.error_code == "OPENFEMA_INPUT_ERROR"



import gzip as _gzip


def _run_http(name: str, raw: dict, url_map) -> gpd.GeoDataFrame:
    """Route an http_json + resolve-phase row, serving canned bytes by URL substring."""
    spec = _spec(name)

    def fake_get(_spec, plan):
        for key, body in url_map.items():
            if key in plan.url:
                if isinstance(body, Exception):
                    raise body
                return body if isinstance(body, bytes) else json.dumps(body).encode()
        raise AssertionError(f"no canned body for {plan.url}")

    o1, o2 = C._get, _HJ._get
    C._get = fake_get
    _HJ._get = fake_get
    try:
        params = R.validate_params(spec, dict(raw))
        params = C.pre_resolve(spec, params)
        data = _HJ.execute(spec, params)
    finally:
        C._get = _HJ._get = o1
        _HJ._get = o2
    with tempfile.NamedTemporaryFile(suffix=".fgb", delete=False) as f:
        f.write(data)
        p = f.name
    try:
        return gpd.read_file(p)
    finally:
        os.unlink(p)


_INDEX_HTML = (
    '<a href="StormEvents_details-ftp_v1.0_d2022_c20230101.csv.gz">f</a>'
    '<a href="StormEvents_details-ftp_v1.0_d2022_c20240517.csv.gz">f</a>'
    '<a href="StormEvents_details-ftp_v1.0_d2021_c20230101.csv.gz">f</a>'
).encode()

_CSV = (
    "EVENT_ID,EVENT_TYPE,STATE,BEGIN_LAT,BEGIN_LON,BEGIN_DATE_TIME,END_DATE_TIME,"
    "INJURIES_DIRECT,DEATHS_DIRECT,DEATHS_INDIRECT,DAMAGE_PROPERTY,MAGNITUDE,EPISODE_NARRATIVE\n"
    "1,Tornado,OKLAHOMA,35.5,-97.5,28-SEP-22 14:00:00,28-SEP-22 14:30:00,0,0,0,10.00K,,narr1\n"
    "2,Flood,FLORIDA,27.5,-81.5,29-SEP-22 06:00:00,29-SEP-22 12:00:00,1,0,0,5.00K,,narr2\n"
    "3,Hail,OKLAHOMA,36.1,-95.9,01-MAY-22 20:00:00,01-MAY-22 20:15:00,0,0,0,1.00K,1.75,narr3\n"
)


def _csv_gz(text=_CSV):
    return _gzip.compress(text.encode())


def test_storm_resolve_picks_newest_processed_date():
    spec = _spec("noaa.ncei.storm_events")

    def fake_get(_spec, plan):
        return _INDEX_HTML

    o = C._get
    C._get = _HJ._get = fake_get
    try:
        merged = C.pre_resolve(spec, R.validate_params(spec, {"year": 2022}))
    finally:
        C._get = _HJ._get = o
    urls = merged["_csv_urls"]
    assert len(urls) == 1 and urls[0].endswith("d2022_c20240517.csv.gz")  # newest c-date wins


def test_storm_resolve_missing_year_upstream():
    spec = _spec("noaa.ncei.storm_events")

    def fake_get(_spec, plan):
        return _INDEX_HTML

    o = C._get
    C._get = _HJ._get = fake_get
    try:
        params = R.validate_params(spec, {"year": 1999})
        with pytest.raises(RouterUpstreamError) as ei:
            C.pre_resolve(spec, params)
    finally:
        C._get = _HJ._get = o
    assert ei.value.error_code == "STORM_EVENTS_UPSTREAM_ERROR"


def test_storm_state_and_event_filter():
    gdf = _run_http("noaa.ncei.storm_events", {"year": 2022, "state": "OK", "event_types": ["Tornado"]},
                    {"d2022_c20240517": _csv_gz(), "csvfiles/": _INDEX_HTML})
    assert set(gdf["EVENT_ID"].astype(str)) == {"1"}
    assert gdf.iloc[0]["EVENT_TYPE"] == "Tornado"


def test_storm_bbox_filter():
    gdf = _run_http("noaa.ncei.storm_events", {"year": 2022, "bbox": [-98.0, 34.0, -95.0, 37.0]},
                    {"d2022_c20240517": _csv_gz(), "csvfiles/": _INDEX_HTML})
    # OK points (35.5,-97.5) + (36.1,-95.9) fall in bbox; FL point does not.
    assert set(gdf["EVENT_ID"].astype(str)) == {"1", "3"}


def test_storm_empty_after_filter():
    exc = _err_http("noaa.ncei.storm_events", {"year": 2022, "state": "RI"},
                    {"d2022_c20240517": _csv_gz(), "csvfiles/": _INDEX_HTML})
    assert exc.error_code == "STORM_EVENTS_EMPTY" and exc.retryable is False


def test_storm_corrupt_gzip_upstream():
    exc = _err_http("noaa.ncei.storm_events", {"year": 2022, "state": "OK"},
                    {"d2022_c20240517": b"not-a-gzip", "csvfiles/": _INDEX_HTML})
    assert exc.error_code == "STORM_EVENTS_UPSTREAM_ERROR"


def test_storm_input_errors():
    spec = _spec("noaa.ncei.storm_events")
    # year out of range -> declarative ARG_INVALID.
    with pytest.raises(RouterInputError) as ei:
        R.validate_params(spec, {"year": 1800})
    assert ei.value.error_code == "STORM_EVENTS_ARG_INVALID"
    # bad state / bad window -> resolve_build validation.
    for raw in ({"year": 2022, "state": "Atlantis"},
                {"year": 2022, "begin_date": "2022-05-05", "end_date": "2022-01-01"}):
        with pytest.raises(RouterInputError) as ei:
            _SE.resolve_build(spec, R.validate_params(spec, raw))
        assert ei.value.error_code == "STORM_EVENTS_ARG_INVALID"


def _err_http(name, raw, url_map):
    with pytest.raises(Exception) as ei:
        _run_http(name, raw, url_map)
    return ei.value


def test_every_row_reads_its_moment_by_the_time_member_its_source_maps():
    rows = _spec("noaa.nwps.gauges").coverage
    assert {row.fields["time"].field for row in rows} == {"status.forecast.validTime"}
