"""Unit tests for ``PipelineEmitter``.

Every transition emits the FULL snapshot, replace-not-reconcile, and no merge or
delta helper exists on the class to break that. A failed step carries its code and
truncated message; a cancelled one is distinct; a returned layer accumulates and
dedups by uri; the current pipeline clears on close."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest
from trid3nt_contracts import new_ulid
from trid3nt_contracts.execution import LayerURI

from trid3nt_server.render.pipeline_emitter import PipelineEmitter


class _CapturingSink:
    """Captures every envelope JSON the emitter pushes. Tests assert on the
    parsed dicts."""

    def __init__(self) -> None:
        self.frames: list[dict[str, Any]] = []

    async def __call__(self, text: str) -> None:
        self.frames.append(json.loads(text))


@pytest.fixture()
def session_id() -> str:
    # Crockford-base32 ULID per trid3nt_contracts.ULIDStr.
    return new_ulid()


@pytest.fixture()
def sink() -> _CapturingSink:
    return _CapturingSink()


@pytest.fixture()
def emitter(session_id: str, sink: _CapturingSink) -> PipelineEmitter:
    return PipelineEmitter(session_id=session_id, sink=sink)


def _pipeline_frames(sink: _CapturingSink) -> list[dict[str, Any]]:
    return [f for f in sink.frames if f["type"] == "pipeline-state"]


def _session_frames(sink: _CapturingSink) -> list[dict[str, Any]]:
    return [f for f in sink.frames if f["type"] == "session-state"]


@pytest.mark.asyncio
async def test_happy_path_state_transitions(
    emitter: PipelineEmitter, sink: _CapturingSink
) -> None:
    """A single step's pending → running → complete cycle emits exactly 3
    ``pipeline-state`` envelopes, each carrying the FULL snapshot."""
    step_id = await emitter.add_step(name="Geocode", tool_name="geocode_location")
    await emitter.mark_running(step_id)
    await emitter.mark_complete(step_id)

    frames = _pipeline_frames(sink)
    assert len(frames) == 3, frames

    states = [f["payload"]["steps"][0]["state"] for f in frames]
    assert states == ["pending", "running", "complete"]

    # Pipeline id is stable across the three frames.
    pids = {f["payload"]["pipeline_id"] for f in frames}
    assert len(pids) == 1


@pytest.mark.asyncio
async def test_replace_not_reconcile_full_snapshot(
    emitter: PipelineEmitter, sink: _CapturingSink
) -> None:
    """Every emission carries the complete steps list. Adding a second step
    to an already-running pipeline must emit a frame with BOTH steps; the
    M1 client replaces its view wholesale."""
    s1 = await emitter.add_step(name="Geocode", tool_name="geocode_location")
    await emitter.mark_running(s1)
    await emitter.mark_complete(s1)

    s2 = await emitter.add_step(name="Fetch DEM", tool_name="usgs.three_dep.one_3_arcsec")

    frames = _pipeline_frames(sink)
    last = frames[-1]
    assert [step["step_id"] for step in last["payload"]["steps"]] == [s1, s2], last
    # First step still carries its `complete` terminal state in the
    # last frame — replace-not-reconcile.
    assert last["payload"]["steps"][0]["state"] == "complete"
    assert last["payload"]["steps"][1]["state"] == "pending"


@pytest.mark.asyncio
async def test_error_path_failed_step_carries_code_and_message(
    emitter: PipelineEmitter, sink: _CapturingSink
) -> None:
    """``mark_failed`` populates the D.6 failure fields. Truncation to 512
    chars is enforced. SCREAMING_SNAKE_CASE shape is checked by the
    PipelineStepSummary validator."""
    step_id = await emitter.add_step(name="Fetch DEM", tool_name="usgs.three_dep.one_3_arcsec")
    await emitter.mark_running(step_id)

    long_message = "x" * 1000  # > 512 cap
    await emitter.mark_failed(
        step_id,
        error_code="UPSTREAM_API_ERROR",
        error_message=long_message,
    )

    last = _pipeline_frames(sink)[-1]
    step = last["payload"]["steps"][0]
    assert step["state"] == "failed"
    # The wire ``pipeline-state`` payload (Appendix A.4) carries
    # ``progress_percent`` but NOT ``error_code``/``error_message`` — those
    # live on the persisted ``PipelineStepSummary`` (D.6) which surfaces via
    # session-state.current_pipeline. Verify both shapes:
    snap = emitter.current_snapshot()
    assert snap is not None
    failed = snap.steps[0]
    assert failed.error_code == "UPSTREAM_API_ERROR"
    assert failed.error_message is not None
    assert len(failed.error_message) == 512  # truncated


@pytest.mark.asyncio
async def test_mark_failed_rejects_malformed_error_code(
    emitter: PipelineEmitter,
) -> None:
    """The error-code shape is enforced on the persistence snapshot, not on the wire.

    A lowercase or kebab-case code raises where the snapshot is built, while the wire
    step stays open-set and the emission proceeds."""
    step_id = await emitter.add_step(name="X", tool_name="x")
    await emitter.mark_running(step_id)
    # Use lowercase code — would fail PipelineStepSummary regex.
    await emitter.mark_failed(
        step_id, error_code="upstream_api_error", error_message="oops"
    )
    with pytest.raises(Exception):
        emitter.current_snapshot()  # PipelineStepSummary regex fires here


def _make_layer(uri: str, layer_id: str = "L1") -> LayerURI:
    return LayerURI(
        layer_id=layer_id,
        name="Demo DEM",
        layer_type="raster",
        uri=uri,
    )


@pytest.mark.asyncio
async def test_loaded_layers_accumulation_via_layer_uri_return(
    emitter: PipelineEmitter, sink: _CapturingSink
) -> None:
    """Calling ``add_loaded_layer`` directly OR returning a ``LayerURI`` from
    ``emit_tool_call`` should both grow ``loaded_layers`` and emit a fresh
    session-state envelope (A.7)."""
    layer = _make_layer("gs://b/dem.tif", layer_id="dem_1")
    await emitter.add_loaded_layer(layer)

    sess_frames = _session_frames(sink)
    assert len(sess_frames) == 1
    layers = sess_frames[-1]["payload"]["loaded_layers"]
    assert len(layers) == 1
    assert layers[0]["uri"] == "gs://b/dem.tif"
    assert layers[0]["layer_type"] == "raster"

    # Second distinct layer → both present in next emission.
    layer2 = _make_layer("gs://b/pop.fgb", layer_id="pop_1")
    await emitter.add_loaded_layer(layer2)
    sess_frames = _session_frames(sink)
    assert len(sess_frames) == 2
    uris = [layer["uri"] for layer in sess_frames[-1]["payload"]["loaded_layers"]]
    assert uris == ["gs://b/dem.tif", "gs://b/pop.fgb"]


@pytest.mark.asyncio
async def test_emit_tool_call_layer_uri_return_funnels_to_loaded_layers(
    emitter: PipelineEmitter, sink: _CapturingSink
) -> None:
    """A tool returning a layer from inside the call emits a ``session-state``.

    The terminal complete frame goes out BEFORE that side effect, so a running
    snapshot cannot land after it and leave the card stuck at running."""
    layer = LayerURI(
        layer_id="dem_1",
        name="Demo DEM",
        layer_type="raster",
        uri="https://qgis.run.app/wms?LAYERS=dem_1",
    )

    def fake_tool() -> LayerURI:
        return layer

    result = await emitter.emit_tool_call(
        name="Fetch DEM", tool_name="usgs.three_dep.one_3_arcsec", invoke=fake_tool
    )
    assert result is layer
    assert any(f["type"] == "session-state" for f in sink.frames)
    # Frame ordering: pending, running, complete (terminal frame FIRST),
    # then session-state (add_loaded_layer side-effect).
    types = [f["type"] for f in sink.frames]
    assert types == [
        "pipeline-state",  # pending
        "pipeline-state",  # running
        "pipeline-state",  # complete (terminal frame emitted BEFORE the layer)
        "session-state",  # add_loaded_layer side-effect
    ]


@pytest.mark.asyncio
async def test_emit_tool_call_layer_uri_terminal_frame_before_session_state(
    emitter: PipelineEmitter, sink: _CapturingSink
) -> None:
    """The terminal frame precedes the ``session-state`` the layer add produces.

    The FINAL emitted state for the step must be ``complete``, never left at
    ``running`` by a snapshot that arrived afterwards."""
    # compute_hillshade publishes a WMS-URL raster (post-publish shape) so the
    # layer_uri_emit seam passes it through to add_loaded_layer.
    layer = LayerURI(
        layer_id="hillshade_1",
        name="Hillshade",
        layer_type="raster",
        uri="https://qgis.run.app/wms?LAYERS=hillshade_1",
    )

    def compute_hillshade() -> LayerURI:
        return layer

    result = await emitter.emit_tool_call(
        name="Computing hillshade", tool_name="compute_hillshade",
        invoke=compute_hillshade,
    )
    assert result is layer

    # The terminal complete frame is emitted strictly BEFORE the session-state.
    types = [f["type"] for f in sink.frames]
    complete_idx = next(
        i for i, f in enumerate(sink.frames)
        if f["type"] == "pipeline-state"
        and f["payload"]["steps"][-1]["state"] == "complete"
    )
    session_idx = types.index("session-state")
    assert complete_idx < session_idx, (
        f"terminal complete frame (idx {complete_idx}) must precede the "
        f"session-state frame (idx {session_idx}); ordering={types}"
    )

    # The FINAL pipeline-state for the step is "complete" — never stuck running.
    last_pipeline = _pipeline_frames(sink)[-1]
    assert last_pipeline["payload"]["steps"][-1]["state"] == "complete"

    # Belt-and-suspenders: the session-state snapshot itself captures the step
    # as terminal (complete), not "running" — that running-snapshot is the exact
    # frame that used to clobber the card back to running.
    last_session = _session_frames(sink)[-1]
    current = last_session["payload"]["current_pipeline"]
    assert current is not None
    assert current["steps"][-1]["state"] == "complete"

    # The layer still reached the accumulator (render path intact).
    assert len(emitter.loaded_layers) == 1
    assert emitter.loaded_layers[0].layer_id == "hillshade_1"


@pytest.mark.asyncio
async def test_emit_tool_call_drops_raster_gs_uri(
    emitter: PipelineEmitter, sink: _CapturingSink
) -> None:
    """A raster carrying an unreachable scheme is DROPPED by the seam.

    No ``session-state`` is emitted, so no broken row appears; the step still
    completes and the result returns UNCHANGED so narration can act on it."""
    leaked = _make_layer("gs://b/flood_depth_peak.tif", layer_id="flood_1")

    def fake_tool() -> LayerURI:
        return leaked

    result = await emitter.emit_tool_call(
        name="Flood scenario", tool_name="sfincs_flood", invoke=fake_tool
    )
    # The LLM-visible tool result is unchanged (retry contract preserved).
    assert result is leaked
    # No layer reached the accumulator; no session-state was emitted.
    assert emitter.loaded_layers == []
    assert not any(f["type"] == "session-state" for f in sink.frames)
    # The step still completes cleanly (the drop is not a tool failure).
    types = [f["type"] for f in sink.frames]
    assert types == [
        "pipeline-state",  # pending
        "pipeline-state",  # running
        "pipeline-state",  # complete (no session-state in between)
    ]


@pytest.mark.asyncio
async def test_current_pipeline_set_and_cleared(
    emitter: PipelineEmitter, sink: _CapturingSink
) -> None:
    """``session-state.current_pipeline`` is non-null while a pipeline is
    running (cross-envelope predicate b), and is ``None``
    after ``close_pipeline``."""
    step_id = await emitter.add_step(name="Geocode", tool_name="geocode_location")
    await emitter.mark_running(step_id)
    await emitter.emit_session_state()

    last = _session_frames(sink)[-1]
    assert last["payload"]["current_pipeline"] is not None
    assert last["payload"]["current_pipeline"]["pipeline_id"] == emitter._pipeline_id

    await emitter.mark_complete(step_id)
    emitter.close_pipeline()
    await emitter.emit_session_state()

    last = _session_frames(sink)[-1]
    assert last["payload"]["current_pipeline"] is None
    assert emitter._pipeline_id is None


@pytest.mark.asyncio
async def test_cancel_propagation_emits_cancelled_state(
    emitter: PipelineEmitter, sink: _CapturingSink
) -> None:
    """``asyncio.CancelledError`` inside the wrapped tool flips the step to
    ``cancelled`` (distinct from failed) and re-raises. Honors Invariant 8."""

    async def cancelling_tool() -> Any:
        raise asyncio.CancelledError()

    with pytest.raises(asyncio.CancelledError):
        await emitter.emit_tool_call(
            name="Long fetch", tool_name="usgs.three_dep.one_3_arcsec", invoke=cancelling_tool
        )
    frames = _pipeline_frames(sink)
    last_state = frames[-1]["payload"]["steps"][-1]["state"]
    assert last_state == "cancelled"


@pytest.mark.asyncio
async def test_error_classifier_buckets_known_exception_types(
    emitter: PipelineEmitter, sink: _CapturingSink
) -> None:
    """Exception classification feeds the open-set A.6 error-code registry.
    ConnectionError → UPSTREAM_API_ERROR (covers fetcher failures)."""

    def boom() -> None:
        raise ConnectionError("upstream 503")

    with pytest.raises(ConnectionError):
        await emitter.emit_tool_call(
            name="Fetch", tool_name="usgs.three_dep.one_3_arcsec", invoke=boom
        )
    snap = emitter.current_snapshot()
    assert snap is not None
    failed = snap.steps[-1]
    assert failed.state == "failed"
    assert failed.error_code == "UPSTREAM_API_ERROR"


@pytest.mark.asyncio
async def test_loaded_layers_dedup_by_uri(
    emitter: PipelineEmitter, sink: _CapturingSink
) -> None:
    """Dedup policy: by ``uri`` (TENTATIVE per kickoff). Re-fetching the same
    layer with refreshed metadata replaces in place rather than duplicating."""
    layer = _make_layer("gs://b/dem.tif", layer_id="dem_1")
    await emitter.add_loaded_layer(layer)

    # Same uri, a re-fetch
    refreshed = LayerURI(
        layer_id="dem_1",
        name="Demo DEM (refreshed)",
        layer_type="raster",
        uri="gs://b/dem.tif",
    )
    await emitter.add_loaded_layer(refreshed)

    layers = emitter.loaded_layers
    assert len(layers) == 1
    assert layers[0].name == "Demo DEM (refreshed)"


def test_no_merge_helper_exists() -> None:
    """A.7 replace-not-reconcile is structurally enforced: the emitter must
    expose no merge / apply_delta / update_partial method. A future PR that
    accidentally adds one will fail this test."""
    forbidden = {"merge", "apply_delta", "update_partial", "reconcile"}
    methods = {name for name in dir(PipelineEmitter) if not name.startswith("_")}
    overlap = methods & forbidden
    assert not overlap, (
        f"PipelineEmitter exposes forbidden helper(s) {sorted(overlap)} — "
        "Appendix A.7 mandates replace-not-reconcile, structurally enforced "
        "by NOT shipping a merge-style API. Remove or rename."
    )


@pytest.mark.asyncio
async def test_a_vector_row_carries_only_its_store_uri(
    emitter: PipelineEmitter, sink: _CapturingSink,
) -> None:
    """A vector reaches the wire as its store uri alone - the dock streams it
    from there - so no copy of its features rides the session state."""
    await emitter.add_loaded_layer(LayerURI(
        layer_id="nws-alerts", name="NWS Alerts", layer_type="vector",
        uri="s3://b/alerts.fgb"))
    layers = _session_frames(sink)[-1]["payload"]["loaded_layers"]
    assert [row["uri"] for row in layers] == ["s3://b/alerts.fgb"]
    assert "inline_geojson" not in layers[0]


def _stub_clock(emitter: PipelineEmitter, instants: list) -> None:
    """Patch the emitter's ``_now_fn`` to return ``instants`` in order, then
    repeat the last instant forever (so any extra clock reads don't IndexError).
    Pass timezone-aware UTC ``datetime`` objects."""
    seq = list(instants)
    idx = {"i": 0}

    def _fn():
        i = idx["i"]
        if i < len(seq):
            idx["i"] = i + 1
            return seq[i]
        return seq[-1]

    emitter._now_fn = staticmethod(_fn)  # type: ignore[method-assign]


@pytest.mark.asyncio
async def test_complete_stamps_authoritative_duration_ms(
    session_id: str, sink: _CapturingSink
) -> None:
    """On the complete transition the step carries duration_ms = the
    wall-clock elapsed time between mark_running and mark_complete."""
    from datetime import datetime, timezone

    emitter = PipelineEmitter(session_id=session_id, sink=sink)
    # add_step (start_pipeline + step), mark_running (started_at),
    # mark_complete (completed_at). Clock reads: pipeline_started, started_at,
    # completed_at — give a 2m34s gap between running and complete.
    t0 = datetime(2026, 6, 10, 12, 0, 0, tzinfo=timezone.utc)
    t_run = datetime(2026, 6, 10, 12, 0, 1, tzinfo=timezone.utc)
    t_done = datetime(2026, 6, 10, 12, 2, 35, tzinfo=timezone.utc)  # +154s from t_run
    _stub_clock(emitter, [t0, t_run, t_done])

    step_id = await emitter.add_step(name="run_sfincs", tool_name="run_solver")
    await emitter.mark_running(step_id)
    await emitter.mark_complete(step_id)

    last = _pipeline_frames(sink)[-1]["payload"]["steps"][-1]
    assert last["state"] == "complete"
    assert last["duration_ms"] == 154_000


@pytest.mark.asyncio
async def test_failed_stamps_duration_ms(
    session_id: str, sink: _CapturingSink
) -> None:
    """A failed step also carries the elapsed-before-failure duration_ms."""
    from datetime import datetime, timezone

    emitter = PipelineEmitter(session_id=session_id, sink=sink)
    t0 = datetime(2026, 6, 10, 12, 0, 0, tzinfo=timezone.utc)
    t_run = datetime(2026, 6, 10, 12, 0, 0, tzinfo=timezone.utc)
    t_fail = datetime(2026, 6, 10, 12, 0, 5, 500_000, tzinfo=timezone.utc)  # +5.5s
    _stub_clock(emitter, [t0, t_run, t_fail])

    step_id = await emitter.add_step(name="usgs.three_dep.one_3_arcsec", tool_name="usgs.three_dep.one_3_arcsec")
    await emitter.mark_running(step_id)
    await emitter.mark_failed(step_id, error_code="UPSTREAM_API_ERROR", error_message="503")

    last = _pipeline_frames(sink)[-1]["payload"]["steps"][-1]
    assert last["state"] == "failed"
    assert last["duration_ms"] == 5_500


@pytest.mark.asyncio
async def test_cancelled_stamps_duration_ms(
    session_id: str, sink: _CapturingSink
) -> None:
    """A cancelled step carries the elapsed-before-cancel duration_ms so the
    yellow card locks rather than ticking forever."""
    from datetime import datetime, timezone

    emitter = PipelineEmitter(session_id=session_id, sink=sink)
    t0 = datetime(2026, 6, 10, 12, 0, 0, tzinfo=timezone.utc)
    t_run = datetime(2026, 6, 10, 12, 0, 0, tzinfo=timezone.utc)
    t_cancel = datetime(2026, 6, 10, 12, 0, 12, tzinfo=timezone.utc)  # +12s
    _stub_clock(emitter, [t0, t_run, t_cancel])

    step_id = await emitter.add_step(name="long_fetch", tool_name="usgs.three_dep.one_3_arcsec")
    await emitter.mark_running(step_id)
    await emitter.mark_cancelled(step_id)

    last = _pipeline_frames(sink)[-1]["payload"]["steps"][-1]
    assert last["state"] == "cancelled"
    assert last["duration_ms"] == 12_000


@pytest.mark.asyncio
async def test_pending_and_running_have_no_duration_ms(
    emitter: PipelineEmitter, sink: _CapturingSink
) -> None:
    """duration_ms is None while pending and running — only the terminal
    transition stamps it. The cosmetic client ticker fills the gap."""
    step_id = await emitter.add_step(name="run_sfincs", tool_name="run_solver")
    pending = _pipeline_frames(sink)[-1]["payload"]["steps"][-1]
    assert pending["state"] == "pending"
    assert pending["duration_ms"] is None

    await emitter.mark_running(step_id)
    running = _pipeline_frames(sink)[-1]["payload"]["steps"][-1]
    assert running["state"] == "running"
    assert running["duration_ms"] is None


@pytest.mark.asyncio
async def test_zero_duration_for_subsecond_tool(
    session_id: str, sink: _CapturingSink
) -> None:
    """A tool that completes within the same instant reports duration_ms == 0
    (honest, not None) — the contract is ge=0."""
    from datetime import datetime, timezone

    emitter = PipelineEmitter(session_id=session_id, sink=sink)
    t = datetime(2026, 6, 10, 12, 0, 0, tzinfo=timezone.utc)
    _stub_clock(emitter, [t, t, t])

    step_id = await emitter.add_step(name="geocode", tool_name="geocode_location")
    await emitter.mark_running(step_id)
    await emitter.mark_complete(step_id)

    last = _pipeline_frames(sink)[-1]["payload"]["steps"][-1]
    assert last["duration_ms"] == 0


@pytest.mark.asyncio
async def test_emit_tool_call_stamps_duration_end_to_end(
    session_id: str, sink: _CapturingSink
) -> None:
    """The full emit_tool_call wrapper stamps a non-negative duration_ms on
    the terminal complete frame (integration of the seam the server drives)."""
    emitter = PipelineEmitter(session_id=session_id, sink=sink)

    async def tool() -> str:
        return "ok"

    await emitter.emit_tool_call(name="usgs.three_dep.one_3_arcsec", tool_name="usgs.three_dep.one_3_arcsec", invoke=tool)
    last = _pipeline_frames(sink)[-1]["payload"]["steps"][-1]
    assert last["state"] == "complete"
    assert last["duration_ms"] is not None
    assert last["duration_ms"] >= 0


@pytest.mark.asyncio
async def test_emit_byte_identical_with_seam_for_passing_layers(
    session_id: str,
) -> None:
    """For a PASSING layer the seam is a true no-op on the wire.

    Routing through it produces a payload byte-identical to adding the layer
    directly."""
    layer = LayerURI(
        layer_id="dem_1",
        name="Demo DEM",
        layer_type="raster",
        uri="https://qgis.run.app/wms?LAYERS=dem_1",
    )

    # Path A: seam-routed (through emit_tool_call's isinstance gate).
    sink_seam = _CapturingSink()
    em_seam = PipelineEmitter(session_id=session_id, sink=sink_seam)
    await em_seam.emit_tool_call(
        name="Fetch DEM", tool_name="usgs.three_dep.one_3_arcsec", invoke=lambda: layer
    )
    seam_session = [f for f in sink_seam.frames if f["type"] == "session-state"]
    assert seam_session, "seam path emitted no session-state"
    seam_loaded = seam_session[-1]["payload"]["loaded_layers"]

    # Path B: direct add_loaded_layer (bypasses the seam entirely).
    sink_direct = _CapturingSink()
    em_direct = PipelineEmitter(session_id=session_id, sink=sink_direct)
    await em_direct.add_loaded_layer(layer)
    direct_session = [
        f for f in sink_direct.frames if f["type"] == "session-state"
    ]
    direct_loaded = direct_session[-1]["payload"]["loaded_layers"]

    # The loaded_layers wire dicts are byte-identical (the seam is a no-op for
    # a passing layer).
    assert seam_loaded == direct_loaded
    assert seam_loaded[0]["uri"] == "https://qgis.run.app/wms?LAYERS=dem_1"


# Terminal-on-RETURN (terminal-pipeline-card hardening) — a tool/workflow that
# FAILS or is CANCELLED yet RETURNS (the solver poll path) must flip the card
# to failed/cancelled, NOT green. Kills the "silent green on a dead solve" +
# "card spins forever then mislabels success" symptom.


def _run_result(status: str, **kw: Any):
    """Build a RunResult with the given terminal status (duck-typed shape)."""
    from trid3nt_contracts.execution import RunResult

    return RunResult(
        run_id=new_ulid(),
        handle_id=new_ulid(),
        status=status,  # type: ignore[arg-type]
        **kw,
    )


@pytest.mark.asyncio
async def test_emit_tool_call_failed_runresult_marks_card_failed(
    emitter: PipelineEmitter, sink: _CapturingSink
) -> None:
    """A tool that RETURNS a RunResult(status='failed') -> the card is FAILED
    (red), never complete (green). The result is returned unchanged so the
    LLM/retry loop can act."""
    rr = _run_result("failed", error_code="SOLVER_FAILED", error_message="diverged")

    result = await emitter.emit_tool_call(
        name="Flood scenario", tool_name="sfincs_flood", invoke=lambda: rr
    )
    assert result is rr
    last = _pipeline_frames(sink)[-1]
    step = last["payload"]["steps"][0]
    assert step["state"] == "failed", step
    # No 'complete' frame was ever emitted for this step.
    states = [f["payload"]["steps"][0]["state"] for f in _pipeline_frames(sink)]
    assert "complete" not in states, states


@pytest.mark.asyncio
async def test_emit_tool_call_timeout_runresult_marks_card_failed(
    emitter: PipelineEmitter, sink: _CapturingSink
) -> None:
    """SOLVER_TIMEOUT RunResult (the wait_for_completion local-docker timeout
    branch) RETURNS rather than raises -> card FAILED, carries the code."""
    rr = _run_result(
        "failed", error_code="SOLVER_TIMEOUT", error_message="exceeded budget"
    )
    await emitter.emit_tool_call(
        name="Flood scenario", tool_name="sfincs_flood", invoke=lambda: rr
    )
    last = _pipeline_frames(sink)[-1]
    assert last["payload"]["steps"][0]["state"] == "failed"


@pytest.mark.asyncio
async def test_emit_tool_call_cancelled_runresult_marks_card_cancelled(
    emitter: PipelineEmitter, sink: _CapturingSink
) -> None:
    """A RunResult(status='cancelled') (supervisor wrote a cancelled
    completion.json, wait_for_completion RETURNED it) -> card CANCELLED
    (yellow), distinct from failed per Invariant 8."""
    rr = _run_result("cancelled", cancellation_reason="user stop")
    await emitter.emit_tool_call(
        name="Flood scenario", tool_name="sfincs_flood", invoke=lambda: rr
    )
    last = _pipeline_frames(sink)[-1]
    assert last["payload"]["steps"][0]["state"] == "cancelled"


@pytest.mark.asyncio
async def test_emit_tool_call_complete_runresult_marks_card_complete(
    emitter: PipelineEmitter, sink: _CapturingSink
) -> None:
    """REGRESSION GUARD: a healthy RunResult(status='complete') still marks the
    card complete (green). The detector must NEVER mislabel a good run."""
    rr = _run_result("complete", output_uri="s3://bucket/run/out/")
    await emitter.emit_tool_call(
        name="Flood scenario", tool_name="sfincs_flood", invoke=lambda: rr
    )
    last = _pipeline_frames(sink)[-1]
    assert last["payload"]["steps"][0]["state"] == "complete"


@pytest.mark.asyncio
async def test_emit_tool_call_error_status_dict_marks_card_failed(
    emitter: PipelineEmitter, sink: _CapturingSink
) -> None:
    """The MODFLOW tool returns a raw {'status': 'error', ...} dict on the
    killed/timed-out solver path. It must flip the card to FAILED."""
    err = {
        "status": "error",
        "error_code": "SOLVER_FAILED",
        "error_message": "MODFLOW did not complete",
    }
    await emitter.emit_tool_call(
        name="MODFLOW run", tool_name="modflow_contaminant_plume", invoke=lambda: err
    )
    last = _pipeline_frames(sink)[-1]
    step = last["payload"]["steps"][0]
    assert step["state"] == "failed", step


@pytest.mark.asyncio
async def test_emit_tool_call_ok_dict_marks_card_complete(
    emitter: PipelineEmitter, sink: _CapturingSink
) -> None:
    """REGRESSION GUARD: a normal tool returning a dict WITHOUT a failure
    status/anchor still completes (green). No false-positive failures."""
    ok = {"status": "ok", "value": 42, "rows": [1, 2, 3]}
    await emitter.emit_tool_call(
        name="Hillshade", tool_name="compute_hillshade", invoke=lambda: ok
    )
    last = _pipeline_frames(sink)[-1]
    assert last["payload"]["steps"][0]["state"] == "complete"


@pytest.mark.asyncio
async def test_emit_tool_call_plain_dict_no_status_marks_card_complete(
    emitter: PipelineEmitter, sink: _CapturingSink
) -> None:
    """REGRESSION GUARD: a plain result dict with no ``status`` field at all is
    treated as success (the conservative default)."""
    res = {"count": 7, "table": [{"a": 1}]}
    await emitter.emit_tool_call(
        name="Aggregate", tool_name="aggregate_claims", invoke=lambda: res
    )
    last = _pipeline_frames(sink)[-1]
    assert last["payload"]["steps"][0]["state"] == "complete"


# Unit-level coverage of the classifier itself.


def test_classify_tool_return_recognizes_all_failed_shapes() -> None:
    from trid3nt_server.render.pipeline_emitter import _classify_tool_return

    # RunResult shapes.
    assert _classify_tool_return(_run_result("failed", error_code="X"))[0] == "failed"
    assert _classify_tool_return(_run_result("cancelled"))[0] == "cancelled"
    assert _classify_tool_return(_run_result("complete")) is None
    # Dict shapes.
    assert _classify_tool_return({"status": "error"})[0] == "failed"
    assert _classify_tool_return({"status": "cancelled"})[0] == "cancelled"
    assert _classify_tool_return({"status": "ok"}) is None
    # Non-failure shapes -> None (conservative).
    assert _classify_tool_return({"foo": "bar"}) is None
    assert _classify_tool_return("a string") is None
    assert _classify_tool_return(None) is None
    assert _classify_tool_return(42) is None


def _tool_io_frames(sink: _CapturingSink) -> list[dict[str, Any]]:
    return [f for f in sink.frames if f["type"] == "tool-io"]


@pytest.mark.asyncio
async def test_emit_tool_io_carries_args_and_response(
    emitter: PipelineEmitter, sink: _CapturingSink
) -> None:
    """``emit_tool_io`` emits a ``tool-io`` envelope carrying the json-dumped
    raw args + function_response keyed by the dispatch's step_id."""
    step_id = await emitter.add_step(name="Geocode", tool_name="geocode_location")
    await emitter.emit_tool_io(
        step_id=step_id,
        tool_name="geocode_location",
        raw_args={"location_name": "Boulder, CO"},
        function_response={"status": "ok", "bbox": [-105.3, 39.9, -105.1, 40.1]},
        is_error=False,
    )
    frames = _tool_io_frames(sink)
    assert len(frames) == 1, frames
    p = frames[0]["payload"]
    assert p["step_id"] == step_id
    assert p["tool_name"] == "geocode_location"
    assert p["is_error"] is False
    assert p["args_truncated"] is False
    assert p["response_truncated"] is False
    # Round-trips back to the original objects (pretty-printed JSON strings).
    assert json.loads(p["raw_args"]) == {"location_name": "Boulder, CO"}
    assert json.loads(p["function_response"]) == {
        "status": "ok",
        "bbox": [-105.3, 39.9, -105.1, 40.1],
    }


@pytest.mark.asyncio
async def test_emit_tool_io_error_flag(
    emitter: PipelineEmitter, sink: _CapturingSink
) -> None:
    """A typed-error function_response is flagged ``is_error`` so the web styles
    the response block red without re-parsing the JSON."""
    step_id = await emitter.add_step(name="Fetch fires", tool_name="nasa.firms.active_fire")
    await emitter.emit_tool_io(
        step_id=step_id,
        tool_name="nasa.firms.active_fire",
        raw_args={"bbox": [0, 0, 1, 1]},
        function_response={
            "status": "error",
            "error_code": "UPSTREAM_API_ERROR",
            "message": "FIRMS returned 503",
        },
        is_error=True,
    )
    p = _tool_io_frames(sink)[-1]["payload"]
    assert p["is_error"] is True
    assert json.loads(p["function_response"])["error_code"] == "UPSTREAM_API_ERROR"


@pytest.mark.asyncio
async def test_emit_tool_io_truncates_large_payload(
    emitter: PipelineEmitter, sink: _CapturingSink
) -> None:
    """A function_response over the per-field byte cap is truncated, the flag is
    set, and the ORIGINAL byte length is reported (honest 'truncated, N bytes')."""
    from trid3nt_contracts.ws import ToolIoPayload

    big = {"rows": ["x" * 1000 for _ in range(200)]}  # well over the 32KB cap
    step_id = await emitter.add_step(name="Query", tool_name="mongo_query")
    await emitter.emit_tool_io(
        step_id=step_id,
        tool_name="mongo_query",
        raw_args={"q": "find"},
        function_response=big,
        is_error=False,
    )
    p = _tool_io_frames(sink)[-1]["payload"]
    assert p["response_truncated"] is True
    # The shipped string is bounded by the cap; the reported size is the original.
    assert len(p["function_response"].encode("utf-8")) <= ToolIoPayload.MAX_FIELD_BYTES
    assert p["response_bytes"] > ToolIoPayload.MAX_FIELD_BYTES
    # Small args are NOT truncated.
    assert p["args_truncated"] is False


@pytest.mark.asyncio
async def test_emit_tool_io_non_serializable_degrades_to_str(
    emitter: PipelineEmitter, sink: _CapturingSink
) -> None:
    """A non-JSON-serializable value degrades to its str() rather than raising;
    the envelope is still emitted."""

    class _Weird:
        def __repr__(self) -> str:
            return "<Weird object>"

    step_id = await emitter.add_step(name="Tool", tool_name="some_tool")
    await emitter.emit_tool_io(
        step_id=step_id,
        tool_name="some_tool",
        raw_args={"obj": _Weird()},
        function_response=_Weird(),
        is_error=False,
    )
    frames = _tool_io_frames(sink)
    assert len(frames) == 1
    p = frames[0]["payload"]
    # default=str renders the repr inside the JSON; non-serializable never raises.
    assert "Weird" in p["raw_args"]
    assert "Weird" in p["function_response"]


class _ClosingSink:
    """A sink that raises on send, simulating a dead socket.

    It mirrors how a send blows up on a closed or cycling socket - the failure that
    used to abort a terminal emit and LOSE the card."""

    def __init__(self) -> None:
        self.calls = 0

    async def __call__(self, text: str) -> None:
        from websockets.exceptions import ConnectionClosedError

        self.calls += 1
        raise ConnectionClosedError(None, None)


@pytest.mark.asyncio
async def test_mark_failed_survives_dead_socket(
    emitter: PipelineEmitter, sink: _CapturingSink
) -> None:
    """J-B-part-i: ``mark_failed`` whose TERMINAL send raises
    ConnectionClosedError still flips the step to ``failed`` and does NOT let
    the exception escape (the red card must record even on a dead socket)."""
    step_id = await emitter.add_step(name="Solve", tool_name="run_solver")
    await emitter.mark_running(step_id)

    # Swap in a dead-socket sink ONLY for the terminal emit so add_step /
    # mark_running succeed normally first.
    emitter._sink = _ClosingSink()

    # No exception escapes despite the underlying ConnectionClosedError.
    await emitter.mark_failed(
        step_id, error_code="SOLVER_DISPATCH_FAILED", error_message="off-box crash"
    )

    # The state transition itself completed: the step is terminal + carries the
    # error code/message even though the wire send failed.
    snap = emitter.current_snapshot()
    assert snap is not None
    assert snap.steps[0].state == "failed"
    assert snap.steps[0].error_code == "SOLVER_DISPATCH_FAILED"
    assert snap.steps[0].error_message == "off-box crash"
    # The terminal snapshot was stashed for replay-on-rebind.
    assert emitter._last_terminal_pipeline_payload is not None


@pytest.mark.asyncio
async def test_mark_complete_survives_dead_socket(
    emitter: PipelineEmitter,
) -> None:
    """J-B-part-i: ``mark_complete`` on a dead socket still flips to
    ``complete`` (green card) without raising."""
    step_id = await emitter.add_step(name="Fetch", tool_name="usgs.three_dep.one_3_arcsec")
    await emitter.mark_running(step_id)
    emitter._sink = _ClosingSink()

    await emitter.mark_complete(step_id)

    snap = emitter.current_snapshot()
    assert snap is not None
    assert snap.steps[0].state == "complete"


@pytest.mark.asyncio
async def test_terminal_emit_propagates_non_connection_errors(
    emitter: PipelineEmitter,
) -> None:
    """J-B-part-i: the best-effort swallow is NARROW — a REAL logic error from
    the sink (not a connection-closed) still propagates; we only swallow the
    connection-closed class so genuine bugs are never hidden."""

    async def _broken_sink(text: str) -> None:
        raise ValueError("serialization bug, not a dead socket")

    step_id = await emitter.add_step(name="Solve", tool_name="run_solver")
    await emitter.mark_running(step_id)
    emitter._sink = _broken_sink

    with pytest.raises(ValueError, match="serialization bug"):
        await emitter.mark_complete(step_id)

    # The state still flipped before the emit attempt (terminal recorded).
    assert emitter._steps[step_id].state == "complete"


@pytest.mark.asyncio
async def test_rebind_sink_replays_last_terminal_pipeline_state(
    emitter: PipelineEmitter,
) -> None:
    """J-B-part-i: after a terminal transition went out on a (now dead) socket,
    ``rebind_sink`` REPLAYS the last terminal pipeline-state onto the NEW sink so
    the RENDERED/terminal card stays surfaced across a WS blip."""
    step_id = await emitter.add_step(name="Solve", tool_name="run_solver")
    await emitter.mark_running(step_id)

    # Terminal emit goes out on a dead socket (best-effort drop).
    emitter._sink = _ClosingSink()
    await emitter.mark_complete(step_id)

    # A NEW socket connects: rebind. The replay is scheduled as a task, so let
    # the loop run it.
    new_sink = _CapturingSink()
    emitter.rebind_sink(new_sink)
    await asyncio.sleep(0)  # let the scheduled replay task run
    await asyncio.sleep(0)

    replayed = _pipeline_frames(new_sink)
    assert len(replayed) == 1, replayed
    payload = replayed[0]["payload"]
    assert payload["pipeline_id"] == emitter._pipeline_id
    assert payload["steps"][0]["state"] == "complete"


@pytest.mark.asyncio
async def test_rebind_sink_replays_full_live_snapshot_for_open_pipeline(
    emitter: PipelineEmitter,
) -> None:
    """An OPEN pipeline replays its FULL live snapshot on a sink rebind.

    Every step in its CURRENT running state must reappear on the new sink, not
    nothing."""
    step_id = await emitter.add_step(name="Solve", tool_name="run_solver")
    await emitter.mark_running(step_id)  # running, NOT terminal

    new_sink = _CapturingSink()
    emitter.rebind_sink(new_sink)
    await asyncio.sleep(0)  # let the scheduled snapshot replay task run
    await asyncio.sleep(0)

    replayed = _pipeline_frames(new_sink)
    assert len(replayed) == 1, replayed
    payload = replayed[0]["payload"]
    assert payload["pipeline_id"] == emitter._pipeline_id
    assert [s["step_id"] for s in payload["steps"]] == [step_id]
    assert payload["steps"][0]["state"] == "running"


@pytest.mark.asyncio
async def test_rebind_sink_no_replay_with_no_open_pipeline(
    emitter: PipelineEmitter,
) -> None:
    """J-B-part-i: with NO open pipeline AND no terminal stash, ``rebind_sink``
    replays nothing (there is no card to repaint)."""
    new_sink = _CapturingSink()
    emitter.rebind_sink(new_sink)
    await asyncio.sleep(0)

    assert _pipeline_frames(new_sink) == []


@pytest.mark.asyncio
async def test_running_emit_swallows_connection_closed_but_records_state(
    emitter: PipelineEmitter,
) -> None:
    """A non-terminal emit whose send raises is swallowed and still recorded.

    Symmetric with the terminal path: the running frame is lost on the dead socket
    but the in-memory state survives, so a later rebind can replay it in full."""
    step_id = await emitter.add_step(name="Setup", tool_name="usgs.three_dep.one_3_arcsec")

    # Swap in a dead-socket sink ONLY for the running emit (add_step already
    # emitted its pending frame on the live sink).
    closing = _ClosingSink()
    emitter._sink = closing

    # mark_running drives a NON-terminal _emit_pipeline_state. Pre-FIX this
    # raised; post-FIX it is swallowed.
    await emitter.mark_running(step_id)

    # The send was attempted (and swallowed) ...
    assert closing.calls >= 1
    # ... and the running state is still recorded in memory.
    assert emitter._steps[step_id].state == "running"
    snap = emitter.current_snapshot()
    assert snap is not None
    assert snap.steps[0].state == "running"


@pytest.mark.asyncio
async def test_running_emit_propagates_non_connection_errors(
    emitter: PipelineEmitter,
) -> None:
    """FIX 1: the running-path swallow is NARROW -- a REAL logic error from the
    sink (not a connection-closed) on a non-terminal emit still propagates, so
    genuine serialization/logic bugs are never hidden."""

    async def _broken_sink(text: str) -> None:
        raise ValueError("serialization bug, not a dead socket")

    step_id = await emitter.add_step(name="Setup", tool_name="usgs.three_dep.one_3_arcsec")
    emitter._sink = _broken_sink

    with pytest.raises(ValueError, match="serialization bug"):
        await emitter.mark_running(step_id)


@pytest.mark.asyncio
async def test_rebind_sink_open_pipeline_replays_all_steps_mixed_states(
    emitter: PipelineEmitter,
) -> None:
    """A rebind on a still-OPEN pipeline replays ONE full snapshot of every step.

    All ids come back in their current state, a mix of complete and running, rather
    than only the last terminal card."""
    # Three steps: a completed setup child, a completed dispatch, a running sim.
    setup_id = await emitter.add_step(name="Fetch DEM", tool_name="usgs.three_dep.one_3_arcsec")
    await emitter.mark_running(setup_id)
    await emitter.mark_complete(setup_id)

    dispatch_id = await emitter.add_step(name="Dispatch", tool_name="run_solver")
    await emitter.mark_running(dispatch_id)
    await emitter.mark_complete(dispatch_id)

    sim_id = await emitter.add_step(name="Sim", tool_name="wait_for_completion")

    # Simulate the launch socket dying for the sim's running frame (FIX 1 path).
    emitter._sink = _ClosingSink()
    await emitter.mark_running(sim_id)  # running frame dropped, state recorded

    # A NEW socket connects: rebind replays the FULL live snapshot.
    new_sink = _CapturingSink()
    emitter.rebind_sink(new_sink)
    await asyncio.sleep(0)
    await asyncio.sleep(0)

    replayed = _pipeline_frames(new_sink)
    assert len(replayed) == 1, replayed
    payload = replayed[0]["payload"]
    assert payload["pipeline_id"] == emitter._pipeline_id

    by_id = {s["step_id"]: s for s in payload["steps"]}
    # ALL three cards are present (not just the last terminal one) ...
    assert set(by_id) == {setup_id, dispatch_id, sim_id}
    # ... each in its CURRENT state.
    assert by_id[setup_id]["state"] == "complete"
    assert by_id[dispatch_id]["state"] == "complete"
    assert by_id[sim_id]["state"] == "running"


@pytest.mark.asyncio
async def test_add_compute_step_yields_role_compute_bound_to_jobid(
    emitter: PipelineEmitter, sink: _CapturingSink
) -> None:
    """``add_compute_step`` mints a ``role="compute"`` step bound to the Batch
    jobId, lands it running, and carries the discriminator on the wire."""
    step_id = await emitter.add_compute_step(
        name="sfincs solve",
        tool_name="sfincs:solve",
        batch_job_id="batch-job-xyz",
        batch_status="SUBMITTED",
    )

    frames = _pipeline_frames(sink)
    # The last frame is the mark_running emit; its step carries the compute card.
    step = frames[-1]["payload"]["steps"][-1]
    assert step["step_id"] == step_id
    assert step["role"] == "compute"
    assert step["batch_job_id"] == "batch-job-xyz"
    assert step["batch_status"] == "SUBMITTED"
    assert step["state"] == "running"
    assert step["started_at"] is not None  # mark_running stamped it


@pytest.mark.asyncio
async def test_tool_card_role_defaults_to_tool_backcompat(
    emitter: PipelineEmitter, sink: _CapturingSink
) -> None:
    """A plain ``add_step`` card carries the default ``role="tool"`` with both
    Batch ids ``None`` (back-compat — byte-identical on the wire)."""
    step_id = await emitter.add_step(name="Geocode", tool_name="geocode_location")
    step = _pipeline_frames(sink)[-1]["payload"]["steps"][-1]
    assert step["role"] == "tool"
    assert step["batch_job_id"] is None
    assert step["batch_status"] is None
    # The persisted summary mirrors the same defaults.
    summary = emitter._to_summary(step_id)
    assert summary.role == "tool"
    assert summary.batch_job_id is None
    assert summary.batch_status is None


@pytest.mark.asyncio
async def test_mint_dispatch_and_sim_cards_emits_two_cards(
    emitter: PipelineEmitter, sink: _CapturingSink
) -> None:
    """``mint_dispatch_and_sim_cards`` mints a complete Dispatch tool card + a
    running compute card bound to the handle's jobId."""
    from trid3nt.solver.solve_progress import mint_dispatch_and_sim_cards

    handle = type(
        "H",
        (),
        {"workflows_execution_id": "batch-job-777", "workflow_name": "aws-batch", "solver": "sfincs"},
    )()
    sim_id = await mint_dispatch_and_sim_cards(
        emitter=emitter, solver="sfincs", handle=handle, cores=4
    )
    assert sim_id is not None

    steps = _pipeline_frames(sink)[-1]["payload"]["steps"]
    # Two cards: a complete tool dispatch + a running compute sim bound to jobId.
    dispatch = [s for s in steps if s["role"] == "tool"]
    compute = [s for s in steps if s["role"] == "compute"]
    assert len(dispatch) == 1 and dispatch[0]["state"] == "complete"
    assert len(compute) == 1
    assert compute[0]["step_id"] == sim_id
    assert compute[0]["batch_job_id"] == "batch-job-777"
    assert compute[0]["state"] == "running"


@pytest.mark.asyncio
async def test_mint_cards_name_the_case_not_the_shared_solver_id(
    emitter: PipelineEmitter, sink: _CapturingSink
) -> None:
    """A family whose legs share one solver id still labels each run its own.

    Every TELEMAC template dispatches the ``telemac_dye_release`` solver, so the
    solver id cannot name the card without labelling every sibling after one leg.
    """
    from trid3nt.render import emission as pe
    from trid3nt.solver import solve_progress

    handle = type("H", (), {"workflows_execution_id": "j", "workflow_name": "local-docker"})()
    token = pe._DISPATCHED_TOOL.set("telemac_do_sag")
    try:
        await solve_progress.mint_dispatch_and_sim_cards(
            emitter=emitter, solver="telemac", handle=handle
        )
    finally:
        pe._DISPATCHED_TOOL.reset(token)

    steps = _pipeline_frames(sink)[-1]["payload"]["steps"]
    assert [s["tool_name"] for s in steps] == [
        "telemac_do_sag:dispatch", "telemac_do_sag:solve"
    ]


@pytest.mark.asyncio
async def test_a_compute_card_carries_the_engine_and_the_module_that_ran(
    emitter: PipelineEmitter, sink: _CapturingSink
) -> None:
    """The card is titled by the run's identity, which is the engine and the
    module of it that ran; the plain tool card beside it is a run of nothing."""
    from trid3nt.solver.solve_progress import mint_dispatch_and_sim_cards

    handle = type("H", (), {"workflows_execution_id": "j",
                            "workflow_name": "local-docker"})()
    await mint_dispatch_and_sim_cards(
        emitter=emitter, solver="telemac", module="artemis", handle=handle)

    steps = _pipeline_frames(sink)[-1]["payload"]["steps"]
    compute = next(s for s in steps if s["role"] == "compute")
    tool = next(s for s in steps if s["role"] == "tool")
    assert (compute["engine"], compute["module"]) == ("telemac", "artemis")
    assert (tool["engine"], tool["module"]) == (None, None)


@pytest.mark.asyncio
async def test_mint_dispatch_and_sim_cards_none_emitter_is_noop() -> None:
    """``emitter is None`` (direct/smoke call) returns ``None`` and emits
    nothing — the two cards are an observability affordance, never required."""
    from trid3nt.solver.solve_progress import mint_dispatch_and_sim_cards

    handle = type("H", (), {"workflows_execution_id": "j", "solver": "sfincs"})()
    sim_id = await mint_dispatch_and_sim_cards(
        emitter=None, solver="sfincs", handle=handle
    )
    assert sim_id is None


@pytest.mark.asyncio
async def test_route_sim_terminal_marks_complete_and_failed(
    session_id: str,
) -> None:
    """``route_sim_terminal`` drives the compute card green on a complete
    RunResult and red on a non-complete one (carrying its error_code)."""
    from trid3nt.solver.solve_progress import route_sim_terminal

    # complete -> green
    sink_ok = _CapturingSink()
    em_ok = PipelineEmitter(session_id=session_id, sink=sink_ok)
    sim_ok = await em_ok.add_compute_step(
        name="sfincs solve", tool_name="sfincs:solve", batch_job_id="j1"
    )
    rr_ok = type("R", (), {"status": "complete", "error_code": None, "error_message": None})()
    await route_sim_terminal(em_ok, sim_ok, run_result=rr_ok)
    assert _pipeline_frames(sink_ok)[-1]["payload"]["steps"][-1]["state"] == "complete"

    # non-complete -> red, error_code surfaced
    sink_bad = _CapturingSink()
    em_bad = PipelineEmitter(session_id=session_id, sink=sink_bad)
    sim_bad = await em_bad.add_compute_step(
        name="sfincs solve", tool_name="sfincs:solve", batch_job_id="j2"
    )
    rr_bad = type(
        "R",
        (),
        {"status": "failed", "error_code": "SOLVER_TIMEOUT", "error_message": "ran out of budget"},
    )()
    await route_sim_terminal(em_bad, sim_bad, run_result=rr_bad)
    step = _pipeline_frames(sink_bad)[-1]["payload"]["steps"][-1]
    assert step["state"] == "failed"

    # cancel (run_result is None) -> yellow
    sink_cx = _CapturingSink()
    em_cx = PipelineEmitter(session_id=session_id, sink=sink_cx)
    sim_cx = await em_cx.add_compute_step(
        name="sfincs solve", tool_name="sfincs:solve", batch_job_id="j3"
    )
    await route_sim_terminal(em_cx, sim_cx, run_result=None)
    assert _pipeline_frames(sink_cx)[-1]["payload"]["steps"][-1]["state"] == "cancelled"


#
# Wire-shape / lifecycle coverage against a FAKE (no-persist-hook) emitter --
# the persistence-row shape and the full dispatch-loop integration are covered
# against the persisting emitter instead.


class TestCompactionCard:
    @pytest.mark.asyncio
    async def test_mint_compaction_card_is_a_plain_running_tool_card(
        self, emitter: PipelineEmitter, sink: _CapturingSink
    ) -> None:
        """The running card is role="tool" (NEVER "compute" -- there is no
        Batch job bound to a local compaction pass), tool_name
        "context:compact", state running, labeled COMPACTING_LABEL."""
        from trid3nt_harness.model.guards.context_budget import COMPACTING_LABEL
        from trid3nt_server.server.turn.compaction import mint_compaction_card

        step_id = await mint_compaction_card(emitter=emitter)
        assert step_id is not None

        step = _pipeline_frames(sink)[-1]["payload"]["steps"][-1]
        assert step["step_id"] == step_id
        assert step["role"] == "tool"
        assert step["batch_job_id"] is None
        assert step["batch_status"] is None
        assert step["tool_name"] == "context:compact"
        assert step["name"] == COMPACTING_LABEL
        assert step["state"] == "running"
        assert step["started_at"] is not None

    @pytest.mark.asyncio
    async def test_complete_compaction_card_renames_and_completes(
        self, emitter: PipelineEmitter, sink: _CapturingSink
    ) -> None:
        from trid3nt_harness.model.guards.context_budget import compaction_complete_label
        from trid3nt_server.server.turn.compaction import (
            complete_compaction_card,
            mint_compaction_card,
        )

        step_id = await mint_compaction_card(emitter=emitter)
        await complete_compaction_card(
            emitter=emitter, step_id=step_id, before_tokens=5000, after_tokens=1200
        )

        step = _pipeline_frames(sink)[-1]["payload"]["steps"][-1]
        assert step["step_id"] == step_id
        assert step["state"] == "complete"
        assert step["name"] == compaction_complete_label(5000, 1200)
        assert step["name"] == "Conversation compacted (5k -> 1k tokens)"
        assert step["role"] == "tool"  # unchanged by the rename
        assert step["tool_name"] == "context:compact"  # unchanged by the rename

    @pytest.mark.asyncio
    async def test_mint_compaction_card_none_emitter_is_noop(self) -> None:
        from trid3nt_server.server.turn.compaction import mint_compaction_card

        assert await mint_compaction_card(emitter=None) is None

    @pytest.mark.asyncio
    async def test_complete_compaction_card_none_step_id_is_noop(
        self, emitter: PipelineEmitter, sink: _CapturingSink
    ) -> None:
        """No mint (or a failed mint) -> ``step_id`` is None -> the terminal
        call must never raise and must emit nothing."""
        from trid3nt_server.server.turn.compaction import complete_compaction_card

        n_before = len(sink.frames)
        await complete_compaction_card(
            emitter=emitter, step_id=None, before_tokens=100, after_tokens=50
        )
        assert len(sink.frames) == n_before

    def test_rename_step_unknown_id_is_noop(self, emitter: PipelineEmitter) -> None:
        # Must not raise for an id the emitter never minted.
        emitter.rename_step("does-not-exist", name="whatever")

    def test_compaction_complete_label_rounds_and_floors_at_1k(self) -> None:
        from trid3nt_harness.model.guards.context_budget import compaction_complete_label

        assert compaction_complete_label(12800, 3900) == "Conversation compacted (13k -> 4k tokens)"
        assert compaction_complete_label(400, 100) == "Conversation compacted (1k -> 1k tokens)"
        assert compaction_complete_label(0, 0) == "Conversation compacted (0k -> 0k tokens)"


#


@pytest.mark.asyncio
async def test_legend_on_layer_uri_flows_to_session_state(
    emitter: PipelineEmitter, sink: _CapturingSink
) -> None:
    """A ``LayerURI`` that carries a ``legend`` (composer / Pelicun path) emits it
    on the ``ProjectLayerSummary`` in the next session-state envelope."""
    from trid3nt_contracts.execution import LegendKey

    layer = LayerURI(
        layer_id="pelicun_1",
        name="Pelicun damage",
        layer_type="vector",
        uri="s3://b/pelicun.fgb",
        legend=LegendKey(
            kind="classed",
            vmin=0.0,
            vmax=4.0,
            units="damage_state",
        ),
    )
    await emitter.add_loaded_layer(layer)

    summary = _session_frames(sink)[-1]["payload"]["loaded_layers"][-1]
    assert summary["legend"] is not None
    assert summary["legend"]["units"] == "damage_state"
    assert summary["legend"]["kind"] == "classed"
    assert summary["legend"]["vmin"] == 0.0 and summary["legend"]["vmax"] == 4.0


@pytest.mark.asyncio
async def test_legend_lifted_from_publish_stash_by_uri(
    emitter: PipelineEmitter, sink: _CapturingSink
) -> None:
    """The atomic publish_layer wrap-site rebuilds a LayerURI WITHOUT a legend; the
    emitter lifts the legend publish_layer stashed by that uri onto the summary
    (the continuous-raster path)."""
    from trid3nt.render.publish import _stash_legend_for_uri
    from trid3nt_contracts.execution import LegendKey

    cog_uri = "s3://b/x.tif"
    _stash_legend_for_uri(
        cog_uri,
        LegendKey(kind="continuous", colormap="ylgnbu", vmin=0.0, vmax=3.0, units="m"),
    )
    # The wrap-site rebuilds the LayerURI from the bare string -> no legend on it.
    layer = LayerURI(
        layer_id="flood_1",
        name="flood_1",
        layer_type="raster",
        uri=cog_uri,
    )
    assert layer.legend is None  # the wrap-site cannot set it
    await emitter.add_loaded_layer(layer)

    summary = _session_frames(sink)[-1]["payload"]["loaded_layers"][-1]
    assert summary["legend"] is not None
    assert summary["legend"]["kind"] == "continuous"
    assert summary["legend"]["colormap"] == "ylgnbu"
    assert summary["legend"]["vmin"] == 0.0 and summary["legend"]["vmax"] == 3.0


@pytest.mark.asyncio
async def test_legacy_layer_without_legend_emits_null_legend(
    emitter: PipelineEmitter, sink: _CapturingSink
) -> None:
    """BACKWARD-COMPAT: a layer with no legend (and nothing stashed for its uri)
    carries ``legend=None`` -> the web legacy style_preset path renders it as
    before."""
    layer = _make_layer("gs://b/legacy-dem.tif", layer_id="legacy_dem_1")
    await emitter.add_loaded_layer(layer)

    summary = _session_frames(sink)[-1]["payload"]["loaded_layers"][-1]
    assert summary["legend"] is None


def test_a_long_error_message_keeps_its_first_line_and_its_end():
    from trid3nt_server.render.pipeline_emitter import PipelineEmitter

    message = "solve failed\n" + "banner line\n" * 200 + "GEOELT: ELEMENT 8712 : NEGATIVE DETERMINANT"
    out = PipelineEmitter._truncate_message(message)
    assert len(out) <= PipelineEmitter.ERROR_MESSAGE_MAX_LEN
    assert out.startswith("solve failed\n") and out.endswith("NEGATIVE DETERMINANT")
    assert "[...]" in out
    assert PipelineEmitter._truncate_message("short") == "short"
