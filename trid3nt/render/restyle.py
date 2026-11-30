"""THE styling seam: the row a producer declared, and the ask a reader lays over it; ``restyle_layer``, the tool that
lays one, is registered here.

Both ends of one decision live here, so two products of one quantity cannot be painted by two rules. All of it is
display state: a restyle recomputes nothing and is journaled with the sentence the legend ends up saying.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Literal

from trid3nt_contracts.tool_registry import AtomicToolMetadata

from trid3nt.render import presets
from trid3nt.render.presets import Resolved, Scale
from trid3nt.inputs.run_notes import journal_note
from trid3nt.routines import OpsError
from trid3nt.tools import register_tool

logger = logging.getLogger("trid3nt.render.restyle")

__all__ = ["RestyleError", "apply_style", "restyle_layer", "restyled_row", "scale_override",
           "set_hidden", "set_name"]


class RestyleError(RuntimeError):
    """The layer cannot be re-painted, and saying why beats painting nothing."""

    error_code = "RESTYLE_FAILED"

    def __init__(self, message: str, *, error_code: str = "RESTYLE_FAILED") -> None:
        super().__init__(message)
        self.error_code = error_code


def scale_override(*, policy: str | None = None,
                   value_range: tuple[float, float] | None = None,
                   transform: str | None = None,
                   clip: tuple[float, float] | None = None) -> Scale | None:
    """The caller's scale ASK in the preset vocabulary, or ``None``."""
    # ``None`` rather than an empty spec, so the resolver falls through to the declared row instead of merging defaults over it.
    if policy is None and value_range is None and transform is None and clip is None:
        return None
    return Scale(
        policy=policy or "data",
        range=tuple(value_range) if value_range else None,   # type: ignore[arg-type]
        transform=transform or "linear",
        clip=tuple(clip) if clip else None,                  # type: ignore[arg-type]
    )


def restyled_row(declared: dict[str, Any] | None, *,
                 kind: str | None = None,
                 ramp: str | None = None,
                 units: str | None = None) -> dict[str, Any]:
    """The declared row with the caller's presentation asks laid over it.

    A kind override re-shapes the layer; the rest parameterise the shape it has.
    """
    row = dict(declared or {})
    if kind is not None:
        if kind not in presets.KINDS:
            raise RestyleError(
                f"{kind!r} is not one of the four preset kinds "
                f"{list(presets.KINDS)}.", error_code="STYLE_KIND_UNKNOWN")
        row["kind"] = kind
    if ramp is not None:
        row["ramp"] = ramp
    if units is not None:
        row["units"] = units
    return row


async def set_hidden(layer_id: str, hidden: bool) -> bool:
    """Take a layer off the canvas, or put it back. The un-emit.

    False when no emitter is bound or the session never loaded that layer.
    """
    from trid3nt.render.emission import current_emitter

    emitter = current_emitter()
    if emitter is None:
        return False
    return await emitter.set_layer_visible(layer_id, not hidden)


async def set_name(layer_id: str, name: str) -> bool:
    """Rename a layer on the canvas. The retitle.

    False when no emitter is bound or the session never loaded that layer.
    """
    from trid3nt.render.emission import current_emitter

    emitter = current_emitter()
    if emitter is None:
        return False
    return await emitter.set_layer_name(layer_id, name)


def apply_style(*, layer_uri: str, layer_id: str,
                declared: dict[str, Any] | None = None,
                kind: str | None = None,
                ramp: str | None = None,
                units: str | None = None,
                policy: str | None = None,
                value_range: tuple[float, float] | None = None,
                transform: str | None = None,
                clip: tuple[float, float] | None = None,
                shared: tuple[float, float] | None = None) -> Resolved:
    """Re-emit one published layer's display face under the caller's asks.

    Returns the RESOLVED preset - what the resolver decided, not what was asked.
    """
    if not layer_uri or not layer_id:
        raise RestyleError("a restyle needs both the layer's uri and its layer id.")

    from trid3nt.render.publish import publish_layer

    row = restyled_row(declared, kind=kind, ramp=ramp, units=units)
    override = scale_override(policy=policy, value_range=value_range,
                              transform=transform, clip=clip)
    publish_layer(layer_uri=layer_uri, layer_id=layer_id, style=row,
                  scale=override, shared_range=shared)
    resolved = presets.resolve(presets.from_row(row), override=override,
                               shared=shared, read_range=_range_reader(layer_uri))
    journal_note(f"restyle {layer_id}: {resolved.legend_note()}")
    return resolved


