"""SWMM keyword sections and the design storm applied to a supplied network."""

from pathlib import Path
from types import MappingProxyType

from trid3nt.runtime.module import Module, SlotRefused


class SwmmModule(Module):
    @classmethod
    def dictionary_dir(cls):
        return Path(__file__).parent / "module_input"

    @classmethod
    def sheet(cls, filled, files, run):
        from trid3nt.runtime.sheet import Sheet

        return Sheet(body=cls, filled=MappingProxyType(filled),
                     files=MappingProxyType(files), run=MappingProxyType(run))

    @classmethod
    def wrapper_for(cls, module):
        if module != "swmm":
            raise SlotRefused("The SWMM deck takes only the swmm module.")
        return SWMM


def design_storm(value):
    from ..authoring import storm

    return {}, {"run.inp": storm(value)}


SWMM = SwmmModule("swmm")
SWMM.composites(reads={"DesignStorm": ("inp", "epsg", "pattern_gage", "depth_inches", "longitude",
                                      "latitude", "return_period_years")}, DesignStorm=design_storm)
