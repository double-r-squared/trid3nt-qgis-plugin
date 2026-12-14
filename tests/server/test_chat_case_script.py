"""A reviewed daemon deck and its replay pair use the same bytes."""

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


@pytest.mark.asyncio
@pytest.mark.parametrize("stale", [False, True])
async def test_template_card_expands_the_exact_offered_rank(tmp_path, monkeypatch, stale):
    from types import SimpleNamespace

    from trid3nt.assist import retrieval
    from trid3nt.errors import DeclarationError
    from trid3nt.inputs import review
    from trid3nt_server.server.dispatch import case_script, emitter

    root = tmp_path / "chosen-case"
    root.mkdir()
    path = root / "case.py"
    monkeypatch.setattr(case_script, "case_root", lambda _: root)

    async def approve(**kwargs):
        assert [option.value for option in kwargs["param_sheet"].rows[0].options] == [
            "telemac_rain_on_grid", "telemac2d"]
        if stale:
            path.write_text("# an intervening user edit\n")
        return review.ReviewOutcome(True, [], {"template": "telemac2d"})

    def rerank(*args):
        pytest.fail("The submitted choice must use its original candidate order.")

    async def invoke(_ws, _state, entry, params):
        assert entry.metadata.name == "telemac2d" and not params
        assert "m = c.model('telemac2d'" in path.read_text()
        assert "# rank 2 of 2 for 'flow': native flow" in path.read_text()
        return "approved"

    monkeypatch.setattr(review, "gate_input_review", approve)
    monkeypatch.setattr(retrieval, "rank_entries", rerank)
    monkeypatch.setattr(emitter, "_invoke_entry", invoke)
    state = SimpleNamespace(emitter=None, current_turn_case_id=None, active_case_id=None)
    results = {"results": [
        {"kind": "template", "entry": "telemac_rain_on_grid", "description_snippet": "rain"},
        {"kind": "template", "entry": "telemac2d", "description_snippet": "native flow"},
    ]}
    if stale:
        with pytest.raises(DeclarationError) as rejected:
            await case_script.review_template_choice(None, state, "flow", results)
        assert rejected.value.error_code == "CASE_SCRIPT_CHANGED"
        assert path.read_text() == "# an intervening user edit\n"
    else:
        assert await case_script.review_template_choice(None, state, "flow", results) == ("telemac2d", "approved")


def test_a_run_folder_replays_in_plain_python_with_no_store(tmp_path, daemon_store):
    values = dict(runpy.run_path(str(_SUPPORT))["_ZERO_FETCH"])
    root = daemon_store.root
    daemon_store.put_object(Bucket="cache", Key="deck.cas", Body=b"FRICTION 35")
    c = case(tmp_path / "scratch")
    workflow = c.model('telemac_dye_release')._workflow
    state = Fill(workflow)
    production(state)
    deck = Deck(state, run_id=_RUN, staged={"inputs": [{"dest": "deck.cas", "gs_uri": "s3://cache/deck.cas"}]})
    capture = script.Capture(values, lambda *args: {})
    capture.keywords["FRICTION_COEFFICIENT"] = 35
    receipt = archive(root, capture, deck)
    assert receipt["code"] == "CODEGEN_LINE_CHECKED"
    assert not (root / "case.py").exists()
    assert not (root / "trid3nt.lock").exists()
    version, = (root / "versions").glob("*.lock")
    assert len(version.stem) == 64
    first_script = root / "runs" / _RUN / "case.py"
    assert "m.FRICTION_COEFFICIENT = 35" in first_script.read_text()
    assert "pack()" not in first_script.read_text()
    held = json.loads((root / "runs" / _RUN / "trid3nt.lock").read_text())
    assert "served" not in held and "remote_files" not in held
    (root / "case.py").write_text("# user kept this version\n")
    next_id = "01M833H3N0B90A6M7GJ3HND42T"
    next_deck = Deck(state, run_id=next_id, staged=deck.staged)
    assert archive(root, capture, next_deck)["code"] == "CODEGEN_LINE_CHECKED"
    assert (root / "case.py").read_text() == "# user kept this version\n"
    assert first_script.read_text() == (root / "runs" / next_id / "case.py").read_text()

    target = tmp_path / "standalone"
    shutil.copytree(root / "runs" / _RUN, target)
    bootstrap = tmp_path / "python"
    bootstrap.mkdir()
    (bootstrap / "sitecustomize.py").write_text(
        "import runpy, sys, pytest\n"
        "sys.modules['trid3nt_harness'] = None\n"
        "sys.modules['trid3nt_server'] = None\n"
        "from trid3nt.store import objects\n"
        "def refused(*_):\n"
        "    raise AssertionError('a replay of a run folder reached the shared object store')\n"
        "objects.served_client = refused\n"
        f"runpy.run_path({str(_SUPPORT)!r})['_stubbed'](pytest.MonkeyPatch())\n"
    )
    env = {**os.environ, "PYTHONPATH": os.pathsep.join((str(bootstrap), str(_ROOT)))}
    done = subprocess.run([sys.executable, "case.py"], cwd=target, env=env, text=True, capture_output=True)
    assert done.returncode == 0, done.stderr
    replay = json.loads((target / "trid3nt.lock").read_text())["models"]["telemac_dye_release"]["deck"]
    assert replay["files"]["deck.cas"] == hashlib.sha256(b"FRICTION 35").hexdigest()
    assert replay["sha256"] == receipt["deck_sha256"]


