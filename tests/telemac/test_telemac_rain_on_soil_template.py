"""Offline tests for the telemac_rain_on_soil template: Green-Ampt infiltration over the soil's texture.

No solver, no network. The deck is written by the real fill over a stood-in accepted mesh, with the soil's parameter
rasters and the land cover sampled at its nodes stood in by hand-picked values; every number asserted is worked by
hand from those values. The soil ingestion runs the real derive over recorded SoilGrids windows.
"""

from __future__ import annotations

import pathlib
from types import SimpleNamespace

import numpy as np
import pytest
from trid3nt.inputs import DesignStorm, Rain

from trid3nt.inputs.slots import SOIL, needs_of
from trid3nt.inputs.soil import soil
from trid3nt.runtime.module import SlotRefused
from trid3nt.engines.telemac.authoring.selafin_io import BOUNDARY_CONDITIONS_FILE, GEOMETRY_FILE
from seated import row_inputs

_FIXTURES = pathlib.Path(__file__).resolve().parents[1] / "fixtures" / "green_ampt"

#: Two triangles of 100 m2 each over four nodes: nodes 1 and 2 hold both, so each carries 66.67 m2 and nodes 0 and 3
#: 33.33 m2 - an area-weighted mean is (v0 + 2 v1 + 2 v2 + v3) / 6.
_NODES = (np.array([[0.0, 0.0], [20.0, 0.0], [0.0, 10.0], [20.0, 10.0]]),
          np.array([[0, 1, 2], [1, 3, 2]]),
          np.array([1.0, 0.8, 1.2, 1.0]),
          np.array([[-83.4, 35.0], [-83.39, 35.0], [-83.4, 35.01], [-83.39, 35.01]]))
#: What each raster holds under the four nodes: Table 2 rows for loam, sandy loam, silt loam and clay (K cm/h,
#: suction cm, effective porosity), and the land cover forest, urban, water and grassland.
_UNDER = {
    "s3://soil/k.tif": [0.34, 1.09, 0.65, 0.03],
    "s3://soil/suction.tif": [8.89, 11.01, 16.68, 31.63],
    "s3://soil/porosity.tif": [0.463, 0.453, 0.501, 0.475],
    "s3://soil/effective.tif": [0.434, 0.412, 0.486, 0.385],
    "s3://cache/lc.tif": [42.0, 24.0, 11.0, 71.0],
}
_SOIL_LAYERS = {
    "green_ampt_hydraulic_conductivity": {"uri": "s3://soil/k.tif"},
    "green_ampt_wetting_front_suction": {"uri": "s3://soil/suction.tif"},
    "green_ampt_porosity": {"uri": "s3://soil/porosity.tif"},
    "green_ampt_effective_porosity": {"uri": "s3://soil/effective.tif"}}
_SOIL = soil(_SOIL_LAYERS)
_OUTLET = {"at_boundary": 1, "of_boundaries": 1, "rows": [[0.0, 0.8], [2.5, 1.1], [5.0, 1.4]],
           "note": "derived Z(Q) at liquid boundary 1"}


def _mesh():
    return {"artifact": SimpleNamespace(utm_epsg=32617, bbox=(-83.47, 35.02, -83.36, 35.10), name="coweeta creek",
                                        probes={"area_km2": 2.5, "edge_length_m": {"min": 40.0, "max": 300.0}}),
            "mesh_id": "M1",
            "engine_files": {GEOMETRY_FILE: "s3://cache/mesh/M1/mesh.slf",
                             BOUNDARY_CONDITIONS_FILE: "s3://cache/mesh/M1/mesh.cli"},
            "display_uri": "s3://cache/mesh/M1/mesh.2dm", "node_count": 4, "element_count": 2, "min_edge_m": 40.0,
            "provenance": {"bed_source": "3dep 100%", "sizing_source": "nhdplus_hr",
                           "domain_source": "fetch_watershed basin (1 part(s))"}}


