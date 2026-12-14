"""SYNTHETIC OFFLINE VERIFICATION of case-scope links: they resolve without a model, bind to a slot of their class,
read free words only where unambiguous, and geocode a place name once."""

import json
from pathlib import Path

import pytest

from trid3nt import case, find
from trid3nt.errors import DeclarationError
from trid3nt.runtime import fill
from trid3nt.runtime.workflow import Workflow
from trid3nt.sources._router.registration import get_spec

_TEMPLATE = "telemac_dye_release"
_VALUES = dict(
    release=[-122.669784, 45.518485], spill_duration_s=300, event_time="2025-04-01T00:00:00Z",
    mesh_resolution_m=40, DURATION=1800, discharge=56.6, level=0,
    domain=[[-122.6769, 45.5153], [-122.6615, 45.5153], [-122.6615, 45.5198], [-122.6769, 45.5198]],
)
_BOX = [-82.43, 42.97, -82.38, 43.01]
_DEM = "usgs.three_dep.one_3_arcsec"
_STREAMS = "usgs.nhdplus_hr.nhdflowline.features"


@pytest.fixture
def fetched(monkeypatch):
    from trid3nt.engines.telemac.workflow import TelemacWorkflow

    monkeypatch.setattr(TelemacWorkflow, "prepare", Workflow.prepare)
    monkeypatch.setattr(fill, "_RANKED", {})
    calls = []

    async def fetch(_env, decl, source, request):
        calls.append((decl.name, source, dict(request)))
        return 4.0

    monkeypatch.setattr(fill, "_chain_fetch", fetch)
    return calls


@pytest.fixture
def ranked(monkeypatch):
    rows = [(_DEM, row) for row in get_spec(_DEM).coverage]
    monkeypatch.setattr(fill, "sources_with_coverage", lambda: rows)


def _scratch(root):
    return json.loads((Path(root) / "trid3nt.lock").read_text())["chains"]["models"]


def _script(path, *lines):
    body = ("from pathlib import Path\nfrom trid3nt import case, find\nc = case(Path(__file__).parent)\n"
            f"m = c.model({_TEMPLATE!r}, **{_VALUES!r})\n" + "\n".join(lines) + "\nresult = m.run(plan=True)\n")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body)
    return body


def _execute(path):
    namespace = {"__file__": str(path)}
    exec(compile(path.read_text(), str(path), "exec"), namespace)
    return namespace["result"]


def test_an_unbound_resolve_refuses_typed_and_fetches_nothing(fetched, tmp_path):
    link = find("terrain", place=_BOX).fetch(_DEM)
    with pytest.raises(DeclarationError) as refused:
        link.resolve()
    assert refused.value.error_code == "CASE_UNBOUND"
    assert "bound" in str(refused.value) and not fetched
    assert not list(tmp_path.iterdir())


def test_a_model_less_resolve_pins_in_the_lock_and_a_replay_reads_the_pin(fetched, tmp_path):
    window = ["2024-06-01", "2024-06-30"]
    c = case(tmp_path / "scratch")
    with c.bound():
        value = find("terrain", place=_BOX, window=window).fetch(_DEM).resolve()
    assert value == 4.0 and len(fetched) == 1
    name, source, request = fetched[0]
    assert source == _DEM and request == {"bbox": _BOX} and name.startswith("terrain_")
    row = next(iter(_scratch(c.root).values()))["links"]
    find_row = next(item for item in row.values() if item["kind"] == "find")
    assert find_row["args"]["context"]["opens"].startswith("2024-06-01")
    assert find_row["args"]["context"]["until"].startswith("2024-06-30")
    with case(tmp_path / "scratch").bound():
        assert find("terrain", place=_BOX, window=window).fetch(_DEM).resolve() == 4.0
    assert len(fetched) == 1


