"""File formats and value conversions at the pipe and slot boundaries."""

from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path
from typing import Any, Callable, Mapping

from trid3nt.errors import DeclarationError

_VECTORS = {".geojson", ".fgb", ".gpkg", ".parquet"}
_RASTERS = {".tif", ".tiff"}
_METADATA = ("quantity", "units", "vertical_datum", "datum_offset_m", "datum_offset_frame", "reference_time")


def kind_of(value: Any) -> str:
    """The declared layer kind or the format of a plain value."""
    from .geometry import source_uri

    layer = _field(value, "layer_type")
    if layer:
        return layer
    uri = source_uri(value)
    suffix = Path(uri).suffix.lower() if isinstance(uri, (str, Path)) else ""
    if suffix in _VECTORS or isinstance(uri, Mapping) and uri.get("type") in {
            "Feature", "FeatureCollection", "Point", "MultiPoint", "LineString", "MultiLineString",
            "Polygon", "MultiPolygon", "GeometryCollection"}:
        return "vector"
    if suffix in _RASTERS:
        return "raster"
    if isinstance(value, Mapping) and "time" in value and "series" in value:
        return "series"
    return "json"


def _field(value: Any, key: str) -> Any:
    return value.get(key) if isinstance(value, Mapping) else getattr(value, key, None)


