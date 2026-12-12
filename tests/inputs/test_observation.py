"""Unit tests for the OBSERVATION typed input.

Covered: one value read off a sample layer, the nearest of several when the
source was not already narrowed, a row reporting nothing skipped, a Fahrenheit
row converted by name, an unconvertible pair refusing, a station series read at
its LAST sample, a distance the fetch already measured preferred over one
re-derived here, nothing that reports refusing, the note a run says, and the
WINDOW a run's own moment closes: a sample from another decade is not ranked,
a sample inside the window is, and nothing inside it refuses - and the WINDOW
itself: the whole series kept beside the reading, in the slot's unit, on the
slot's datum, and absent where the record reported one moment - and the
CADENCE a record speaks at: a daily record's evening stamp serves that day's
noon, a six-minute gauge reaches six minutes on and no further."""

from __future__ import annotations

import json

import pytest

from trid3nt.inputs.observation import (
    Observation,
    ObservationError,
    convert,
    note,
    observation,
)
from trid3nt_contracts.coverage import UnitField, Member


def _site(site_id: str, lon: float, lat: float, value: object,
          unit: str = "deg C", **extra: object) -> dict:
    props = {"site_id": site_id, "site_name": f"{site_id} site", "value": value,
             "unit": unit, "result_date": "2026-03-04"}
    props.update(extra)
    return {"type": "Feature",
            "geometry": {"type": "Point", "coordinates": [lon, lat]},
            "properties": props}


def _fc(*features: dict) -> dict:
    return {"type": "FeatureCollection", "features": list(features)}


_UNIT = UnitField(field="unit")


def _fields(value: str = "value", unit: object = _UNIT, *, series: str = "time_series_csv",
            above: str = "", time: str = "") -> dict:
    """A source's field map as a row states it: the value and its window in one unit, a zero, a moment."""
    out = {"value": Member(field=value, unit=unit), "site": Member(field="site_id"),
           "site_name": Member(field="site_name"), "quantity": Member(field="quantity"),
           "datum": Member(field="vertical_datum")}
    if series:
        out["series"] = Member(field=series, unit=unit)
    if above:
        out["above"] = Member(field=above, unit=unit)
    if time:
        out["time"] = Member(field=time)
    return out


def test_one_value_off_a_narrowed_layer() -> None:
    found = observation(_fc(_site("A", -122.68, 45.51, 9.5)), fields=_fields(time="result_date"))
    assert found.value == pytest.approx(9.5)
    assert found.site_id == "A"
    assert found.sampled == "2026-03-04"


def test_a_reach_stands_at_its_middle_vertex() -> None:
    from trid3nt.inputs.observation import _site as site_of

    reach = {"geometry": {"type": "LineString", "coordinates": [[-122.70, 45.50], [-122.68, 45.51], [-122.66, 45.52]]}}
    assert site_of(reach) == (-122.68, 45.51)
    assert site_of({"geometry": {"type": "LineString", "coordinates": []}}) == (None, None)
    assert site_of({"geometry": {"type": "Polygon", "coordinates": [[[0, 0]]]}}) == (None, None)


def test_the_nearest_of_several_when_the_source_was_not_narrowed() -> None:
    layer = _fc(_site("far", -123.2, 45.5, 3.0), _site("near", -122.68, 45.51, 9.5))
    assert observation(layer, near=[-122.67, 45.51]).site_id == "near"


def test_a_row_reporting_nothing_is_not_a_candidate() -> None:
    layer = _fc(_site("near", -122.68, 45.51, None), _site("mid", -122.9, 45.5, 4.0))
    assert observation(layer, near=[-122.67, 45.51]).site_id == "mid"


def test_a_fahrenheit_row_is_converted_by_name() -> None:
    found = observation(_fc(_site("A", -122.68, 45.51, 50.0, unit="deg F")),
                        to_units="deg C")
    assert found.value == pytest.approx(10.0)
    assert found.units == "deg C"


