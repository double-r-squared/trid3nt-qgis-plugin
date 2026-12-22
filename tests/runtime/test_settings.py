"""The settings layer: one dictionary, three levels, every read journaled.

A setting resolves dictionary default -> the user file -> the run; a run states one the way it states
a body keyword (``settings: NAME``); the fill and the launch journal what they read with its level."""

from __future__ import annotations

import asyncio
import json

import pytest

from trid3nt import settings
from trid3nt.settings import reader
from trid3nt.entries import CATALOGS
from trid3nt.tools import TOOL_REGISTRY
from trid3nt.runtime import fill as fill_mod
from trid3nt.runtime import journal
from trid3nt.runtime.fill import Fill, fill
from trid3nt.runtime.module import SlotRefused
from trid3nt.runtime.workflow import RunResult, Workflow

TEMPLATES = CATALOGS["template"]


def test_every_entry_carries_its_family_default_and_where_the_default_comes_from():
    table = settings.dictionary()
    assert {"FILL_MAX_DISTANCE", "FILL_ALGORITHM", "MERGE_BUFFER_CELLS"} <= set(table)
    assert {slot.rubrique[0] for slot in table.values()} == {
        "bed", "notes", "gate", "render", "mesh", "server", "model", "search", "storage", "transport"}
    for name, slot in table.items():
        assert slot.source, name
        assert slot.desc, name
        assert not slot.is_open, name
        assert slot.check(slot.engine_default) == slot.engine_default
    assert table["FILL_MAX_DISTANCE"].engine_default == 100
    assert "The default is 100 pixels" in table["FILL_MAX_DISTANCE"].source
    assert table["MERGE_BUFFER_CELLS"].engine_default == 0
    assert "by default 0" in table["MERGE_BUFFER_CELLS"].source
    retention = table["RETENTION"]
    assert retention.engine_default == 1
    assert [retention.check(mode) for mode in (0, 1, 2)] == [0, 1, 2]
    for mode in (-1, 3):
        with pytest.raises(SlotRefused):
            retention.check(mode)


def test_describe_keywords_serves_the_dictionary_with_its_source():
    from trid3nt.tools.meta.describe_keywords.describe_keywords import describe_keywords

    found = describe_keywords(module="settings", query="how far a fill searches")
    top = found["matches"][0]["keywords"][0]
    assert top["keyword"] == "FILL_MAX_DISTANCE"
    assert top["engine_default"] == 100 and top["unit"] == "px" and "gdal.org" in top["source"]


def test_a_value_resolves_default_then_user_then_run(user_settings):
    assert settings.resolve("fill_max_distance") == (100, "default")
    user_settings(FILL_MAX_DISTANCE=250)
    assert settings.resolve("FILL_MAX_DISTANCE") == (250, "user")
    token = settings.bind_run({"FILL_MAX_DISTANCE": 40})
    try:
        assert settings.resolve("FILL_MAX_DISTANCE") == (40, "run")
    finally:
        settings.reset_run(token)
    assert settings.resolve("FILL_MAX_DISTANCE") == (250, "user")


def test_a_real_setting_read_is_a_float_and_an_unknown_name_offers_the_nearest():
    assert isinstance(settings.setting("FETCH_MARGIN"), float)
    with pytest.raises(SlotRefused, match="FILL_MAX_DISTANCE"):
        settings.setting("FILL_MAX_DISTANC")


def test_the_user_file_is_written_whole_held_to_its_range_and_reset_by_none(user_settings):
    user_settings(MODEL_PROVIDER=None)
    path = settings.write_user("FILL_MAX_DISTANCE", 300)
    assert json.loads(path.read_text()) == {"FILL_MAX_DISTANCE": 300}
    with pytest.raises(SlotRefused):
        settings.write_user("FILL_MAX_DISTANCE", 0)
    with pytest.raises(SlotRefused):
        settings.write_user("SAMPLE_INTERP", "kriging")
    with pytest.raises(SlotRefused):
        settings.write_user("FILL_MAX_DISTANCE", 2.5)
    assert json.loads(path.read_text()) == {"FILL_MAX_DISTANCE": 300}
    settings.write_user("FILL_MAX_DISTANCE", None)
    assert json.loads(path.read_text()) == {}


def test_a_user_file_that_is_not_a_mapping_refuses_by_name(user_settings):
    reader.user_file().write_text("[1]")
    with pytest.raises(settings.SettingsFileError, match="mapping"):
        settings.setting("FILL_MAX_DISTANCE")


def test_a_run_states_a_setting_under_the_settings_body():
    stated, refused, rest = settings.split_keywords({
        "settings: FILL_MAX_DISTANCE": 200, "settings: SAMPLE_INTERP": "kriging",
        "settings: NOPE": 1, "LAW OF BOTTOM FRICTION": 4})
    assert stated == {"FILL_MAX_DISTANCE": 200}
    assert set(refused) == {"settings: SAMPLE_INTERP", "settings: NOPE"}
    assert rest == {"LAW OF BOTTOM FRICTION": 4}


