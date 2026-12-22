"""A supplied EPA SWMM network, with native keyword overrides."""

from functools import cached_property
from pathlib import Path

from trid3nt.inputs.input import Input
from trid3nt.runtime.bare import Declared, NATIVE_EPSG
from trid3nt.runtime.interface import Interface

from .modules import SWMM
from .workflow import SwmmWorkflow, _DISPATCH as _DISPATCH

_INP = Input(name="inp", type=str, desc="Supply a self-contained SWMM .inp network as a case path or staged URI.")


class BareSwmmWorkflow(SwmmWorkflow):
    @cached_property
    def interface(self):
        from dataclasses import replace

        return Interface(SwmmWorkflow, self.steering, (
            _INP, replace(NATIVE_EPSG, name="epsg", stated_only=False),
            Input(name="pattern_gage", type=str, desc="Name the published pattern's [RAINGAGES] row with a regular inline series starting at hour zero."),
            Input(name="longitude", type=float, desc="Atlas 14 design point longitude in degrees.").stated(),
            Input(name="latitude", type=float, desc="Atlas 14 design point latitude in degrees.").stated(),
            Input(name="return_period_years", type=int, desc="Average recurrence interval published by NOAA Atlas 14.").stated(),
            Input(name="depth_inches", type=float, desc="Stated storm total in inches in place of an Atlas 14 lookup.").stated(),
        ))


DECLARED = {"swmm": Declared("swmm", BareSwmmWorkflow, {"inp": _INP}, SWMM,
                             entries=Path(__file__).with_name("entries.yaml"))}
