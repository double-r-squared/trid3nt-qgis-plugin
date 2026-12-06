"""Offline unit tests for the telemac_rain_on_grid engine template.

No solver / no network: registration shape, the domain and bed slots it stands
on, the mesh band it states for itself, the declared step sequence, and the deck
the fill writes over an accepted mesh. Live end-to-end (the traced catchment +
solve + hydrograph) is the telemac_rain_on_grid canary and its refined variant,
whose packets are the evidence.
"""

from __future__ import annotations
from trid3nt.engines.telemac.authoring.selafin_io import (
    BOUNDARY_CONDITIONS_FILE,
    GEOMETRY_FILE,
)

import numpy as np
import pytest
from trid3nt.inputs import DesignStorm, Rain
from trid3nt.inputs.rain import rain
from trid3nt.inputs.slots import BED, DOMAIN
from trid3nt.templates import get
from seated import value_inputs


def test_registered_on_the_model_surface():
    """The catchment front is LIVE, and the granularity it declares is the
    runtime's own lever at this question's own default."""
    import trid3nt_server.main as _main
    telemac_rain_on_grid = get("telemac_rain_on_grid").fn

    _main._import_tools_registry()
    from trid3nt.entries import CATALOGS
    from trid3nt.tools import TOOL_REGISTRY

    assert "telemac_rain_on_grid" not in TOOL_REGISTRY
    assert "telemac_rain_on_grid" in CATALOGS["template"]

    md = telemac_rain_on_grid.workflow.metadata
    assert md.engine == "telemac"
    assert md.tier == "template"
    assert md.cacheable is False
    assert md.ttl_class == "live-no-cache"
    assert md.source_class == "workflow_dispatch"


def _rows():
    return {row.name: row for row in get("telemac_rain_on_grid").fn.workflow.inputs}


def test_the_catchment_is_one_need_row_asked_at_the_pour_point():
    """The catchment names the CLASS it needs, the FEATURE of it this question
    is about and the pour point it is asked at; which fetcher answers - a traced
    watershed, a drawn basin - is the match's. A drawn basin fills the same
    slot."""
    rows = _rows()
    domain = rows["domain"]
    assert domain.slot is DOMAIN and domain.data_class == "hydrography"
    assert domain.kind == "basin"
    assert domain.coercion["near"] == "pour_point"
    assert domain.span_km == 15.0
    assert domain.producer is None
    assert domain.fills_from_user


def test_a_pond_beside_the_pour_point_is_not_this_question_s_catchment():
    """Hydrography is one class and many things: a 50 m NHD waterbody within
    the seed's own search distance is mapped water and no catchment, and the
    feature the row asks for is what keeps it off the slot."""
    from trid3nt.runtime.match import Need, match, sources_with_coverage
    from trid3nt.entries import CATALOGS
    from trid3nt.tools import TOOL_REGISTRY

    CATALOGS["source"]["fetch_watershed"]
    CATALOGS["source"]["fetch_nhd_waterbody_at_point"]
    domain = _rows()["domain"]
    choice = match(Need(slot="domain", data_class=domain.data_class,
                        lon=-83.40402, lat=35.05746, of=domain.kind),
                   sources_with_coverage())
    assert choice.picked == "fetch_watershed"
    assert [row.fetcher for row in choice.rows if not row.excluded] == [
        "fetch_watershed"]


def test_the_bed_is_one_need_row_the_whole_surface_over_a_catchment():
    """An OVERLAND domain has no channel bottom under a hillslope, so the bed
    is the terrain itself, not a measurement laid over something else."""
    rows = _rows()
    bed = rows["bed"]
    assert bed.slot is BED and bed.data_class == "terrain"
    assert bed.producer is None
    # exactly one bed row: the workflow's own stages refuse a second.
    assert [r.name for r in _rows().values() if r.slot is BED] == ["bed"]


