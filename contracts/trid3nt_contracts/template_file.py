"""``TemplateFile`` - the one yaml document a template is.

``trid3nt/templates/<engine>/<name>.yaml`` holds a bare model's ``values`` (name -> value, one flat map),
its ``outputs`` (what is published, with the captions and sensitivity that describe it) and the ``search``
text that routes to it. A value is a literal, a ``find``, a ``ref`` to another value, a ``text`` that
would otherwise read as one, or a thing the engine names, with its own values; any value may carry a
``reason``. Data only: never a condition, a loop or an expression.
"""

from __future__ import annotations

import keyword
from typing import Any

from pydantic import Field, field_validator, model_validator

from .common import ContractModel

__all__ = ["Outputs", "TemplateSearch", "TemplateFile", "MeshTemplateFile", "bare_references"]

#: Words a mapping key may not be: each one names a statement, not a value.
_STATEMENTS = frozenset({"call", "args", "kwargs", "expr", "eval", "exec", "lambda"})


def _name(value: Any, what: str) -> str:
    if not isinstance(value, str) or not value.isidentifier() or keyword.iskeyword(value):
        raise ValueError(f"{what} {value!r} is not a name")
    return value


def bare_references(value: Any, names: frozenset[str], own: str = "") -> list[str]:
    """The strings in ``value`` that spell another value's name instead of marking a reference.

    ``names`` are the values a reference may target; ``own`` is the value being read, whose own name
    may appear in its text. A ``ref`` or ``text`` node is the marked form and is never counted.
    """
    if isinstance(value, str):
        return [value] if value in names and value != own else []
    if isinstance(value, list):
        return [found for item in value for found in bare_references(item, names, own)]
    if isinstance(value, dict):
        if set(value) & {"ref", "text"}:
            return []
        return [found for item in value.values() for found in bare_references(item, names, own)]
    return []


def _check(value: Any, where: str, *, member: bool = False) -> None:
    """Walk one value: a literal, a list, a mapping, or a ``find``, ``ref`` or ``text`` node."""
    if isinstance(value, list):
        for item in value:
            _check(item, where)
        return
    if value is None:
        if not member:
            raise ValueError(f"{where}: a value is stated, not empty")
        return
    if not isinstance(value, dict):
        if not isinstance(value, (str, int, float, bool)):
            raise ValueError(f"{where}: {type(value).__name__} is not a value")
        return
    if "find" in value and ("fetch" in value or "pipe" in value):
        if set(value) - {"find", "fetch", "pipe"} or "fetch" not in value:
            raise ValueError(f"{where}: a chain has find, fetch and optional pipe")
        _find(value["find"], where)
        fetch = value["fetch"]
        if (not isinstance(fetch, dict) or not ((isinstance(fetch.get("source"), str) and fetch["source"])
                                                or (type(fetch.get("source")) is int and fetch["source"] > 0))):
            raise ValueError(f"{where}: fetch names a source or positive rank and request values")
        for key, item in fetch.items():
            _name(key, f"{where}: fetch option")
            _check(item, where)
        steps = value.get("pipe", [])
        if not isinstance(steps, list) or ("pipe" in value and not steps):
            raise ValueError(f"{where}: pipe is a nonempty list")
        for step in steps:
            if not isinstance(step, dict) or len(step) != 1:
                raise ValueError(f"{where}: a pipe step names one operation")
            name, body = next(iter(step.items()))
            _name(name, f"{where}: operation")
            if not isinstance(body, dict):
                raise ValueError(f"{where}: operation values are a mapping")
            for key, item in body.items():
                _name(key, f"{where}: operation option")
                _check(item, where)
        return
    for head, check in (("find", _find), ("ref", _ref), ("text", _text)):
        if head in value:
            if set(value) != {head}:
                raise ValueError(f"{where}: a {head} node takes {head} alone, not {sorted(set(value) - {head})}")
            check(value[head], where)
            return
    for key, item in value.items():
        if isinstance(key, bool) or not isinstance(key, (str, int, float)):
            raise ValueError(f"{where}: a mapping key is a string or a number")
        if isinstance(key, str) and (key in _STATEMENTS or keyword.iskeyword(key)):
            raise ValueError(f"{where}: {key!r} names a statement; a value holds no statements")
        if key == "reason":
            raise ValueError(f"{where}: a reason belongs to a whole value, not inside one")
        _check(item, where, member=True)


