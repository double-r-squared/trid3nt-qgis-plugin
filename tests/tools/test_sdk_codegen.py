"""A generated case records the harness choices and checks its own deck."""

import ast
import os
import runpy
import subprocess
import sys
from pathlib import Path

import pytest

from trid3nt import case
from trid3nt.workspace.model import Form
from trid3nt.runtime.fill import SourceRequest

_ROOT = Path(__file__).resolve().parents[2]
_HELPER = _ROOT / "tests/sdk/test_fill_deck.py"
_SUPPORT = runpy.run_path(str(_HELPER))
_DYE = "telemac_dye_release"


def test_direct_edits_preserve_utf8_and_coalesce_a_shared_span(tmp_path):
    from trid3nt.assist.source import Source

    body = "étude = left(); second = right()  # user note\n".encode()
    source = Source(tmp_path / "case.py", None, body)
    first, second = (statement.value for statement in source.statements())
    source.replace([(first, "first()"), (second, "other()"), (first, "first()")])
    assert source.body == "étude = first(); second = other()  # user note\n".encode()


def test_conflicting_direct_edits_leave_the_source_untouched(tmp_path):
    from trid3nt.assist.source import Source
    from trid3nt.errors import DeclarationError

    body = b"value = outer(inner())\n"
    source = Source(tmp_path / "case.py", None, body)
    outer = source.statements()[0].value
    with pytest.raises(DeclarationError) as rejected:
        source.replace([(outer, "known()"), (outer.args[0], "different()")])
    assert rejected.value.error_code == "CASE_SCRIPT_EDIT_CONFLICT"
    assert source.body == body


def test_two_link_calls_on_one_line_have_distinct_source_spans(tmp_path):
    from trid3nt import find
    from trid3nt.assist.source import Source, _call_on

    path = tmp_path / "case.py"
    body = "étude = find('terrain').fetch('first'); second = find('terrain').fetch('other')\n".encode()
    namespace = {"find": find}
    exec(compile(body, str(path), "exec"), namespace)
    source = Source(path, None, body)
    assert _call_on(source, namespace["étude"].site, "fetch").args[0].value == "first"
    assert _call_on(source, namespace["second"].site, "fetch").args[0].value == "other"


def test_generated_dye_case_runs_without_harness_and_keeps_its_deck(monkeypatch, tmp_path):
    _SUPPORT["_stubbed"](monkeypatch)
    bootstrap = tmp_path / "support"
    bootstrap.mkdir()
    (bootstrap / "sitecustomize.py").write_text(
        "import runpy, sys, pytest\n"
        "sys.modules['trid3nt_harness'] = None\n"
        "sys.modules['trid3nt_server'] = None\n"
        f"runpy.run_path({str(_HELPER)!r})['_stubbed'](pytest.MonkeyPatch())\n"
    )
    env_path = os.pathsep.join([str(bootstrap), str(_ROOT)])
    monkeypatch.setenv("PYTHONPATH", env_path)
    root = tmp_path / "case"
    c = case(root, strict=True)
    values = _SUPPORT["_ZERO_FETCH"]
    m = c.model('telemac_dye_release', **values)
    plan = m.run(plan=True)
    assert plan.form.checked and plan.code is None and plan.run_id is None
    script = root / "case.py"
    body = script.read_text()
    tree = ast.parse(body)
    assert "# %%" in body and "strict=True" in body and 'if __name__ == "__main__":' in body
    assert ".steps" not in body and "merge_surfaces" not in body
    assert ast.unparse(tree.body[-1].body[0]) == "result = m.run()"
    ran = subprocess.run([sys.executable, str(script)], cwd=tmp_path,
                         capture_output=True, text=True, check=False)
    assert ran.returncode == 0, ran.stderr
    assert not (tmp_path / "trid3nt.lock").exists()
    assert not (tmp_path / ".trid3nt.lock.hold").exists()
    imports = [ast.unparse(n) for n in ast.walk(tree) if isinstance(n, (ast.Import, ast.ImportFrom))]
    assert imports[:2] == ["from pathlib import Path", "import trid3nt"]
    assert not [line for line in imports if "trid3nt_harness" in line or "trid3nt_server" in line]
    assert case(root).lock.data["models"][_DYE]["deck"]["sha256"] == plan.form.deck.sha256


