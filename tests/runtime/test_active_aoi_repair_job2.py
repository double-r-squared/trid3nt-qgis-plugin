"""Active-AOI repair and the per-turn [Case state] context note.

``_turn_case_bbox`` reads the durable ``SessionState.case_bbox`` cache, populated
by the REAL case-select path and cleared on deselect. The layers-present note is
built from the live emitter layers and that cached AOI."""

from __future__ import annotations

import asyncio
import json

import pytest

from trid3nt_harness.model.adapters.adapter import build_layers_present_note
from trid3nt.store.cases import Persistence
from trid3nt_server.server import (
    SessionState,
    _emit_case_open,
    _turn_case_bbox,
    get_persistence,
    set_persistence,
)
from trid3nt_contracts.common import new_ulid

from tests._fakes import MockMCPClient, _fresh_case_summary

# The bbox _fresh_case_summary stamps onto every seeded Case (Fort Myers).
_CASE_AOI = (-82.0, 26.5, -81.8, 26.7)


class MockWebSocket:
    def __init__(self) -> None:
        self.sent: list[dict] = []

    async def send(self, raw) -> None:  # type: ignore[no-untyped-def]
        if isinstance(raw, (bytes, bytearray)):
            raw = raw.decode("utf-8")
        self.sent.append(json.loads(raw) if isinstance(raw, str) else raw)


@pytest.fixture()
def _persistence_bound():
    saved = get_persistence()
    set_persistence(Persistence(MockMCPClient()))
    try:
        yield get_persistence()
    finally:
        set_persistence(saved)


def test_turn_case_bbox_none_before_any_case() -> None:
    """A fresh session with no active Case has no AOI anchor -> None."""
    state = SessionState(session_id=new_ulid())
    assert state.case_bbox is None
    assert _turn_case_bbox(state) is None


def test_turn_case_bbox_returns_cached_bbox_after_case_select(
    _persistence_bound: Persistence,
) -> None:
    """After the REAL case-open path, ``_turn_case_bbox`` returns the Case AOI.

    It reads ``state.case_bbox``, which ``_emit_case_open`` populates from the
    persisted ``CaseSummary.bbox``."""
    case = _fresh_case_summary()

    ws = MockWebSocket()
    state = SessionState(session_id=new_ulid())
    asyncio.run(_emit_case_open(ws, state, case.case_id))

    # The cache is populated and matches the persisted Case AOI.
    assert state.case_bbox == list(_CASE_AOI)
    # The per-turn note reads this cached value.
    assert _turn_case_bbox(state) == list(_CASE_AOI)


def test_turn_case_bbox_none_when_id_present_but_no_cache() -> None:
    """A pinned case id with no cached bbox still yields None (no stale guess).

    Guards the contract: ``_turn_case_bbox`` returns ``state.case_bbox``
    verbatim (None when uncached) rather than fabricating an AOI.
    """
    state = SessionState(session_id=new_ulid())
    state.active_case_id = new_ulid()  # a case is active...
    state.case_bbox = None  # ...but its bbox was never cached
    assert _turn_case_bbox(state) is None


def test_layers_present_note_includes_layers_and_aoi() -> None:
    """The note lists the loaded layer AND the reuse-AOI bbox instruction."""
    loaded = [
        {
            "layer_id": "wdpa-fortmyers",
            "name": "Protected Areas (WDPA)",
            "layer_type": "vector",
            "uri": "https://qgis.example/ogc/wms?LAYERS=wdpa-fortmyers",
        }
    ]
    note = build_layers_present_note(loaded, case_bbox=list(_CASE_AOI))
    assert note is not None
    assert note.startswith("[Case state]")
    # The loaded layer is surfaced with its reusable handle.
    assert "wdpa-fortmyers" in note
    assert "handle=wdpa-fortmyers" in note
    # The AOI anchor + the "do NOT re-geocode" instruction are present.
    assert "Case AOI bbox" in note
    assert "-82.0" in note and "26.7" in note
    assert "re-geocode" in note.lower()


def test_layers_present_note_aoi_only_when_no_layers() -> None:
    """With no layers but a Case AOI, the note still carries the reuse-AOI line."""
    note = build_layers_present_note([], case_bbox=list(_CASE_AOI))
    assert note is not None
    assert "Case AOI bbox" in note
    assert "re-geocode" in note.lower()


def test_layers_present_note_none_when_empty() -> None:
    """No layers and no AOI -> no note (the dispatch injection is a no-op)."""
    assert build_layers_present_note([], case_bbox=None) is None


def test_per_turn_injection_shape_appends_case_state_user_turn() -> None:
    """The dispatch-side injection appends ONE synthetic [Case state] user turn.

    The note is built from the live emitter dicts and the cached AOI and appended as
    the last history turn WITHOUT mutating the entry-captured history list."""
    turn_history = [{"role": "user", "text": "model the flooding"}]
    loaded = [
        {
            "layer_id": "flood-depth-A",
            "name": "Flood depth",
            "layer_type": "raster",
            "role": "primary",
        }
    ]
    note = build_layers_present_note(loaded, case_bbox=list(_CASE_AOI))
    assert note is not None

    injected = list(turn_history) + [{"role": "user", "text": note}]
    # Entry-captured list is untouched.
    assert turn_history == [{"role": "user", "text": "model the flooding"}]
    # The note is the LAST history turn and carries the Case-state marker.
    assert injected[-1]["role"] == "user"
    assert injected[-1]["text"].startswith("[Case state]")
    assert "flood-depth-A" in injected[-1]["text"]
