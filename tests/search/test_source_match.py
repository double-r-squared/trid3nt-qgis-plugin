"""The match, offline and pure over declarations.

One survivor, a tie, none with the exclusions named, a loosened window, rung
zero, a static survey older than the run, a series outside the window, the kind
and the distance the sort leads on, a station beyond its reach, and the pick a
run states."""

from __future__ import annotations

import dataclasses
import json
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from trid3nt_contracts.coverage import (
    Coverage, CoverageExtent, CoveragePoint, CoverageWindow)

from trid3nt.runtime.errors import DeclarationError
from trid3nt.runtime.match import (
    LOOSEN_WINDOW,
    Need,
    dropped_from,
    match,
)

CONUS = [[(-125.0, 24.0), (-66.0, 24.0), (-66.0, 50.0), (-125.0, 50.0)]]
EUROPE = [[(-10.0, 36.0), (30.0, 36.0), (30.0, 60.0), (-10.0, 60.0)]]

WILLAMETTE = (-122.67, 45.52)
REPO = Path(__file__).resolve().parents[2]

#: THE MOMENT a record is read at. A series source is not asked over a window
#: nobody stated, so every need for one here states its own.
DURING = "2024-06-01T00:00:00Z"
UNTIL = "2024-06-01T12:00:00Z"


def surface(data_class="bathymetry", rings=None, res=1.0, datum="NAVD88",
            latest="2024-01-01", note="a stated extent", kind="measured"):
    return Coverage(
        data_class=data_class, kind=kind,
        extent=CoverageExtent(kind="surface", rings=rings or CONUS, note=note),
        window=CoverageWindow(series=False, latest=latest),
        resolution_m=res, datum=datum)


def gauges(data_class="discharge series", rings=None, earliest=None,
           latest=None, kind="measured", reach_km=25.0,
           note="a gauge network", cadence="hourly"):
    return Coverage(
        data_class=data_class, kind=kind, reach_km=reach_km,
        extent=CoverageExtent(kind="stations", rings=rings or CONUS, note=note,
                              discover="bbox"),
        window=CoverageWindow(series=True, earliest=earliest, latest=latest,
                              cadence=cadence))


def bed_need(**over):
    kwargs = dict(slot="bed", data_class="bathymetry", lon=WILLAMETTE[0],
                  lat=WILLAMETTE[1], frame="NAVD88", mesh_m=20.0)
    kwargs.update(over)
    return Need(**kwargs)


def test_one_survivor_fills_the_slot_and_the_sentence_names_the_facts():
    choice = match(bed_need(), [("fetch_survey", surface())])
    assert choice.picked == "fetch_survey"
    assert not choice.tie
    assert "fetch_survey" in choice.sentence
    assert "1 m" in choice.sentence and "NAVD88" in choice.sentence


def test_a_source_too_coarse_for_the_mesh_ranks_below_every_source_that_resolves_it():
    choice = match(bed_need(mesh_m=20.0), [
        ("fetch_fine", surface(res=1.0)),
        ("fetch_matched", surface(res=10.0)),
        ("fetch_coarse", surface(res=90.0)),
        ("fetch_coarser", surface(res=450.0)),
    ])
    assert choice.picked == "fetch_fine"
    assert [row.fetcher for row in choice.rows] == [
        "fetch_fine", "fetch_matched", "fetch_coarse", "fetch_coarser"]


def test_a_source_already_on_the_run_s_frame_outranks_one_that_needs_a_shift():
    choice = match(bed_need(), [
        ("fetch_other_zero", surface(datum="MLLW")),
        ("fetch_navd", surface(datum="NAVD88")),
    ])
    assert choice.picked == "fetch_navd"
    assert not choice.tie


def test_several_equal_on_every_fact_present_as_a_tie():
    choice = match(bed_need(), [
        ("fetch_a", surface()), ("fetch_b", surface())])
    assert choice.tie
    assert [row.fetcher for row in choice.rows] == ["fetch_a", "fetch_b"]


def test_the_ranked_list_carries_at_most_five_rows():
    choice = match(bed_need(), [(f"fetch_{i}", surface(res=float(i + 1)))
                                for i in range(9)])
    assert len(choice.rows) == 5


def test_the_list_rows_setting_cuts_the_list_and_the_walk_still_passes_its_rows(user_settings):
    user_settings(SOURCE_LIST_ROWS=2)
    sources = [(f"fetch_{i}", surface(res=float(i + 1))) for i in range(5)]
    choice = match(bed_need(), sources)
    assert [row.fetcher for row in choice.rows] == ["fetch_0", "fetch_1"]
    for fetcher in ("fetch_0", "fetch_1"):
        choice = dropped_from(choice, fetcher, "held nothing over this domain")
    assert choice.picked == ""
    rest = match(bed_need(), [row for row in sources if row[0] not in ("fetch_0", "fetch_1")])
    assert [row.fetcher for row in rest.rows] == ["fetch_2", "fetch_3"] and rest.picked == "fetch_2"


