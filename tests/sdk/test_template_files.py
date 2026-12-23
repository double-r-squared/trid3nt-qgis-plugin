"""A template is one yaml document of values, outputs and search; every one expands and loads through the same rule set."""

from __future__ import annotations

import ast
import copy
import pathlib

import pytest
import yaml

from trid3nt import templates
from trid3nt.assist.expansion import expand
from trid3nt.entry_rows import FILE_TEMPLATES
from trid3nt.templates import _interface, document, source
from trid3nt_contracts.template_file import TemplateFile

_NAMES = ("mascaret_flood_wave", "modflow_pumping_drawdown", "modflow_streamflow_depletion",
          "swmm_design_storm_flooding", "telemac_rain_on_grid", "modflow_water_table", "telemac_dye_release", "telemac_sediment_plume",
          "telemac_micropollutant_release", "telemac_bed_scour", "telemac_eutrophication", "telemac_channel_dredging",
          "telemac_rain_on_soil", "telemac_do_sag", "telemac_oil_spill", "telemac_water_temperature", "telemac_ice_cover",
          "artemis_harbor_agitation", "tomawac_nearshore_waves", "tomawac_wave_driven_currents", "telemac3d_stratified_flow",
          "geoclaw_tsunami_inundation", "geoclaw_storm_surge", "modflow_plume", "openquake_scenario_shaking", "openquake_hazard_map")


def _raw(name: str = "telemac_dye_release") -> dict:
    return yaml.safe_load(FILE_TEMPLATES[name].read_text())


def test_the_migrated_templates_are_exactly_the_yaml_files():
    assert set(FILE_TEMPLATES) == set(_NAMES)
    for name, path in FILE_TEMPLATES.items():
        assert path.suffix == ".yaml" and path.stem == name
        assert [p.name for p in path.parent.glob(f"{name}*")] == [path.name]


@pytest.mark.parametrize("name", _NAMES)
def test_a_yaml_is_its_model_its_values_its_outputs_and_its_search(name):
    assert set(_raw(name)) <= {"model", "values", "outputs", "search"}
    assert set(_raw(name)) >= {"model", "values", "search"}


@pytest.mark.parametrize("name", _NAMES)
def test_every_yaml_expands_into_flat_statements_and_registers(name):
    from trid3nt.templates import get

    text = source(name).decode()
    tree = ast.parse(text)
    assert not any(isinstance(node, (ast.If, ast.For, ast.While, ast.FunctionDef)) for node in tree.body)
    assert "globals" not in text
    workflow = get(name).fn.workflow
    assert workflow.name == name and workflow.template.__file__ == str(FILE_TEMPLATES[name])


@pytest.mark.parametrize("name", _NAMES)
def test_the_expansion_is_the_one_rule_set_of_the_engines_declarations(name):
    doc = document(name)
    interface = _interface(doc.model)
    assert expand(doc, interface.vocabulary, [*(row.name for row in interface.rows), *interface.produced]).encode() == source(name)


@pytest.mark.parametrize("name", _NAMES)
def test_every_value_is_assigned_once_by_its_name_and_every_reference_resolves(name):
    doc = document(name)
    statements = [line.split(" = ")[0] for line in source(name).decode().splitlines() if line.startswith("m.")]
    assert [s for s in statements if s not in ("m.outputs", "m.captions", "m.sensitivity")] == [f"m.{n}" for n, value in doc.values.items()
                                                                                       if not (isinstance(value, dict) and "fetch" in value and n not in {r.name for r in _interface(doc.model).rows})]


def test_the_expansion_knows_no_template():
    root = pathlib.Path(FILE_TEMPLATES["telemac_rain_on_grid"]).parents[2]
    text = (root / "assist" / "expansion.py").read_text() + (root / "templates" / "__init__.py").read_text()
    assert not [name for name in _NAMES if name in text]


def test_a_name_the_engine_does_not_list_refuses():
    doc = document("telemac_rain_on_grid")
    with pytest.raises(ValueError, match="vocabulary"):
        expand(doc, {}, [row.name for row in _interface(doc.model).rows])


