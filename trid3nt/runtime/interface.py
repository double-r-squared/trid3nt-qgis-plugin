"""Compile bare-model values for the existing spatial workflows."""

from __future__ import annotations

from dataclasses import dataclass, replace
from types import MappingProxyType, ModuleType
from typing import Any, Callable, Collection, Mapping

from trid3nt.errors import DeclarationError
from trid3nt.inputs.chain import Link
from trid3nt.inputs.input import Find, Input
from trid3nt.inputs.point import Point, point_input
from trid3nt.mesh.recipe import input_names

from .workflow import Workflow
from .resolution import SensitivityDecl

FIELDS = {
    "mesh_recipe": "MESH",
    "steering_file": "STEERING_FILE",
    "sea_level_datum": "SEA_LEVEL_DATUM",
    "rise_shape": "RISE_SHAPE",
    "outputs": "OUTPUTS",
    "captions": "CAPTIONS",
    "review_title": "REVIEW_TITLE",
    "sensitivity": "SENSITIVITY",
}


def _spelled(value: Any) -> set[str]:
    """Every string a value spells, through the mappings, lists, finds and chains it holds."""
    if isinstance(value, str):
        return {value}
    if isinstance(value, Mapping):
        return set().union(set(), *(_spelled(item) for item in value.values()))
    if isinstance(value, (list, tuple)):
        return set().union(set(), *(_spelled(item) for item in value))
    if isinstance(value, Find):
        # A find's class and variable are text; the point, the instant and the measurement name inputs of the run.
        return _spelled({key: value.options.get(key) for key in ("at", "when", "measured")})
    if isinstance(value, Link):
        return _spelled(value.parent)
    return set()


@dataclass(frozen=True)
class Interface:
    """An engine body and the input types its spatial pieces consume."""

    workflow: type[Workflow]
    body: type
    rows: tuple[Input, ...]
    extras: Callable[[Mapping[str, Any]], Mapping[str, Any]] | None = None
    attachments: frozenset[str] = frozenset()
    #: Where each callable and mesh recipe a template document names is imported from, by name.
    vocabulary: Mapping[str, str] = MappingProxyType({})
    #: Names the run writes itself (a fetched record, a derived layer): a value may ``ref`` one, and no input holds it.
    produced: tuple[str, ...] = ()
    sensitivity_lever: str = "mesh_resolution_m"

    def row(self, name: str) -> Input | None:
        return next((row for row in self.rows if row.name == name), None)

    def build(self, metadata: Any, template: ModuleType, values: Mapping[str, Any],
              *, stated: Collection[str] = ()) -> Workflow:
        """Seat the selected pieces and apply their default values, with no fetch or stage."""
        rows = {row.name: row for row in self.rows}
        keywords, coupled = {}, {}
        fields = {"MESH": None}
        selected = set(stated) - {row.name for row in self.rows if row.type is Point}
        for name, value in values.items():
            if name in FIELDS:
                fields[FIELDS[name]] = value
            elif name in rows:
                if rows[name].type is not Point:
                    selected.add(name)
                rows[name] = value.bind(rows[name]) if isinstance(value, Find) else replace(rows[name], default=value)
                if isinstance(value, Find) and isinstance(at := value.options.get("at"), str):
                    selected.add(at)
            elif isinstance(value, Find):
                raise DeclarationError(f"{name!r} is not a data input of {self.body.MODULE}.")
            elif ":" in name:
                module, _, keyword = name.partition(":")
                body = self.body.wrapper_for(module)
                coupled[f"{module}: {body.identify(keyword)}"] = value
            else:
                keywords[self.body.identify(name)] = value
        steering = type("Steering", (self.body,), keywords)
        extras = self.extras({**steering.ASSERTED, "_workflow_name": metadata.name}) if self.extras else {}
        def names(value: Any) -> set[str]:
            if isinstance(value, str):
                return {value}
            if isinstance(value, Mapping):
                return set().union(*(names(item) for item in value.values()))
            return set()

        for extra in extras.values():
            selected.update(names(getattr(extra, "reads", {})))
            point = getattr(extra, "point", None)
            if isinstance(point, str):
                selected.add(point)
        selected.update(steering.named())
        selected.update(rows.keys() & set().union(*(_spelled(value) for value in values.values())))
        if fields["MESH"] is not None:
            selected.update(input_names(fields["MESH"]))
        for output in fields.get("OUTPUTS", ()):
            selected.update(name for name in (output.at, output.along, output.within) if isinstance(name, str))
        selected.update(("domain", "bed"))
        for name in (values.keys() & rows.keys()) - selected:
            if rows[name].type is Point and values[name] is not None:
                raise DeclarationError(f"Attach a component that consumes {name} before stating it.")
        inputs = tuple(row for name, row in rows.items() if name in selected)
        declaration = ModuleType(template.__name__)
        vars(declaration).update(__file__=template.__file__, STEERING=steering, INTERFACE=self,
                                 ASSIGNMENTS=dict(values), COUPLED_KEYWORDS=coupled, **fields)
        vars(declaration).update(extras)
        sensitivity = fields.get("SENSITIVITY", ())
        if not isinstance(sensitivity, SensitivityDecl):
            sensitivity = SensitivityDecl(sensitivity, lever=self.sensitivity_lever)
        return self.workflow(
            metadata=metadata, inputs=inputs, template=declaration,
            sensitivity=sensitivity,
            coerce=tuple(point_input(row, metadata.name) for row in inputs if row.type is Point))
