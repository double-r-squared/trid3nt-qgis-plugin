"""The rupture a run solves, built from an earthquake's own published products.

A finite-fault model states the rupture's surface: each subfault is a planar quadrilateral, and the set is the one
multi-planar rupture the engine reads as ``rupture_model_file``. A moment-tensor solution states a magnitude and two
nodal planes and no extent: the engine builds the plane around the stated hypocentre with its own scaling, so the
rupture is the engine's ``rupture_dict``. Which nodal plane ruptured is the one thing the tensor does not say, so it is
stated and never chosen here.
"""

from __future__ import annotations

import math
from typing import Any, Mapping

from ..errors import OpenquakeError

__all__ = ["finite_fault_rupture", "mean_rake", "moment_magnitude", "moment_tensor_rupture"]


def _refuse(code: str, message: str) -> OpenquakeError:
    return OpenquakeError(message, error_code=f"OPENQUAKE_{code}")


def mean_rake(subfaults: list[Mapping[str, Any]]) -> float:
    """The slip-weighted mean of the subfaults' rakes, in degrees from -180 to 180.

    A rake is an angle, so the mean is the direction of the slip-weighted sum of unit vectors."""
    east = sum(float(s["slip_m"]) * math.cos(math.radians(float(s["rake"]))) for s in subfaults)
    north = sum(float(s["slip_m"]) * math.sin(math.radians(float(s["rake"]))) for s in subfaults)
    if east == 0.0 and north == 0.0:
        raise _refuse("FINITE_FAULT_NO_SLIP", "the finite-fault model's subfaults carry no net slip, so no rake follows from them.")
    return math.degrees(math.atan2(north, east))


def moment_magnitude(scalar_moment_nm: float) -> float:
    """Mw from the scalar moment in N m: the IASPEI definition, Mw = 2/3 (log10 M0 - 9.1)."""
    if not scalar_moment_nm > 0:
        raise _refuse("MOMENT_TENSOR_MOMENT", f"the scalar moment {scalar_moment_nm!r} is no moment.")
    return 2.0 / 3.0 * (math.log10(scalar_moment_nm) - 9.1)


def _corners(sub: Mapping[str, Any]) -> dict[str, tuple[float, float, float]]:
    """One subfault -> its four corners, each (lon, lat, depth_km).

    The record states the subfault's centre; the plane runs ``length_km`` along strike and ``width_km`` down dip, dipping to
    the right of the strike, as the engine reads a surface by its top edge's left and right ends."""
    from pyproj import Geod

    geod = Geod(ellps="WGS84")
    strike, dip = float(sub["strike"]), float(sub["dip"])
    half_length, half_width = float(sub["length_km"]) * 500.0, float(sub["width_km"]) * 500.0
    run_horizontal, run_vertical = half_width * math.cos(math.radians(dip)), half_width * math.sin(math.radians(dip))
    centre_depth = float(sub["depth_km"])
    top, bottom = centre_depth - run_vertical / 1000.0, centre_depth + run_vertical / 1000.0
    if top < 0.0:
        raise _refuse("FINITE_FAULT_SURFACE", f"the subfault centred at {centre_depth:g} km reaches {top:.2f} km, above the ground surface.")
    lon, lat = float(sub["longitude"]), float(sub["latitude"])
    down_dip = (strike + 90.0) % 360.0
    found: dict[str, tuple[float, float, float]] = {}
    for edge, sign, depth in (("top", -1.0, top), ("bottom", 1.0, bottom)):
        edge_lon, edge_lat, _ = geod.fwd(lon, lat, down_dip, sign * run_horizontal)
        for side, direction in (("Left", strike + 180.0), ("Right", strike)):
            x, y, _ = geod.fwd(edge_lon, edge_lat, direction % 360.0, half_length)
            found[f"{edge}{side}"] = (x, y, depth)
    return found


def _corner(tag: str, point: tuple[float, float, float]) -> str:
    return f'<{tag} lon="{point[0]:.6f}" lat="{point[1]:.6f}" depth="{point[2]:.4f}"/>'


