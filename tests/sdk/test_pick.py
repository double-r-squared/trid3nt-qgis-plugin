"""SYNTHETIC OFFLINE VERIFICATION of the pick editor: each kind's minimal case.py edit, a batch applied in order and
planned once, a bad decision changing nothing, handles held per case."""

import pytest

from trid3nt import case, find, pick, search
from trid3nt.assist.source import Source
from trid3nt.assist import retrieval
from trid3nt.errors import DeclarationError
from trid3nt.runtime import fill
from trid3nt.runtime.errors import StepFailedError
from trid3nt.runtime.workflow import Workflow
from trid3nt.sources._router.registration import get_spec

_BOX = [-82.43, 42.97, -82.38, 43.01]
_DEM = "usgs.three_dep.one_3_arcsec"


@pytest.fixture(autouse=True)
def lexical(monkeypatch):
    monkeypatch.setattr(retrieval, "_try_sentence_transformers_backend", lambda: None)
    retrieval._reset_index_for_tests()


@pytest.fixture
def fetched(monkeypatch):
    from trid3nt.engines.telemac.workflow import TelemacWorkflow

    monkeypatch.setattr(TelemacWorkflow, "prepare", Workflow.prepare)
    monkeypatch.setattr(fill, "_RANKED", {})
    calls = []

    async def fetch(_env, decl, source, request):
        calls.append((decl.name, source))
        return 4.0

    monkeypatch.setattr(fill, "_chain_fetch", fetch)
    rows = [(_DEM, row) for row in get_spec(_DEM).coverage]
    monkeypatch.setattr(fill, "sources_with_coverage", lambda: rows)
    return calls



_VALUES = dict(
    release=[-122.669784, 45.518485], spill_duration_s=300, event_time="2025-04-01T00:00:00Z",
    mesh_resolution_m=40, DURATION=1800, discharge=56.6, level=0,
    domain=[[-122.6769, 45.5153], [-122.6615, 45.5153], [-122.6615, 45.5198], [-122.6769, 45.5198]],
)
_HEAD = ("from pathlib import Path\nimport trid3nt\nc = trid3nt.case(Path(__file__).resolve().parent)\n")
_MAIN = "if __name__ == '__main__':\n    result = m.run()\n"


def _case(tmp_path, body="", model=True):
    root = tmp_path / "case"
    root.mkdir(parents=True, exist_ok=True)
    text = _HEAD + (f"m = c.model('telemac_dye_release', **{_VALUES!r})\n" if model else "") + body + _MAIN
    (root / "case.py").write_text(text)
    return case(root), root / "case.py"



def _lock(path):
    import json

    return json.loads((path.parent / "trid3nt.lock").read_text())


def _rows(out):
    return {row.name: row for row in out.result.form.checklist}


def test_a_source_pick_is_one_new_line_and_its_replay_is_byte_identical(fetched, tmp_path):
    c, path = _case(tmp_path)
    before = path.read_text()
    with c.bound():
        found = search("source", "terrain", context={"place": _BOX})
        out = pick({"search": found.handle, "k": 1, "on": "elev"})
    after = path.read_text()
    assert after.startswith("from trid3nt import find\n" + before.split("\n", 1)[0] + "\n")
    lines = after.splitlines()
    assert any(line.startswith(f"elev = find('terrain', place={_BOX}).fetch('{_DEM}')  # rank 1 of ") for line in lines)
    assert "m.bed = elev" in lines and lines.index("m.bed = elev") > lines.index("if __name__ == '__main__':") - 3
    assert [row.state for row in out.result.form.checklist if row.name == "bed"] == ["resolved"]
    assert fetched == [("bed", _DEM)]
    exec(compile(after, str(path), "exec"), {"__file__": str(path)})
    assert path.read_text() == after and len(fetched) == 1
    assert out.diff.startswith("--- case.py") and "+elev = find(" in out.diff


def _planned(path):
    from trid3nt.assist.source import Source
    from trid3nt.workspace.runner import blocking

    body = path.read_bytes()
    source = Source(path, body, body)

    async def plan():
        return await source.model()._run(plan=True, source=source)

    return blocking(plan)


