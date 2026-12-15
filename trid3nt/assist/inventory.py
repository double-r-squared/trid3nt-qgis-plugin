"""The inventory: every function with an input or an output, as a node read from what its library already states.

A node is never written by hand and never wrapped. Our operations state their ports with ``typing.Annotated`` on
their own signatures; a source states its form and meaning in its record; a template's slots are its input ports; a
Python library function states its form in its type hints and a one-line data row states what the types cannot;
a QGIS algorithm is read from the Processing registry. The connections layer reads nodes and nothing else.
"""

from __future__ import annotations

import inspect
from dataclasses import dataclass, field, replace
from functools import lru_cache
from pathlib import Path
from types import MappingProxyType
from typing import Any, Callable, Literal, Mapping, get_type_hints

from .ports import Form, Geometry, Port, port_of

__all__ = ["Library", "Node", "inventory", "node", "python_node", "refresh", "source_port"]

Library = Literal["routine", "qgis", "python", "source", "template"]

_GEOMETRIES = {"point", "polyline", "polygon"}


@dataclass(frozen=True, eq=False)
class Node:
    """One function the system can run or fetch from.

    ``id`` is the inventory name a caller states: a routine or template name, a dotted source name, a Processing id
    (``native:slope``), a library function ``module:qualname``. ``inputs`` lists the primary input first, then the
    secondary ones by name; ``outputs`` lists what it gives. ``help`` is the library's own text, verbatim. ``facts``
    are what the node states about itself and nothing else: a source's coverage, resolution and recency, a provider's
    stated cost. ``passes`` is whether the first output keeps the meaning the first input states. A node a machine
    cannot run is ``available=False`` with ``why_not`` saying why; it stays in the inventory."""

    id: str
    library: Library
    inputs: tuple[Port, ...] = ()
    outputs: tuple[Port, ...] = ()
    help: str = ""
    facts: Mapping[str, Any] = field(default_factory=lambda: MappingProxyType({}))
    passes: bool = False
    available: bool = True
    why_not: str = ""

    @property
    def primary(self) -> Port | None:
        return self.inputs[0] if self.inputs else None

    @property
    def output(self) -> Port:
        return self.outputs[0] if self.outputs else Port()


def python_node(fn: Callable[..., Any], *, id: str | None = None, library: Library = "python",
                row: Mapping[str, Any] | None = None) -> Node:
    """The node a function states by its own signature and docstring.

    A parameter or return annotated with ports (``Annotated``) states them; a plain ``float``/``int`` parameter is no
    port (an option); ``row`` is the data row that states what the types cannot, for a function we do not edit:
    ``in`` (a port mapping for the first input), ``out`` (the port it gives) and ``passes``."""
    raw = inspect.unwrap(fn)
    signature = inspect.signature(raw)
    try:
        hints = get_type_hints(raw, include_extras=True)
    except (NameError, TypeError):
        hints = {}
    params = [item for item in signature.parameters.values()
              if item.kind not in (inspect.Parameter.VAR_KEYWORD, inspect.Parameter.VAR_POSITIONAL)]
    inputs: list[Port] = []
    for position, item in enumerate(params):
        stated = port_of(hints.get(item.name), item.name)
        if stated is not None:
            inputs.append(stated[0])
        elif position == 0:
            inputs.append(Port(name=item.name))
    returned = port_of(hints.get("return"))
    passes = returned is not None and returned[1]
    outputs = (returned[0],) if returned is not None else ()
    if passes and inputs:
        stated = outputs[0]
        outputs = (replace(stated, form=inputs[0].form, geometry=inputs[0].geometry)
                   if stated.form == "unknown" else stated,)
    if row:
        inputs, outputs, passes = _row(inputs, outputs, passes, row)
    help_text = getattr(fn, "routing_doc", None) or inspect.getdoc(raw) or ""
    return Node(id or f"{raw.__module__}:{raw.__qualname__}", library, tuple(inputs), outputs, help_text, passes=passes)


