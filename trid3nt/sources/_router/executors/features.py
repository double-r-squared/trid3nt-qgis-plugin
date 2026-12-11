"""Features executor: the published features of items, files or an index, read through GDAL with every field verbatim.

A row names where its features come from (``ingest.features``): its own ``items`` (the index query, one package URL per item),
a list of ``files`` each stated over the ground it holds, or an ``index`` document whose records link a package. This module
reads each source's layer and hands the features to the shared vector serializer; what a field means stays the record's own."""

# ``ingest.features`` keys. ``items``: {link_field, select: {order_field, since, cover: {max_setting, new_ground_setting}, empty_hint}}.
# ``files``: [{url, footprint: [[w, s, e, n], ...], last_seasons}], a file holding only the last N seasons answering a window
# that starts inside them. ``index``: {endpoint, records, lon, lat, link, match: {param, field}}, the index record being the
# first feature of its own storm. ``read``: {container: ".gdb", layer, layer_suffix, x, y, where, whole_groups, require}.
# ``metadata``: member suffixes of a package recorded verbatim in the sidecar beside the item or file that links it.
# ``timed``: {param, by_param, templates} - the one file a stated instant names, its url template formatted with ``t``
# (the instant cut to the hour) and ``c`` (the cycle, ``t`` less the ``forecast_hour`` param) and every param. ``partitions``:
# {window, buckets: {param value: bucket}, by_param, prefix, start_pattern, max_files} - the objects of a bucket whose keys
# state their start instant, listed per hour of the window. ``read.netcdf``: {dimension, x, y, select: {param, variable}} -
# every variable on the dimension is a column, a scalar time variable a decoded constant, x and y the point of each row.

from __future__ import annotations

import datetime as _dt
import json
import logging
import zipfile
from typing import Any

from trid3nt_contracts.source_spec import SourceSpec

from trid3nt.settings import setting

from ..errors import router_empty_error, router_input_error, router_upstream_error
from ..transport import TransportError, get_bytes, get_client
from .vector_fgb import features_to_fgb_bytes
from .vector_ogr import frame_features, read_dataframe

logger = logging.getLogger("trid3nt.sources._router.executors.features")

__all__ = ["execute", "locate"]


def _day(raw: Any) -> _dt.date | None:
    """An item's date as the index publishes it: epoch milliseconds or an ISO text."""
    try:
        if isinstance(raw, (int, float)):
            return _dt.datetime.fromtimestamp(float(raw) / 1000.0, tz=_dt.timezone.utc).date()
        return _dt.date.fromisoformat(str(raw)[:10])
    except (TypeError, ValueError, OSError, OverflowError):
        return None


def _since(spec: SourceSpec, params: dict[str, Any], name: str | None) -> _dt.date | None:
    raw = params.get(name) if name else None
    if raw is None or not str(raw).strip():
        return None
    try:
        return _dt.date.fromisoformat(str(raw).strip())
    except ValueError as exc:
        raise router_input_error(
            spec.error_code_prefix, f"{name}={raw!r} is not an ISO date (YYYY-MM-DD): {exc}", spec.input_error_suffix)