def test_the_outlet_rides_on_the_domain_since_no_runs_row_exists():
    """The catchment's one liquid boundary comes off the domain's own producer -
    the stretch of the divide it measured, typed rating_curve - since there is
    no runs row any more; a drawn basin carries its own runs or none."""
    MESH = get("telemac_rain_on_grid").fn.workflow.template.MESH

    op = [o for o in MESH.ops if o.fn == "set_boundary_roles"]
    assert len(op) == 1
    assert set(op[0].kwargs) == {"runs"}
    assert op[0].kwargs["runs"] == "domain"
    assert "runs" not in _rows()


def test_the_mesh_is_a_band_whose_rim_is_locked_at_the_size_word():
    """A catchment is triangulated fine along its channels and coarse on the
    hillslopes, so this question states its own recipe; the rim is locked
    between the sizing and the gradation, because no sizing function the library
    has measures the domain's own outline."""
    MESH = get("telemac_rain_on_grid").fn.workflow.template.MESH

    assert [o.fn for o in MESH.ops] == [
        "distance_sizing_from_line_function", "set_rim_size",
        "enforce_mesh_gradation", "delete_boundary_faces",
        "delete_faces_connected_to_one_face",
        "make_mesh_boundaries_traversable", "fix_mesh", "set_bed",
        "set_boundary_roles"]
    assert MESH.extent == "domain"
    assert MESH.resolution_m == "mesh_resolution_m"
    sizing = next(o for o in MESH.ops if o.fn == "distance_sizing_from_line_function")
    assert sizing.kwargs["line_file"] == "rivers"
    assert sizing.kwargs["max_edge_length"] == "mesh_max_edge_m"
    bed = next(o for o in MESH.ops if o.fn == "set_bed")
    assert bed.kwargs["source"] == "bed"
    assert bed.kwargs["condition"] == "pit_fill"


def test_docstring_carries_the_applicability_envelope():
    telemac_rain_on_grid = get("telemac_rain_on_grid").fn
    doc = telemac_rain_on_grid.__doc__ or ""
    assert "RAIN" in doc and "catchment" in doc.lower()
    assert "hydrograph" in doc.lower()
    assert "SCS" in doc or "curve-number" in doc.lower() or "curve number" in doc.lower()
    assert "SINGLE-STORM" in doc and "steep catchments" in doc


def test_corpus_yaml_present_and_routes():
    from pathlib import Path

    import yaml

    import trid3nt.templates.telemac.rain_on_grid as pkg

    corpus = Path(pkg.__file__).parent / "rain_on_grid.yaml"
    assert corpus.exists()
    data = yaml.safe_load(corpus.read_text())
    assert "summary" in data
    assert any("runoff" in q.lower() for q in data["queries"])


def test_the_outputs_are_the_flux_across_the_outlet_the_user_placed():
    """The depth is the module's to publish; what this template lists is the read
    the user gives a place - the flux the engine printed across the outlet,
    charted and placed as the station that carries it, under the one name the
    calibration seam pairs against a gauge."""
    from trid3nt.render.formats import quantity_of
    template = get("telemac_rain_on_grid").fn.workflow.template
    CAPTIONS, OUTPUTS = template.CAPTIONS, template.OUTPUTS

    assert [(p.kind, p.variable, p.publish) for p in OUTPUTS] == [
        ("series", "FLUX", "chart"), ("series", "FLUX", "station")]
    assert quantity_of(CAPTIONS["FLUX"]) == "outlet_hydrograph"


def test_every_declared_param_and_the_two_slots_are_on_the_wire():
    """Every declared param reaches the model-facing schema, and so do the domain and bed slots - a basin
    the user draws and a survey they own supersede the producers this template
    prefers."""
    import inspect

    fn = get("telemac_rain_on_grid").fn

    wire = set(inspect.signature(fn).parameters)
    assert {p.name for p in value_inputs(fn.workflow)} <= wire
    assert {"pour_point", "mesh_resolution_m", "rain", "domain", "bed", "mesh"} <= wire


