"""The ONE typed conversion a data-valued op kwarg passes through.

An op takes the data CLASS it is defined over; a recipe names that data as
whatever address the chain produced."""

from __future__ import annotations

import json
import math
import tempfile
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from typing import Any, Callable, Iterable, Iterator, Mapping

from trid3nt.inputs.geometry import METRES_PER_DEGREE
from trid3nt.mesh.meshers import MeshToolError

__all__ = ["MeshTooLarge", "SolveEstimate", "check_size", "op_geometry", "op_input",
           "op_raster", "raster_cell_m", "raster_scope",
           "solve_estimated_by"]

#: The engine's estimate of the wall seconds its solve takes on a mesh of ``nodes`` at ``edge_m``; the mesh knows no engine, so the caller hands it in.
SolveEstimate = Callable[[int, float], float]
_SOLVE: ContextVar[SolveEstimate | None] = ContextVar("mesh_solve_estimate", default=None)


@contextmanager
def solve_estimated_by(estimate: SolveEstimate | None) -> Iterator[None]:
    token = _SOLVE.set(estimate)
    try:
        yield
    finally:
        _SOLVE.reset(token)


class MeshTooLarge(MeshToolError):
    """The refusal a stated size over a limit raises: the stated edge, its estimates, the limits and the finest edge that fits both.

    MESH_TOO_LARGE where the node estimate passes MESH_MAX_NODES; SOLVE_OVER_BUDGET where the engine's solve estimate passes SOLVE_BUDGET_S."""

    def __init__(self, message: str, *, edge_m: float, estimate: int, limit: int,
                 fit_edge_m: float, solve_s: float | None = None,
                 budget_s: float | None = None) -> None:
        super().__init__("MESH_TOO_LARGE" if solve_s is None else "SOLVE_OVER_BUDGET", message)
        self.edge_m, self.estimate = edge_m, estimate
        self.limit, self.fit_edge_m = limit, fit_edge_m
        self.solve_s, self.budget_s = solve_s, budget_s

    def __reduce__(self) -> tuple[Any, ...]:
        return (_rebuild_too_large, (str(self), self.edge_m, self.estimate,
                                     self.limit, self.fit_edge_m, self.solve_s,
                                     self.budget_s))


def _rebuild_too_large(message: str, edge_m: float, estimate: int, limit: int,
                       fit_edge_m: float, solve_s: float | None,
                       budget_s: float | None) -> MeshTooLarge:
    return MeshTooLarge(message, edge_m=edge_m, estimate=estimate, limit=limit,
                        fit_edge_m=fit_edge_m, solve_s=solve_s, budget_s=budget_s)