def _item_units(spec: SourceSpec, cfg: dict[str, Any], params: dict[str, Any]) -> list[dict[str, Any]]:
    """The items to read, newest first, each ``{url, item, footprint}``: the ones that add ground the newer ones left uncovered."""
    import shapely
    from shapely.geometry import box

    from trid3nt.sources.catalog import cached_items

    sc = spec.error_code_prefix
    bbox = tuple(float(v) for v in params["bbox"])
    pick = cfg["items"].get("select") or {}
    try:
        footprints, _dates, links, raw = cached_items(spec, bbox)
    except Exception as exc:  # noqa: BLE001 - an unlistable index must not read as a gap
        raise router_upstream_error(sc, f"the item index of {spec.name} could not be read: {exc}") from exc
    field = spec.items.link_field
    order = pick.get("order_field") or spec.items.datetime_field
    dated = [(item, footprint, _day((item.get("properties") or {}).get(order)))
             for item, footprint in zip(raw, footprints)]
    usable = [row for row in dated if row[2] is not None and (row[0].get("properties") or {}).get(field)]
    hint = pick.get("empty_hint") or ""
    if not usable:
        raise router_empty_error(sc, f"no item of {spec.name} covers this extent. {hint}".strip(), spec.empty_error_suffix)
    usable.sort(key=lambda row: row[2], reverse=True)
    since = _since(spec, params, pick.get("since"))
    if since is not None:
        newest = usable[0][2]
        usable = [row for row in usable if row[2] >= since]
        if not usable:
            raise router_empty_error(
                sc, f"no {spec.name} item over this extent ends on or after {since.isoformat()}; "
                    f"the newest one here is {newest.isoformat()}.", spec.empty_error_suffix)
    cover = pick.get("cover")
    taken: list[dict[str, Any]] = []
    if cover is None:
        taken = [row for row in usable]
    else:
        # Each item is its own package: the walk stops at the ceiling and leaves out one that adds no ground.
        ceiling, new_ground = setting(cover["max_setting"]), setting(cover["new_ground_setting"])
        aim = box(*bbox)
        uncovered = aim
        selected = []
        for row in usable:
            if len(selected) == ceiling or uncovered.is_empty:
                break
            try:
                footprint = shapely.make_valid(row[1])
            except Exception:  # noqa: BLE001 - an unreadable footprint covers nothing
                continue
            if footprint.intersection(uncovered).area < new_ground * aim.area:
                continue
            uncovered = uncovered.difference(footprint)
            selected.append(row)
        if not selected:
            raise router_empty_error(
                sc, f"none of the {len(usable)} {spec.name} items intersecting this extent covers more than "
                    f"{new_ground:.0%} of it. {hint}".strip(), spec.empty_error_suffix)
        taken = selected
    return [{"url": str((item.get("properties") or {})[field]), "item": item, "footprint": footprint}
            for item, footprint, _ in taken]


def _file_units(spec: SourceSpec, cfg: dict[str, Any], params: dict[str, Any]) -> list[dict[str, Any]]:
    """The declared files whose stated ground meets the bbox; a file holding only recent seasons answers a window inside them."""
    bbox = tuple(float(v) for v in params["bbox"])
    now = _dt.datetime.now(_dt.timezone.utc).year
    start = params.get("start_year")
    chosen: list[dict[str, Any]] = []
    for entry in cfg["files"]:
        last = entry.get("last_seasons")
        if last is not None and start is not None and int(start) >= now - int(last) + 1:
            return [{"url": entry["url"]}]
        if last is not None:
            continue
        if any(not (bbox[2] <= w or e <= bbox[0] or bbox[3] <= s or n <= bbox[1])
               for w, s, e, n in entry["footprint"]):
            chosen.append({"url": entry["url"]})
    if not chosen:
        raise router_empty_error(
            spec.error_code_prefix, f"bbox={bbox!r} lies outside every file {spec.name} publishes.", spec.empty_error_suffix)
    ceiling = int(cfg.get("max_files", len(chosen)))
    if len(chosen) > ceiling:
        raise router_input_error(
            spec.error_code_prefix,
            f"bbox={bbox!r} spans {len(chosen)} of the files {spec.name} publishes; one read serves {ceiling}. "
            "Narrow the bbox or ask once per region.", spec.input_error_suffix)
    return chosen


def _index_units(spec: SourceSpec, cfg: dict[str, Any], params: dict[str, Any]) -> list[dict[str, Any]]:
    """The records of an index document that match the ask, each a position feature and the package it links."""
    from trid3nt.sources._router.field_map import read_path

    index = cfg["index"]
    sc = spec.error_code_prefix
    try:
        body, _ct, _url = get_bytes(get_client(), str(spec.endpoints[index["endpoint"]].url))
        document = json.loads(body.decode("utf-8"))
    except (TransportError, ValueError) as exc:
        raise router_upstream_error(sc, f"the {spec.name} index could not be read: {exc}") from exc
    records = read_path(document, index["records"])
    if not isinstance(records, list):
        raise router_upstream_error(sc, f"the {spec.name} index holds no {index['records']!r} list: its schema may have changed.")
    match = index.get("match") or {}
    wanted = str(params.get(match.get("param")) or "").strip().upper()
    bbox = params.get("bbox")
    units = []
    for record in records:
        lon, lat = read_path(record, index["lon"]), read_path(record, index["lat"])
        if not isinstance(lon, (int, float)) or not isinstance(lat, (int, float)):
            logger.warning("%s: record %r states no numeric position and is left out", spec.name, record.get("id"))
            continue
        if wanted and str(read_path(record, match["field"]) or "").strip().upper() != wanted:
            continue
        if bbox is not None and not (bbox[0] <= lon <= bbox[2] and bbox[1] <= lat <= bbox[3]):
            continue
        units.append({"url": str(read_path(record, index["link"]) or "").strip(), "row": {
            "type": "Feature", "geometry": {"type": "Point", "coordinates": [float(lon), float(lat)]}, "properties": record}})
    if not units:
        raise router_empty_error(
            sc, f"{spec.name} lists no record matching this ask" + (f" named {wanted!r}" if wanted else "")
            + (f" inside bbox={tuple(bbox)!r}" if bbox is not None else "") + ".", spec.empty_error_suffix)
    return units