def test_an_unconvertible_pair_refuses_rather_than_passing_the_number() -> None:
    with pytest.raises(ObservationError) as caught:
        observation(_fc(_site("A", -122.68, 45.51, 5.0, unit="mg/L")),
                    to_units="deg C")
    assert caught.value.error_code == "OBSERVATION_UNIT_UNCONVERTIBLE"


def test_a_station_series_is_read_at_its_last_sample() -> None:
    station = {"type": "Feature",
               "geometry": {"type": "Point", "coordinates": [-122.68, 45.51]},
               "properties": {"site_id": "9014", "site_name": "Port Huron",
                              "time_series_csv":
                                  "2026-09-05T00:00Z,175.10\n"
                                  "2026-09-05T01:00Z,175.14\nbad row\n"}}
    found = observation(_fc(station), caption="a water level")
    assert found.value == pytest.approx(175.14)
    assert found.sampled == "2026-09-05T01:00Z"
    assert found.site_id == "9014"


def test_a_distance_the_fetch_measured_is_preferred() -> None:
    layer = _fc(_site("A", -122.68, 45.51, 9.5, distance_km=1.25))
    assert observation(layer, near=[-100.0, 30.0]).distance_km == pytest.approx(1.25)


def test_nothing_that_reports_refuses_typed() -> None:
    with pytest.raises(ObservationError) as caught:
        observation(_fc(_site("A", -122.68, 45.51, None)),
                    caption="a water temperature", label="the sample layer",
                    code="TELEMAC_WATER_TEMPERATURE_UNMEASURED")
    assert caught.value.error_code == "TELEMAC_WATER_TEMPERATURE_UNMEASURED"
    assert "a water temperature" in str(caught.value)


def test_a_sample_from_another_decade_is_not_this_runs_water() -> None:
    """The nearest site is the one that stopped reporting in 1974: it is nearer
    than the station that sampled this winter, and it is not the reading."""
    layer = _fc(_site("retired", -122.6698, 45.5185, 13.5,
                      result_date="1974-05-10"),
                _site("gauge", -122.6692, 45.5175, 7.2,
                      result_date="2023-12-18"))
    found = observation(layer, near=[-122.6698, 45.5185],
                        at="2024-01-14T12:00:00Z", fields=_fields(time="result_date"))
    assert found.site_id == "gauge"
    assert found.value == pytest.approx(7.2)
    assert found.sampled == "2023-12-18"


def test_nothing_sampled_in_the_window_refuses_rather_than_reaching_back() -> None:
    layer = _fc(_site("retired", -122.6698, 45.5185, 13.5,
                      result_date="1974-05-10"))
    with pytest.raises(ObservationError) as caught:
        observation(layer, near=[-122.6698, 45.5185], at="2024-01-14T12:00:00Z",
                    fields=_fields(time="result_date"), caption="a water temperature", label="the sample layer",
                    code="TELEMAC_WATER_TEMPERATURE_UNMEASURED")
    assert caught.value.error_code == "TELEMAC_WATER_TEMPERATURE_UNMEASURED"
    assert "within 30 days" in str(caught.value)


def test_a_row_that_states_no_moment_ranks_every_sample_it_fetched() -> None:
    layer = _fc(_site("retired", -122.6698, 45.5185, 13.5,
                      result_date="1974-05-10"))
    assert observation(layer, near=[-122.6698, 45.5185]).site_id == "retired"


def test_the_note_names_the_site_the_distance_and_the_moment() -> None:
    found = observation(_fc(_site("A", -122.68, 45.51, 9.5)), near=[-122.67, 45.51],
                        fields=_fields(time="result_date"))
    said = note(found, opens="the reach opens at")
    assert "A site" in said and "2026-03-04" in said and "SAMPLE" in said


