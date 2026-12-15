"""Remove area from a layer: the water a domain is, less what is cut out of it."""

from __future__ import annotations

from typing import Annotated, Any

from trid3nt_contracts.tool_registry import AtomicToolMetadata

from trid3nt.entries import register_entry
from trid3nt.routines import OpsError
from trid3nt.assist.ports import PASSES, Vector

_METADATA = AtomicToolMetadata(name="cut", ttl_class="live-no-cache")


@register_entry("routine", _METADATA)
def cut(layer: Annotated[Any, Vector], area: Annotated[Any, Vector]) -> Annotated[Any, PASSES]:
    """Cut the polygons of `area` out of `layer`, so the water they cover is no longer part of it.

    Gives the layer unchanged with each area stated as a cut; a domain made from it is the water less every cut, and each part
    removed is recorded on the domain for the readers that follow (a mesh, a reflecting wall). Chain it for several areas. An
    area that is a line refuses: buffer it to a width first. Use for a breakwater, a pier, an island or a reserve that stands
    in the water of a domain.
    """
    import geopandas as gpd

    from trid3nt.inputs.geometry import GeometryReadError, flatten_geometries, read_geometry_doc

    try:
        areas = [g for g in flatten_geometries(read_geometry_doc(area)) if g.get("type") in ("Polygon", "MultiPolygon")]
        frame = layer if isinstance(layer, gpd.GeoDataFrame) else gpd.GeoDataFrame.from_features(
            read_geometry_doc(layer).get("features") or [], crs=4326)
    except (GeometryReadError, OSError, ValueError) as exc:
        raise OpsError("CUT_INPUT", f"a layer to cut could not be read ({exc}).") from exc
    if not areas:
        raise OpsError("CUT_AREA", "the area to cut holds no polygon; a line bounds no area, so buffer it to a width first.")
    result = frame.copy()
    result.attrs = {**frame.attrs, "cut": [*frame.attrs.get("cut", ()), *areas]}
    return result