@pytest.fixture()
def ros_run(monkeypatch, tmp_path):
    """The seated settle and the fill over it, with the accepted mesh's reads and every raster stood in for."""
    import trid3nt.mesh.shared.nodes as nodes_mod
    from trid3nt.engines.telemac.authoring import accepted_mesh as mesh_mod
    from trid3nt.engines.telemac.authoring import opening as asm_mod

    monkeypatch.setenv("TRID3NT_RUNS_DIR", str(tmp_path))
    monkeypatch.setattr(nodes_mod, "read_accepted_mesh_nodes", lambda _uri, utm_epsg=None: _NODES)
    monkeypatch.setattr(mesh_mod, "read_accepted_mesh_nodes", lambda _uri, utm_epsg=None: _NODES)
    under = dict(_UNDER)
    monkeypatch.setattr(nodes_mod, "sample_layer_at_nodes",
                        lambda layer, lonlat, interp=None, fill_holes=True: np.array(under[layer["uri"]], dtype=float))

    async def _fill(keywords=None, under_k=None, soil_value=_SOIL, **params):
        from trid3nt.engines.telemac.modules import fill
        from trid3nt.templates.telemac.rain_on_soil.rain_on_soil import STEERING

        if under_k is not None:
            under["s3://soil/k.tif"] = under_k
        mesh = _mesh()
        asked = {"rain": DesignStorm(600.0, 6.0), **params}
        settled = await asm_mod.open_water(
            mesh=mesh,
            files={"engine_files": dict(mesh["engine_files"]),
                   "topology": {"roles": {"rating_curve": [1, 3]}, "liquid_boundary_order": ["rating_curve"],
                                "liquid_boundary_prescribes": ["elevation"]}},
            duration_s=STEERING.ASSERTED["DURATION"], geometry=STEERING.ASSERTED["GEOMETRY_FILE"],
            boundary=STEERING.ASSERTED["BOUNDARY_CONDITIONS_FILE"], result=STEERING.ASSERTED["RESULTS_FILE"],
            mesh_resolution_m=40.0)
        return fill(STEERING, **(keywords or {}), settled=settled["keywords"],
                    produced={"settled": settled, "mesh": mesh, "outlet": _OUTLET,
                              "landcover": {"uri": "s3://cache/lc.tif", "units": "nlcd_class_code"}, "soil": soil_value, "rain": asked["rain"]},
                    params=asked)

    return _fill


def test_registered_with_the_soil_row_and_green_ampt_on_the_deck():
    from trid3nt.entries import CATALOGS
    TEMPLATE_ENTRIES = CATALOGS["template"]
    from trid3nt.templates.telemac.rain_on_soil.rain_on_soil import STEERING, telemac_rain_on_soil

    assert TEMPLATE_ENTRIES["telemac_rain_on_soil"].metadata.tier == "template"
    rows = {row.name: row for row in row_inputs(telemac_rain_on_soil.workflow)}
    assert rows["soil"].slot is SOIL and rows["soil"].data_class == "soil"
    assert STEERING.ASSERTED["RAINFALL_RUNOFF_MODEL"] == 3
    assert not {"SUCTION", "SATURATED_WATER_CONTENT", "INITIAL_WATER_CONTENT"} & set(STEERING.ASSERTED)


def _stated_template(monkeypatch):
    """The template's own source with its green_ampt statement stating the row, loaded as a module of its own."""
    import types

    import trid3nt.templates.telemac.rain_on_soil.rain_on_soil as template

    source = pathlib.Path(template.__file__).read_text().replace(
        "table=LANDCOVER_MANNING)", 'table=LANDCOVER_MANNING, unmapped=(0.045, "open-land"))')
    assert "unmapped=(0.045" in source
    monkeypatch.setattr("trid3nt.runtime.register_workflow", lambda *args, **kwargs: None)
    module = types.ModuleType("_stated_rain_on_soil")
    module.__file__ = template.__file__
    sys_modules = __import__("sys").modules
    sys_modules[module.__name__] = module
    try:
        exec(compile(source, template.__file__, "exec"), vars(module))  # noqa: S102 - the template's own text with one literal
    finally:
        del sys_modules[module.__name__]
    return module


def test_a_row_stated_on_the_green_ampt_surface_reaches_the_outlet_rating_the_same_way(monkeypatch):
    """One statement serves the deck and the outlet: the stated n rates a node on an unlisted class, and without the row it refuses."""
    from trid3nt.engines.telemac.authoring.rating_curve import _outlet_manning
    from trid3nt.engines.telemac.errors import TelemacError

    import trid3nt.mesh.shared.nodes as nodes_mod

    monkeypatch.setattr(nodes_mod, "sample_layer_at_nodes",
                        lambda layer, lonlat, interp="nearest", fill_holes=True: np.array([41.0, 73.0]))
    stated = _stated_template(monkeypatch)
    asked = stated._OUTLET.asked
    assert asked["unmapped"] == stated.STEERING.ASSERTED["green_ampt"]["unmapped"] == (0.045, "open-land")
    lonlat = np.array([[-83.4, 35.0], [-83.39, 35.0]])
    landcover = {"uri": "s3://cache/lc.tif", "units": "nlcd_class_code"}
    assert _outlet_manning(landcover, lonlat, asked["roughness"], asked["unmapped"]) == [0.36, 0.045]
    with pytest.raises(TelemacError) as refused:
        _outlet_manning(landcover, lonlat, asked["roughness"], None)
    assert refused.value.error_code == "TELEMAC_LANDCOVER_CLASS_UNSTATED"