@pytest.mark.parametrize('kind', ['to_datum', 'merge_surfaces'])
@pytest.mark.parametrize('form', ['uri', 'layer'])
def test_case_plan_reads_an_earlier_routine_output(monkeypatch, tmp_path, kind, form):
    """SYNTHETIC rasters exercise case-owned routine products across a plan."""
    import numpy as np
    import rasterio
    from rasterio.transform import from_bounds
    from trid3nt.routines.to_datum import to_datum
    from trid3nt.routines.merge_surfaces import merge_surfaces

    _SUPPORT['_stubbed'](monkeypatch)
    bootstrap = tmp_path / 'support'
    bootstrap.mkdir()
    (bootstrap / 'sitecustomize.py').write_text(
        "import runpy, sys, pytest\n"
        "sys.modules['trid3nt_harness'] = None\n"
        "sys.modules['trid3nt_server'] = None\n"
        f"runpy.run_path({str(_HELPER)!r})['_stubbed'](pytest.MonkeyPatch())\n")
    monkeypatch.setenv('PYTHONPATH', os.pathsep.join([str(bootstrap), str(_ROOT)]))
    raster = tmp_path / 'source.tif'
    with rasterio.open(raster, 'w', driver='GTiff', width=16, height=16, count=1,
                       dtype='float32', crs='EPSG:4326',
                       transform=from_bounds(-122.68, 45.51, -122.66, 45.53, 16, 16)) as dst:
        dst.write(np.full((16, 16), -4, dtype='float32'), 1)
    layer = {'uri': str(raster), 'name': 'synthetic', 'units': 'm',
             'quantity': 'elevation', 'vertical_datum': 'NAVD88'}
    c = case(tmp_path / 'case', strict=True)
    with c.bound():
        output = (to_datum(layer, 'NAVD88') if kind == 'to_datum'
                  else merge_surfaces(layer, other=layer))
    stated = output.uri if form == 'uri' else output.model_dump(mode='json')
    values = {**_SUPPORT['_ZERO_FETCH'], 'bed': stated}
    planned = c.model('telemac_dye_release', **values).run(plan=True)
    assert planned.form.ready and planned.form.checked, planned.form.refusal
    from trid3nt.assist import codegen
    from trid3nt.assist.source import Source

    path = c.root / 'case.py'
    digest, refusal = codegen._check(Source(path, path.read_bytes(), path.read_bytes()))
    assert refusal is None, refusal
    assert digest == planned.form.deck.sha256


@pytest.mark.parametrize(("values", "code"), [
    ({"spill_duration_s": -1}, "GATE_INPUT_REQUIRED"),
    ({"bed": {"source": "fetch_unregistered"}}, "DATA_NEED_UNMATCHED"),
    ({"bed": {"source": "usgs.three_dep.one_3_arcsec", "bbox": [0]}}, "DEM_INPUT_INVALID"),
])
def test_invalid_lines_refuse_without_a_script(tmp_path, values, code):
    from trid3nt.assist.codegen import check_lines

    result = check_lines(_DYE, values, Form({}, ready=True), case_dir=tmp_path)
    assert result.refusal[0] == code and not result.checked
    assert not result.text and not (tmp_path / "case.py").exists()


def test_fetched_input_renders_its_named_request_and_rank(tmp_path):
    import trid3nt.assist.codegen as codegen
    from trid3nt.workspace.model import Staged

    options = {"bbox": [-93.6729, 41.6625, -93.6369, 41.6895]}
    form = Form({}, ready=True, deck=Staged("RUN", {}, "from-harness"), checked=True,
                choices={"bed": (SourceRequest("usgs.three_dep.one_3_arcsec", 2, 3, options),)})
    script = codegen.check_lines("modflow_water_table", {}, form, case_dir=tmp_path)
    assert script.check_code == "CODEGEN_LINE_CHECKED"
    assert f"m.bed = {{'source': 'usgs.three_dep.one_3_arcsec', 'bbox': {options['bbox']!r}}}  # ranked 2 of 3" in script.text