def test_a_reference_to_nothing_refuses_at_expansion():
    doc = TemplateFile.model_validate(_raw() | {"values": {"x": {"ref": "nothing_declares_this"}}, "outputs": {}})
    with pytest.raises(ValueError, match="names no value"):
        expand(doc, {}, ["release"])
    expand(TemplateFile.model_validate(_raw() | {"values": {"x": {"ref": "release"}}, "outputs": {}}), {}, ["release"])


def test_a_bare_string_that_spells_an_engine_input_refuses_at_expansion():
    doc = TemplateFile.model_validate(_raw() | {"values": {"x": {"find": {"at": "release"}}}, "outputs": {}})
    with pytest.raises(ValueError, match="mark it"):
        expand(doc, {}, ["release"])


def test_the_registered_workflow_equals_the_loaded_expansion_of_each_yaml():
    from trid3nt.templates import get
    from trid3nt.workspace.template import load

    for name in _NAMES:
        registered = get(name).fn.workflow
        again = load(source(name), FILE_TEMPLATES[name], name=name)
        assert [(r.name, repr(r.default)) for r in registered.inputs] == [(r.name, repr(r.default)) for r in again.inputs]
        assert repr(registered.template.STEERING.ASSERTED) == repr(again.template.STEERING.ASSERTED)


def test_a_marked_reference_expands_to_the_name_it_marks_and_a_text_stays_text():
    text = source("modflow_water_table").decode()
    assert "'geometry': 'streams'" in text and "'name': 'streams'" in text
    assert "Sources(window_s='spill_duration_s')" in source("telemac_dye_release").decode()


_BAD = {
    "an unknown top-level key": lambda d: d.update(inputs={"x": 1}),
    "a bare string naming another value": lambda d: d["values"].update(sources={"Sources": {"window_s": "spill_duration_s"}}),
    "a ref with a second key": lambda d: d["values"].update(x={"ref": "domain", "also": 1}),
    "a ref that is no name": lambda d: d["values"].update(x={"ref": "not a name"}),
    "a find with a second key": lambda d: d["values"].update(x={"find": {"a": 1}, "b": 2}),
    "a find that is no mapping": lambda d: d["values"].update(x={"find": "terrain"}),
    "a text that is no string": lambda d: d["values"].update(x={"text": 3}),
    "a call statement": lambda d: d["values"].update(x={"call": "Sources", "args": [1]}),
    "a keyword as a key": lambda d: d["values"].update(x={"if": 1}),
    "a reason inside a value": lambda d: d["values"].update(x={"a": 1, "reason": "why"}),
    "a reasoned value without its reason": lambda d: d["values"].update(x={"value": 1, "reason": ""}),
    "a reasoned value with a third key": lambda d: d["values"].update(x={"value": 1, "reason": "why", "also": 2}),
    "an empty value": lambda d: d["values"].update(x=None),
    "a value name that is no name": lambda d: d["values"].update({"two words": 1}),
    "the old categories": lambda d: d.update(keywords={"SOLVER": 1}),
    "a read that names two ways to publish": lambda d: d["outputs"]["reads"].append({"chart": {"series": ["T1"]}, "note": 1}),
    "a sensitivity entry of three": lambda d: d["outputs"].update(sensitivity=[["a", "b", "c"]]),
    "a bare name inside a read": lambda d: d["outputs"]["reads"].append({"chart": {"series": ["T1", {"at": "domain"}]}}),
}


@pytest.mark.parametrize("what", sorted(_BAD))
def test_a_document_that_is_not_values_is_refused(what):
    TemplateFile.model_validate(_raw())
    bad = copy.deepcopy(_raw())
    _BAD[what](bad)
    with pytest.raises(ValueError):
        TemplateFile.model_validate(bad)


def test_a_value_may_carry_a_reason_and_a_text_may_spell_a_value_name():
    base = _raw()
    base["values"].update(x={"value": {"find": {"of": "terrain"}}, "reason": "why"}, y={"text": "domain"}, z={"ref": "domain"})
    TemplateFile.model_validate(base)


def test_a_value_may_name_itself_in_its_own_text():
    base = _raw("modflow_water_table")
    assert base["values"]["waterbodies"]["find"]["of"] == "waterbodies"
    TemplateFile.model_validate(base)


