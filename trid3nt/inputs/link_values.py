"""File formats and value conversions at the pipe and slot boundaries."""

from __future__ import annotations

import json
import os
from copy import deepcopy
from pathlib import Path
from typing import Any, Callable, Mapping

from trid3nt.errors import DeclarationError

_VECTORS = {".geojson", ".fgb", ".gpkg", ".parquet"}
_RASTERS = {".tif", ".tiff"}
_METADATA = ("quantity", "units", "vertical_datum", "datum_offset_m", "datum_offset_frame", "reference_time", "metadata_uri", "cut")


def kind_of(value: Any) -> str:
    """The declared layer kind or the format of a plain value."""
    import geopandas as gpd
    import pandas as pd
    import xarray as xr
    from .geometry import source_uri
    from .run import FinishedRun
    from trid3nt.mesh.artifact import MeshArtifact

    if isinstance(value, MeshArtifact):
        return "mesh"
    if isinstance(value, FinishedRun):
        return "run"
    if isinstance(value, gpd.GeoDataFrame) or hasattr(value, "__geo_interface__"):
        return "vector"
    if isinstance(value, xr.DataArray):
        return "raster"
    if isinstance(value, (pd.Series, pd.DataFrame)):
        return "series"
    if isinstance(value, Mapping) and value and all(isinstance(item, pd.Series) for item in value.values()):
        return "series_map"
    layer = _field(value, "layer_type")
    if layer:
        return layer
    uri = source_uri(value)
    suffix = Path(os.fspath(uri)).suffix.lower() if isinstance(uri, (str, os.PathLike)) else ""
    if suffix == ".parquet":
        import tempfile
        import pyarrow.parquet as parquet
        from trid3nt.routines._hydrology_common import _stage_uri_local

        with tempfile.TemporaryDirectory(prefix="parquet-kind-") as scratch:
            path = _stage_uri_local(os.fspath(uri), scratch, "parquet")
            metadata = parquet.read_schema(path).metadata or {}
            if b"geo" not in metadata:
                frame = pd.read_parquet(path)
                if isinstance(frame.index, pd.DatetimeIndex):
                    return "series"
                raise DeclarationError("A parquet input needs vector geometry or a time index.", error_code="CHAIN_KIND_UNSUPPORTED")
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
            if source.crs is None:
                raise DeclarationError("A vector pipe input needs a CRS.", error_code="CHAIN_CRS_MISSING")
            return deepcopy(source)
        if not isinstance(source, Mapping) and hasattr(source, "__geo_interface__"):
            source = source.__geo_interface__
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
            path = _stage_uri_local(os.fspath(source), str(scratch), "vector")
            frame = gpd.read_parquet(path) if Path(path).suffix == ".parquet" else gpd.read_file(path)
            if frame.crs is None:
                raise DeclarationError("A vector pipe input needs a CRS.", error_code="CHAIN_CRS_MISSING")
        output = frame
    elif kind == "raster":
        import rioxarray
        import xarray as xr

        if isinstance(source, xr.DataArray):
            return source.copy(deep=True)
        path = _stage_uri_local(os.fspath(source), str(scratch), "raster")
        with rioxarray.open_rasterio(path) as array:
            if array.rio.crs is None:
                raise DeclarationError("A raster pipe input needs a CRS.", error_code="CHAIN_CRS_MISSING")
            output = array.load()
    elif kind == "series":
        import pandas as pd

        if isinstance(value, (pd.Series, pd.DataFrame)):
            return deepcopy(value)
        if isinstance(source, (str, os.PathLike)) and os.fspath(source).lower().endswith(".parquet"):
            frame = pd.read_parquet(_stage_uri_local(os.fspath(source), str(scratch), "series"))
            if not isinstance(frame.index, pd.DatetimeIndex) or len(frame.columns) != 1:
                raise DeclarationError("A series parquet needs one column and a DatetimeIndex.", error_code="CHAIN_TIME_INDEX_REQUIRED")
            output = frame.iloc[:, 0]
            output.attrs = {**deepcopy(frame.attrs),
                            **{key: item for key in _METADATA if (item := _field(value, key)) is not None}}
            return output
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
    elif kind == "json" and isinstance(value, (str, os.PathLike)) and os.fspath(value).lower().endswith(".json"):
        path = _stage_uri_local(os.fspath(value), str(scratch), "json")
        with open(path, encoding="utf-8") as stream:
            return json.load(stream)
    elif kind == "json" and isinstance(value, (str, int, float, bool)):
        raise DeclarationError("A scalar value has no shared pipe representation.", error_code="CHAIN_KIND_UNSUPPORTED")
    elif kind in {"mesh", "run", "scalar"}:
        raise DeclarationError(f"A {kind} value has no shared pipe representation.", error_code="CHAIN_KIND_UNSUPPORTED")
    else:
        return deepcopy(value)
    output.attrs.update({key: item for key in _METADATA if (item := _field(value, key)) is not None})
    return output