def test_archive_refuses_a_deck_that_has_not_been_prepared(tmp_path):
    c = case(tmp_path / "scratch")
    workflow = c.model('telemac_dye_release')._workflow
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


def test_point_probe_replays_as_the_existing_point_kind_and_pinned_banks(tmp_path, daemon_store):
    import asyncio

    from trid3nt.inputs.domain import domain, kind_under, place_kind
    from trid3nt.inputs.point import Point, point
    from trid3nt.workspace.lock import Lock
    from trid3nt.runtime.fill import SourceRequest
    from trid3nt_server.server.dispatch.case_script import _declarations

    store = daemon_store
    fixtures = _ROOT / "tests" / "fixtures"
    banks = fixtures / "nhd_water_surface" / "missouri_release_7_5km.fgb"
    centerline = str(fixtures / "nhdplus_nldi" / "missouri_release_dm_7km.fgb")
    store.put_object(Bucket="cache", Key="banks.fgb", Body=banks.read_bytes())
    model = case(store.root).model('telemac_dye_release')
    state = Fill(model._workflow)
    env = production(state)
    coordinates = (-95.921233757, 41.257659140)
    env.run["release"] = Point(*coordinates)
    active = script.Capture({"release": list(coordinates)}, lambda *args: {})
    active.seeds["release"] = kind_under(str(banks), env.run["release"])
    active.banks = "s3://cache/banks.fgb"
    lock = Lock(store.root)
    choices = {name: (SourceRequest("usgs.nhdplus_hr.nhdarea.features", 1, 1, {}),)
               for name in ("domain_water", "domain_banks")}
    values, replay_choices, inputs = _declarations(lock, active, Deck(state), choices)
    seed = asyncio.run(point(values["release"]))
    assert place_kind(seed) == "flowline"
    assert (seed.lon, seed.lat) == (env.run["release"].lon, env.run["release"].lat)
    assert not replay_choices
    assert values["banks"]["layer"] == "s3://" + inputs["banks"]["uri"]
    pinned = lock.local(inputs["banks"]["uri"])
    assert pinned.read_bytes() == banks.read_bytes()
    original = domain(centerline, banks=str(banks), near=coordinates, span_km=7.0, above_m=60.0)
    replayed = domain(centerline, banks=str(pinned), near=(seed.lon, seed.lat), span_km=7.0, above_m=60.0)
    assert replayed.geometry == original.geometry
    assert replayed.runs == original.runs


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