def test_the_templates_tree_holds_yaml_and_no_code():
    root = pathlib.Path(FILE_TEMPLATES["telemac_rain_on_grid"]).parents[1]
    assert not [p for p in root.rglob("*") if p.is_file() and p.suffix not in (".yaml", ".md", ".pyc") and p.name != "__init__.py"]
    assert not [p for p in root.rglob("*.py") if p != root / "__init__.py"]
    assert not [p for p in root.rglob("*") if p.name in ("corpus.yaml", "routing.yaml")]


def test_the_private_inputs_of_the_templates_are_the_engines():
    import json

    path = pathlib.Path(FILE_TEMPLATES["telemac_dye_release"]).parents[2] / "engines/telemac/modules/module_input/telemac2d.json"
    section = json.loads(path.read_text())["inputs"]
    assert not {"telemac_bed_scour", "telemac_eutrophication", "telemac_channel_dredging"} & set(section)
    assert {"sediment_gradation", "seed", "do_standard_mgl", "seed_point", "design_depth_m"} <= set(section["telemac2d"])
    assert not [k for k in ("sediment_gradation", "seed", "do_standard_mgl", "design_depth_m", "dredge_end_s")
                if "default" in section["telemac2d"][k]]


def test_every_vocabulary_name_resolves_where_it_says():
    import importlib

    from trid3nt.engines.geoclaw.bare import VOCABULARY as geoclaw
    from trid3nt.engines.modflow.bare import VOCABULARY as modflow
    from trid3nt.engines.telemac.bare import VOCABULARY as telemac

    for vocabulary in (telemac, modflow, geoclaw):
        for name, module in vocabulary.items():
            assert hasattr(importlib.import_module(module), name), name


def test_chain_values_expand_and_validate_operations():
    base = _raw() | {"values": {
        "silt": {"find": {"data_class": {"text": "soil"}, "of": "silt"}, "fetch": {"source": "isric.soilgrids"}},
        "soil": {"find": {"data_class": {"text": "soil"}, "of": "sand"}, "fetch": {"source": "isric.soilgrids"},
                 "pipe": [{"green_ampt_parameters": {"silt": {"ref": "silt"}}}]},
    }, "outputs": {}}
    doc = TemplateFile.model_validate(base)
    text = expand(doc, {"green_ampt_parameters": "trid3nt.routines.green_ampt_parameters"}, ["soil"])
    assert "silt = find(data_class='soil', of='silt').fetch('isric.soilgrids')" in text
    assert "m.soil = find(data_class='soil', of='sand').fetch('isric.soilgrids').pipe(green_ampt_parameters, silt=silt)" in text
    with pytest.raises(ValueError, match="vocabulary"):
        expand(doc, {}, ["soil"])
    base["values"]["soil"]["pipe"][0]["green_ampt_parameters"]["silt"] = {"expr": "bad"}
    with pytest.raises(ValueError):
        TemplateFile.model_validate(base)


def test_soil_chains_survive_case_script_expansion(tmp_path):
    from trid3nt import case
    from trid3nt.assist.codegen import _render_source
    from trid3nt.workspace.model import Form

    model = case(tmp_path).model("telemac_rain_on_soil")
    text = _render_source(model, {}, Form({}, ready=False)).body.decode()
    tree = ast.parse(text)
    bindings = {node.targets[0].id for node in tree.body if isinstance(node, ast.Assign)
                and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name)}
    assert {"silt", "clay", "carbon"} <= bindings
    assert ".pipe(green_ampt_parameters, silt=silt, clay=clay, organic_carbon=carbon)" in text

@pytest.mark.parametrize("name", ["telemac_do_sag", "telemac_oil_spill", "telemac_water_temperature", "telemac_ice_cover"])
def test_river_templates_are_file_values(name):
    from trid3nt import templates

    doc = templates.document(name)
    assert doc.model == "telemac2d"
    assert templates.source(name)


def test_river_sources_and_result_files_keep_their_declarations():
    from trid3nt.templates import get
    from trid3nt.engines.telemac.modules.telemac2d import T2D

    sag = get("telemac_do_sag").fn.workflow.template
    oil = get("telemac_oil_spill").fn.workflow.template
    assert (sag.source.point, sag.source.continues) == ("outfall_coords", True)
    assert oil.source.point == "release"
    assert "ASCII_DROGUES_FILE" in T2D.RESULT_FILES

