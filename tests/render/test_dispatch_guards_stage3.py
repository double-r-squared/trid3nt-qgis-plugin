"""Dispatch-guard hardening: each guard fires, does not over-fire, and can be off.

A string arg failing a ``Literal`` schema is fuzzy-corrected above a cutoff and
left to the typed-error path below it. After a geocode, a call whose bbox
intersects neither the geocoded bbox nor the active AOI gets an advisory warning
that never blocks. The fetch reuse short-circuit has a kill-switch."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Literal
from unittest.mock import patch

import pytest

from trid3nt_server import server as agent_server
from trid3nt import tools as agent_tools
from trid3nt_harness.model.adapters.model_selection import ModelSettings
from trid3nt_harness.tools.tool_arg_normalizer import (
    fuzzy_correct_enum_args,
    normalize_args,
)
from trid3nt.tools import RegisteredTool
from trid3nt.render.uri_registry import reset_uri_registries_for_tests
from trid3nt_contracts import new_ulid
from trid3nt_contracts.execution import LayerURI
from trid3nt_contracts.tool_registry import AtomicToolMetadata




def _enum_fn(
    style: Literal["flood_depth", "ndvi", "truecolor"],
    mode: Literal["fast", "full"] | None = None,
    bbox: list | None = None,
):
    """Stub tool fn with Literal params for the normalizer tests."""


def test_enum_fuzzy_fires_on_near_miss(monkeypatch):
    monkeypatch.delenv("TRID3NT_ENUM_FUZZY", raising=False)
    out = normalize_args(
        "stub_tool", {"style": "truecolour", "bbox": [0, 0, 1, 1]}, _enum_fn
    )
    assert out["style"] == "truecolor"
    assert out["bbox"] == [0, 0, 1, 1]


def test_enum_fuzzy_fires_on_case_and_separator(monkeypatch):
    monkeypatch.delenv("TRID3NT_ENUM_FUZZY", raising=False)
    out = normalize_args("stub_tool", {"style": "Flood-Depth"}, _enum_fn)
    assert out["style"] == "flood_depth"
    out = normalize_args("stub_tool", {"mode": "FULL"}, _enum_fn)
    assert out["mode"] == "full"


def test_enum_fuzzy_no_fire_below_cutoff(monkeypatch):
    """A genuinely-wrong value stays put -- the tool's typed error owns it."""
    monkeypatch.delenv("TRID3NT_ENUM_FUZZY", raising=False)
    out = normalize_args(
        "stub_tool", {"style": "population_density"}, _enum_fn
    )
    assert out["style"] == "population_density"


def test_enum_fuzzy_no_fire_on_exact_value(monkeypatch):
    monkeypatch.delenv("TRID3NT_ENUM_FUZZY", raising=False)
    out = normalize_args("stub_tool", {"style": "ndvi"}, _enum_fn)
    assert out["style"] == "ndvi"


def test_enum_fuzzy_kill_switch(monkeypatch):
    monkeypatch.setenv("TRID3NT_ENUM_FUZZY", "0")
    out = normalize_args("stub_tool", {"style": "truecolour"}, _enum_fn)
    assert out["style"] == "truecolour"


def test_enum_fuzzy_ignores_non_literal_params(monkeypatch):
    monkeypatch.delenv("TRID3NT_ENUM_FUZZY", raising=False)
    # bbox has no Literal choices -- untouched even though it's a string.
    out = fuzzy_correct_enum_args("stub_tool", {"bbox": "0,0,1,1"}, _enum_fn)
    assert out["bbox"] == "0,0,1,1"



_GEOCODED = [-82.6, 27.9, -82.3, 28.1]  # Tampa-ish


def test_drift_note_fires_on_disjoint_bbox():
    note = agent_server._geocode_drift_note(
        {"bbox": [10.0, 45.0, 11.0, 46.0]}, _GEOCODED, None
    )
    assert note is not None and "WARNING" in note


def test_drift_note_no_fire_on_intersecting_bbox():
    note = agent_server._geocode_drift_note(
        {"bbox": [-82.5, 27.95, -82.4, 28.05]}, _GEOCODED, None
    )
    assert note is None


