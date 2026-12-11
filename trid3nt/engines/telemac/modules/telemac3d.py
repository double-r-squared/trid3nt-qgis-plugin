"""The TELEMAC-3D wrapper: its dictionary, its composites, and its outputs.

The VERTICAL GRID and the COLUMN read the same three numbers through the same planner, so the
thermocline thickness the Fortran writes and the layer thickness the grid achieves agree.
"""

from __future__ import annotations

from types import MappingProxyType
from typing import Any, Mapping

from trid3nt.runtime import DeclarativeError

from ..authoring.atmosphere import (ATMOSPHERE_READS, Atmosphere,
                                     expand_atmosphere)
from .coupling import couples
from ....runtime.module import Output
from trid3nt.runtime.module import MOMENT

from .module import ORIGIN_OF_TIME, USER_FORTRAN_DIR, TelemacModule
from .outputs import PRIMITIVES, read_column

__all__ = ["T3D", "Atmosphere", "Column", "MODULE_OUTPUT", "USER_FORTRAN_DIR",
           "VerticalGridUnresolved", "VerticalGrid", "Wind", "plan_vertical_grid"]

# A signed component reads about zero, so its ramp diverges.
_SIGNED = {"kind": "mesh", "ramp": "rdbu", "units": "m/s", "center": 0.0}

_COMPANION = "ED_RESULT_FILE"

# What the module writes, by VARIABLES FOR 3D GRAPHIC PRINTOUTS mnemonic. A 3D variable is read on one plane, bottom first; ``TA`` is the tracer row, one per NAMES OF TRACERS entry. ``H`` and ``B`` are the 2D companion's own, by VARIABLES FOR 2D GRAPHIC PRINTOUTS mnemonic, read from the file 2D RESULT FILE names.
MODULE_OUTPUT: Mapping[str, Output] = MappingProxyType({
    "Z": Output("ELEVATION Z", "m",
                style={"kind": "mesh", "ramp": "blues", "units": "m"}),
    "U": Output("VELOCITY U", "m/s", style=_SIGNED),
    "V": Output("VELOCITY V", "m/s", style=_SIGNED),
    "W": Output("VELOCITY W", "m/s", style=_SIGNED),
    "TA": Output("TRACER", "", style={"kind": "mesh", "ramp": "viridis"}),
    "H": Output("WATER DEPTH", "m", file=_COMPANION,
                style={"kind": "mesh", "ramp": "ylgnbu", "units": "m", "floor": 0}),
    "B": Output("BOTTOM", "m", file=_COMPANION, varies=False,
                style={"kind": "mesh", "ramp": "terrain", "units": "m"}),
})


class VerticalGridUnresolved(DeclarativeError):
    """No admissible sigma grid can hold the column this run declares."""

    error_code = "TELEMAC3D_VERTICAL_UNRESOLVED"


_CONDI_SOURCE = f"{USER_FORTRAN_DIR}/user_condi3d_trac.f"

# Bottom stretching coefficient, held fixed: a thermocline is a surface feature, so freedom goes to the surface coefficient with mild bed clustering.
_STRETCH_BOTTOM = 1.0
# Numerical ceiling on the surface coefficient; past it the tanh saturates and the top layers collapse to millimetres.
_STRETCH_SURFACE_MAX = 8.0
# Ceiling on the adjacent-layer thickness ratio: faster growth makes vertical advection and diffusion inconsistent, so such a stretch refuses.
_STRETCH_MAX_GROWTH = 2.0
# The near-surface layer must be no thicker than this fraction of the thermocline depth, else the epilimnion is one node.
_DZ_FRACTION = 0.5

# Sigma transformations at INDEX 96 of the dictionary: 1 = uniform planes, 4 = sigma with a zoom factor; only 4 reads MESH STRETCHING COEFFICIENTS.
_UNIFORM_SIGMA, _ZOOMED_SIGMA = 1, 4


def _sigma_planes(nplan: int, dl: float, du: float) -> Any:
    """The plane distribution ``condim.f`` builds, bed(0) -> free surface(1).

    Both coefficients at zero is the uniform sigma the solver falls back to.
    """
    import numpy as np

    # ``ZSTAR(k) = (TANH((DL+DU)*s - DL) + TANH(DL)) / (TANH(DL) + TANH(DU))``
    # over ``s = (k-1)/(NPLAN-1)``.
    s = np.arange(int(nplan), dtype=float) / max(int(nplan) - 1, 1)
    if dl <= 0.0 and du <= 0.0:
        return s
    return (np.tanh((dl + du) * s - dl) + np.tanh(dl)) / (np.tanh(dl) + np.tanh(du))


def _stretch_stats(nplan: int, dl: float, du: float,
                   depth_m: float) -> tuple[float, float]:
    import numpy as np

    dz = np.diff(_sigma_planes(nplan, dl, du)) * float(depth_m)
    growth = float(np.max(dz[:-1] / dz[1:])) if dz.size > 1 else 1.0
    return float(dz[-1]), growth