def test_no_domain_twin_or_keyword_twin_is_declared():
    """A template declares no param the module's dictionary or the runtime
    already describes: the AOI it used to carry is the domain slot, the clock,
    the cadence, the step, the storm's window and the ground's wetness are the
    deck's keywords, the granularity is the runtime's."""
    fn = get("telemac_rain_on_grid").fn

    declared = {p.name for p in value_inputs(fn.workflow)}
    assert not (declared & {"location", "bbox", "output_interval_min",
                            "time_step_s", "mesh_min_edge_m", "mesh_grade",
                            "bed_dem_resolution_m", "river_source",
                            "landcover_dataset", "rain_window",
                            "sim_duration_hr", "sim_duration_s",
                            "storm_duration_hr", "antecedent_moisture",
                            "design_storm_mm_per_hr"})


_NODES = (np.array([[0.0, 0.0], [20.0, 0.0], [0.0, 10.0], [20.0, 10.0]]),
          np.array([[0, 1, 2], [1, 3, 2]]),
          np.array([1.0, 0.8, 1.2, 1.0]),
          np.array([[-83.4, 35.0], [-83.39, 35.0], [-83.4, 35.01], [-83.39, 35.01]]))
#: The land cover under those four nodes: forest, urban, water and grassland.
_CLASSES = {(-83.4, 35.0): 42, (-83.39, 35.0): 24, (-83.4, 35.01): 11,
            (-83.39, 35.01): 71}

#: The GCN250 ARC II curve number under the same four nodes.
_GCN = {(-83.4, 35.0): 70.0, (-83.39, 35.0): 80.0, (-83.4, 35.01): 98.0, (-83.39, 35.01): 60.0}

#: What the outlet's own step hands the deck: the boundary that holds the curve,
#: how many the solver walks, and the Z(Q) rows themselves.
_OUTLET = {"at_boundary": 1, "of_boundaries": 1,
           "rows": [[0.0, 0.8], [2.5, 1.1], [5.0, 1.4]],
           "note": "derived Z(Q) at liquid boundary 1"}


def _accepted_catchment_mesh():
    """The mesh step's record for an accepted catchment, as the author reads it."""
    from types import SimpleNamespace

    return {
        "artifact": SimpleNamespace(
            utm_epsg=32617, bbox=(-83.47, 35.02, -83.36, 35.10),
            name="coweeta creek",
            probes={"area_km2": 2.5, "edge_length_m": {"min": 40.0, "max": 300.0}}),
        "mesh_id": "M1",
        "engine_files": {
            GEOMETRY_FILE: "s3://cache/mesh/M1/mesh.slf",
            BOUNDARY_CONDITIONS_FILE: "s3://cache/mesh/M1/mesh.cli"},
        "display_uri": "s3://cache/mesh/M1/mesh.2dm",
        "node_count": 4, "element_count": 2, "min_edge_m": 40.0,
        "provenance": {"bed_source": "3dep 100%", "sizing_source": "nhdplus_hr",
                       "domain_source": "fetch_watershed basin (1 part(s))"},
    }