def test_a_place_no_source_reaches_refuses_naming_what_each_filter_excluded():
    choice = match(bed_need(), [("fetch_europe", surface(rings=EUROPE,
                                                         note="Europe only"))])
    assert choice.picked == ""
    assert "fetch_europe" in choice.sentence
    assert "Europe only" in choice.sentence
    assert choice.rows[0].excluded


def test_a_class_nothing_measures_refuses_without_listing_another_class():
    choice = match(bed_need(data_class="fuels"), [("fetch_survey", surface())])
    assert choice.picked == ""
    assert choice.rows == []
    assert "fuels" in choice.sentence


def test_a_static_survey_older_than_the_run_is_never_dropped_by_the_window():
    choice = match(bed_need(opens="2026-09-13T22:00:00Z"),
                   [("fetch_survey_2014", surface(latest="2014-06-01"))])
    assert choice.picked == "fetch_survey_2014"


def test_a_series_outside_the_window_refuses_with_the_nearest_record_named():
    need = Need(slot="carrier", data_class="discharge series", lon=WILLAMETTE[0],
                lat=WILLAMETTE[1], opens="1994-01-01T00:00:00Z",
                until="1994-01-02T00:00:00Z")
    choice = match(need, [("fetch_gauges", gauges(earliest="2007-10-01"))])
    assert choice.picked == ""
    assert "2007-10-01" in choice.rows[0].excluded
    assert "fetch_gauges" in choice.sentence


def test_one_run_level_statement_loosens_the_window_as_the_user_s_choice():
    need = Need(slot="carrier", data_class="discharge series", lon=WILLAMETTE[0],
                lat=WILLAMETTE[1], opens="1994-01-01T00:00:00Z",
                loosen=LOOSEN_WINDOW)
    choice = match(need, [("fetch_gauges", gauges(earliest="2007-10-01"))])
    assert choice.picked == "fetch_gauges"
    assert choice.loosened == LOOSEN_WINDOW
    assert "the user's choice" in choice.sentence


def test_a_probe_that_found_nothing_moves_the_pick_to_the_next_survivor():
    choice = match(bed_need(), [
        ("fetch_survey", surface(res=10.0)),
        ("fetch_terrain", surface(res=10.0, latest="2020-01-01")),
    ])
    assert choice.picked == "fetch_survey"
    after = dropped_from(choice, "fetch_survey", "held nothing over this domain")
    assert after.picked == "fetch_terrain"
    assert after.rows[0].excluded == "held nothing over this domain"
    assert "fetch_terrain fills the slot" in after.sentence


def test_a_probe_that_exhausts_every_survivor_says_so():
    choice = match(bed_need(), [("fetch_survey", surface())])
    after = dropped_from(choice, "fetch_survey", "held nothing over this domain")
    assert after.picked == ""
    assert "nothing measures bathymetry here" in after.sentence
    assert "fetch_survey held nothing over this domain" in after.sentence


def test_a_need_with_no_data_class_is_refused_at_declaration():
    with pytest.raises(DeclarationError):
        Need(slot="bed", data_class="")


#: A gauge a tenth of a kilometre off the place, and the coast a hundred
#: kilometres from the nearest tide station - the two distances the sort reads.
AT_THE_PLACE = [[(-122.671, 45.519), (-122.669, 45.519), (-122.669, 45.521),
                 (-122.671, 45.521)]]
DOWN_THE_ESTUARY = [[(-124.5, 45.0), (-124.0, 45.0), (-124.0, 46.0),
                     (-124.5, 46.0)]]


def level_need(**over):
    kwargs = dict(slot="stage", data_class="water level series",
                  lon=WILLAMETTE[0], lat=WILLAMETTE[1],
                  opens=DURING, until=UNTIL)
    kwargs.update(over)
    return Need(**kwargs)


def test_a_measured_gauge_at_the_place_outranks_a_modelled_grid_over_it():
    choice = match(Need(slot="carrier", data_class="discharge series",
                        lon=WILLAMETTE[0], lat=WILLAMETTE[1],
                        opens=DURING, until=UNTIL), [
        ("fetch_model_grid", Coverage(
            data_class="discharge series", kind="modelled",
            extent=CoverageExtent(kind="surface", rings=CONUS,
                                  note="a modelled channel network"),
            window=CoverageWindow(series=True, cadence="hourly"))),
        ("fetch_gauges", gauges(rings=AT_THE_PLACE)),
    ])
    assert choice.picked == "fetch_gauges"
    assert not choice.tie
    assert choice.rows[0].kind == "measured"


def test_a_measured_gauge_outranks_a_prediction_a_hundred_kilometres_away():
    choice = match(level_need(), [
        ("fetch_tides", gauges(data_class="water level series",
                               rings=DOWN_THE_ESTUARY, kind="predicted",
                               reach_km=200.0)),
        ("fetch_gauges", gauges(data_class="water level series",
                                rings=AT_THE_PLACE)),
    ])
    assert choice.picked == "fetch_gauges"
    assert not choice.tie
    assert choice.rows[1].distance == "about 104 km away"


