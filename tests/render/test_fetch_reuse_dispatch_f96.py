"""The server-side reuse guard short-circuits a redundant RE-FETCH.

A bare follow-up carries no bbox of its own, so it fills from the Case AOI and
lands on the cache key the loaded layer already carries: the fetcher runs ONCE
and the response carries the reused signal. A genuinely different AOI is
different bytes and re-fetches, and ``force_refetch`` bypasses the guard."""

from __future__ import annotations

import asyncio
import contextlib

import pytest
import pytest_asyncio

from trid3nt_server import server
from trid3nt import tools as agent_tools
from trid3nt.entries import CATALOGS
from trid3nt.tools import RegisteredTool
from trid3nt.render.uri_registry import reset_uri_registries_for_tests
from trid3nt_contracts.common import new_ulid
from trid3nt_contracts.execution import LayerURI
from trid3nt_contracts.tool_registry import AtomicToolMetadata
from trid3nt_contracts.ws import PayloadConfirmationEnvelopePayload


@pytest.fixture(autouse=True)
def _cap_gate_waits(monkeypatch):
    """Cap every user-decision gate wait so a headless run never hangs.

    Production leaves ``GATE_WAIT_CAP_S`` unset; the approver below answers
    in milliseconds, so the cap is a fail-closed backstop, not the path exercised."""
    monkeypatch.setattr("trid3nt_harness.inputs.gate.confirm.GATE_WAIT_CAP_S", 5)


@pytest_asyncio.fixture(autouse=True)
async def _auto_proceed_fetch_gate():
    """Answer the fetch-resolution gate with ``proceed`` as each card appears.

    ``usgs.three_dep.one_3_arcsec`` parks on the gate before the fetcher runs, and these exercise the
    REUSE guard rather than the gate, so a background approver lets it through."""

    async def _watch() -> None:
        while True:
            for wid, entry in list(server._PENDING_CONFIRMATIONS.items()):
                fut = entry[1]
                if not fut.done():
                    fut.set_result(
                        PayloadConfirmationEnvelopePayload(
                            warning_id=wid, decision="proceed"
                        )
                    )
            await asyncio.sleep(0.002)

    task = asyncio.create_task(_watch())
    try:
        yield
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task


class FakeWS:
    def __init__(self) -> None:
        self.sent: list[str] = []

    async def send(self, text: str) -> None:
        self.sent.append(text)


_FETCHES: list[dict] = []
_CASE_AOI = (-96.8, 40.7, -96.6, 40.9)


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


@pytest.fixture(autouse=True)
def _stub_fetch_dem(monkeypatch):
    name = "usgs.three_dep.one_3_arcsec"
    original = CATALOGS["source"].get(name)
    _FETCHES.clear()
    reset_uri_registries_for_tests()
    # Supply a Case AOI hermetically (avoids persistence/active_case plumbing).
    monkeypatch.setattr(server, "_turn_case_bbox", lambda state: _CASE_AOI)

    def _fn(bbox, **_kw) -> LayerURI:
        _FETCHES.append({"bbox": bbox})
        return LayerURI(
            layer_id=f"dem-{len(_FETCHES)}",
            name="Elevation (DEM)",
            layer_type="raster",
            uri=_cache_uri(name, {"bbox": bbox}),
            bbox=tuple(bbox),  # type: ignore[arg-type]
        )

    meta = AtomicToolMetadata(name=name, ttl_class="live-no-cache", cacheable=False)
    CATALOGS["source"][name] = RegisteredTool(
        metadata=meta, fn=_fn, module=__name__
    )
    try:
        yield
    finally:
        if original is not None:
            CATALOGS["source"][name] = original
        else:
            CATALOGS["source"].pop(name, None)
        reset_uri_registries_for_tests()


def _assert_reused(res) -> None:
    assert isinstance(res, dict), f"expected reuse dict, got {type(res)}"
    assert res.get("reused") is True
    assert res.get("status") == "reused_existing"
    assert "not re-fetch" in res.get("note", "").lower()


@pytest.mark.asyncio
async def test_bare_followup_reuses_loaded_layer() -> None:
    ws = FakeWS()
    state = server.SessionState(session_id=new_ulid())

    first = await server._invoke_tool_via_emitter(
        ws, state, "fetch", {"source": "usgs.three_dep.one_3_arcsec", "args": {"bbox": list(_CASE_AOI)}}
    )
    assert isinstance(first, LayerURI)
    assert len(_FETCHES) == 1

    # Bare follow-up: no bbox -> fills from the Case AOI -> the same cache key
    # the loaded layer carries -> short-circuit, no re-fetch.
    second = await server._invoke_tool_via_emitter(ws, state, "fetch", {"source": "usgs.three_dep.one_3_arcsec", "args": {}})
    assert len(_FETCHES) == 1, "bare follow-up wrongly re-fetched"
    _assert_reused(second)


@pytest.mark.asyncio
async def test_explicit_case_aoi_refetch_reuses() -> None:
    ws = FakeWS()
    state = server.SessionState(session_id=new_ulid())
    await server._invoke_tool_via_emitter(ws, state, "fetch", {"source": "usgs.three_dep.one_3_arcsec", "args": {"bbox": list(_CASE_AOI)}})
    assert len(_FETCHES) == 1

    again = await server._invoke_tool_via_emitter(
        ws, state, "fetch", {"source": "usgs.three_dep.one_3_arcsec", "args": {"bbox": list(_CASE_AOI)}}
    )
    assert len(_FETCHES) == 1, "explicit same-AOI re-fetch wrongly ran"
    _assert_reused(again)


@pytest.mark.asyncio
async def test_different_aoi_refetches() -> None:
    ws = FakeWS()
    state = server.SessionState(session_id=new_ulid())
    await server._invoke_tool_via_emitter(ws, state, "fetch", {"source": "usgs.three_dep.one_3_arcsec", "args": {"bbox": list(_CASE_AOI)}})
    assert len(_FETCHES) == 1

    larger = {"bbox": [-97.5, 40.0, -96.0, 41.5]}
    res = await server._invoke_tool_via_emitter(ws, state, "fetch", {"source": "usgs.three_dep.one_3_arcsec", "args": larger})
    assert len(_FETCHES) == 2, "different AOI was wrongly short-circuited"
    assert isinstance(res, LayerURI)


@pytest.mark.asyncio
async def test_force_refetch_bypasses_guard() -> None:
    ws = FakeWS()
    state = server.SessionState(session_id=new_ulid())
    await server._invoke_tool_via_emitter(ws, state, "fetch", {"source": "usgs.three_dep.one_3_arcsec", "args": {"bbox": list(_CASE_AOI)}})
    assert len(_FETCHES) == 1

    forced = {"bbox": list(_CASE_AOI), "force_refetch": True}
    res = await server._invoke_tool_via_emitter(ws, state, "fetch", {"source": "usgs.three_dep.one_3_arcsec", "args": forced})
    assert len(_FETCHES) == 2, "force_refetch did not bypass the reuse guard"
    assert isinstance(res, LayerURI)
