"""Offline tests for the tier-3 hook contract, with no live calls.

Covers the registry - resolve, duplicate and row-load validation - each source's
request build and its bespoke input validation, each parse's field extraction with
its honest-empty and too-large typed errors, and the JSON executor end to end
across a multi-request join and paging, with the transport monkeypatched."""

from __future__ import annotations

import json

import geopandas as gpd
import pytest

from trid3nt_contracts.source_spec import SourceSpec
from trid3nt.sources._router import registration as reg
from trid3nt.sources._router.errors import (
    RouterEmptyError,
    RouterInputError,
    RouterUpstreamError,
)
from trid3nt.sources._router import router as _router_mod
from trid3nt.sources._router.executors import http_json, vector_fgb
from trid3nt.sources._router.hooks import (
    HOOK_REGISTRY,
    HookResolutionError,
    RequestPlan,
    has_hook,
    register_hook,
    resolve_hook,
)
from trid3nt.sources._router.spec import compose_specs_from_tree

_SPECS = compose_specs_from_tree()


def _spec(name: str) -> SourceSpec:
    return _SPECS[name]


def _fgb_records(feats, spec) -> gpd.GeoDataFrame:
    import os
    import tempfile

    data = vector_fgb.features_to_fgb_bytes(feats, spec, {})
    with tempfile.NamedTemporaryFile(suffix=".fgb", delete=False) as f:
        f.write(data)
        p = f.name
    try:
        return gpd.read_file(p)
    finally:
        os.unlink(p)




def test_all_hooks_registered():
    for name in (
        "ncei_tsunami.build_request", "ncei_tsunami.parse_response",
        "usgs_volcano.parse_response", "nws_event.build_request",
        "usace_nsi.build_request",
    ):
        assert has_hook(name) and callable(resolve_hook(name))


def test_the_declared_rows_name_no_parse_hook():
    """A row whose walk the field map states declares no parse hook: the switch
    would take the hook and the declaration would never be read."""
    for name in ("noaa.nws.alerts.active_scoped", "usace.nsi"):
        assert _spec(name).hooks.parse_response is None


def test_resolve_unknown_raises():
    with pytest.raises(HookResolutionError):
        resolve_hook("nope.nope")


def test_duplicate_registration_raises():
    with pytest.raises(HookResolutionError):
        register_hook("ncei_tsunami.build_request")(lambda *a: None)


def test_register_spec_rejects_unknown_hook():
    bad = _spec("noaa.ncei.tsunamis").model_copy(
        update={"hooks": _spec("noaa.ncei.tsunamis").hooks.model_copy(update={"build_request": "ghost.hook"})}
    )
    with pytest.raises(HookResolutionError):
        reg._validate_hooks(bad)




def test_eq_request_is_a_declared_template():
    """The FDSN query is the ingest.request template over the validated params."""
    spec = _spec("usgs.comcat.earthquakes")
    assert spec.hooks is None                       # the row carries no source code
    params = _router_mod.validate_params(spec, {
        "bbox": [-122.5, 37.0, -120.0, 39.0], "start_date": "2019-07-04",
        "end_date": "2019-07-07", "min_magnitude": 4.5})
    plan = http_json._plans(spec, params)[0]
    assert plan.url == "https://earthquake.usgs.gov/fdsnws/event/1/query"
    assert plan.params["format"] == "geojson"
    assert plan.params["minmagnitude"] == "4.5"
    assert plan.params["minlongitude"] == "-122.5" and plan.params["maxlatitude"] == "39.0"
    # A bare ISO date parses via datetime.fromisoformat to 00:00:00 (py3.11+).
    assert plan.params["starttime"] == "2019-07-04T00:00:00"
    assert plan.params["endtime"] == "2019-07-07T00:00:00"


