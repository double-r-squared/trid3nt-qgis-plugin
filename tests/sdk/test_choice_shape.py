"""Synthetic offline checks of choice declaration and source expansion."""

import pytest

from trid3nt import find
from trid3nt.assist.selection import Candidate, ExpandLink
from trid3nt.assist.source import Source
from trid3nt.errors import DeclarationError
from trid3nt.runtime.chains import declaration


def test_pick_and_fetch_declare_the_same_graph():
    from trid3nt.workspace.link_lock import digest

    first = find("terrain").fetch(2)
    second = find("terrain").pick(2)
    assert declaration({"bed": first}) == declaration({"bed": second})
    assert digest(declaration({"bed": first})) == digest(declaration({"bed": second}))
    parent = find("terrain").fetch("usgs.three_dep.one_3_arcsec")
    piped = declaration({"bed": parent.find("slope").pipe(1)})
    picked = declaration({"bed": parent.find("slope").pick(1)})
    assert piped == picked and digest(piped) == digest(picked)
    assert find(query="terrain").options == find("terrain").options
    with pytest.raises(DeclarationError, match=r"link.find"):
        parent.pick(1)


@pytest.mark.parametrize(("verb", "expected"), [("pick", "fetch"), ("fetch", "fetch")])
def test_source_choice_expands_and_replays(tmp_path, verb, expected):
    path = tmp_path / "case.py"
    original = f"from trid3nt import find\nbed = find('terrain').{verb}(1)\n".encode()
    path.write_bytes(original)
    namespace = {"__file__": str(path)}
    exec(compile(original, str(path), "exec"), namespace)
    node = namespace["bed"]
    source = Source(path, original, original)
    source.expand_link(ExpandLink(node, Candidate("usgs.three_dep.one_3_arcsec", "terrain"), 1, 2))
    source.write()
    assert f".{expected}('usgs.three_dep.one_3_arcsec')" in path.read_text()
    expanded = path.read_bytes()
    replay = {"__file__": str(path)}
    exec(compile(expanded, str(path), "exec"), replay)
    assert replay["bed"].action == "usgs.three_dep.one_3_arcsec"
    assert path.read_bytes() == expanded


def test_missing_and_out_of_range_choices_show_candidates():
    offered = [Candidate("one", "first"), Candidate("two", "second")]
    for node in (find("terrain").fetch(0), find("terrain").fetch(3)):
        with pytest.raises(DeclarationError, match="1. one, 2. two") as error:
            node.action.choose(offered)
        assert error.value.error_code == "CASE_CHOICE_RANK"


def test_nested_source_choices_expand_one_at_a_time(tmp_path):
    path = tmp_path / "case.py"
    body = ("from trid3nt import find\n"
            "layers = (find('terrain').fetch(1), find('terrain').pick(1))\n").encode()
    path.write_bytes(body)
    for index in range(2):
        body = path.read_bytes()
        namespace = {"__file__": str(path)}
        exec(compile(body, str(path), "exec"), namespace)
        source = Source(path, body, body)
        source.expand_link(ExpandLink(namespace["layers"][index], Candidate("usgs.three_dep.one_3_arcsec", "terrain"), 1, 1))
        source.write()
    assert path.read_text().count(".fetch('usgs.three_dep.one_3_arcsec')") == 2


def test_source_expansion_exposes_missing_arguments(tmp_path):
    path = tmp_path / "case.py"
    original = b"from trid3nt import find\nbed = find('terrain').pick(1)\n"
    path.write_bytes(original)
    namespace = {"__file__": str(path)}
    exec(compile(original, str(path), "exec"), namespace)
    source = Source(path, original, original)
    source.expand_link(ExpandLink(namespace["bed"], Candidate("example.source", "terrain"), 1, 1, ("sample",)))
    assert ".fetch('example.source', sample=...)" in source.body.decode()


