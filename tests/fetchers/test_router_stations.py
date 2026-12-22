"""The station siblings, folded onto the existing router phases.

They needed no new machinery, so what is carried here is the value-bearing offline
coverage: registration parity and the composition primitives - multi-state
discovery, the station-by-day enrich expansion, the batched null-tolerant merge
and the sensor-to-parameter join - plus the keyed missing-key parity."""

from __future__ import annotations

import json
import tempfile
from pathlib import Path
from unittest.mock import patch

import geopandas as gpd
import pytest

from trid3nt.entries import CATALOGS
SOURCE_ENTRIES = CATALOGS["source"]
from trid3nt.sources._router import router
from trid3nt.sources._router.executors import (
    chained_resolution as cr,
)
from trid3nt.sources._router.executors import http_json
from trid3nt.sources._router.registration import _SPEC_REGISTRY
from trid3nt.sources._router.spec import load_spec_from_path

_FETCHERS = Path("trid3nt/sources")
_SPECS = {
    "iem.asos": _FETCHERS / "iem/asos/record.yaml",
    "iem.raws": _FETCHERS / "iem/raws/record.yaml",
    "usda.nrcs.awdb": _FETCHERS / "usda/nrcs/awdb/record.yaml",
    "epa.airnow.aq_data": _FETCHERS / "epa/airnow/aq_data/record.yaml",
    "openaq.locations": _FETCHERS / "openaq/locations/record.yaml",
}


def _spec(name: str):
    return load_spec_from_path(_SPECS[name])


def _gdf(fgb: bytes):
    with tempfile.NamedTemporaryFile(suffix=".fgb", delete=False) as f:
        f.write(fgb)
        p = f.name
    return gpd.read_file(p, engine="pyogrio")




@pytest.mark.parametrize("name", list(_SPECS))
def test_spec_served_under_twin_name(name):
    assert name in SOURCE_ENTRIES
    assert name in _SPEC_REGISTRY
    assert "_router._promoted" in SOURCE_ENTRIES[name].fn.__module__




def test_asos_resolve_discovers_and_parses_obs():
    spec = _spec("iem.asos")
    geo = json.dumps({"features": [
        {"id": "RSW", "geometry": {"coordinates": [-81.75, 26.53]}, "properties": {"sname": "FT MYERS"}},
        {"id": "APF", "geometry": {"coordinates": [-81.77, 26.15]}, "properties": {"sname": "NAPLES"}},
    ]}).encode()
    csv = (b"station,valid,lon,lat,elevation,tmpf,dwpf,sknt,drct,gust,alti,mslp,vsby,wxcodes,skyc1,skyl1\n"
           b"RSW,2024-09-26 00:00,-81.75,26.53,9,86,75,6,290,null,29.99,1014.8,10,null,CLR,null\n"
           b"APF,2024-09-26 00:00,-81.77,26.15,8,84,74,5,300,null,29.98,1014.5,10,null,CLR,null\n")

    def fake_get(spec_, plan):
        return csv if plan.url.endswith("asos.py") else geo

    raw = {"bbox": [-82.5, 25.8, -81.0, 27.5], "start_time": "2024-09-26", "end_time": "2024-09-27"}
    params = router.validate_params(spec, raw)
    with patch.object(cr, "_get", fake_get), patch.object(http_json, "_get", fake_get):
        params = cr.pre_resolve(spec, params)
        assert sorted(params["_station_ids"]) == ["APF", "RSW"]
    with patch.object(http_json, "_get", fake_get):
        g = _gdf(http_json.execute(spec, params))
    assert len(g) == 2
    assert sorted(g["station"].tolist()) == ["APF", "RSW"]


def test_asos_no_stations_raises_empty():
    spec = _spec("iem.asos")
    empty = json.dumps({"features": []}).encode()
    raw = {"bbox": [-30.0, 10.0, -20.0, 20.0], "start_time": "2024-09-26", "end_time": "2024-09-27"}
    params = router.validate_params(spec, raw)
    with patch.object(cr, "_get", lambda s, p: empty), patch.object(http_json, "_get", lambda s, p: empty):
        with pytest.raises(Exception) as exc:
            cr.pre_resolve(spec, params)
    assert exc.value.error_code == "ASOS_METAR_EMPTY"


def test_asos_future_start_rejected():
    spec = _spec("iem.asos")
    raw = {"bbox": [-82.5, 25.8, -81.0, 27.5], "start_time": "2099-01-01"}
    params = router.validate_params(spec, raw)
    with patch.object(cr, "_get", lambda s, p: b"{}"), patch.object(http_json, "_get", lambda s, p: b"{}"):
        with pytest.raises(Exception) as exc:
            cr.pre_resolve(spec, params)
    assert exc.value.error_code == "ASOS_METAR_INPUT_ERROR"