@pytest.mark.parametrize("name", ["artemis_harbor_agitation", "tomawac_nearshore_waves", "tomawac_wave_driven_currents", "telemac3d_stratified_flow"])
def test_wave_and_3d_templates_expand_from_engine_interfaces(name):
    from trid3nt import templates

    doc = templates.document(name)
    assert templates._interface(doc.model)
    assert templates.source(name)


def test_wave_declarations_keep_their_staged_names_and_vertical_sensitivity():
    from trid3nt.templates import get
    from trid3nt.engines.telemac.modules.telemac3d import T3D
    from trid3nt.engines.telemac.workflow import Measured

    names = {
        "artemis_harbor_agitation": "art_agitation.cas",
        "tomawac_nearshore_waves": "tom_nearshore.cas",
        "tomawac_wave_driven_currents": "t2d_wave_driven.cas",
    }
    for name, filename in names.items():
        workflow = get(name).fn.workflow
        assert workflow.template.STEERING_FILE == filename
    harbour = get("artemis_harbor_agitation").fn.workflow
    assert {m.name for m in harbour._declared(Measured)} == {"settled", "transect"}
    vertical = get("telemac3d_stratified_flow").fn.workflow
    assert vertical.sensitivity.lever == "NUMBER_OF_HORIZONTAL_LEVELS"
    assert vertical.template.STEERING.ASSERTED["ED_RESULT_FILE"] == "res2d_basin.slf"
    assert "ED_RESULT_FILE" in T3D.RESULT_FILES


@pytest.mark.parametrize("name", ["geoclaw_tsunami_inundation", "geoclaw_storm_surge"])
def test_geoclaw_templates_are_values_over_the_geoclaw_interface(name):
    from trid3nt.entries import CATALOGS
    from trid3nt.templates import get

    doc = templates.document(name)
    interface = templates._interface(doc.model)
    workflow = get(name).fn.workflow
    assert doc.model == "geoclaw" and interface.body.MODULE == "geoclaw"
    assert interface.produced == ("finite_fault", "sift_unit_sources", "storm_tracks")
    assert doc.values["mesh"] in ({"template": "nested_coast"}, {"template": "nested_domain"})
    assert (workflow.template.SEA_LEVEL_DATUM, workflow.template.REVIEW_TITLE) == ("MHW", doc.values["review_title"])
    assert workflow.input("seed").type.__name__ == "Point" and [c.__name__ for c in workflow.coercions][0] == "point:seed"
    assert CATALOGS["template"][name].fn.workflow is workflow


@pytest.mark.parametrize(("name", "key"), [
    ("channel", "66fc952d409b1d714bf081fe"),
    ("coast", "824f27b05e8b027ce09b5fbe"),
    ("nested_coast", "93998543b79c56060fb5ed8e"),
    ("nested_domain", "506db3aa1847fd1004309952"),
    ("triangles", "d4e8013c8e8692baef5345cd"),
])
def test_moved_mesh_recipe_keeps_its_content_key(name, key, monkeypatch):
    from trid3nt.mesh import step
    from trid3nt.mesh.recipe import recipe_plan_value

    # Pin the pre-move code digest so later mesher changes do not obscure recipe parity.
    monkeypatch.setattr(step, "_mesh_code", lambda: "fa0f959b0b22b875")
    assert step.mesh_key(recipe_plan_value(templates.mesh(name))) == key


def test_mesh_template_expands_and_can_be_assigned_in_a_case(tmp_path):
    from trid3nt import case
    from trid3nt.mesh.recipe import recipe_plan_value

    c = case(tmp_path)
    model = c.model("artemis_harbor_agitation")
    assert "m.mesh = (c.mesh('coast')" in templates.source("artemis_harbor_agitation").decode()
    model.mesh = c.mesh("coast")
    model._refresh_interface()
    assert recipe_plan_value(model._workflow.template.MESH) == recipe_plan_value(templates.mesh("coast"))


def test_artemis_gradation_is_stated_on_the_mesh_operation():
    workflow = templates.get("artemis_harbor_agitation").fn.workflow
    gradation = next(op for op in workflow.template.MESH.ops if op.fn == "enforce_mesh_gradation")
    assert gradation.kwargs["gradation"] == 0.2


