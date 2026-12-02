"""QGIS-session operations: ``run_pyqgis`` and ``run_qgis_algorithm``.

``run_pyqgis`` executes a PyQGIS snippet in the user's QGIS session and REFUSES without ``confirmed=True``: the dispatch
layer strips a model-supplied flag, presents the approval card, and re-dispatches with the flag only on the user's
approval. ``run_qgis_algorithm`` runs one Processing algorithm over case layers; each output becomes a case layer.
"""

from __future__ import annotations

import asyncio
import os
from typing import Any

from trid3nt_contracts import new_ulid
from trid3nt_contracts.execution import LayerURI, layer_seed
from trid3nt_contracts.tool_registry import AtomicToolMetadata

from trid3nt.session.processing import SessionProcessingFailedError, run_in_session
from trid3nt.entries import register_entry

__all__ = ["CodeExecConfirmationRequired", "QgisLayerURI", "run_pyqgis", "run_qgis_algorithm"]

_PYQGIS_METADATA = AtomicToolMetadata(
    name="run_pyqgis",
    ttl_class="live-no-cache",
    source_class="workflow_dispatch",
)

_ALGORITHM_METADATA = AtomicToolMetadata(
    name="run_qgis_algorithm",
    ttl_class="live-no-cache",
    source_class="workflow_dispatch",
)


class CodeExecConfirmationRequired(RuntimeError):
    """Raised when ``run_pyqgis`` is invoked without ``confirmed=True`` - the
    fail-closed guard. ``retryable=False``: no retry gets past a missing user
    approval, the gate has to run."""

    error_code: str = "CODE_EXEC_CONFIRMATION_REQUIRED"
    retryable: bool = False

    def __init__(self, code_exec_id: str | None = None) -> None:
        super().__init__(
            "run_pyqgis requires user confirmation before running: the server "
            "emits a code-exec-request card and awaits approval, then re-dispatches "
            "with confirmed=True. This call had confirmed=False"
            + (f" (code_exec_id={code_exec_id})" if code_exec_id else "")
            + "."
        )
        self.code_exec_id = code_exec_id


@register_entry("qgis",
    _PYQGIS_METADATA,
    read_only_hint=False,
    open_world_hint=False,
    destructive_hint=False,
    idempotent_hint=False,
)
async def run_pyqgis(
    code: str,
    rationale: str | None = None,
    *,
    confirmed: bool = False,
    code_exec_id: str | None = None,
    # absorb model-invented kwargs.
    **_extra_ignored: Any,
) -> dict[str, Any]:
    """Run a PyQGIS snippet in the user's QGIS session; the user approves the exact code first.

    ROUTING: what the QGIS session can do that no tool and no single Processing
    algorithm covers - read or edit the features and attributes of a canvas
    layer, chain several algorithms, style or group layers, compute a number or
    a table over a layer's own data, drive the temporal controller. NOT for
    fetching data (`find_sources` then `fetch`) and NOT for one standard algorithm
    (run_qgis_algorithm).

    The code runs in the session's Python with `iface`, `QgsProject`,
    `processing` and the qgis.core names available; reach a layer by its canvas
    name through QgsProject.instance().mapLayersByName(name). Assign the answer
    to `result` (a JSON-serializable value); what the snippet prints comes back
    as stdout. A short `rationale` captions the approval card. Example, a number
    over a result layer: `layer = QgsProject.instance().mapLayersByName("Flood depth (peak)")[0]`,
    `stats = layer.dataProvider().bandStatistics(1, QgsRasterBandStats.All)`,
    `result = {"max_m": stats.maximumValue, "mean_m": stats.mean}`.

    Returns {status, result, stdout} or the session's error verbatim. A denied
    card is a refusal: never re-issue the same snippet unless the user asks.
    """
    if not confirmed:
        raise CodeExecConfirmationRequired(code_exec_id)
    if not isinstance(code, str) or not code.strip():
        raise SessionProcessingFailedError("code must be a non-empty Python snippet")
    cx_id = code_exec_id or new_ulid()
    response = await run_in_session(kind="code", code=code, code_exec_id=cx_id)
    return {
        "status": "ok",
        "result": (response.result or {}).get("value"),
        "stdout": response.stdout,
        "code_exec_id": cx_id,
    }


#: What an output says about its values, carried from the layer it was computed
#: from: the zero it is counted from, the shift that zero publishes, and the
#: quantity. A key the input layers state differently is carried by none.
_INHERITED = ("vertical_datum", "datum_offset_m", "datum_offset_frame", "quantity")


class QgisLayerURI(LayerURI):
    """One algorithm output as a case layer, with the CRS and extent QGIS read."""

    algorithm: str
    crs: str | None = None
    extent: list[float] = []
    outputs: dict[str, Any] = {}