@pytest.mark.parametrize("value,have,want,expected", [
    (212.0, "deg F", "deg C", 100.0),
    (100.0, "deg C", "deg F", 212.0),
    (7.5, "mg/L", "mg/L", 7.5),
    (7.5, "mg/L", None, 7.5),
    # one unit, as each source spells it: the Water Quality Portal writes
    # "deg C" where a keyword reads "degC"
    (8.0, "deg C", "degC", 8.0),
    (8.0, "\u00b0C", "degC", 8.0),
])
def test_convert_only_where_a_conversion_is_stated(
        value: float, have: object, want: object, expected: float) -> None:
    assert convert(value, have, want) == pytest.approx(expected)


def test_the_whole_window_is_kept_beside_the_reading() -> None:
    station = {"type": "Feature",
               "geometry": {"type": "Point", "coordinates": [-122.68, 45.51]},
               "properties": {"site_id": "14211720", "discharge_cfs": 300.0,
                              "unit": "ft3/s",
                              "time_series_csv":
                                  "2026-09-05T00:00Z,100\n"
                                  "2026-09-05T01:00Z,200\n"
                                  "2026-09-05T02:00Z,300\n"}}
    found = observation(_fc(station), fields=_fields("discharge_cfs"), to_units="m3/s",
                        caption="a streamflow")
    assert str(found.series) == "series, 3 points over the window"
    assert found.series.units == "m3/s"
    assert found.series.times_s == (0.0, 3600.0, 7200.0)
    assert found.series.values[0] == pytest.approx(2.8316846592)
    assert found.value == pytest.approx(found.series.values[-1])


def test_the_window_is_read_in_the_unit_the_row_states_for_it() -> None:
    station = {"type": "Feature",
               "geometry": {"type": "Point", "coordinates": [-122.68, 45.51]},
               "properties": {"site_id": "14211720", "discharge_cfs": 300.0,
                              "time_series_csv":
                                  "2026-09-05T00:00Z,100\n"
                                  "2026-09-05T01:00Z,200\n"}}
    found = observation(_fc(station), fields=_fields("discharge_cfs", "ft3/s"), to_units="m3/s",
                        caption="a streamflow")
    assert found.series.units == "m3/s"
    assert found.series.values[0] == pytest.approx(2.8316846592)


def test_a_record_that_reported_one_moment_carries_no_window() -> None:
    assert observation(_fc(_site("A", -122.68, 45.51, 9.5))).series is None


def test_the_run_opens_at_its_own_moment_inside_the_record() -> None:
    """t=0 is the instant the run asks at, not the record's first sample."""
    station = {"type": "Feature",
               "geometry": {"type": "Point", "coordinates": [-122.68, 45.51]},
               "properties": {"site_id": "14211720", "discharge_cfs": 300.0,
                              "unit": "ft3/s",
                              "reading_dt": "2026-09-13T23:00Z",
                              "time_series_csv":
                                  "2026-09-13T21:00Z,100\n"
                                  "2026-09-13T22:00Z,200\n"
                                  "2026-09-13T23:00Z,300\n"}}
    found = observation(_fc(station), fields=_fields("discharge_cfs"), to_units="m3/s",
                        at="2026-09-13T22:00:00Z", window_s=3600.0,
                        caption="a streamflow")
    assert found.series.times_s == (-3600.0, 0.0, 3600.0)


def test_a_record_that_stops_before_the_run_does_refuses_naming_the_nearest() -> None:
    station = {"type": "Feature",
               "geometry": {"type": "Point", "coordinates": [-122.68, 45.51]},
               "properties": {"site_id": "14211720", "discharge_cfs": 300.0,
                              "unit": "ft3/s",
                              "reading_dt": "2026-09-13T22:00Z",
                              "time_series_csv":
                                  "2026-09-13T21:00Z,100\n"
                                  "2026-09-13T22:00Z,200\n"}}
    with pytest.raises(ObservationError) as caught:
        observation(_fc(station), fields=_fields("discharge_cfs"), to_units="m3/s",
                    at="2026-09-13T21:30:00Z", window_s=172800.0,
                    caption="a streamflow", label="the gauge")
    assert caught.value.error_code == "OBSERVATION_WINDOW_UNCOVERED"
    assert "2026-09-13T22:00" in str(caught.value)
    assert "window loosened" in str(caught.value)


