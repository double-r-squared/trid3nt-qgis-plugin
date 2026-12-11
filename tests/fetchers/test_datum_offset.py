"""The offset between two vertical frames, measured at a point.

The service couples each vertical frame to a horizontal frame and a geoid model, and answers a mismatched pairing with a
plausible wrong number, so the pairing is pinned rather than searched. Covered with that: the request each pair is sent
under, the region the point itself chooses, the offset read off a real answer, the sentinel an uncovered point comes back as,
VDatum's own error envelope arriving under HTTP 200, a frame the table does not serve, the PROJ grids answering two geodetic
frames with no request, a frame asked on both sides being one zero, and a geodetic-by-tidal pair VDatum refuses falling to the
station tie - the grids' step to NAVD88 composed with the CO-OPS station that measures the pair."""

from __future__ import annotations

import pytest

from trid3nt.inputs import datum_offset as do
from trid3nt.inputs.datum_offset import datum_offset
from trid3nt.inputs.vertical_datum import DatumError

_GAUGE = [-122.6691667, 45.5175]
#: The Scripps nearshore water off La Jolla, CA, and the Duck FRF pier, NC: one point in the west-coast grids and one in the contiguous grids.
_LA_JOLLA = [-117.25714, 32.86689]
_DUCK = [-75.7467, 36.1833]
#: The Chignik seed, under VDatum's Alaska region where its tidal grids leave the geodetic-by-tidal pair as their sentinel.
_SEED = [-160.505, 55.333]
#: King Cove's published heights, the station the tie search resolves at the seed: 119.5 km out, MHW 1.704 m above NAVD88.
_TIE = {"station_id": "9459881", "station_name": "King Cove", "lon": -162.32611, "lat": 55.05989, "distance_km": 119.5,
        "datums": {"NAVD88": 1.385, "MHW": 3.089, "MSL": 2.342}, "epoch": "1983-2001", "units": "meters"}


@pytest.fixture
def service(monkeypatch):
    """The grids answer nowhere and the service answers what a test sets on ``say``; ``asked`` records each request."""
    from trid3nt.sources import _proj_grids

    do._local.cache_clear()
    monkeypatch.setattr(do, "_local", lambda *args: None)
    monkeypatch.setattr(_proj_grids, "served_pairs", lambda lon, lat: (("NAVD88", "EGM2008"),))
    state = type("Service", (), {"asked": [], "body": {"t_z": "1.057", "uncertainty": "0.053"}, "tie": {}})()
    monkeypatch.setattr(do, "_answer", lambda request: state.asked.append(request) or state.body)
    monkeypatch.setattr(do, "_tie", lambda *args: state.tie)
    return state


def test_the_frame_table_is_the_one_the_request_and_the_declared_frames_read():
    assert set(do.served_frames()) == {name.lower() for name in do.FRAMES}
    assert do._GEODETIC <= set(do.FRAMES) and do._TIDAL <= set(do.FRAMES)


def test_the_request_sends_each_frame_under_its_own_pairing_and_a_zero_height(service):
    datum_offset(_GAUGE, "ngvd29", "navd88")
    (sent,) = service.asked
    assert (sent["s_v_frame"], sent["s_h_frame"], sent["t_v_frame"], sent["t_h_frame"]) == (
        "NGVD29", "NAD27", "NAVD88", "NAD83_2011")
    # A zero height in means the height that comes back IS the offset.
    assert sent["s_z"] == "0.0" and sent["s_v_unit"] == sent["t_v_unit"] == "m" and sent["region"] == "westcoast"


def test_an_inland_point_stands_under_the_contiguous_grid(service):
    datum_offset([-104.9903, 39.7392], "ngvd29", "navd88")
    assert service.asked[0]["region"] == "contiguous"


def test_a_point_no_region_stands_over_refuses_by_name(service):
    with pytest.raises(DatumError) as caught:
        datum_offset([-150.0, 30.0], "ngvd29", "navd88")
    assert caught.value.error_code == "DATUM_NO_REGION"
    assert "no NOAA VDatum region stands over" in str(caught.value) and "NAVD88 <-> EGM2008" in str(caught.value)
    assert not service.asked


def test_egm2008_is_sent_under_the_ellipsoid_and_its_own_geoid(service):
    datum_offset(_GAUGE, "navd88", "egm2008")
    sent = service.asked[0]
    assert (sent["t_h_frame"], sent["t_v_geoid"], sent["s_v_geoid"]) == ("WGS84_G1674", "egm2008", "geoid18")


def test_the_converted_height_is_the_offset(service):
    found = datum_offset(_GAUGE, "ngvd29", "navd88")
    assert (found.metres, found.uncertainty_m, found.from_frame, found.to_frame) == (1.057, 0.053, "NGVD29", "NAVD88")
    assert found.source == "NOAA VDatum" and found.at == tuple(_GAUGE)


