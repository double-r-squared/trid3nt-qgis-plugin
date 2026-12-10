"""A QGIS layer written out as a file the agent can take.

The one export in the plugin: the case push sends the user's layer up, and a
materialised layer-request sends the provider layer back. A raster is written
through the LAYER's own data provider, so a WCS, WMS or ArcGIS layer exports like a GeoTIFF.
"""

from __future__ import annotations

import os
from typing import Any, Optional, Tuple

__all__ = ["LayerExportError", "export_to_tempfile"]

_MIN_PX = 1


class LayerExportError(Exception):
    """The layer could not be written out -- carries the writer's own message,
    or an honest local description of why there was nothing to write."""


def export_to_tempfile(
    layer: Any,
    bbox: Optional[Tuple[float, float, float, float]] = None,
) -> Tuple[str, str]:
    """Export ``layer`` to a temp file -> ``(local_path, kind)``, kind ``"vector"`` (GeoPackage) or ``"raster"`` (GeoTIFF).
    ``bbox`` is EPSG:4326 (None = whole layer); a raster keeps the layer's own pixel size.
    An unsupported or unexportable layer raises; the caller deletes the file."""
    from qgis.core import QgsRasterLayer, QgsVectorLayer

    if layer is None:
        raise LayerExportError(
            "no active layer -- select a layer in the QGIS Layers panel first"
        )
    if isinstance(layer, QgsVectorLayer):
        return _export_vector(layer, bbox), "vector"
    if isinstance(layer, QgsRasterLayer):
        return _export_raster(layer, bbox), "raster"
    raise LayerExportError(
        f"active layer '{layer.name()}' is not a vector or raster layer"
    )


def _export_vector(layer: Any, bbox: Optional[Tuple[float, float, float, float]]) -> str:
    import tempfile

    from qgis.core import QgsProject, QgsVectorFileWriter

    fd, path = tempfile.mkstemp(suffix=".gpkg", prefix="trid3nt_push_")
    os.close(fd)
    os.unlink(path)  # QgsVectorFileWriter creates the file itself

    options = QgsVectorFileWriter.SaveVectorOptions()
    options.driverName = "GPKG"
    options.fileEncoding = "UTF-8"
    transform_context = QgsProject.instance().transformContext()
    result = QgsVectorFileWriter.writeAsVectorFormatV3(
        _windowed_vector(layer, bbox), path, transform_context, options
    )
    err = result[0] if isinstance(result, tuple) else result
    if err != QgsVectorFileWriter.NoError:
        detail = result[1] if isinstance(result, tuple) and len(result) > 1 else str(err)
        raise LayerExportError(f"could not export vector layer: {detail}")
    return path


def _windowed_vector(layer: Any, bbox: Optional[Tuple[float, float, float, float]]) -> Any:
    """The features inside the asked window; a row with no bbox carries no window to cut."""
    from qgis.core import QgsProcessing, QgsVectorLayer

    import processing

    if bbox is None:
        return layer
    extracted = processing.run("native:extractbyextent", {
        "INPUT": layer,
        "EXTENT": f"{bbox[0]},{bbox[2]},{bbox[1]},{bbox[3]} [EPSG:4326]",
        "CLIP": False,
        "OUTPUT": QgsProcessing.TEMPORARY_OUTPUT,
    })["OUTPUT"]
    if isinstance(extracted, str):
        return QgsVectorLayer(extracted, layer.name(), "ogr")
    return extracted


def _export_raster(layer: Any, bbox: Optional[Tuple[float, float, float, float]]) -> str:
    """Write the layer's own pixels over the asked window."""
    import tempfile

    from qgis.core import Qgis, QgsRasterFileWriter, QgsRasterPipe

    extent = _window_extent(layer, bbox)
    columns, rows = _grid(layer, extent)
    fd, path = tempfile.mkstemp(suffix=".tif", prefix="trid3nt_push_")
    os.close(fd)
    pipe = QgsRasterPipe()
    provider = layer.dataProvider()
    if not pipe.set(provider.clone()):
        raise LayerExportError(
            f"could not read '{layer.name()}' through its "
            f"{provider.name()} provider"
        )
    writer = QgsRasterFileWriter(path)
    result = writer.writeRaster(pipe, columns, rows, extent, layer.crs())
    if result != Qgis.RasterFileWriterResult.Success:
        raise LayerExportError(
            f"could not export raster layer '{layer.name()}': {result}"
        )
    return path


def _window_extent(layer: Any, bbox: Optional[Tuple[float, float, float, float]]) -> Any:
    """The asked window in the LAYER's own CRS, or the layer's whole extent."""
    from qgis.core import (
        QgsCoordinateReferenceSystem,
        QgsCoordinateTransform,
        QgsProject,
        QgsRectangle,
    )

    if bbox is None:
        return layer.extent()
    asked = QgsRectangle(bbox[0], bbox[1], bbox[2], bbox[3])
    source = QgsCoordinateReferenceSystem("EPSG:4326")
    if layer.crs() == source:
        return asked
    transform = QgsCoordinateTransform(source, layer.crs(), QgsProject.instance())
    return transform.transformBoundingBox(asked)


def _grid(layer: Any, extent: Any) -> Tuple[int, int]:
    """(columns, rows) over ``extent`` at the layer's own pixel size."""
    x_res = layer.rasterUnitsPerPixelX()
    y_res = layer.rasterUnitsPerPixelY()
    if x_res <= 0.0 or y_res <= 0.0:
        raise LayerExportError(
            f"'{layer.name()}' reports no pixel size, so there is no grid to write"
        )
    columns = int(round(extent.width() / x_res))
    rows = int(round(extent.height() / y_res))
    if columns < _MIN_PX or rows < _MIN_PX:
        raise LayerExportError(
            f"the asked window over '{layer.name()}' is smaller than one pixel of "
            f"its own grid ({columns} x {rows})"
        )
    return columns, rows