def test_routine_choice_imports_the_selected_callable(tmp_path):
    path = tmp_path / "case.py"
    original = ("from trid3nt import find\n"
                "bed = find('terrain').fetch('usgs.three_dep.one_3_arcsec')\n"
                "filled = bed.find('fill holes').pick(1)\n").encode()
    path.write_bytes(original)
    namespace = {"__file__": str(path)}
    exec(compile(original, str(path), "exec"), namespace)
    source = Source(path, original, original)
    source.expand_link(ExpandLink(namespace["filled"], Candidate("interpolate_surface", "fill"), 1, 1))
    result = source.body.decode()
    assert "import interpolate_surface as _trid3nt_interpolate_surface" in result
    assert "filled = bed.pipe(_trid3nt_interpolate_surface)" in result


def test_empty_fetch_refuses_with_ranked_options(monkeypatch):
    from trid3nt.assist import search as search_module

    monkeypatch.setattr(search_module, "search", lambda *args, **kwargs: [
        {"name": "one", "what": "first"}, {"name": "two", "what": "second"}])
    with pytest.raises(DeclarationError, match="1. one, 2. two") as error:
        find("terrain").fetch()
    assert error.value.error_code == "CASE_CHOICE_RANK"


@pytest.mark.parametrize("verb", ["pipe", "pick"])
def test_operation_choice_expands_and_replays(tmp_path, verb):
    path = tmp_path / "case.py"
    original = ("from trid3nt import find\n"
                "bed = find('terrain').fetch('usgs.three_dep.one_3_arcsec')\n"
                f"slope = bed.find('slope in degrees').{verb}(1)\n").encode()
    path.write_bytes(original)
    namespace = {"__file__": str(path)}
    exec(compile(original, str(path), "exec"), namespace)
    source = Source(path, original, original)
    source.expand_link(ExpandLink(namespace["slope"], Candidate("native:slope", "slope"), 1, 3))
    source.write()
    assert "slope = bed.pipe('native:slope')" in path.read_text()
    expanded = path.read_bytes()
    replay = {"__file__": str(path)}
    exec(compile(expanded, str(path), "exec"), replay)
    assert replay["slope"].action == "native:slope"
    assert path.read_bytes() == expanded


@pytest.mark.parametrize("template", ["modflow_water_table", "modflow_plume"])
def test_template_choices_are_written_into_case_before_fill(tmp_path, monkeypatch, template):
    import asyncio

    from trid3nt import case
    from trid3nt.assist.selection import Choice
    from trid3nt.runtime.chains import _addresses
    from trid3nt.runtime.fill import Fill
    from trid3nt.workspace.model import Model

    async def prepare(self, warning, *, chains=None, skip=frozenset()):
        return Fill(self._workflow), None, None

    monkeypatch.setattr(Model, "_prepare_fill", prepare)
    model = case(tmp_path / "case").model(template)
    _, _, refusal = asyncio.run(model._filling(None))
    assert refusal is None
    path = model._case.root / "case.py"
    assert path.read_text().count(".fetch(1)") >= 2
    selected = [node.action for node in _addresses(model._chains)[0] if isinstance(node.action, Choice)]
    assert len(selected) == 2
    assert all(action.revision and action.site[0] == str(path) for action in selected)


def test_template_choices_precede_existing_run(tmp_path, monkeypatch):
    import asyncio

    from trid3nt import case
    from trid3nt.runtime.fill import Fill
    from trid3nt.workspace.model import Model

    async def prepare(self, warning, *, chains=None, skip=frozenset()):
        return Fill(self._workflow), None, None

    monkeypatch.setattr(Model, "_prepare_fill", prepare)
    c = case(tmp_path / "case")
    model = c.model("modflow_water_table")
    path = c.root / "case.py"
    path.write_text("from pathlib import Path\nfrom trid3nt import case\n"
                    "c = case(Path(__file__).parent)\nm = c.model('modflow_water_table')\n"
                    "result = m.run(plan=True)\n")
    _, _, refusal = asyncio.run(model._filling(None))
    assert refusal is None
    text = path.read_text()
    assert text.count(".fetch(1)") >= 2
    assert text.index("m.conductivity =") < text.index("result = m.run")