def _instant(spec: SourceSpec, name: str, raw: Any) -> _dt.datetime:
    try:
        moment = _dt.datetime.fromisoformat(str(raw).strip().replace("Z", "+00:00"))
    except ValueError as exc:
        raise router_input_error(spec.error_code_prefix, f"{name}={raw!r} is not an ISO instant: {exc}", spec.input_error_suffix)
    return moment.replace(tzinfo=_dt.timezone.utc) if moment.tzinfo is None else moment.astimezone(_dt.timezone.utc)


def _timed_units(spec: SourceSpec, cfg: dict[str, Any], params: dict[str, Any]) -> list[dict[str, Any]]:
    """The one file the stated instant names under the template of the stated product."""
    timed = cfg["timed"]
    at = _instant(spec, timed["param"], params.get(timed["param"]))
    hour = at.replace(minute=0, second=0, microsecond=0)
    ahead = int(params.get("forecast_hour") or 0)
    values = {**params, "t": hour, "c": hour - _dt.timedelta(hours=ahead)}
    template = timed["templates"].get(str(params.get(timed["by_param"])))
    if template is None:
        raise router_input_error(
            spec.error_code_prefix, f"{timed['by_param']}={params.get(timed['by_param'])!r} names no file; known: "
            f"{sorted(timed['templates'])}", spec.input_error_suffix)
    return [{"url": template.format(**values)}]


def _partition_units(spec: SourceSpec, cfg: dict[str, Any], params: dict[str, Any]) -> list[dict[str, Any]]:
    """The objects of a bucket whose keys state a start instant inside the window, listed per hour, oldest first."""
    import re

    import fsspec

    part, sc = cfg["partitions"], spec.error_code_prefix
    start, end = (_instant(spec, part["window"], v) for v in params[part["window"]])
    if end <= start:
        raise router_input_error(sc, f"the window {start.isoformat()}..{end.isoformat()} ends before it starts", spec.input_error_suffix)
    cap = part.get("max_window_minutes")
    if cap is not None and (end - start) > _dt.timedelta(minutes=int(cap)):
        raise router_input_error(
            sc, f"the window is longer than the {cap} minutes one read serves; ask once per window", spec.input_error_suffix)
    bucket = part["buckets"].get(str(params.get(part["by_param"])))
    if bucket is None:
        raise router_input_error(
            sc, f"{part['by_param']}={params.get(part['by_param'])!r} names no bucket; known: {sorted(part['buckets'])}",
            spec.input_error_suffix)
    from trid3nt.sources._public_s3 import public_s3fs_kwargs

    pattern, fs = re.compile(part["start_pattern"]), fsspec.filesystem("s3", **public_s3fs_kwargs())
    found: list[tuple[str, str]] = []
    hour = start.replace(minute=0, second=0, microsecond=0)
    while hour < end:
        prefix = part["prefix"].format(year=hour.year, doy=hour.timetuple().tm_yday, hour=hour.hour)
        try:
            keys = fs.ls(f"{bucket}/{prefix}", detail=False)
        except FileNotFoundError:
            keys = []
        except OSError as exc:
            raise router_upstream_error(sc, f"{bucket}/{prefix} could not be listed: {exc}") from exc
        for key in keys:
            stamp = pattern.search(key)
            if stamp is None:
                continue
            digits = stamp.group(1)
            moment = (_dt.datetime(int(digits[:4]), 1, 1, tzinfo=_dt.timezone.utc)
                      + _dt.timedelta(days=int(digits[4:7]) - 1, hours=int(digits[7:9]), minutes=int(digits[9:11]),
                                      seconds=int(digits[11:13])))
            if start <= moment < end:
                found.append((digits, f"s3://{key}"))
        hour += _dt.timedelta(hours=1)
    if not found:
        raise router_empty_error(
            sc, f"{bucket} holds no object for {start.isoformat()}..{end.isoformat()}: the window may pre-date the record "
                "or fall in an ingest gap.", spec.empty_error_suffix)
    ceiling = int(part.get("max_files", len(found)))
    if len(found) > ceiling:
        raise router_input_error(
            sc, f"the window holds {len(found)} objects, past the {ceiling} one read serves; shorten it", spec.input_error_suffix)
    return [{"url": url} for _, url in sorted(found)]