def test_raws_enrich_expands_and_best_effort_survives():
    spec = _spec("iem.raws")
    geo = json.dumps({"features": [
        {"id": "CISC1", "geometry": {"coordinates": [-120.3, 38.9]},
         "properties": {"sid": "CISC1", "sname": "CALDOR RAWS", "elevation": 1800, "state": "CA",
                        "network": "CA_DCP"}},
    ]}).encode()
    day = json.dumps({"data": [
        {"utc_valid": "2024-09-01T00:00Z", "tmpf": "70", "XRIRGZZ": "30", "sknt": "5", "drct": "280",
         "VBIRGZZ": "9", "URHRGZZ": "600", "PCIRGZZ": "0"},
        {"utc_valid": "2024-09-01T01:00Z", "tmpf": "68", "XRIRGZZ": "32", "sknt": "4", "drct": "290",
         "VBIRGZZ": "8", "URHRGZZ": "0", "PCIRGZZ": "0"},
    ]}).encode()

    def fake_get(spec_, plan):
        if "obhistory" in plan.url:
            # The 09-01 date succeeds; 09-02 raises (best-effort skip)
            if plan.params.get("date") == "2024-09-02":
                from trid3nt.sources._router.errors import router_upstream_error
                raise router_upstream_error(spec.error_code_prefix, "boom")
            return day
        return geo

    raw = {"bbox": [-121.0, 38.5, -119.5, 39.5], "start_time": "2024-09-01", "end_time": "2024-09-02"}
    params = router.validate_params(spec, raw)
    with patch.object(cr, "_get", fake_get), patch.object(http_json, "_get", fake_get):
        params = cr.pre_resolve(spec, params)
        g = _gdf(cr.execute(spec, params))
    # 1 station x 1 good day x 2 obs = 2 rows (the failed 2nd day is skipped, station survives)
    assert len(g) == 2
    assert set(g["sid"]) == {"CISC1"}
    assert {"sname", "elevation", "network", "utc_valid", "tmpf", "VBIRGZZ"} <= set(g.columns)


def test_raws_no_stations_raises_empty():
    spec = _spec("iem.raws")
    geo = json.dumps({"features": [
        {"id": "NOTRAWS", "geometry": {"coordinates": [-120.3, 38.9]}, "properties": {"sname": "AIRPORT"}},
    ]}).encode()
    raw = {"bbox": [-121.0, 38.5, -119.5, 39.5], "start_time": "2024-09-01", "end_time": "2024-09-01"}
    params = router.validate_params(spec, raw)
    with patch.object(cr, "_get", lambda s, p: geo):
        with pytest.raises(Exception) as exc:
            cr.pre_resolve(spec, params)
    assert exc.value.error_code == "RAWS_WEATHER_EMPTY"




def _snotel_catalog():
    return json.dumps([
        {"stationTriplet": "335:CO:SNTL", "networkCode": "SNTL", "name": "A", "stateCode": "CO",
         "elevation": 10000, "latitude": 39.5, "longitude": -106.0},
        {"stationTriplet": "999:CA:SCAN", "networkCode": "SCAN", "name": "B", "stateCode": "CA",
         "elevation": 8000, "latitude": 38.0, "longitude": -120.0},  # outside bbox
    ]).encode()


def test_snotel_merge_and_degrade_to_locations():
    spec = _spec("usda.nrcs.awdb")
    data = json.dumps([
        {"stationTriplet": "335:CO:SNTL", "data": [
            {"stationElement": {"elementCode": "WTEQ"}, "values": [{"value": "0.0", "date": "2026-01-10"}, {"value": "12.5", "date": "2026-01-11"}]},
            {"stationElement": {"elementCode": "SNWD"}, "values": [{"value": "48", "date": "2026-01-11"}]},
        ]},
    ]).encode()

    def fake_get(spec_, plan):
        return _snotel_catalog() if plan.url.endswith("/stations") or "/stations?" in plan.url else data

    raw = {"bbox": [-106.5, 39.0, -105.5, 40.0]}
    params = router.validate_params(spec, raw)
    with patch.object(cr, "_get", fake_get), patch.object(http_json, "_get", fake_get):
        g = _gdf(cr.execute(spec, params))
    assert len(g) == 1  # only the in-bbox station
    row = g.iloc[0]
    assert row["stationTriplet"] == "335:CO:SNTL"
    assert float(row["WTEQ.value"]) == 12.5  # latest non-null (off-season 0.0 preserved earlier, latest wins)
    assert float(row["SNWD.value"]) == 48.0

    # DATA failure -> degrade to locations (station survives with null readings).
    def fail_data(spec_, plan):
        if plan.url.endswith("/stations") or "/stations?" in plan.url:
            return _snotel_catalog()
        from trid3nt.sources._router.errors import router_upstream_error
        raise router_upstream_error(spec.error_code_prefix, "data down")

    with patch.object(cr, "_get", fail_data), patch.object(http_json, "_get", fail_data):
        g2 = _gdf(cr.execute(spec, params))
    assert len(g2) == 1
    assert g2.iloc[0]["WTEQ.value"] is None or str(g2.iloc[0]["WTEQ.value"]) in ("nan", "None")