@pytest.mark.parametrize("verb", ["pick", "fetch"])
def test_pick_and_the_action_verb_give_identical_lock_rows(fetched, tmp_path, verb):
    first, one = _case(tmp_path / "a")
    second, two = _case(tmp_path / "b", f"elev = find('terrain', place={_BOX}).{verb}(1)\n")
    two.write_text("from trid3nt import find\n" + two.read_text())
    with first.bound():
        pick({"search": search("source", "terrain", context={"place": _BOX}).handle, "k": 1, "on": "elev"})
    _planned(two)
    assert _lock(one)["chains"]["models"]["telemac_dye_release"] == _lock(two)["chains"]["models"]["telemac_dye_release"]
    assert ".fetch('usgs.three_dep.one_3_arcsec')" in two.read_text()


def _terrain():
    from trid3nt.assist.ports import Port

    return Port("raster", meaning=frozenset({"terrain"}))


def test_an_algorithm_pick_pipes_the_variable_and_the_plan_expands_the_entry_it_named(fetched, tmp_path):
    c, path = _case(tmp_path, f"from trid3nt import find\nelev = find('terrain').fetch({_DEM!r})\n")
    with c.bound():
        found = search("algorithms", "fill holes", context={"on": _terrain()})
        row = next(row for row in found if row["name"] == "interpolate_surface")
        pick({"search": found.handle, "k": row["k"], "on": "elev", "values": {"max_distance": 20}})
    text = path.read_text()
    assert "elev = elev.pipe(_trid3nt_interpolate_surface," in text and "max_distance=20)" in text
    assert f"# rank {row['k']} of " in text and "find('fill holes')" not in text
    _planned(path)
    settled = path.read_text()
    _planned(path)
    assert path.read_text() == settled


def test_a_value_a_pick_leaves_out_is_an_ellipsis_and_the_plan_lists_it(fetched, tmp_path):
    c, path = _case(tmp_path, f"from trid3nt import find\nelev = find('terrain').fetch({_DEM!r})\n")
    with c.bound():
        found = search("algorithms", "align rasters", context={"on": _terrain()})
        row = next(row for row in found if row["name"] == "native:alignrasters")
        keywords = search("keywords", "bottom friction", context={"module": "telemac2d"})
        out = pick([{"search": found.handle, "k": row["k"], "on": "elev"}, {"search": keywords.handle, "k": 1}])
    assert "LAYERS=...)" in path.read_text() and "m['LAW OF BOTTOM FRICTION'] = ...\n" in path.read_text()
    rows = _rows(out)
    assert rows["elev"].state == "needs value" and "state pipe.LAYERS" in rows["elev"].detail
    assert rows["LAW OF BOTTOM FRICTION"].state == "needs value" and rows["LAW OF BOTTOM FRICTION"].code == "CASE_VALUE_REQUIRED"
    assert "elev: needs value" in out.text


def test_a_template_pick_creates_the_case_and_expands_to_the_entry(fetched, tmp_path):
    c = case(tmp_path / "case")
    with c.bound():
        found = search("templates", "dye release in a river")
        out = pick({"search": found.handle, "k": 1})
    path = tmp_path / "case" / "case.py"
    text = path.read_text()
    assert "m = c.model('telemac_dye_release')  # rank 1 of " in text
    assert ".pick(" not in text and "m.release = ...\n" in text and text.count("if __name__") == 1
    assert {"release", "event_time"} <= {name for name, row in _rows(out).items() if row.state == "needs value"}
    assert path.read_text() == text
    _planned(path)
    assert path.read_text() == text


def test_a_template_pick_states_the_values_it_carries_and_leaves_the_rest_open(fetched, tmp_path):
    c = case(tmp_path / "case")
    with c.bound():
        found = search("templates", "dye release in a river")
        out = pick({"search": found.handle, "k": 1, "values": {"event_time": "2022-05-02T19:00:00Z"}})
    text = (tmp_path / "case" / "case.py").read_text()
    assert "m.event_time = '2022-05-02T19:00:00Z'" in text and "m.event_time = ..." not in text
    assert "m.release = ...\n" in text
    assert "release" in _rows(out) and _rows(out)["release"].state == "needs value"