def finite_fault_rupture(record: Mapping[str, Any], origin: Mapping[str, Any]) -> tuple[str, dict[str, Any]]:
    """The record ``usgs.comcat.finite_fault`` returns and the event's origin -> the multi-planar rupture file the engine reads and the facts it was built from.

    Each subfault is one planar surface; the rupture is the model's own magnitude at the slip-weighted rake, with the
    catalogue hypocentre."""
    subfaults = record.get("subfaults") if isinstance(record, Mapping) else None
    if not isinstance(subfaults, (list, tuple)) or not subfaults:
        raise _refuse("FINITE_FAULT_UNSTATED", "the finite-fault record holds no subfault.")
    try:
        planes = [_corners(sub) for sub in subfaults]
        rake = mean_rake(list(subfaults))
        magnitude = float(record["magnitude_mw"])
        hypocentre = (float(origin["longitude"]), float(origin["latitude"]), float(origin["depth_km"]))
    except (KeyError, TypeError, ValueError) as exc:
        raise _refuse("FINITE_FAULT_UNSTATED", f"a finite-fault subfault states no usable {exc}.") from exc
    surfaces = "\n".join(
        "        <planarSurface>\n" + "\n".join(f"            {_corner(tag, plane[key])}" for tag, key in (
            ("topLeft", "topLeft"), ("topRight", "topRight"), ("bottomLeft", "bottomLeft"), ("bottomRight", "bottomRight")))
        + "\n        </planarSurface>" for plane in planes)
    document = ('<?xml version="1.0" encoding="utf-8"?>\n<nrml xmlns="http://openquake.org/xmlns/nrml/0.5" '
                'xmlns:gml="http://www.opengis.net/gml">\n    <multiPlanesRupture>\n'
                f"        <magnitude>{magnitude:g}</magnitude>\n        <rake>{rake:.4f}</rake>\n"
                f'        <hypocenter lon="{hypocentre[0]:.6f}" lat="{hypocentre[1]:.6f}" depth="{hypocentre[2]:g}"/>\n'
                f"{surfaces}\n    </multiPlanesRupture>\n</nrml>\n")
    return document, {"magnitude_mw": magnitude, "rake": rake, "subfaults": len(planes)}


def moment_tensor_rupture(record: Mapping[str, Any], origin: Mapping[str, Any], *, solution: str | None, plane: int | None
                          ) -> tuple[dict[str, float], dict[str, Any]]:
    """The records ``usgs.comcat.moment_tensor`` and ``usgs.comcat.origin`` return -> the engine's ``rupture_dict`` and its facts.

    The hypocentre is the origin's; the magnitude is the solution's own scalar moment; strike, dip and rake are the stated
    nodal plane's. A solution unstated stands only where the event holds one."""
    held = record.get("solutions") if isinstance(record, Mapping) else None
    if not isinstance(held, (list, tuple)) or not held:
        raise _refuse("MOMENT_TENSOR_UNSTATED", "the moment-tensor record holds no solution.")
    codes = ", ".join(str(s.get("code")) for s in held)
    if solution is None:
        if len(held) != 1:
            raise _refuse("MOMENT_TENSOR_SOLUTION", f"the event holds {len(held)} moment-tensor solutions ({codes}) and none is preferred: state solution.")
        chosen = held[0]
    else:
        found = [s for s in held if s.get("code") == solution]
        if not found:
            raise _refuse("MOMENT_TENSOR_SOLUTION", f"solution {solution!r} is none the event holds: {codes}.")
        chosen = found[0]
    if plane not in (1, 2):
        raise _refuse("MOMENT_TENSOR_PLANE", f"plane {plane!r} is neither 1 nor 2: the tensor publishes both nodal planes and does not say "
                      "which ruptured, so state plane.")
    nodal = chosen["planes"][plane - 1]
    magnitude = moment_magnitude(float(chosen["scalar_moment_nm"]))
    rupture = {"lon": float(origin["longitude"]), "lat": float(origin["latitude"]), "dep": float(origin["depth_km"]),
               "mag": magnitude, "rake": float(nodal["rake"]), "strike": float(nodal["strike"]), "dip": float(nodal["dip"])}
    return rupture, {"solution": chosen.get("code"), "plane": plane, "magnitude_mw": magnitude}
