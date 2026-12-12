"""The inventory: every function with an input or an output, as a node read from what its library already states.

A node is never written by hand and never wrapped. Our operations state their ports with ``typing.Annotated`` on
their own signatures; a source states its form and meaning in its record; a template's slots are its input ports; a
Python library function states its form in its type hints, and a one-line data row states what the types cannot;
a QGIS algorithm is read from the Processing registry. The connections layer reads nodes and nothing else.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any, Literal, Mapping

from .ports import Port

__all__ = ["Library", "Node"]

Library = Literal["routine", "qgis", "python", "source", "template"]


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