def test_a_setting_rides_the_run_call_and_a_second_one_joins_it(fetched, tmp_path):
    c, path = _case(tmp_path)
    with c.bound():
        found = search("settings", "fill distance")
        pick({"search": found.handle, "name": "FILL_MAX_DISTANCE", "values": {"value": 30}})
        assert "result = m.run(settings={'FILL_MAX_DISTANCE': 30})" in path.read_text()
        pick({"search": found.handle, "name": "FILL_ALGORITHM", "values": {"value": "inverse_distance"}})
    assert "m.run(settings={'FILL_MAX_DISTANCE': 30, 'FILL_ALGORITHM': 'inverse_distance'})" in path.read_text()


def test_a_keyword_is_one_assignment_line(fetched, tmp_path):
    c, path = _case(tmp_path)
    before = path.read_text()
    with c.bound():
        found = search("keywords", "bottom friction", context={"module": "telemac2d"})
        out = pick({"search": found.handle, "name": "LAW OF BOTTOM FRICTION", "values": {"value": 2}})
    assert [line for line in path.read_text().splitlines() if line.strip() and line not in before.splitlines()] == [
        "m['LAW OF BOTTOM FRICTION'] = 2"]
    assert out.result.form["LAW_OF_BOTTOM_FRICTION"].value == 2


def test_a_batch_applies_in_order_and_plans_once(fetched, tmp_path, monkeypatch):
    from trid3nt.workspace.model import Model

    runs = []
    original = Model._run

    async def counted(self, **kwargs):
        runs.append(kwargs.get("plan"))
        return await original(self, **kwargs)

    monkeypatch.setattr(Model, "_run", counted)
    c, path = _case(tmp_path, model=False)
    with c.bound():
        sources = search("source", "terrain", context={"place": _BOX})
        keywords = search("keywords", "bottom friction", context={"module": "telemac2d"})
        templates = search("templates", "dye release in a river")
        out = pick([{"search": keywords.handle, "k": 1, "values": {"value": 2}},
                    {"search": sources.handle, "k": 1, "on": "m.bed"},
                    {"search": templates.handle, "k": 1}])
    assert runs == [True]
    lines = path.read_text().splitlines()
    order = [next(i for i, line in enumerate(lines) if line.startswith(head))
             for head in ("m = c.model('telemac_dye_release')  # rank 1 of ", "m['LAW OF BOTTOM FRICTION'] = 2",
                          "m.bed = find(")]
    assert order == sorted(order) and ".pick(" not in path.read_text()
    rows = _rows(out)
    assert rows["bed"].state == "blocked" and rows["release"].state == "needs value"
    assert "checklist:" in out.text and out.text == repr(out.result.form)


def test_a_bad_decision_refuses_the_whole_batch_and_changes_nothing(fetched, tmp_path):
    c, path = _case(tmp_path)
    before = path.read_bytes()
    lock = (path.parent / "trid3nt.lock").read_bytes() if (path.parent / "trid3nt.lock").exists() else None
    with c.bound():
        sources = search("source", "terrain", context={"place": _BOX})
        settings = search("settings", "fill distance")
        good = {"search": sources.handle, "k": 1, "on": "elev"}
        for bad, code, listed in [
                ({"search": "q9", "k": 1}, "PICK_SEARCH", "q1, q2"),
                ({"search": sources.handle, "k": 99, "on": "elev"}, "PICK_RANK", "1. usgs.three_dep"),
                ({"search": settings.handle, "name": "NOT_A_SETTING", "values": {"value": 1}}, "PICK_NAME", "1. FILL_MAX_DISTANCE"),
                ({"search": sources.handle, "k": 1}, "PICK_ON", "m.<slot>"),
                ({"search": settings.handle, "name": "FILL_MAX_DISTANCE"}, "PICK_VALUES", "value"),
                ({"search": sources.handle, "k": 1, "on": "elev", "code": "x = 1"}, "PICK_FIELD", "carries only")]:
            with pytest.raises(DeclarationError, match=listed) as error:
                pick([good, bad])
            assert error.value.error_code == code
    assert path.read_bytes() == before and fetched == []
    assert ((path.parent / "trid3nt.lock").read_bytes() if (path.parent / "trid3nt.lock").exists() else None) == lock