def check_size(edge_m: float, bbox: tuple[float, float, float, float],
               area_m2: float | None = None, *, name: str, stated: str | None = None) -> float:
    """Refuse a stated size whose mesh would pass MESH_MAX_NODES or the engine's SOLVE_BUDGET_S -> ``edge_m``.

    ``edge_m`` is the element edge the stated parameter ``name`` amounts to over the domain, and ``stated`` says it as the
    person stated it. The node estimate takes every element at that edge, so grading can only lower the count; for om2d it
    is made before the sizing field exists, so it is not a guaranteed upper bound. The SOLVE_BUDGET_S limit applies where
    the engine hands in a solve estimate (0, the default, is off); MESH_MAX_NODES 0 is off too. The refusal comes before
    anything is built."""
    from trid3nt.errors import GateRefusedError
    from trid3nt.settings import setting

    if not math.isfinite(edge_m) or edge_m <= 0.0:
        raise GateRefusedError(f"{name} is outside its valid range.",
                               hint=f"State a finite value greater than 0 for {name}.")
    area = _domain_area_m2(bbox, area_m2)
    limit = int(setting("MESH_MAX_NODES"))
    solve = _SOLVE.get()
    budget = float(setting("SOLVE_BUDGET_S")) if solve is not None else 0.0
    if budget <= 0.0:
        solve = budget = None
    fit_nodes = _edge_for_nodes(limit, area) if limit > 0 else 0.0
    fit_solve = _edge_for_solve(solve, budget, area) if solve is not None else 0.0
    fit = max(fit_nodes, fit_solve)
    said = stated or f"a {edge_m:g} m {name}"
    estimate = _estimated_nodes(edge_m, area)
    if limit > 0 and estimate > limit:
        raise MeshTooLarge(
            f"{said} over this domain ({area / 1e6:.4g} km2) is "
            f"an estimated {estimate:,} nodes, past the limit of {limit:,} "
            f"(setting MESH_MAX_NODES). State a coarser {name}, or "
            "raise MESH_MAX_NODES in Settings.",
            edge_m=edge_m, estimate=estimate, limit=limit, fit_edge_m=fit)
    seconds = solve(estimate, edge_m) if solve is not None else 0.0
    if budget is not None and seconds > budget:
        raise MeshTooLarge(
            f"{said} over this domain ({area / 1e6:.4g} km2) is an "
            f"estimated {estimate:,} nodes and a solve of about {seconds:,.0f} s, "
            f"past the budget of {budget:,.0f} s (setting SOLVE_BUDGET_S). State "
            f"a coarser {name}, or raise SOLVE_BUDGET_S in Settings.",
            edge_m=edge_m, estimate=estimate, limit=limit, fit_edge_m=fit,
            solve_s=seconds, budget_s=budget)
    return edge_m


def _domain_area_m2(bbox: tuple[float, float, float, float],
                    area_m2: float | None) -> float:
    """The domain's area; the box's own where no polygon area is given."""
    if area_m2 is not None:
        return area_m2
    lon0, lat0, lon1, lat1 = bbox
    return ((lon1 - lon0) * METRES_PER_DEGREE
            * math.cos(math.radians(0.5 * (lat0 + lat1)))
            * (lat1 - lat0) * METRES_PER_DEGREE)


#: One equilateral-triangle node's share of area is this factor times edge**2; every element is taken at the finest edge, so grading can only lower the count.
_NODE_AREA = math.sqrt(3.0) / 2.0


def _estimated_nodes(edge_m: float, area_m2: float) -> int:
    return int(area_m2 / (_NODE_AREA * edge_m ** 2))


def _edge_for_nodes(nodes: int, area_m2: float) -> float:
    """The finest edge whose estimate fits ``nodes``: the estimate inverted."""
    return math.sqrt(area_m2 / (_NODE_AREA * nodes))


def _edge_for_solve(solve: SolveEstimate, budget_s: float, area_m2: float) -> float:
    """The finest edge whose solve estimate fits ``budget_s``, by bisection: the estimate falls as the edge grows.

    A domain no edge fits - one element across it is still over - takes that coarsest edge."""
    fine, coarse = 1e-3, math.sqrt(area_m2)
    if solve(_estimated_nodes(coarse, area_m2), coarse) > budget_s:
        return coarse
    for _ in range(80):
        mid = math.sqrt(fine * coarse)
        if solve(_estimated_nodes(mid, area_m2), mid) > budget_s:
            fine = mid
        else:
            coarse = mid
    return coarse


def raster_cell_m(path: Path) -> float:
    """A raster's finer cell side, in metres."""
    import rasterio

    with rasterio.open(str(path)) as src:
        dx, dy = (abs(float(v)) for v in src.res)
        if src.crs is not None and src.crs.is_geographic:
            lat = math.radians(0.5 * (src.bounds.bottom + src.bounds.top))
            dx, dy = dx * METRES_PER_DEGREE * math.cos(lat), dy * METRES_PER_DEGREE
    return round(min(dx, dy), 3)