def test_a_window_in_no_stated_unit_refuses_rather_than_reading_the_slot_s() -> None:
    """The cfs defect: 2000 ft3/s read as 2000 m3/s is a different river."""
    station = {"type": "Feature",
               "geometry": {"type": "Point", "coordinates": [-122.68, 45.51]},
               "properties": {"site_id": "14211720", "discharge_cfs": 2000.0,
                              "time_series_csv":
                                  "2026-09-05T00:00Z,1000\n"
                                  "2026-09-05T01:00Z,2000\n"}}
    with pytest.raises(ObservationError) as caught:
        observation(_fc(station), fields=_fields("discharge_cfs"), to_units="m3/s",
                    caption="a streamflow")
    assert caught.value.error_code == "OBSERVATION_UNIT_UNSTATED"


def test_the_row_s_column_unit_is_what_a_bare_record_is_read_in() -> None:
    station = {"type": "Feature",
               "geometry": {"type": "Point", "coordinates": [-122.68, 45.51]},
               "properties": {"site_id": "14211720", "discharge_cfs": 2000.0,
                              "time_series_csv":
                                  "2026-09-05T00:00Z,1000\n"
                                  "2026-09-05T01:00Z,2000\n"}}
    found = observation(_fc(station), fields=_fields("discharge_cfs", "ft3/s"), to_units="m3/s",
                        caption="a streamflow")
    assert found.value == pytest.approx(56.633693184)
    assert found.series.units == "m3/s"
    assert found.series.values[-1] == pytest.approx(56.633693184)


def _gauge(**over):
    props = {"site_id": "14211720", "gage_height_ft": 3.4,
             "gauge_datum_ft": 37.2, "vertical_datum": "NAVD88",
             "reading_dt": "2026-09-13T22:00Z",
             "stage_series_csv": "2026-09-13T21:00Z,3.1\n"
                                 "2026-09-13T22:00Z,3.4\n"}
    props.update(over)
    return {"type": "Feature",
            "geometry": {"type": "Point", "coordinates": [-122.68, 45.51]},
            "properties": props}


def test_a_gage_height_reaches_the_run_s_frame_over_the_gauge_s_own_zero() -> None:
    """3.4 ft above a zero that stands 37.2 ft up is 40.6 ft, not 3.4."""
    found = observation(_fc(_gauge()),
                        fields=_fields("gage_height_ft", "ft", series="stage_series_csv",
                                       above="gauge_datum_ft"),
                        to_units="m", to_datum="NAVD88",
                        caption="a water-surface elevation")
    assert found.value == pytest.approx(40.6 * 0.3048)
    assert found.datum == "NAVD88"
    assert found.series.values[0] == pytest.approx((3.1 + 37.2) * 0.3048)


def test_a_gauge_that_publishes_no_zero_refuses_rather_than_reading_a_height() -> None:
    with pytest.raises(ObservationError) as caught:
        observation(_fc(_gauge(gauge_datum_ft=None)),
                    fields=_fields("gage_height_ft", "ft", above="gauge_datum_ft"),
                    to_units="m", to_datum="NAVD88",
                    caption="a water-surface elevation")
    assert caught.value.error_code == "OBSERVATION_GAUGE_ZERO_UNSTATED"


def _station(csv: str) -> dict:
    return {"type": "FeatureCollection", "features": [{
        "type": "Feature",
        "geometry": {"type": "Point", "coordinates": [-122.68, 45.51]},
        "properties": {"station_id": "SCO", "station_name": "a reservoir",
                       "unit": "m", "time_series_csv": csv}}]}


