"""The walked boundary of a harbour: which stretch of the outline is open water.

The walk over the mesh's connectivity, with the structure's segments and the basin's deepest
column measured off it, so the incident wave prescribes only where the sea reaches.
"""

from __future__ import annotations

import asyncio
import math
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from trid3nt.inputs.run_notes import journal_note
from ..errors import TelemacError
from .accepted_mesh import (
    HARBOUR_GEOMETRY,
    boundary_uri,
    geometry_uri,
    mesh_facts,
    mesh_nodes,
    refuse_a_sealed_domain,
    slug_of,
    topology_of,
)

__all__ = ["settle_harbour", "transect"]

def _harbour_mesh_missing(message: str) -> Exception:
    return TelemacError(message, error_code="ARTEMIS_MESH_NOT_ACCEPTED")


def _boundary_file(files: Mapping[str, Any], *,
                   missing: Callable[[str], Exception]) -> tuple[str, list[int]]:
    """The pair's ``.cli`` text and boundary nodes in rank order; the file from this IPOBO is the one record of the walk."""
    from trid3nt.sources.cache import read_object_bytes_s3

    uri = boundary_uri(files, missing=missing)
    text = (read_object_bytes_s3(uri).decode("utf-8") if uri.startswith("s3://")
            else Path(uri).read_text(encoding="utf-8"))
    rows: list[tuple[int, int]] = []
    for line in text.splitlines():
        parts = line.split()
        if len(parts) >= 3:
            rows.append((int(parts[-1]), int(parts[-2])))
    if not rows:
        raise missing(f"the accepted mesh's boundary file {uri} holds no rows.")
    rows.sort()
    return text, [node - 1 for _rank, node in rows]


def _nodes_near(segments: Any, points_utm: Any, candidates: Sequence[int],
                tolerance_m: float) -> list[int]:
    import numpy as np

    segs = np.asarray(segments, dtype=float).reshape(-1, 4)
    picked = np.asarray(candidates, dtype=np.int64)
    if segs.shape[0] == 0 or picked.size == 0:
        return []
    px = points_utm[picked, 0][:, None]
    py = points_utm[picked, 1][:, None]
    x0, y0, x1, y1 = segs[:, 0], segs[:, 1], segs[:, 2], segs[:, 3]
    dx, dy = x1 - x0, y1 - y0
    length2 = np.maximum(dx * dx + dy * dy, 1e-12)
    t = np.clip(((px - x0) * dx + (py - y0) * dy) / length2, 0.0, 1.0)
    distance = np.hypot(px - (x0 + t * dx), py - (y0 + t * dy)).min(axis=1)
    return [int(n) for n in picked[distance <= float(tolerance_m)]]


def _settled_walk(walk: Sequence[int], structure: set[int], liquid: set[int]
                  ) -> tuple[list[int], list[int]]:
    """The two roles as runs of the boundary walk; the structure wins where they overlap."""
    order = [int(n) for n in walk]
    kind = ["structure" if n in structure else
            ("liquid" if n in liquid else "shore") for n in order]
    # A lone node between two of another kind is not a face (front2.f refuses a solid point between two liquid points and the reverse), so it takes its neighbours' role; iterated until stable.
    for _pass in range(len(order)):
        moved = False
        for i in range(1, len(kind) - 1):
            if kind[i - 1] == kind[i + 1] != kind[i]:
                kind[i] = kind[i - 1]
                moved = True
        if not moved:
            break
    return ([n for n, k in zip(order, kind) if k == "structure"],
            [n for n, k in zip(order, kind) if k == "liquid"])


def _segments_utm(polylines: Sequence[Any], utm_epsg: int) -> list[list[float]]:
    from pyproj import Transformer

    forward = Transformer.from_crs(4326, int(utm_epsg), always_xy=True)
    out: list[list[float]] = []
    for line in polylines:
        points = [forward.transform(float(lon), float(lat)) for lon, lat in line]
        out += [[points[i][0], points[i][1], points[i + 1][0], points[i + 1][1]]
                for i in range(len(points) - 1)]
    return out