def test_the_shipped_outlet_states_no_row_the_deck_does_not():
    from trid3nt.templates.telemac.rain_on_soil import rain_on_soil as template

    assert template._OUTLET.asked["unmapped"] is None
    assert template.STEERING.ASSERTED["green_ampt"]["unmapped"] is None
    assert template._OUTLET.asked["roughness"] is template.STEERING.ASSERTED["green_ampt"]["table"]


def test_the_soil_row_declares_the_four_texture_branches():
    from trid3nt.templates.telemac.rain_on_soil.rain_on_soil import INPUTS

    link = INPUTS.soil.default
    assert link.kind == "pipe" and link.action.__name__ == "green_ampt_parameters"
    assert link.parent.head.options["of"] == "sand"
    assert {name: branch.head.options["of"] for name, branch in link.args.items()} == {
        "silt": "silt", "clay": "clay", "organic_carbon": "organic_carbon"}
    assert not needs_of(SOIL, "")


@pytest.mark.asyncio
async def test_the_soil_graph_pins_each_fetch_and_replays_the_bundle(monkeypatch, tmp_path):
    from trid3nt import case
    from trid3nt_contracts.execution import LayerURI
    from trid3nt.inputs.bound_domain import Domain, bind_domain, reset_domain
    from trid3nt.runtime import fill
    from trid3nt.runtime.chains import Chains, bound
    from trid3nt.settings import bind_run, reset_run
    from trid3nt.templates.telemac.rain_on_soil.rain_on_soil import telemac_rain_on_soil
    from trid3nt.workspace.lock import Lock

    row = telemac_rain_on_soil.workflow.input("soil")
    seen = {}
    missing = set()

    async def fetch(_env, _row, source, request):
        assert source == "fetch_soilgrids"
        fraction = request["soil_property"]
        seen[fraction] = dict(request)
        if fraction in missing:
            return None
        # SYNTHETIC carbon on the measured texture grid tests the fourth branch's contract.
        return LayerURI(layer_id=fraction, name=fraction, layer_type="raster",
                        units="g/kg" if fraction == "soc" else "percent",
                        uri=str(_FIXTURES / f"gulf_{'sand' if fraction == 'soc' else fraction}.tif"))

    monkeypatch.setattr(fill, "_chain_fetch", fetch)
    token = bind_domain(Domain(bbox=(-97.3, 29.0, -97.2, 29.1)))
    settings = bind_run({"CHAIN_RETENTION": 2})
    try:
        project = case(tmp_path)
        lock = project.lock
        chains = Chains(lock, "storm", {row.name: row.default}, {}, tmp_path)
        with project.bound(), bound(chains):
            found = await fill._produce(fill._Env(data={row.name: row}), row)
        assert found.layer("green_ampt_hydraulic_conductivity").units == "cm/h"
        assert set(seen) == {"sand", "silt", "clay", "soc"}
        requests = [{k: v for k, v in request.items() if k != "soil_property"} for request in seen.values()]
        assert requests == [requests[0]] * 4
        assert requests[0]["depth"] == "0-5cm" and requests[0]["statistic"] == "mean"
        seen.clear()
        graph = chains.record()
        lock.data["chains"] = {"version": 1, "models": {"storm": graph}}
        with chains.values.publish(graph["links"], {}):
            lock.save()
        replay = Chains(Lock(tmp_path), "storm", {row.name: row.default}, {}, tmp_path)
        with project.bound(), bound(replay):
            restored = await fill._produce(fill._Env(data={row.name: row}), row)
        assert not seen
        assert restored == found
        missing.add("silt")
        chains = Chains(lock, "missing", {row.name: row.default}, {}, tmp_path)
        with project.bound(), bound(chains), pytest.raises(fill.StepFailedError) as refused:
            await fill._produce(fill._Env(data={row.name: row}), row)
        assert refused.value.error_code == "GREEN_AMPT_FRACTION_MISSING"
        assert "silt" in str(refused.value)
    finally:
        reset_run(settings)
        reset_domain(token)


