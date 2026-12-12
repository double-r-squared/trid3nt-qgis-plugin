"""Join the fields of one layer onto the features of another by a shared key."""

from __future__ import annotations

from typing import Annotated, Any, Mapping

from trid3nt_contracts.execution import LayerURI, layer_seed
from trid3nt_contracts.tool_registry import AtomicToolMetadata

from trid3nt.entries import register_entry
from trid3nt.routines import OpsError
from trid3nt.assist.ports import PASSES, Vector

_METADATA = AtomicToolMetadata(name="join_by_key", ttl_class="live-no-cache")


def _key(value: Any) -> str | None:
    """A key as text, a whole number and its float spelling being one key."""
    if value is None or value == "":
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return str(value).strip()
    return str(int(number)) if number == int(number) else str(number)


@register_entry("routine", _METADATA)
def join_by_key(layer: Annotated[Any, Vector], other: Annotated[Any, Vector], *, on: str,
                other_on: str | None = None) -> Annotated[LayerURI, PASSES]:
    """Attach every field of the `other` layer to the features of `layer` whose key `on` equals the other's `other_on` (default: the same name).

    Features keep their own geometry and fields; a feature with no match is left out, and a join that matches none refuses. Two
    features of `other` sharing a key refuse, as does a field both layers carry. Use to put a table of values (discharge, stage,
    attributes read by id) onto the features that locate them (reaches, stations, parcels).
    """
    import json

    import shapely
    from shapely.geometry import shape

    from trid3nt.inputs.geometry import GeometryReadError, read_geometry_doc
    from trid3nt.routines._hydrology_common import _write_geojson

    if not on:
        raise OpsError("JOIN_BY_KEY_ARGUMENT", "State on, the field of the layer the other layer is joined by.")
    other_on = other_on or on
    try:
        features, table = read_geometry_doc(layer).get("features") or [], read_geometry_doc(other).get("features") or []
    except (GeometryReadError, OSError, ValueError) as exc:
        raise OpsError("JOIN_BY_KEY_INPUT", f"a layer to join could not be read ({exc}).") from exc
    held: dict[str, dict[str, Any]] = {}
    for row in table:
        key = _key((row.get("properties") or {}).get(other_on))
        if key is None:
            continue
        if key in held:
            raise OpsError("JOIN_BY_KEY_DUPLICATE", f"two features of the other layer carry {other_on} = {key}: a key names one row.")
        held[key] = row.get("properties") or {}
    joined = []
    for feature in features:
        properties = feature.get("properties") or {}
        found = held.get(_key(properties.get(on)))
        if found is None:
            continue
        clash = sorted((set(properties) & set(found)) - {other_on, on})
        if clash:
            raise OpsError("JOIN_BY_KEY_FIELD_CLASH", f"both layers carry {', '.join(clash)}: rename one before the join.")
        joined.append({**feature, "properties": {**properties, **{k: v for k, v in found.items() if k not in properties}}})
    if not joined:
        raise OpsError("JOIN_BY_KEY_EMPTY", f"no feature's {on!r} matches a {other_on!r} of the other layer ({len(features)} features, "
                                            f"{len(held)} keys).")
    shapes = [shape(f["geometry"]) for f in joined if f.get("geometry")]
    bounds = tuple(float(v) for v in shapely.union_all(shapes).bounds) if shapes else None
    get = layer.get if isinstance(layer, Mapping) else lambda name, default=None: getattr(layer, name, default)
    seed = layer_seed()
    uri = _write_geojson({"type": "FeatureCollection", "features": joined}, "join_by_key", seed, None)
    return LayerURI.published(
        "join-by-key", seed=seed, name=f"{get('name') or 'layer'} joined on {on}", layer_type="vector", uri=uri, role="primary",
        bbox=bounds, style=get("style"), metadata_uri=get("metadata_uri"))