def test_eq_multi_year_window_reaches_the_query():
    spec = _spec("usgs.comcat.earthquakes")
    params = _router_mod.validate_params(spec, {"start_date": "2019-01-01", "end_date": "2021-01-01"})
    assert http_json._plans(spec, params)[0].params["endtime"].startswith("2021-01-01")


def test_eq_unset_param_drops_its_key_and_window_defaults():
    """An unset param drops its key rather than sending "None", and the declared
    date_window fills the relative default window AFTER the cache key."""
    spec = _spec("usgs.comcat.earthquakes")
    params = _router_mod.validate_params(spec, {"min_magnitude": 2.5})
    q = http_json._plans(spec, params)[0].params
    assert "minlongitude" not in q and "maxlatitude" not in q
    assert q["starttime"] < q["endtime"]


@pytest.mark.parametrize("kw", [
    {"start_date": "2020-05-01", "end_date": "2020-01-01"},
    {"start_date": "not-a-date"},
])
def test_eq_window_refusals(kw):
    spec = _spec("usgs.comcat.earthquakes")
    with pytest.raises(RouterInputError) as ei:
        http_json._plans(spec, _router_mod.validate_params(spec, kw))
    assert ei.value.error_code == "USGS_EARTHQUAKES_INPUT_ERROR"


def test_eq_magnitude_range_is_a_param_gate():
    spec = _spec("usgs.comcat.earthquakes")
    with pytest.raises(RouterInputError) as ei:
        _router_mod.validate_params(spec, {"min_magnitude": 99.0})
    assert ei.value.error_code == "USGS_EARTHQUAKES_INPUT_ERROR"


_EQ_BODY = json.dumps({"type": "FeatureCollection", "metadata": {"count": 1}, "features": [
    {"id": "nc1", "geometry": {"type": "Point", "coordinates": [-121.0, 38.0, 5.2]},
     "properties": {"mag": 4.1, "magType": "mw", "place": "X", "time": 1600000000000,
                    "tsunami": 0, "felt": 3, "sig": 100, "net": "nc", "status": "reviewed",
                    "type": "earthquake", "url": "http://u"}},
]}).encode()


_EQ_PROPERTIES = ["mag", "magType", "place", "time", "tsunami", "felt", "sig", "net", "status", "type", "url",
                  "id", "depth_km", "time_utc", "updated_utc"]


def test_eq_body_walk_keeps_the_feature_properties_and_produces_what_sits_outside_them():
    """The declared body walks features, builds the 2D point off the coordinate paths, keeps the
    feature's properties whole and produces the id at the top, the depth off the Z and the instants."""
    spec = _spec("usgs.comcat.earthquakes")
    feats = http_json._features(spec, {}, [_EQ_BODY])
    assert feats[0]["geometry"]["coordinates"] == [-121.0, 38.0]
    props = vector_fgb.apply_ingest_transforms(feats, spec, {})[0]["properties"]
    assert props["id"] == "nc1" and props["depth_km"] == 5.2 and props["mag"] == 4.1
    assert props["time"] == 1600000000000 and props["time_utc"] == "2020-09-13T12:26:40Z"
    assert props["updated_utc"] is None and "updated" not in props
    assert props["magType"] == "mw" and props["net"] == "nc"
    g = _fgb_records(feats, spec)
    assert set(_EQ_PROPERTIES) <= set(g.columns)


def test_eq_declared_empty():
    spec = _spec("usgs.comcat.earthquakes")
    with pytest.raises(RouterEmptyError) as ee:
        http_json._features(spec, {}, [json.dumps(
            {"type": "FeatureCollection", "features": []}).encode()])
    assert ee.value.error_code == "USGS_EARTHQUAKES_NO_EVENTS"