def test_snotel_no_stations_raises():
    spec = _spec("usda.nrcs.awdb")
    raw = {"bbox": [-80.0, 25.0, -79.0, 26.0]}  # Florida: no SNOTEL
    params = router.validate_params(spec, raw)
    def offline(_spec, _plan):
        return _snotel_catalog()

    with patch.object(cr, "_get", offline), patch.object(http_json, "_get", offline):
        with pytest.raises(Exception) as exc:
            cr.execute(spec, params)
    assert exc.value.error_code == "SNOTEL_NO_STATIONS"




def test_openaq_paging_and_sensor_join(monkeypatch):
    monkeypatch.setenv("TRID3NT_OPENAQ_API_KEY", "test-openaq-key")
    spec = _spec("openaq.locations")
    loc = json.dumps({"results": [
        {"id": 101, "name": "A", "country": {"code": "IN"}, "coordinates": {"longitude": 77.1, "latitude": 28.6},
         "sensors": [{"id": 9001, "parameter": {"name": "pm25", "displayName": "PM2.5", "units": "ug/m3"}}]},
    ]}).encode()
    latest = json.dumps({"results": [
        {"sensorsId": 9001, "value": 88.5, "coordinates": {"longitude": 77.1, "latitude": 28.6},
         "datetime": {"utc": "2026-08-01T00:00:00Z", "local": "x"}},
    ]}).encode()

    def fake_get(spec_, plan):
        if plan.url.endswith("/locations"):
            return loc
        return latest

    raw = {"bbox": [76.8, 28.4, 77.4, 28.9], "parameters": ["pm25"]}
    params = router.validate_params(spec, raw)
    with patch.object(cr, "_get", fake_get), patch.object(http_json, "_get", fake_get):
        g = _gdf(cr.execute(spec, params))
    assert len(g) == 1
    assert g.iloc[0]["sensor.parameter.name"] == "pm25"
    assert float(g.iloc[0]["latest.value"]) == 88.5
    assert g.iloc[0]["sensor.parameter.units"] == "ug/m3"
    assert g.iloc[0]["id"] == 101 and g.iloc[0]["country.code"] == "IN"




@pytest.mark.parametrize(
    "name,env,code",
    [
        ("epa.airnow.aq_data", "TRID3NT_AIRNOW_API_KEY", "KEY_REQUIRED"),
        ("openaq.locations", "TRID3NT_OPENAQ_API_KEY", "KEY_REQUIRED"),
    ],
)
def test_keyed_missing_key_refuses_pre_network(name, env, code, monkeypatch):
    """The row states its credential, so a hook with no key raises its own typed
    error before any request goes out."""
    monkeypatch.delenv(env, raising=False)
    spec = _spec(name)
    assert spec.auth.credential is not None
    assert spec.auth.credential.env_var == env
    with pytest.raises(Exception) as exc:
        router.route(spec, {"bbox": [76.8, 28.4, 77.4, 28.9]})
    assert exc.value.error_code == code
    assert exc.value.retryable is False


@pytest.mark.parametrize(
    "name,code",
    [("epa.airnow.aq_data", "AIRNOW_INPUT_ERROR"), ("openaq.locations", "OPENAQ_INPUT_INVALID")],
)
def test_keyed_bad_bbox_input_error(name, code):
    spec = _spec(name)
    with pytest.raises(Exception) as exc:
        router.route(spec, {"bbox": [-81.0, 26.0, -81.0, 27.0]})  # degenerate
    assert exc.value.error_code == code


def _coops_spec():
    return load_spec_from_path(
        _FETCHERS / "noaa/coops/tides/record.yaml")