def _min_surface_coef(nplan: int, depth_m: float, dz_target_m: float) -> float | None:
    """The smallest surface coefficient reaching ``dz_target_m``, or ``None``.

    Near-surface thickness falls monotonically with it, so bisection is exact.
    """
    lo, hi = 0.0, _STRETCH_SURFACE_MAX
    if _stretch_stats(nplan, _STRETCH_BOTTOM, hi, depth_m)[0] > dz_target_m:
        return None
    for _ in range(60):
        mid = 0.5 * (lo + hi)
        if _stretch_stats(nplan, _STRETCH_BOTTOM, mid, depth_m)[0] <= dz_target_m:
            hi = mid
        else:
            lo = mid
    return hi


def _min_planes_for(depth_m: float, thermocline_depth_m: float,
                    cap: int = 200) -> int:
    target = _DZ_FRACTION * float(thermocline_depth_m)
    for n in range(5, cap + 1):
        if float(depth_m) / (n - 1) <= target:
            return n
        du = _min_surface_coef(n, depth_m, target)
        if du is not None and _stretch_stats(
                n, _STRETCH_BOTTOM, du, depth_m)[1] <= _STRETCH_MAX_GROWTH:
            return n
    return cap


def plan_vertical_grid(nplan: int, max_depth_m: float,
                       thermocline_depth_m: float) -> dict[str, Any]:
    """The vertical discretisation that can hold the declared column, or refuse.

    A uniform sigma gives a deep lake a one-node epilimnion; transformation 4 clusters planes with the
    GOTM tanh stretch, reproduced here. Returns the keyword pair, the achieved near-surface layer, and the thermocline thickness the initial condition uses.
    """
    nplan = int(nplan)
    depth = float(max_depth_m)
    thermocline = float(thermocline_depth_m)
    uniform = depth / max(nplan - 1, 1)
    target = _DZ_FRACTION * thermocline

    if uniform <= target:
        dl = du = 0.0
        transformation = _UNIFORM_SIGMA
        dz_surface, growth = uniform, 1.0
    else:
        dl, du = _STRETCH_BOTTOM, _min_surface_coef(nplan, depth, target)
        dz_surface, growth = ((0.0, float("inf")) if du is None
                              else _stretch_stats(nplan, dl, du, depth))
        if du is None or growth > _STRETCH_MAX_GROWTH:
            raise VerticalGridUnresolved(
                f"{nplan} horizontal levels cannot resolve a {thermocline:g} m "
                f"thermocline over a {depth:.1f} m column: uniform sigma gives a "
                f"{uniform:.1f} m near-surface layer (target <= {target:g} m), and "
                "the surface zooming that would reach it needs a layer-growth "
                f"ratio of {growth:.2f} (limit {_STRETCH_MAX_GROWTH:g}). Raise "
                f"nplan to at least {_min_planes_for(depth, thermocline)}, or "
                "model a shallower domain or a thicker thermocline.")
        transformation = _ZOOMED_SIGMA
    return {
        "mesh_transformation": transformation,
        "mesh_stretching_coefficients": ([round(dl, 4), round(du, 4)]
                                         if transformation == _ZOOMED_SIGMA
                                         else None),
        "dz_surface_m": round(dz_surface, 3),
        "dz_uniform_m": round(uniform, 3),
        "layer_growth_ratio": round(growth, 3),
        "thermocline_delta_m": round(2.0 * dz_surface, 3),
        "label": (
            f"{nplan} sigma planes, near-surface layer {dz_surface:.2f} m over the "
            f"{depth:.1f} m deep column"
            + ("" if transformation == _UNIFORM_SIGMA else
               f" (surface-zoomed sigma, stretching {dl:g}/{du:.2f}; uniform sigma "
               f"would have been {uniform:.1f} m)")
            + f"; thermocline declared {2.0 * dz_surface:.2f} m thick"),
    }


def VerticalGrid(*, thermocline_depth_m: Any) -> Mapping[str, Any]:  # noqa: N802
    """The sigma grid, as the three numbers that decide it: level count, deepest node, thermocline."""
    return MappingProxyType({"levels": "NUMBER_OF_HORIZONTAL_LEVELS",
                             "settled": "settled",
                             "thermocline_depth_m": thermocline_depth_m})


def _vertical_grid(value: Mapping[str, Any]) -> tuple[Mapping[str, Any],
                                                      Mapping[str, Any]]:
    """The planned grid -> the transformation keyword and its coefficients.

    Uniform sigma is the dictionary's own, so a run needing none states nothing.
    """
    plan = plan_vertical_grid(int(value["levels"]),
                              float(value["settled"]["max_depth_m"]),
                              float(value["thermocline_depth_m"]))
    if plan["mesh_transformation"] == _UNIFORM_SIGMA:
        return ({}, {})
    return ({"MESH_TRANSFORMATION": plan["mesh_transformation"],
             "MESH_STRETCHING_COEFFICIENTS": [
                 float(c) for c in plan["mesh_stretching_coefficients"]]}, {})