def test_eq_follows_a_full_page_at_the_one_based_offset(monkeypatch):
    spec = _spec("usgs.comcat.earthquakes")
    seen = []

    def fetch(spec, plan):
        seen.append(plan.params)
        return json.dumps({"type": "FeatureCollection", "features": [{}] * (20000 if len(seen) == 1 else 1)}).encode()

    monkeypatch.setattr(http_json, "_get", fetch)
    bodies = http_json.fetch_bodies(spec, _router_mod.validate_params(spec, {}))
    assert len(bodies) == 2
    assert [query["offset"] for query in seen] == ["1", "20001"]
    assert seen[0]["limit"] == "20000" and seen[0]["endtime"] == seen[1]["endtime"]


def test_eq_body_rejects_non_featurecollection():
    spec = _spec("usgs.comcat.earthquakes")
    with pytest.raises(RouterUpstreamError):
        http_json._features(spec, {}, [json.dumps({"type": "NotAFC"}).encode()])


def test_eq_non_finite_coordinates_are_dropped():
    """A feature the source cannot place is dropped by the declared geometry filter,
    never emitted at a fabricated origin."""
    spec = _spec("usgs.comcat.earthquakes")
    body = json.dumps({"type": "FeatureCollection", "features": [
        {"id": "bad", "geometry": {"type": "Point", "coordinates": ["x", None]},
         "properties": {"mag": 1.0}},
        {"id": "ok", "geometry": {"type": "Point", "coordinates": [-121.0, 38.0]},
         "properties": {"mag": 1.0}},
    ]}).encode()
    kept = vector_fgb.apply_ingest_transforms(http_json._features(spec, {}, [body]), spec, {})
    assert [f["properties"]["id"] for f in kept] == ["ok"]


def test_tsu_build_request_mode_page_bbox():
    spec = _spec("noaa.ncei.tsunamis")
    br = resolve_hook(spec.hooks.build_request)
    plans = br(spec, {"bbox": [135, 30, 150, 45], "min_year": 1900, "max_year": 2024, "observation_type": "runups", "page": 3})
    u = plans[0].url
    assert "/runups?" in u and "page=3" in u and "minLatitude=30" in u and "itemsPerPage=200" in u


@pytest.mark.parametrize("kw,code", [
    ({"min_year": 2020, "max_year": 1990}, "TSUNAMI_EVENTS_INPUT_ERROR"),
    ({"min_year": 9999}, "TSUNAMI_EVENTS_INPUT_ERROR"),
    ({"observation_type": "garbage"}, "TSUNAMI_EVENTS_INPUT_ERROR"),
])
def test_tsu_build_request_input_errors(kw, code):
    spec = _spec("noaa.ncei.tsunamis")
    br = resolve_hook(spec.hooks.build_request)
    with pytest.raises(RouterInputError) as ei:
        br(spec, kw)
    assert ei.value.error_code == code


def test_tsu_parse_events_and_runups():
    spec = _spec("noaa.ncei.tsunamis")
    pr = resolve_hook(spec.hooks.parse_response)
    ev = json.dumps({"items": [{"id": 7, "latitude": 38.3, "longitude": 142.4, "year": 2011,
        "causeCode": 1, "eqMagnitude": 9.1, "maxWaterHeight": 38.9, "deathsTotal": 18000, "numRunups": 5}]}).encode()
    feats = pr(spec, {"observation_type": "events"}, [ev])
    p = {**feats[0]["properties"], **feats[0]["produced"]}
    assert p["cause"] == "Earthquake" and p["maxWaterHeight"] == 38.9 and p["deathsTotal"] == 18000 and p["observation_type"] == "event"
    ru = json.dumps({"items": [{"id": 8, "latitude": 38.3, "longitude": 142.4, "year": 2011,
        "sourceCauseCode": 1, "sourceEqMagnitude": 9.1, "runupHt": 9.3, "distFromSource": 120.0}]}).encode()
    found = pr(spec, {"observation_type": "runups"}, [ru])[0]
    fr = {**found["properties"], **found["produced"]}
    assert fr["runupHt"] == 9.3 and fr["distFromSource"] == 120.0 and fr["observation_type"] == "runup"


