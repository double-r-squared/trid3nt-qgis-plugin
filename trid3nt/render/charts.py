"""Chart emission: the one Vega-Lite chart-envelope builder and its read helpers.

Every chart tool and engine postprocessor routes its spec through
``build_chart_payload``. ``generate_chart``, the one generic chart tool, is registered here.
"""

from __future__ import annotations

import logging
import math
import os
import tempfile
from typing import Any

import numpy as np

from trid3nt_contracts import new_ulid
from trid3nt_contracts.chart_contracts import ChartEmissionPayload
from trid3nt_contracts.tool_registry import AtomicToolMetadata

from trid3nt.tools import register_tool

__all__ = [
    "ChartToolError",
    "build_chart_payload",
    "is_chart_emission_result",
    "build_budget_partition_chart",
    "generate_chart",
]

logger = logging.getLogger("trid3nt.render.charts")


#: Maximum inline rows in a Vega-Lite spec's ``data.values``, so the wire envelope and its function_response stay small.
_MAX_ROWS = 2000

#: Maximum raster cells sampled for a histogram; sampling caps read cost, and a fixed RNG seed keeps the chart stable across calls.
_RASTER_SAMPLE_CAP = 500_000

#: Vega-Lite v5 schema URL; declaring it passes the contract's structural check.
_VEGA_LITE_V5_SCHEMA = "https://vega.github.io/schema/vega-lite/v5.json"

_SAMPLE_SEED = 1730000000

_RASTER_EXTS = {".tif", ".tiff", ".img", ".vrt", ".nc"}

_VECTOR_EXTS = {".fgb", ".geojson", ".gpkg", ".shp", ".json", ".gml", ".kml"}


class ChartToolError(RuntimeError):
    """Raised when a chart-generation tool cannot produce a chart.

    ``error_code`` is a SCREAMING_SNAKE_CASE code the retry surface reads.
    """

    def __init__(self, error_code: str, message: str, *, retryable: bool = False) -> None:
        super().__init__(message)
        self.error_code = error_code
        self.retryable = retryable


def _download_uri_bytes(uri: str, storage_client: object | None = None) -> bytes:
    """``storage_client`` is ignored: object-store reads route through boto3."""
    del storage_client
    # The shared boto3 reader, never s3fs: only boto3 picks up the instance role.
    if uri.startswith("s3://"):
        from trid3nt.sources.cache import read_object_bytes_s3

        try:
            return read_object_bytes_s3(uri)
        except Exception as exc:  # noqa: BLE001
            raise ChartToolError(
                "DOWNLOAD_FAILED",
                f"S3 download failed for {uri!r}: {exc}",
                retryable=True,
            ) from exc
    try:
        with open(uri, "rb") as f:
            return f.read()
    except OSError as exc:
        raise ChartToolError(
            "DOWNLOAD_FAILED", f"Could not read local path {uri!r}: {exc}"
        ) from exc

def _materialize_uri(uri: str, tmpdir: str, label: str, storage_client: object | None = None) -> str:
    """Return a local file path for the given URI (downloads ``s3://`` to tmpdir)."""
    if uri.startswith("s3://"):
        name = uri.rstrip("/").rsplit("/", 1)[-1] or f"{label}.bin"
        local_path = os.path.join(tmpdir, f"{label}_{name}")
        data = _download_uri_bytes(uri, storage_client)
        with open(local_path, "wb") as f:
            f.write(data)
        return local_path
    return uri

def _layer_type(uri: str) -> str:
    """Return ``"raster"`` or ``"vector"`` by extension, or by probing."""
    ext = os.path.splitext(uri.split("?")[0].rstrip("/"))[-1].lower()
    if ext in _RASTER_EXTS:
        return "raster"
    if ext in _VECTOR_EXTS:
        return "vector"
    try:
        import rasterio

        with rasterio.open(uri):
            return "raster"
    except Exception:  # noqa: BLE001
        return "vector"