def _metadata(value: Any) -> Any:
    import numpy as np

    if isinstance(value, np.generic):
        return _metadata(value.item())
    if isinstance(value, np.ndarray):
        return _metadata(value.tolist())
    if isinstance(value, Mapping):
        return {name: _metadata(item) for name, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [_metadata(item) for item in value]
    return value


def pipe_value(value: Any, kind: str, scratch: Path, members: Mapping[str, Any] | None = None) -> Any:
    """Present a fresh decoded value with the metadata carried by its link."""
    from .geometry import source_uri
    from trid3nt.routines._hydrology_common import _stage_uri_local

    source = source_uri(value)
    if kind == "vector":
        import geopandas as gpd

        if isinstance(source, gpd.GeoDataFrame):
            return deepcopy(source)
        if isinstance(source, Mapping):
            crs = (source.get("crs") or {}).get("properties", {}).get("name") or "EPSG:4326"
            if source.get("type") == "FeatureCollection":
                features = source.get("features", ())
            elif source.get("type") == "Feature":
                features = [source]
            else:
                features = [{"type": "Feature", "geometry": source, "properties": {}}]
            frame = (gpd.GeoDataFrame.from_features(features, crs=crs) if features
                     else gpd.GeoDataFrame(geometry=[], crs=crs))
        else:
            path = _stage_uri_local(str(source), str(scratch), "vector")
            frame = gpd.read_parquet(path) if Path(path).suffix == ".parquet" else gpd.read_file(path)
            if frame.crs is None:
                raise DeclarationError("A vector pipe input needs a CRS.", error_code="CHAIN_CRS_MISSING")
        output = frame
    elif kind == "raster":
        import rioxarray
        import xarray as xr

        if isinstance(source, xr.DataArray):
            return source.copy(deep=True)
        path = _stage_uri_local(str(source), str(scratch), "raster")
        with rioxarray.open_rasterio(path) as array:
            if array.rio.crs is None:
                raise DeclarationError("A raster pipe input needs a CRS.", error_code="CHAIN_CRS_MISSING")
            output = array.load()
    elif kind == "series":
        import pandas as pd

        if isinstance(value, (pd.Series, pd.DataFrame)):
            return deepcopy(value)
        if members:
            from trid3nt_contracts.coverage import Member
            from .fields import Record

            record = Record(value, {key: Member.model_validate(entry) for key, entry in members.items()},
                            source="chain")
            times, values, unit = record.stated("time"), record.stated("series"), record.unit("series")
        else:
            times, values, unit = value["time"], value["series"], value.get("units")
        index = pd.DatetimeIndex(pd.to_datetime(times, errors="raise"))
        output = (pd.DataFrame(values, index=index) if isinstance(values, Mapping)
                  else pd.Series(values, index=index, name=value.get("quantity")))
        if unit:
            output.attrs["units"] = unit
    else:
        return deepcopy(value)
    output.attrs.update({key: item for key in _METADATA if (item := _field(value, key)) is not None})
    return output


def write_value(value: Any, target: Callable[[str], Path]) -> tuple[str, Any]:
    """Serialize a pipe result and identify the representation needed to read it."""
    import geopandas as gpd
    import pandas as pd
    import xarray as xr

    if isinstance(value, gpd.GeoDataFrame):
        if value.crs is None:
            raise DeclarationError("A vector pipe output needs a CRS.", error_code="CHAIN_CRS_MISSING")
        path = target(".parquet")
        value.to_parquet(path, index=True)
        return "frame", {"path": str(path), "attrs": _metadata(value.attrs)}
    if isinstance(value, xr.DataArray):
        import rioxarray  # noqa: F401 - registers the raster accessor

        if value.rio.crs is None:
            raise DeclarationError("A raster pipe output needs a CRS.", error_code="CHAIN_CRS_MISSING")
        path = target(".tif")
        value.rio.to_raster(path, recalc_transform=False)
        spatial = (value.rio.x_dim, value.rio.y_dim)
        bands = {dim: {"dtype": str(value.coords[dim].dtype), "values": _metadata(value.coords[dim].values)}
                 for dim in value.dims if dim not in spatial and dim in value.coords}
        return "array", {"path": str(path), "attrs": _metadata(value.attrs), "name": _metadata(value.name),
                         "dims": list(value.dims), "spatial_dims": list(spatial), "bands": bands}
    if isinstance(value, (pd.Series, pd.DataFrame)):
        if not isinstance(value.index, pd.DatetimeIndex):
            raise DeclarationError("A pipe series needs a DatetimeIndex.", error_code="CHAIN_TIME_INDEX_REQUIRED")
        path = target(".parquet")
        series = isinstance(value, pd.Series)
        frame = value.to_frame(name="value") if series else value
        frame.to_parquet(path, index=True)
        return ("pandas_series" if series else "pandas_frame",
                {"path": str(path), "attrs": _metadata(value.attrs), "name": _metadata(value.name) if series else None})
    return kind_of(value), value


def read_value(kind: str, stored: Any, path: Callable[[str], Path]) -> Any:
    """Read by the recorded codec and keep scientific metadata with the value."""
    if kind == "frame":
        import geopandas as gpd

        value = gpd.read_parquet(path(stored["path"]))
    elif kind == "array":
        import numpy as np
        import rioxarray

        with rioxarray.open_rasterio(path(stored["path"])) as opened:
            value = opened.load()
        if len(stored["dims"]) == 2:
            value = value.isel(band=0, drop=True)
        value = value.rename(dict(zip(value.dims, stored["dims"], strict=True)))
        for dim, coordinate in stored.get("bands", {}).items():
            value = value.assign_coords({dim: np.asarray(coordinate["values"], dtype=coordinate["dtype"])})
        value = value.rename(stored["name"])
        if spatial := stored.get("spatial_dims"):
            value.rio.set_spatial_dims(*spatial, inplace=True)
    elif kind in ("pandas_series", "pandas_frame"):
        import pandas as pd

        value = pd.read_parquet(path(stored["path"]))
        if kind == "pandas_series":
            value = value.iloc[:, 0].rename(stored["name"])
    else:
        return stored
    value.attrs.update(deepcopy(stored["attrs"]))
    return value


def slot_value(kind: str, value: Any, stored: Any, path: Callable[[str], Path]) -> Any:
    """Adapt persisted pipe outputs to the SDK slots' layer and record inputs."""
    if kind == "frame":
        return json.loads(value.to_json(to_wgs84=True))
    if kind == "array":
        return {"uri": str(path(stored["path"])), **{key: item for key in _METADATA
                                                   if (item := value.attrs.get(key)) is not None}}
    if kind == "pandas_series":
        return {"time": [stamp.isoformat() for stamp in value.index],
                "series": value.tolist(), **value.attrs}
    return value
