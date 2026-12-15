"""Chat `run` and `wait` start from the case.py on disk: one gate, a run id back, a Result text from wait."""

import asyncio
import hashlib
import json
import runpy
from pathlib import Path

import pytest

from trid3nt.errors import DeclarationError
from trid3nt.inputs import review
from trid3nt.runtime import script
from trid3nt.store import objects
from trid3nt_server.server.dispatch import case_run, script_child

_SUPPORT = Path(__file__).resolve().parents[1] / "sdk" / "test_fill_deck.py"
_OUTPUTS = [{"name": "Depth", "layer_type": "raster", "layer_id": "L1"}]


@pytest.fixture
def chat(tmp_path, monkeypatch):
    """A bound case folder holding a plannable case.py, and a child runner that records what it was started with."""
    support = runpy.run_path(str(_SUPPORT))
    root = tmp_path / "chat"
    root.mkdir()
    token = objects.bind_store(objects.FileStore(root))
    support["_planned"](monkeypatch)
    monkeypatch.setattr(case_run, "_root", lambda: root)
    monkeypatch.setattr(review, "no_session", lambda *_: None)
    (root / "case.py").write_text(
        "from pathlib import Path\nfrom trid3nt import case\n"
        "c = case(Path(__file__).parent, strict=True)\n"
        f"m = c.model('telemac_dye_release', **{support['_ZERO_FETCH']!r})\n"
        "m.run()\n")
    started = []

    async def child(path, deck, receipt):
        started.append((path, deck, receipt))
        return script.Executed("solved", {"outputs": _OUTPUTS})

    monkeypatch.setattr(script_child, "run", child)
    monkeypatch.setattr(case_run, "_RUNS", {})
    yield root, started
    objects.reset_store(token)


def _answering(monkeypatch, show):
    monkeypatch.setattr(review, "_HOST", {"show": show})


@pytest.mark.parametrize("changed", [None, "script", "lock", "deck"])
@pytest.mark.asyncio
async def test_run_asks_once_over_the_planned_case_and_a_change_under_it_asks_again(chat, monkeypatch, changed):
    root, started = chat
    store = objects.bound_store()
    asked = []

    async def show(question, options, warnings):
        asked.append((question, options))
        assert not [item for item in store.list_objects_v2(Bucket="runs").get("Contents", ())
                    if item["Key"].endswith(("/case.py", "/trid3nt.lock"))]
        if len(asked) == 1 and changed == "script":
            with (root / "case.py").open("a") as source:
                source.write("# external edit\n")
        if len(asked) == 1 and changed == "lock":
            with (root / "trid3nt.lock").open("a") as lock:
                lock.write("\n")
        if len(asked) == 1 and changed == "deck":
            keys = store.list_objects_v2(Bucket="cache", Prefix="telemac/")["Contents"]
            key = max(item["Key"] for item in keys if item["Key"].endswith("/deck.cas"))
            store.put_object(Bucket="cache", Key=key, Body=b"changed after review")
        return "yes"

    _answering(monkeypatch, show)
    text = await case_run._start()
    await asyncio.sleep(0)
    (path, deck, receipt), = started
    assert deck.run_id in text and "wait" in text
    assert len(asked) == (1 if changed is None else 2)
    assert all(question.startswith("Run telemac_dye_release?") and options == ("yes", "no")
               for question, options in asked)
    assert "mesh_resolution_m = 40.0" in asked[0][0]
    body = path.read_bytes()
    assert body == (root / "case.py").read_bytes()
    assert hashlib.sha256(body).hexdigest() == receipt["script_sha256"]
    assert receipt["deck_sha256"] == json.loads((root / "trid3nt.lock").read_bytes())["models"][
        "telemac_dye_release"]["deck"]["sha256"]
    assert path.parent == root / "runs" / deck.run_id


@pytest.mark.asyncio
async def test_auto_answers_the_run_gate_yes(chat, monkeypatch):
    _, started = chat

    async def show(*_):
        raise AssertionError("AUTO asked a person")

    _answering(monkeypatch, show)
    monkeypatch.setattr(review, "resolve_input_gate_mode", lambda: "auto")
    await case_run._start()
    await asyncio.sleep(0)
    assert len(started) == 1