def _read_geodataframe(local_path: str):  # type: ignore[return]
    """Read a vector file into a GeoDataFrame (typed error on failure)."""
    try:
        import geopandas as gpd  # type: ignore[import-not-found]

        return gpd.read_file(local_path)
    except Exception as exc:  # noqa: BLE001
        raise ChartToolError(
            "LAYER_OPEN_FAILED", f"Could not open vector layer {local_path!r}: {exc}"
        ) from exc


def _validate_uri(uri: object, field: str) -> str:
    if not isinstance(uri, str) or not uri.strip():
        raise ChartToolError(
            "DOWNLOAD_FAILED", f"{field} must be a non-empty URI string; got {uri!r}"
        )
    return uri.strip()


def build_chart_payload(
    *,
    vega_lite_spec: dict[str, Any],
    title: str,
    caption: str | None = None,
    source_layer_uri: str | None = None,
    created_turn_id: str | None = None,
) -> dict[str, Any]:
    """Wrap a Vega-Lite spec in a validated ``ChartEmissionPayload`` dict.

    Forces the v5 ``$schema`` and caps inline ``data.values`` at ``_MAX_ROWS``.
    """
    spec = dict(vega_lite_spec)
    spec.setdefault("$schema", _VEGA_LITE_V5_SCHEMA)

    data = spec.get("data")
    if isinstance(data, dict) and isinstance(data.get("values"), list):
        values = data["values"]
        if len(values) > _MAX_ROWS:
            spec = {**spec, "data": {**data, "values": values[:_MAX_ROWS]}}
            logger.warning(
                "chart inline data clipped from %d to %d rows (title=%r)",
                len(values),
                _MAX_ROWS,
                title,
            )

    payload = ChartEmissionPayload(
        chart_id=new_ulid(),
        vega_lite_spec=spec,
        title=title,
        caption=caption,
        source_layer_uri=source_layer_uri,
        created_turn_id=created_turn_id,
    )
    return payload.model_dump(mode="json")

def is_chart_emission_result(result: Any) -> bool:
    """True iff ``result`` is a ChartEmissionPayload-shaped dict.

    The discriminator is ``envelope_type == "chart-emission"`` plus a dict spec.
    """
    return (
        isinstance(result, dict)
        and result.get("envelope_type") == "chart-emission"
        and isinstance(result.get("vega_lite_spec"), dict)
        and isinstance(result.get("chart_id"), str)
    )

# Every number is a real parsed engine output. When the required series is absent or empty a builder returns ``None``: no chart rather than an invented one.


def build_budget_partition_chart(
    *,
    budget_partition_m3_day: dict[str, float],
    source_layer_uri: str | None = None,
    created_turn_id: str | None = None,
) -> dict[str, Any] | None:
    """Build a signed inflow/outflow bar chart from a MODFLOW CBC partition.
    Flows are m^3/day under the MF6 sign (+ = into the aquifer); ``None`` when
    the partition is empty.
    """
    if not budget_partition_m3_day:
        return None
    rows: list[dict[str, Any]] = []
    for term, value in budget_partition_m3_day.items():
        q = float(value)
        rows.append(
            {
                "term": str(term),
                "flow_m3_day": q,
                "direction": "inflow" if q >= 0 else "outflow",
            }
        )
    if not rows:
        return None
    rows.sort(key=lambda r: r["flow_m3_day"], reverse=True)

    spec = {
        "title": "Groundwater budget partition",
        "data": {"values": rows},
        "mark": {"type": "bar", "tooltip": True},
        "encoding": {
            "x": {
                "field": "term",
                "type": "nominal",
                "title": "budget term",
                "sort": [r["term"] for r in rows],
            },
            "y": {
                "field": "flow_m3_day",
                "type": "quantitative",
                "title": "flow (m^3/day, + = into aquifer)",
            },
            "color": {
                "field": "direction",
                "type": "nominal",
                "scale": {
                    "domain": ["inflow", "outflow"],
                    "range": ["#1d6fb8", "#c1121f"],
                },
                "title": "direction",
            },
        },
        "width": "container",
    }
    total_in = sum(r["flow_m3_day"] for r in rows if r["flow_m3_day"] >= 0)
    total_out = sum(-r["flow_m3_day"] for r in rows if r["flow_m3_day"] < 0)
    caption = (
        f"{len(rows)} budget terms · inflow {total_in:,.3g} m^3/day · "
        f"outflow {total_out:,.3g} m^3/day (+ = into the aquifer)"
    )
    return build_chart_payload(
        vega_lite_spec=spec,
        title="Groundwater budget partition",
        caption=caption,
        source_layer_uri=source_layer_uri,
        created_turn_id=created_turn_id,
    )


