"""A PEST++ run's archived script, the daemon's case store and the published run folder."""

import hashlib
import json
import os
import runpy
import shutil
import subprocess
import sys
from pathlib import Path
import pytest

from trid3nt import case
from trid3nt.store import objects
from trid3nt.runtime import script
from trid3nt.runtime.fill import Fill, production
from trid3nt.runtime.workflow import Deck
from trid3nt_server.server.dispatch.case_script import archive

_ROOT = Path(__file__).resolve().parents[2]
_SUPPORT = _ROOT / "tests/sdk/test_fill_deck.py"
_RUN = "01M833H3N0B90A6M7GJ3HND42S"


@pytest.fixture
def daemon_store(tmp_path):
    """The case folder bound as the object store, as the daemon binds it for a chat turn."""
    root = tmp_path / "chat"
    root.mkdir()
    token = objects.bind_store(objects.FileStore(root))
    yield objects.bound_store()
    objects.reset_store(token)


def test_archive_refuses_a_deck_that_has_not_been_prepared(tmp_path):
    c = case(tmp_path / "scratch")
    workflow = c.model('optimize')._workflow
    capture = script.Capture({}, lambda *args: {})
    assert archive(tmp_path / "chat", capture, Deck(Fill(workflow))) == {"code": "CODEGEN_DECK_MISSING"}
    assert not (tmp_path / "chat").exists()


def test_archived_layer_inputs_keep_the_producers_units(tmp_path, monkeypatch, daemon_store):
    from trid3nt.workspace.lock import Lock
    from trid3nt_server.server.dispatch import case_script

    c = case(daemon_store.root)
    state = Fill(c.model('modflow_water_table')._workflow)
    env = production(state)
    uri = "s3://cache/thickness.tif"
    env.supplied["saturated_thickness"] = uri
    capture = script.Capture({"saturated_thickness": "L4"}, lambda *args: {})
    daemon_store.put_object(Bucket="cache", Key="thickness.tif", Body=b"measured thickness")
    monkeypatch.setattr(case_script, "lookup_layer_for_handle",
                        lambda value: {"uri": value, "units": "m", "quantity": "aquifer_saturated_thickness"})
    values, _, pins = case_script._declarations(Lock(c.root), capture, Deck(state), {})
    held = pins["saturated_thickness"]
    assert values["saturated_thickness"] == {"layer": {
        "uri": "s3://" + held["uri"], "units": "m", "quantity": "aquifer_saturated_thickness",
    }}
    assert held["sha256"] == hashlib.sha256(b"measured thickness").hexdigest()
    assert (c.root / held["uri"]).read_bytes() == b"measured thickness"


def test_reviewed_optimize_script_names_the_native_study_and_pins_its_input(tmp_path, daemon_store):
    from trid3nt_server.server.dispatch.script_child import _handoff

    storage = daemon_store
    storage.put_object(Bucket="cache", Key="mfsim.nam", Body=b"native simulation")
    c = case(tmp_path / "scratch")
    state = Fill(c.model('optimize')._workflow)
    production(state)
    deck = Deck(state, run_id=_RUN, staged={
        "inputs": [{"dest": "mfsim.nam", "gs_uri": "s3://cache/mfsim.nam"}],
    })
    capture = script.Capture({"files": {"mfsim.nam": "s3://cache/mfsim.nam"}, "model": "flow"}, lambda *_: {})
    receipt = archive(daemon_store.root, capture, deck)
    path = capture.path
    assert path.name == "optimize.py"
    assert receipt["uri"] == f"s3://runs/{_RUN}/optimize.py"
    assert "m = c.model('optimize')" in path.read_text()
    lock = json.loads(path.with_name("trid3nt.lock").read_text())
    model = lock["models"]["optimize"]
    assert model["inputs"]["files:mfsim.nam"]["sha256"] == hashlib.sha256(b"native simulation").hexdigest()
    assert (path.parent / model["inputs"]["files:mfsim.nam"]["uri"]).read_bytes() == b"native simulation"
    assert model["deck"]["sha256"] == receipt["deck_sha256"]
    assert _handoff(path, deck, receipt, _RUN, 1)["instruction"]["script"] == "optimize.py"


def test_reviewed_tradeoff_script_names_the_native_study_and_pins_its_input(tmp_path, daemon_store):
    from trid3nt_server.server.dispatch.script_child import _handoff

    storage = daemon_store
    storage.put_object(Bucket="cache", Key="mfsim.nam", Body=b"native simulation")
    c = case(tmp_path / "scratch")
    state = Fill(c.model('tradeoff')._workflow)
    production(state)
    deck = Deck(state, run_id=_RUN, staged={
        "inputs": [{"dest": "mfsim.nam", "gs_uri": "s3://cache/mfsim.nam"}],
    })
    capture = script.Capture({"files": {"mfsim.nam": "s3://cache/mfsim.nam"}, "model": "flow"}, lambda *_: {})
    receipt = archive(daemon_store.root, capture, deck)
    path = capture.path
    assert path.name == "tradeoff.py"
    assert receipt["uri"] == f"s3://runs/{_RUN}/tradeoff.py"
    assert "m = c.model('tradeoff')" in path.read_text()
    lock = json.loads(path.with_name("trid3nt.lock").read_text())
    model = lock["models"]["tradeoff"]
    assert model["inputs"]["files:mfsim.nam"]["sha256"] == hashlib.sha256(b"native simulation").hexdigest()
    assert (path.parent / model["inputs"]["files:mfsim.nam"]["uri"]).read_bytes() == b"native simulation"
    assert model["deck"]["sha256"] == receipt["deck_sha256"]
    assert _handoff(path, deck, receipt, _RUN, 1)["instruction"]["script"] == "tradeoff.py"