def test_a_place_name_geocodes_once_and_replays_from_the_lock(fetched, tmp_path, monkeypatch):
    import asyncio
    import importlib

    from trid3nt.assist.place import _place
    from trid3nt.inputs.user_input import PlaceNameError

    asked = []

    def nominatim(query):
        asked.append(query)
        return json.dumps({"name": "Port Huron, Michigan", "bbox": _BOX, "latitude": 42.99,
                           "longitude": -82.40}).encode()

    source = importlib.import_module("trid3nt.sources.socioeconomic.geocode_location.geocode_location")
    monkeypatch.setattr(source, "_fetch_nominatim_geocode_bytes", nominatim)

    with pytest.raises(PlaceNameError):
        asyncio.run(_place("Port Huron"))
    assert not asked
    link = find("terrain", place="Port Huron").fetch(_DEM)
    with case(tmp_path / "named").bound():
        link.resolve()
    assert asked == ["Port Huron"] and fetched[0][2] == {"bbox": _BOX}
    lock = json.loads((tmp_path / "named" / "trid3nt.lock").read_text())
    assert [pin["source"] for pin in lock["fetched"].values()] == ["geocode_location"]
    with case(tmp_path / "named").bound():
        link.resolve()
    assert asked == ["Port Huron"] and len(fetched) == 1


def test_a_script_variable_resolves_once_at_its_own_place_and_replays_byte_identical(fetched, tmp_path):
    path = tmp_path / "case" / "case.py"
    _script(path, f"streams = find('hydrography', place={_BOX!r}).fetch({_STREAMS!r})  # kept note")
    first = _execute(path)
    written = path.read_bytes()
    assert first.code == "DATA_SOURCE_UNSTATED"
    assert [(name, source) for name, source, _ in fetched] == [("streams", _STREAMS)]
    assert fetched[0][2] == {"bbox": _BOX}
    assert "scratch" in _scratch(path.parent)
    assert "m.streams" not in written.decode()
    _execute(path)
    assert path.read_bytes() == written and len(fetched) == 1


def test_a_ranked_variable_is_written_into_case_py_before_it_is_fetched(fetched, ranked, tmp_path):
    path = tmp_path / "case" / "case.py"
    _script(path, "m.bed = find('terrain').fetch(%r)" % (_DEM,),
            "elevation = find('terrain', place=%r).fetch(1)  # kept note" % (_BOX,))
    result = _execute(path)
    text = path.read_text()
    assert result.form.ready, result
    assert f"elevation = find('terrain', place={_BOX!r}).fetch({_DEM!r})  # kept note  # rank 1 of 1:" in text
    assert [name for name, _, _ in fetched] == ["elevation", "bed"]
    written = path.read_bytes()
    _execute(path)
    assert path.read_bytes() == written and len(fetched) == 2


def test_a_variable_of_a_slot_class_binds_visibly_and_is_read_at_the_models_place(fetched, ranked, tmp_path):
    path = tmp_path / "case" / "case.py"
    _script(path, "terrain = find('terrain').fetch(%r)" % (_DEM,))
    result = _execute(path)
    written = path.read_bytes()
    assert result.form.ready, result
    assert path.read_text().count("m.bed = terrain\n") == 1
    assert path.read_text().index("m.bed = terrain") < path.read_text().index("result = m.run")
    assert [(name, source) for name, source, _ in fetched] == [("bed", _DEM)]
    assert fetched[0][2]["bbox"][0] < -122.6 and "scratch" not in _scratch(path.parent)
    _execute(path)
    assert path.read_bytes() == written and len(fetched) == 1


def test_a_slot_the_person_bound_or_two_candidates_leave_the_variable_unbound(fetched, ranked, tmp_path):
    path = tmp_path / "case" / "case.py"
    _script(path, "m.bed = find('terrain').fetch(%r)" % (_DEM,),
            "terrain = find('terrain', place=%r).fetch(%r)" % (_BOX, _DEM))
    _execute(path)
    assert path.read_text().count("m.bed") == 1 and "m.bed = terrain" not in path.read_text()
    assert {name for name, _, _ in fetched} == {"bed", "terrain"}
    other = tmp_path / "pair" / "case.py"
    _script(other, "one = find('terrain', place=%r).fetch(%r)" % (_BOX, _DEM),
            "two = find('terrain', place=%r).fetch(%r)" % (_BOX, _DEM))
    _execute(other)
    assert "m.bed" not in other.read_text()


