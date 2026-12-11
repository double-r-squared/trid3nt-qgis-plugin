"""ogr-vector executor: a published vector layer read through a GDAL vector driver.

One access mode over three source shapes: an ArcGIS query URL, an OGC API - Features
collection, or a vector member inside a remote ZIP. The driver owns the socket, the
paging and the decode; this module owns the row vocabulary."""

from __future__ import annotations

import json
import logging
import threading
from typing import Any
from urllib.parse import urlencode

from trid3nt_contracts.source_spec import SourceSpec

from ..errors import (
    RouterError,
    router_empty_error,
    router_input_error,
    router_upstream_error,
)
from ..hooks import resolve_hook
from ..transport import TransportError, get_client, get_once
from .vector_fgb import build_where, features_to_fgb_bytes, resolve_endpoints

logger = logging.getLogger(
    "trid3nt.sources._router.executors.vector_ogr"
)

__all__ = [
    "build_query", "open_path", "zip_urls", "fetch_from_endpoint", "fetch_features",
    "execute", "read_dataframe", "frame_features",
]

#: Read policy for every driver read here; GDAL's default is retry OFF.
_READ_PATH = {
    "GDAL_HTTP_MAX_RETRY": "5",
    "GDAL_HTTP_RETRY_DELAY": "1",
    "GDAL_HTTP_RETRY_CODES": "429,500,502,503,504",
}

#: libgdal config options are process-global: per-source headers are installed and withdrawn around their read.
_config_lock = threading.Lock()


# pyogrio links its own libgdal, so the read policy goes through ``pyogrio.set_gdal_config_options``
# (a ``rasterio.Env`` does not reach it). GDAL discards the S3 XML ``<Code>`` body, and its
# backoff is exponential-with-jitter, not the server's ``Retry-After``.
class _ReadPolicy:
    def __init__(self, spec: SourceSpec) -> None:
        ogr = (spec.ingest or {}).get("ogr") or {}
        headers = dict(ogr.get("headers") or {})
        ua = headers.pop("User-Agent", None) or (spec.auth.user_agent if spec.auth else None)
        self._opts: dict[str, str] = dict(_READ_PATH)
        if ua:
            self._opts["GDAL_HTTP_USERAGENT"] = str(ua)
        if headers:
            self._opts["GDAL_HTTP_HEADERS"] = "\r\n".join(
                f"{k}: {v}" for k, v in headers.items()
            )

    def __enter__(self) -> None:
        import pyogrio

        _config_lock.acquire()
        self._prior = {k: pyogrio.get_gdal_config_option(k) for k in self._opts}
        pyogrio.set_gdal_config_options(self._opts)

    def __exit__(self, *exc: Any) -> None:
        import pyogrio

        pyogrio.set_gdal_config_options(self._prior)
        _config_lock.release()




def build_query(
    spec: SourceSpec,
    bbox: tuple[float, float, float, float] | None,
    *,
    where: str = "1=1",
    endpoint: Any | None = None,
    page_size: int | None = None,
) -> str:
    """The ArcGIS ``/query`` URL the ESRIJSON driver opens, without an offset (paging is the driver's); ``bbox=None`` omits the envelope."""
    ingest = spec.ingest or {}
    qt = ingest.get("query_template", {})
    if endpoint is None:
        endpoint = spec.endpoints.get("data") or next(iter(spec.endpoints.values()))
    url = endpoint.url or endpoint.url_template or ""
    q: dict[str, str] = {
        "where": where,
        "outFields": str(qt.get("out_fields", "*")),
        "outSR": "4326",
        "f": "json",
        "returnGeometry": "true",
    }
    order_by = qt.get("order_by")
    if order_by:
        q["orderByFields"] = str(order_by)
    if page_size is not None:
        q["resultRecordCount"] = str(page_size)
    if bbox is not None:
        min_lon, min_lat, max_lon, max_lat = bbox
        if ingest.get("geometry_envelope") == "json":
            q["geometry"] = json.dumps({
                "xmin": min_lon, "ymin": min_lat, "xmax": max_lon, "ymax": max_lat,
                "spatialReference": {"wkid": 4326},
            })
        else:
            q["geometry"] = f"{min_lon},{min_lat},{max_lon},{max_lat}"
            q["inSR"] = "4326"
        q["geometryType"] = "esriGeometryEnvelope"
        q["spatialRel"] = "esriSpatialRelIntersects"
    for k, v in (endpoint.query or {}).items():
        q[str(k)] = str(v)
    return f"{url}?{urlencode(q)}"


def open_path(spec: SourceSpec, url: str) -> str:
    driver = str(((spec.ingest or {}).get("ogr") or {}).get("driver", "ESRIJSON"))
    if driver == "ESRIJSON":
        return f"ESRIJSON:{url}"
    if driver == "OAPIF":
        return f"OAPIF:{url}"
    if driver == "vsizip":
        # One layer per TIGER-shaped archive needs no member name.
        member = str(((spec.ingest or {}).get("ogr") or {}).get("member", ""))
        return f"/vsizip//vsicurl/{url}/{member}" if member else f"/vsizip//vsicurl/{url}"
    raise router_input_error(
        spec.error_code_prefix, f"unknown ogr driver {driver!r}", spec.input_error_suffix
    )


def zip_urls(spec: SourceSpec, params: dict[str, Any], endpoint: Any) -> list[str]:
    """The ZIP URLs this request spans: the source's own planner, else the endpoint."""
    if spec.hooks is not None and spec.hooks.build_request:
        return [p.url for p in resolve_hook(spec.hooks.build_request)(spec, params)]
    return [endpoint.url or endpoint.url_template or ""]


