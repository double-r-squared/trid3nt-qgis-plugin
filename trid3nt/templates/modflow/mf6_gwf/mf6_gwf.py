"""The bare MODFLOW groundwater flow declaration."""

import sys

from trid3nt.engines.modflow.bare import NATIVE_SIMULATION, BareModflowWorkflow
from trid3nt.engines.modflow.modules import GWF
from trid3nt.runtime.bare import NATIVE_EPSG, register_bare


class INPUTS:
    simulation = NATIVE_SIMULATION
    epsg = NATIVE_EPSG


STEERING = GWF
EXPLICIT_TRANSPORT = True
mf6_gwf = register_bare(BareModflowWorkflow, "mf6_gwf", sys.modules[__name__])
