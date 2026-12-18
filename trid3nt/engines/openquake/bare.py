"""Build an OpenQuake scenario job from the caller's native statements and the products of an earthquake."""

from __future__ import annotations

from functools import cached_property
from dataclasses import replace
from pathlib import Path
from types import MappingProxyType
from typing import Mapping

from trid3nt.inputs.input import Input
from trid3nt.inputs.slots import DOMAIN, EXTENT

from ...runtime.bare import NATIVE_FILES, Declared
from ...runtime.interface import Interface
from .modules import OQ
from .workflow import OpenquakeWorkflow, _DISPATCH as _DISPATCH

VOCABULARY: Mapping[str, str] = MappingProxyType({})


class BareOpenquakeWorkflow(OpenquakeWorkflow):
    """The bare ``openquake`` model; the template files fill it, and a case states its keywords over it."""

    @cached_property
    def interface(self) -> Interface:
        return Interface(OpenquakeWorkflow, self.steering, (
            replace(NATIVE_FILES, name="files"),
            Input(name="event_id", type=str, desc=(
                "The ComCat id of the earthquake whose published products build the rupture: its finite-fault model where USGS "
                "inverted one, else its moment tensor on the stated plane at the catalogue hypocentre. 'us7000abcd', 'ci38457511'. "
                "State rupture_dict instead for a rupture of your own.")).stated(),
            Input(name="plane", type=int, bounds=(1, 2), desc=(
                "Which nodal plane of the moment tensor ruptured, 1 or 2: the tensor publishes both and does not say. Read only when "
                "the event has no finite-fault model; never defaulted.")).stated(),
            Input(name="solution", type=str, desc=(
                "The code of the moment-tensor solution to take when the event holds several (none is preferred); an event holding one "
                "needs none.")).stated(),
            Input(EXTENT, name="extent", desc=(
                "The box whose ground is made into sites: a site at every cell of the Vs30 raster inside it that holds a velocity; "
                "ocean, ice and lakes are no site.")).stated(),
            Input(DOMAIN, name="domain", desc=(
                "A polygon inside the extent, a drawn shape or a layer (a county outline): only the ground it holds is made into sites. "
                "Unstated, the whole extent is.")).stated(),
            Input(name="vs30", geometry="raster", desc=(
                "The time-averaged shear-wave velocity of the upper 30 m, in m/s, as a raster: one site per cell of ground inside the "
                "extent, each carrying its cell's value. Unstated, state sites or region with reference_vs30_value.")).stated(),
        ), vocabulary=VOCABULARY)


DECLARED = {"openquake": Declared(
    "openquake", BareOpenquakeWorkflow, {"files": NATIVE_FILES}, OQ,
    entries=Path(__file__).with_name("entries.yaml"))}
