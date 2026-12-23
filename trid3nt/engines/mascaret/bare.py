"""A native MASCARET deck as it stands, or the one-reach flood wave of a supplied geometry, laws and initial line."""

from dataclasses import replace
from functools import cached_property
from pathlib import Path

from trid3nt.inputs.input import Input
from trid3nt.runtime.bare import NATIVE_FILES, Declared
from trid3nt.runtime.interface import Interface

from .modules import MASCARET
from .workflow import MascaretWorkflow, _DISPATCH as _DISPATCH

_STEERING = Input(name="steering", type=str, desc="Supply the .xcas of a native MASCARET deck as a case path or staged URI.")
_GEOMETRY = Input(name="geometry", type=str, desc="The reach's .geo: one reach, its profiles in increasing abscissa. Required by the flood wave.")
_INITIAL = Input(name="initial_line", type=str, desc=(
    "The water line the unsteady kernel starts from, over the whole reach: a LIDO .lig, as the engine's steady kernel "
    "writes it, or an OPTHYCA .opt. Required by the flood wave."))
_HYDROGRAPH = Input(name="hydrograph", type=str, desc="The upstream discharge law: rows of seconds and m3/s under the engine's .loi header. Required by the flood wave.")


class BareMascaretWorkflow(MascaretWorkflow):
    @cached_property
    def interface(self):
        return Interface(MascaretWorkflow, self.steering, (
            _STEERING.stated(), replace(NATIVE_FILES, name="files"), _GEOMETRY.stated(), _INITIAL.stated(), _HYDROGRAPH.stated(),
            Input(name="rating_curve", type=str, desc="The downstream rating law: rows of elevation in m and discharge in m3/s. The flood wave needs this or normal_depth.").stated(),
            Input(name="normal_depth", type=bool, desc="True ends the reach at the normal depth of its last profile. The flood wave needs this or rating_curve.").stated(),
            Input(name="reach", type=list, desc="The reach's centreline as longitude, latitude pairs from its first profile downstream; the profiles' abscissas are metres along it. Required by the flood wave.").stated(),
        ))


DECLARED = {"mascaret": Declared("mascaret", BareMascaretWorkflow, {"steering": _STEERING, "files": NATIVE_FILES}, MASCARET,
                                 entries=Path(__file__).with_name("entries.yaml"))}