def _sample_raster_values(local_path: str) -> np.ndarray:
    """At most ``_RASTER_SAMPLE_CAP`` valid cells, deterministically seeded."""
    try:
        import rasterio
    except ImportError as exc:
        raise ChartToolError("LAYER_OPEN_FAILED", "rasterio not available") from exc

    try:
        with rasterio.open(local_path) as src:
            data = src.read(1).astype(np.float64)
            nodata = src.nodata
    except Exception as exc:  # noqa: BLE001
        raise ChartToolError(
            "LAYER_OPEN_FAILED", f"Could not open raster {local_path!r}: {exc}"
        ) from exc

    flat = data.ravel()
    if nodata is not None and not (isinstance(nodata, float) and math.isnan(nodata)):
        valid = flat[(flat != nodata) & np.isfinite(flat)]
    else:
        valid = flat[np.isfinite(flat)]

    if valid.size > _RASTER_SAMPLE_CAP:
        rng = np.random.default_rng(_SAMPLE_SEED)
        idx = rng.choice(valid.size, size=_RASTER_SAMPLE_CAP, replace=False)
        valid = valid[idx]
    return valid


_GENERATE_CHART_META = AtomicToolMetadata(
    name="generate_chart",
    ttl_class="dynamic-1h",
    source_class="chart_tools",
    supports_global_query=False,
)

#: Vega-Lite spec keys that can nest sub-views carrying their own ``mark``.
_VIEW_CONTAINER_KEYS = ("layer", "hconcat", "vconcat", "concat", "spec")


def _normalize_mark(view: dict[str, Any]) -> None:
    """Force ``mark.tooltip = true`` on a single-view ``view``, converting a string
    mark to its dict form; ``mark.type == "image"`` raises.
    """
    mark = view.get("mark")
    if mark is None:
        return
    if isinstance(mark, str):
        mark = {"type": mark}
    elif isinstance(mark, dict):
        mark = dict(mark)
    else:
        return
    if str(mark.get("type", "")).lower() == "image":
        raise ChartToolError(
            "IMAGE_MARK_REJECTED",
            "generate_chart emits INTERACTIVE Vega-Lite charts; an 'image' "
            "(rasterized PNG) mark is not allowed. Use a real mark (bar / line "
            "/ point / rect / area / rule) with encodings.",
        )
    if not mark.get("tooltip"):
        mark["tooltip"] = True
    view["mark"] = mark


def _ensure_interactive(spec: dict[str, Any]) -> bool:
    """Recursively stamp ``tooltip`` on every mark in ``spec``; True when at least
    one mark was found anywhere in it, so a mark-less spec can be refused.
    """
    found = False
    if "mark" in spec:
        _normalize_mark(spec)
        found = True
    for key in _VIEW_CONTAINER_KEYS:
        child = spec.get(key)
        if isinstance(child, dict):
            found = _ensure_interactive(child) or found
        elif isinstance(child, list):
            for sub in child:
                if isinstance(sub, dict):
                    found = _ensure_interactive(sub) or found
    return found