def test_a_station_beyond_its_reach_is_not_a_survivor_at_all():
    coast = level_need(lon=-124.4, lat=45.5)
    choice = match(coast, [
        ("fetch_gauges", gauges(data_class="water level series",
                                rings=AT_THE_PLACE)),
        ("fetch_tides", gauges(data_class="water level series",
                               rings=DOWN_THE_ESTUARY, kind="predicted")),
    ])
    assert choice.picked == "fetch_tides"
    excluded = next(row for row in choice.rows if row.fetcher == "fetch_gauges")
    assert "km away" in excluded.excluded and "serves 25 km" in excluded.excluded


def test_a_run_that_picks_a_survivor_takes_it_as_the_user_s_choice():
    choice = match(level_need(pick="fetch_tides"), [
        ("fetch_gauges", gauges(data_class="water level series",
                                rings=AT_THE_PLACE)),
        ("fetch_tides", gauges(data_class="water level series", kind="predicted")),
    ])
    assert choice.picked == "fetch_tides"
    assert choice.picked_by_user and not choice.tie
    assert "the user's choice" in choice.sentence
    assert [row.fetcher for row in choice.rows] == ["fetch_tides", "fetch_gauges"]


def test_a_run_that_picks_a_source_the_filters_excluded_is_refused():
    with pytest.raises(DeclarationError) as caught:
        match(level_need(pick="fetch_europe"), [
            ("fetch_europe", gauges(data_class="water level series",
                                    rings=EUROPE, note="Europe only"))])
    assert "fetch_europe" in str(caught.value)
    assert "not a survivor" in str(caught.value)


def test_a_source_called_by_station_with_no_stations_listed_is_not_a_survivor(monkeypatch):
    from types import SimpleNamespace

    from trid3nt.sources._router import registration
    from trid3nt.runtime import match as m

    spec = SimpleNamespace(params={"station": {"required": True},
                                   "start_date": {"required": True}})
    monkeypatch.setitem(registration._SPEC_REGISTRY, "fetch_by_station", spec)
    seeded = m.Need(slot="level", data_class="water level series",
                    lon=-115.92, lat=43.59, opens=DURING, until=UNTIL)
    discovered = gauges(data_class="water level series")
    assert "called by station" in m._unaskable("fetch_by_station", discovered,
                                               seeded)
    listed = gauges(data_class="water level series")
    listed.extent.points = [CoveragePoint(id="ARROWROCK", lon=-115.92,
                                          lat=43.59)]
    assert m._unaskable("fetch_by_station", listed, seeded) == ""
    assert m._unaskable("fetch_nobody_registered", discovered, seeded) == ""


def test_a_source_addressed_by_a_seed_is_no_survivor_of_a_question_with_no_point():
    """A question that states a box and no point cannot name a seed, so a source
    that asks to be called by one is dropped in the match rather than refusing
    inside the run."""
    from types import SimpleNamespace

    from trid3nt.sources._router import registration
    from trid3nt.runtime import match as m

    spec = SimpleNamespace(params={"seed_point": {"required": True}})
    registration._SPEC_REGISTRY["fetch_by_seed"] = spec
    try:
        row = gauges(data_class="water level series")
        boxed = m.Need(slot="domain", data_class="water level series",
                       opens=DURING, until=UNTIL)
        assert "called by seed_point" in m._unaskable("fetch_by_seed", row, boxed)
        seeded = m.Need(slot="domain", data_class="water level series",
                        opens=DURING, until=UNTIL,
                        lon=-71.5, lat=41.36)
        assert m._unaskable("fetch_by_seed", row, seeded) == ""
    finally:
        registration._SPEC_REGISTRY.pop("fetch_by_seed", None)


def test_the_probe_names_the_nearest_listed_station_and_the_rows_own_ask(
        monkeypatch):
    """A row that lists its stations answers the station the source is called by,
    and the values that make the source answer with THAT row travel with it."""
    from types import SimpleNamespace

    from trid3nt.sources._router import registration
    from trid3nt.runtime import match as m

    row = gauges(data_class="water level series", kind="predicted")
    row.ask = {"product": "predictions"}
    row.extent.points = [CoveragePoint(id="far", lon=-120.0, lat=44.0),
                         CoveragePoint(id="near", lon=-122.66, lat=45.50)]
    spec = SimpleNamespace(params={"station": {"required": True}},
                           coverage=[row])
    monkeypatch.setitem(registration._SPEC_REGISTRY, "fetch_by_station", spec)
    choice = match(Need(slot="level", data_class="water level series",
                        lon=WILLAMETTE[0], lat=WILLAMETTE[1],
                        opens=DURING, until=UNTIL),
                   [("fetch_by_station", row)])
    assert choice.picked == "fetch_by_station"
    ask = m.ask_for(choice, {"bbox": [0, 0, 1, 1]}, *WILLAMETTE)
    assert ask == {"bbox": [0, 0, 1, 1], "product": "predictions",
                   "station": "near"}