def test_a_person_only_setting_refuses_the_batch(fetched, tmp_path):
    c, path = _case(tmp_path)
    before = path.read_bytes()
    with c.bound():
        found = search("settings", "cases root directory")
        name = next(row["name"] for row in found if row["name"] == "CASES_ROOT")
        with pytest.raises(Exception, match="person's own setting"):
            pick({"search": found.handle, "name": name, "values": {"value": "/x"}})
    assert path.read_bytes() == before


def test_a_case_py_that_changed_under_the_edit_refuses(fetched, tmp_path, monkeypatch):
    from trid3nt.assist.source import Source

    c, path = _case(tmp_path)
    before = path.read_bytes()
    write = Source.write

    def raced(self, **kwargs):
        path.write_bytes(before + b"# a person edited\n")
        return write(self, **kwargs)

    monkeypatch.setattr(Source, "write", raced)
    with c.bound():
        found = search("source", "terrain", context={"place": _BOX})
        with pytest.raises(DeclarationError) as error:
            pick({"search": found.handle, "k": 1, "on": "elev"})
    assert error.value.error_code == "CASE_SCRIPT_CHANGED" and path.read_bytes() == before + b"# a person edited\n"


def test_a_failed_plan_leaves_case_py_as_picked_and_says_so(fetched, tmp_path):
    c, path = _case(tmp_path, "undefined_name\n")
    with c.bound():
        found = search("settings", "fill distance")
        out = pick({"search": found.handle, "k": 1, "values": {"value": 30}})
    assert out.result is None and out.text.startswith("plan failed NameError:") and "keeps the picks" in out.text
    assert "settings={'FILL_MAX_DISTANCE': 30}" in path.read_text()


def test_handles_belong_to_their_case_and_are_never_reused(fetched, tmp_path):
    first, _ = _case(tmp_path / "a")
    second, _ = _case(tmp_path / "b")
    assert search("settings", "fill distance").handle == ""
    with first.bound():
        one, two = search("settings", "fill distance"), search("templates", "dye release")
    with second.bound():
        three = search("settings", "fill distance")
        with pytest.raises(DeclarationError, match="No search 'q2'"):
            pick({"search": "q2", "k": 1, "values": {"value": 1}})
    assert (one.handle, two.handle, three.handle) == ("q1", "q2", "q1")
    with first.bound():
        assert search("settings", "fill distance").handle == "q3"
    with pytest.raises(DeclarationError) as error:
        pick({"search": "q1", "k": 1, "values": {"value": 1}})
    assert error.value.error_code == "PICK_UNBOUND"


def test_with_no_handle_the_last_search_of_its_kind_is_picked(fetched, tmp_path):
    c, path = _case(tmp_path)
    with c.bound():
        search("settings", "fill algorithm")
        search("settings", "fill distance")
        search("templates", "dye release")
        pick({"kind": "settings", "k": 1, "values": {"value": 30}})
    assert "FILL_MAX_DISTANCE" in path.read_text()


def test_a_source_pick_replaces_the_variable_it_names(fetched, tmp_path):
    c, path = _case(tmp_path, f"from trid3nt import find\nelev = find('terrain').fetch(2)\n")
    with c.bound():
        found = search("source", "terrain", context={"place": _BOX})
        pick({"search": found.handle, "k": 1, "on": "elev", "values": {}})
    text = path.read_text()
    assert text.count("elev = ") == 1 and text.count("from trid3nt import find") == 1
    assert f"elev = find('terrain', place={_BOX}).fetch({_DEM!r})" in text


def test_each_batch_logs_its_decisions_its_diff_and_the_text_it_returned(fetched, tmp_path, caplog):
    import logging

    c, path = _case(tmp_path)
    with caplog.at_level(logging.INFO, logger="trid3nt.assist.pick"), c.bound():
        found = search("settings", "fill distance")
        out = pick({"search": found.handle, "k": 1, "values": {"value": 30}, "provenance": {"value": "stated"}})
    logged = [record.getMessage() for record in caplog.records if record.name == "trid3nt.assist.pick"]
    assert len(logged) == 3
    assert '"provenance": {"value": "stated"}' in logged[0] and '"search": "q1"' in logged[0]
    assert logged[1].endswith(out.diff) and "+    result = m.run(settings={'FILL_MAX_DISTANCE': 30})" in logged[1]
    assert logged[2].endswith(out.text)
    with c.bound(), pytest.raises(DeclarationError, match="provenance"):
        pick({"search": search("settings", "fill distance").handle, "k": 1, "values": {"value": 30},
              "provenance": {"value": "guessed"}})


