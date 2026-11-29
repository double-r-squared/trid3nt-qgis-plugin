"""The EPANET wrapper: the ``.inp`` keyword sections' dictionary."""

from __future__ import annotations

from .module import EpanetModule

__all__ = ["EPANET"]

EPANET = EpanetModule("epanet")