def _row(inputs: list[Port], outputs: tuple[Port, ...], passes: bool,
         row: Mapping[str, Any]) -> tuple[list[Port], tuple[Port, ...], bool]:
    """Apply a data row: a port a row states replaces the one the types left unknown."""
    if "in" in row:
        stated = _port(row["in"])
        inputs = [stated, *inputs[1:]]
    if "out" in row:
        outputs = (_port(row["out"]),)
    return inputs, outputs, bool(row.get("passes", passes))


def _port(body: Mapping[str, Any]) -> Port:
    form, geometry, meaning = body.get("form", "unknown"), body.get("geometry"), body.get("meaning", ())
    if form not in Form.__args__ or geometry not in (None, *_GEOMETRIES):
        raise ValueError(f"a data row states form {form!r} and geometry {geometry!r}: not a port")
    return Port(form, geometry, frozenset([meaning] if isinstance(meaning, str) else meaning))


def source_port(name: str, data_class: str = "") -> Port:
    """The port a source gives. A request that names one of its data classes narrows what it states to that class."""
    from trid3nt.sources._router.registration import get_spec

    spec = get_spec(name)
    if spec is None:
        return Port("record") if name in {"geocode_location", "lookup_precip_return_period"} else Port()
    if spec.output.variant_by_emptiness:
        return Port()
    classes = frozenset(row.data_class for row in spec.coverage)
    if data_class in classes:
        classes = frozenset({data_class})
    geometry = (spec.output.style or {}).get("geometry")
    return Port(spec.output.layer_type, geometry if geometry in _GEOMETRIES else None, classes)


def _source_node(name: str) -> Node:
    from trid3nt.sources._router.registration import get_spec

    spec = get_spec(name)
    facts: dict[str, Any] = {}
    if spec is not None:
        facts = {"stac_id": spec.stac_id, "vertical_datum": spec.vertical_datum,
                 "coverage": tuple(row.model_dump(mode="json") for row in spec.coverage)}
    return Node(name, "source", (), (source_port(name),), (spec.docstring or "") if spec is not None else "",
                MappingProxyType(facts))


def _template_node(name: str) -> Node:
    from trid3nt.templates import get
    from trid3nt.entry_rows import MESH_TEMPLATES

    if name in MESH_TEMPLATES:
        from trid3nt.entries import CATALOGS
        return Node(name, "template", help=inspect.getdoc(CATALOGS["template"][name].fn) or "")

    entry = get(name)
    workflow = getattr(getattr(entry, "fn", None), "workflow", None)
    ports = []
    for row in workflow.inputs if workflow is not None else ():
        if not row.fills_from_user:
            continue
        slot = row.slot
        geometry = row.geometry or getattr(slot, "geometry", "")
        form = "vector" if geometry in _GEOMETRIES | {"rectangle"} else "raster" if geometry == "raster" else \
            "record" if getattr(slot, "record", False) else "number" if getattr(slot, "number", False) else "unknown"
        meaning = frozenset(getattr(slot, "classes", ()) or ()) | ({row.data_class} if row.data_class else frozenset())
        ports.append(Port(form, geometry if geometry in _GEOMETRIES else "polygon" if geometry == "rectangle" else None,
                          meaning, row.name))
    from trid3nt.entries import CATALOGS

    return Node(name, "template", tuple(ports), (), inspect.getdoc(CATALOGS["template"][name].fn) or "")


def _routine_node(name: str) -> Node:
    from trid3nt.entries import CATALOGS

    return python_node(CATALOGS["routine"][name].fn, id=name, library="routine")


#: The layer parameters of a Processing algorithm, and the layers it gives, by the QGIS class that states them.
_LAYER_INPUTS = {"QgsProcessingParameterRasterLayer": "raster", "QgsProcessingParameterFeatureSource": "vector",
                 "QgsProcessingParameterVectorLayer": "vector", "QgsProcessingParameterMapLayer": "unknown"}
_LAYER_OUTPUTS = {"QgsProcessingOutputRasterLayer": "raster", "QgsProcessingOutputVectorLayer": "vector"}
#: A parameter that reads the open QGIS project: the algorithm runs in the live session or not at all.
_PROJECT_INPUTS = {"QgsProcessingParameterMapTheme", "QgsProcessingParameterLayout", "QgsProcessingParameterLayoutItem"}