def locate(spec: SourceSpec, params: dict[str, Any]) -> list[dict[str, Any]]:
    """Where the request's features are read from, by the first of the locators the row declares."""
    cfg = (spec.ingest or {})["features"]
    for name, locator in (("items", _item_units), ("files", _file_units), ("timed", _timed_units),
                          ("partitions", _partition_units)):
        if name in cfg:
            return locator(spec, cfg, params)
    return _index_units(spec, cfg, params)


def _netcdf_frame(spec: SourceSpec, cfg: dict[str, Any], params: dict[str, Any], url: str) -> Any:
    """The rows of a netCDF object's dimension as a frame, every variable on it a column under its own name."""
    import fsspec
    import geopandas as gpd
    import netCDF4
    import numpy as np
    import pandas as pd

    from trid3nt.sources._public_s3 import public_s3fs_kwargs

    sc = spec.error_code_prefix
    try:
        with fsspec.open(url, "rb", **(public_s3fs_kwargs() if url.startswith("s3://") else {})) as handle:
            data = handle.read()
        dataset = netCDF4.Dataset("object.nc", memory=data)
    except (OSError, ValueError) as exc:
        raise router_upstream_error(sc, f"{url} could not be read: {exc}") from exc
    with dataset:
        dim = cfg["dimension"]
        if dim not in dataset.dimensions:
            raise router_upstream_error(sc, f"{url} has no dimension {dim!r}; it has {sorted(dataset.dimensions)}")
        columns: dict[str, Any] = {}
        for name, variable in dataset.variables.items():
            squeezed = variable.dimensions[-1:] == (dim,) and all(dataset.dimensions[d].size == 1 for d in variable.dimensions[:-1])
            if squeezed:
                values = variable[:]
                values = np.ma.filled(values.astype("float64"), np.nan) if values.dtype.kind == "f" and np.ma.isMaskedArray(values) \
                    else np.asarray(values)
                columns[name] = values.reshape(-1)
        scalars = {}
        for name, variable in dataset.variables.items():
            if variable.size == 1 and name not in columns and "since" in str(getattr(variable, "units", "")):
                scalars[name] = netCDF4.num2date(variable[:].reshape(-1)[0], variable.units, only_use_cftime_datetimes=False,
                                                 only_use_python_datetimes=True).replace(tzinfo=_dt.timezone.utc).isoformat()
    frame = pd.DataFrame(columns)
    if "x" in cfg:
        west, south, east, north = (float(v) for v in params["bbox"])
        x, y = frame[cfg["x"]], frame[cfg["y"]]
        frame = frame[np.isfinite(x) & np.isfinite(y) & (x >= west) & (x < east) & (y >= south) & (y < north)]
    if "select" in cfg:
        wanted = {int(v) for v in params[cfg["select"]["param"]]}
        frame = frame[frame[cfg["select"]["variable"]].isin(wanted)]
    for name, text in scalars.items():
        frame[name] = text
    frame = frame.reset_index(drop=True)
    if "x" in cfg:
        return gpd.GeoDataFrame(frame, geometry=gpd.points_from_xy(frame[cfg["x"]], frame[cfg["y"]]), crs=spec.normalize.crs)
    return gpd.GeoDataFrame(frame, geometry=[None] * len(frame), crs=spec.normalize.crs)


def _package(url: str) -> zipfile.ZipFile:
    import fsspec

    return zipfile.ZipFile(fsspec.open(url, "rb").open())


def _members(spec: SourceSpec, url: str, suffixes: list[str]) -> dict[str, str]:
    """The text of a package's top-level members ending in one of ``suffixes``, as the package holds them."""
    try:
        with _package(url) as archive:
            return {name: archive.read(name).decode("utf-8", "replace") for name in archive.namelist()
                    if "/" not in name and name.lower().endswith(tuple(s.lower() for s in suffixes))}
    except (OSError, ValueError, zipfile.BadZipFile) as exc:
        raise router_upstream_error(spec.error_code_prefix, f"package {url} could not be opened: {exc}") from exc