def test_drift_note_no_fire_when_active_aoi_covers():
    # Disjoint from the geocode bbox but inside the user's drawn AOI -> OK.
    note = agent_server._geocode_drift_note(
        {"bbox": [10.0, 45.0, 11.0, 46.0]},
        _GEOCODED,
        [9.0, 44.0, 12.0, 47.0],
    )
    assert note is None


def test_drift_note_no_fire_without_bbox_arg():
    assert agent_server._geocode_drift_note({"query": "x"}, _GEOCODED, None) is None
    assert agent_server._geocode_drift_note(None, _GEOCODED, None) is None




@dataclass
class _FakeSocket:
    sent: list = field(default_factory=list)

    async def send(self, msg: str) -> None:
        try:
            self.sent.append(json.loads(msg))
        except (json.JSONDecodeError, TypeError):
            self.sent.append(msg)


def _make_fake_chunk_with_function_call(name: str, args: dict, call_id: str):
    return {"tool_call": {"name": name, "args": args, "call_id": call_id}}


def _make_fake_chunk_with_text(text: str):
    return {"text": text}


def _settings() -> ModelSettings:
    return ModelSettings(
        model="qwen3:8b"
    )


async def _drive_geocode_then_fetch(fake_llm, fetch_bbox: list) -> list:
    """Round 1 geocodes, round 2 fetches with ``fetch_bbox``, round 3 narrates.

    Returns the contents list handed to the model so the fetch's
    function_response can be inspected for the drift warning.
    """
    fake_llm.script([
        _make_fake_chunk_with_function_call(
            "fetch", {"source": "geocode_location", "args": {"query": "Tampa"}}, "c1"
        ),
        _make_fake_chunk_with_function_call(
            "fetch", {"source": "usgs.three_dep.one_3_arcsec", "args": {"bbox": fetch_bbox}}, "c2"
        ),
        _make_fake_chunk_with_text("Done."),
    ])

    async def _dispatch(_ws, _state, name, args):
        if args.get("source") == "geocode_location":
            return {"bbox": list(_GEOCODED), "name": "Tampa"}
        return {"status": "ok"}

    sock = _FakeSocket()
    state = agent_server.SessionState(session_id=new_ulid())
    with patch.object(
             agent_server, "_invoke_tool_via_emitter", side_effect=_dispatch
         ), \
         patch.object(agent_server, "build_tool_declarations", return_value=[]):
        await agent_server._stream_model_reply(
            sock, state, _settings(), "show elevation data for Tampa", "research"
        )
    return [call["contents"] for call in fake_llm.calls]


def _fetch_response_payload(captured_contents) -> dict:
    """The usgs.three_dep.one_3_arcsec function_response dict from the final round's contents."""
    final = captured_contents[-1]
    for content in final:
        for part in content.parts:
            fr = part.response
            if fr is not None and fr.id == "c2":
                return dict(fr.result)
    raise AssertionError("usgs.three_dep.one_3_arcsec function_response not found in contents")


@pytest.mark.asyncio
async def test_drift_warning_fires_in_loop(monkeypatch, fake_llm):
    monkeypatch.delenv("TRID3NT_GEOCODE_DRIFT_WARN", raising=False)
    contents = await _drive_geocode_then_fetch(fake_llm, [10.0, 45.0, 11.0, 46.0])
    resp = _fetch_response_payload(contents)
    assert "aoi_drift_warning" in resp, sorted(resp)
    assert "WARNING" in resp["aoi_drift_warning"]


@pytest.mark.asyncio
async def test_drift_warning_no_fire_when_bbox_matches(monkeypatch, fake_llm):
    monkeypatch.delenv("TRID3NT_GEOCODE_DRIFT_WARN", raising=False)
    contents = await _drive_geocode_then_fetch(fake_llm, [-82.5, 27.95, -82.4, 28.05])
    resp = _fetch_response_payload(contents)
    assert "aoi_drift_warning" not in resp, sorted(resp)