def test_conflicting_case_is_not_written_during_template_choice(tmp_path):
    import asyncio

    from trid3nt import case

    c = case(tmp_path / "case")
    model = c.model("modflow_water_table")
    path = c.root / "case.py"
    original = ("from pathlib import Path\nfrom trid3nt import case\n"
                "c = case(Path(__file__).parent)\nm = c.model('telemac2d')\n").encode()
    path.write_bytes(original)
    _, _, refusal = asyncio.run(model._filling(None))
    assert refusal and refusal[0] == "CASE_MODEL_CONFLICT"
    assert path.read_bytes() == original


def test_template_rank_choices_expand_and_replay(tmp_path, monkeypatch):
    import asyncio

    from trid3nt import case
    from trid3nt.assist.selection import Choice
    from trid3nt.runtime.fill import Fill
    from trid3nt.workspace.model import Model

    async def prepare(self, warning, *, chains=None, skip=frozenset()):
        for node in chains.addresses:
            if isinstance(node.action, Choice):
                quantity = node.head.options.get("of")
                name = ("usgs.des_moines_mf6.k" if quantity == "aquifer_hydraulic_conductivity"
                        else "usgs.des_moines_mf6.layers")
                raise ExpandLink(node, Candidate(name, "aquifer"), 1, 1)
        return Fill(self._workflow), None, None

    monkeypatch.setattr(Model, "_prepare_fill", prepare)
    model = case(tmp_path / "case").model("modflow_water_table")
    _, _, refusal = asyncio.run(model._filling(None))
    assert refusal is None
    path = model._case.root / "case.py"
    result = path.read_bytes()
    assert b".fetch('usgs.des_moines_mf6.k')" in result
    assert b".fetch('usgs.des_moines_mf6.layers')" in result
    assert b".fetch(1)" not in result
    _, _, refusal = asyncio.run(model._filling(None))
    assert refusal is None and path.read_bytes() == result


def test_template_review_draft_expands_rank_without_registration(tmp_path, monkeypatch):
    from trid3nt.assist.codegen import template_selection_script
    from trid3nt.workspace import pending

    monkeypatch.setattr(pending, "candidates", lambda *_: [
        Candidate("telemac2d", "flow"), Candidate("telemac_rain_on_grid", "rain")])
    path = tmp_path / "case.py"
    draft = template_selection_script(path, None, "river model", 2, "telemac_rain_on_grid")
    model = draft.model("telemac_rain_on_grid")
    draft.write()
    assert model._template.key == "telemac_rain_on_grid"
    assert "c.model('telemac_rain_on_grid')" in path.read_text()
    assert "rank 2 of 2 for 'river model'" in path.read_text()


def test_exact_template_name_can_be_used_as_a_query(tmp_path, monkeypatch):
    from trid3nt.assist.codegen import template_selection_script
    from trid3nt.workspace import pending

    monkeypatch.setattr(pending, "candidates", lambda *_: [
        Candidate("telemac2d", "flow"), Candidate("telemac_rain_on_grid", "rain")])
    path = tmp_path / "case.py"
    draft = template_selection_script(path, None, "telemac2d", 2, "telemac_rain_on_grid")
    assert draft.model("telemac_rain_on_grid")._template.key == "telemac_rain_on_grid"
    assert "rank 2 of 2 for 'telemac2d'" in draft.body.decode()


def test_template_out_of_range_lists_options(tmp_path, monkeypatch):
    from trid3nt.workspace import pending

    monkeypatch.setattr(pending, "candidates", lambda *_: [
        Candidate("telemac2d", "flow"), Candidate("telemac_rain_on_grid", "rain")])
    path = tmp_path / "case.py"
    body = ("from pathlib import Path\nfrom trid3nt import case\n"
            "c = case(Path(__file__).parent)\nm = c.model('river model').pick(3)\n").encode()
    path.write_bytes(body)
    namespace = {"__file__": str(path)}
    exec(compile(body, str(path), "exec"), namespace)
    result = namespace["m"].run(plan=True)
    assert result.code == "CASE_CHOICE_RANK"
    assert "1. telemac2d, 2. telemac_rain_on_grid" in result.sentence
    assert path.read_bytes() == body