def test_an_unbound_slot_still_fills_from_the_templates_own_find(fetched, tmp_path):
    path = tmp_path / "case" / "case.py"
    _script(path, f"streams = find('hydrography', place={_BOX!r}).fetch({_STREAMS!r})")
    result = _execute(path)
    assert result.code == "DATA_SOURCE_UNSTATED" and "bed" in result.sentence
    assert "noaa.ocs.bluetopo" in result.sentence


def test_a_model_slot_link_that_states_a_place_is_read_there(fetched, ranked, tmp_path):
    model = case(tmp_path / "slot").model(_TEMPLATE, **_VALUES)
    model.bed = find("terrain", place=_BOX).fetch(_DEM)
    assert model.run(plan=True).form.ready
    assert fetched[0][2]["bbox"] == _BOX


def test_free_words_state_class_place_and_window_only_when_unambiguous():
    from trid3nt.assist.search import read_query

    stated = find("terrain near Port Huron in June 2024")
    assert stated.options == {"data_class": "terrain", "place": "Port Huron",
                              "window": ["2024-06-01T00:00:00Z", "2024-06-30T23:59:59Z"]}
    box = find("bathymetry at [-82.4, 43.0, -82.3, 43.1] from 2024-06-01 to 2024-06-03")
    assert box.options["place"] == [-82.4, 43.0, -82.3, 43.1] and box.options["window"] == ["2024-06-01", "2024-06-03"]
    point = find("terrain at (-82.4, 43.0)")
    assert point.options["place"] == [-82.4, 43.0] and "window" not in point.options
    open_ = read_query("terrain and bathymetry over Ohio and Texas last June")
    assert open_.data_class is Ellipsis and open_.place is Ellipsis and open_.window is Ellipsis
    assert read_query("terrain").place is None and read_query("terrain").window is None
    assert find("terrain near Port Huron", place=_BOX).options["place"] == _BOX


def test_a_class_comes_from_the_one_class_the_discovery_text_states(monkeypatch):
    from types import SimpleNamespace

    from trid3nt.assist import search as search_module

    index = SimpleNamespace(
        tool_names=[_DEM, "noaa.ncei.great_lakes_bathymetry", _STREAMS],
        corpus_tokens=[["lidar", "elevation", "dem"], ["elevation", "soundings"], ["streams", "elevation"]])
    monkeypatch.setattr(search_module, "_get_entry_index", lambda kind: index)
    assert search_module.read_query("lidar").data_class == "terrain"
    assert search_module.read_query("soundings").data_class == "bathymetry"
    assert search_module.read_query("elevation").data_class is Ellipsis
    assert search_module.read_query("nothing here").data_class is Ellipsis


def test_words_that_leave_a_class_or_window_open_refuse_at_the_line(fetched, tmp_path):
    link = find("rain over Des Moines last June").fetch(_DEM)
    assert link.head.options["place"] == "Des Moines" and link.head.options["window"] is Ellipsis
    with case(tmp_path / "gaps").bound():
        with pytest.raises(DeclarationError) as refused:
            link.resolve()
    assert refused.value.error_code == "CASE_VALUE_REQUIRED" and "find.data_class, find.window" in str(refused.value)
    assert not fetched


def test_a_case_script_binds_its_own_case_when_it_resolves_a_link(fetched, tmp_path):
    import runpy

    root = tmp_path / "own"
    case(root)
    script = root / "case.py"
    script.write_text("from trid3nt import find\n"
                      f"link = find('terrain', place={_BOX!r}).fetch({_DEM!r})\nvalue = link.resolve()\n")
    assert runpy.run_path(str(script))["value"] == 4.0
    assert [(name[:7], source) for name, source, _ in fetched] == [("terrain", _DEM)]
    assert next(iter(_scratch(root).values()))["links"]


def test_an_open_word_in_a_script_variable_refuses_the_plan_at_its_line(fetched, tmp_path):
    path = tmp_path / "case" / "case.py"
    _script(path, f"streams = find('rain over Des Moines last June').fetch({_DEM!r})")
    result = _execute(path)
    assert result.code == "CASE_VALUE_REQUIRED" and "find.data_class" in result.sentence
    assert not fetched