def test_an_unreportable_uncertainty_is_none_and_not_zero(service):
    service.body = {"t_z": "1.057", "uncertainty": "NaN"}
    assert datum_offset(_GAUGE, "ngvd29", "navd88").uncertainty_m is None


def test_an_uncovered_point_refuses_rather_than_reading_the_sentinel(service):
    service.body = {"t_z": "-999999"}
    with pytest.raises(DatumError) as caught:
        datum_offset(_GAUGE, "ngvd29", "navd88")
    assert caught.value.error_code == "DATUM_OFFSET_NOT_PUBLISHED"
    assert "westcoast" in str(caught.value) and "NAVD88 <-> EGM2008" in str(caught.value)


def test_the_services_own_refusal_arrives_under_http_200(service):
    service.body = {"errorCode": 412, "message": "Uncaught error"}
    with pytest.raises(DatumError) as caught:
        datum_offset(_GAUGE, "ngvd29", "navd88")
    assert caught.value.error_code == "DATUM_OFFSET_REFUSED"
    assert "Uncaught error" in str(caught.value) and "NAVD88 <-> EGM2008" in str(caught.value)


def test_an_uncheckable_grid_probe_is_not_read_as_nothing_served(service, monkeypatch):
    from trid3nt.sources import _proj_grids

    # An outage at the PROJ CDN must never replace the primary refusal with a claim that nothing converts at the point.
    monkeypatch.setattr(_proj_grids, "served_pairs", lambda lon, lat: None)
    service.body = {"t_z": "-999999"}
    with pytest.raises(DatumError) as caught:
        datum_offset(_GAUGE, "ngvd29", "navd88")
    assert "could not be checked" in str(caught.value) and "convert no pair" not in str(caught.value)


def test_a_project_datum_is_not_a_frame_an_offset_is_measured_between(service):
    with pytest.raises(DatumError) as caught:
        datum_offset(_GAUGE, "CRD", "navd88")
    assert caught.value.error_code == "DATUM_FRAME_UNSERVED" and "project datum" in str(caught.value)


def test_a_west_coast_tidal_frame_is_sent_under_the_frame_that_region_demands(service):
    """VDatum publishes its west-coast tidal grids on IGS14 and refuses the conversion outright under the frame every other
    region serves them on. The tidal side carries that frame wherever it sits in the pair; the other side keeps its own."""
    datum_offset(_LA_JOLLA, "mllw", "navd88")
    first, = service.asked
    assert first["region"] == "westcoast"
    assert (first["s_v_frame"], first["s_h_frame"], first["t_v_frame"], first["t_h_frame"]) == (
        "MLLW", "IGS14", "NAVD88", "NAD83_2011")
    datum_offset(_LA_JOLLA, "navd88", "mhw")
    second = service.asked[1]
    assert (second["s_h_frame"], second["t_h_frame"]) == ("NAD83_2011", "IGS14")


def test_a_tidal_frame_outside_that_region_keeps_the_pairing_it_is_served_under(service):
    datum_offset(_DUCK, "mllw", "navd88")
    sent = service.asked[0]
    assert sent["region"] == "contiguous" and sent["s_h_frame"] == sent["t_h_frame"] == "NAD83_2011"


def test_the_west_coast_tidal_offset_is_read_off_the_answer_that_pairing_gets(service):
    service.body = {"t_z": "-0.086", "uncertainty": "0.091"}
    found = datum_offset(_LA_JOLLA, "mllw", "navd88")
    assert (found.metres, found.uncertainty_m) == (-0.086, 0.091)


def test_two_geodetic_frames_are_answered_from_the_grids_with_no_request(proj_grids, monkeypatch):
    proj_grids("capecod")
    do._local.cache_clear()
    monkeypatch.setattr(do, "_answer", lambda request: pytest.fail("the service was asked for a pair the grids answer"))
    found = datum_offset([-70.62, 41.59], "ngvd29", "navd88")
    assert found.metres == pytest.approx(-0.2605, abs=5e-4) and found.uncertainty_m is None
    assert (found.from_frame, found.to_frame, found.source) == ("NGVD29", "NAVD88", "PROJ grids (us_noaa_vertcone.tif)")


def test_where_no_grid_covers_the_point_the_pair_goes_to_the_service(proj_grids, monkeypatch):
    # Alaska has no VERTCON; the service answers it there and the request names its region.
    proj_grids("alaska")
    do._local.cache_clear()
    asked = []
    monkeypatch.setattr(do, "_answer", lambda request: asked.append(request) or {"t_z": "0.1"})
    datum_offset(_SEED, "ngvd29", "navd88")
    assert asked[0]["region"] == "ak"


