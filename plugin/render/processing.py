"""A ``processing-request`` from the agent, run in THIS QGIS session.

An algorithm request runs ``processing.run``, resolving layers named in its params
(a case layer is read from its full source) and writing outputs to files the agent
publishes. A code request executes the approved snippet. Errors are the session's own traceback.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import traceback
from typing import Any, Callable, Dict, Optional, Tuple

_TAIL_CHARS = 8000


def run_processing_request(payload: dict, iface: Any = None,
                           served: Optional[Callable[[str], Optional[str]]] = None) -> Dict[str, Any]:
    """The ``processing-response`` wire dict for one ``processing-request``; ``served`` maps a case ``s3://`` uri to
    the path GDAL reads it through."""
    request_id = payload.get("request_id")
    kind = payload.get("kind")
    try:
        if kind == "capability":
            alg = _algorithm(str(payload.get("algorithm") or ""))
            return _response(request_id, "ok", result=_capability(alg))
        if kind == "algorithm":
            result = run_algorithm(
                str(payload.get("algorithm") or ""), dict(payload.get("params") or {}),
                version=payload.get("provider_version"), output=payload.get("output"), served=served,
            )
            return _response(request_id, "ok", result=result)
        if kind == "code":
            value, stdout = run_code(str(payload.get("code") or ""), iface)
            return _response(request_id, "ok", result={"value": value}, stdout=stdout)
        return _response(request_id, "error", error=f"unknown processing kind {kind!r}")
    except ProcessingCapabilityError as exc:
        return {**_response(request_id, "error", error=str(exc)), "error_code": exc.code}
    except Exception:  # noqa: BLE001 -- the traceback IS the answer
        return _response(request_id, "error", error=_tail(traceback.format_exc()))


def _response(
    request_id: Any, status: str, result: Optional[dict] = None,
    error: Optional[str] = None, stdout: str = "",
) -> Dict[str, Any]:
    return {"request_id": request_id, "status": status, "result": result,
            "error": error, "stdout": stdout}


class ProcessingCapabilityError(ValueError):
    def __init__(self, code: str, algorithm: str) -> None:
        self.code = code
        super().__init__(f"{algorithm}: {code}")


def _algorithm(algorithm: str) -> Any:
    from qgis.core import QgsApplication

    registry = QgsApplication.processingRegistry()
    if not registry.algorithms():
        from processing.core.Processing import Processing

        Processing.initialize()
    alg = registry.algorithmById(algorithm)
    if alg is None:
        raise ProcessingCapabilityError("QGIS_PROVIDER_UNAVAILABLE", algorithm)
    return alg


def _capability(alg: Any) -> dict:
    from qgis.core import Qgis

    provider = alg.provider()
    return {"provider_version": f"{provider.id()}:{Qgis.QGIS_VERSION}:{provider.versionInfo()}",
            "outputs": [definition.name() for definition in alg.outputDefinitions()]}


def run_algorithm(algorithm: str, params: dict, *, version: Optional[str] = None,
                  output: Optional[str] = None,
                  served: Optional[Callable[[str], Optional[str]]] = None) -> Dict[str, Any]:
    """Run one Processing ID and describe the output files it wrote."""
    from qgis.core import QgsProcessingUtils, QgsProject
    import processing

    alg = _algorithm(algorithm)
    if version is not None:
        contract = _capability(alg)
        if version != contract["provider_version"]:
            raise ProcessingCapabilityError("QGIS_PROVIDER_CHANGED", algorithm)
        if output not in contract["outputs"]:
            raise ProcessingCapabilityError("QGIS_OUTPUT_INVALID", algorithm)
    project = QgsProject.instance()
    resolved = ({key: _verified_input(value) if key in {"INPUT", "OVERLAY"} else value
                 for key, value in params.items()} if version is not None
                else {key: _resolved(project, value, served) for key, value in params.items()})
    written = [p for p in alg.parameterDefinitions() if p.isDestination()]
    destinations = [p.name() for p in written]
    for p in written:
        # A temporary vector output is a memory layer, which no file names.
        ext = p.defaultFileExtension() if hasattr(p, "defaultFileExtension") else ""
        if version is not None and algorithm == "native:clip" and p.name() == output:
            # GeoPackage embeds write time in its bytes.
            ext = "geojson"
        resolved.setdefault(p.name(), QgsProcessingUtils.generateTempFilename(
            f"{p.name()}.{ext}" if ext else p.name()))
    with _gdal_config_in_environ():
        outputs = processing.run(alg, resolved)
    layers = []
    for name in destinations:
        if output is not None and name != output:
            continue
        label = alg.displayName() if len(destinations) == 1 else f"{alg.displayName()} {name}"
        layer = _as_layer(project, outputs.get(name), label)
        if layer is not None:
            layers.append({**_summary(layer), **({"output": name} if output is not None else {})})
    values = {
        key: value for key, value in outputs.items()
        if key not in destinations and _is_json(value)
    }
    result: Dict[str, Any] = {}
    if layers:
        result.update(layers[0])
        if len(layers) > 1:
            result["layers"] = layers
    if values:
        result["outputs"] = values
    if not result:
        raise ValueError(f"{algorithm} produced no layer and no value; outputs={sorted(outputs)}")
    return result


def _verified_input(value: Any) -> Any:
    if isinstance(value, str) and os.path.isabs(value) and os.path.isfile(value):
        return value
    raise ValueError("A linked Processing input needs a staged file.")


def run_code(code: str, iface: Any = None) -> Tuple[Any, str]:
    """Execute the approved snippet in the session's Python: the ``qgis.core``
    names, ``iface`` and ``processing`` are in scope; ``result`` is the answer."""
    import qgis.core as qgis_core

    namespace: Dict[str, Any] = {"__name__": "__trid3nt_run_pyqgis__", "iface": iface}
    namespace.update({k: v for k, v in vars(qgis_core).items() if k.startswith("Qgs")})
    try:
        import processing

        namespace["processing"] = processing
    except ImportError:
        pass
    buffer = io.StringIO()
    with contextlib.redirect_stdout(buffer):
        exec(compile(code, "<run_pyqgis>", "exec"), namespace)  # noqa: S102 -- the user approved this code
    return _jsonable(namespace.get("result")), _tail(buffer.getvalue())


@contextlib.contextmanager
def _gdal_config_in_environ():
    """The session's GDAL configuration in the process environment for the run: a ``gdal:``
    algorithm spawns a GDAL process, which reads its options from its environment and never
    sees an in-process config option."""
    import os

    from osgeo import gdal

    added = {key: value for key, value in (gdal.GetConfigOptions() or {}).items()
             if key not in os.environ}
    os.environ.update(added)
    try:
        yield
    finally:
        for key in added:
            os.environ.pop(key, None)


def _resolved(project: Any, value: Any, served: Any) -> Any:
    """A param with every layer it names resolved, a multi-layer list included:"""
    if isinstance(value, str):
        return _layer_named(project, value, served)
    if isinstance(value, list):
        return [_resolved(project, item, served) for item in value]
    return value


def _layer_named(project: Any, value: str, served: Any) -> Any:
    """A layer by its store uri, its QGIS id, the agent's layer id stamped on it, or its canvas
    name; a layer the dock painted is read from its store source; any other string passes
    through as the value."""
    if value.startswith("s3://"):
        return _full_source(value, value, served)
    known = project.mapLayer(value)
    if known is None:
        stamped = [layer for layer in project.mapLayers().values()
                   if layer.customProperty("trid3nt/layer_id") == value]
        layers = stamped or project.mapLayersByName(value)
        if not layers:
            return value
        known = layers[0]
    if known.customProperty("trid3nt/layer_id") is None:
        return known
    return _full_source(known.customProperty("trid3nt/source_uri") or "", value, served)


def _full_source(uri: str, named: str, served: Any) -> Any:
    """The case layer at ``uri`` opened afresh through the served path, so an algorithm reads what the case folder
    holds; a layer whose source does not open is refused by name."""
    path = served(uri) if served is not None else None
    if path is not None:
        from qgis.core import QgsRasterLayer, QgsVectorLayer

        name = uri.rsplit("/", 1)[-1]
        raster = QgsRasterLayer(path, name, "gdal")
        if raster.isValid():
            return raster
        vector = QgsVectorLayer(path, name, "ogr")
        if vector.isValid():
            return vector
    raise ValueError(
        f"case layer {named!r} has no full source this session opens "
        f"(case uri {uri or None!r}, read as {path!r}); the session reads the "
        "case folder through the daemon it is connected to"
    )


def _as_layer(project: Any, output: Any, name: str) -> Any:
    from qgis.core import QgsMapLayer, QgsRasterLayer, QgsVectorLayer

    if isinstance(output, QgsMapLayer):
        return output if output.isValid() else None
    if not isinstance(output, str) or not output:
        return None
    known = project.mapLayer(output)
    if known is not None:
        return known
    raster = QgsRasterLayer(output, name)
    if raster.isValid():
        return raster
    vector = QgsVectorLayer(output, name, "ogr")
    return vector if vector.isValid() else None


def _summary(layer: Any) -> Dict[str, Any]:
    from qgis.core import QgsMapLayer, QgsWkbTypes

    extent = layer.extent()
    out: Dict[str, Any] = {
        "layer_name": layer.name(),
        "layer_id": layer.id(),
        "crs": layer.crs().authid(),
        "extent": [extent.xMinimum(), extent.yMinimum(), extent.xMaximum(), extent.yMaximum()],
        "source": layer.source(),
    }
    if layer.type() == QgsMapLayer.RasterLayer:
        out["kind"] = "raster"
        out["band_count"] = layer.bandCount()
        out["width"] = layer.width()
        out["height"] = layer.height()
    elif layer.type() == QgsMapLayer.VectorLayer:
        out["kind"] = "vector"
        out["feature_count"] = layer.featureCount()
        out["geometry_type"] = QgsWkbTypes.displayString(layer.wkbType())
    else:
        out["kind"] = "mesh"
    return out


def _is_json(value: Any) -> bool:
    try:
        json.dumps(value)
    except (TypeError, ValueError):
        return False
    return True


def _jsonable(value: Any) -> Any:
    if _is_json(value):
        return value
    if hasattr(value, "name") and hasattr(value, "extent"):
        return _summary(value)
    return str(value)


def _tail(text: str) -> str:
    if len(text) <= _TAIL_CHARS:
        return text
    keep = _TAIL_CHARS - 40
    return f"...[{len(text) - keep} chars truncated]...\n" + text[-keep:]