def test_template_fetch_requires_a_positive_rank_or_name():
    from trid3nt_contracts.template_file import TemplateFile
    from trid3nt.assist.expansion import expand

    body = {"model": "mf6_gwf", "search": {"summary": "test", "routing": "test",
            "returns": "test", "queries": ["test"]}, "values": {"bed": {
        "find": {"data_class": "terrain"}, "fetch": {"source": 2}}}}
    document = TemplateFile.model_validate(body)
    assert ".fetch(2)" in expand(document, {}, ["bed"])
    for invalid in (0, -1, True, ""):
        body["values"]["bed"]["fetch"]["source"] = invalid
        with pytest.raises(ValueError):
            TemplateFile.model_validate(body)


def test_operation_rank_uses_the_sdk_search_order(monkeypatch):
    from trid3nt.assist import retrieval
    from trid3nt.assist.search import search
    from trid3nt.assist.ports import Port
    from trid3nt.inputs.input import Input
    from trid3nt.runtime.chains import _select_operation

    monkeypatch.setattr(retrieval, "_try_sentence_transformers_backend", lambda: None)
    retrieval._reset_index_for_tests()
    port = Port("raster", meaning=frozenset({"terrain"}))
    rows = search("algorithms", "slope", context={"on": port}, limit=10000)
    node = find("terrain").fetch("usgs.three_dep.one_3_arcsec").find("slope").pipe(1)
    with pytest.raises(ExpandLink) as selected:
        _select_operation(Input(name="bed"), node, "usgs.three_dep.one_3_arcsec", terminal=True)
    assert selected.value.entry.name == rows[0]["name"]


def test_source_rank_refuses_out_of_range_with_real_candidates(monkeypatch):
    import asyncio

    from trid3nt.inputs.input import Input
    from trid3nt.runtime import fill
    from trid3nt.runtime.match import Need
    from trid3nt.sources._router.registration import get_spec

    spec = get_spec("usgs.three_dep.one_3_arcsec")

    async def need(*args, **kwargs):
        return Need("bed", "terrain", lon=-122.66, lat=45.51)

    monkeypatch.setattr(fill, "_need", need)
    monkeypatch.setattr(fill, "sources_with_coverage", lambda: [(spec.name, row) for row in spec.coverage])
    node = find("terrain").fetch(2)
    with pytest.raises(DeclarationError) as error:
        asyncio.run(fill._select_source(None, Input(name="bed", data_class="terrain"), node, {}))
    assert error.value.error_code == "CASE_CHOICE_RANK"
    assert "1. usgs.three_dep.one_3_arcsec" in str(error.value)
    with pytest.raises(ExpandLink) as selected:
        asyncio.run(fill._select_source(None, Input(name="bed", data_class="terrain"),
                                        find("terrain").pick(1), {}))
    assert selected.value.entry.name == "usgs.three_dep.one_3_arcsec"