@pytest.mark.asyncio
async def test_a_no_starts_nothing_and_publishes_no_run_script(chat, monkeypatch):
    root, started = chat

    async def show(*_):
        return "no"

    _answering(monkeypatch, show)
    with pytest.raises(DeclarationError) as declined:
        await case_run._start()
    assert declined.value.error_code == "USER_INPUT_CANCELLED"
    assert not started and not list(root.glob("runs/*/case.py"))


@pytest.mark.asyncio
async def test_a_plan_with_an_open_slot_refuses_with_its_checklist(chat, monkeypatch):
    root, started = chat
    (root / "case.py").write_text(
        "from pathlib import Path\nfrom trid3nt import case\n"
        "c = case(Path(__file__).parent, strict=True)\n"
        "m = c.model('telemac_dye_release')\nm.run()\n")
    with pytest.raises(DeclarationError) as refused:
        await case_run._start()
    assert refused.value.error_code and "Form ready=False" in str(refused.value)
    assert not started


@pytest.mark.asyncio
async def test_a_case_with_no_case_py_refuses(chat):
    root, started = chat
    (root / "case.py").unlink()
    with pytest.raises(DeclarationError) as refused:
        await case_run._start()
    assert refused.value.error_code == "CASE_SCRIPT_REQUIRED" and not started


@pytest.mark.asyncio
async def test_wait_returns_the_result_text_of_the_finished_run(chat, monkeypatch):
    _, started = chat

    async def show(*_):
        return "yes"

    _answering(monkeypatch, show)
    run_id = (await case_run._start()).split()[1]
    text = await case_run.wait_case(run_id)
    assert text.splitlines() == [f"Run {run_id} complete.", "- Depth (raster) handle L1"]
    assert run_id not in case_run._RUNS
    with pytest.raises(DeclarationError) as unknown:
        await case_run.wait_case(run_id)
    assert unknown.value.error_code == "RUN_NOT_FOUND"


@pytest.mark.asyncio
async def test_wait_surfaces_a_refused_run_as_its_typed_error(chat, monkeypatch):
    async def show(*_):
        return "yes"

    async def refuse(*_):
        raise DeclarationError("The solver refused the deck.", error_code="TELEMAC_STUB_REFUSED")

    _answering(monkeypatch, show)
    monkeypatch.setattr(script_child, "run", refuse)
    run_id = (await case_run._start()).split()[1]
    with pytest.raises(DeclarationError) as refused:
        await case_run.wait_case(run_id)
    assert refused.value.error_code == "TELEMAC_STUB_REFUSED" and run_id not in case_run._RUNS


@pytest.mark.asyncio
async def test_cancelling_the_wait_stops_the_run_cleanly(chat, monkeypatch):
    ended = []

    async def show(*_):
        return "yes"

    async def endless(*_):
        try:
            await asyncio.Future()
        except asyncio.CancelledError:
            ended.append("cancelled")
            raise

    _answering(monkeypatch, show)
    monkeypatch.setattr(script_child, "run", endless)
    run_id = (await case_run._start()).split()[1]
    waiting = asyncio.create_task(case_run.wait_case(run_id))
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    waiting.cancel()
    with pytest.raises(asyncio.CancelledError):
        await waiting
    assert ended == ["cancelled"] and run_id not in case_run._RUNS


@pytest.mark.asyncio
async def test_a_chat_template_call_is_refused_in_favour_of_the_case_file(chat, tmp_path, monkeypatch):
    from trid3nt import case

    host = script.Host(tmp_path, lambda capture, deck: {})
    monkeypatch.setattr(script, "_HOST", lambda: host)
    workflow = case(tmp_path / "recipe").model("telemac_dye_release")._workflow
    result = await workflow.run({})
    assert result["error_code"] == "CASE_SCRIPT_REQUIRED" and "call run" in result["error_message"]
