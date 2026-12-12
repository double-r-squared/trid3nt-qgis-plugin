"""Draft a source row from a STAC collection: what the collection states is filled verbatim, the rest is an open hole.

    venvs/agent/bin/python scripts/stac_draft_record.py <stac api url> <collection id> --publisher <publisher id> [--out DIR]

The publisher id is required: a STAC provider has a name and a url, never a short id. The draft is
``DIR/<publisher>/<dataset>/record.yaml`` (+ ``corpus.yaml``) in the naming form of a row, ``stac_id`` being
``<publisher>/<collection id>`` verbatim. A field a collection cannot state - the data class, the quantity, the vertical
datum, the provenance, the gates - is ``{open_hole: <what is needed>}``; a row holding one refuses to load, naming it,
so a person completes the draft before anything is fetched. Nothing here is a runtime source.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any
from urllib.request import Request, urlopen

import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from trid3nt.sources.declared import source_name  # noqa: E402

_COG = "cloud-optimized"
_VECTOR_TYPES = ("flatgeobuf", "geoparquet", "parquet")


def hole(need: str) -> dict[str, str]:
    return {"open_hole": need}


def _assets(collection: dict[str, Any]) -> list[dict[str, Any]]:
    stated = collection.get("item_assets") or collection.get("assets") or {}
    return [a for a in stated.values() if isinstance(a, dict) and "data" in (a.get("roles") or ["data"])]


def _shape(collection: dict[str, Any]) -> tuple[str | None, str | None]:
    """``(geometry, shape)`` read off the data assets' media types, or ``(None, None)`` when they state neither."""
    kinds = {str(a.get("type", "")).lower() for a in _assets(collection)}
    if kinds and all(_COG in k for k in kinds):
        return "raster", "raster-cog"
    if kinds and all(any(v in k for v in _VECTOR_TYPES) for k in kinds):
        return None, "vector-fgb"
    return None, None


def _single(values: list[Any]) -> Any:
    """The one value every entry states, else None."""
    unique = {json.dumps(v, sort_keys=True) for v in values if v is not None}
    return json.loads(unique.pop()) if len(unique) == 1 else None


def _bands(collection: dict[str, Any]) -> list[dict[str, Any]]:
    out = []
    for asset in _assets(collection):
        out.extend(b for b in asset.get("raster:bands") or [] if isinstance(b, dict))
    return out


def _ring(bbox: list[float]) -> list[list[float]]:
    w, s, e, n = (float(v) for v in bbox[:4])
    return [[w, s], [e, s], [e, n], [w, n], [w, s]]


def draft(collection: dict[str, Any], *, api: str, publisher: str) -> tuple[dict[str, Any], dict[str, Any]]:
    """``(record, corpus)`` mappings drafted from one STAC collection."""
    stac_id = f"{publisher}/{collection['id']}"
    name = source_name(stac_id)
    geometry, shape = _shape(collection)
    bands = _bands(collection)
    gsd = (collection.get("summaries") or {}).get("gsd")
    resolution = _single([b.get("spatial_resolution") for b in bands]) or (
        _single(gsd) if isinstance(gsd, list) else gsd)
    units = _single([b.get("unit") for b in bands])
    spatial = ((collection.get("extent") or {}).get("spatial") or {}).get("bbox") or []
    interval = (((collection.get("extent") or {}).get("temporal") or {}).get("interval") or [[None, None]])[0]
    extent: dict[str, Any] = {"kind": hole("surface or service: a collection bbox is a box, not a footprint")}
    if spatial:
        extent["rings"] = [_ring(spatial[0])]
    window: dict[str, Any] = {"series": hole("series (a window a run may fall outside) or one static surface")}
    if interval[0]:
        window["earliest"] = interval[0]
    if interval[1]:
        window["latest"] = interval[1]
    coverage = {
        "data_class": hole("the data class this collection serves"),
        "extent": extent,
        "window": window,
        "resolution_m": resolution if resolution is not None else hole("native cell in metres; the collection states none"),
        "vertical_datum": hole("the vertical datum, or null for a quantity with none (proj:* is horizontal)"),
        "provenance": hole("measured or modelled"),
    }
    stac: dict[str, Any] = {"root": api, "collection": collection["id"]}
    record = {
        "id": name,
        "stac_id": stac_id,
        "types": [coverage],
        "geometry": geometry or hole("raster, point, line or polygon; the assets state no such type"),
        "units": units if units is not None else hole("units of the quantity; the collection states none"),
        "quantity": hole("the physical quantity named in the model dictionary"),
        "area_independent": None,
        "access": {
            "schema_version": "v1",
            "source_class": name.replace(".", "_"),
            "shape": shape or hole("the output shape; the assets state no supported media type"),
            "supports_global_query": False,
            "endpoints": {"data": {"url": api}},
            "auth": hole("auth mode and the signing the endpoint needs"),
            "params": hole("the params a call takes (bbox, window, band)"),
            "gates": hole("max bbox or span; the collection states none"),
            "ingest": {"access": "stac", "stac": stac, "select": hole("mosaic or best scene"),
                       "asset_by_param": hole("which asset serves which request")},
            "normalize": {"crs": hole("horizontal CRS of the served grid")},
            "output": hole("layer type, extension, role and style"),
            "cache": hole("ttl class"),
            "payload_estimate": hole("payload model and bounds"),
        },
    }
    caveats = []
    for label, field in (("license", "license"), ("doi", "sci:doi"), ("cite as", "sci:citation")):
        if collection.get(field):
            caveats.append(f"{label}: {collection[field]}")
    for link in collection.get("links") or []:
        if link.get("rel") == "cite-as" and link.get("href"):
            caveats.append(f"cite as: {link['href']}")
    corpus = {
        "id": name,
        "docstring": collection.get("description") or collection.get("title") or hole("the tool docstring"),
        "caveats": caveats,
        "intents": [collection[k] for k in ("title",) if collection.get(k)] + list(collection.get("keywords") or []),
        "search_intents": [],
    }
    return record, corpus


def fetch_collection(api: str, collection_id: str) -> dict[str, Any]:
    url = f"{api.rstrip('/')}/collections/{collection_id}"
    with urlopen(Request(url, headers={"Accept": "application/json"}), timeout=30) as response:
        return json.loads(response.read())


def write(record: dict[str, Any], corpus: dict[str, Any], out: Path) -> Path:
    folder = out.joinpath(*record["id"].split("."))
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "record.yaml").write_text(yaml.safe_dump(record, sort_keys=False))
    (folder / "corpus.yaml").write_text(yaml.safe_dump(corpus, sort_keys=False))
    return folder


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("api")
    parser.add_argument("collection")
    parser.add_argument("--publisher", required=True, help="the publisher id, as in publisher/dataset")
    parser.add_argument("--out", type=Path, default=Path("."), help="directory the draft folder is written under")
    args = parser.parse_args()
    record, corpus = draft(fetch_collection(args.api, args.collection), api=args.api, publisher=args.publisher)
    print(write(record, corpus, args.out))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