def _cut_rings(drawn: Any) -> list:
    """The rings of the cut polygons, as coordinate lists."""
    from trid3nt.inputs.geometry import flatten_geometries

    rings = []
    for geometry in flatten_geometries(drawn.features):
        kind, coords = geometry.get("type"), geometry.get("coordinates")
        if kind == "Polygon":
            rings.extend(coords)
        elif kind == "MultiPolygon":
            rings.extend(ring for polygon in coords for ring in polygon)
    return [ring for ring in rings if len(ring) >= 2]


def _refuse_unpaired_reflection(cuts: Any, reflection_coef: Any) -> None:
    if cuts is not None and reflection_coef is None:
        raise TelemacError(
            "the domain has cuts and their reflection coefficient is not stated: "
            "state reflection_coef, the fraction of the incident energy their "
            "faces reflect - it is never defaulted.",
            error_code="ARTEMIS_REFLECTION_UNSTATED")
    if cuts is None and reflection_coef is not None:
        raise TelemacError(
            f"reflection_coef={reflection_coef!r} is stated with no cut in the domain: "
            "with nothing cut the field is free and nothing reflects. Cut the "
            "structure out of the domain, or drop the coefficient.",
            error_code="ARTEMIS_REFLECTION_UNPAIRED")


async def settle_harbour(
    *,
    mesh: dict[str, Any],
    files: dict[str, Any],
    cuts: Any = None,
    wave_period_s: float,
    wave_height_m: float,
    wave_direction_deg: float,
    reflection_coef: float | None = None,
    result_basename: str,
    deck: str,
    open_depth_threshold_m: float,
) -> dict[str, Any]:
    """What the accepted harbour mesh measures -> what the harbour sheet reads.

    A mesh naming no liquid boundary refuses; with nothing cut out of the domain the field is free.
    """
    from trid3nt.inputs.shape import shape

    _refuse_unpaired_reflection(cuts, reflection_coef)

    facts = mesh_facts(mesh, missing=_harbour_mesh_missing)
    utm_epsg = int(facts["utm_epsg"])
    topology = topology_of(files, missing=_harbour_mesh_missing)
    refuse_a_sealed_domain(topology, deck=deck,
                           open_depth_threshold_m=open_depth_threshold_m)
    open_nodes = [int(n) for n in topology["roles"]["open"]]
    cli_text, boundary_nodes = _boundary_file(files,
                                              missing=_harbour_mesh_missing)
    points_utm, node_bed = await asyncio.to_thread(
        mesh_nodes, mesh, missing=_harbour_mesh_missing)

    drawn = await asyncio.to_thread(
        shape, cuts, label="cut", code="ARTEMIS_STRUCTURE_INVALID")
    rings = _cut_rings(drawn) if drawn is not None else []
    if drawn is not None and not rings:
        raise TelemacError("The cuts carry no polygon boundary.",
                           error_code="ARTEMIS_STRUCTURE_INVALID")
    ring_segments = await asyncio.to_thread(
        _segments_utm, rings, utm_epsg) if rings else []
    # Relaxation places nodes on a locked outline only to within the mesh's own edge (e.g. one
    # population at 9-11 m off a 20 m structure), so the cut's outline is measured with that band.
    # A cut face wins a contested node: an incident-wave barrier would radiate the sheltering away from the lee.
    on_structure = set(_nodes_near(ring_segments, points_utm, boundary_nodes, float(facts["mesh_size_m"])))
    structure_nodes, open_nodes = _settled_walk(
        boundary_nodes, on_structure, set(open_nodes) - on_structure)

    import numpy as np

    journal_note(
        f"harbour boundary: {len(boundary_nodes)} boundary nodes, "
        f"{len(open_nodes)} of them the designated liquid edge the "
        f"{wave_height_m:g} m incident wave enters through, "
        + (f"{len(structure_nodes)} standing on the cut outline "
           f"and reflecting {reflection_coef:g} of it"
           if cuts is not None else "nothing cut from the domain, so the field "
           "is free")
        + f"; every other face is the absorbing shore. {topology['states']}.")
    return {
        **facts,
        "name": slug_of(facts["mesh_name"]),
        "keywords": {"TITLE": f"ARTEMIS {facts['mesh_name']}"},
        "cli_text": cli_text,
        "open_nodes": open_nodes,
        "structure_nodes": structure_nodes,
        "structure_segments": [[float(v) for v in seg] for seg in ring_segments],
        "boundary_nodes": len(boundary_nodes),
        "open_boundary_nodes": len(open_nodes),
        "structure_boundary_nodes": len(structure_nodes),
        "boundary_states": topology["states"],
        "wave_period_s": float(wave_period_s),
        "wave_height_m": float(wave_height_m),
        "wave_direction_deg": float(wave_direction_deg),
        "reflection_coef": (None if reflection_coef is None
                            else float(reflection_coef)),
        "max_depth_m": round(float(-np.nanmin(node_bed)), 2),
        "mesh_inputs": [
            {"gs_uri": geometry_uri(files, missing=_harbour_mesh_missing),
             "dest": HARBOUR_GEOMETRY}],
        "server_facts": {
            "utm_epsg": utm_epsg,
            "bbox": [round(float(v), 6) for v in facts["lonlat_bounds"]],
            "npoin": facts["mesh_node_count"],
            "nelem": facts["mesh_element_count"],
            "mesh_size_m": facts["mesh_size_m"],
            "name": facts["mesh_name"],
            "result_slf": result_basename,
            "bed_source": facts["bed_source"]},
    }