def test_mesh_templates_keep_their_declared_operation_arguments():
    coast = {op.fn: op.kwargs for op in templates.mesh("coast").ops}
    channel = {op.fn: op.kwargs for op in templates.mesh("channel").ops}
    assert coast["fix_mesh"]["delete_unused"] is True
    assert coast["identify_ocean_boundary_sections"]["depth_threshold"] == "open_depth_threshold_m"
    assert channel["distance_sizing_from_line_function"]["rate"] == 0.2
    assert channel["enforce_mesh_gradation"]["gradation"] == 0.2
    assert channel["fix_mesh"]["delete_unused"] is True
    assert channel["set_bed"]["condition"] == "pit_fill"


@pytest.mark.parametrize("name", ["telemac_rain_on_grid", "telemac_rain_on_soil"])
def test_rainfall_mesh_states_the_channel_maximum_on_the_operation(name):
    workflow = templates.get(name).fn.workflow
    sizing = next(op for op in workflow.template.MESH.ops if op.fn == "distance_sizing_from_line_function")
    assert sizing.kwargs["max_edge_length"] == 300.0


@pytest.mark.parametrize(("name", "model_name"), [
    ("coast", "artemis_harbor_agitation"),
    ("channel", "telemac_rain_on_grid"),
])
def test_mesh_chain_written_and_replayed_keeps_recipe_key(tmp_path, name, model_name):
    from trid3nt import case
    from trid3nt.assist.expansion import mesh_expression
    from trid3nt.assist.source import Source
    from trid3nt.mesh.recipe import recipe_plan_value
    from trid3nt.mesh.step import mesh_key

    c = case(tmp_path)
    chain = c.mesh(name)
    path = tmp_path / "case.py"
    body = f"from trid3nt import case\nc = case({str(tmp_path)!r})\nm = c.model({model_name!r})\nm.mesh = {mesh_expression(name, chain.recipe)}\n"
    path.write_text(body)
    replay = Source(path, path.read_bytes(), path.read_bytes()).model()
    assert mesh_key(recipe_plan_value(replay.mesh.recipe)) == mesh_key(recipe_plan_value(templates.mesh(name)))


def test_mesh_pipe_updates_and_inserts_in_phase(tmp_path):
    from trid3nt import case
    from trid3nt.assist.expansion import mesh_expression
    from trid3nt.assist.source import Source

    c = case(tmp_path)
    base = c.mesh("coast")
    assert c.model("artemis_harbor_agitation").mesh.name == "coast"
    edited = base.pipe("distance_sizing_function", rate=0.15).pipe("feature_sizing_function", r=4)
    names = [op.fn for op in edited.recipe.ops]
    assert names.index("feature_sizing_function") < names.index("distance_sizing_function") < names.index("set_rim_size")
    assert names.count("feature_sizing_function") == 1
    assert edited.recipe.ops[names.index("feature_sizing_function")].kwargs["r"] == 4
    path = tmp_path / "case.py"
    body = f"from trid3nt import case\nc = case({str(tmp_path)!r})\nm = c.model('artemis_harbor_agitation')\nm.mesh = {mesh_expression('coast', base.recipe)}\nm.mesh = m.mesh.pipe('distance_sizing_function', rate=0.15)\nm.mesh = m.mesh.pipe('feature_sizing_function', r=4)\n"
    path.write_text(body)
    source = Source(path, path.read_bytes(), path.read_bytes())
    model = source.model()
    source.fold_mesh(model.mesh)
    assert source.body.decode().count("m.mesh =") == 1
    replay = source.model()
    assert replay.mesh.recipe.to_json() == edited.recipe.to_json()
    before = source.body
    source.fold_mesh(replay.mesh)
    assert source.body == before


def test_the_deep_bed_is_a_chain_cut_to_the_extent_row_and_the_levels_are_the_templates():
    text = templates.source("geoclaw_storm_surge").decode()
    assert "m.deep_bed = find(data_class='bathymetry', region=m.inputs.extent).fetch('noaa.ncei.etopo_2022', surface='relief')" in text
    assert "level1_cell_m" not in text and "m.num_cells" not in text
    workflow = templates.get("geoclaw_tsunami_inundation").fn.workflow
    assert workflow.input("num_cells").default is None
    assert workflow.template.STEERING.ASSERTED["SiftFault"]["slips"]["acsza57"] == 35.0
    assert workflow.template.RISE_SHAPE == "quadratic"
    link = workflow.input("deep_bed").default
    assert link.head.options["region"].name == "extent"