def test_a_pick_before_any_model_writes_the_case_and_says_no_plan_ran(fetched, tmp_path):
    c = case(tmp_path / "case")
    with c.bound():
        found = search("source", "terrain", context={"place": _BOX})
        out = pick({"search": found.handle, "k": 1, "on": "elev"})
    text = (tmp_path / "case" / "case.py").read_text()
    assert "from trid3nt import find" in text and f"elev = find('terrain', place={_BOX}).fetch('{_DEM}')  # rank 1 of " in text
    assert "m.run" not in text and out.result is None and "plan failed CASE_SCRIPT_MODEL_REQUIRED" in out.text


def test_a_pick_names_the_row_so_a_later_ranking_cannot_change_the_source(fetched, tmp_path, monkeypatch):
    from trid3nt.runtime import match

    other = next((name, row) for name, row in match.sources_with_coverage()
                 if row.data_class == "terrain" and name != _DEM)
    c, path = _case(tmp_path)
    with c.bound():
        found = search("source", "terrain", context={"place": _BOX})
        assert found[0]["name"] == _DEM
        monkeypatch.setattr(fill, "sources_with_coverage", lambda: [other, *[(_DEM, row) for row in get_spec(_DEM).coverage]])
        out = pick({"search": found.handle, "k": 1, "on": "elev"})
    assert f".fetch({_DEM!r})  # rank 1 of " in path.read_text() and "fetch(1)" not in path.read_text()
    assert fetched == [("bed", _DEM)] and out.result is not None


def test_an_algorithm_pick_names_the_entry_and_one_path_serves_rank_and_name(fetched, tmp_path):
    c, path = _case(tmp_path, f"from trid3nt import find\nelev = find('terrain').fetch({_DEM!r})\n")
    with c.bound():
        found = search("algorithms", "fill holes", context={"on": _terrain()})
        row = next(row for row in found if row["name"] == "interpolate_surface")
        pick({"search": found.handle, "k": row["k"], "on": "elev"})
    text = path.read_text()
    assert "interpolate_surface'" not in text and "elev = elev.pipe(_trid3nt_interpolate_surface" in text
    assert f"# rank {row['k']} of " in text
    from trid3nt.assist.selection import Candidate, at_site

    choice = at_site("b", ("case.py", 1))
    assert choice.choose([Candidate("a", ""), Candidate("b", "")]).name == "b"
    assert choice.position([Candidate("a", ""), Candidate("b", "")], Candidate("b", "")) == 2
    with pytest.raises(DeclarationError, match="1. a"):
        choice.choose([Candidate("a", "")])


def test_a_rank_typed_by_hand_is_rewritten_to_the_name_by_the_plan_and_replays_identically(fetched, tmp_path):
    _, path = _case(tmp_path, f"from trid3nt import find\nelev = find('terrain', place={_BOX}).fetch(1)\nm.bed = elev\n")
    _planned(path)
    settled = path.read_text()
    assert f".fetch({_DEM!r})  # rank 1 of " in settled and ".fetch(1)" not in settled
    _planned(path)
    assert path.read_text() == settled


def _unplanned(path, decision, *, search_args):
    """case.py as the pick wrote it, before the plan: the plan's run is withheld, so the file keeps the picks."""
    import trid3nt.workspace.runner as runner

    real = runner.blocking

    def withheld(_fn):
        raise RuntimeError("no plan")

    runner.blocking = withheld
    try:
        with search_args[0].bound():
            found = search(*search_args[1], context=search_args[2])
            pick({"search": found.handle, **decision(found)})
    finally:
        runner.blocking = real
    return path.read_text()


def _only_added(before, after):
    from difflib import ndiff

    return not [line for line in ndiff(before.splitlines(), after.splitlines()) if line.startswith("- ")]