def write_value(value: Any, target: Callable[[str], Path]) -> tuple[str, Any]:
    """Serialize a pipe result and identify the representation needed to read it."""
    import geopandas as gpd
    import pandas as pd
    import xarray as xr
    from .run import FinishedRun
    from trid3nt.mesh.artifact import MeshArtifact

    if isinstance(value, (MeshArtifact, FinishedRun)):
        kind = "mesh" if isinstance(value, MeshArtifact) else "run"
        raise DeclarationError(f"A {kind} value has no shared pipe representation.", error_code="CHAIN_KIND_UNSUPPORTED")
    if isinstance(value, Mapping) and value and all(isinstance(item, pd.Series) for item in value.values()):
        if not all(isinstance(name, str) and name for name in value):
            raise DeclarationError("Name each series by its quantity.", error_code="CHAIN_SERIES_NAME_REQUIRED")
        items = {}
        for index, (name, series) in enumerate(value.items()):
            _, items[name] = write_value(series, lambda ext: target(f".{index}{ext}"))
        return "series_map", {"items": items}
    if isinstance(value, (str, os.PathLike)) and os.fspath(value).lower().endswith(".parquet") and kind_of(value) == "series":
        from trid3nt.routines._hydrology_common import _stage_uri_local

        path = _stage_uri_local(os.fspath(value), str(target(".parquet").parent), "series")
        frame = pd.read_parquet(path)
        if len(frame.columns) != 1:
            raise DeclarationError("A series parquet needs one column.", error_code="CHAIN_SERIES_INVALID")
        series = frame.iloc[:, 0]
        series.attrs = deepcopy(frame.attrs)
        return write_value(series, target)
    if isinstance(value, (str, os.PathLike)) and os.fspath(value).lower().endswith(".json"):
        from trid3nt.routines._hydrology_common import _stage_uri_local

        path = _stage_uri_local(os.fspath(value), str(target(".json").parent), "json")
        with open(path, encoding="utf-8") as stream:
            parsed = json.load(stream)
        return kind_of(parsed), parsed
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
        encoding = {key: _metadata(value.encoding[key]) for key in ("_FillValue", "dtype", "scale_factor", "add_offset")
                    if key in value.encoding}
        return "array", {"path": str(path), "attrs": _metadata(value.attrs), "name": _metadata(value.name),
                         "dims": list(value.dims), "spatial_dims": list(spatial), "bands": bands,
                         "encoding": encoding}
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
    if kind == "series_map":
        return {name: read_value("pandas_series", item, path) for name, item in stored["items"].items()}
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
    value.attrs = deepcopy(stored["attrs"])
    if kind == "array":
        value.encoding.update(deepcopy(stored.get("encoding", {})))
    return value


def slot_value(kind: str, value: Any, stored: Any, path: Callable[[str], Path]) -> Any:
    """Adapt persisted pipe outputs to the SDK slots' layer and record inputs."""
    if kind == "frame":
        return {**json.loads(value.to_json(to_wgs84=True)),
                **{key: item for key in _METADATA if (item := value.attrs.get(key)) is not None}}
    if kind == "array":
        if "time" in value.dims and value.sizes["time"] > 1:
            raise DeclarationError("Select one raster time before filling a slot.", error_code="CHAIN_TIME_SELECTION_REQUIRED")
        return {"uri": str(path(stored["path"])), **{key: item for key in _METADATA
                                                   if (item := value.attrs.get(key)) is not None}}
    if kind == "pandas_series":
        return series_record(value)
    return value


def series_record(value: Any) -> dict[str, Any]:
    """A timestamped pandas series as its measured values and metadata."""
    import pandas as pd

    if not isinstance(value.index, pd.DatetimeIndex):
        raise DeclarationError("A pipe series needs a DatetimeIndex.", error_code="CHAIN_TIME_INDEX_REQUIRED")
    return {"time": [stamp.isoformat() for stamp in value.index],
            "series": value.tolist(), **value.attrs}


def raster_layer(value: Any) -> Any:
    """Persist a georeferenced in-memory raster for a file-reading slot."""
    import numpy as np
    import rioxarray  # noqa: F401
    from trid3nt.routines._hydrology_common import write_cog
    from trid3nt_contracts.execution import LayerURI, layer_seed

    if value.rio.crs is None:
        raise DeclarationError("A raster input needs a CRS.", error_code="CHAIN_CRS_MISSING")
    if value.ndim not in (2, 3):
        raise DeclarationError("A raster input needs two spatial dimensions and at most one band dimension.",
                               error_code="CHAIN_RASTER_DIMS")
    seed = layer_seed()
    spatial = (value.rio.y_dim, value.rio.x_dim)
    extra = [dim for dim in value.dims if dim not in spatial]
    if any(value.sizes[dim] != 1 for dim in extra):
        raise DeclarationError("Select one raster time or band before supplying the input.",
                               error_code="CHAIN_RASTER_SELECTION_REQUIRED")
    ordered = value.transpose(*extra, *spatial)
    uri = write_cog(np.asarray(ordered.values), crs=value.rio.crs, transform=value.rio.transform(),
                    prefix="input_raster", seed=seed, output_dir=None, code="CHAIN_RASTER_WRITE_FAILED",
                    nodata=value.rio.nodata)
    return LayerURI.published("input-raster", seed=seed, name=str(value.name or "raster"),
                              layer_type="raster", uri=uri,
                              **{key: item for key in _METADATA if (item := value.attrs.get(key)) is not None})