def test_a_daily_record_serves_the_noon_it_stamped_that_evening() -> None:
    """The day's reading is the day's reading: a record that opens on the run's
    own day is read forward to its evening stamp rather than refusing."""
    found = observation(_station("2026-09-18T19:00Z,1041.48\n"
                                 "2026-09-19T19:00Z,1041.52\n"),
                        at="2026-09-18T12:00:00Z", caption="a water level")
    assert found.value == pytest.approx(1041.48)
    assert found.sampled == "2026-09-18T19:00Z"


def test_a_six_minute_gauge_reaches_six_minutes_on_and_no_further() -> None:
    found = observation(_station("2026-09-18T12:06Z,3.10\n"
                                 "2026-09-18T12:12Z,3.12\n"
                                 "2026-09-18T12:18Z,3.14\n"),
                        at="2026-09-18T12:00:00Z", caption="a water level")
    assert found.sampled == "2026-09-18T12:06Z"
    with pytest.raises(ObservationError):
        observation(_station("2026-09-18T12:12Z,3.12\n"
                             "2026-09-18T12:18Z,3.14\n"),
                    at="2026-09-18T12:00:00Z", caption="a water level",
                    code="TELEMAC_LEVEL_UNMEASURED")


def test_a_sample_two_cadences_ahead_is_refused() -> None:
    with pytest.raises(ObservationError) as caught:
        observation(_station("2026-09-20T19:00Z,1041.20\n"
                             "2026-09-21T19:00Z,1041.35\n"),
                    at="2026-09-18T12:00:00Z", caption="a water level",
                    code="TELEMAC_LEVEL_UNMEASURED")
    assert caught.value.error_code == "TELEMAC_LEVEL_UNMEASURED"


def test_the_gauge_row_says_which_column_carries_a_temperature() -> None:
    """A gauge record and a sample-portal record differ in shape, and the ROW is
    what the ingestion reads either one through: the columns and their units
    come off the row of whichever source answered, never off its name.
    The gauge carries no per-feature unit column, so the row's is the unit."""
    from trid3nt.sources._router import registration
    import trid3nt_server.main as main

    main._import_tools_registry()
    row = next(r for r in registration.get_spec("usgs.nwis.iv").coverage
               if r.data_class == "water quality sample")
    gauge = {"type": "Feature",
             "geometry": {"type": "Point", "coordinates": [-122.67, 45.51]},
             "properties": {"site_no": "14211720", "water_temp_c": 18.4,
                            "discharge_cfs": None,
                            "temp_series": json.dumps([{"datetime": "2026-09-20T02:30Z", "value": 18.5, "cd": "P"},
                                                       {"datetime": "2026-09-20T03:30Z", "value": 18.4, "cd": "P"}])}}
    found = observation(_fc(gauge), fields=row.fields, to_units="degC",
                        at="2026-09-20T03:30:00Z")
    assert found.value == pytest.approx(18.4)
    assert found.units == "degC"
    assert found.series.units == "degC"
    assert found.series.values[-1] == pytest.approx(18.4)


def test_what_an_engine_is_driven_by_is_the_window_where_one_was_reported():
    """The choice between a measured record and a lumped constant belongs to the
    record, not to the deck that reads it."""
    from trid3nt.inputs.temporal import Series

    window = Series([0.0, 3600.0], [3.2, 0.2], units="degC")
    assert Observation(value=3.2, series=window).forcing is window
    assert Observation(value=3.2).forcing == 3.2


def test_a_reading_keeps_where_its_site_stands_what_it_is_and_its_own_zero() -> None:
    found = observation(_fc(_site("W", -93.6549, 41.6761, 795.62, unit="ft",
                                  quantity="groundwater_head",
                                  vertical_datum="NAVD88")))
    assert (found.lon, found.lat) == (-93.6549, 41.6761)
    assert found.quantity == "groundwater_head"
    # A slot reading no datum keeps the reading's own; nothing is shifted onto it.
    assert found.datum == "NAVD88" and found.value == pytest.approx(795.62)