def _release_of(spec: SourceSpec, url: str) -> dict[str, Any]:
    entry = next(f for f in (spec.ingest or {})["features"]["files"] if f["url"] == url)
    return {"archive": {"name": url.rsplit("/", 1)[1], "url": url, "bytes": entry["bytes"]}}


def _stored(spec: SourceSpec, url: str, container: str) -> Any:
    """The container directory of a zipped package in the release store, downloaded and extracted on its first use only."""
    from pathlib import Path

    from .release import member_path

    release = _release_of(spec, url)
    return member_path(spec, release, Path(release["archive"]["name"]).stem + container)


def _package_url(spec: SourceSpec, read: dict[str, Any], url: str) -> str:
    """Where a package's own text is read from: the stored copy where the row stores its packages, else the url."""
    if not read.get("stored"):
        return url
    from .release import _folder

    release = _release_of(spec, url)
    return str(_folder(release) / release["archive"]["name"])


def _path(spec: SourceSpec, read: dict[str, Any], url: str) -> str:
    """The GDAL path of one source: a zipped package opened in place, a container directory inside it, or the file itself."""
    if not url.lower().endswith(".zip"):
        return f"/vsicurl/{url}"
    if read.get("stored"):
        return str(_stored(spec, url, read["container"]))
    container = read.get("container")
    if container is None:
        return f"/vsizip//vsicurl/{url}"
    try:
        with _package(url) as archive:
            names = sorted({name.split("/")[0] for name in archive.namelist()})
    except (OSError, ValueError, zipfile.BadZipFile) as exc:
        raise router_upstream_error(spec.error_code_prefix, f"package {url} could not be opened: {exc}") from exc
    held = next((name for name in names if name.lower().endswith(container)), None)
    if held is None:
        raise router_upstream_error(spec.error_code_prefix, f"package {url} carries no {container} (members: {names[:8]})")
    return f"/vsizip//vsicurl/{url}/{held}"


def _where(read: dict[str, Any], params: dict[str, Any]) -> str | None:
    """The attribute filter of the read: each declared clause whose params are stated, joined."""
    parts = []
    for clause in read.get("where") or []:
        if all(params.get(name) is not None for name in clause.get("require", [])):
            values = {name: (str(value).replace("'", "''") if isinstance(value, str) else value)
                      for name, value in params.items() if value is not None}
            values.update({name: str(values[name]).upper() for name in clause.get("upper", [])})
            parts.append(str(clause["template"]).format(**values))
    return " AND ".join(parts) or None


def _typed(frame: Any) -> Any:
    """A text file's columns: a blank cell is null, and a column whose every cell is a number is one."""
    import pandas as pd

    for name in [c for c in frame.columns if c != frame.geometry.name and frame[c].dtype == object]:
        cells = frame[name].astype("string").str.strip().replace("", pd.NA)
        numbers = pd.to_numeric(cells, errors="coerce")
        frame[name] = numbers if bool((numbers.notna() == cells.notna()).all()) else cells.astype(object).where(cells.notna(), None)
    return frame


def _layer(read: dict[str, Any], path: str) -> str | None:
    import pyogrio

    if "layer" in read:
        return str(read["layer"])
    if "layer_suffix" in read:
        names = [str(row[0]) for row in pyogrio.list_layers(path)]
        return next((name for name in names if name.lower().endswith(str(read["layer_suffix"]).lower())), None)
    return None


def _layer_bbox(path: str, layer: str | None, bbox: Any) -> tuple[float, float, float, float]:
    """The request's EPSG:4326 box in the CRS the layer is stored in."""
    import pyogrio
    from pyproj import CRS, Transformer

    stored = pyogrio.read_info(path, layer=layer).get("crs")
    if not stored or CRS.from_user_input(stored) == CRS.from_epsg(4326):
        return tuple(float(v) for v in bbox)
    return tuple(Transformer.from_crs(4326, stored, always_xy=True).transform_bounds(*(float(v) for v in bbox)))


