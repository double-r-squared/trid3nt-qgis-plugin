"""The bare EPANET declaration."""

import sys

from trid3nt.engines.epanet.bare import NATIVE_INP, BareEpanetWorkflow
from trid3nt.engines.epanet.modules import EPANET
from trid3nt.runtime.bare import NATIVE_EPSG, register_bare


class INPUTS:
    inp = NATIVE_INP
    epsg = NATIVE_EPSG


STEERING = EPANET
epanet = register_bare(BareEpanetWorkflow, "epanet", sys.modules[__name__])
