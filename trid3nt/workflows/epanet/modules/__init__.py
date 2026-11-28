"""One wrapper over EPANET's ``.inp`` keyword sections: [OPTIONS], [TIMES], [REPORT] and [ENERGY].

``module.py`` holds what the wrapper is; the slot, fill and sheet surface every engine shares lives in
``workflows/runtime``.
"""

from __future__ import annotations

from types import MappingProxyType
from typing import Mapping

from .epanet import EPANET
from ...runtime.module import Composite, Module, Output, Slot, SlotRefused, load_module_input

__all__ = ["EPANET", "Composite", "Module", "Output", "Slot", "SlotRefused", "WRAPPERS", "load_module_input",
           "wrapper_for"]

#: The exposed wrappers by engine body name.
WRAPPERS: Mapping[str, type] = MappingProxyType({"epanet": EPANET})


def wrapper_for(module: str) -> type:
    """The wrapper for ``module``, or the refusal that names the exposed ones."""
    found = WRAPPERS.get(module)
    if found is None:
        raise SlotRefused(f"no wrapper for {module!r}; the exposed modules are {sorted(WRAPPERS)}.")
    return found
