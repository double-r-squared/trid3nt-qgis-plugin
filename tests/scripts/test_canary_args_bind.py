"""Every declared canary's args against the tool it names: nothing lands nowhere.

A generated template signature absorbs unknown keywords into ``**_extra_ignored``,
so a declaration that names a row the template no longer has is not an error - it
is a canary whose stated value silently became a fetch. The bind is checked here
because the DECLARATION is where that drift appears.
"""

from __future__ import annotations

from pathlib import Path

import pytest

DEV = Path(__file__).resolve().parents[2] / "dev"

if not DEV.is_dir():
    pytest.skip("dev/ is absent: the dev tools are not on the remote",
                allow_module_level=True)

from dev.testing import accepted_args  # noqa: E402
from dev.testing.canaries import CANARIES  # noqa: E402


def test_canary_beds_use_an_explicit_ordered_surface_merge():
    for name, run in CANARIES.items():
        for label, values in [('model', run.args), *((step.name, step.args) for step in run.before)]:
            assert not isinstance(values.get('bed'), (list, tuple)), (name, label)
    for name, expected in {
        'telemac_dye_release': ['$bed_navd88', '$terrain'],
    }.items():
        run = CANARIES[name]
        assert run.args['bed'] == '$merged_bed'
        merge = next(step for step in run.before if step.name == 'merged_bed')
        assert merge.tool == 'merge_surfaces'
        assert merge.args['layers'] == expected


def test_qgis_setup_canaries_use_the_case_lane():
    assert not any(step.tool == 'run_qgis_algorithm' for run in CANARIES.values() for step in run.before)


@pytest.mark.parametrize("name", sorted(CANARIES))
def test_every_arg_a_canary_states_is_one_its_tool_declares(name):
    declared = CANARIES[name]
    unread = sorted(set(declared.args) - accepted_args(declared.tool))
    assert not unread, (
        f"{name} states {unread}, which {declared.tool} does not declare: the "
        "values are swallowed and whatever row they were meant to fill fetches "
        "instead")


@pytest.mark.parametrize("name", sorted(n for n in CANARIES if CANARIES[n].before))
def test_every_arg_a_call_before_a_canary_states_is_one_its_tool_declares(name):
    for call in CANARIES[name].before:
        unread = sorted(set(call.args) - accepted_args(call.tool))
        assert not unread, (
            f"{name} calls {call.tool} as {call.name!r} with {unread}, which it "
            "does not declare: the values are swallowed")


def _named(args):
    """Every ``"$" + name`` placeholder anywhere in ``args``; ``name.part`` names the call ``name``."""
    from dev.testing.live_run import PLACEHOLDER
    from trid3nt.inputs.aquifer import _Measure

    if isinstance(args, _Measure):
        return _named(args.value)
    if isinstance(args, str):
        return {args[len(PLACEHOLDER):].split(".")[0]} if args.startswith(PLACEHOLDER) else set()
    if isinstance(args, dict):
        args = list(args.values())
    if isinstance(args, (list, tuple)):
        return set().union(*(_named(value) for value in args)) if args else set()
    return set()


@pytest.mark.parametrize("name", sorted(n for n in CANARIES if CANARIES[n].before))
def test_every_layer_a_call_before_makes_is_read_by_a_call_after_it(name):
    """A placeholder names only a call before it, and a call whose layer nothing
    after it reads is a layer the run does not stand on."""
    calls = list(CANARIES[name].before)
    for rank, call in enumerate(calls):
        assert _named(call.args) <= {c.name for c in calls[:rank]}, call.name
        after = [c.args for c in calls[rank + 1:]] + [CANARIES[name].args]
        assert call.name in _named(after), (
            f"{name}: nothing after {call.name!r} reads the layer it makes")


@pytest.mark.parametrize("name", sorted(CANARIES))
def test_migratable_canaries_enter_the_case_lane(monkeypatch, name):
    from dev.testing import canaries

    seen = []
    def run_case(name, **kwargs):
        seen.append(name)
        return 0
    def reject_dispatch(*args, **kwargs):
        raise AssertionError("a migrated template must not be dispatched as a tool")
    monkeypatch.setattr(canaries, "_case_canary", run_case)
    monkeypatch.setattr(canaries, "run", reject_dispatch)
    assert canaries.main([name]) == 0
    assert seen == [name]


def test_case_values_preserve_source_picks_and_engine_keywords():
    from dev.testing.case_lane import values_for_model

    assert values_for_model({"wave": None, "picks": {"wave": "noaa.ndbc.stdmet"},
                             "keywords": {"DURATION": 12}}) == {
        "wave": {"source": "noaa.ndbc.stdmet"}, "DURATION": 12}
    with pytest.raises(ValueError, match="restart_clean"):
        values_for_model({"restart_clean": True})