def test_a_stated_number_stands_at_no_site_and_states_no_quantity() -> None:
    found = observation(2.0)
    assert (found.lon, found.lat, found.quantity) == (None, None, None)


def test_a_reading_is_stamped_by_the_time_member_its_source_maps() -> None:
    """The NWS source stamps its forecast by ``fcst_valid_time``, which no guess names: the
    reading is dated by the mapped field, lifted by the row's zero, and read at the moment asked."""
    from trid3nt.sources._router.registration import get_spec

    row = next(r for r in get_spec("noaa.nwps.gauges").coverage
               if r.data_class == "water level series")
    gauge = {"type": "Feature", "geometry": {"type": "Point", "coordinates": [-122.67, 45.51]},
             "properties": {"lid": "PRTO3", "fcst_stage_ft": 6.1, "gauge_datum_ft": 10.0,
                            "status": {"forecast": {"validTime": "2026-11-09T18:00:00Z"}}}}
    found = observation(_fc(gauge), fields=row.fields, at="2026-11-09T19:40:00Z")
    assert found.value == pytest.approx(16.1)
    assert found.sampled == "2026-11-09T18:00:00Z"


def test_a_stamp_in_a_column_nobody_declared_is_undated() -> None:
    layer = _fc(_site("A", -122.68, 45.51, 9.5))
    with pytest.raises(ObservationError):
        observation(layer, at="2026-03-04T12:00:00Z")


def test_a_layer_whose_source_maps_no_time_refuses_naming_the_member_to_state() -> None:
    with pytest.raises(ObservationError, match="maps no time member"):
        observation(_fc(_site("A", -122.68, 45.51, 9.5)), at="2026-03-04T12:00:00Z")


def test_the_sources_time_member_dates_the_reading_and_no_other_field_does() -> None:
    layer = _fc(_site("A", -122.68, 45.51, 9.5, other_date="2020-01-01"))
    found = observation(layer, at="2026-03-04T12:00:00Z", fields=_fields(time="result_date"))
    assert found.sampled == "2026-03-04"


def test_accuracy_is_read_off_the_source_s_map_and_an_unmapped_one_says_why_without_refusing() -> None:
    cite = ("Sauer and Turnipseed 2010, USGS TM 3-A7, Stage-Accuracy Requirements p.3: 0.01 ft or "
            "0.2 percent of the effective stage, whichever is greater")
    stage = _fields("gage_height_ft", "ft", series="stage_series_csv")
    gauge = _fc(_gauge())
    unmapped = observation(gauge, fields=stage).accuracy
    assert unmapped.value is None and unmapped.unread == "FIELD_UNMAPPED" and unmapped.cite == ""
    ruled = {**stage, "accuracy": Member(absolute=0.01, relative=0.002, unit="ft", cite=cite)}
    found = observation(gauge, fields=ruled, to_units="m")
    assert found.accuracy.value == pytest.approx(0.01 * 0.3048) and found.accuracy.cite == cite


def test_a_usgs_gauge_is_named_by_its_site_no() -> None:
    """NWIS publishes a gauge's id as ``site_no``: the recorded USGS answer for the
    Etowah box names Kingston 02395000 by it, and the reading carries that id."""
    from pathlib import Path

    layer = (Path(__file__).resolve().parents[1] / "fixtures" / "usgs_nwis_gauges"
             / "etowah_bbox_2026-09-21.fgb")
    from trid3nt.sources._router import registration

    row = next(r for r in registration.get_spec("usgs.nwis.iv").coverage
               if r.data_class == "water level series")
    found = observation(str(layer), near=[-84.978229605, 34.207328998], fields=row.fields,
                        producer="usgs.nwis.iv", at="2026-09-21T23:00:00Z")
    assert found.site_name == "ETOWAH RIVER NEAR KINGSTON,GA"
    assert found.site_id == "02395000"