def test_tsu_parse_empty_raises_no_events():
    spec = _spec("noaa.ncei.tsunamis")
    pr = resolve_hook(spec.hooks.parse_response)
    with pytest.raises(RouterEmptyError) as ee:
        pr(spec, {"observation_type": "events"}, [json.dumps({"items": []}).encode()])
    assert ee.value.error_code == "TSUNAMI_EVENTS_NO_EVENTS"


def test_tsu_paging_loop_reads_all_declared_pages(monkeypatch):
    spec = _spec("noaa.ncei.tsunamis")
    # 2-page response; page 1 declares totalPages=2. Executor concatenates.
    pages = {
        1: json.dumps({"totalItems": 2, "totalPages": 2, "items": [{"id": 1, "latitude": 38.0, "longitude": 142.0, "year": 2011, "causeCode": 1}]}).encode(),
        2: json.dumps({"totalItems": 2, "totalPages": 2, "items": [{"id": 2, "latitude": 38.1, "longitude": 142.1, "year": 2011, "causeCode": 1}]}).encode(),
    }
    def fake_get(spec_, plan):
        pg = int(dict(x.split("=") for x in plan.url.split("?")[1].split("&"))["page"])
        return pages[pg]
    monkeypatch.setattr(http_json, "_get", fake_get)
    bodies = http_json.fetch_bodies(spec, {"observation_type": "events", "min_year": 2011, "max_year": 2011})
    assert len(bodies) == 2
    feats = resolve_hook(spec.hooks.parse_response)(spec, {"observation_type": "events"}, bodies)
    assert len(feats) == 2
    # Continue through every declared page.
    big = json.dumps({"totalItems": 99999, "totalPages": 99, "items": [{"id": 1, "latitude": 1, "longitude": 1, "year": 2011, "causeCode": 1}]}).encode()
    monkeypatch.setattr(http_json, "_get", lambda s, p: big)
    assert len(http_json.fetch_bodies(spec, {"observation_type": "events"})) == 99




def test_vol_request_is_the_two_declared_endpoints():
    spec = _spec("usgs.hans.volcano_alerts")
    plans = http_json._plans(spec, {})
    assert len(plans) == 2 and "getMonitoredVolcanoes" in plans[0].url and "getUSVolcanoes" in plans[1].url


def test_vol_execute_joins_and_serializes(monkeypatch):
    spec = _spec("usgs.hans.volcano_alerts")
    alerts = json.dumps([{"vnum": "332010", "volcano_name": "Kilauea", "alert_level": "watch", "color_code": "orange", "obs_abbr": "hvo"}]).encode()
    coords = json.dumps([{"vnum": "332010", "volcano_name": "Kilauea", "latitude": 19.42, "longitude": -155.29, "elevation_meters": 1222, "region": "Hawaii"}]).encode()
    seq = iter([alerts, coords])
    monkeypatch.setattr(http_json, "_get", lambda s, p: next(seq))
    data = http_json.execute(spec, {})
    import os
    import tempfile
    with tempfile.NamedTemporaryFile(suffix=".fgb", delete=False) as f:
        f.write(data)
        p = f.name
    try:
        g = gpd.read_file(p)
    finally:
        os.unlink(p)
    assert len(g) == 1 and g.iloc[0]["alert.alert_level"] == "watch" and int(g.iloc[0]["alert_rank"]) == 2
    assert g.iloc[0]["us_volcano.region"] == "Hawaii" and g.iloc[0]["us_volcano.elevation_meters"] == 1222


@pytest.mark.parametrize("bodies,params", [
    ([b"[]", b"[]"], {}),  # empty monitored
    ([json.dumps([{"vnum": "1", "alert_level": "watch"}]).encode(), b"[]"], {}),  # no coord join
])
def test_vol_parse_honest_empty(bodies, params):
    spec = _spec("usgs.hans.volcano_alerts")
    with pytest.raises(RouterEmptyError) as ee:
        resolve_hook(spec.hooks.parse_response)(spec, params, bodies)
    assert ee.value.error_code == "USGS_VOLCANO_ALERTS_NO_VOLCANOES"