def _verbatim_upstream(spec: SourceSpec, url: str, exc: Exception) -> RouterError:
    """The upstream's own message for a malformed read, via ONE un-retried GET of a query URL."""
    driver = str(((spec.ingest or {}).get("ogr") or {}).get("driver", "ESRIJSON"))
    if driver != "ESRIJSON":
        return router_upstream_error(spec.error_code_prefix, f"read failed url={url}: {exc}")
    try:
        body, _status = get_once(get_client(), url)
        parsed = json.loads(body.decode("utf-8", "replace"))
    except (TransportError, Exception):  # noqa: BLE001 -- the driver's text stands
        return router_upstream_error(spec.error_code_prefix, f"read failed url={url}: {exc}")
    if isinstance(parsed, dict) and "error" in parsed:
        return router_upstream_error(
            spec.error_code_prefix, f"error envelope url={url}: {parsed['error']}"
        )
    return router_upstream_error(spec.error_code_prefix, f"read failed url={url}: {exc}")


def read_dataframe(spec: SourceSpec, path: str, *, url: str | None = None, **kwargs: Any) -> Any:
    """One GDAL path read under the row's read policy into a frame in EPSG:4326; the driver's own refusal is named."""
    import pyogrio

    try:
        with _ReadPolicy(spec):
            frame = pyogrio.read_dataframe(path, **{k: v for k, v in kwargs.items() if v is not None})
    except RouterError:
        raise
    except Exception as exc:  # noqa: BLE001 -- pyogrio DataSourceError and kin
        raise _verbatim_upstream(spec, url or path, exc)
    return frame.to_crs("EPSG:4326") if frame.crs is not None and frame.crs.to_epsg() != 4326 else frame


def frame_features(frame: Any) -> list[dict[str, Any]]:
    """The rows of a frame as GeoJSON features, every column under its own name."""
    return [
        {"type": "Feature", "geometry": geom, "properties": props}
        for geom, props in zip(
            (None if g is None else g.__geo_interface__ for g in frame.geometry),
            frame.drop(columns=[frame.geometry.name]).to_dict(orient="records"),
        )
    ]


def fetch_from_endpoint(
    spec: SourceSpec, endpoint: Any, params: dict[str, Any]
) -> list[dict[str, Any]]:
    ingest = spec.ingest or {}
    ogr = ingest.get("ogr") or {}
    driver = str(ogr.get("driver", "ESRIJSON"))
    bbox = params.get("bbox")
    bbox = tuple(bbox) if bbox is not None else None
    max_features = spec.gates.max_features or 30000
    # A caller's CAP is a single-shot request: the service page and the ceiling move together.
    capped = params.get("max_records")
    page_size = int(capped) if capped is not None else None
    if capped is not None:
        max_features = int(capped)

    read_kwargs: dict[str, Any] = {"max_features": max_features}
    if driver == "ESRIJSON":
        if page_size is None and ogr.get("page_size"):
            page_size = int(ogr["page_size"])
        urls = [build_query(
            spec, bbox, where=build_where(spec, params), endpoint=endpoint,
            page_size=page_size,
        )]
    else:
        if bbox is not None:
            read_kwargs["bbox"] = bbox
        if driver == "OAPIF":
            read_kwargs["layer"] = str(ogr.get("layer", ""))
            urls = [endpoint.url or endpoint.url_template or ""]
        else:
            urls = zip_urls(spec, params, endpoint)

    out: list[dict[str, Any]] = []
    for url in urls:
        df = read_dataframe(spec, open_path(spec, url), url=url, **read_kwargs)
        if capped is None and len(df) >= max_features:
            raise router_input_error(
                spec.error_code_prefix,
                f"the query reached the {max_features}-feature ceiling, so the read may be "
                "cut short; narrow the box.", "RESULT_TOO_LARGE")
        out.extend(frame_features(df))
    logger.info(
        "router.vector_ogr: %s read %d feature(s) from %d url(s) (source=%s)",
        driver, len(out), len(urls), spec.source_class,
    )
    if not out and ogr.get("empty_is_typed_error"):
        # A bbox the archive does not reach is out of coverage, not an empty answer.
        raise router_empty_error(
            spec.error_code_prefix, f"no features intersect bbox={bbox}",
            spec.empty_error_suffix,
        )
    return out


def fetch_features(spec: SourceSpec, params: dict[str, Any]) -> list[dict[str, Any]]:
    """Fetch across the resolved endpoint chain; mirrors publish the SAME dataset, so a hop is silent."""
    chain = resolve_endpoints(spec, params)
    last_exc: Exception | None = None
    for i, endpoint in enumerate(chain):
        try:
            return fetch_from_endpoint(spec, endpoint, params)
        except Exception as exc:  # noqa: BLE001 -- try the next mirror
            last_exc = exc
            if i < len(chain) - 1:
                logger.warning(
                    "router.vector_ogr: endpoint %d/%d failed (%s); trying fallback",
                    i + 1, len(chain), exc,
                )
    assert last_exc is not None
    if len(chain) > 1:
        raise router_upstream_error(
            spec.error_code_prefix,
            f"all {len(chain)} endpoints failed; last error: {last_exc}",
        )
    raise last_exc


def execute(spec: SourceSpec, params: dict[str, Any]) -> bytes:
    return features_to_fgb_bytes(fetch_features(spec, params), spec, params)