def test_a_find_region_names_an_input_of_the_engine():
    doc = TemplateFile.model_validate(_raw("geoclaw_storm_surge") | {"values": {
        "deep_bed": {"find": {"data_class": "bathymetry", "region": {"ref": "nothing"}}, "fetch": {"source": "noaa.ncei.etopo_2022"}}}})
    with pytest.raises(ValueError, match="find region"):
        expand(doc, {}, ["deep_bed", "extent"])
    doc = TemplateFile.model_validate(_raw("geoclaw_storm_surge") | {"values": {
        "deep_bed": {"find": {"data_class": "bathymetry", "region": "extent"}, "fetch": {"source": "noaa.ncei.etopo_2022"}}}})
    with pytest.raises(ValueError):
        expand(doc, {}, ["deep_bed", "extent"])


def test_a_chain_keeps_the_geometry_its_row_declares():
    from trid3nt.inputs.chain import Link
    from trid3nt.inputs.input import Input, find

    row = Input(name="deep_bed", geometry="raster")
    piped = find("bathymetry").fetch("noaa.ncei.etopo_2022").pipe(lambda value: value)
    assert isinstance(piped, Link) and piped.terminal(row).bind(row).geometry == "raster"


def test_modflow_plume_is_values_over_the_gwf_interface():
    workflow = templates.get("modflow_plume").fn.workflow
    names = {row.name for row in workflow.inputs}
    assert templates.document("modflow_plume").model == "mf6_gwf"
    assert {"source", "source_rate", "porosity", "snapshot", "solute", "until", "time_steps", "layers",
            "longitudinal_dispersivity", "transverse_dispersivity", "background_concentration"} <= names
    assert workflow.template.STEERING.ASSERTED["Transport"]["slots"]["MST_POROSITY"] == "porosity"
    assert workflow.input("source").geometry == "polygon"
    assert workflow.input("observe").data_class == "water quality sample"


def test_an_input_a_value_refs_is_on_the_wire_though_no_composite_names_it():
    from trid3nt.runtime.interface import _spelled
    from trid3nt.inputs.input import find

    assert "porosity" in _spelled({"slots": {"IC_STRT": ["porosity"]}, "b": 1})
    assert "snapshot" in _spelled(find("water quality sample", when="snapshot", measured="solute"))
    assert "solute" in _spelled(find("water quality sample", when="snapshot", measured="solute").fetch("x"))
    assert not _spelled(find(data_class="soil", of="soil"))


def test_bare_mesh_chain_replays_and_matches_coast_ops(tmp_path):
    from trid3nt import case
    from trid3nt.assist.expansion import mesh_expression
    from trid3nt.assist.source import Source
    from trid3nt.mesh.recipe import recipe_plan_value
    from trid3nt.mesh.step import mesh_key

    c = case(tmp_path)
    bare = c.mesh()
    assert bare.recipe.mesher == "om2d" and bare.recipe.ops == ()
    assert bare.recipe.extent is None and not bare.recipe.build
    coast = c.mesh("coast")
    for op in coast.recipe.ops:
        bare = bare.pipe(op.fn, **op.kwargs)
    model = c.model("artemis_harbor_agitation")
    model.mesh = bare
    assert mesh_key(recipe_plan_value(model.mesh.recipe)) == mesh_key(recipe_plan_value(coast.recipe))
    expression = mesh_expression(None, c.mesh().pipe("distance_sizing_function", rate=0.15).recipe)
    assert expression.startswith("(c.mesh()")
    path = tmp_path / "case.py"
    path.write_text(f"from trid3nt import case\nc = case({str(tmp_path)!r})\nm = c.model('artemis_harbor_agitation')\nm.mesh = {expression}\n")
    source = Source(path, path.read_bytes(), path.read_bytes())
    assert mesh_expression(None, source.model().mesh.recipe) == expression


def test_bare_mesh_plan_refuses_without_sizing(tmp_path):
    from trid3nt import case

    c = case(tmp_path)
    model = c.model("artemis_harbor_agitation")
    model.mesh = c.mesh().pipe("laplacian2")
    result = model.run(plan=True)
    assert result.code == "MESH_SIZING_REQUIRED"
    assert "sizing" in result.sentence