def test_a_measured_series_holds_no_record_after_now():
    """An instrument has not recorded tomorrow, so a run opening past now takes
    the prediction and not the record."""
    from datetime import datetime, timedelta, timezone

    ahead = (datetime.now(timezone.utc) + timedelta(days=5)).isoformat()
    need = Need(slot="level", data_class="water level series",
                lon=WILLAMETTE[0], lat=WILLAMETTE[1], opens=ahead, until=ahead)
    choice = match(need, [
        ("fetch_record", gauges(data_class="water level series")),
        ("fetch_forecast", gauges(data_class="water level series",
                                  kind="predicted"))])
    assert choice.picked == "fetch_forecast"
    assert any("reports to now" in row.excluded for row in choice.rows
               if row.fetcher == "fetch_record")


#: A short reach of one river, as the domain the run drew it: about 6 km of
#: water, with a gauge on it and another river's gauge 20 km off.
REACH = CoverageExtent(
    kind="surface", note="the domain's own polygon",
    rings=[[(-122.70, 45.50), (-122.64, 45.50), (-122.64, 45.54),
            (-122.70, 45.54), (-122.70, 45.50)]])


def listed(*points, data_class="discharge series"):
    row = gauges(data_class=data_class)
    row.extent = row.extent.model_copy(
        update={"discover": "", "points": list(points)})
    return row


def flow_need(**over):
    kwargs = dict(slot="carrier", data_class="discharge series",
                  lon=WILLAMETTE[0], lat=WILLAMETTE[1], mesh_m=50.0,
                  water=REACH, opens=DURING, until=UNTIL)
    kwargs.update(over)
    return Need(**kwargs)


def test_a_gauge_on_another_river_is_not_this_domain_s_discharge():
    """A discharge is the water passing one section: a gauge 20 km off this
    domain's water reports another flow, however near the reach it stands."""
    other = CoveragePoint(id="14211720", lon=-122.384, lat=45.52)
    choice = match(flow_need(), [("fetch_gauges", listed(other))])
    assert choice.picked == ""
    excluded = choice.rows[0].excluded
    assert "14211720" in excluded and "20 km off" in excluded
    assert "the domain's own polygon" in excluded


def test_a_gauge_on_the_reach_survives_the_place_filter():
    on_it = CoveragePoint(id="14211720", lon=-122.67, lat=45.52)
    choice = match(flow_need(), [("fetch_gauges", listed(on_it))])
    assert choice.picked == "fetch_gauges"


def test_the_reach_still_answers_for_a_water_level_gauge():
    """A level propagates, so the reach rule stands for it: the same gauge off
    the domain's water is within reach and survives."""
    other = CoveragePoint(id="14211720", lon=-122.384, lat=45.52)
    choice = match(flow_need(data_class="water level series"),
                   [("fetch_gauges", listed(other,
                                            data_class="water level series"))])
    assert choice.picked == "fetch_gauges"


def test_a_box_called_source_is_asked_over_a_box_that_reaches_its_station(
        monkeypatch):
    """A station set ranked on its nearest station and called by box: the box the
    source is asked over holds that station, because the reach is what put the
    source on the list."""
    from types import SimpleNamespace

    from trid3nt.sources._router import registration
    from trid3nt.runtime import match as m

    row = gauges(data_class="water level series", kind="predicted")
    row.extent = row.extent.model_copy(update={
        "discover": "",
        "points": [CoveragePoint(id="8455083", lon=-122.60, lat=45.49)]})
    spec = SimpleNamespace(params={"bbox": {"required": True}}, coverage=[row])
    monkeypatch.setitem(registration._SPEC_REGISTRY, "fetch_tides", spec)
    choice = match(Need(slot="stage", data_class="water level series",
                        lon=WILLAMETTE[0], lat=WILLAMETTE[1],
                        opens=DURING, until=UNTIL),
                   [("fetch_tides", row)])
    ask = m.ask_for(choice, {"bbox": [-122.68, 45.51, -122.66, 45.53]},
                    *WILLAMETTE)
    west, south, east, north = ask["bbox"]
    assert west <= -122.68 and south <= 45.49 and east >= -122.60
    assert north >= 45.53


def hydrography(vocabulary=None, ask=None, rings=None):
    """One hydrography row, which is the class a FEATURE is asked out of: the
    class says a source maps water, the vocabulary says what of it."""
    return Coverage(
        data_class="hydrography", kind="measured",
        extent=CoverageExtent(kind="surface", rings=rings or CONUS,
                              note="a stated extent"),
        window=CoverageWindow(series=False),
        ask=dict(ask or {}), vocabulary=dict(vocabulary or {}))


