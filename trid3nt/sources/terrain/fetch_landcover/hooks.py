"""landcover hooks: NLCD read straight from the MRLC GeoServer WCS.

``pre_resolve`` normalizes the dataset alias, parses the vintage year and names the
coverage that vintage is published as; ``read`` is the one socketed step, a WCS
1.0.0 GetCoverage over the quantized box at the asked spacing; ``envelope`` builds
the validation sidecar the downstream builder reads."""

# The resolution asked is the resolution served and the resolution keyed. Only the
# 30 m native floor moves a request, and the sidecar states it; a bbox needing more
# pixels per axis than the service serves refuses on the row's own max_px.
#
# The sidecar fields -- vintage year, dataset, source, effective and native resolution,
# whether it was downsampled and the note saying so -- live on the result SUBCLASS,
# because ``LayerURI`` is a frozen extra-forbid contract.

from __future__ import annotations

from typing import Any

from trid3nt_contracts.source_spec import SourceSpec

from ..._fetch_common import (
    MAX_PX_PER_AXIS, bbox_pixel_dims, enforce_pixel_budget, round_bbox_to_resolution)
from ..._router import hooks as _hooks
from ..._router.errors import (
    router_empty_error, router_input_error, router_upstream_error)
from ..._router.transport import TransportError, get_bytes, get_client

__all__ = ["pre_resolve", "read", "envelope"]

_DEFAULT_NLCD_DATASET = "nlcd_2021"
_NATIVE_RES_M = 30


@_hooks.register_hook("landcover.pre_resolve")
def pre_resolve(spec: SourceSpec, params: dict[str, Any]) -> dict[str, Any]:
    """Normalize the dataset, parse the vintage and name its coverage, PURE.
    Returns a params-merge carrying the resolved dataset, vintage year, coverage
    identifier, effective resolution, re-quantized bbox and downsample flag, all
    entering the cache key."""
    sc = spec.error_code_prefix
    isfx = spec.input_error_suffix
    dataset = params.get("dataset") or _DEFAULT_NLCD_DATASET
    if not isinstance(dataset, str) or not dataset.strip():
        raise router_input_error(sc, f"dataset must be a non-empty string; got {dataset!r}", isfx)

    normalized = dataset.strip().lower()
    if normalized in ("nlcd", "nlcd_"):
        dataset = _DEFAULT_NLCD_DATASET

    if dataset.startswith("esa_worldcover_"):
        raise router_upstream_error(
            sc,
            "ESA WorldCover branch is not implemented in the v0.1 substrate "
            "(reserved for a follow-up job; opt into NLCD by passing "
            "dataset='nlcd_2021' / 'nlcd_2019').",
        )
    if not dataset.startswith("nlcd_"):
        raise router_input_error(
            sc,
            f"unsupported dataset={dataset!r}; allowed: 'nlcd' (default vintage, "
            f"currently {_DEFAULT_NLCD_DATASET!r}) or 'nlcd_YYYY' (Tier-1 CONUS), "
            "'esa_worldcover_' (opt-in, forward-looking - not implemented).",
            isfx,
        )
    try:
        vintage_year = int(dataset.split("_", 1)[1])
    except (IndexError, ValueError):
        raise router_input_error(
            sc,
            f"could not parse NLCD vintage year from dataset={dataset!r}; "
            "expected 'nlcd_YYYY' (e.g. 'nlcd_2021').",
            isfx,
        )

    wcs = (spec.ingest or {}).get("wcs") or {}
    published = {int(k): str(v) for k, v in (wcs.get("coverage_by_year") or {}).items()}
    coverage = published.get(vintage_year)
    if coverage is None:
        raise router_upstream_error(
            sc,
            f"NLCD vintage year {vintage_year} is not published as a coverage "
            f"(available: {sorted(published)}).",
        )

    bbox = [float(v) for v in params["bbox"]]
    requested_res = int(params.get("resolution_m") or _NATIVE_RES_M)
    effective_res = max(_NATIVE_RES_M, requested_res)
    quantized = round_bbox_to_resolution(tuple(bbox), effective_res)

    return {
        "dataset": dataset,
        "vintage_year": vintage_year,
        "coverage": coverage,
        "resolution_m": effective_res,
        "bbox": list(quantized),
        "downsampled": effective_res > _NATIVE_RES_M,
    }