def _range_reader(layer_uri: str) -> Any:
    from trid3nt.render.publish import _read_raster_bytes

    def _read(scale: Scale) -> tuple[float, float] | None:
        return presets.band_range_reader(_read_raster_bytes(layer_uri))(scale)

    return _read


_METADATA = AtomicToolMetadata(
    name="restyle_layer",
    ttl_class="live-no-cache",
    source_class=None,
)


@register_tool(
    _METADATA,
    read_only_hint=False,
    open_world_hint=False,
    destructive_hint=False,
    idempotent_hint=True,
)
async def restyle_layer(
    layer_ids: list[str] | str | None = None,
    hide: bool | None = None,
    kind: Literal["continuous", "classed", "reference", "mesh"] | None = None,
    ramp: str | None = None,
    title: str | None = None,
    units: str | None = None,
    policy: Literal["data", "fixed"] | None = None,
    min_value: float | None = None,
    max_value: float | None = None,
    transform: Literal["linear", "log", "sqrt", "percentile"] | None = None,
    clip_low: float | None = None,
    clip_high: float | None = None,
    shared_scale: bool = False,
    **_extra_ignored: Any,
) -> dict[str, Any]:
    """RE-PAINT, RENAME or HIDE layers already on the map - zero recompute.

    ROUTING: "rescale that layer", "the plume is all one colour, stretch it", "put
    these two on the same scale", "show that on a log scale", "change the colour
    ramp", "clip the outliers out of the legend", "call that layer X", "hide that
    layer", "bring it back". Presentation is DISPLAY STATE: nothing is re-solved and
    no number changes. NOT for creating a layer - it must already be published.

    `title` RENAMES the layer in the user's layer list. `units` is the suffix on
    every legend tick. `hide` suppresses every other argument. `policy="fixed"`
    needs both min_value and max_value; `data` scales to the layer's own values.
    `shared_scale` over several layer_ids paints them all on ONE range.
    `clip_low`/`clip_high` are percentile bounds. An omitted argument keeps what
    the layer was published with.

    Returns `status="ok"` and, per layer, the resolved shape, the new name when
    a title renamed it, plus the LEGEND SENTENCE naming the scale policy and its
    range - narrate that sentence, the colours cannot say it. On failure
    `status="error"` with `error_code`.
    """
    ids = _ids(layer_ids)
    if not ids:
        raise OpsError(
            "RESTYLE_ARGS_INVALID",
            "restyle_layer needs at least one layer_id - the id of a layer that "
            "is already on the map.")
    if kind is not None and kind not in presets.KINDS:
        return _error("STYLE_KIND_UNKNOWN",
                      f"{kind!r} is not one of the four preset kinds "
                      f"{list(presets.KINDS)}.")
    if policy == "fixed" and (min_value is None or max_value is None):
        return _error("RESTYLE_ARGS_INVALID",
                      "policy='fixed' needs both min_value and max_value - a fixed "
                      "scale IS its range.")

    if hide is not None:
        missing = [lid for lid in ids if not await set_hidden(lid, hide)]
        if missing:
            return _error(
                "LAYER_NOT_PUBLISHED",
                f"nothing published {missing} - restyle_layer changes a layer that "
                "is already on the map; it cannot create one.")
        return {"status": "ok", "layers": [{"layer_id": lid, "hidden": hide}
                                           for lid in ids],
                "note": ("removed from the canvas" if hide
                         else "restored to the canvas")}

    resolved_uris = _resolve_uris(ids)
    missing = [lid for lid, uri in resolved_uris.items() if not uri]
    if missing:
        return _error(
            "LAYER_NOT_PUBLISHED",
            f"nothing published {missing} - restyle_layer re-paints a layer that is "
            "already on the map; it cannot create one.")

    if title is not None:
        # The name rides the layer row the client already reads, so the canvas,
        # the layer list and the case's persisted row carry one rename.
        unnamed = [lid for lid in ids if not await set_name(lid, title)]
        if unnamed:
            return _error(
                "LAYER_NOT_PUBLISHED",
                f"nothing published {unnamed} - restyle_layer renames a layer "
                "that is already on the map; it cannot create one.")

    value_range = ((float(min_value), float(max_value))
                   if min_value is not None and max_value is not None else None)
    clip = ((float(clip_low), float(clip_high))
            if clip_low is not None and clip_high is not None else None)

    shared = None
    if shared_scale and len(ids) > 1:
        shared = presets.shared_range(
            _band_range(uri) for uri in resolved_uris.values())
        logger.info("restyle_layer: %d layers share the range %s", len(ids), shared)

    out: list[dict[str, Any]] = []
    for layer_id, uri in resolved_uris.items():
        declared = _declared_row(uri)
        try:
            style = apply_style(layer_uri=uri, layer_id=layer_id,
                                declared=declared, kind=kind, ramp=ramp,
                                units=units, policy=policy,
                                value_range=value_range, transform=transform,
                                clip=clip, shared=shared)
        except RestyleError as exc:
            return _error(exc.error_code, str(exc))
        row = {"layer_id": layer_id, "kind": style.preset.kind,
               "ramp": style.preset.ramp,
               "range": list(style.range) if style.range else None,
               "legend": style.legend_note()}
        if title is not None:
            row["name"] = title
        await asyncio.to_thread(_redraw_view, uri, layer_id, title,
                                restyled_row(declared, kind=kind, ramp=ramp, units=units), style)
        out.append(row)
    return {"status": "ok", "layers": out,
            "shared_scale": bool(shared is not None),
            "note": ("one range across every layer listed" if shared is not None
                     else "each layer on its own resolved range")}