def feature_need(**over):
    return Need(slot="domain", data_class="hydrography",
                lon=WILLAMETTE[0], lat=WILLAMETTE[1], **over)


def test_a_row_publishing_none_of_the_asked_feature_leaves_the_list():
    """A coastline and a waterbody are one class and two things: the row's own
    vocabulary is what it publishes, and a row with no word for what was asked
    would fill the slot with something else under the right name."""
    choice = match(feature_need(of="coastline"), [
        ("fetch_coastline", hydrography({"coastline": "coastline"})),
        ("fetch_waterbody", hydrography({"waterbody": "waterbody"}))])
    assert choice.picked == "fetch_coastline"
    dropped, = [row for row in choice.rows if row.excluded]
    assert dropped.fetcher == "fetch_waterbody"
    assert "publishes nothing it calls coastline" in dropped.excluded
    assert "waterbody" in dropped.excluded


def test_a_row_that_states_no_vocabulary_answers_for_no_named_feature():
    """A row saying nothing about what it publishes cannot answer a question
    that names a feature; it is still a survivor of a question that names none."""
    rows = [("fetch_anything", hydrography())]
    assert not match(feature_need(of="coastline"), rows).picked
    assert match(feature_need(), rows).picked == "fetch_anything"


def test_the_source_is_called_by_its_own_word_for_the_feature(monkeypatch):
    """The same mechanism the observe row selects a characteristic through: the
    row that knows both names maps the need onto the param this source states
    it in."""
    from types import SimpleNamespace

    from trid3nt.sources._router import registration
    from trid3nt.runtime import match as m

    row = hydrography(
        {"channel network": "default", "drainage network": "drainage"},
        ask={"waterway_type": "need:of"})
    monkeypatch.setitem(registration._SPEC_REGISTRY, "fetch_ways",
                        SimpleNamespace(params={"bbox": {"required": True}},
                                        coverage=[row]))
    choice = match(feature_need(of="drainage network"), [("fetch_ways", row)])
    ask = m.ask_for(choice, {"bbox": [-122.68, 45.51, -122.66, 45.53]},
                    *WILLAMETTE, {"of": "drainage network"})
    assert ask["waterway_type"] == "drainage"


def test_a_stated_measured_word_is_what_the_source_is_called_with(monkeypatch):
    """A run naming what it measures ("Boron") is matched to a row that hears the
    need in its own word, past its vocabulary, and the source is asked for it;
    a row that cannot be told it leaves the list."""
    from types import SimpleNamespace

    from trid3nt.sources._router import registration
    from trid3nt.runtime import match as m

    asks = hydrography({"NO3": "Nitrate"}, ask={"characteristic": "need:of"})
    deaf = hydrography({"NO3": "Nitrate"})
    monkeypatch.setitem(registration._SPEC_REGISTRY, "fetch_quality",
                        SimpleNamespace(params={"bbox": {"required": True}},
                                        coverage=[asks]))
    choice = match(feature_need(of="CONCENTRATION", measured="Boron"),
                   [("fetch_quality", asks), ("fetch_deaf", deaf)])
    assert choice.picked == "fetch_quality"
    dropped, = [row for row in choice.rows if row.excluded]
    assert "cannot be told Boron" in dropped.excluded
    ask = m.ask_for(choice, {"bbox": [-122.68, 45.51, -122.66, 45.53]},
                    *WILLAMETTE, {"of": "CONCENTRATION", "measured": "Boron"})
    assert ask["characteristic"] == "Boron"


def test_a_series_need_with_no_moment_stated_asks_no_source_at_all():
    """A record is a reading AT A TIME. A run that stated none has no window to
    put, so the source that would have answered with its latest one is not
    asked, and the refusal says which."""
    from trid3nt.runtime.match import NO_MOMENT

    choice = match(Need(slot="inflow", data_class="discharge series",
                        lon=WILLAMETTE[0], lat=WILLAMETTE[1]),
                   [("fetch_gauges", gauges())])
    assert choice.picked == ""
    assert NO_MOMENT in choice.rows[0].excluded
    assert choice.sentence.startswith(f"inflow: {NO_MOMENT}")
    assert "discharge series" in choice.sentence


def test_no_level_or_discharge_source_can_be_reached_without_a_moment():
    """Every published source of the two classes a level and a discharge slot
    read states a SERIES window, so the gate above covers every one of them:
    neither slot has a source it could fall through to for a latest record."""
    from trid3nt.runtime.match import sources_with_coverage

    rows = [(name, row) for name, row in sources_with_coverage()
            if row.data_class in ("water level series", "discharge series")]
    assert rows
    assert [name for name, row in rows if not row.window.series] == []


