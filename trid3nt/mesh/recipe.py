"""THE RECIPE - the one object a mesh is defined by.

Not a spec plus a history of edits: the current PROGRAM that produces the mesh,
as three mesher-agnostic params - extent, resolution_m, kind - the backend
constructor's own ``build`` kwargs, and one ordered ops list. Engine vocabulary
is never a param here; a bed and a role are OPS."""

from __future__ import annotations

import inspect
import math
from dataclasses import dataclass, field, replace
from types import MappingProxyType
from typing import Any, Iterable, Mapping

from trid3nt.inputs.input import Input
from trid3nt.mesh.meshers import (
    MeshOp,
    MeshToolError,
    bind_build,
    bind_ops,
    get_mesher,
    mesh_op,
    resolve_op,
)

__all__ = [
    "MeshOp",
    "MeshRecipe",
    "MeshChain",
    "GRADE",
    "INPUTS",
    "MAX_EDGE",
    "RESOLUTION",
    "build_recipe",
    "input_names",
    "jsonable",
    "mesh_op",
    "recipe_from_plan_value",
    "recipe_plan_value",
    "takes_name",
]

#: The edge a mesh ask is built at, as the run input an ask names it by; a
#: template restates it only to say what the edge has to resolve for its question.
#: Stated-only: the user's granularity, and absent the mesh takes the finest
#: edge MESH_MAX_NODES and the engine's SOLVE_BUDGET_S allow, never finer than the data it stands on - the bed raster's own cell.
class _PositiveEdge(Input):
    """A finite positive edge in metres."""

    # The sizing lattice and node estimate divide by the edge; zero is invalid.
    minimum = 0.0

    def validate(self, value: Any, *, name: str) -> float:
        from trid3nt.errors import GateRefusedError

        try:
            number = float(value) if not isinstance(value, bool) else float("nan")
        except (TypeError, ValueError):
            number = float("nan")
        if not math.isfinite(number) or number <= self.minimum:
            raise GateRefusedError(f"{name} is outside its valid range.",
                                   hint=f"State a finite value greater than {self.minimum:g} m.")
        return number

    def accept(self, value: Any) -> Any:
        return self.validate(value, name=self.name)

    @property
    def doc_line(self) -> str:
        return super().doc_line + f"; range greater than {self.minimum:g} m"


RESOLUTION = _PositiveEdge(
    name="mesh_resolution_m", type=float, units="m",
    desc="Target element edge or cell length the mesh is built at. The "
         "granularity is the USER's; a stated edge whose mesh would pass the "
         "MESH_MAX_NODES setting, or whose solve would pass SOLVE_BUDGET_S "
         "where that is set, refuses. Absent, the mesh takes the finest edge "
         "both allow, never "
         "finer than the finest data it stands on, and the notes state the "
         "edge and why").stated()

H0 = _PositiveEdge(
    name="h0", type=float, units="m",
    desc="Spacing in metres used to sample the shoreline and signed distance for om2d.").stated()
MIN_EDGE = _PositiveEdge(
    name="min_edge_length", type=float, units="m",
    desc="Minimum edge length in metres required by the selected sizing operation.").stated()

#: How fast the edge may grow and how coarse it may get, as the run inputs a
#: sizing op names them by. Neither has a default: the number is the asking
#: template's opinion, and an ask that names one unstated is asked for it.
GRADE = Input(
    name="mesh_grade", bounds=(0.05, 0.5),
    desc="Mesh gradation: how fast the edge may grow from one element to the "
         "next, from the finest band out to the coarsest")
MAX_EDGE = Input(
    name="mesh_max_edge_m", bounds=(20.0, 5000.0), units="m",
    desc="Coarsest triangle edge, reached far from what the mesh refines toward")

#: Every run input a mesh ask may name; one is seated where an ask names it.
INPUTS = (RESOLUTION, H0, MIN_EDGE, GRADE, MAX_EDGE)


