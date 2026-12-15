"""The OpenQuake wrapper: its dictionary as the one module a run starts from, and what a solved scenario writes."""

from __future__ import annotations

from types import MappingProxyType
from typing import Mapping

from ....runtime.module import Output
from .composites import rupture, sites
from .module import OpenquakeModule
from .outputs import points

__all__ = ["MODULE_OUTPUT", "OQ"]

#: What a scenario writes, by token: one site table per intensity measure of the job, each site's geometric mean over the
#: stated number of ground-motion fields (``avg_gmf`` export) and the geometric standard deviation of those fields.
MODULE_OUTPUT: Mapping[str, Output] = MappingProxyType({
    "GMV": Output("mean ground motion", "", style={"kind": "reference", "geometry": "point"}, varies=False),
    "GSD": Output("ground motion spread", "", style={"kind": "reference", "geometry": "point"}, varies=False),
})

OQ = OpenquakeModule("openquake")
OQ.MODULE_OUTPUT = MODULE_OUTPUT
OQ.reads(points=points)
# The rupture and the sites read the run's own inputs by name, so a template that states them puts those inputs on its wire.
OQ.composites(reads={"Rupture": ("event_id", "plane", "solution"), "Sites": ("vs30", "extent", "domain")}, Rupture=rupture, Sites=sites)
