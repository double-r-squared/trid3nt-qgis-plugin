"""``TemplateFile`` - the one yaml document a template is.

``trid3nt/templates/<engine>/<name>.yaml`` holds a bare model's values - finds, literals, keyword
values and presets with their reasons, composites, outputs, the mesh recipe by name - and the search
text that routes to it. It holds data only: a value is a literal, a ``find`` or a named ``call``,
never a condition, a loop or an expression.
"""

from __future__ import annotations

import keyword
from typing import Any

from pydantic import Field, field_validator, model_validator

from .common import ContractModel

__all__ = ["Preset", "TemplateSearch", "TemplateFile", "NODE_KEYS"]

#: The keys a ``find`` node, a ``call`` node and an output node may carry; a mapping holding ``find`` or
#: ``call`` is that node, so a literal mapping never uses either word as a key.
NODE_KEYS: dict[str, frozenset[str]] = {
    "find": frozenset({"find"}),
    "call": frozenset({"call", "args", "kwargs", "publish"}),
}


def _name(value: str, what: str) -> str:
    if not isinstance(value, str) or not value.isidentifier() or keyword.iskeyword(value):
        raise ValueError(f"{what} {value!r} is not a name")
    return value


def _check(value: Any, where: str, *, publish: bool = False) -> None:
    """Walk one value: a literal, a list, a mapping, or a ``find`` or ``call`` node."""
    if isinstance(value, list):
        for item in value:
            _check(item, where)
        return
    if not isinstance(value, dict):
        return
    for head, allowed in NODE_KEYS.items():
        if head not in value:
            continue
        extra = set(value) - allowed
        if extra or (head == "call" and "publish" in value and not publish):
            raise ValueError(f"{where}: a {head} node takes {sorted(allowed - ({'publish'} if not publish else set()))}, "
                             f"not {sorted(extra or {'publish'})}")
        if head == "find":
            if not isinstance(value["find"], dict):
                raise ValueError(f"{where}: find takes a mapping of search options")
            for key, option in value["find"].items():
                _name(key, f"{where}: find option")
                _check(option, where)
            return
        call = value["call"]
        if not isinstance(call, str) or not all(part.isidentifier() for part in call.split(".")):
            raise ValueError(f"{where}: call {call!r} is not a dotted name")
        if not isinstance(value.get("args", []), list):
            raise ValueError(f"{where}: args is a list")
        _check(value.get("args", []), where)
        kwargs = value.get("kwargs", {})
        if not isinstance(kwargs, dict):
            raise ValueError(f"{where}: kwargs is a mapping")
        for key, argument in kwargs.items():
            _name(key, f"{where}: kwarg")
            _check(argument, where)
        if publish:
            _name(value.get("publish", ""), f"{where}: publish")
        return
    for key, item in value.items():
        if not isinstance(key, (str, int, float)):
            raise ValueError(f"{where}: a literal mapping key is a string or a number")
        _check(item, where)


class Preset(ContractModel):
    """A keyword value this template opines, and why."""

    value: Any
    reason: str = Field(min_length=1)


class TemplateSearch(ContractModel):
    """What the model reads to choose the template: the docstring blocks and the retrieval queries."""

    summary: str
    routing: str
    not_for: str = ""
    returns: str
    queries: list[str] = Field(min_length=1)


class TemplateFile(ContractModel):
    """One template. ``model`` is the bare model it is values over; every other key assigns that model's declared names."""

    model: str
    review_title: str
    #: Input name -> a ``find`` node, a ``call`` node or a literal.
    inputs: dict[str, Any] = Field(default_factory=dict)
    #: The engine's named mesh recipe.
    mesh_recipe: str | None = None
    #: Keyword name -> a literal value.
    keywords: dict[str, Any] = Field(default_factory=dict)
    #: Keyword name -> a value and the reason this template states it.
    presets: dict[str, Preset] = Field(default_factory=dict)
    #: Composite name -> a ``call`` node, or a list of them.
    composites: dict[str, Any] = Field(default_factory=dict)
    #: Each published read: a ``call`` node naming its builder and the method that publishes it.
    outputs: list[dict[str, Any]] = Field(default_factory=list)
    captions: dict[str, str] = Field(default_factory=dict)
    #: ``[quantity, class]`` pairs the resolution sensitivity reads.
    sensitivity: list[list[str]] = Field(default_factory=list)
    search: TemplateSearch

    @field_validator("model")
    @classmethod
    def _model(cls, value: str) -> str:
        return _name(value, "model")

    @model_validator(mode="after")
    def _values(self) -> "TemplateFile":
        for section in (self.inputs, self.keywords, self.composites):
            for key in section:
                _name(key, "name")
        for key, value in self.inputs.items():
            _check(value, f"inputs.{key}")
        for key, value in self.keywords.items():
            _check(value, f"keywords.{key}")
        for key, preset in self.presets.items():
            _name(key, "preset")
            _check(preset.value, f"presets.{key}")
        for key, value in self.composites.items():
            nodes = value if isinstance(value, list) else [value]
            for node in nodes:
                if not (isinstance(node, dict) and "call" in node):
                    raise ValueError(f"composites.{key}: a composite is a call node or a list of them")
                _check(node, f"composites.{key}")
        for index, node in enumerate(self.outputs):
            if "call" not in node or "publish" not in node:
                raise ValueError(f"outputs[{index}]: an output names its call and how it is published")
            _check(node, f"outputs[{index}]", publish=True)
        overlap = (set(self.keywords) & set(self.presets)) | (set(self.keywords) & set(self.composites)) | (
            set(self.presets) & set(self.composites))
        if overlap:
            raise ValueError(f"{sorted(overlap)} is stated twice")
        for pair in self.sensitivity:
            if len(pair) != 2:
                raise ValueError("a sensitivity entry is [quantity, class]")
        return self