@pytest.fixture()
def rog_run(monkeypatch, tmp_path):
    """The seated ``open_water`` and the fill over it, with the accepted
    mesh's reads and the land-cover raster stood in for.

    The DECK is real: every keyword and every file the template states is resolved
    here, without the container the serializer writes them through."""
    import trid3nt.mesh.shared.nodes as nodes_mod
    from trid3nt.engines.telemac.authoring import accepted_mesh as mesh_mod
    from trid3nt.engines.telemac.authoring import opening as asm_mod

    monkeypatch.setenv("TRID3NT_RUNS_DIR", str(tmp_path))
    monkeypatch.setattr(nodes_mod, "read_accepted_mesh_nodes",
                        lambda _uri, utm_epsg=None: _NODES)
    monkeypatch.setattr(mesh_mod, "read_accepted_mesh_nodes",
                        lambda _uri, utm_epsg=None: _NODES)
    monkeypatch.setattr(
        nodes_mod, "sample_layer_at_nodes",
        lambda layer, lonlat, interp="nearest", fill_holes=True: np.array(
            [(_GCN if "gcn" in layer["uri"] else _CLASSES)[(round(float(a), 2), round(float(b), 2))]
             for a, b in lonlat], dtype=float))
    monkeypatch.setattr("trid3nt.sources.cache.read_object_bytes_s3",
                        lambda _uri: b"")

    async def _fill(rain_record=None, duration_s=None, keywords=None, **params):
        from trid3nt.engines.telemac.modules import fill
        STEERING = get("telemac_rain_on_grid").fn.workflow.steering

        mesh = _accepted_catchment_mesh()
        asked = {"curve_number": None, "steep_slope_correction": False,
                 "rain": rain_record or DesignStorm(600.0, 6.0),
                 **params}
        # THE CLOCK IS THE DECK'S: the settle is handed the seconds the deck
        # states, the way the workflow's own stage reads them off it.
        settled = await asm_mod.open_water(
            mesh=mesh,
            files={"engine_files": dict(mesh["engine_files"]),
                   "topology": {"roles": {"rating_curve": [1, 3]},
                                "liquid_boundary_order": ["rating_curve"],
                                "liquid_boundary_prescribes": ["elevation"]}},
            duration_s=(STEERING.ASSERTED["DURATION"] if duration_s is None
                        else duration_s),
            geometry=STEERING.ASSERTED["GEOMETRY_FILE"],
            boundary=STEERING.ASSERTED["BOUNDARY_CONDITIONS_FILE"],
            result=STEERING.ASSERTED["RESULTS_FILE"], mesh_resolution_m=40.0)
        sheet = fill(STEERING, **(keywords or {}), settled=settled["keywords"],
                     produced={"settled": settled, "mesh": mesh, "outlet": _OUTLET,
                               "landcover": {"uri": "s3://cache/lc.tif", "units": "nlcd_class_code"},
                               "curve_numbers": {"uri": "s3://cache/gcn.tif", "units": "curve_number_arc_ii"},
                               # The record row is CONTEXT: where the analysis
                               # published nothing over this catchment the row
                               # is absent, and a tail off it reads as nothing.
                               "rain": params.get("rain", rain_record or DesignStorm(600.0, 6.0))},
                     params=asked)
        return settled, sheet

    return _fill


@pytest.mark.asyncio
async def test_a_constant_storm_states_a_deck_and_names_no_fortran(rog_run):
    settled, sheet = await rog_run()
    facts = settled["server_facts"]
    assert facts["utm_epsg"] == 32617
    assert facts["npoin"] == 4 and facts["nelem"] == 2
    assert facts["result_slf"] == "r2d_rog.slf"

    deck = dict(sheet.resolved())
    assert deck["GEOMETRY FILE"] == "rog.slf"
    assert deck["BOUNDARY CONDITIONS FILE"] == "rog.cli"
    assert deck["RESULTS FILE"] == "r2d_rog.slf"
    assert deck["FORMATTED DATA FILE 2"] == "rog_cn_map.dat"
    assert deck["RAINFALL-RUNOFF MODEL"] == 1
    assert deck["ANTECEDENT MOISTURE CONDITIONS"] == 2
    # the design rate is the engine's own constant branch, and its window closes
    # inside the run so the recession limb appears.
    assert deck["RAIN OR EVAPORATION"] is True
    assert deck["RAIN OR EVAPORATION IN MM PER DAY"] == pytest.approx(600.0)
    assert deck["DURATION OF RAIN OR EVAPORATION IN HOURS"] == 6.0
    # a constant-rain run compiles nothing, so the keyword is ABSENT: the
    # worker's strict gate reads a present one as a directory it must compile.
    assert "FORTRAN FILE" not in deck
    # The step and the cadence are the SETTLED domain's, off the edge the mesh
    # was built at, rather than numbers this template restates.
    assert deck["TIME STEP"] == settled["time_step_s"]
    # The CADENCE is this template's own opinion of the module's keyword, in
    # steps, and the listing is printed on the same beat as the frames.
    assert deck["GRAPHIC PRINTOUT PERIOD"] == 900
    assert deck["LISTING PRINTOUT PERIOD"] == 900
    assert deck["DURATION"] == 43200.0
    # The level the outlet holds comes from the DERIVED curve beside the deck,
    # at the number the mesh's own walk gave that boundary.
    assert deck["STAGE-DISCHARGE CURVES"] == [1]
    assert deck["STAGE-DISCHARGE CURVES FILE"] == "rog_rating.txt"
    assert "PRESCRIBED ELEVATIONS" not in deck
    assert "PRESCRIBED FLOWRATES" not in deck
    assert sheet.files["rog_rating.txt"].splitlines()[0].startswith(
        "#derived Z(Q) at liquid boundary 1")
    # every file the deck names is stated beside it
    assert set(sheet.files) == {"rog_cn_map.dat", "rog_friction.tbl",
                                "rog_zones.dat", "rog_rating.txt"}


