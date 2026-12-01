"""A generated case records the harness choices and checks its own deck."""

import ast
import os
import runpy
import subprocess
import sys
from pathlib import Path

import pytest

from trid3nt import case
from trid3nt.inputs.coverage import INTERPOLATE, Step
from trid3nt.workspace.model import Form, Staged
from trid3nt.runtime.fill import SourceRequest

_ROOT = Path(__file__).resolve().parents[2]
_HELPER = _ROOT / "tests/sdk/test_fill_deck.py"
_SUPPORT = runpy.run_path(str(_HELPER))
_DYE = "telemac_dye_release"
_READY = Form({}, True, deck=Staged("RUN", {}, "reviewed"), checked=True)


def _isolated(monkeypatch, tmp_path):
    """The child processes of this test stub their workflow as the parent's, so their decks are the same bytes."""
    bootstrap = tmp_path / "support"
    bootstrap.mkdir()
    (bootstrap / "sitecustomize.py").write_text(
        "import runpy, sys, pytest\n"
        "sys.modules['trid3nt_harness'] = None\n"
        "sys.modules['trid3nt_server'] = None\n"
        f"runpy.run_path({str(_HELPER)!r})['_stubbed'](pytest.MonkeyPatch())\n"
    )
    monkeypatch.setenv("PYTHONPATH", os.pathsep.join([str(bootstrap), str(_ROOT)]))


def test_generated_dye_case_runs_without_harness_and_keeps_its_deck(monkeypatch, tmp_path):
    from trid3nt.assist.codegen import generate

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
    m = c.telemac_dye_release(**values)
    m.steps = {"bed": [("accept", {"code": "BED_WET_HOLE"})]}
    form = m.fill()
    script = generate(_DYE, values, form, case_dir=root)
    assert script.checked and script.refusal is None
    assert script.path == root / "case.py" and script.path.read_text() == script.text
    tree = ast.parse(script.text)
    assert [ast.unparse(n) for n in ast.walk(tree) if isinstance(n, (ast.Import, ast.ImportFrom))] == ["import trid3nt"]
    assert "# %%" in script.text and "strict=True" in script.text and 'if __name__ == "__main__":' in script.text
    assert "accept" in script.text and "merge_surfaces" not in script.text
    ran = subprocess.run([sys.executable, script.path.name], cwd=root, capture_output=True, text=True, check=False)
    assert ran.returncode == 0, ran.stderr
    assert case(root).lock.data["models"][_DYE]["deck"]["sha256"] == form.deck.sha256


@pytest.mark.parametrize(("values", "code"), [
    ({"spill_duration_s": -1}, "GATE_INPUT_REQUIRED"),
    ({"bed": {"source": "fetch_unregistered"}}, "DATA_NEED_UNMATCHED"),
    ({"bed": {"source": "fetch_dem", "bbox": [0]}}, "DEM_INPUT_ERROR"),
])
def test_invalid_lines_refuse_without_a_script(tmp_path, values, code):
    from trid3nt.assist.codegen import generate

    result = generate(_DYE, values, Form({}, ready=True), case_dir=tmp_path)
    assert result.refusal[0] == code and not result.checked
    assert result.path is None and not (tmp_path / "case.py").exists()


def test_fetched_input_renders_its_named_request_and_rank(monkeypatch, tmp_path):
    import trid3nt.assist.codegen as codegen

    monkeypatch.setattr(codegen, "_check", lambda path: ("from-harness", None))
    options = {"bbox": [-93.6729, 41.6625, -93.6369, 41.6895]}
    form = Form({}, ready=True, deck=Staged("RUN", {}, "from-harness"), checked=True,
                choices={"bed": (SourceRequest("fetch_dem", 2, 3, options),)})
    script = codegen.generate("modflow_water_table", {}, form, case_dir=tmp_path)
    assert script.checked
    assert f"m.bed = {{'source': 'fetch_dem', 'bbox': {options['bbox']!r}}}  # ranked 2 of 3" in script.text


def test_the_stated_domain_is_the_first_input(monkeypatch, tmp_path):
    from trid3nt.assist.codegen import generate

    _SUPPORT["_stubbed"](monkeypatch)
    _isolated(monkeypatch, tmp_path)
    root = tmp_path / "case"
    values = dict(_SUPPORT["_ZERO_FETCH"])
    form = case(root, strict=True).telemac_dye_release(**values).fill()
    script = generate(_DYE, values, form, case_dir=root)
    assert script.checked and script.refusal is None
    start = script.text.splitlines().index("# %% Inputs")
    first = next(line for line in script.text.splitlines()[start + 1:] if line.strip())
    assert first.startswith("m.domain = ")
    assert script.text.index("m.domain = ") < script.text.index("m.release = ")