@pytest.mark.parametrize("replay_digest", ["from-harness", "different"])
def test_run_checks_the_same_assignment_recipe_as_the_review_draft(monkeypatch, tmp_path, replay_digest):
    from trid3nt.assist import codegen
    from trid3nt.runtime.fill import Fill, production
    from trid3nt.workspace.model import Model, Staged

    template = "modflow_water_table"
    values = {"mesh_resolution_m": 100.0}
    model = case(tmp_path, strict=True).model('modflow_water_table', **values)

    async def filled(self, warning):
        state = Fill(self._workflow, model=self._named())
        production(state).choices["bed"] = [SourceRequest(
            "usgs.three_dep.one_3_arcsec", 2, 3, {"bbox": [-93.6729, 41.6625, -93.6369, 41.6895]})]
        return state, Staged("RUN", {}, "from-harness"), None

    monkeypatch.setattr(Model, "_filling", filled)
    monkeypatch.setattr(codegen, "_check", lambda source: (replay_digest, None))
    result = model.run(plan=True)
    target = tmp_path / "case.py"
    if replay_digest != "from-harness":
        assert result.code == "CODEGEN_DECK_MISMATCH"
        assert not result.form.checked and not target.exists()
        return
    form = result.form
    body = target.read_bytes()
    saved = runpy.run_path(str(target))["m"]
    assert saved.NAM_NEWTONOPTIONS == "NEWTON"

    draft = codegen.check_lines(template, values, form, case_dir=tmp_path)
    assert draft.model_version == saved.version
    assert form.checked and target.read_bytes() == body
    assert b"# ranked 2 of 3" in body

    changed = body.replace(b"m.mesh_resolution_m = 100.0", b"m.mesh_resolution_m = 200.0")
    assert changed != body
    target.write_bytes(changed)
    refused = case(tmp_path).model('telemac_dye_release').run()
    assert refused.code == "CASE_MODEL_CONFLICT"
    assert target.read_bytes() == changed


def test_modflow_case_replays_layered_composite_statements(monkeypatch, tmp_path):
    """Synthetic offline sources exercise the Des Moines recipe's real sheet."""
    import json

    from trid3nt.assist import codegen
    from trid3nt.engines.modflow.workflow import ModflowWorkflow
    from trid3nt.runtime import fill
    from trid3nt.runtime.sheet import fill as fill_sheet
    from trid3nt.runtime.workflow import Deck
    from trid3nt.store import objects
    from trid3nt_contracts import new_ulid

    values = {
        "domain": [[-93.6729, 41.6625], [-93.6369, 41.6625],
                   [-93.6369, 41.6895], [-93.6729, 41.6895]],
        "drain_conductance": 100.0, "lake_bottom": 30.48, "lake_leakance": 0.1,
        "river_bottom": {"depth": 1.0}, "river_leakance": 0.1,
        "event_time": "2022-05-02T19:00:00Z", "mesh_resolution_m": 100.0,
    }
    sources = {
        "bed": ("usgs.three_dep.one_3_arcsec", {"uri": "synthetic/bed.tif", "units": "m"}),
        "thickness": ("usgs.des_moines_mf6.thickness", 10.0),
        "conductivity": ("usgs.des_moines_mf6.k", {"layers": [{"model_layer": 1}],
                                                  "surfaces": [{"model_layer": 0}, {"model_layer": 1}]}),
        "water_table": ("usgs.des_moines_mf6.water_table", 10.0),
        "recharge": ("usgs.conus_groundwater_recharge", 0.1),
        "streams": ("usgs.nhdplus_hr.nhdflowline.features", {"uri": "synthetic/streams.fgb"}),
        "waterbodies": ("usgs.nhdplus_hr.nhdwaterbody.features", {"uri": "synthetic/lakes.fgb"}),
        "river_areas": ("usgs.nhdplus_hr.nhdarea.features", {"uri": "synthetic/rivers.fgb"}),
        "observe": ("usgs.waterdata.field_measurements", {"at": [-93.65, 41.67]}),
    }
    produce = fill._produce

    async def produced(env, decl):
        if decl.name not in sources:
            return await produce(env, decl)
        source, value = sources[decl.name]
        env.choices[decl.name] = [SourceRequest(source, 1, 1, {})]
        return value

    async def prepare(self, state):
        sheet = fill_sheet(self.steering, produced=state.env.run, **state.keywords)
        layered = {name: sheet.filled[name].value["layer"]
                   for name in ("RCH_STRESS_PERIOD_DATA", "DRN_STRESS_PERIOD_DATA", "RIV_STRESS_PERIOD_DATA")}
        run_id = new_ulid()
        key = f"modflow/{run_id}/stress.json"
        objects.client().put_object(Bucket="cache", Key=key, Body=json.dumps(layered).encode())
        return Deck(state, run_id=run_id, prefix="modflow",
                    staged={"inputs": [{"dest": "stress.json", "gs_uri": f"s3://cache/{key}"}]})

    def standalone(path):
        form = runpy.run_path(str(path))["m"].run(plan=True).form
        assert form.ready, form.refusal
        return form.deck.sha256, None

    monkeypatch.setattr(fill, "_produce", produced)
    monkeypatch.setattr(ModflowWorkflow, "prepare", prepare)
    monkeypatch.setattr(codegen, "_standalone", standalone)
    model = case(tmp_path, strict=True).model('modflow_water_table', **values)
    form = model.run(plan=True).form
    assert form.ready, form.refusal
    replay = runpy.run_path(str(tmp_path / "case.py"))["m"].run(plan=True)
    assert replay.form.checked and replay.form.deck.sha256 == form.deck.sha256