def test_every_series_row_of_the_registry_is_unasked_without_a_moment():
    """The sweep the two tests above cannot reach: every row the registry
    states a SERIES window on is dropped with NO_MOMENT when the run states no
    moment - even a loosened window does not lift it - and no stated moment
    drops one for it, so a new time-grained class is pinned the day it lands."""
    from trid3nt.runtime.match import (
        NO_MOMENT, sources_with_coverage)

    rows = [(name, row) for name, row in sources_with_coverage()
            if row.window.series]
    assert rows
    for name, row in rows:
        for need in (Need(slot="probe", data_class=row.data_class),
                     Need(slot="probe", data_class=row.data_class,
                          loosen=LOOSEN_WINDOW)):
            choice = match(need, [(name, row)])
            reason = " ".join(r.excluded or "" for r in choice.rows)
            assert not choice.picked, (name, row.data_class, reason)
            assert NO_MOMENT in reason, (name, row.data_class, reason)
        stated = match(Need(slot="probe", data_class=row.data_class,
                            opens=DURING, until=UNTIL), [(name, row)])
        assert NO_MOMENT not in " ".join(r.excluded or "" for r in stated.rows), \
            (name, row.data_class)


def test_a_template_read_through_the_library_reaches_the_declared_rows():
    """A template resolved in a fresh process imports no fetcher, yet the match
    must still find every declared row: a script template is read, never imported."""
    code = textwrap.dedent("""
        import json

        from trid3nt import templates
        from trid3nt.runtime.match import sources_with_coverage

        templates.get("modflow_water_table")
        rows = sources_with_coverage()
        print(json.dumps(sorted({row.data_class for _name, row in rows})))
        """)
    done = subprocess.run([sys.executable, "-c", code], cwd=REPO,
                          capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr[-3000:]
    classes = set(json.loads(done.stdout.strip().splitlines()[-1]))
    assert {"terrain", "hydrography"} <= classes


def _asked_over(monkeypatch, cadence, params, name):
    """The window a row stating ``cadence`` is asked over for a six-hour run."""
    from types import SimpleNamespace

    from trid3nt.sources._router import registration
    from trid3nt.runtime import match as m

    opens, until = "2026-09-10T12:00:00Z", "2026-09-10T18:00:00Z"
    row = gauges(data_class="water level series", cadence=cadence)
    monkeypatch.setitem(registration._SPEC_REGISTRY, name, SimpleNamespace(
        params={param: {} for param in params}, coverage=[row]))
    choice = match(Need(slot="level", data_class="water level series",
                        lon=WILLAMETTE[0], lat=WILLAMETTE[1],
                        opens=opens, until=until), [(name, row)])
    assert choice.picked == name
    ask = m.base_ask(choice, "level", None, *WILLAMETTE, opens, until)
    return tuple(ask[param] for param in params)


def test_an_hourly_row_is_asked_the_hour_either_side_of_the_run(monkeypatch):
    """A window asked instant for instant is answered with the first sample
    INSIDE it, which leaves the run's own opening and close unmeasured: the ask
    opens one of the row's own cadences early and closes one late, so the record
    holds the observation at or before the opening and the one at or after the
    close."""
    assert _asked_over(monkeypatch, "hourly observations",
                       ("start_time", "end_time"), "fetch_hourly") == (
        "2026-09-10T11:00:00+00:00", "2026-09-10T19:00:00+00:00")


def test_a_daily_row_is_asked_the_day_before_and_the_day_after(monkeypatch):
    """The cadence is the ROW'S own: a daily record brackets the same six-hour
    run with the day either side of it, and a source that spells its window as
    DATES is still asked in days."""
    assert _asked_over(monkeypatch, "daily samples",
                       ("start_date", "end_date"), "fetch_daily") == (
        "2026-09-09", "2026-09-11")


def test_a_row_stating_no_interval_this_reads_is_bracketed_by_a_day(monkeypatch):
    """A cadence nobody can read is not a reason to ask instant for instant, so
    the widest cadence a series is published at stands in for it."""
    assert _asked_over(monkeypatch, "irregular field campaigns",
                       ("start_time", "end_time"), "fetch_irregular") == (
        "2026-09-09T12:00:00+00:00", "2026-09-11T18:00:00+00:00")


# THE QUANTITY FILTER, over the real registry rows: ``of`` filters a class's rows by
# the quantity each source states it publishes only where some row of the class
# states that quantity; anywhere else it stays the column word it always was.

_DES_MOINES = (-93.655, 41.676)


def _registered_rows():
    from trid3nt.runtime.match import sources_with_coverage

    return sources_with_coverage()


def _quantity_need(data_class, of, geometry="", where=_DES_MOINES):
    return Need(slot="row", data_class=data_class, of=of, geometry=geometry,
                lon=where[0], lat=where[1], opens=DURING, until=UNTIL,
                frame="NAVD88", mesh_m=100.0)


@pytest.mark.parametrize(("data_class", "of", "fetcher"), [
    ("aquifer property", "aquifer_transmissivity", "usgs.conus_surficial_groundwater.transmissivity"),
    ("aquifer property", "aquifer_hydraulic_conductivity", "usgs.des_moines_mf6.k"),
    ("aquifer property", "aquifer_layer_elevation", "usgs.des_moines_mf6.layers"),
    ("aquifer property", "groundwater_recharge", "usgs.conus_groundwater_recharge"),
])
def test_a_need_of_a_published_quantity_takes_only_the_source_publishing_it(
        data_class, of, fetcher):
    choice = match(_quantity_need(data_class, of), _registered_rows())
    assert choice.picked == fetcher
    assert [row.fetcher for row in choice.rows if not row.excluded] == [fetcher]
    assert all(row.excluded for row in choice.rows if row.fetcher != fetcher)


_CAPE_COD = (-70.56, 41.635)
_NOWHERE_IN_A_GRID = (-100.0, 35.0)


@pytest.mark.parametrize("mesh_m", [20.0, 100.0, 150.0, 300.0, 1000.0])
@pytest.mark.parametrize("where", [_DES_MOINES, _CAPE_COD])
def test_inside_a_published_model_grid_its_thickness_is_the_models_alone(mesh_m, where):
    need = dataclasses.replace(
        _quantity_need("aquifer property", "aquifer_saturated_thickness", where=where), mesh_m=mesh_m)
    choice = match(need, _registered_rows())
    expected = "usgs." + ("jbcc" if where == _CAPE_COD else "des_moines") + "_mf6.thickness"
    assert [row.fetcher for row in choice.rows if not row.excluded] == [expected]
    assert choice.picked == expected


@pytest.mark.parametrize("where", [_DES_MOINES, _CAPE_COD])
def test_inside_a_published_model_grid_the_water_table_elevation_is_the_models_alone(where):
    """No other source publishes the water table as an elevation, so outside the grids the need is unmatched."""
    choice = match(_quantity_need("groundwater level", "water_table_elevation", where=where), _registered_rows())
    expected = "usgs." + ("jbcc" if where == _CAPE_COD else "des_moines") + "_mf6.water_table"
    assert [row.fetcher for row in choice.rows if not row.excluded] == [expected]
    assert choice.picked == expected
    nowhere = match(_quantity_need("groundwater level", "water_table_elevation", where=_NOWHERE_IN_A_GRID),
                    _registered_rows())
    assert not nowhere.picked


@pytest.mark.parametrize("where", [_DES_MOINES, _CAPE_COD, _NOWHERE_IN_A_GRID])
def test_the_water_table_depth_is_the_regional_grids_everywhere(where):
    choice = match(_quantity_need("groundwater level", "water_table_depth", where=where), _registered_rows())
    assert choice.picked == "usgs.conus_surficial_groundwater.water_table_depth"


def test_outside_every_model_grid_no_source_publishes_the_thickness():
    choice = match(_quantity_need("aquifer property", "aquifer_saturated_thickness", where=_NOWHERE_IN_A_GRID),
                   _registered_rows())
    assert not choice.picked
    assert not [row for row in choice.rows if not row.excluded]


def test_the_wells_measuring_the_class_are_not_the_quantity_the_grid_publishes():
    choice = match(_quantity_need("groundwater level", "water_table_depth"),
                   _registered_rows())
    wells = next(row for row in choice.rows
                 if row.fetcher == "usgs.waterdata.field_measurements")
    assert wells.excluded == ("publishes no stated quantity and this slot asks "
                              "for water_table_depth")


def test_a_quantity_no_source_of_the_class_publishes_refuses_naming_it():
    choice = match(_quantity_need("aquifer property", "aquifer_porosity"),
                   _registered_rows())
    assert not choice.picked
    assert "aquifer_porosity" in choice.sentence


def _declared_of_needs():
    """Every (class, of) a registered template's row asks the match for: a row's
    ``of=``, and a domain's kind - which reaches the match as its ``of`` - stated
    or read off a seed, as every word a hydrography row publishes."""
    from trid3nt.inputs.slots import DOMAIN
    from trid3nt.entries import CATALOGS

    asked = set()
    for entry in CATALOGS["template"].values():
        workflow = getattr(entry.fn, "workflow", None)
        for row in getattr(workflow, "inputs", ()):
            if not row.data_class:
                continue
            word = row.kind if row.slot is DOMAIN else row.observes
            if word:
                asked.add((row.data_class, word, row.geometry or ""))
    for _name, coverage in _registered_rows():
        if coverage.data_class == "hydrography":
            asked |= {("hydrography", word, "") for word in coverage.vocabulary}
    return asked


def test_every_declared_of_matches_as_it_did_unless_it_names_a_published_quantity(
        monkeypatch):
    from trid3nt.runtime import match as matching

    rows = _registered_rows()
    places = (WILLAMETTE, _DES_MOINES, (-82.42, 42.97))
    by_quantity = set()
    for data_class, of, geometry in sorted(_declared_of_needs()):
        for where in places:
            need = _quantity_need(data_class, of, geometry, where)
            now = match(need, rows)
            with monkeypatch.context() as quantities_unread:
                quantities_unread.setattr(matching, "_quantity", lambda name: "")
                before = match(need, rows)
            if now.model_dump() != before.model_dump():
                by_quantity.add((data_class, of))
    assert by_quantity == {
        ("aquifer property", "aquifer_hydraulic_conductivity"),
        ("aquifer property", "aquifer_saturated_thickness"),
        ("aquifer property", "groundwater_recharge"),
        ("groundwater level", "water_table_elevation"),
        ("soil", "scs_curve_number")}


@pytest.mark.parametrize(("fetcher", "data_class", "param", "asked"), [
    ("chc.chirps", "precipitation series", "date", "2024-06-01"),
    ("nasa.firms.active_fire", "ignition", "date", "2024-06-01"),
    ("noaa.hrrr", "weather forcing", "cycle", DURING),
])
def test_a_series_row_stating_its_moment_in_one_param_is_asked_the_runs_opening(
        fetcher, data_class, param, asked):
    """A source called by one date or one cycle is a survivor of a run that states
    its moment, and is handed that moment in the param its own spec declares."""
    from trid3nt.runtime.match import base_ask

    rows = [(name, row) for name, row in _registered_rows()
            if name == fetcher and row.data_class == data_class]
    assert rows
    choice = match(Need(slot="probe", data_class=data_class, lon=_DES_MOINES[0],
                        lat=_DES_MOINES[1], opens=DURING, until=UNTIL), rows)
    assert choice.picked == fetcher, choice.sentence
    ask = base_ask(choice, "probe", None, *_DES_MOINES, DURING, UNTIL)
    assert ask[param] == asked


@pytest.mark.parametrize("mesh_m", [None, 20.0])
def test_a_row_stating_its_cell_ranks_before_one_stating_none_all_else_tied(mesh_m):
    """Everything but the stated cell is equal, and the unstated row is the more recent (it reports to now)."""
    unstated = surface(data_class="hydrography", res=None, latest=None, datum=None)
    stated = surface(data_class="hydrography", res=5.0, datum=None)
    need = bed_need(slot="domain", data_class="hydrography", mesh_m=mesh_m, frame=None)
    for order in ([("a_unstated", unstated), ("z_stated", stated)],
                  [("z_stated", stated), ("a_unstated", unstated)]):
        assert match(need, order).picked == "z_stated"


def test_with_no_mesh_stated_the_finer_cell_ranks_first_whatever_the_names():
    """Resolution orders the rows when the run states no mesh; a name is never a fact."""
    coarse = surface(res=30.0, datum=None)
    fine = surface(res=10.0, datum=None)
    need = bed_need(mesh_m=None, frame=None)
    for order in ([("fetch_a_coarse", coarse), ("fetch_z_fine", fine)],
                  [("fetch_z_fine", fine), ("fetch_a_coarse", coarse)]):
        choice = match(need, order)
        assert choice.picked == "fetch_z_fine"
        assert not choice.tie


def test_rows_equal_on_every_fact_keep_the_order_they_were_declared_in():
    """An exact tie is reported as one and the order handed in decides, not the names."""
    for order in (["fetch_z", "fetch_a"], ["fetch_a", "fetch_z"]):
        choice = match(bed_need(), [(name, surface()) for name in order])
        assert choice.tie
        assert choice.picked == order[0]


def test_the_copalis_terrain_ask_with_no_mesh_picks_the_finer_dem():
    from trid3nt.runtime.match import sources_with_coverage

    choice = match(Need("topography", "terrain", lon=-124.17, lat=47.12),
                   sources_with_coverage())
    assert choice.picked == "usgs.three_dep.one_3_arcsec", choice.sentence
    assert not choice.tie


def test_a_span_asks_a_series_for_its_record_and_a_moment_does_not(monkeypatch):
    """The row names the param that switches its series on; a span sets it, a moment leaves the source's latest reading."""
    from types import SimpleNamespace

    from trid3nt_contracts.coverage import SourceChoice, SourceOption
    from trid3nt.sources._router import registration
    from trid3nt.runtime.match import base_ask

    row = gauges(data_class="water level series", kind="predicted")
    row.window.series_param = "include_series"
    monkeypatch.setitem(registration._SPEC_REGISTRY, "fetch_forecast", SimpleNamespace(
        params={"bbox": {}, "include_series": {}}, coverage=[row]))
    choice = SourceChoice(slot="level", data_class="water level series", picked="fetch_forecast",
                          rows=[SourceOption(fetcher="fetch_forecast", kind="predicted")])
    span = base_ask(choice, "level", None, None, None, DURING, UNTIL)
    moment = base_ask(choice, "level", None, None, None, DURING, None)
    assert span["include_series"] is True
    assert "include_series" not in moment


def test_a_series_switch_on_a_surface_is_refused():
    with pytest.raises(ValueError):
        CoverageWindow(series=False, series_param="include_series")