@lru_cache(maxsize=1)
def _rows() -> dict[str, Any]:
    import yaml

    return yaml.safe_load(Path(__file__).with_name("inventory_rows.yaml").read_text(encoding="utf-8")) or {}


def _geometry(row: Mapping[str, Any]) -> Geometry | None:
    stated = row.get("geometry") or []
    return stated[0] if len(stated) == 1 and not row.get("any_geometry") else None


def _qgis_nodes() -> dict[str, Node]:
    """Every algorithm of the registry as a node: the layers it takes are its inputs, the layer it gives its output,
    and a data row states the meaning the types cannot."""
    from trid3nt import qgis_headless as headless

    here = headless.available()
    nodes = {}
    for row in headless.registry()["algorithms"]:
        parameters = {item["name"]: item for item in row["parameters"]}
        inputs = tuple(Port(_LAYER_INPUTS[item["type"]], _geometry(item), frozenset(), item["name"])
                       for item in row["parameters"] if item["type"] in _LAYER_INPUTS
                       and not item["optional"] and not item["destination"])
        given = next((item for item in row["outputs"] if item["type"] in _LAYER_OUTPUTS), None)
        outputs = ()
        if given is not None:
            outputs = (Port(_LAYER_OUTPUTS[given["type"]], _geometry(parameters.get(given["name"], {})),
                            frozenset(), given["name"]),)
        data = _rows().get(row["id"], {})
        if data.get("passes") and inputs:
            outputs = (replace(outputs[0] if outputs else Port(), form=inputs[0].form, geometry=inputs[0].geometry),)
        if "out" in data:
            outputs = (replace(outputs[0] if outputs else Port(), meaning=_port(data["out"]).meaning),)
        facts = {"provider": row["provider"], "group": row["group"], "tags": tuple(row["tags"]),
                 "provider_version": headless.provider_version(row),
                 "required": tuple(item["name"] for item in row["parameters"] if not item["optional"]
                                   and not item["destination"] and "default" not in item
                                   and item["type"] not in _LAYER_INPUTS),
                 **({"units": data["units"]} if "units" in data else {})}
        reads_project = any(item["type"] in _PROJECT_INPUTS for item in row["parameters"])
        why = ("QGIS cannot run on this machine" if not here
               else "reads the open QGIS project, which only the live session holds" if reads_project
               else "QGIS marks it deprecated" if row["deprecated"] else "")
        nodes[row["id"]] = Node(row["id"], "qgis", inputs, outputs, f"{row['name']}. {row['help']}".strip(),
                                MappingProxyType(facts), bool(data.get("passes")), not why, why)
    return nodes


_READERS: dict[str, Callable[[str], Node]] = {"routine": _routine_node, "source": _source_node,
                                              "template": _template_node}
_NODES: dict[tuple[str, str], Node] = {}
_READ: set[str] = set()


def refresh() -> None:
    """Forget what was read, so the next ``inventory()`` reads each library again."""
    _NODES.clear()
    _READ.clear()


def inventory(*libraries: Library) -> tuple[Node, ...]:
    """Every node of ``libraries`` (all of them when none is named), read on first use."""
    from trid3nt.entries import CATALOGS

    wanted = libraries or ("routine", "source", "template", "qgis")
    for library in wanted:
        if library in _READ:
            continue
        _READ.add(library)
        if library in _READERS:
            for name in CATALOGS[library]:
                _NODES[library, name] = _READERS[library](name)
        elif library == "qgis":
            _NODES.update((("qgis", name), item) for name, item in _qgis_nodes().items())
    return tuple(item for library in wanted for (held, _), item in _NODES.items() if held == library)


def node(id: str, library: Library | None = None) -> Node | None:
    """One node by id; ``library`` disambiguates a name two libraries share."""
    found = [item for item in inventory(*([library] if library else ())) if item.id == id]
    return found[0] if len(found) == 1 else None