def test_a_read_is_journaled_with_the_level_it_resolved_at(user_settings):
    user_settings(MERGE_BUFFER_CELLS=5)
    token = journal.bind_settings()
    run = settings.bind_run({"FETCH_MARGIN": 0.5})
    try:
        settings.setting("MERGE_BUFFER_CELLS")
        settings.setting("FETCH_MARGIN")
        settings.setting("MERGE_RESAMPLING")
    finally:
        settings.reset_run(run)
    read = journal.drain_settings(token)
    assert {k: v["level"] for k, v in read.items()} == {
        "MERGE_BUFFER_CELLS": "user", "FETCH_MARGIN": "run", "MERGE_RESAMPLING": "default"}
    assert read["MERGE_BUFFER_CELLS"]["value"] == 5


def test_the_record_lists_the_settings_the_run_read():
    from types import SimpleNamespace

    rec = journal.build_record(
        run_id="R", engine="telemac", module="telemac2d", inputs={},
        result=SimpleNamespace(mesh_size_m=1.0), wall_seconds=1.0, origin="headless", notes=[],
        settings={"FILL_MAX_DISTANCE": {"value": 200, "level": "run"}})
    assert rec["settings"] == [{"name": "FILL_MAX_DISTANCE", "value": 200, "level": "run"}]


def test_a_keyword_run_states_a_setting_and_the_run_journals_it_read(monkeypatch, user_settings):
    user_settings(AUTO=True)
    """The fill and the launch each read what they read; the run holds both, at the level the run stated."""
    async def _produce(env, decl):
        settings.setting("SAMPLE_INTERP")
        return decl.name

    async def _launch(self, state):
        settings.setting("FILL_MAX_DISTANCE")
        settings.setting("FETCH_MARGIN")
        return RunResult(value=None)

    monkeypatch.setattr(fill_mod, "_produce", _produce)
    wf = TEMPLATES["telemac_ice_cover"].fn.workflow
    monkeypatch.setattr(type(wf), "prepare", Workflow.prepare)
    monkeypatch.setattr(type(wf), "solve", Workflow.solve)
    monkeypatch.setattr(type(wf), "launch", _launch)
    state = asyncio.run(fill(Fill(workflow=wf), {
        "seed": [0.5, 0.5], "event_time": "2024-06-01T00:00:00Z",
        "keywords": {"settings: FILL_MAX_DISTANCE": 200}}))
    run = asyncio.run(wf._launched(state))
    assert state.settings == {"FILL_MAX_DISTANCE": 200}
    assert run.settings["FILL_MAX_DISTANCE"] == {"value": 200, "level": "run"}
    assert run.settings["FETCH_MARGIN"]["level"] == "default"
    assert state.settings_read["SAMPLE_INTERP"]["level"] == "default"


def test_a_setting_stated_out_of_range_is_a_refused_keyword_not_a_run(user_settings):
    user_settings(AUTO=True)
    wf = TEMPLATES["telemac_ice_cover"].fn.workflow
    state = asyncio.run(fill(Fill(workflow=wf), {
        "seed": [0.5, 0.5], "event_time": "2024-06-01T00:00:00Z",
        "keywords": {"settings: FILL_MAX_DISTANCE": 0}}))
    verdict = state.inputs["settings: FILL_MAX_DISTANCE"]
    assert verdict.code == "KEYWORD_REFUSED" and "FILL_MAX_DISTANCE" in verdict.reason
    assert not state.ready


def test_auto_defaults_off_and_the_person_sets_it_at_user_level(user_settings):
    assert settings.resolve("AUTO") == (False, "default")
    user_settings(AUTO=True)
    assert settings.resolve("AUTO") == (True, "user")
    with pytest.raises(SlotRefused):
        settings.typed(settings.entry("AUTO"), "sometimes")


def test_a_run_cannot_state_auto_on_a_call_or_bind_it_to_a_session(user_settings):
    stated, refused, rest = settings.split_keywords({"settings: AUTO": True, "X": 1})
    assert stated == {} and rest == {"X": 1}
    assert "person's own setting" in refused["settings: AUTO"]
    with pytest.raises(SlotRefused, match="person's own setting"):
        settings.state_session_run("s1", "AUTO", True)
    assert settings.resolve("AUTO") == (False, "default")


def test_set_config_refuses_auto_for_a_run_before_any_card_opens():
    with pytest.raises(SlotRefused, match="person's own setting"):
        asyncio.run(TOOL_REGISTRY["set_config"].fn(name="AUTO", value=True, scope="run"))