@pytest.mark.parametrize("changed", [None, "script", "lock", "deck"])
def test_same_script_fill_reviews_changes_before_archiving(tmp_path, monkeypatch, daemon_store, changed):
    import asyncio

    from trid3nt.inputs import review
    from trid3nt_server.server.dispatch import case_script

    support = runpy.run_path(str(_SUPPORT))
    support["_stubbed"](monkeypatch)
    values = dict(support["_ZERO_FETCH"])
    store = daemon_store
    root = store.root
    host = script.Host(root, case_script._declarations, lambda capture, deck: archive(root, capture, deck))
    monkeypatch.setattr(script, "_HOST", lambda: host)
    diffs = []

    async def answer(**request):
        for _round in range(3):
            card = await request["present"]()
            diffs.append(card.script_diff)
            assert not [item for item in store.list_objects_v2(Bucket="runs").get("Contents", ())
                        if item["Key"].endswith(("/case.py", "/trid3nt.lock"))]
            if len(diffs) == 1:
                await request["apply_revision"]({"FRICTION_COEFFICIENT": 35})
                continue
            if len(diffs) == 2 and changed == "script":
                with (root / "case.py").open("a") as source:
                    source.write("# external edit\n")
            if len(diffs) == 2 and changed == "lock":
                with (root / "trid3nt.lock").open("a") as lock:
                    lock.write("\n")
            if len(diffs) == 2 and changed == "deck":
                keys = store.list_objects_v2(Bucket="cache", Prefix="telemac/")["Contents"]
                key = max(item["Key"] for item in keys if item["Key"].endswith("/deck.cas"))
                store.put_object(Bucket="cache", Key=key, Body=b"changed after review")
            if not await request["blocked"]():
                return review.ReviewOutcome(proceed=True, entries=[], params={})
        pytest.fail("The revised or rebuilt case was never ready.")

    async def run(path, deck, receipt):
        source = path.read_bytes()
        assert source == (root / "case.py").read_bytes()
        assert hashlib.sha256(source).hexdigest() == receipt["script_sha256"]
        assert b"m.FRICTION_COEFFICIENT = 35" in source
        assert receipt["deck_sha256"] == json.loads((root / "trid3nt.lock").read_bytes())["models"][
            "telemac_dye_release"]["deck"]["sha256"]
        model_source = runpy.run_path(str(path))["m"]
        assert model_source.version == receipt["model_version"]
        return script.Executed("solved")

    monkeypatch.setattr(review, "gate_input_review", answer)
    monkeypatch.setattr(review, "no_session", lambda *_: None)
    monkeypatch.setattr(script, "_RUN", run)
    workflow = case(tmp_path / "recipe").model('telemac_dye_release')._workflow
    assert asyncio.run(workflow.run(values)) == "solved"
    assert diffs[0].startswith("--- recipe\n+++ case.py\n")
    assert diffs[1].startswith("--- case.py\n+++ case.py\n")
    assert "+m.FRICTION_COEFFICIENT = 35" in diffs[1]
    assert "+m.bed = 4.0" in diffs[0]
    assert "FILL_ALGORITHM" not in diffs[0]
    assert len(diffs) == (2 if changed is None else 3)
    other = case(tmp_path / "other").model('modflow_water_table')._workflow
    result = asyncio.run(other.run({}))
    assert result["error_code"] == "CASE_MODEL_CONFLICT"
    assert "new case" in result["error_message"]


@pytest.mark.asyncio
async def test_coverage_choice_is_expanded_before_the_deck_is_reviewed(tmp_path, monkeypatch, daemon_store):
    from tests.sdk.test_coverage import _DYE, _spotty
    from tests.sdk.test_fill_deck import _stubbed
    from trid3nt.inputs import review
    from trid3nt.runtime import fill
    from trid3nt_contracts.execution import LayerURI
    from trid3nt_server.server.dispatch import case_script

    _stubbed(monkeypatch)
    root = daemon_store.root
    source = root / "case.py"
    source.write_text("from pathlib import Path\nfrom trid3nt import case, find\n"
                      "c = case(Path(__file__).parent, strict=True)\n"
                      f"m = c.model('telemac_dye_release', **{_DYE!r})\n"
                      "m.bed = find('terrain').fetch('usgs.three_dep.one_3_arcsec')  # survey\n")
    raster = _spotty(tmp_path / "survey.tif")
    seen = []

    async def fetch(*_args):
        return LayerURI(layer_id="survey", name="survey", uri=raster, layer_type="raster",
                        units="m", vertical_datum="NAVD88")

    async def answer(**kwargs):
        if kwargs.get("param_sheet") is not None:
            assert not seen
            assert ".pipe(" not in source.read_text()
            options = kwargs["param_sheet"].rows[0].options
            selected, = [option.value for option in options if "Interpolate" in option.label]
            seen.append("coverage")
            return review.ReviewOutcome(True, [], {"coverage": selected})
        card = await kwargs["present"]()
        assert seen == ["coverage"]
        assert "from settings: FILL_MAX_DISTANCE" in card.script_diff
        assert not await kwargs["blocked"]()
        seen.append("deck")
        return review.ReviewOutcome(True, [], {})

    async def run(path, _deck, receipt):
        assert seen == ["coverage", "deck"]
        body = source.read_bytes()
        assert path.read_bytes() == body
        assert hashlib.sha256(body).hexdigest() == receipt["script_sha256"]
        assert b".pipe(_trid3nt_interpolate_surface" in body and b"# survey" in body
        from trid3nt.workspace.case import pinned_files
        from trid3nt.workspace.link_lock import kept_files
        from trid3nt.workspace.lock import Lock
        held = Lock(path.parent)
        assert kept_files(held.data) and "served" not in held.data and "remote_files" not in held.data
        assert {name: objects.sha256_of(path.parent / name) for name in pinned_files(held)} == pinned_files(held)
        return script.Executed("solved")

    monkeypatch.setattr(fill, "_chain_fetch", fetch)
    monkeypatch.setattr(review, "gate_input_review", answer)
    monkeypatch.setattr(review, "no_session", lambda *_: None)
    host = script.Host(root, case_script._declarations, lambda capture, deck: archive(root, capture, deck))
    monkeypatch.setattr(script, "_HOST", lambda: host)
    monkeypatch.setattr(script, "_RUN", run)
    workflow = case(tmp_path / "recipe").model("telemac_dye_release")._workflow
    assert await workflow.run({}) == "solved"