@pytest.mark.asyncio
async def test_drift_warning_kill_switch(monkeypatch, fake_llm):
    monkeypatch.setenv("TRID3NT_GEOCODE_DRIFT_WARN", "0")
    contents = await _drive_geocode_then_fetch(fake_llm, [10.0, 45.0, 11.0, 46.0])
    resp = _fetch_response_payload(contents)
    assert "aoi_drift_warning" not in resp, sorted(resp)



_FETCHES: list[dict] = []


def _cache_uri(tool_name: str, params: dict) -> str:
    """The uri a real fetch of ``tool_name`` would land these params under - the
    address the reuse guard keys on, so a stub has to land at it too."""
    from trid3nt.sources.cache import cache_path
    from trid3nt.sources._router.registration import get_spec
    from trid3nt.sources._router.router import prospective_cache_key

    spec = get_spec(tool_name)
    key = prospective_cache_key(spec, params)
    assert key is not None, f"{tool_name} computed no cache key for {params}"
    path = cache_path(spec.source_class, spec.cache.ttl_class, key, spec.output.ext)
    return f"s3://trid3nt-cache/{path}"


@pytest.fixture()
def _stub_fetch_tool():
    """Shadow openstreetmap.buildings (fetch-class and not confirm-gated), landing its
    layer at the cache address a real fetch of the same params would."""
    name = "openstreetmap.buildings"
    original = agent_tools.TOOL_REGISTRY.get(name)
    _FETCHES.clear()
    reset_uri_registries_for_tests()

    def _fn(bbox, **_kw) -> LayerURI:
        _FETCHES.append({"bbox": bbox})
        # Raster-shaped, so the emitter keeps the layer as a plain row.
        return LayerURI(
            layer_id=f"buildings-{len(_FETCHES)}",
            name="Building Footprints",
            layer_type="raster",
            uri=_cache_uri(name, {"bbox": bbox}),
            bbox=tuple(bbox),
        )

    meta = AtomicToolMetadata(name=name, ttl_class="live-no-cache", cacheable=False)
    agent_tools.TOOL_REGISTRY[name] = RegisteredTool(
        metadata=meta, fn=_fn, module=__name__
    )
    try:
        yield
    finally:
        if original is not None:
            agent_tools.TOOL_REGISTRY[name] = original
        else:
            agent_tools.TOOL_REGISTRY.pop(name, None)
        reset_uri_registries_for_tests()


#: Inside the buildings source's own area cap, so the request validates and has a key.
_BUILDINGS_BBOX = [-81.0, 25.0, -80.95, 25.05]


@pytest.mark.asyncio
async def test_fetch_reuse_kill_switch_disables_short_circuit(
    _stub_fetch_tool, monkeypatch
):
    monkeypatch.setenv("TRID3NT_FETCH_REUSE", "0")
    ws = _FakeSocket()
    state = agent_server.SessionState(session_id=new_ulid())
    await agent_server._invoke_tool_via_emitter(
        ws, state, "openstreetmap.buildings", {"bbox": list(_BUILDINGS_BBOX)}
    )
    await agent_server._invoke_tool_via_emitter(
        ws, state, "openstreetmap.buildings", {"bbox": list(_BUILDINGS_BBOX)}
    )
    assert len(_FETCHES) == 2, (
        "TRID3NT_FETCH_REUSE=0 must disable the refetch dedupe"
    )


@pytest.mark.asyncio
async def test_fetch_reuse_default_still_fires(_stub_fetch_tool, monkeypatch):
    """Sanity: with the switch unset the repeat fetch short-circuits."""
    monkeypatch.delenv("TRID3NT_FETCH_REUSE", raising=False)
    ws = _FakeSocket()
    state = agent_server.SessionState(session_id=new_ulid())
    await agent_server._invoke_tool_via_emitter(
        ws, state, "openstreetmap.buildings", {"bbox": list(_BUILDINGS_BBOX)}
    )
    await agent_server._invoke_tool_via_emitter(
        ws, state, "openstreetmap.buildings", {"bbox": list(_BUILDINGS_BBOX)}
    )
    assert len(_FETCHES) == 1, "the repeat-fetch short-circuit regressed"