#: The two ways a direction is stated: a compass bearing clockwise from north, or
#: a trigonometric angle counter-clockwise from east, which is the convention a
#: wave propagation direction is written in.
_CONVENTIONS = ("compass", "trig")


def transect(value: Any, *, bearing_deg: Any, length_m: Any,
             convention: str = "trig", label: str = "transect",
             code: str = "ARTEMIS_STRUCTURE_INVALID") -> dict[str, Any]:
    """THE LINE a reading across the cut areas is taken along: through their
    centroid, along a stated direction, half its length each way.

    Laid in the cuts' own UTM zone, so the length is metres on the ground."""
    from pyproj import Transformer
    from shapely.geometry import shape as _shape
    from shapely.ops import unary_union

    from trid3nt.inputs.geometry import flatten_geometries, utm_epsg_for
    from trid3nt.inputs.shape import shape

    drawn = shape(value, label=label, code=code)
    geometries = [] if drawn is None else [
        _shape(g) for g in flatten_geometries(drawn.features)]
    geometries = [g for g in geometries if g is not None and not g.is_empty]
    if not geometries:
        raise TelemacError(
            f"the cuts {value!r} carry no geometry, so there is nothing to centre a transect on.",
            error_code=code)
    if convention not in _CONVENTIONS:
        raise TelemacError(
            f"convention must be one of {list(_CONVENTIONS)}; got {convention!r}.", error_code=code)
    try:
        length = float(length_m)
    except (TypeError, ValueError):
        length = 0.0
    if length <= 0.0:
        raise TelemacError(
            f"the transect is a length on the ground; got length_m={length_m!r}.", error_code=code)
    angle = math.radians(float(bearing_deg))
    east, north = ((math.sin(angle), math.cos(angle)) if convention == "compass"
                   else (math.cos(angle), math.sin(angle)))
    centre = unary_union(geometries).centroid
    epsg = utm_epsg_for(float(centre.x), float(centre.y))
    forward = Transformer.from_crs(4326, epsg, always_xy=True)
    back = Transformer.from_crs(epsg, 4326, always_xy=True)
    cx, cy = forward.transform(float(centre.x), float(centre.y))
    half = length / 2.0
    ends = [back.transform(cx - half * east, cy - half * north),
            back.transform(cx + half * east, cy + half * north)]
    return {"type": "LineString",
            "coordinates": [[float(x), float(y)] for x, y in ends]}