def test_plan_case_states_every_picked_source_beside_a_template_chain_choice(tmp_path, monkeypatch):
    """A template's own chain choice writes case.py before the plan's picks are known; the written case still
    replays standalone, with no rank pick registered, to the sources the plan took."""
    import runpy
    from trid3nt import case
    from trid3nt.assist import codegen
    from trid3nt.runtime import fill
    from trid3nt.assist.selection import Choice
    from trid3nt.runtime.fill import Fill, SourceRequest, production
    from trid3nt.workspace.model import Model, Staged

    names = {"bed": "usgs.three_dep.one_3_arcsec", "thickness": "usgs.des_moines_mf6.thickness",
             "water_table": "usgs.des_moines_mf6.water_table", "recharge": "usgs.conus_groundwater_recharge"}
    taking = {"on": True}

    async def prepare(self, warning, *, chains=None, skip=frozenset()):
        for node in (chains.addresses if chains is not None else ()):
            if isinstance(node.action, Choice):
                raise ExpandLink(node, Candidate("usgs.des_moines_mf6.k", "aquifer"), 1, 1)
        state = Fill(self._workflow, model=self._named())
        for name, ranked in names.items():
            stated = self._stated.get(name)
            if isinstance(stated, dict) and "source" in stated:
                source = stated["source"]
            elif taking["on"]:
                source = ranked
            else:
                return Fill(self._workflow), None, ("DATA_SOURCE_UNSTATED", f"{name} states no source")
            production(state).choices[name] = [SourceRequest(source, 1, 2, {})]
        return state, Staged("RUN", {}, "deck"), None

    monkeypatch.setattr(Model, "_prepare_fill", prepare)
    monkeypatch.setattr(codegen, "_check", lambda source: ("deck", None))
    monkeypatch.setitem(fill._RANKED, "takes", lambda choice: True)
    planned = case(tmp_path, strict=True).model("modflow_water_table").run(plan=True)
    assert planned.form.checked, planned.form.refusal
    text = (tmp_path / "case.py").read_text()
    for name, source in names.items():
        assert f"m.{name} = {{'source': '{source}'}}  # ranked 1 of 2" in text, text
    assert ".fetch('usgs.des_moines_mf6.k')" in text

    monkeypatch.delitem(fill._RANKED, "takes")
    taking["on"] = False
    replayed = runpy.run_path(str(tmp_path / "case.py"))["m"].run(plan=True)
    assert replayed.code is None and replayed.form.checked


@pytest.mark.parametrize("argument", ["1", "'native:slope'"])
@pytest.mark.parametrize("verb", ["pipe", "pick"])
def test_an_operation_is_chosen_by_rank_or_name_through_one_path(tmp_path, verb, argument):
    path = tmp_path / "case.py"
    original = ("from trid3nt import find\n"
                "bed = find('terrain').fetch('usgs.three_dep.one_3_arcsec')\n"
                f"slope = bed.find('slope in degrees').{verb}({argument})\n").encode()
    path.write_bytes(original)
    namespace = {"__file__": str(path)}
    exec(compile(original, str(path), "exec"), namespace)
    source = Source(path, original, original)
    source.expand_link(ExpandLink(namespace["slope"], Candidate("native:slope", "slope"), 1, 3))
    assert "slope = bed.pipe('native:slope')" in source.body.decode()


@pytest.mark.parametrize("choice", ["2", "'telemac_rain_on_grid'"])
def test_a_template_is_chosen_by_rank_or_name_and_expands_to_the_same_line(tmp_path, monkeypatch, choice):
    from trid3nt.assist.codegen import template_selection_script
    from trid3nt.workspace import pending

    monkeypatch.setattr(pending, "candidates", lambda *_: [
        Candidate("telemac2d", "flow"), Candidate("telemac_rain_on_grid", "rain")])
    path = tmp_path / "case.py"
    draft = template_selection_script(path, None, "river model", eval(choice), "telemac_rain_on_grid")
    draft.model("telemac_rain_on_grid")
    assert "c.model('telemac_rain_on_grid')  # rank 2 of 2 for 'river model'" in draft.body.decode()


def test_every_choosing_verb_accepts_a_rank_or_a_name_of_the_same_node():
    from trid3nt.runtime.chains import declaration

    parent = find("terrain").fetch("usgs.three_dep.one_3_arcsec")
    assert (declaration({"bed": find("terrain").pick("usgs.three_dep.one_3_arcsec")})
            == declaration({"bed": find("terrain").fetch("usgs.three_dep.one_3_arcsec")}))
    assert (declaration({"bed": parent.find("slope").pick("native:slope")})
            == declaration({"bed": parent.find("slope").pipe("native:slope")}))