@pytest.mark.asyncio
async def test_the_named_bundle_stages_the_same_deck_bytes_in_either_input_form(ros_run, tmp_path):
    from trid3nt.engines.telemac.authoring.serializer import serialize

    params = {"keywords": {"INITIAL_WATER_CONTENT": 0.15}, "rain": Rain.every(3600.0, [3.0, 12.5, 0.0])}
    mapped = await ros_run(**params)
    bundle = [{**layer, "quantity": name} for name, layer in _SOIL.layers.items()]
    linked = await ros_run(soil_value=soil(bundle), **params)
    before, after = tmp_path / "mapped", tmp_path / "linked"
    serialize(mapped, before)
    written = serialize(linked, after)
    for name in set(written["files"]) | linked.files.keys():
        assert (after / name).read_bytes() == (before / name).read_bytes(), name


def test_a_soil_need_reaches_soilgrids_alone_asking_the_property_in_its_own_word(monkeypatch):
    import trid3nt.runtime.match as match_mod

    rows = {name: row for name, row in match_mod.sources_with_coverage() if row.data_class == "soil"}
    need = match_mod.Need(slot="soil", data_class="soil", of="sand", lon=-83.4, lat=35.05)
    assert {name for name, row in rows.items() if not match_mod.excluded(need, row, name)} == {"fetch_soilgrids"}
    monkeypatch.setattr(match_mod, "picked_row", lambda _choice: rows["fetch_soilgrids"])
    choice = SimpleNamespace(picked="fetch_soilgrids")
    assert match_mod.ask_for(choice, {}, None, None, {"of": "organic_carbon"})["soil_property"] == "soc"
    assert match_mod.ask_for(choice, {}, None, None, {"of": "sand"})["soil_property"] == "sand"


@pytest.mark.asyncio
async def test_the_conductivity_is_written_per_node_in_mm_per_hour(ros_run):
    sheet = await ros_run(keywords={"INITIAL_WATER_CONTENT": 0.15})
    deck = dict(sheet.resolved())
    assert deck["RAINFALL-RUNOFF MODEL"] == 3
    assert deck["FORMATTED DATA FILE 2"] == "rog_ks_map.dat"
    rows = sheet.files["rog_ks_map.dat"].splitlines()
    assert rows[0].startswith("#X Y KS")
    # cm/h x 10 = mm/h, at the mesh's own metres
    assert [row.split() for row in rows[1:]] == [["0.000", "0.000", "3.4000"], ["20.000", "0.000", "10.9000"],
                                                 ["0.000", "10.000", "6.5000"], ["20.000", "10.000", "0.3000"]]
    zones = dict(line.split() for line in sheet.files["rog_zones.dat"].splitlines())
    laws = {line.split()[0]: line.split()[2] for line in sheet.files["rog_friction.tbl"].splitlines()
            if line[:1].isdigit()}
    assert [laws[zones[str(i)]] for i in range(1, 5)] == ["0.320", "0.040", "0.035", "0.368"]
    assert "rog_cn_map.dat" not in sheet.files and "ANTECEDENT MOISTURE CONDITIONS" not in deck


@pytest.mark.asyncio
async def test_suction_and_saturated_content_are_derived_area_weighted_off_the_soil(ros_run):
    sheet = await ros_run(keywords={"INITIAL_WATER_CONTENT": 0.15})
    deck = dict(sheet.resolved())
    # (8.89 + 2 x 11.01 + 2 x 16.68 + 31.63) / 6 = 15.98 cm = 0.1598 m; (0.434 + 2 x 0.412 + 2 x 0.486 + 0.385) / 6
    assert deck["SUCTION"] == pytest.approx((8.89 + 2 * 11.01 + 2 * 16.68 + 31.63) / 6 / 100, abs=1e-9)
    assert deck["SATURATED WATER CONTENT"] == pytest.approx((0.434 + 2 * 0.412 + 2 * 0.486 + 0.385) / 6, abs=1e-9)
    assert sheet.filled["SUCTION"].provenance.origin.value == "derived"
    assert str(sheet.filled["SATURATED_WATER_CONTENT"].provenance) == "derived: soil"
    assert deck["INITIAL WATER CONTENT"] == 0.15


