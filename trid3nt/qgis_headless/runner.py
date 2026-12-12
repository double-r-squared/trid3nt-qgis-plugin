"""PyQGIS in its own process: read the Processing registry, or run one algorithm.

Run by PATH with the system interpreter that carries PyQGIS; the agent environment cannot import it, and QGIS's
GDAL beside the one rasterio carries must not share a process. Only the standard library and ``qgis`` are imported.

    python3 runner.py inventory OUT.json
    python3 runner.py run REQUEST.json RESULT.json

Both name their files because QGIS and GDAL print to standard output. A failure is written as ``{"error": ...}`` and
the process exits non-zero.
"""

from __future__ import annotations

import json
import os
import sys
import traceback

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

#: Where the system's QGIS keeps the Python ``processing`` package.
_PLUGINS = ("share", "qgis", "python", "plugins")


#: The application object lives as long as the process; a dropped reference destroys the registry with it.
_APP = None


def start():
    global _APP
    from qgis.core import QgsApplication

    QgsApplication.setPrefixPath("/usr", True)
    app = QgsApplication([], False)
    app.initQgis()
    sys.path.append(os.path.join(app.prefixPath(), *_PLUGINS))
    from processing.core.Processing import Processing

    Processing.initialize()
    _APP = app
    return app


_SOURCES = {"QgsProcessingParameterFeatureSource", "QgsProcessingParameterVectorLayer"}
_SINKS = {"QgsProcessingParameterFeatureSink", "QgsProcessingParameterVectorDestination"}
_ANY: tuple = ()


def _geometry_names(types) -> list[str]:
    from qgis.core import QgsProcessing

    named = {QgsProcessing.TypeVectorPoint: "point", QgsProcessing.TypeVectorLine: "polyline",
             QgsProcessing.TypeVectorPolygon: "polygon"}
    return [named[value] for value in types if value in named]


def _parameter(definition) -> dict:
    from qgis.core import QgsProcessing

    global _ANY
    _ANY = (QgsProcessing.TypeVector, QgsProcessing.TypeVectorAnyGeometry, QgsProcessing.TypeMapLayer)
    kind = type(definition).__name__
    row = {"name": definition.name(), "type": kind, "description": definition.description(),
           "optional": bool(definition.flags() & definition.FlagOptional),
           "destination": bool(definition.isDestination())}
    default = definition.defaultValue()
    if default is not None and _is_json(default):
        row["default"] = default
    if kind in _SOURCES:
        row["geometry"] = _geometry_names(definition.dataTypes())
        row["any_geometry"] = not definition.dataTypes() or any(
            value in _ANY for value in definition.dataTypes())
    elif kind in _SINKS:
        row["geometry"] = _geometry_names([definition.dataType()])
        row["any_geometry"] = definition.dataType() in _ANY
    if hasattr(definition, "options") and kind == "QgsProcessingParameterEnum":
        row["options"] = list(definition.options())
    return row


def inventory(path: str) -> None:
    from qgis.core import QgsApplication, Qgis

    start()
    registry = QgsApplication.processingRegistry()
    rows = []
    for algorithm in registry.algorithms():
        provider = algorithm.provider()
        rows.append({
            "id": algorithm.id(), "provider": provider.id(), "provider_version": provider.versionInfo(),
            "name": algorithm.displayName(), "group": algorithm.group(), "tags": list(algorithm.tags()),
            "brief": algorithm.shortDescription(), "help": algorithm.shortHelpString(),
            "deprecated": bool(algorithm.flags() & algorithm.FlagDeprecated),
            "hidden": bool(algorithm.flags() & algorithm.FlagHideFromToolbox),
            "parameters": [_parameter(item) for item in algorithm.parameterDefinitions()],
            "outputs": [{"name": item.name(), "type": type(item).__name__, "description": item.description()}
                        for item in algorithm.outputDefinitions()],
        })
    with open(path, "w", encoding="utf-8") as handle:
        json.dump({"qgis": Qgis.QGIS_VERSION, "algorithms": rows}, handle)


def _summary(layer) -> dict:
    from qgis.core import QgsMapLayer, QgsWkbTypes

    extent = layer.extent()
    out = {"layer_name": layer.name(), "crs": layer.crs().authid(), "source": layer.source(),
           "extent": [extent.xMinimum(), extent.yMinimum(), extent.xMaximum(), extent.yMaximum()]}
    if layer.type() == QgsMapLayer.RasterLayer:
        out.update(kind="raster", band_count=layer.bandCount(), width=layer.width(), height=layer.height())
    elif layer.type() == QgsMapLayer.VectorLayer:
        out.update(kind="vector", feature_count=layer.featureCount(),
                   geometry_type=QgsWkbTypes.displayString(layer.wkbType()))
    else:
        out["kind"] = "mesh"
    return out


def _as_layer(output, name):
    from qgis.core import QgsMapLayer, QgsRasterLayer, QgsVectorLayer

    if isinstance(output, QgsMapLayer):
        return output if output.isValid() else None
    if not isinstance(output, str) or not output:
        return None
    raster = QgsRasterLayer(output, name)
    if raster.isValid():
        return raster
    vector = QgsVectorLayer(output, name, "ogr")
    return vector if vector.isValid() else None


def _is_json(value) -> bool:
    try:
        json.dumps(value)
    except (TypeError, ValueError):
        return False
    return True


def run(request_path: str, result_path: str) -> None:
    """``request``: ``algorithm``, ``params`` (a layer is a file path), ``directory`` (where outputs are written)."""
    from qgis.core import QgsApplication

    with open(request_path, encoding="utf-8") as handle:
        request = json.load(handle)
    start()
    import processing

    algorithm = QgsApplication.processingRegistry().algorithmById(request["algorithm"])
    if algorithm is None:
        raise ValueError(f"{request['algorithm']}: no such Processing algorithm on this machine")
    params = dict(request["params"])
    destinations = [item for item in algorithm.parameterDefinitions() if item.isDestination()]
    for item in destinations:
        extension = {"QgsProcessingParameterVectorDestination": "geojson",
                     "QgsProcessingParameterFeatureSink": "geojson"}.get(type(item).__name__) \
            or item.defaultFileExtension()
        params.setdefault(item.name(), os.path.join(request["directory"], f"{item.name()}.{extension}"))
    outputs = processing.run(algorithm, params)
    layers = []
    for item in destinations:
        layer = _as_layer(outputs.get(item.name()), algorithm.displayName())
        if layer is not None:
            layers.append({**_summary(layer), "output": item.name()})
    values = {key: value for key, value in outputs.items()
              if key not in {item.name() for item in destinations} and _is_json(value)}
    from qgis.core import Qgis

    provider = algorithm.provider()
    with open(result_path, "w", encoding="utf-8") as handle:
        json.dump({"layers": layers, "values": values,
                   "provider_version": f"{provider.id()}:{Qgis.QGIS_VERSION}:{provider.versionInfo()}"},
                  handle, default=str)


if __name__ == "__main__":
    command, *files = sys.argv[1:]
    status = 0
    try:
        {"inventory": inventory, "run": run}[command](*files)
    except Exception:  # noqa: BLE001 - the traceback is the answer
        with open(files[-1], "w", encoding="utf-8") as handle:
            json.dump({"error": traceback.format_exc()}, handle)
        status = 1
    # QGIS's own teardown crashes the process after the answer is written; the answer is complete.
    os._exit(status)
