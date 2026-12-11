"""QGIS Processing entries and explicitly approved session code."""

from __future__ import annotations

import asyncio
import logging
import os
from typing import Any

from trid3nt_contracts.execution import LayerURI, layer_seed
from trid3nt_contracts.tool_registry import AtomicToolMetadata

from trid3nt.session.processing import SessionProcessingFailedError, approved_code, run_in_session
from trid3nt.entries import register_entry

logger = logging.getLogger("trid3nt.qgis")

async def pyqgis(code: str, rationale: str | None = None) -> dict[str, Any]:
    """Execute exact Python source after the live QGIS session approves it."""
    if not isinstance(code, str) or not code.strip():
        raise SessionProcessingFailedError("State the PyQGIS source to approve.")
    approval, response = await approved_code(code, rationale)
    return {"status": "ok", "result": (response.result or {}).get("value"), "stdout": response.stdout,
            "code_exec_id": approval}


#: What an output says about its values, carried from the layer it was computed
#: from: the zero it is counted from, the shift that zero publishes, the quantity,
#: and the sidecar of what its source returned about itself. A key the input
#: layers state differently is carried by none.
_INHERITED = ("vertical_datum", "datum_offset_m", "datum_offset_frame", "quantity", "metadata_uri")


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
        payload = written.read()
    storage.client().put_object(Bucket=bucket, Key=key, Body=payload)
    layer = QgisLayerURI.published(
        "qgis", seed=seed, name=output.get("layer_name") or algorithm,
        layer_type=output.get("kind") or "raster", uri=f"s3://{bucket}/{key}",
        algorithm=algorithm, crs=output.get("crs"),
        extent=output.get("extent") or [], **fields)
    if layer.layer_type != "raster":
        return layer
    from trid3nt.routines._raster_layers import measured

    try:
        return measured(layer, payload)
    except Exception as exc:  # noqa: BLE001 - an output rasterio cannot read is left unmeasured
        logger.warning("%s: output not measured (%s)", algorithm, exc)
        return layer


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


async def capability(algorithm: str) -> str:
    """Require the live provider to attest the linked Processing output."""
    from trid3nt.assist.compatibility import QGIS_KINDS
    from trid3nt.errors import DeclarationError

    if algorithm not in QGIS_KINDS:
        raise DeclarationError(f"{algorithm} has no verified Processing link contract.",
                               error_code="QGIS_LINK_UNVERIFIED")
    response = await run_in_session(kind="capability", algorithm=algorithm)
    result = response.result or {}
    version = result.get("provider_version")
    if not isinstance(version, str) or not version.startswith(f"{algorithm.partition(':')[0]}:"):
        raise DeclarationError(f"{algorithm} requires an identified Processing provider.",
                               error_code="QGIS_PROVIDER_UNAVAILABLE")
    if "OUTPUT" not in result.get("outputs", ()):
        raise DeclarationError(f"{algorithm} does not publish OUTPUT.", error_code="QGIS_OUTPUT_INVALID")
    return version


async def linked(algorithm: str, version: str, value: Any, options: dict[str, Any]) -> QgisLayerURI:
    """Run the declared Processing edge over verified staged inputs."""
    import tempfile

    from trid3nt.assist.compatibility import QGIS_KINDS
    from trid3nt.errors import DeclarationError
    from trid3nt.routines._raster_layers import staged

    operation = QGIS_KINDS[algorithm]
    layers = {"INPUT": value, **{name: options[name] for name, _ in operation.secondary}}
    with tempfile.TemporaryDirectory(prefix="processing-") as scratch:
        paths = await asyncio.to_thread(lambda: {name: staged(layer, name, scratch) for name, layer in layers.items()})
        response = await run_in_session(kind="algorithm", algorithm=algorithm, provider_version=version, output="OUTPUT",
                                        params={**options, **paths})
    output = response.result or {}
    if (output.get("output") != "OUTPUT" or output.get("kind") != operation.output.form
            or operation.output.geometry and operation.output.geometry not in str(output.get("geometry_type", "")).lower()):
        raise DeclarationError(f"{algorithm} returned an incompatible OUTPUT.", error_code="QGIS_OUTPUT_INVALID")
    if algorithm == "native:clip":
        fields = value if isinstance(value, dict) else vars(value) if hasattr(value, "__dict__") else {}
        metadata = {key: fields[key] for key in (*_INHERITED, "units") if fields.get(key) is not None}
    else:
        metadata = {"quantity": "slope", "units": "degree"}
    return await asyncio.to_thread(_case_layer, algorithm, output, **metadata)


def _entry(id: str):
    return register_entry("qgis", AtomicToolMetadata(name=id, ttl_class="live-no-cache"))


@_entry("native:slope")
async def slope(layer: Any, Z_FACTOR: float) -> QgisLayerURI:
    """Calculate terrain slope in degrees from a DEM raster."""
    return await linked("native:slope", await capability("native:slope"), layer, {"Z_FACTOR": Z_FACTOR})


@_entry("native:clip")
async def clip(layer: Any, OVERLAY: Any) -> QgisLayerURI:
    """Clip vector polygons to a polygon overlay."""
    return await linked("native:clip", await capability("native:clip"), layer, {"OVERLAY": OVERLAY})


@_entry("native:buffer")
async def buffer(layer: Any) -> QgisLayerURI:
    """Find the polygon buffer Processing ID. It has no verified link edge."""
    await capability("native:buffer")