def jsonable(value: Any) -> Any:
    """A recipe value as JSON, or a refusal naming what cannot be recorded."""
    if value is None or isinstance(value, (str, bool, int, float)):
        return value
    if isinstance(value, MeshOp):
        return {"op": value.fn, **{k: jsonable(v) for k, v in value.kwargs.items()}}
    from trid3nt.inputs.bed import Bed

    if isinstance(value, Bed):
        # A BED records as what it IS - the address of the surface it was read
        # from, or the depth it states. The slot's own wrapper says which shape
        # the value arrived in, which a replay re-reads for itself.
        return jsonable(value.source if value.source is not None else value.depth_m)
    from trid3nt.inputs.boundary import BoundaryRun

    if isinstance(value, BoundaryRun):
        # A RUN records as the feature it is written down as, which is the shape
        # the ingestion reads back, so a replay rebuilds the same stretch of edge.
        return value.feature
    collection = getattr(value, "as_feature_collection", None)
    if callable(collection):
        # A typed SLOT value records as the geometry it is: the recipe has to
        # replay from what was meshed, and a drawn domain has no address.
        return jsonable(collection())
    if getattr(value, "uri", None):
        # A declared data row arrives as the layer its producer returned, and the
        # meshers read it through the same unwrap: the recipe records the ADDRESS
        # they read, which is what a replay can re-read.
        from trid3nt.inputs.geometry import source_uri

        return jsonable(source_uri(value))
    if isinstance(value, Mapping):
        return {str(k): jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [jsonable(v) for v in value]
    item = getattr(value, "item", None)
    if callable(item):
        return jsonable(item())
    raise MeshToolError(
        "MESH_RECIPE_UNSERIALIZABLE",
        f"a {type(value).__name__} cannot be recorded in a mesh recipe "
        f"({value!r}); declare the ask as numbers, strings, sequences or "
        "mappings.")


@dataclass(frozen=True)
class MeshRecipe:
    """The current program that produces one mesh: its params, build and ops.

    Frozen: every editing method returns a NEW recipe."""

    mesher: str
    kind: str
    extent: Any = None
    resolution_m: float | None = None
    #: The backend CONSTRUCTOR's own keyword arguments, stated verbatim - what
    #: Triangle takes as maximum_area/angle, Gridgen as delr/delc/xoff. Empty
    #: for a constructor that takes none; recorded only when non-empty.
    build: Mapping[str, Any] = field(default_factory=dict)
    ops: tuple[MeshOp, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "ops", tuple(self.ops))
        object.__setattr__(self, "build", MappingProxyType(dict(self.build or {})))
        bind_ops(get_mesher(self.mesher), self.ops)
        bind_build(get_mesher(self.mesher), self.build)

    def __reduce__(self) -> tuple:
        return MeshRecipe, (self.mesher, self.kind, self.extent, self.resolution_m, dict(self.build), self.ops)

    def numbered(self) -> list[str]:
        """The ops as the numbered lines a probe readout and a journal quote."""
        return [f"{i}: {op!r}" for i, op in enumerate(self.ops)]

    def to_json(self) -> dict[str, Any]:
        doc = {
            "mesher": self.mesher,
            "kind": self.kind,
            "extent": jsonable(self.extent),
            "resolution_m": jsonable(self.resolution_m),
            "ops": [jsonable(op) for op in self.ops],
        }
        # Recorded only when declared: a recipe without a build is byte-identical
        # to one written before the field existed, so its content key stands.
        if self.build:
            doc["build"] = jsonable(self.build)
        return doc

    @classmethod
    def from_json(cls, doc: Mapping[str, Any]) -> "MeshRecipe":
        ops = tuple(
            MeshOp(fn=str(entry["op"]),
                   kwargs={k: v for k, v in dict(entry).items() if k != "op"})
            for entry in (doc.get("ops") or ()))
        return cls(mesher=str(doc["mesher"]), kind=str(doc["kind"]),
                   extent=doc.get("extent"),
                   resolution_m=doc.get("resolution_m"),
                   build=doc.get("build") or {}, ops=ops)


@dataclass(frozen=True)
class MeshChain:
    """A named mesh template and its current ordered recipe."""

    name: str | None
    recipe: MeshRecipe
    rank: int = 0
    count: int = 0
    summary: str = ""
    op_choices: tuple[tuple[str, int, int, str], ...] = ()

    def find(self, query: str) -> "MeshFind":
        from trid3nt.errors import DeclarationError
        from trid3nt.assist.search import search

        if not isinstance(query, str) or not query.strip():
            raise DeclarationError("State an operation query.", error_code="CASE_CHOICE_QUERY")
        return MeshFind(self, search("algorithms", query, context={"on": self}, limit=100))

    def pipe(self, op: str | int, **kwargs: Any) -> "MeshChain":
        """Update an existing operation or insert a new one in its phase."""
        if type(op) is int:
            from trid3nt.errors import DeclarationError
            from trid3nt.workspace.case import _BOUND

            bound = _BOUND.get()
            searches = [] if bound is None else list(bound[0].searches.values())
            found = next((rows for rows in reversed(searches)
                          if rows.kind == "algorithms" and rows and rows[0].get("mesh_operation")), None)
            if found is None:
                raise DeclarationError("Search mesh operations before choosing a rank.", error_code="CASE_CHOICE_RANK")
            scope = found.context.get("on")
            if isinstance(scope, MeshChain) and scope.recipe.mesher != self.recipe.mesher:
                raise DeclarationError("The operation search belongs to a different mesher.",
                                       error_code="CASE_CHOICE_RANK")
            return MeshFind(self, found).pipe(op, **kwargs)
        mesher = get_mesher(self.recipe.mesher)
        space, _ = resolve_op(mesher, op)
        ops = list(self.recipe.ops)
        matches = [i for i, held in enumerate(ops) if held.fn == op]
        if len(matches) > 1 and "name" in kwargs:
            matches = [i for i in matches if ops[i].kwargs.get("name") == kwargs["name"]]
        if matches:
            i = matches[0]
            ops[i] = MeshOp(op, {**ops[i].kwargs, **kwargs})
        else:
            phases = ("sizing", "lattice", "generation", "clean", "attach")
            target = phases.index(space.phase)
            i = next((j for j, held in enumerate(ops)
                      if phases.index(resolve_op(mesher, held.fn)[0].phase) > target), len(ops))
            ops.insert(i, MeshOp(op, kwargs))
        return replace(self, recipe=replace(self.recipe, ops=tuple(ops)))


@dataclass(frozen=True)
class MeshFind:
    """An operation search scoped to one mesh chain."""

    parent: MeshChain
    rows: Any

    def pipe(self, choice: int | str, **kwargs: Any) -> MeshChain:
        from trid3nt.errors import DeclarationError

        row = (self.rows[choice - 1] if type(choice) is int and 1 <= choice <= len(self.rows)
               else next((item for item in self.rows if item["name"] == choice), None))
        if row is None:
            raise DeclarationError("Choose an operation from this search.", error_code="CASE_CHOICE_RANK")
        result = self.parent.pipe(row["name"], **kwargs)
        choices = tuple(item for item in result.op_choices if item[0] != row["name"])
        return replace(result, op_choices=(*choices, (row["name"], row["k"], len(self.rows), row["what"])))

    def pick(self, choice: int | str) -> MeshChain:
        return self.pipe(choice)


def build_recipe(*, mesher: str, kind: Any = None, extent: Any = None,
                 resolution_m: Any = None, build: Mapping[str, Any] | None = None,
                 ops: Iterable[MeshOp] | None = None) -> MeshRecipe:
    """The declared ask as a validated recipe. Builds NOTHING.

    Omitting ``ops`` takes the mesher's VISIBLE defaults; declaring replaces them.
    ``build`` is the backend constructor's own kwargs, checked against the
    mesher's declared roster; its values must be recordable."""
    registered = get_mesher(mesher)
    declared = registered.default_ops if ops is None else tuple(ops)
    bad = [op for op in declared if not isinstance(op, MeshOp)]
    if bad:
        raise MeshToolError(
            "MESH_OPS_MALFORMED",
            f"a recipe's ops are mesh_op(...) entries; got a "
            f"{type(bad[0]).__name__} ({bad[0]!r}).")
    declared_build = dict(build or {})
    for value in declared_build.values():
        jsonable(value)
    return MeshRecipe(
        mesher=registered.name, kind=registered.kind_or_default(kind),
        extent=extent,
        # A string is the NAME of the run input the resolution is read off.
        resolution_m=(resolution_m if resolution_m is None
                      or isinstance(resolution_m, str) else float(resolution_m)),
        build=declared_build, ops=declared)


def takes_name(recipe: MeshRecipe, op: MeshOp, key: str) -> bool:
    """Does the string ``op`` states under ``key`` NAME a run input? It does
    unless the op's own signature takes a word there: the signature is the
    schema, and an op this process cannot import takes no word."""
    if not isinstance(op.kwargs.get(key), str):
        return False
    _space, fn = resolve_op(get_mesher(recipe.mesher), op.fn)
    if fn is None:
        return True
    param = inspect.signature(fn).parameters.get(key)
    annotation = "" if param is None else param.annotation
    spelled = annotation if isinstance(annotation, str) \
        else getattr(annotation, "__name__", "")
    return {part.strip() for part in spelled.split("|")} - {"None"} != {"str"}


def input_names(recipe: MeshRecipe) -> list[str]:
    """Every run input a recipe names: its extent, a resolution stated as a
    name, and each op argument that takes one."""
    build_names = (recipe.build.get("h0"),) if recipe.mesher == "om2d" else ()
    resolution = None if recipe.mesher == "om2d" else recipe.resolution_m
    named = [value for value in (recipe.extent, resolution, *build_names)
             if isinstance(value, str)]
    return named + [op.kwargs[key] for op in recipe.ops for key in op.kwargs
                    if takes_name(recipe, op, key)]


def recipe_plan_value(recipe: MeshRecipe) -> dict[str, Any]:
    """A recipe as the plain mapping a plan step carries in its kwargs.

    The whole ask travels; the step restates none of it."""
    if not isinstance(recipe, MeshRecipe):
        raise MeshToolError(
            "MESH_RECIPE_EXPECTED",
            f"a mesh step carries the template's MESH recipe "
            f"(tool.build_mesh(...)), got {type(recipe).__name__}.")
    # A string where a value belongs is the NAME of the run input it is read
    # off; the run reads each into this mapping before the mesh is keyed.
    plan = {
        "mesher": recipe.mesher,
        "kind": recipe.kind,
        "extent": recipe.extent,
        "resolution_m": None if recipe.mesher == "om2d" else recipe.resolution_m,
        "ops": [{"op": op.fn, "kwargs": _thaw(op.kwargs)} for op in recipe.ops],
    }
    # Present only when declared: an undeclared build keys the same content as
    # one written before the field existed.
    if recipe.build:
        plan["build"] = _thaw(recipe.build)
    return plan


def _thaw(value: Any) -> Any:
    """A frozen recipe value as the plain containers a step's kwargs carry.

    A named input passes through untouched: reading it is the run's job."""
    if isinstance(value, Mapping):
        return {str(k): _thaw(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return type(value)(_thaw(v) for v in value)
    return value


def recipe_from_plan_value(value: Mapping[str, Any],
                           **overrides: Any) -> MeshRecipe:
    """Rebuild the recipe a step was handed, with named params replaced.

    ``overrides`` are the params a step RESOLVES; the rest returns as written."""
    ops = tuple(MeshOp(fn=str(entry["op"]), kwargs=dict(entry.get("kwargs") or {}))
                for entry in (value.get("ops") or ()))
    fields = {"mesher": str(value["mesher"]), "kind": value.get("kind"),
              "extent": value.get("extent"),
              "resolution_m": value.get("resolution_m"),
              "build": value.get("build") or None, "ops": ops}
    fields.update(overrides)
    return build_recipe(**fields)