@pytest.mark.asyncio
async def test_the_infiltration_surface_is_read_off_the_land_cover_at_the_fill(rog_run):
    """The curve number at every node is the GCN250 layer's and the roughness is the NLCD table's for the class under it;
    the sheet records the surface as the composite's own."""
    _settled, sheet = await rog_run()
    cn_rows = sheet.files["rog_cn_map.dat"].splitlines()[1:]
    assert [row.split()[2] for row in cn_rows] == ["70.000", "80.000", "98.000",
                                                   "60.000"]
    zones = dict(line.split() for line in sheet.files["rog_zones.dat"].splitlines())
    laws = {line.split()[0]: line.split()[2]
            for line in sheet.files["rog_friction.tbl"].splitlines()
            if line[:1].isdigit()}
    assert [laws[zones[str(i)]] for i in range(1, 5)] == ["0.320", "0.040", "0.035",
                                                          "0.368"]
    deck = dict(sheet.resolved())
    # The LAW the zones are read under is the DECK's own statement - the
    # composite writes the roughness column and the zones that index it, and a
    # Manning table read under another law is a different run.
    assert deck["LAW OF BOTTOM FRICTION"] == 4
    assert sheet.filled["LAW_OF_BOTTOM_FRICTION"].provenance.origin.value == \
        "template"
    assert str(sheet.filled["FORMATTED_DATA_FILE_2"].provenance) == \
        "producer: infiltration"
    assert str(sheet.filled["ZONES_FILE"].provenance) == "producer: infiltration"


@pytest.mark.asyncio
async def test_a_catchment_with_a_node_on_an_unlisted_class_refuses_at_the_fill(rog_run, monkeypatch):
    """The template ships no row for a class outside the table, so a node on one refuses by code."""
    from trid3nt.engines.telemac.errors import TelemacError

    monkeypatch.setitem(_CLASSES, (-83.39, 35.01), 73)
    with pytest.raises(TelemacError) as refused:
        await rog_run()
    assert refused.value.error_code == "TELEMAC_LANDCOVER_CLASS_UNSTATED"
    assert "73 under 1 node" in str(refused.value)


@pytest.mark.asyncio
async def test_a_gcn250_hole_under_a_node_refuses_at_the_fill(rog_run, monkeypatch):
    from trid3nt.engines.telemac.errors import TelemacError

    monkeypatch.setitem(_GCN, (-83.39, 35.01), 255.0)
    with pytest.raises(TelemacError) as refused:
        await rog_run()
    assert refused.value.error_code == "TELEMAC_CURVE_NUMBER_UNSTATED"
    assert "under 1 of 4 mesh nodes" in str(refused.value)