def _read_unit(spec: SourceSpec, cfg: dict[str, Any], params: dict[str, Any], unit: dict[str, Any]) -> list[dict[str, Any]]:
    """One source's features, every field under its own name; a package the declared fields are missing from is left out."""
    sc = spec.error_code_prefix
    read = cfg.get("read") or {}
    if "netcdf" in read:
        return frame_features(_netcdf_frame(spec, read["netcdf"], params, unit["url"]))
    path = _path(spec, read, unit["url"]) if unit["url"] else ""
    if not path:
        return []
    layer = _layer(read, path)
    if "layer_suffix" in read and layer is None:
        logger.warning("%s: no %s layer in %s; the index record stands alone", spec.name, read["layer_suffix"], unit["url"])
        return []
    options = {key: read[key] for key in ("x", "y") if key in read}
    kwargs: dict[str, Any] = {}
    if read.get("window"):
        kwargs["bbox"] = _layer_bbox(path, layer, params["bbox"])
    if options:
        kwargs.update(X_POSSIBLE_NAMES=options["x"], Y_POSSIBLE_NAMES=options["y"], KEEP_GEOM_COLUMNS="NO")
    frame = read_dataframe(spec, path, layer=layer, where=_where(read, params), **kwargs)
    if options:
        frame = _typed(frame).set_crs(spec.normalize.crs, allow_override=True)
    missing = [name for name in read.get("require", []) if name not in frame.columns]
    if missing:
        raise router_input_error(
            sc, f"{unit['url']} carries no {', '.join(missing)}, so what its numbers are measured from is unknown "
                "and nothing here can supply it.", spec.input_error_suffix)
    return frame_features(frame)


def _whole_groups(features: list[dict[str, Any]], field: str, bbox: Any) -> list[dict[str, Any]]:
    """Every feature of each group (a storm) that has one inside the bbox: a group is read whole or not at all."""
    from shapely.geometry import shape

    west, south, east, north = (float(v) for v in bbox)
    touching = {f["properties"].get(field) for f in features
                if f.get("geometry") is not None
                and west <= shape(f["geometry"]).x <= east and south <= shape(f["geometry"]).y <= north}
    return [f for f in features if f["properties"].get(field) in touching]


def execute(spec: SourceSpec, params: dict[str, Any]) -> bytes:
    """Locate, read and serialize: the request's features as FlatGeobuf."""
    from trid3nt.sources.cache import record_item_metadata

    cfg = (spec.ingest or {})["features"]
    read = cfg.get("read") or {}
    units = locate(spec, params)
    features: list[dict[str, Any]] = []
    left_out: list[str] = []
    used: list[dict[str, Any]] = []
    for unit in units:
        if "row" in unit:
            features.append(unit["row"])
        try:
            found = _read_unit(spec, cfg, params, unit)
        except Exception as exc:  # noqa: BLE001 - a package that cannot be read leaves out its own ground only
            if "items" not in cfg:
                raise
            left_out.append(f"{unit['url']}: {exc}")
            logger.warning("%s: %s left out (%s)", spec.name, unit["url"], exc)
            continue
        features += found
        if "item" in unit:
            item = dict(unit["item"])
            if cfg.get("metadata"):
                item["package"] = _members(spec, unit["url"], cfg["metadata"])
            used.append({"item": item, "footprint": unit["footprint"]})
    if "items" in cfg:
        if not used:
            raise router_empty_error(
                spec.error_code_prefix, f"every {spec.name} item over this extent refused: " + " | ".join(left_out),
                spec.empty_error_suffix)
        record_item_metadata([row["item"] for row in used], [row["footprint"] for row in used])
        if left_out:
            from trid3nt.inputs.run_notes import journal_note

            for text in left_out:
                journal_note(f"{spec.name} item left out ({text})")
    if "files" in cfg and cfg.get("metadata"):
        from trid3nt.sources.cache import record_provenance

        record_provenance({"files": [{"url": unit["url"],
                                      "package": _members(spec, _package_url(spec, read, unit["url"]), cfg["metadata"])}
                                     for unit in units]})
    if read.get("whole_groups"):
        features = _whole_groups(features, read["whole_groups"], params["bbox"])
    if not features:
        raise router_empty_error(spec.error_code_prefix, f"{spec.name} holds no feature for this ask.", spec.empty_error_suffix)
    ceiling = spec.gates.max_features
    if ceiling is not None and len(features) > ceiling:
        raise router_input_error(
            spec.error_code_prefix, f"{len(features)} features exceed the {ceiling}-feature ceiling; narrow the ask.",
            "RESULT_TOO_LARGE")
    return features_to_fgb_bytes(features, spec, params)