def _inherited(params: dict[str, Any]) -> dict[str, Any]:
    """The statements every case layer named in ``params`` agrees on."""
    from trid3nt.render.uri_registry import lookup_layer_for_handle

    inputs = [layer for value in params.values() if isinstance(value, str)
              and (layer := lookup_layer_for_handle(value)) is not None]
    out = {}
    for key in _INHERITED:
        stated = {layer[key] for layer in inputs if layer.get(key) is not None}
        if len(stated) == 1:
            out[key] = stated.pop()
    return out


def _readable(params: dict[str, Any]) -> dict[str, Any]:
    """``params`` with every case layer named by its id, a multi-layer list included,
    swapped for its store uri: the session opens a layer by that uri."""
    from trid3nt.render.uri_registry import lookup_uri_for_handle

    def readable(value: Any) -> Any:
        if isinstance(value, str):
            return lookup_uri_for_handle(value) or value
        if isinstance(value, list):
            return [readable(item) for item in value]
        return value

    return {key: readable(value) for key, value in params.items()}


def _case_layer(algorithm: str, output: dict[str, Any], **fields: Any) -> QgisLayerURI:
    """The file one output was written to, put in the runs bucket -> its layer."""
    from trid3nt.store import objects as storage

    # A GeoPackage source names its table after a '|'; the file is before it.
    path = str(output.get("source") or "").split("|", 1)[0]
    if not os.path.isfile(path):
        raise SessionProcessingFailedError(
            f"{algorithm} wrote its output to {output.get('source')!r}, which is "
            "no file this server can read, so it cannot become a case layer")
    seed = layer_seed()
    bucket = storage.runs_bucket()
    key = f"qgis-{seed}/{os.path.basename(path)}"
    with open(path, "rb") as written:
        storage.client().put_object(Bucket=bucket, Key=key, Body=written.read())
    return QgisLayerURI.published(
        "qgis", seed=seed, name=output.get("layer_name") or algorithm,
        layer_type=output.get("kind") or "raster", uri=f"s3://{bucket}/{key}",
        algorithm=algorithm, crs=output.get("crs"),
        extent=output.get("extent") or [], **fields)


@register_entry("qgis",
    _ALGORITHM_METADATA,
    read_only_hint=False,
    open_world_hint=False,
    destructive_hint=False,
    idempotent_hint=False,
)
async def run_qgis_algorithm(
    algorithm: str,
    params: dict[str, Any] | None = None,
    # absorb model-invented kwargs.
    **_extra_ignored: Any,
) -> Any:
    """Run a QGIS Processing algorithm in the user's QGIS session over case layers.

    ROUTING: any standard geoprocessing on a layer ALREADY on the map - slope,
    aspect, hillshade, contours (native:slope, native:aspect, native:hillshade,
    gdal:contour), clip or mask (gdal:cliprasterbymasklayer, native:clip), zonal
    statistics (native:zonalstatisticsfb), raster calculator (native:rastercalc),
    buffer, dissolve, reproject, resample, polygonize, NDVI or any band math.
    NOT for fetching data: `find_sources` then `fetch` first, then run over the
    fetched layer by its canvas name; never pass a bbox or a URI to fetch from.
    NOT for a simulation.

    `algorithm` is the Processing id `provider:name` as the QGIS Processing
    algorithm reference lists it; `params` are that algorithm's own parameters,
    a layer given by its layer id or its canvas layer NAME. Leave OUTPUT unset.

    Returns each output as a NEW CASE LAYER (layer_id, name, uri, crs, extent,
    and the vertical datum, datum shift and quantity the input layer carried):
    name that layer_id in the next call. An algorithm that writes no layer
    returns its values; a failure returns the algorithm's error verbatim.
    """
    if not isinstance(algorithm, str) or not algorithm.strip():
        raise SessionProcessingFailedError(
            f"algorithm must be a Processing id like 'native:slope'; got {algorithm!r}"
        )
    if params is not None and not isinstance(params, dict):
        raise SessionProcessingFailedError(
            f"params must be a mapping of the algorithm's parameters; got {type(params).__name__}"
        )
    algorithm = algorithm.strip()
    response = await run_in_session(
        kind="algorithm", algorithm=algorithm, params=_readable(params or {}))
    result = dict(response.result or {})
    outputs = [layer for layer in result.pop("layers", None) or [result]
               if layer.get("source")]
    if not outputs:
        return {"status": "ok", "algorithm": algorithm, **result}
    inherited = _inherited(params or {})
    layers = [await asyncio.to_thread(_case_layer, algorithm, output,
                                      outputs=result.get("outputs") or {}, **inherited)
              for output in outputs]
    return layers[0] if len(layers) == 1 else layers