def _records_from_layer(layer_uri: str, storage_client: object | None) -> list[dict[str, Any]]:
    """Raw rows for inline chart data, capped at ``_MAX_ROWS``: vector -> one row
    per feature, geometry dropped; raster -> one ``{"value": cell}`` per valid cell.
    """
    with tempfile.TemporaryDirectory() as tmpdir:
        local = _materialize_uri(layer_uri, tmpdir, "layer", storage_client)
        if _layer_type(local) == "raster":
            values = _sample_raster_values(local)
            rows = [{"value": float(v)} for v in values[:_MAX_ROWS]]
        else:
            gdf = _read_geodataframe(local)
            cols = [c for c in gdf.columns if c != "geometry"]
            rows = [
                {c: _json_safe(row[c]) for c in cols}
                for _, row in gdf.head(_MAX_ROWS).iterrows()
            ]
    if not rows:
        raise ChartToolError("NO_DATA", f"Layer {layer_uri!r} yielded zero chartable rows.")
    return rows


def _json_safe(value: Any) -> Any:
    """Coerce a geopandas cell to a JSON-serializable scalar for the inline spec."""
    import math

    if value is None:
        return None
    if isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    try:
        f = float(value)
        return f if math.isfinite(f) else None
    except (TypeError, ValueError):
        return str(value)


@register_tool(
    _GENERATE_CHART_META,
    read_only_hint=True,
    open_world_hint=False,
    destructive_hint=False,
    idempotent_hint=True,
)
def generate_chart(
    vega_lite_spec: dict[str, Any],
    title: str,
    caption: str | None = None,
    layer_uri: str | None = None,
    records: list[dict[str, Any]] | None = None,
    *,
    _storage_client: object | None = None,
    _created_turn_id: str | None = None,
    **_extra_ignored: Any,
) -> dict[str, Any]:
    """Render an interactive Vega-Lite chart from a caller-composed spec.

    Use for ANY chart the user asks to SEE: histogram, value-vs-time series,
    damage-state (DS0..DS4) bars, choropleth class breaks, scatter, heatmap.
    Compose bins / classes / series in the session with an approved PyQGIS snippet
    and pass them as ``records``. Do NOT use for a numeric answer; a layer
    renders on the map by itself.

    Params:
        vega_lite_spec: Vega-Lite v5 dict; supply ``mark`` (bar / line /
            point / rect / area / rule) and ``encoding``. Every mark is forced
            interactive; an ``image`` mark is rejected.
        title: non-empty. caption: one optional line under the chart.
        records: inline rows, injected as ``data.values``; wins over
            ``layer_uri``. Capped at 2000 rows.
        layer_uri: layer read for rows when ``records`` is absent - vector
            attributes, or sampled raster ``{"value": ...}``.

    Raises ChartToolError: NO_MARK, IMAGE_MARK_REJECTED, NO_DATA.
    """
    if not isinstance(vega_lite_spec, dict):
        raise ChartToolError(
            "NO_MARK",
            f"vega_lite_spec must be a dict Vega-Lite spec; got {type(vega_lite_spec).__name__}.",
        )
    if not isinstance(title, str) or not title.strip():
        raise ChartToolError("NO_DATA", "title must be a non-empty string.")

    spec = dict(vega_lite_spec)

    resolved: list[dict[str, Any]] | None = None
    source_uri: str | None = None
    if records is not None:
        if not isinstance(records, list):
            raise ChartToolError(
                "NO_DATA", f"records must be a list of row dicts; got {type(records).__name__}."
            )
        resolved = [r for r in records if isinstance(r, dict)]
    elif layer_uri is not None:
        source_uri = _validate_uri(layer_uri, "layer_uri")
        resolved = _records_from_layer(source_uri, _storage_client)

    if resolved is not None:
        spec["data"] = {"values": resolved}

    if not _ensure_interactive(spec):
        raise ChartToolError(
            "NO_MARK",
            "vega_lite_spec has no 'mark' to draw (no top-level mark and no "
            "layer/concat sub-view with a mark). Add a mark + encoding.",
        )

    return build_chart_payload(
        vega_lite_spec=spec,
        title=title,
        caption=caption,
        source_layer_uri=source_uri,
        created_turn_id=_created_turn_id,
    )