def test_the_water_temperature_row_is_counted_from_nothing_and_asks_its_own_product():
    """A temperature is a water QUALITY sample, not a water level: it states no
    datum, it names the CO-OPS product that serves it, and the slot's own word
    for the measurement reaches that product through the row's vocabulary."""
    row, = [c for c in _coops_spec().coverage
            if c.data_class == "water quality sample"]
    assert row.kind == "measured" and row.datum is None
    assert row.window.series is True
    assert dict(row.ask) == {"product": "water_temperature"}
    assert dict(row.vocabulary) == {"TEMPERATURE": "water_temperature"}
    assert "value" not in row.fields
    series = row.fields["series"]
    assert (series.field, series.time_key, series.value_key, series.unit) == ("series", "t", "v", "degC")


def test_the_temperature_product_asks_at_its_own_cadence_and_on_no_datum(monkeypatch):
    """The hourly interval and the MLLW stamp belong to the water level. The
    temperature row's own request block drops both, so the sensor's 6-minute
    record comes back whole."""
    from trid3nt.sources._router.executors import station_timeseries as st

    asked = {}

    def _get_bytes(client, url, params=None, headers=None):
        asked.update(params or {})
        return b'{"data": [{"t": "2024-01-15 00:00", "v": "3.2"}]}', "application/json", url

    monkeypatch.setattr(st, "get_bytes", _get_bytes)
    spec = _coops_spec()
    station = {"station_id": "9014070", "station_name": "ALGONAC",
               "lon": -82.5267, "lat": 42.6211}
    params = {"start_date": "2024-01-15", "end_date": "2024-01-22"}

    st._fetch_station_series(spec, station, {**params, "product": "water_temperature"})
    assert asked["product"] == "water_temperature"
    assert "interval" not in asked and "datum" not in asked

    asked.clear()
    st._fetch_station_series(spec, station, {**params, "product": "water_level"})
    assert asked["interval"] == "h" and asked["datum"] == "MLLW"


def _station_client(monkeypatch, statuses: list[int], calls: list[int]):
    import httpx

    from trid3nt.sources._router.executors import station_timeseries
    from trid3nt.sources._router.transport import client as transport_client

    def handler(request):
        calls.append(1)
        status = statuses.pop(0) if statuses else 200
        if status != 200:
            return httpx.Response(status, content=b"catalog is down for maintenance")
        return httpx.Response(200, json={"stations": [{"id": "1", "name": "a", "lat": 42.0, "lng": -82.0}]})

    monkeypatch.setattr(transport_client, "_sleep_backoff", lambda a, _h: None)
    monkeypatch.setattr(station_timeseries, "get_client",
                        lambda: httpx.Client(transport=httpx.MockTransport(handler)))
    return station_timeseries


def test_a_station_catalog_503_is_retried_by_the_transport(monkeypatch):
    calls: list[int] = []
    st = _station_client(monkeypatch, [503], calls)
    spec = load_spec_from_path(_FETCHERS / "noaa/coops/great_lakes_water_level/record.yaml")
    st._discover_stations(spec, (-83.0, 41.0, -81.0, 43.0))
    assert len(calls) == 2


def test_a_lasting_station_catalog_failure_is_upstream_with_the_provider_message(monkeypatch):
    from trid3nt_server.render.pipeline_emitter import PipelineEmitter
    from trid3nt.sources._router.errors import RouterUpstreamError
    calls: list[int] = []
    st = _station_client(monkeypatch, [503] * 99, calls)
    spec = load_spec_from_path(_FETCHERS / "noaa/coops/great_lakes_water_level/record.yaml")
    with pytest.raises(RouterUpstreamError) as ei:
        st._discover_stations(spec, (-83.0, 41.0, -81.0, 43.0))
    code, message = PipelineEmitter._classify_exception(None, ei.value)
    assert code == "UPSTREAM_API_ERROR" and "catalog is down for maintenance" in message
    assert len(calls) > 1


def test_openaq_keeps_locations_beyond_ten_full_pages(monkeypatch):
    monkeypatch.setenv("TRID3NT_OPENAQ_API_KEY", "test-openaq-key")
    spec = _spec("openaq.locations")
    params = router.validate_params(spec, {"bbox": [76.8, 28.4, 77.4, 28.9]})

    def fetch(spec, plan):
        start = (int(plan.params["page"]) - 1) * 200
        return json.dumps({"results": [{"id": i} for i in range(start, min(start + 200, 2001))]}).encode()

    monkeypatch.setattr(cr, "_get", fetch)
    bodies = cr._fetch_main(spec, params)
    assert len(bodies) == 11
    assert len(http_json._features(spec, params, bodies)) == 2001