def test_a_published_run_folder_holds_its_script_lock_and_pinned_data_and_no_store_is_reached(tmp_path, monkeypatch):
    from trid3nt.store import objects as storage

    root = tmp_path / "chat"
    store = storage.FileStore(root)
    token = storage.bind_store(store)

    def refused(*_):
        raise AssertionError("a daemon run reached the shared object store")

    monkeypatch.setattr(storage, "served_client", refused)
    try:
        values = dict(runpy.run_path(str(_SUPPORT))["_ZERO_FETCH"])
        store.put_object(Bucket="cache", Key="deck.cas", Body=b"FRICTION 35")
        state = Fill(case(tmp_path / "scratch").model('telemac_dye_release')._workflow)
        production(state)
        deck = Deck(state, run_id=_RUN, staged={"inputs": [{"dest": "deck.cas", "gs_uri": "s3://cache/deck.cas"}]})
        receipt = archive(root, script.Capture(values, lambda *args: {}), deck)
    finally:
        storage.reset_store(token)
    run = root / "runs" / _RUN
    assert receipt["uri"] == f"s3://runs/{_RUN}/case.py"
    assert storage.FileStore(root).path("runs", f"{_RUN}/case.py") == (run / "case.py").resolve()
    assert (run / "trid3nt.lock").is_file() and any((run / "data").iterdir())


def test_the_fetches_of_a_turn_are_pinned_in_the_case_and_replay_from_its_run_folder(tmp_path, daemon_store):
    from trid3nt.workspace.case import pinned_files
    from trid3nt.workspace.lock import Lock, request_key
    from trid3nt_contracts.execution import LayerURI
    from trid3nt_server.server.dispatch import case_script

    root = daemon_store.root
    daemon_store.put_object(Bucket="cache", Key="dem.tif", Body=b"surface")
    daemon_store.put_object(Bucket="cache", Key="deck.cas", Body=b"FRICTION 35")
    request = {"bbox": [0, 0, 1, 1]}
    layer = LayerURI(layer_id="dem", name="dem", uri="s3://cache/dem.tif", layer_type="raster")
    host = script.Host(root, case_script._declarations, lambda capture, deck: archive(root, capture, deck))
    capture = script.Capture(dict(runpy.run_path(str(_SUPPORT))["_ZERO_FETCH"]), host.archive, host=host)
    value = capture.fetch("usgs.three_dep.one_3_arcsec", request, lambda: layer)
    pinned = Path(value.uri).name
    assert value.uri == f"s3://data/{pinned}" and (root / "data" / pinned).read_bytes() == b"surface"
    key = request_key("usgs.three_dep.one_3_arcsec", request)
    assert key in Lock(root).data["fetched"] and capture.fetched == [key]

    state = Fill(case(tmp_path / "scratch").model("telemac_dye_release")._workflow)
    production(state)
    deck = Deck(state, run_id=_RUN, staged={"inputs": [{"dest": "deck.cas", "gs_uri": "s3://cache/deck.cas"}]})
    assert archive(root, capture, deck)["code"] == "CODEGEN_LINE_CHECKED"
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