def op_input(value: Any) -> Any:
    """One op kwarg as the concrete thing the op is defined over."""
    from trid3nt.inputs.geometry import artifact_class

    if isinstance(value, Mapping) and "type" in value:
        return dict(value)
    # Two conversions, chosen by the artifact's CLASS and never guessed: raster -> readable raster, vector -> geometry document.
    # A value whose class is not knowable passes through and the op refuses it in its own words.
    kind = artifact_class(value)
    if kind == "raster":
        return op_raster(value)
    if kind == "vector":
        return op_geometry(value)
    return value


def op_raster(source: Any) -> Path:
    """A raster source -> a LOCAL readable path, whatever it arrived as."""
    from trid3nt.sources.cache import read_object_bytes_s3
    from trid3nt.inputs.geometry import source_uri

    uri = str(source_uri(source) or "").strip()
    if not uri:
        raise MeshToolError(
            "MESH_OP_INPUT_UNREADABLE",
            f"the raster {source!r} names no readable address.")
    if uri.startswith("s3://"):
        from trid3nt_contracts import new_ulid

        local = _rasters_dir() / f"raster-{new_ulid()}{Path(uri).suffix or '.tif'}"
        local.write_bytes(read_object_bytes_s3(uri))
        return local
    path = Path(uri)
    if not path.exists():
        raise MeshToolError(
            "MESH_OP_INPUT_UNREADABLE",
            f"the raster {uri!r} is neither an object-store uri nor a file on "
            "disk.")
    return path


def op_geometry(source: Any) -> dict[str, Any]:
    """A geometry source -> GeoJSON, whatever vector format it arrived in.

    A source is a typed SLOT value, inline GeoJSON, an object-store uri, a path,
    or a layer handle."""
    from trid3nt.sources.cache import read_object_bytes_s3
    from trid3nt.inputs.geometry import source_uri

    # A slot's typed value carries its own collection: reading it back off an
    # address would re-open what is already in hand, and a drawn domain has no
    # address at all.
    collection = getattr(source, "as_feature_collection", None)
    if callable(collection):
        return collection()
    resolved = source_uri(source)
    if isinstance(resolved, Mapping):
        return dict(resolved)
    text = str(resolved).strip()
    if text.startswith("{"):
        return json.loads(text)
    if text.startswith("s3://"):
        from trid3nt_contracts import new_ulid

        raw = read_object_bytes_s3(text)
        suffix = Path(text).suffix.lower()
        if suffix in (".geojson", ".json"):
            return json.loads(raw.decode("utf-8"))
        with tempfile.TemporaryDirectory(prefix="mesh-geometry-") as scratch:
            local = Path(scratch) / f"geom-{new_ulid()}{suffix}"
            local.write_bytes(raw)
            return _read_vector(local)
    path = Path(text)
    if not path.exists():
        raise MeshToolError(
            "MESH_OP_INPUT_UNREADABLE",
            f"the geometry {source!r} could not be read: it is neither inline "
            "GeoJSON, an object-store uri, nor a file on disk.")
    return _read_vector(path)


def _read_vector(path: Path) -> dict[str, Any]:
    if path.suffix.lower() in (".geojson", ".json"):
        return json.loads(path.read_text())
    from trid3nt.inputs.geometry import read_geometry_doc

    return read_geometry_doc(str(path))


_RASTER_DIR: ContextVar[Path | None] = ContextVar("mesh_raster_dir", default=None)


@contextmanager
def raster_scope() -> Iterator[Path]:
    """The directory one mesh build downloads its op rasters into; it is removed when the build returns."""
    with tempfile.TemporaryDirectory(prefix="mesh-rasters-") as scratch:
        token = _RASTER_DIR.set(Path(scratch))
        try:
            yield Path(scratch)
        finally:
            _RASTER_DIR.reset(token)


def _rasters_dir() -> Path:
    scope = _RASTER_DIR.get()
    if scope is None:
        raise MeshToolError(
            "MESH_OP_INPUT_UNREADABLE",
            "an object-store raster was read outside a mesh build, which owns the directory it lands in.")
    return scope