def test_the_curve_number_row_asks_for_the_scs_curve_number_and_only_gcn250_publishes_it():
    """The row asks the soil class for its curve number; the quantity filter leaves GCN250 alone, whose default product is the average (ARC II)."""
    from trid3nt.runtime.match import Need, ranked_choice
    from trid3nt.sources._router.spec import compose_specs_from_tree

    row = get("telemac_rain_on_grid").fn.workflow.input("curve_numbers")
    assert (row.data_class, row.observes) == ("soil", "scs_curve_number")
    choice, eligible = ranked_choice(Need(slot="curve_numbers", data_class="soil", of=row.observes,
                                          aoi=(-83.5, 35.0, -83.4, 35.1)))
    assert eligible == ("fetch_gcn250_curve_numbers",)
    spec = compose_specs_from_tree()["fetch_gcn250_curve_numbers"]
    assert spec.params["antecedent_moisture"].default == "average"


@pytest.mark.asyncio
async def test_a_uniform_curve_number_overrides_the_field_and_keeps_the_roughness(
        rog_run):
    _settled, sheet = await rog_run(curve_number=70.0)
    cn_rows = sheet.files["rog_cn_map.dat"].splitlines()[1:]
    assert {row.split()[2] for row in cn_rows} == {"70.000"}
    assert "0.320" in sheet.files["rog_friction.tbl"]
    assert dict(sheet.resolved())["ANTECEDENT MOISTURE CONDITIONS"] == 2


@pytest.mark.asyncio
async def test_a_measured_series_drives_the_run_through_the_block_file(rog_run):
    """A record is hourly gross millimetres as it was reported; the blocks and
    the routine that reads them per timestep are the module's, not a step of
    this template's own."""
    settled, sheet = await rog_run(rain=Rain.every(3600.0, [3.0, 12.5, 0.0]),
                                   duration_s=10800.0)
    deck = dict(sheet.resolved())
    assert deck["FORTRAN FILE"] == "user_fortran"
    assert "RAINDEF=3" in sheet.files["user_fortran/runoff_scs_cn.f"]
    assert deck["FORMATTED DATA FILE 1"] == "rog_hyeto.txt"
    rows = [line.split() for line in sheet.files["rog_hyeto.txt"].splitlines()
            if line[:1].isdigit() and " " in line]
    assert rows[:3] == [["3600.000", "3.00000"], ["7200.000", "12.50000"],
                        ["10800.000", "0.00000"]]
    # the tail past the last simulated instant is DRY, so a storm that stops
    # inside the run stops in the file too.
    assert rows[-1] == [f"{settled['until_s'] + 3600.0:.3f}", "0.00000"]
    # The engine's rain source term is gated on the keyword: without it prosou.f
    # calls no runoff routine and the hyetograph is a file nobody reads. The
    # window keyword is NOT read on this branch, and the rate is the file's.
    assert deck["RAIN OR EVAPORATION"] is True
    assert "DURATION OF RAIN OR EVAPORATION IN HOURS" not in deck
    assert "RAIN OR EVAPORATION IN MM PER DAY" not in deck