def test_modflow_observations_keep_the_layer_in_a_keyword_statement():
    from trid3nt.engines.modflow.modules import GWF
    from trid3nt.runtime.sheet import Keyword, fill

    statement = {"type": "head", "name": "well", "at": [-93.65, 41.67], "layer": 1}
    accepted = Keyword(GWF, "Observations").accept(statement)
    observations = fill(GWF, Observations=accepted).filled["OBS_CONTINUOUS"].value["observations"]
    assert observations == [{**statement, "package": None}]


def test_file_keyword_accepts_a_layer_reference():
    from trid3nt.engines.telemac.modules import T2D
    from trid3nt.runtime.sheet import Keyword

    assert Keyword(T2D, "GEOMETRY_FILE").accept({"layer": "mesh.slf"}) == "mesh.slf"


def test_ellipsis_refuses_with_its_exact_span_and_preserves_opaque_values(tmp_path, monkeypatch):
    monkeypatch.setattr("trid3nt.inputs.review._ASK", {})
    path = tmp_path / "case.py"
    text = (
        "from pathlib import Path\n"
        "from trid3nt import case\n"
        "c = case(Path(__file__).parent)\n"
        "m = c.model('telemac_dye_release')\n"
        "opaque = {'value': ...}\n"
        "m.spill_duration_s = ...  # required\n"
    )
    path.write_text(text)
    model = runpy.run_path(str(path))["m"]
    result = model.run()
    from trid3nt.workspace import Result

    assert type(result) is Result
    assert not result.form.ready and result.code == "CASE_VALUE_REQUIRED"
    assert result.run_id is None and result.value is None and result.record == {}
    assert "case.py:6:22: state spill_duration_s" in result.sentence
    assert "Blocks spill_duration_s" in result.sentence
    assert path.read_text() == text