@pytest.mark.asyncio
async def test_a_stated_suction_or_saturated_content_wins_over_the_soil(ros_run):
    sheet = await ros_run(keywords={"INITIAL_WATER_CONTENT": 0.15, "SUCTION": 0.25, "SATURATED_WATER_CONTENT": 0.45})
    deck = dict(sheet.resolved())
    assert (deck["SUCTION"], deck["SATURATED WATER CONTENT"]) == (0.25, 0.45)
    assert sheet.filled["SUCTION"].provenance.origin.value == "user"


@pytest.mark.asyncio
async def test_an_unstated_initial_water_content_refuses_naming_it(ros_run):
    with pytest.raises(SlotRefused) as refused:
        await ros_run()
    assert "INITIAL WATER CONTENT is unstated" in str(refused.value)


@pytest.mark.asyncio
async def test_an_initial_content_over_the_saturated_refuses(ros_run):
    with pytest.raises(SlotRefused) as refused:
        await ros_run(keywords={"INITIAL_WATER_CONTENT": 0.6})
    assert "no soil" in str(refused.value)


@pytest.mark.asyncio
async def test_a_node_the_soil_states_no_conductivity_under_refuses(ros_run):
    with pytest.raises(SlotRefused) as refused:
        await ros_run(keywords={"INITIAL_WATER_CONTENT": 0.15}, under_k=[0.34, float("nan"), 0.65, 0.03])
    assert "1 of 4 mesh nodes" in str(refused.value) and "-83.39000" in str(refused.value)


@pytest.mark.asyncio
async def test_a_measured_storm_compiles_the_green_ampt_routine_reading_the_blocks(ros_run):
    sheet = await ros_run(keywords={"INITIAL_WATER_CONTENT": 0.15}, rain=Rain.every(3600.0, [3.0, 12.5, 0.0]))
    deck = dict(sheet.resolved())
    assert deck["FORTRAN FILE"] == "user_fortran" and deck["FORMATTED DATA FILE 1"] == "rog_hyeto.txt"
    routine = sheet.files["user_fortran/runoff_greenampt.f"]
    assert "SUBROUTINE RUNOFF_GREENAMPT" in routine and "INTEGER, PARAMETER ::RAINDEF=3" in routine
    assert "user_fortran/runoff_scs_cn.f" not in sheet.files


def test_the_authored_routine_is_the_engine_s_with_the_block_branch_only():
    from trid3nt.engines.telemac.authoring.storm import block_routine

    name, text = block_routine(3)
    scs_name, scs = block_routine(1)
    assert (name, scs_name) == ("runoff_greenampt.f", "runoff_scs_cn.f")
    assert text.count("RAINDEF=") == 1 and "INTEGER, PARAMETER ::RAINDEF=3" in text
    assert "FCAPA(I)=1.D0+(HF+CC)*(THETAS-THETAI)/ACCINF%R(I)" in text
    assert "FCAPA(I)=FCAPA(I)*KS%R(I)/3600.D0/1000.D0" in text
    assert "INTEGER, PARAMETER ::RAINDEF=3" in scs


def test_the_soil_slot_validates_the_bundle_derived_over_recorded_soilgrids(tmp_path):
    from trid3nt_contracts.execution import LayerURI
    import importlib

    derive_mod = importlib.import_module("trid3nt.routines.green_ampt_parameters")

    def layer(fraction):
        return LayerURI(layer_id=f"gulf-{fraction}", name=fraction, layer_type="raster", units="percent",
                        uri=str(_FIXTURES / f"gulf_{fraction}.tif"))

    layers = derive_mod.derived(layer("sand"), layer("silt"), layer("clay"), _output_dir=str(tmp_path))
    found = soil(layers)
    assert set(found.layers) == {"green_ampt_hydraulic_conductivity", "green_ampt_wetting_front_suction",
                                 "green_ampt_porosity", "green_ampt_effective_porosity"}
    assert found.layer("green_ampt_hydraulic_conductivity").units == "cm/h"


@pytest.fixture()
def card(monkeypatch, ros_run):
    """The ask's gate: the cards it drew, answered by ``held['answer']``; the mode is ``held['mode']``."""
    import trid3nt.inputs.review as review_mod

    held = {"mode": "user_gated", "answer": {}, "cards": []}

    async def gate(*, tool_name, entries, params, present, **_kw):
        held["cards"].append(await present())
        return review_mod.ReviewOutcome(proceed=True, entries=[], params={**params, **held["answer"]}, mode="user_gated")

    monkeypatch.setattr(review_mod, "gate_input_review", gate)
    monkeypatch.setattr(review_mod, "resolve_input_gate_mode", lambda forced=None: held["mode"])
    return held


