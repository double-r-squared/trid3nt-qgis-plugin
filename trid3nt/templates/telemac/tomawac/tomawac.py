"""The bare tomawac declaration."""

import sys

from trid3nt.runtime.bare import NATIVE_EPSG, NATIVE_FILES, register_bare
from trid3nt.engines.telemac.bare import NATIVE_STEERING, BareTelemacWorkflow
from trid3nt.engines.telemac.modules import WAC


class INPUTS:
    steering = NATIVE_STEERING
    files = NATIVE_FILES
    epsg = NATIVE_EPSG

STEERING = WAC

tomawac = register_bare(BareTelemacWorkflow, "tomawac", sys.modules[__name__])
