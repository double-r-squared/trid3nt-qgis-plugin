"""MASCARET keyword rows and the one-reach deck written from a supplied geometry, laws and initial line."""

from pathlib import Path
from types import MappingProxyType

from trid3nt.runtime.module import Module, SlotRefused


class MascaretModule(Module):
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
        if module != "mascaret":
            raise SlotRefused("The MASCARET deck takes only the mascaret module.")
        return MASCARET


def flood_wave(value):
    """The files of one reach: the supplied texts staged under the names the deck reads, and the deck itself."""
    from .. import authoring
    from ..errors import MascaretError

    reach = authoring.geometry(value["geometry"])
    upstream = authoring.hydrograph(value["hydrograph"])
    downstream = authoring.rating(value["rating_curve"]) if value.get("rating_curve") else None
    if downstream is None and not value.get("normal_depth"):
        raise MascaretError("State rating_curve, or normal_depth as true to end the reach at the normal depth of its last "
                            "profile; the downstream level is the reach's to state.", error_code="MASCARET_DOWNSTREAM_UNSTATED")
    line = authoring.initial_line(value["initial_line"], reach["profiles"])
    files = {authoring.STEERING: authoring.xcas(reach, upstream, downstream, line, value["keywords"]),
             authoring.GEOMETRY: value["geometry"], authoring.INITIAL_LINE: value["initial_line"],
             authoring.UPSTREAM_LAW: value["hydrograph"]}
    if downstream:
        files[authoring.DOWNSTREAM_LAW] = value["rating_curve"]
    return {}, {name: {"text": text, "facts": {"profiles": len(reach["profiles"]), "upstream_s": upstream[-1][0]}}
               for name, text in files.items()}


MASCARET = MascaretModule("mascaret")
MASCARET.composites(reads={"FloodWave": ("geometry", "initial_line", "hydrograph", "rating_curve", "normal_depth", "reach")},
                    FloodWave=flood_wave)