def test_dye_segment_canary_uses_the_case_lane_and_until_step(monkeypatch):
    from dev.testing import canaries

    declared = canaries.CANARIES['telemac_dye_release_check']
    assert declared.args['until_step'] == 100
    assert 'check_steps' not in declared.args
    monkeypatch.setattr(canaries, '_case_canary', lambda name, **kwargs: 0)
    monkeypatch.setattr(canaries, 'run', lambda *args, **kwargs: pytest.fail('template dispatch'))
    assert canaries.main(['telemac_dye_release_check']) == 0


def test_case_prerequisites_resolve_in_order(monkeypatch):
    from contextlib import nullcontext
    from types import SimpleNamespace
    from dev.testing.case_lane import run_before
    from trid3nt import entries

    calls = []
    def lookup(name):
        def execute(**kwargs):
            calls.append((name, kwargs))
            return {"uri": f"{name}.gpkg"}
        return SimpleNamespace(fn=execute)
    monkeypatch.setattr(entries, "entry_named", lookup)
    case = SimpleNamespace(bound=nullcontext)
    steps = [{"name": "first", "tool": "source_example", "args": {"x": 1}},
             {"name": "second", "tool": "derive_example", "args": {"layer": "$first"}}]
    assert run_before(case, steps, {"bed": "$second.uri"}) == {"bed": "derive_example.gpkg"}
    assert calls == [("source_example", {"x": 1}),
                     ("derive_example", {"layer": {"uri": "source_example.gpkg"}})]


def test_case_prerequisite_merges_surfaces_before_model_binding(monkeypatch, tmp_path):
    import numpy as np
    import rasterio
    from rasterio.transform import from_origin
    from types import SimpleNamespace
    from dev.testing.case_lane import run_before
    from trid3nt import case, entries

    paths = []
    for name, value in [('survey', -4.0), ('terrain', -6.0)]:
        path = tmp_path / (name + '.tif')
        with rasterio.open(path, 'w', driver='GTiff', width=4, height=4, count=1, dtype='float32',
                           crs='EPSG:32610', transform=from_origin(500000, 5000040, 10, 10)) as dst:
            dst.write(np.full((4, 4), value, dtype='float32'), 1)
        paths.append(str(path))
    lookup = entries.entry_named
    monkeypatch.setattr(entries, 'entry_named', lambda name: (
        SimpleNamespace(fn=lambda: {'uri': paths[0 if name == 'survey_example' else 1], 'vertical_datum': 'NAVD88'})
        if name in {'survey_example', 'terrain_example'} else lookup(name)))
    steps = [{'name': 'survey', 'tool': 'survey_example', 'args': {}},
             {'name': 'terrain', 'tool': 'terrain_example', 'args': {}},
             {'name': 'merged_bed', 'tool': 'merge_surfaces',
              'args': {'layers': ['$survey', '$terrain']}}]
    c = case(tmp_path / 'case')
    values = run_before(c, steps, {'bed': '$merged_bed'})
    model = c.model('telemac_dye_release', **values)
    assert model.bed['vertical_datum'] == 'NAVD88'
    with rasterio.open(c.path(model.bed['uri'])) as raster:
        assert np.all(raster.read(1) == -4.0)


@pytest.mark.parametrize("name", sorted(n for n, run in CANARIES.items()
                                     if not run.before and "until_step" not in run.args))
def test_case_model_binds_declared_values_offline(tmp_path, name):
    from trid3nt import case
    from dev.testing.case_lane import values_for_model

    declared = CANARIES[name]
    model = case(tmp_path / name, strict=True).model(declared.tool, **values_for_model(declared.args))
    assert model._workflow.name == declared.tool


def test_input_context_does_not_count_as_a_completed_solve(tmp_path):
    from dev.testing.case_lane import completed_at_fill

    run_dir = tmp_path / "case" / "runs" / "sample"
    run_dir.mkdir(parents=True)
    (run_dir / "domain.geojson").write_text("{}")
    (run_dir / "log.jsonl").write_text("")
    assert not completed_at_fill(tmp_path / "case", "sample")
    (run_dir / "completion.json").write_text("{}")
    assert completed_at_fill(tmp_path / "case", "sample")


def test_aquifer_forms_preserve_prerequisite_placeholders():
    import json
    from dev.testing.case_lane import decode_values, encode_value
    from dev.testing.live_run import placed
    from trid3nt.inputs import DepthBelowSurface, Transmissivity

    values = {"conductivity": Transmissivity("$trans"), "water_table": DepthBelowSurface("$depth")}
    serialized = json.loads(json.dumps(values, default=encode_value))
    resolved = decode_values(placed(serialized, {"trans": 140.0, "depth": 2.0}))
    assert resolved == {"conductivity": Transmissivity(140.0), "water_table": DepthBelowSurface(2.0)}