def _asked(keywords=None):
    from trid3nt.runtime.review import ask_unstated
    from trid3nt.templates.telemac.rain_on_soil.rain_on_soil import STEERING
    from trid3nt.engines.telemac.workflow import stated

    keywords = dict(keywords or {})
    return ask_unstated(steering=STEERING, produced={"soil": _SOIL, "mesh": _mesh()}, workflow="telemac_rain_on_soil",
                        stated=stated(steering=STEERING, keywords=keywords), keywords=keywords)


@pytest.mark.asyncio
async def test_the_card_offers_the_derived_pair_labelled_and_asks_the_initial_content_bare(card):
    card["answer"] = {"INITIAL_WATER_CONTENT": 0.27}
    taken = await _asked()
    rows = {row.name: row for row in card["cards"][0].param_sheet.rows}
    assert set(rows) == {"SUCTION", "SATURATED_WATER_CONTENT", "INITIAL_WATER_CONTENT"}
    assert rows["SUCTION"].value == pytest.approx((8.89 + 2 * 11.01 + 2 * 16.68 + 31.63) / 6 / 100, abs=1e-9)
    assert rows["SATURATED_WATER_CONTENT"].value == pytest.approx((0.434 + 2 * 0.412 + 2 * 0.486 + 0.385) / 6, abs=1e-9)
    assert rows["SUCTION"].source_badge == rows["SATURATED_WATER_CONTENT"].source_badge == "derived from soil"
    assert rows["INITIAL_WATER_CONTENT"].value is None and "derived" not in rows["INITIAL_WATER_CONTENT"].source_badge
    # the pair is left to the soil, so the deck's origin stays derived; only the answered value is stated
    assert taken == {"INITIAL_WATER_CONTENT": 0.27}


@pytest.mark.asyncio
async def test_an_answer_over_an_offer_is_stated_and_one_equal_to_it_is_not(card):
    offer = (8.89 + 2 * 11.01 + 2 * 16.68 + 31.63) / 6 / 100
    card["answer"] = {"INITIAL_WATER_CONTENT": 0.27, "SUCTION": 0.25, "SATURATED_WATER_CONTENT": 0.45}
    assert await _asked() == {"INITIAL_WATER_CONTENT": 0.27, "SUCTION": 0.25, "SATURATED_WATER_CONTENT": 0.45}
    card["answer"] = {"INITIAL_WATER_CONTENT": 0.27, "SUCTION": offer}
    assert await _asked() == {"INITIAL_WATER_CONTENT": 0.27}


@pytest.mark.asyncio
async def test_an_unanswered_initial_water_content_refuses_naming_it(card):
    with pytest.raises(SlotRefused) as refused:
        await _asked()
    assert "INITIAL WATER CONTENT is unstated" in str(refused.value)


@pytest.mark.asyncio
async def test_a_run_stating_all_three_is_asked_nothing(card):
    stated = {"INITIAL_WATER_CONTENT": 0.27, "SUCTION": 0.25, "SATURATED_WATER_CONTENT": 0.45}
    assert await _asked(stated) == stated and card["cards"] == []


@pytest.mark.asyncio
async def test_auto_takes_the_derived_pair_and_says_so_and_leaves_the_initial_content_to_refuse(card):
    from trid3nt.inputs.run_notes import bind_notes, drain_notes

    card["mode"] = "auto"
    token = bind_notes()
    assert await _asked() == {}
    notes = drain_notes(token)
    assert card["cards"] == []
    assert sum("derived from soil" in note for note in notes) == 2 and not any("INITIAL" in note for note in notes)


@pytest.mark.asyncio
async def test_horton_refuses_measured_rain(ros_run):
    with pytest.raises(Exception, match="rain.*RAINFALL_RUNOFF_MODEL"):
        await ros_run(keywords={"INITIAL_WATER_CONTENT": 0.15, "RAINFALL_RUNOFF_MODEL": 2},
                      rain=Rain.every(3600.0, [3.0, 12.5, 0.0]))


def test_the_unused_input_warning_names_identifiers_only_and_never_a_value():
    from trid3nt.errors import INPUT_NOT_USED, unused_input_warning

    text = unused_input_warning(slot="storm", option="RAINFALL_RUNOFF_MODEL")
    assert text.startswith(f"{INPUT_NOT_USED}: ") and "storm" in text and "RAINFALL_RUNOFF_MODEL" in text
    assert text.endswith(".") and "\n" not in text
