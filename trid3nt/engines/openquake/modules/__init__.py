"""The OpenQuake wrapper: the job.ini keyword dictionary over the engine's own validation class.

``module.py`` holds what a wrapper is; the slot, fill and sheet surface every engine shares lives in ``runtime``.
"""

from __future__ import annotations

from types import MappingProxyType
from typing import Mapping

from .openquake import OQ
from ....runtime.module import Composite, Module, Output, Slot, SlotRefused, load_module_input

__all__ = ["OQ", "Composite", "Module", "Output", "Slot", "SlotRefused", "WRAPPERS", "load_module_input",
           "wrapper_for"]

#: The exposed wrappers by engine body name.
WRAPPERS: Mapping[str, type] = MappingProxyType({"openquake": OQ})


def wrapper_for(module: str) -> type:
    """The wrapper for ``module``, or the refusal that names the exposed ones."""
    found = WRAPPERS.get(module)
    if found is None:
        raise SlotRefused(f"no wrapper for {module!r}; the exposed modules are {sorted(WRAPPERS)}.")
    return found