def test_an_algorithm_pick_writes_what_the_plan_would_and_the_plan_leaves_the_line(fetched, tmp_path):
    c, path = _case(tmp_path, f"from trid3nt import find\nelev = find('terrain').fetch({_DEM!r})\n")
    written = _unplanned(path, lambda found: {"k": next(row["k"] for row in found if row["name"] == "interpolate_surface"),
                                             "on": "elev", "values": {"max_distance": 20}},
                         search_args=(c, ("algorithms", "fill holes"), {"on": _terrain()}))
    assert "from trid3nt.routines.interpolate_surface import interpolate_surface as _trid3nt_interpolate_surface" in written
    assert "elev = elev.pipe(_trid3nt_interpolate_surface,\n    algorithm=" in written and ".find(" not in written
    assert "  # from settings: FILL_ALGORITHM" in written and "max_distance=20)  # rank " in written
    _planned(path)
    assert _only_added(written, path.read_text())
    settled = path.read_text()
    _planned(path)
    assert path.read_text() == settled


def test_a_qgis_algorithm_pick_writes_its_open_arguments_as_the_plan_would(fetched, tmp_path):
    c, path = _case(tmp_path, f"from trid3nt import find\nelev = find('terrain').fetch({_DEM!r})\n")
    written = _unplanned(path, lambda found: {"k": next(row["k"] for row in found if row["name"] == "native:alignrasters"),
                                             "on": "elev"},
                         search_args=(c, ("algorithms", "align rasters"), {"on": _terrain()}))
    assert "elev = elev.pipe('native:alignrasters', LAYERS=...)  # rank " in written
    _planned(path)
    assert _only_added(written, path.read_text())


def test_a_template_pick_writes_what_the_plan_would_and_the_plan_leaves_the_lines(fetched, tmp_path):
    c = case(tmp_path / "case")
    path = tmp_path / "case" / "case.py"
    written = _unplanned(path, lambda found: {"k": 1}, search_args=(c, ("templates", "dye release in a river"), {}))
    assert "m = c.model('telemac_dye_release')  # rank 1 of " in written and "m.release = ...\n" in written
    _planned(path)
    assert path.read_text() == written


def test_a_source_pick_states_its_open_parameters_as_the_plan_would(fetched, tmp_path):
    from trid3nt.assist.selection import Candidate, ExpandLink

    era5 = "copernicus.reanalysis_era5_single_levels"
    c, path = _case(tmp_path)
    place = {"place": _BOX, "class": "weather forcing"}
    written = _unplanned(path, lambda found: {"name": era5, "on": "wx"}, search_args=(c, ("source", "era5 reanalysis"), place))
    line = next(line for line in written.splitlines() if line.startswith("wx = "))
    assert line.startswith(f"wx = find('weather forcing', place={_BOX}).fetch({era5!r}, variable=...)  # rank ")
    (tmp_path / "typed").mkdir()
    typed = tmp_path / "typed" / "case.py"
    body = f"from trid3nt import find\nwx = find('weather forcing', place={_BOX}).fetch(1)\n".encode()
    typed.write_bytes(body)
    namespace = {"__file__": str(typed)}
    exec(compile(body, str(typed), "exec"), namespace)
    source = Source(typed, body, body)
    source.expand_link(ExpandLink(namespace["wx"], Candidate(era5, "reanalysis"), 5, 8, ("variable",)))
    assert f".fetch({era5!r}, variable=...)" in source.body.decode()
    assert line.split("  # ")[0].split(" = ", 1)[1] in source.body.decode()


@pytest.mark.parametrize("by", ["rank", "name"])
def test_a_source_pick_by_rank_or_name_builds_the_node_the_action_verb_does(fetched, tmp_path, by):
    from trid3nt.runtime.chains import declaration

    first, one = _case(tmp_path / "a")
    with first.bound():
        found = search("source", "terrain", context={"place": _BOX})
        decision = {"k": 1} if by == "rank" else {"name": _DEM}
        pick({"search": found.handle, "on": "elev", **decision})
    second, two = _case(tmp_path / "b", f"elev = find('terrain', place={_BOX}).fetch({_DEM!r})\nm.bed = elev\n")
    two.write_text("from trid3nt import find\n" + two.read_text())
    _planned(two)
    assert _lock(one)["chains"]["models"]["telemac_dye_release"] == _lock(two)["chains"]["models"]["telemac_dye_release"]
    assert declaration({"bed": find("terrain").pick(_DEM)}) == declaration({"bed": find("terrain").fetch(_DEM)})