def test_vol_parse_bbox_filter_excludes():
    spec = _spec("usgs.hans.volcano_alerts")
    alerts = json.dumps([{"vnum": "332010", "alert_level": "watch", "color_code": "orange"}]).encode()
    coords = json.dumps([{"vnum": "332010", "latitude": 19.42, "longitude": -155.29}]).encode()
    with pytest.raises(RouterEmptyError):
        resolve_hook(spec.hooks.parse_response)(spec, {"bbox": [-100, 40, -90, 45]}, [alerts, coords])




def test_nws_build_request_url_state_and_events():
    spec = _spec("noaa.nws.alerts.active_scoped")
    br = resolve_hook(spec.hooks.build_request)
    vp = _router_mod.validate_params(spec, {"area": "FL", "event_types": ["Flood Warning", "Coastal Flood Watch"]})
    u = br(spec, vp)[0].url
    assert "/alerts/active?" in u and "area=FL" in u and "status=actual" in u and "message_type=alert" in u
    # str_list sorted + repeated &event= per entry.
    assert "event=Coastal%20Flood%20Watch" in u and "event=Flood%20Warning" in u


def test_nws_build_request_area_name_canonicalizes():
    spec = _spec("noaa.nws.alerts.active_scoped")
    br = resolve_hook(spec.hooks.build_request)
    vp = _router_mod.validate_params(spec, {"area": "Texas"})
    assert "area=TX" in br(spec, vp)[0].url


@pytest.mark.parametrize("kw,ok", [
    ({"area": "Nowhereland"}, False),   # unrecognized area -> INPUT_INVALID (build hook)
    ({"area": "12071"}, True),          # a FIPS builds a URL (NWS rejects it live -- twin defect)
])
def test_nws_build_request_area_validation(kw, ok):
    spec = _spec("noaa.nws.alerts.active_scoped")
    br = resolve_hook(spec.hooks.build_request)
    vp = _router_mod.validate_params(spec, kw)
    if ok:
        assert br(spec, vp)[0].url
    else:
        with pytest.raises(RouterInputError) as ei:
            br(spec, vp)
        assert ei.value.error_code == "NWS_EVENT_INPUT_INVALID"


def test_nws_bad_status_enum_input_invalid():
    spec = _spec("noaa.nws.alerts.active_scoped")
    with pytest.raises(RouterInputError) as ei:
        _router_mod.validate_params(spec, {"area": "FL", "status": "bogus"})
    assert ei.value.error_code == "NWS_EVENT_INPUT_INVALID"


def test_nws_declared_walk_keeps_props_and_drops_null_geometry():
    spec = _spec("noaa.nws.alerts.active_scoped")
    body = json.dumps({"type": "FeatureCollection", "features": [
        {"geometry": {"type": "Polygon", "coordinates": [[[-81.0, 26.0], [-80.0, 26.0], [-80.0, 27.0], [-81.0, 26.0]]]},
         "properties": {"event": "Flood Warning", "severity": "Severe", "id": "urn:x:1",
                        "geocode": {"UGC": ["FLZ048"]}}},
        {"geometry": None, "properties": {"event": "Winter Storm Watch", "id": "urn:x:2"}},  # zone-only -> dropped
    ]}).encode()
    g = _fgb_records(http_json._features(spec, {}, [body]), spec)
    assert len(g) == 1 and g.iloc[0]["event"] == "Flood Warning"
    # every property is kept, and a nested one lands under its dotted name.
    assert {"event", "severity", "id", "geocode.UGC"} <= set(g.columns)
    assert isinstance(g.iloc[0]["id"], str) and g.iloc[0]["geocode.UGC"] == '["FLZ048"]'