def test_asker_seats_a_required_value_in_place(tmp_path, monkeypatch):
    from trid3nt.inputs.review import ReviewOutcome, register_gate

    _SUPPORT["_stubbed"](monkeypatch)
    path = tmp_path / "case.py"
    values = {**_SUPPORT["_ZERO_FETCH"]}
    del values["spill_duration_s"]
    text = (
        "from pathlib import Path\n"
        "from trid3nt import case\n"
        "c = case(Path(__file__).parent)\n"
        f"m = c.model('telemac_dye_release', **{values!r})\n"
        "opaque = [Ellipsis, ...]\n"
        "m.spill_duration_s = ...  # required\n"
    )
    path.write_text(text)

    async def answer(**gate):
        assert gate["param_sheet"].rows[0].name == "spill_duration_s"
        await gate["apply_revision"]({"spill_duration_s": 300})
        assert gate["blocked"]() is None
        return ReviewOutcome(proceed=True, entries=[], params={})

    async def draw(**gate):
        pytest.fail("A scalar does not ask the map.")

    monkeypatch.setattr("trid3nt.inputs.review._ASK", {})
    register_gate(review=answer, draw=draw)
    model = runpy.run_path(str(path))["m"]
    assert model.run(plan=True).form.ready
    assert path.read_text() == text.replace("= ...  #", "= 300  #")