def Column(*, thermocline_depth_m: Any, warm_c: Any,  # noqa: N802
           cold_c: Any) -> Mapping[str, Any]:
    """The water column this run opens with: warm over cold, joined at a depth under the free surface."""
    return MappingProxyType({"levels": "NUMBER_OF_HORIZONTAL_LEVELS",
                             "settled": "settled",
                             "thermocline_depth_m": thermocline_depth_m,
                             "warm_c": warm_c, "cold_c": cold_c})


def _column(value: Mapping[str, Any]) -> tuple[Mapping[str, Any],
                                               Mapping[str, Any]]:
    """The declared column -> the initial-condition hook the engine compiles.

    No keyword carries a non-uniform initial tracer field; the hook does.
    """
    plan = plan_vertical_grid(int(value["levels"]),
                              float(value["settled"]["max_depth_m"]),
                              float(value["thermocline_depth_m"]))
    return ({"FORTRAN_FILE": USER_FORTRAN_DIR},
            {_CONDI_SOURCE: _condi_thermocline(
                float(value["thermocline_depth_m"]), float(value["warm_c"]),
                float(value["cold_c"]), float(plan["thermocline_delta_m"]),
                float(value["settled"]["level_m"]))})


_CONDI_HEAD = """!                   ****************************
                    SUBROUTINE USER_CONDI3D_TRAC
!                   ****************************
      USE BIEF
      USE INTERFACE_TELEMAC3D, EX_USER_CONDI3D_TRAC => USER_CONDI3D_TRAC
      USE DECLARATIONS_TELEMAC3D
      IMPLICIT NONE
      INTEGER I3
      DOUBLE PRECISION DPTH
"""
_CONDI_TAIL = """      RETURN
      END
"""


def _condi_thermocline(depth_m: float, warm_c: float, cold_c: float,
                       delta_m: float, surface_m: float) -> str:
    """A warm epilimnion over a cold hypolimnion, joined by a tanh thermocline.

    ``T = Tc + (Tw - Tc) * 0.5 * (1 - TANH((DPTH - DTHERM)/DELTA))``.
    """
    # The tanh resolves when DELTA is at least twice the near-surface layer, so ``delta_m`` comes from the grid plan; ``Z`` is on the free surface's datum, so depth is ``ZS - Z``.
    return (_CONDI_HEAD
            + "      DO I3=1,NPOIN3\n"
            + f"        DPTH={surface_m:.4f}D0-Z(I3)\n"
            + f"        TA%ADR(1)%P%R(I3)={cold_c:.4f}D0+"
              f"({warm_c - cold_c:.4f}D0)*0.5D0*\n"
            + f"     &    (1.D0-TANH((DPTH-{depth_m:.4f}D0)/{delta_m:.4f}D0))\n"
            + "      ENDDO\n" + _CONDI_TAIL)


def Wind(*, speed_mps: Any, from_deg: Any) -> Mapping[str, Any]:  # noqa: N802
    """A steady wind, stated as where it blows FROM."""
    return MappingProxyType({"speed_mps": speed_mps, "from_deg": from_deg})


def _wind(value: Mapping[str, Any]) -> tuple[Mapping[str, Any], Mapping[str, Any]]:
    """A from-direction -> the velocity components the engine reads.

    Meteorological FROM, engine TOWARD, in the mesh's frame.
    """
    import math

    if not value["speed_mps"]:
        # A wind of no speed states no wind block.
        return ({}, {})
    speed = float(value["speed_mps"])
    theta = math.radians(float(value["from_deg"]))
    return ({"WIND": True,
             "WIND_VELOCITY_ALONG_X": -speed * math.sin(theta),
             "WIND_VELOCITY_ALONG_Y": -speed * math.cos(theta)}, {})


T3D = TelemacModule("telemac3d")
T3D.MODULE_OUTPUT = MODULE_OUTPUT
T3D.RESULT_KEYWORD = "RD_RESULT_FILE"
T3D.RESULT_FILES = ("ED_RESULT_FILE",)
# The hydrodynamic clock is one keyword: the window itself.
T3D.CLOCK = ("DURATION",)
T3D.PRINTOUTS = "VARIABLES_FOR_3D_GRAPHIC_PRINTOUTS"
T3D.CADENCE = "GRAPHIC_PRINTOUT_PERIOD"
T3D.TRACER = "TA"
T3D.ARMS = MappingProxyType({
    "WIND_VELOCITY_ALONG_X": "WIND", "WIND_VELOCITY_ALONG_Y": "WIND",
    "RAIN_OR_EVAPORATION_IN_MM_PER_DAY": "RAIN_OR_EVAPORATION"})
T3D.composites(reads={
    "vertical_grid": ("levels", "settled", "thermocline_depth_m"),
    "column": ("levels", "settled", "thermocline_depth_m", "warm_c", "cold_c"),
    "wind": ("speed_mps", "from_deg"), "atmosphere": ATMOSPHERE_READS},
               vertical_grid=_vertical_grid, column=_column, wind=_wind,
               atmosphere=expand_atmosphere,
               coupling=couples(water_column=True))
T3D.reads(**PRIMITIVES, column=read_column)
T3D.FILLED_BY = MappingProxyType({MOMENT: ORIGIN_OF_TIME})