@_hooks.register_hook("landcover.read")
def read(spec: SourceSpec, params: dict[str, Any], *,
         timeout_s: float) -> tuple[Any, Any, Any]:
    """One WCS GetCoverage over the quantized box, as ``(class array, transform, crs)``.
    A box needing more pixels per axis than the service serves refuses naming the spacing
    that fits; class 0 (background) is the dataset's no-data and an all-no-data window is
    no coverage."""
    import numpy as np
    import rasterio

    wcs = spec.ingest["wcs"]
    bbox = tuple(float(v) for v in params["bbox"])
    resolution_m = float(params["resolution_m"])
    budget = int(wcs.get("max_px", MAX_PX_PER_AXIS))
    enforce_pixel_budget(bbox, resolution_m, budget_px=budget, source=spec.name)
    width_px, height_px = bbox_pixel_dims(bbox, resolution_m, px_min=1, px_max=budget)

    # WCS 1.0.0: COVERAGE names the layer, CRS states the BBOX frame and the grid is
    # the WIDTH x HEIGHT cells over that BBOX.
    query = {
        "SERVICE": "WCS", "VERSION": str(wcs.get("version", "1.0.0")),
        "REQUEST": "GetCoverage", "COVERAGE": str(params["coverage"]),
        "CRS": spec.normalize.crs, "BBOX": ",".join(str(v) for v in bbox),
        "WIDTH": str(width_px), "HEIGHT": str(height_px),
        "FORMAT": str(wcs.get("image_format", "GeoTIFF")),
    }
    try:
        body, content_type, _url = get_bytes(
            get_client(), str(spec.endpoints["data"].url), params=query,
            headers={"User-Agent": spec.auth.user_agent})
    except TransportError as exc:
        raise router_upstream_error(
            spec.error_code_prefix,
            f"MRLC WCS GetCoverage failed for bbox={bbox}: {exc}")
    # A logical WCS error answers HTTP 200 with an XML exception body, refused verbatim.
    if "tiff" not in (content_type or "").lower():
        raise router_upstream_error(
            spec.error_code_prefix,
            f"MRLC WCS answered content-type={content_type!r} for bbox={bbox}; "
            f"body preview: {body[:400]!r}")

    with rasterio.io.MemoryFile(body) as mem, mem.open() as src:
        array = src.read(1).astype("float32")
        transform, crs = src.transform, src.crs
    array[array <= float(wcs["nodata_sentinel"])] = np.nan
    if not np.isfinite(array).any():
        raise router_empty_error(
            spec.error_code_prefix,
            f"the window over bbox={bbox} is entirely the dataset's own no-data "
            "(class 0, background); no valid pixels", spec.empty_error_suffix)
    return array, transform, crs


@_hooks.register_hook("landcover.envelope")
def envelope(spec: SourceSpec, params: dict[str, Any], layer: Any, data: bytes | None) -> dict[str, Any]:
    """The Manning's-validation sidecar (-> LandcoverResult)."""
    vintage_year = int(params["vintage_year"])
    effective_res = int(params["resolution_m"])
    downsampled = bool(params.get("downsampled"))
    note = None
    if downsampled:
        note = (
            f"Landcover fetched at the {effective_res} m asked for (NLCD native is {_NATIVE_RES_M} m). "
            "NLCD class codes are preserved (nearest-neighbor resampling on the export grid). "
            "Category boundaries are approximate at this scale."
        )
    name = f"NLCD Land Cover ({vintage_year})" + (f" at {effective_res} m" if downsampled else "")
    return {
        "name": name,
        "nlcd_vintage_year": vintage_year,
        "dataset": str(params["dataset"]),
        "source": "mrlc-wcs",
        "effective_resolution_m": effective_res,
        "native_resolution_m": _NATIVE_RES_M,
        "downsampled": downsampled,
        "downsampling_note": note,
    }