def scientific_identity(value: Any) -> dict[str, Any] | None:
    """Content identity for an in-memory scientific value, including its metadata."""
    import hashlib
    import tempfile
    import geopandas as gpd
    import pandas as pd
    import xarray as xr

    if not isinstance(value, (gpd.GeoDataFrame, pd.Series, pd.DataFrame, xr.DataArray)):
        return None
    with tempfile.TemporaryDirectory(prefix="scientific-identity-") as scratch:
        kind, payload = write_value(value, lambda ext: Path(scratch) / f"value{ext}")
        digest = hashlib.sha256(Path(payload["path"]).read_bytes()).hexdigest()
    return {"format": kind, "sha256": digest, "metadata": {k: v for k, v in payload.items() if k != "path"}}


def scientific_snapshot(value: Any, take: Callable[[str], Any]) -> tuple[dict[str, Any], dict[str, Any]] | None:
    """Pin an in-memory scientific value and record its codec for replay."""
    import tempfile
    import geopandas as gpd
    import pandas as pd
    import xarray as xr

    if not isinstance(value, (gpd.GeoDataFrame, pd.Series, pd.DataFrame, xr.DataArray)):
        return None
    with tempfile.TemporaryDirectory(prefix="scientific-snapshot-") as scratch:
        kind, payload = write_value(value, lambda ext: Path(scratch) / f"value{ext}")
        uri, entry = take(payload["path"])
    held = {"$scientific": kind, "payload": {**payload, "path": uri}, "sha256": entry["sha256"]}
    return held, {"source": "in-memory", "uri": entry["uri"], "sha256": entry["sha256"]}


def restore_scientific(value: Any, case: Any) -> Any:
    """Reopen a pinned scientific value, checking its content digest."""
    from trid3nt.workspace.lock import _check

    if isinstance(value, dict) and set(value) == {"$scientific", "payload", "sha256"}:
        path = case.path(value["payload"]["path"])
        _check(path, value["sha256"])
        return read_value(value["$scientific"], value["payload"], lambda _uri: path)
    if isinstance(value, dict):
        return {key: restore_scientific(item, case) for key, item in value.items()}
    if isinstance(value, list):
        return [restore_scientific(item, case) for item in value]
    return value


def named_series(value: Any, label: str) -> tuple[Mapping[str, Any], str, Any] | None:
    """Validate an explicitly named set of timestamped series from one site."""
    import pandas as pd

    if not isinstance(value, Mapping) or not any(isinstance(item, pd.Series) for item in value.values()):
        return None
    if not all(isinstance(name, str) and name and isinstance(item, pd.Series) for name, item in value.items()):
        raise DeclarationError(f"{label} needs a named Series for each quantity.", error_code="CHAIN_SERIES_INVALID")
    sites, references = set(), set()
    missing_site = False
    missing_reference = False
    for name, series in value.items():
        if not isinstance(series.index, pd.DatetimeIndex) or not series.index.is_unique or not series.index.is_monotonic_increasing:
            raise DeclarationError(f"{label} {name} needs a unique, ordered DatetimeIndex.", error_code="CHAIN_TIME_INDEX_REQUIRED")
        if not series.attrs.get("units"):
            raise DeclarationError(f"{label} {name} needs its units.", error_code="CHAIN_SERIES_UNITS_REQUIRED")
        if site := series.attrs.get("site_id"):
            sites.add(str(site))
        else:
            missing_site = True
        if reference := series.attrs.get("reference_time"):
            references.add(str(reference))
        else:
            missing_reference = True
    if len(sites) > 1 or (sites and missing_site):
        raise DeclarationError(f"{label} series need the same stated station or no station.", error_code="CHAIN_SERIES_SITE_MISMATCH")
    if len(references) > 1 or (references and missing_reference):
        raise DeclarationError(f"{label} series need the same stated reference time or no reference time.",
                               error_code="CHAIN_SERIES_TIME_MISMATCH")
    return value, next(iter(sites), ""), next(iter(references), None)


def file_series(value: Any) -> Any:
    """Read a timestamp-indexed parquet path as its single measured series."""
    import tempfile

    if not isinstance(value, (str, os.PathLike)) or not os.fspath(value).lower().endswith(".parquet"):
        return value
    if kind_of(value) != "series":
        return value
    with tempfile.TemporaryDirectory(prefix="series-input-") as scratch:
        return pipe_value(value, "series", Path(scratch))