def test_a_point_seeded_domain_is_left_to_its_find_line(tmp_path):
    import trid3nt.assist.codegen as codegen

    draft = codegen.check_lines(_DYE, {"spill_duration_s": 300}, _READY, case_dir=tmp_path)
    assert draft.refusal is None
    assert "m.domain" not in draft.text


def test_a_domainless_native_case_gets_no_domain(tmp_path):
    import trid3nt.assist.codegen as codegen

    draft = codegen.check_lines("mf6_gwf", {}, _READY, case_dir=tmp_path)
    assert draft.refusal is None
    assert "m.domain" not in draft.text


def test_interpolation_is_expanded_from_the_form_and_pins_the_replay(monkeypatch, tmp_path, user_settings):
    from trid3nt.assist.codegen import generate
    from tests.sdk.test_coverage import _DYE as _SPOTTY_DYE, _spotty

    _SUPPORT["_stubbed"](monkeypatch)
    _isolated(monkeypatch, tmp_path)
    user_settings(FILL_ALGORITHM="linear", FILL_MAX_DISTANCE=50)
    root = tmp_path / "case"
    values = {**_SPOTTY_DYE, "bed": _spotty(tmp_path / "bed.tif")}
    form = case(root, strict=True).telemac_dye_release(**values).fill()
    assert form.ready and form.checked
    assert dict(form.interpolation["bed"]) == {"algorithm": "linear", "max_distance": 50}
    script = generate(_DYE, values, form, case_dir=root)
    assert script.checked and script.refusal is None
    compile(script.text, "case.py", "exec")
    assert "('merge_surfaces', {})," in script.text
    assert "'algorithm': 'linear',  # setting FILL_ALGORITHM" in script.text
    assert "'max_distance': 50,  # setting FILL_MAX_DISTANCE" in script.text
    # A setting changed after codegen: the script states the fill's values, so it re-stages the same deck.
    user_settings(FILL_ALGORITHM="inverse_distance", FILL_MAX_DISTANCE=2)
    done = subprocess.run([sys.executable, script.path.name], cwd=root, capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stderr
    assert case(root).lock.data["models"][_DYE]["deck"]["sha256"] == form.deck.sha256


def test_an_explicit_interpolation_value_wins_without_a_setting_comment(tmp_path):
    import trid3nt.assist.codegen as codegen

    explicit = {"bed": [("merge_surfaces", {}), ("interpolate_surface", {"algorithm": "linear", "max_distance": 7})]}
    form = Form({}, True, deck=Staged("RUN", {}, "reviewed"), checked=True,
                steps={"bed": (Step("merge_surfaces"), Step(INTERPOLATE, (("algorithm", "linear"),
                                                                         ("max_distance", 7))))},
                interpolation={"bed": {"algorithm": "inverse_distance", "max_distance": 100.0}})
    draft = codegen.check_lines(_DYE, {**explicit, "spill_duration_s": 300}, form, case_dir=tmp_path)
    assert draft.refusal is None
    assert "'algorithm': 'linear'," in draft.text and "'max_distance': 7," in draft.text
    assert "# setting" not in draft.text


def test_only_the_untaken_interpolation_argument_takes_the_read_setting(tmp_path):
    import trid3nt.assist.codegen as codegen

    form = Form({}, True, deck=Staged("RUN", {}, "reviewed"), checked=True,
                steps={"bed": (Step(INTERPOLATE, (("algorithm", "linear"),)),)},
                interpolation={"bed": {"algorithm": "inverse_distance", "max_distance": 42.0}})
    draft = codegen.check_lines(_DYE, {"steps": {"bed": [("interpolate_surface", {"algorithm": "linear"})]},
                                       "spill_duration_s": 300}, form, case_dir=tmp_path)
    assert draft.refusal is None
    assert "'algorithm': 'linear'," in draft.text and "# setting FILL_ALGORITHM" not in draft.text
    assert "'max_distance': 42.0,  # setting FILL_MAX_DISTANCE" in draft.text


def test_a_chosen_source_domain_is_rendered_first(monkeypatch, tmp_path):
    import trid3nt.assist.codegen as codegen

    monkeypatch.setattr(codegen, "_check", lambda path: ("from-harness", None))
    form = Form({}, ready=True, deck=Staged("RUN", {}, "from-harness"), checked=True,
                choices={"domain": (SourceRequest("fetch_watershed", 1, 2, {}),),
                         "bed": (SourceRequest("fetch_dem", 1, 2, {"bbox": [-93.7, 41.6, -93.6, 41.7]}),)})
    script = codegen.generate("modflow_water_table", {}, form, case_dir=tmp_path)
    assert script.checked
    assert script.text.index("m.domain = ") < script.text.index("m.bed = ")