def test_a_chat_turn_binds_its_case_folder_as_the_object_store():
    from trid3nt_server.server.dispatch.case_script import bind_case_store
    from trid3nt.workspace.cases import create_case, find_case

    made = create_case("Store case")
    token = bind_case_store(made.case_id)
    try:
        assert objects.bound_store().root == find_case(made.case_id).resolve()
        assert objects.runs_bucket() == "runs"
    finally:
        objects.reset_store(token)
    assert objects.bound_store() is None
    assert bind_case_store("not-a-case") is None
    assert objects.bound_store() is None


def test_an_input_image_of_a_fetch_lands_in_the_bound_case_folder():
    from trid3nt.render import display
    from trid3nt_server.server.dispatch.case_script import bind_case_store
    from trid3nt.workspace.cases import create_case, find_case

    made = create_case("Views case")
    token = bind_case_store(made.case_id)
    try:
        class Painter:
            @staticmethod
            def image(row, root=None):
                return b"png"

        display.register_backend("painter", Painter)
        try:
            assert display.write_input_view({"name": "dem"}) == "s3://data/views/dem.png"
        finally:
            display._BACKENDS.pop("painter")
    finally:
        objects.reset_store(token)
    assert (find_case(made.case_id) / "data" / "views" / "dem.png").read_bytes() == b"png"


def test_a_published_run_folder_holds_its_script_lock_and_pinned_data_and_no_store_is_reached(tmp_path, monkeypatch):
    from trid3nt.store import objects as storage

    root = tmp_path / "chat"
    store = storage.FileStore(root)
    token = storage.bind_store(store)

    def refused(*_):
        raise AssertionError("a daemon run reached the shared object store")

    monkeypatch.setattr(storage, "served_client", refused)
    try:
        values = {"files": {"mfsim.nam": "s3://cache/mfsim.nam"}, "model": "flow"}
        store.put_object(Bucket="cache", Key="mfsim.nam", Body=b"native simulation")
        state = Fill(case(tmp_path / "scratch").model('optimize')._workflow)
        production(state)
        deck = Deck(state, run_id=_RUN, staged={"inputs": [{"dest": "mfsim.nam", "gs_uri": "s3://cache/mfsim.nam"}]})
        receipt = archive(root, script.Capture(values, lambda *args: {}), deck)
    finally:
        storage.reset_store(token)
    run = root / "runs" / _RUN
    assert receipt["uri"] == f"s3://runs/{_RUN}/optimize.py"
    assert storage.FileStore(root).path("runs", f"{_RUN}/optimize.py") == (run / "optimize.py").resolve()
    assert (run / "trid3nt.lock").is_file() and any((run / "data").iterdir())


def test_the_fetches_of_a_turn_are_pinned_in_the_case_and_replay_from_its_run_folder(tmp_path, daemon_store):
    from trid3nt.workspace.case import pinned_files
    from trid3nt.workspace.lock import Lock, request_key
    from trid3nt_contracts.execution import LayerURI
    from trid3nt_server.server.dispatch import case_script

    root = daemon_store.root
    daemon_store.put_object(Bucket="cache", Key="dem.tif", Body=b"surface")
    daemon_store.put_object(Bucket="cache", Key="mfsim.nam", Body=b"native simulation")
    request = {"bbox": [0, 0, 1, 1]}
    layer = LayerURI(layer_id="dem", name="dem", uri="s3://cache/dem.tif", layer_type="raster")
    host = script.Host(root, lambda capture, deck: archive(root, capture, deck))
    capture = script.Capture({"files": {"mfsim.nam": "s3://cache/mfsim.nam"}, "model": "flow"}, host.archive, host=host)
    value = capture.fetch("usgs.three_dep.one_3_arcsec", request, lambda: layer)
    pinned = Path(value.uri).name
    assert value.uri == f"s3://data/{pinned}" and (root / "data" / pinned).read_bytes() == b"surface"
    key = request_key("usgs.three_dep.one_3_arcsec", request)
    assert key in Lock(root).data["fetched"] and capture.fetched == [key]

    state = Fill(case(tmp_path / "scratch").model("optimize")._workflow)
    production(state)
    deck = Deck(state, run_id=_RUN, staged={"inputs": [{"dest": "mfsim.nam", "gs_uri": "s3://cache/mfsim.nam"}]})
    assert archive(root, capture, deck)["uri"] == f"s3://runs/{_RUN}/optimize.py"
    run = root / "runs" / _RUN
    held = Lock(run)
    assert held.data["fetched"][key] == Lock(root).data["fetched"][key]
    assert {name: objects.sha256_of(run / name) for name in pinned_files(held)} == pinned_files(held)
    assert (run / "data" / pinned).read_bytes() == b"surface"

    def refused():
        raise AssertionError("the replay fetched again")

    shutil.copytree(run, tmp_path / "replay")
    assert Lock(tmp_path / "replay").pin("usgs.three_dep.one_3_arcsec", request, refused) == value


def test_publishing_a_run_keeps_the_log_the_run_opened_in_its_folder(tmp_path):
    from trid3nt_server.server.dispatch.case_script import _publish

    draft = tmp_path / "draft"
    (draft / "data").mkdir(parents=True)
    (draft / "case.py").write_text("c = 1\n")
    (draft / "data" / "a.json").write_text("{}")
    destination = tmp_path / "case" / "runs" / _RUN
    destination.mkdir(parents=True)
    (destination / "log.jsonl").write_text("{}\n")
    _publish(draft, destination)
    assert sorted(path.relative_to(destination).as_posix() for path in destination.rglob("*") if path.is_file()) == [
        "case.py", "data/a.json", "log.jsonl"]
    assert not list((tmp_path / "case").glob(".*.publish"))