def _find(options: Any, where: str) -> None:
    if not isinstance(options, dict):
        raise ValueError(f"{where}: find takes a mapping of search options")
    for key, option in options.items():
        _name(key, f"{where}: find option")
        _check(option, where)


def _ref(target: Any, where: str) -> None:
    _name(target, f"{where}: a ref names a value, and")


def _text(text: Any, where: str) -> None:
    if not isinstance(text, str):
        raise ValueError(f"{where}: text is a string")


class Outputs(ContractModel):
    """What the run publishes and what describes it."""

    #: Each published read: ``{<how it is published>: <the read>}`` or ``{<how>: [<the read>, {values}]}``.
    reads: list[dict[str, Any]] = Field(default_factory=list)
    captions: dict[str, str] = Field(default_factory=dict)
    #: ``[quantity, class]`` pairs the resolution sensitivity reads.
    sensitivity: list[list[str]] = Field(default_factory=list)


class TemplateSearch(ContractModel):
    """What the model reads to choose the template: the docstring blocks and the retrieval queries."""

    summary: str
    routing: str
    not_for: str = ""
    returns: str
    queries: list[str] = Field(min_length=1)


class TemplateFile(ContractModel):
    """One template: ``model`` is the bare model it is values over; ``values`` assigns that model's declared names."""

    model: str
    #: Name -> a value, or ``{value: <a value>, reason: <why this template states it>}``.
    values: dict[str, Any]
    outputs: Outputs = Field(default_factory=Outputs)
    search: TemplateSearch

    @field_validator("model")
    @classmethod
    def _model(cls, value: str) -> str:
        return _name(value, "model")

    @model_validator(mode="after")
    def _values(self) -> "TemplateFile":
        names = frozenset(self.values)
        for key, held in self.values.items():
            _name(key, "value")
            where = f"values.{key}"
            if isinstance(held, dict) and "reason" in held:
                if set(held) != {"value", "reason"} or not isinstance(held["reason"], str) or not held["reason"].strip():
                    raise ValueError(f"{where}: a reasoned value is {{value, reason}} with the reason stated")
                held = held["value"]
            _check(held, where)
            for string in bare_references(held, names, key):
                raise ValueError(f"{where}: {string!r} is the name of another value; mark it {{ref: {string}}}, "
                                 f"or {{text: {string}}} when it is only text")
        for index, entry in enumerate(self.outputs.reads):
            where = f"outputs.reads[{index}]"
            if len(entry) != 1:
                raise ValueError(f"{where}: a read names how it is published and nothing else")
            ((how, read),) = entry.items()
            _name(how, f"{where}: how it is published")
            _check(read, where)
            for string in bare_references(read, names):
                raise ValueError(f"{where}: {string!r} is the name of a value; mark it {{ref: {string}}}")
        for pair in self.outputs.sensitivity:
            if len(pair) != 2:
                raise ValueError("a sensitivity entry is [quantity, class]")
        return self


class MeshTemplateFile(ContractModel):
    """A mesher and its ordered recipe, with its discovery text."""

    mesher: str
    values: dict[str, Any]
    pipe: list[dict[str, dict[str, Any]]]
    search: TemplateSearch

    @model_validator(mode="after")
    def _recipe(self) -> "MeshTemplateFile":
        _name(self.mesher, "mesher")
        for key, value in self.values.items():
            _name(key, "value")
            _check(value, f"values.{key}")
        for step in self.pipe:
            if len(step) != 1:
                raise ValueError("a mesh pipe step names one operation")
            name, options = next(iter(step.items()))
            _name(name, "operation")
            for key, value in options.items():
                _name(key, "operation option")
                _check(value, f"pipe.{name}.{key}")
        return self