def _redraw_view(uri: str, layer_id: str, title: str | None, row: dict[str, Any], resolved: Resolved) -> None:
    """Replace the image of a run's layer with the layer as it now reads; a layer outside a run has none."""
    from trid3nt.render import display
    from trid3nt.store import objects as storage

    if not uri.startswith("s3://"):
        return
    _scheme, bucket, key = storage.split_object_uri(uri)
    if bucket != storage.runs_bucket():
        return
    low, high = resolved.range if resolved.range else (None, None)
    display.show({"layer_type": "raster", "uri": uri, "layer_id": layer_id, "name": title or layer_id,
                  "style": row, "legend": {"vmin": low, "vmax": high, "units": row.get("units")}},
                 run_id=key.split("/", 1)[0])


def _ids(layer_ids: list[str] | str | None) -> list[str]:
    if layer_ids is None:
        return []
    if isinstance(layer_ids, str):
        return [p.strip() for p in layer_ids.split(",") if p.strip()]
    return [str(p).strip() for p in layer_ids if str(p).strip()]


def _resolve_uris(ids: list[str]) -> dict[str, str | None]:
    from trid3nt.render.uri_registry import lookup_uri_for_handle

    return {layer_id: lookup_uri_for_handle(layer_id) for layer_id in ids}


def _declared_row(uri: str | None) -> dict[str, Any] | None:
    """The row this layer was published under, so a restyle overrides rather
    than replaces it."""
    from trid3nt.render.publish import pop_legend_for_uri

    legend = pop_legend_for_uri(uri or "")
    if legend is None:
        return None
    ramp = legend.colormap if isinstance(legend.colormap, str) else None
    return {"kind": legend.kind, "ramp": ramp,
            "units": legend.units}


def _band_range(uri: str | None) -> tuple[float, float] | None:
    from trid3nt.render.publish import _read_raster_bytes

    if not uri:
        return None
    return presets.band_range_reader(_read_raster_bytes(uri))(presets.Scale())


def _error(code: str, message: str) -> dict[str, Any]:
    logger.warning("restyle_layer %s: %s", code, message)
    return {"status": "error", "error_code": code, "error_message": message}
