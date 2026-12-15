"""The map backend of the display interface: a fetched INPUT surfaced as a ``role="context"`` layer.

A host that owns a map registers ``backend`` with ``display.register_backend``. A row's render declaration is the
switch, so a source returning a renderable LayerURI is published by reference when the fetch ran inside a
composer. Best-effort, and a uri is surfaced once per session."""

from __future__ import annotations

import asyncio
import hashlib
import logging
from typing import Any, Callable

from trid3nt_contracts.execution import LayerURI
from trid3nt_contracts.source_spec import SourceSpec

logger = logging.getLogger("trid3nt.render.map_display")

__all__ = ["backend", "maybe_emit_input_on_fetch", "input_layer_name"]


def _short_hash(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:12]


def input_layer_name(
    spec: SourceSpec, params: dict[str, Any], purpose: str | None
) -> str:
    """Build ``Input: <what> (<source>[, <datum>])``; ``<what>`` is ``purpose``, else ``variable`` / ``product``, else the source class."""
    variable = params.get("variable") or params.get("product") or spec.source_class
    if isinstance(purpose, str) and purpose.strip():
        what = purpose.strip()
    else:
        what = str(variable).replace("_", " ")
    parts = [spec.source_class]
    if spec.vertical_datum:
        parts.append(f"datum {spec.vertical_datum}")
    return f"Input: {what} ({', '.join(parts)})"


def _drive_emit(emitter: Any, coro_factory: Callable[[], Any]) -> None:
    """Drive an async emit onto the emitter's bound loop from any thread: a worker thread WAITS, the loop thread fires-and-forgets (waiting deadlocks)."""
    try:
        running = asyncio.get_running_loop()
    except RuntimeError:
        running = None

    loop = getattr(emitter, "_bound_loop", None)
    if loop is not None and loop.is_running() and running is not loop:
        fut = asyncio.run_coroutine_threadsafe(coro_factory(), loop)
        fut.result(timeout=60)
        return

    if running is not None:
        task = running.create_task(coro_factory())
        pending = getattr(emitter, "_pending_input_emit_tasks", None)
        if pending is None:
            pending = set()
            emitter._pending_input_emit_tasks = pending
        pending.add(task)
        task.add_done_callback(pending.discard)
        return

    asyncio.run(coro_factory())


def maybe_emit_input_on_fetch(
    spec: SourceSpec,
    params: dict[str, Any],
    layer: LayerURI,
    *,
    visualize: Any,
    purpose: str | None,
) -> None:
    """Surface ``layer`` as a role=context input IFF an emitter is bound, this is not the fetcher's direct dispatch, output is renderable and the uri is new; NEVER raises."""
    try:
        # visualize=False suppresses a PROBE fetch of otherwise visualizable data.
        if visualize is False:
            return
        from trid3nt.render.emission import current_emitter, dispatched_tool_name

        emitter = current_emitter()
        if emitter is None:
            return
        # A DIRECT chat dispatch is already emitted by the tool wrapper; only the nested mode is this seam's.
        if dispatched_tool_name() == spec.name:
            return
        if spec.output.layer_type not in ("raster", "vector"):
            return
        uri = (layer.uri or "").strip()
        if not uri:
            return
        seen = getattr(emitter, "_emitted_input_uris", None)
        if seen is None:
            seen = set()
            emitter._emitted_input_uris = seen
        if uri in seen:
            return
        seen.add(uri)

        name = input_layer_name(spec, params, purpose)
        layer_id = f"input-{spec.source_class}-{_short_hash(uri)}"

        from trid3nt.render.layer_uri_emit import (
            publish_input_layer,
            publish_raster_input_cog,
        )

        if spec.output.layer_type == "raster":
            def _coro() -> Any:
                return publish_raster_input_cog(
                    emitter,
                    cog_uri=uri,
                    layer_id=layer_id,
                    name=name,
                    style=layer.style,
                    role="context",
                    notes=layer.notes,
                )
        else:
            input_layer = layer.model_copy(
                update={
                    "layer_id": layer_id,
                    "name": name,
                    "role": "context",
                    "bbox": None,
                }
            )

            def _coro() -> Any:
                return publish_input_layer(emitter, input_layer, role="context")

        _drive_emit(emitter, _coro)
    except Exception as exc:  # noqa: BLE001 -- input surfacing is NEVER fatal
        logger.warning(
            "map_display: failed to surface fetched input for %s (non-fatal, "
            "the fetch is unaffected): %s",
            spec.name,
            exc,
        )


class MapDisplay:
    """The map as a display backend: it takes the fetched inputs; layers and charts reach it through publish."""

    def fetched(self, spec: SourceSpec, params: dict[str, Any], layer: LayerURI, *,
                visualize: Any, purpose: str | None) -> None:
        maybe_emit_input_on_fetch(spec, params, layer, visualize=visualize, purpose=purpose)


backend = MapDisplay()
