"""The typed INPUTS: what a user hands a template, ingested once and read typed after.

An ingestion resolves what it was handed and never fetches, so a place name refuses
and names the geocoder.
"""

from . import user_input
from .aquifer import DepthBelowSurface, ThicknessBelowSurface, Transmissivity, layered_conductivity
from .bed import Bed, bed
from .boundary import BoundaryRun, boundary_runs, roles_from_runs
from .domain import Domain, domain
from .extent import Extent
from .point import Point, PointNotViableError, point_arg
from .shape import Shape
from .rain import DesignStorm, Rain
from .temporal import Series

__all__ = ["layered_conductivity", "DepthBelowSurface", "ThicknessBelowSurface", "Transmissivity", "DesignStorm", "Rain", "Series", "Bed", "BoundaryRun", "Domain", "Extent", "Point",
           "PointNotViableError", "Shape", "bed", "boundary_runs", "domain",
           "point_arg", "roles_from_runs", "user_input"]