def test_nws_declared_walk_empty_and_bad_body():
    spec = _spec("noaa.nws.alerts.active_scoped")
    assert http_json._features(
        spec, {}, [json.dumps({"type": "FeatureCollection", "features": []}).encode()]) == []
    with pytest.raises(RouterUpstreamError) as ue:
        http_json._features(spec, {}, [json.dumps({"type": "NotAFC"}).encode()])
    assert ue.value.error_code == "NWS_EVENT_UPSTREAM_ERROR"




def test_nsi_build_request_post_body():
    spec = _spec("usace.nsi")
    br = resolve_hook(spec.hooks.build_request)
    vp = _router_mod.validate_params(spec, {"bbox": [-81.88, 26.62, -81.86, 26.66]})
    plan = br(spec, vp)[0]
    assert plan.method == "POST" and plan.params == {"fmt": "fc"}
    assert plan.json_body["type"] == "FeatureCollection"
    ring = plan.json_body["features"][0]["geometry"]["coordinates"][0]
    assert ring[0] == [-81.88, 26.62] and ring[-1] == ring[0] and len(ring) == 5


def test_nsi_build_request_oversized_bbox_input_invalid():
    spec = _spec("usace.nsi")
    br = resolve_hook(spec.hooks.build_request)
    vp = _router_mod.validate_params(spec, {"bbox": [-100.0, 30.0, -97.0, 33.0]})  # >1 deg/axis
    with pytest.raises(RouterInputError) as ei:
        br(spec, vp)
    assert ei.value.error_code == "USACE_NSI_INPUT_INVALID"


def test_nsi_declared_walk_keeps_every_field():
    spec = _spec("usace.nsi")
    body = json.dumps({"type": "FeatureCollection", "features": [
        {"geometry": {"type": "Point", "coordinates": [-81.87, 26.63]},
         "properties": {"fd_id": 7, "occtype": "RES1", "val_struct": 250000.0, "st_damcat": "RES"}},
        {"geometry": None, "properties": {"fd_id": 8, "occtype": "COM1"}},  # dropped
    ]}).encode()
    g = _fgb_records(http_json._features(spec, {}, [body]), spec)
    assert len(g) == 1
    assert set(g.columns) == {"fd_id", "occtype", "val_struct", "st_damcat", "geometry"}
    assert g.iloc[0]["occtype"] == "RES1"
    assert g.iloc[0]["val_struct"] == 250000.0 and g.iloc[0]["fd_id"] == 7


def test_nsi_message_body_and_empty():
    spec = _spec("usace.nsi")
    with pytest.raises(RouterUpstreamError) as ue:
        http_json._features(spec, {}, [json.dumps({"message": "boom"}).encode()])
    assert ue.value.error_code == "USACE_NSI_UPSTREAM_ERROR"
    assert http_json._features(
        spec, {}, [json.dumps({"type": "FeatureCollection", "features": []}).encode()]) == []


def test_nsi_post_transport_executor_end_to_end(monkeypatch):
    """The POST plan flows through http_json.execute (transport monkeypatched)."""
    spec = _spec("usace.nsi")
    fc = json.dumps({"type": "FeatureCollection", "features": [
        {"geometry": {"type": "Point", "coordinates": [-81.87, 26.63]},
         "properties": {"fd_id": 1, "occtype": "RES1", "val_struct": 100000.0}},
    ]}).encode()
    monkeypatch.setattr(http_json, "_get", lambda s, p: fc)
    data = http_json.execute(spec, _router_mod.validate_params(spec, {"bbox": [-81.88, 26.62, -81.86, 26.66]}))
    import os
    import tempfile
    with tempfile.NamedTemporaryFile(suffix=".fgb", delete=False) as f:
        f.write(data)
        pth = f.name
    try:
        gdf = gpd.read_file(pth)
    finally:
        os.unlink(pth)
    assert len(gdf) == 1 and gdf.iloc[0]["occtype"] == "RES1"