@pytest.mark.asyncio
async def test_a_measured_storm_s_routine_is_staged_and_passes_the_staged_check(
        rog_run, tmp_path):
    """The routine the block file is read by is a file of the run directory, so
    the deck names a directory the staged check finds beside it."""
    from trid3nt.engines.telemac.authoring import selafin_io, staged_check

    _settled, sheet = await rog_run(rain=Rain.every(3600.0, [3.0, 12.5, 0.0]),
                                    duration_s=10800.0)
    deck = dict(sheet.resolved())
    rundir = tmp_path / "staged"
    rundir.mkdir()
    for name, content in sheet.files.items():
        (rundir / name).parent.mkdir(parents=True, exist_ok=True)
        (rundir / name).write_text(content)
    xy, cells, bed, _lonlat = _NODES
    selafin_io.write_telemac_pair(
        rundir, x=xy[:, 0], y=xy[:, 1], cells=cells, bed=bed,
        roles={"rating_curve": [1, 3]})
    (rundir / "mesh.slf").rename(rundir / deck["GEOMETRY FILE"])
    (rundir / "mesh.cli").rename(rundir / deck["BOUNDARY CONDITIONS FILE"])
    (rundir / "t2d_rog.cas").write_text("".join(
        f"{keyword} = '{value}'\n" for keyword, value in deck.items()
        if keyword.endswith(" FILE")) + "TIME STEP = 1.0\nDURATION = 10800.0\n")

    read = staged_check.check_staged_run(
        rundir, steering="t2d_rog.cas", inputs=[],
        written_by_the_engine=[deck["RESULTS FILE"]], duration_s=10800.0, cores=1)

    assert deck["FORTRAN FILE"] == "user_fortran"
    assert (rundir / "user_fortran" / "runoff_scs_cn.f").is_file()
    assert read["decks"] == ["t2d_rog.cas"]


@pytest.mark.asyncio
async def test_the_published_record_drives_the_run_where_the_ask_states_none(rog_run):
    """Two ways to state one storm: a series the caller states WINS, and where
    they state none the hours the record published drive the run."""
    record = rain({"times": ["2020-06-01T00:00", "2020-06-01T01:00",
                             "2020-06-01T02:00"],
                   "precip_mm": [1.0, 4.0, 2.0], "units": "mm"})
    _settled, sheet = await rog_run(rain_record=record, duration_s=10800.0)
    rows = [line.split() for line in sheet.files["rog_hyeto.txt"].splitlines()
            if line[:1].isdigit() and " " in line]
    assert rows[:3] == [["3600.000", "1.00000"], ["7200.000", "4.00000"],
                        ["10800.000", "2.00000"]]

    _settled, stated = await rog_run(rain_record=record,
                                     rain=Rain.every(3600.0, [9.0, 9.0]),
                                     duration_s=10800.0)
    rows = [line.split() for line in stated.files["rog_hyeto.txt"].splitlines()
            if line[:1].isdigit() and " " in line]
    assert rows[:2] == [["3600.000", "9.00000"], ["7200.000", "9.00000"]]


@pytest.mark.asyncio
async def test_the_deck_keywords_are_set_by_their_own_names(rog_run):
    """What used to be a friendly-named Param in front of a keyword is now the
    keyword: the user states ANTECEDENT MOISTURE CONDITIONS, DURATION and the
    storm's window by the names the dictionary publishes, and the floor beats
    the template's own opinion."""
    _settled, sheet = await rog_run(keywords={
        "ANTECEDENT_MOISTURE_CONDITIONS": 3,
        "DURATION_OF_RAIN_OR_EVAPORATION_IN_HOURS": 2.0,
        "DURATION": 7200.0})
    deck = dict(sheet.resolved())
    assert deck["ANTECEDENT MOISTURE CONDITIONS"] == 3
    assert deck["DURATION OF RAIN OR EVAPORATION IN HOURS"] == 2.0
    assert deck["DURATION"] == 7200.0
    assert str(sheet.filled["DURATION"].provenance) == "user"


@pytest.mark.asyncio
async def test_the_outputs_are_exactly_what_the_run_writes_and_was_handed(rog_run):
    """What a reader may OPEN is the sheet's own answer plus the mesh it was
    handed and the deck it read - nothing listed that the run does not carry."""
    settled, sheet = await rog_run()
    handed = [row["dest"] for row in settled["mesh_inputs"]]
    assert {*handed, "r2d_rog.slf", "full_listing.log", "telemac_metrics.json",
            *sheet.files} == {
        "r2d_rog.slf", "rog.slf", "rog.cli", "full_listing.log",
        "telemac_metrics.json", "rog_cn_map.dat", "rog_friction.tbl",
        "rog_zones.dat", "rog_rating.txt"}
