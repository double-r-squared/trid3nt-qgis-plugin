"""Model commands declare and dispatch the SDK's choosing vocabulary."""
from types import SimpleNamespace

import pytest

from trid3nt.tools import TOOL_REGISTRY
from trid3nt_harness.model.adapters.adapter import build_tool_declarations
from trid3nt_harness.tools import commands
from trid3nt_server.server.dispatch.helpers import _default_declarable_registry


def test_complete_declarations_have_nested_decision_schema():
    declarations = {row.name: row.schema for row in build_tool_declarations(_default_declarable_registry())}
    assert {"search", "pick", "help", "build_mesh", "probe_point", "generate_chart", "restyle_layer",
            "read_run_diagnostics"} <= declarations.keys()
    assert {"find_sources", "fetch", "search_tools", "set_config"}.isdisjoint(declarations)
    search = declarations["search"]
    assert search["required"] == ["kind", "words"]
    assert search["properties"]["context"]["properties"]["on"]["type"] == "string"
    item = declarations["pick"]["properties"]["decisions"]["items"]
    assert {"search", "kind", "k", "name", "on", "values", "provenance"} == item["properties"].keys()
    assert item["additionalProperties"] is False


def test_wrappers_forward_and_return_sdk_text(monkeypatch):
    from trid3nt.assist import search as module
    import trid3nt.assist.pick as pick_module
    import trid3nt.assist.entry_help as help_module

    calls = []
    class Rows(list):
        handle = "q4"
    monkeypatch.setattr(module, "search", lambda kind, words, **kw: (calls.append((kind, words, kw)) or
        Rows([{"k": 1, "name": "a", "what": "terrain", "ready": True}])))
    monkeypatch.setattr(pick_module, "pick", lambda rows: SimpleNamespace(text="checklist", diff="diff"))
    monkeypatch.setattr(help_module, "help", lambda name: {"name": name})
    assert "q4 algorithms" in commands.search("algorithms", "smooth", {"on": "bed"})
    assert calls == [("algorithms", "smooth", {"context": {"on": "bed"}, "limit": 8})]
    assert commands.pick([{"search": "q4", "k": 1, "on": "bed"}]) == "checklist"
    assert 'routine:fill' in commands.help("fill", "routine")
    assert all(TOOL_REGISTRY[name].fn is getattr(commands, name) for name in ("search", "pick", "help"))


def test_dispatch_keeps_search_handle_for_next_command(monkeypatch, tmp_path):
    from trid3nt.assist import search as search_module
    import trid3nt.assist.pick as pick_module
    from trid3nt.workspace.case import _BOUND
    from trid3nt_server.server.dispatch import emitter, case_script
    from trid3nt_server.server.session.state import SessionState

    class Rows(list):
        handle = "q1"

    def find(kind, words, **kwargs):
        case = _BOUND.get()[0]
        case.searches["q1"] = "the offered rows"
        return Rows([{"k": 1, "name": "a", "what": "terrain", "ready": True}])

    def choose(decisions):
        case = _BOUND.get()[0]
        assert case.searches[decisions[0]["search"]] == "the offered rows"
        return SimpleNamespace(text="checklist", diff="")

    monkeypatch.setattr(search_module, "search", find)
    monkeypatch.setattr(pick_module, "pick", choose)
    monkeypatch.setattr(case_script, "case_root", lambda _id: tmp_path)
    from trid3nt_contracts import new_ulid
    state = SessionState(session_id=new_ulid())
    state.active_case_id = "case"
    found = emitter._call_with_case(state, "search", commands.search, {"kind": "source", "words": "terrain"})
    picked = emitter._call_with_case(state, "pick", commands.pick, {"decisions": [{"search": "q1", "k": 1}]})
    assert "q1 source" in found
    assert picked == "checklist"


def test_algorithm_context_resolves_a_case_variable(tmp_path, monkeypatch):
    from trid3nt import case
    from trid3nt.assist.search import _case_link, search
    from trid3nt.assist import retrieval
    from trid3nt.inputs.chain import Link

    held = case(tmp_path)
    (tmp_path / "case.py").write_text(
        'from trid3nt import find\n'
        'bed = find("terrain").fetch("usgs.three_dep.one_3_arcsec")\n'
    )
    monkeypatch.setattr(retrieval, "_try_sentence_transformers_backend", lambda: None)
    with held.bound():
        assert isinstance(_case_link("bed"), Link)
        assert search("algorithms", "fill holes", context={"on": "bed"})
        with pytest.raises(Exception) as error:
            _case_link("bed.__class__")
    assert error.value.error_code == "SEARCH_CONTEXT"


@pytest.mark.asyncio
@pytest.mark.parametrize("name,params", [
    ("search", {"kind": "source", "words": "terrain"}),
    ("pick", {"decisions": [{"search": "q1", "k": 1}]}),
    ("help", {"name": "geocode_location"}),
])
async def test_dispatch_resolves_each_command(monkeypatch, name, params):
    from trid3nt_server.server.dispatch import emitter
    from trid3nt_server.server.session.state import SessionState
    seen = []

    async def invoke(websocket, state, entry, args):
        seen.append((entry.fn, args))
        return "result"

    monkeypatch.setattr(emitter, "_invoke_entry", invoke)
    assert await emitter._invoke_tool_via_emitter(None, SessionState("test"), name, params) == "result"
    assert seen == [(getattr(commands, name), params)]


def test_worker_plan_hands_emission_to_the_host_loop(monkeypatch):
    from trid3nt.render import map_display

    worker = object()
    host = SimpleNamespace(is_running=lambda: True)
    emitter = SimpleNamespace(_bound_loop=host)
    called = []
    future = SimpleNamespace(result=lambda timeout: called.append(("wait", timeout)))
    monkeypatch.setattr(map_display.asyncio, "get_running_loop", lambda: worker)
    monkeypatch.setattr(map_display.asyncio, "run_coroutine_threadsafe",
                        lambda task, loop: (called.append((task, loop)) or future))
    map_display._drive_emit(emitter, lambda: "emission")
    assert called == [("emission", host), ("wait", 60)]


def test_command_text_reaches_the_model_whole():
    from trid3nt_harness.model.adapters.adapter import summarize_tool_result

    text = "checklist row\n" * 1000
    for name in ("search", "pick", "help", "run", "wait"):
        assert summarize_tool_result(name, text)["result"] == text


def test_searches_never_add_entries_to_later_declarations(monkeypatch):
    from trid3nt.assist import search as module

    class Rows(list):
        handle = "q1"

    monkeypatch.setattr(module, "search", lambda *args, **kwargs: Rows([
        {"k": 1, "name": "native:slope", "what": "slope", "ready": True}]))
    before = {row.name for row in build_tool_declarations(_default_declarable_registry())}
    commands.search("algorithms", "slope")
    commands.search("algorithms", "another slope")
    after = {row.name for row in build_tool_declarations(_default_declarable_registry())}
    assert after == before and "native:slope" not in after


def test_normalization_preserves_nested_decisions():
    from trid3nt_harness.tools.tool_arg_normalizer import normalize_args

    decisions = [{"search": "q1", "k": 2, "on": "bed", "values": {"distance": 10},
                  "provenance": {"distance": "stated"}}]
    assert normalize_args("pick", {"decisions": decisions}, commands.pick) == {"decisions": decisions}