def test_the_sentinel_refusal_at_a_sand_point_names_the_pair_the_grids_serve(proj_grids, monkeypatch):
    # The live Chignik shape: a tidal frame VDatum's Alaska grids leave as their sentinel, refusing while naming the pair the
    # local grids DO convert at the point, so the run can state that frame.
    from trid3nt.sources import _proj_grids

    proj_grids("alaska")
    do._local.cache_clear()
    _proj_grids.served_pairs.cache_clear()
    monkeypatch.setattr(do, "_answer", lambda request: {"t_z": "-999999"})
    monkeypatch.setattr(do, "_tie", lambda *args: {})
    with pytest.raises(DatumError) as caught:
        datum_offset(_SEED, "mhw", "navd88")
    assert "ak" in str(caught.value) and "MHW" in str(caught.value)
    assert "the local PROJ grids at this point convert NAVD88 <-> EGM2008" in str(caught.value)


def test_a_frame_asked_on_both_sides_is_one_zero_with_no_call(service):
    for frame in ("mhw", "navd88"):
        found = datum_offset(_GAUGE, frame, frame)
        assert found.metres == 0.0 and found.uncertainty_m is None and "one zero" in found.source
    assert not service.asked


# ---------------------------------------------------------------- the station tie

_REFUSED = {"errorCode": 412, "message": "GEOID18 only cover Contiguous, Chesapeak_delaware, West Coast and PRVI"}


@pytest.fixture
def alaska(proj_grids, monkeypatch):
    """The Alaska grid excerpt, the service refusing every pair, and the station tie a test sets on ``say.tie``."""
    proj_grids("alaska")
    do._local.cache_clear()
    state = type("Refused", (), {"body": dict(_REFUSED), "tie": {}})()
    monkeypatch.setattr(do, "_answer", lambda request: state.body)
    monkeypatch.setattr(do, "_tie", lambda *args: state.tie)
    return state


def test_the_tie_offset_composes_the_grids_step_with_the_stations_heights(alaska):
    alaska.tie = {"tie": _TIE}
    found = datum_offset(_SEED, "egm2008", "mhw")
    assert found.metres == -0.9456 and found.uncertainty_m is None
    assert "PROJ grids" in found.source and "King Cove" in found.source


def test_the_reverse_tie_offset_is_the_exact_inverse(alaska):
    alaska.tie = {"tie": _TIE}
    assert datum_offset(_SEED, "mhw", "egm2008").metres == 0.9456


def test_navd88_to_the_tidal_zero_is_the_stations_height_alone(alaska):
    alaska.tie = {"tie": _TIE}
    found = datum_offset(_SEED, "navd88", "mhw")
    assert found.metres == -1.704 and "PROJ grids" not in found.source and "King Cove" in found.source


def test_vdatum_still_wins_over_a_tie_when_it_answers(alaska):
    alaska.tie, alaska.body = {"tie": _TIE}, {"t_z": "0.42"}
    found = datum_offset(_SEED, "egm2008", "mhw")
    assert found.metres == 0.42 and found.source == "NOAA VDatum"


def test_a_refusal_reached_without_a_tie_search_names_no_station(alaska):
    with pytest.raises(DatumError) as caught:
        datum_offset(_SEED, "egm2008", "mhw")
    message = str(caught.value)
    assert "CO-OPS" not in message and "9459881" not in message and "MSL standing" not in message


def test_a_refusal_after_the_search_names_the_stations_it_checked(alaska):
    alaska.tie = {"tie_candidates": ["9459450", "9463502"]}
    with pytest.raises(DatumError) as caught:
        datum_offset(_SEED, "egm2008", "mhw")
    message = str(caught.value)
    assert "9459450" in message and "9463502" in message and "MHW and NAVD88" in message
    # The MSL approximation is named where the pair was searched for and not found, and never taken.
    assert "MSL standing in for the geoid" in message and "this fetch does not take it" in message


def test_a_sentinel_refusal_after_the_search_names_the_stations_too(alaska):
    alaska.body, alaska.tie = {"t_z": "-999999"}, {"tie_candidates": []}
    with pytest.raises(DatumError) as caught:
        datum_offset(_SEED, "egm2008", "mhw")
    assert "within 500 km" in str(caught.value) and "MSL standing" not in str(caught.value)


def test_a_tie_the_grids_cannot_step_with_refuses_naming_the_gap(alaska, monkeypatch):
    # The station alone is not the conversion: where the grids carry no step to NAVD88 the composition refuses.
    alaska.tie = {"tie": _TIE}
    monkeypatch.setattr(do, "_local", lambda *args: None)
    with pytest.raises(DatumError) as caught:
        datum_offset(_SEED, "egm2008", "mhw")
    assert caught.value.error_code == "DATUM_OFFSET_NOT_PUBLISHED" and "do not convert EGM2008 -> NAVD88" in str(caught.value)


def test_a_grid_outage_is_a_retryable_refusal(monkeypatch):
    from trid3nt.sources import _proj_grids

    def down(*args):
        raise _proj_grids.DatumGridUnavailable("cdn down")

    do._local.cache_clear()
    monkeypatch.setattr(_proj_grids, "geodetic_offset", down)
    with pytest.raises(DatumError) as caught:
        datum_offset(_GAUGE, "ngvd29", "navd88")
    assert caught.value.error_code == "DATUM_GRIDS_UNAVAILABLE" and caught.value.retryable