def test_rain_case_replay_fills_the_clocked_slot_without_a_ranker(tmp_path):
    from trid3nt.assist.codegen import draft
    from trid3nt.inputs import Rain

    root = tmp_path / "rain"
    model = case(root, strict=True).model("telemac_rain_on_grid")
    source = draft(model, {"rain": Rain.every(900, [1, 2, 0])}, Form({}, ready=False))
    path = root / "case.py"
    path.write_bytes(source.body)
    probe = '''
import asyncio, runpy, sys
sys.modules["trid3nt_harness"] = None
sys.modules["trid3nt_server"] = None
from trid3nt.runtime import fill
m = runpy.run_path(sys.argv[1])["m"]
assert "rain" not in m._chains
rain = m._workflow.input("rain")
domain = m._workflow.input("domain")
env = fill._Env(data={"rain": rain, "domain": domain}, supplied={"rain": m._stated["rain"]})
value = asyncio.run(fill._produce(env, rain))
assert value.interval_s == 900 and value.series.values == (1, 2, 0)
'''
    result = subprocess.run([sys.executable, "-c", probe, str(path)], cwd=tmp_path,
                            env={**os.environ, "PYTHONPATH": str(_ROOT)}, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


def test_generated_input_blocks_follow_physical_group_order(tmp_path):
    from trid3nt.assist.codegen import _render

    model = case(tmp_path).model("telemac_rain_on_grid")
    text = _render("telemac_rain_on_grid", model,
                   {"rain": {"mm_per_day": 50}, "landcover": "cover.tif",
                    "rivers": "rivers.geojson", "bed": 3, "domain": [[0, 0], [1, 0], [1, 1]]},
                   Form({}, ready=False))
    block = text.split("# %% Inputs\n", 1)[1].split("# %% Run", 1)[0]
    assert block.index("m.domain") < block.index("m.bed") < block.index("m.rivers") < block.index("m.landcover") < block.index("m.rain")
    assert "\n\n" in block
    assert "m.bed       = " in block and "m.rivers    = " in block


def _rain_replay_stubs(monkeypatch):
    from trid3nt.engines.telemac import workflow as tw
    from trid3nt.engines.telemac.authoring import rating_curve

    _SUPPORT["_stubbed"](monkeypatch)

    async def sheet(*, write, **kwargs):
        rain = kwargs["produced"]["rain"]
        await write(f"RAIN {rain.interval_s} {list(rain.series.values)}")
        return {"name": "sheet"}

    async def rating(**kwargs):
        return {"at_boundary": 1, "of_boundaries": 1, "rows": [(0, 0), (1, 1)], "note": "offline"}

    monkeypatch.setattr(tw, "fill_sheet", sheet)
    monkeypatch.setattr(rating_curve, "settle_outlet_rating", rating)


def test_generated_rain_case_replays_its_deck_without_a_ranker(monkeypatch, tmp_path):
    from trid3nt.inputs import Rain

    _rain_replay_stubs(monkeypatch)
    bootstrap = tmp_path / "support"
    bootstrap.mkdir()
    (bootstrap / "sitecustomize.py").write_text(
        "import runpy, pytest\n"
        f"runpy.run_path({str(Path(__file__).resolve())!r})['_rain_replay_stubs'](pytest.MonkeyPatch())\n"
    )
    monkeypatch.setenv("PYTHONPATH", os.pathsep.join([str(bootstrap), str(_ROOT)]))
    root = tmp_path / "case"
    m = case(root, strict=True).model("telemac_rain_on_grid",
        pour_point=[-122.669784, 45.518485],
        domain=[[-122.6769, 45.5153], [-122.6615, 45.5153], [-122.6615, 45.5198], [-122.6769, 45.5198]],
        bed=4.0, rivers={"fixture": "rivers"}, landcover={"fixture": "landcover"},
        rain=Rain.every(900, [1, 2, 0]), mesh_resolution_m=40.0, event_time="none")
    planned = m.run(plan=True)
    assert planned.form.checked, planned.form.refusal
    body = (root / "case.py").read_text()
    assert "optional_find" not in body and "trid3nt.inputs.Rain(" in body
    from trid3nt.assist.codegen import _standalone
    digest, refusal = _standalone(root / "case.py")
    assert refusal is None and digest == planned.form.deck.sha256


def test_modflow_input_blocks_group_hydrography_aquifer_and_forcing(tmp_path):
    from trid3nt.assist.codegen import _render
    model = case(tmp_path).model("modflow_water_table")
    text = _render("modflow_water_table", model,
                   {"recharge": 1, "water_table": 2, "streams": "line.gpkg", "bed": 3,
                    "river_areas": "rivers.gpkg", "domain": [[0, 0], [1, 0], [1, 1]],
                    "thickness": 4}, Form({}, ready=False))
    block = text.split("# %% Inputs\n", 1)[1].split("# %% Run", 1)[0]
    assert block.index("m.domain") < block.index("m.bed") < block.index("m.streams")
    assert block.index("m.river_areas") < block.index("m.thickness")
    assert block.index("m.water_table") < block.index("m.recharge")


def test_modflow_generated_recipe_keeps_shared_periods_with_transport(tmp_path):
    from trid3nt.assist.codegen import _statements, draft
    from trid3nt.engines.modflow.workflow import _floor

    c = case(tmp_path, strict=True)
    model = c.model("modflow_water_table", Transport={"slots": {}},
                    **{"gwt: IC_STRT": 0.0})
    source = draft(c.model("modflow_water_table"), _statements(model), Form({}, ready=False))
    assert b"m['gwf: Periods']" in source.body
    replay = source.model("modflow_water_table")
    own, coupled = _floor(replay._workflow.steering, replay._wire()["keywords"])
    assert own["Periods"] == [[1.0, 1, 1.0]]
    assert own["Transport"] == {"slots": {}}
    assert coupled["gwt"]["IC_STRT"] == 0.0


def test_standalone_failure_exposes_verifier_stderr(monkeypatch, tmp_path):
    from types import SimpleNamespace
    from trid3nt.assist import codegen

    monkeypatch.setattr(codegen.subprocess, "run", lambda *a, **kw: SimpleNamespace(
        returncode=1, stdout="", stderr="SlotRefused: ambiguous Periods\n"))
    digest, refusal = codegen._standalone(tmp_path / "case.py")
    assert digest is None
    assert refusal == ("CODEGEN_CHECK_FAILED", "The script's standalone plan refused.\nSlotRefused: ambiguous Periods")


def test_carrier_keyword_qualified_and_bare_names_share_a_value(tmp_path):
    model = case(tmp_path).model("modflow_water_table")
    model._file_values["IMS_COMPLEXITY"] = "SIMPLE"
    assert model.gwf.IMS_COMPLEXITY == "SIMPLE"
    model._file_values.clear()
    model.IMS_COMPLEXITY = "SIMPLE"
    assert model.gwf.IMS_COMPLEXITY == "SIMPLE"
    model.gwf.IMS_COMPLEXITY = "COMPLEX"
    assert model.IMS_COMPLEXITY == "COMPLEX"
    assert "IMS_COMPLEXITY" not in model._wire()["keywords"]
    model.IMS_COMPLEXITY = None
    assert "gwf: IMS_COMPLEXITY" not in model._wire().get("keywords", {})


def test_coupled_modflow_generated_case_plans_again(monkeypatch, tmp_path):
    from trid3nt.assist import codegen
    from trid3nt.inputs.review import unattended
    from trid3nt.runtime.fill import ACCEPTED, Fill, Verdict
    from trid3nt.workspace.model import Model, Staged

    async def filled(self, warning):
        state = Fill(self._workflow)
        state.inputs.update({name: Verdict(ACCEPTED, value) for name, value in self._keywords.items()})
        with unattended():
            state.inputs.update(self._workflow.judged(state))
        return state, Staged("RUN", {}, "offline-deck"), None

    def standalone(path):
        replay = runpy.run_path(str(path))["m"].run(plan=True).form
        assert replay.checked, replay.refusal
        return replay.deck.sha256, None

    monkeypatch.setattr(Model, "_filling", filled)
    monkeypatch.setattr(codegen, "_standalone", standalone)
    model = case(tmp_path, strict=True).model("modflow_water_table", Transport={"slots": {}},
                                            **{"gwt: IC_STRT": 0.0})
    result = model.run(plan=True)
    assert result.form.checked, result.form.refusal
    replay = runpy.run_path(str(tmp_path / "case.py"))["m"].run(plan=True)
    assert replay.form.checked and replay.form.deck.sha256 == result.form.deck.sha256


def test_materialize_returns_standalone_error_details(monkeypatch, tmp_path):
    from trid3nt.assist import codegen
    from trid3nt.runtime.fill import Fill, production
    from trid3nt.workspace.model import Model, Staged

    async def filled(self, warning):
        state = Fill(self._workflow, model=self._named())
        production(state).choices["bed"] = [SourceRequest("usgs.three_dep.one_3_arcsec", 1, 1, {})]
        return state, Staged("RUN", {}, "offline-deck"), None

    monkeypatch.setattr(Model, "_filling", filled)
    monkeypatch.setattr(codegen, "_check", lambda source: (
        None, ("CODEGEN_CHECK_FAILED", "The script's standalone plan refused.\nSlotRefused: ambiguous Periods")))
    result = case(tmp_path, strict=True).model("modflow_water_table", mesh_resolution_m=100).run(plan=True)
    assert result.code == "CODEGEN_CHECK_FAILED"
    assert "SlotRefused: ambiguous Periods" in result.sentence


def test_script_check_snapshot_resolves_the_cases_finished_run(monkeypatch, tmp_path):
    """A stage over a finished run of the case reads that run's record, deck and mesh from the check's snapshot."""
    import json

    from trid3nt.assist import codegen
    from trid3nt.assist.source import Source
    from trid3nt.store import objects
    from trid3nt.store.journal import read_records
    from trid3nt.workspace.case import Case

    c = case(tmp_path)
    c.model(_DYE)
    run_id = "01M9JG8NEW3K42JAFTGCBN0SSB"
    (tmp_path / "runs").mkdir(exist_ok=True)
    (tmp_path / "runs" / "run_journal.jsonl").write_text(
        json.dumps({"run_id": run_id, "engine": "modflow", "stop": {"reason": "end"}}) + "\n")
    (tmp_path / "cache" / "modflow" / run_id).mkdir(parents=True)
    (tmp_path / "cache" / "modflow" / run_id / "manifest.json").write_text('{"inputs": []}')
    (tmp_path / "cache" / "mesh" / "key").mkdir(parents=True)
    (tmp_path / "cache" / "mesh" / "key" / "mesh.2dm").write_text("MESH2D\n")
    seen = {}

    def standalone(path):
        with Case(path.parent).bound():
            seen["records"] = [row["run_id"] for row in read_records()]
            seen["manifest"] = objects.client().get_object(
                Bucket=objects.cache_bucket(), Key=f"modflow/{run_id}/manifest.json")["Body"].read()
            seen["mesh"] = (path.parent / "cache" / "mesh" / "key" / "mesh.2dm").is_file()
        return "digest", None

    monkeypatch.setattr(codegen, "_standalone", standalone)
    path = c.root / "case.py"
    assert codegen._check(Source(path, b"", b"")) == ("digest", None)
    assert seen == {"records": [run_id], "manifest": b'{"inputs": []}', "mesh": True}
