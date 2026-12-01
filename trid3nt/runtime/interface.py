"""Compile bare-model values for the existing spatial workflows."""

from __future__ import annotations

from dataclasses import dataclass, replace
from types import ModuleType
from typing import Any, Callable, Collection, Mapping

from trid3nt.errors import DeclarationError
from trid3nt.inputs.input import Find, Input
from trid3nt.inputs.point import Point, point_input
from trid3nt.mesh.recipe import input_names

from .workflow import Workflow

FIELDS = {
    "mesh_recipe": "MESH",
    "outputs": "OUTPUTS",
    "captions": "CAPTIONS",
    "review_title": "REVIEW_TITLE",
    "sensitivity": "SENSITIVITY",
}


@dataclass(frozen=True)
class Interface:
    """An engine body and the input types its spatial pieces consume."""

    workflow: type[Workflow]
    body: type
    rows: tuple[Input, ...]
    extras: Callable[[Mapping[str, Any]], Mapping[str, Any]] | None = None
    keyword_replay: Callable[[Mapping[str, Any]], dict[str, Any]] = dict
    attachments: frozenset[str] = frozenset()

    def replay_keywords(self, keywords: Mapping[str, Any]) -> dict[str, Any]:
        return self.keyword_replay(keywords)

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
        selected.update(steering.named())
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
        if self.extras is not None:
            vars(declaration).update(self.extras(steering.ASSERTED))
        return self.workflow(
            metadata=metadata, inputs=inputs, template=declaration,
            sensitivity=fields.get("SENSITIVITY", ()),
            coerce=tuple(point_input(row, metadata.name) for row in inputs if row.type is Point))
