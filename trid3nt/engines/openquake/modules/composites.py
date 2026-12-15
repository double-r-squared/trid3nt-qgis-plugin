"""The two composites of the wrapper: the rupture of an earthquake and the sites of a Vs30 raster, each standing for the job.ini slots and the file they name.

A composite reads the run's own values by name: the event, the nodal plane and the raster are inputs of the run, and the
records of the event are what the workflow fetched under their names. Each answers ``(slots, files)``; a file's entry
carries its ``text`` and the ``facts`` the run says of how it was made."""

from __future__ import annotations

import tempfile
from typing import Any, Mapping

from ..errors import OpenquakeError

__all__ = ["RUPTURE_FILE", "SITE_MODEL_FILE", "rupture", "sites"]

RUPTURE_FILE, SITE_MODEL_FILE = "rupture_model.xml", "site_model.csv"


def _refuse(code: str, message: str) -> OpenquakeError:
    return OpenquakeError(message, error_code=f"OPENQUAKE_{code}")


def rupture(value: Any, *, run: Mapping[str, Any]) -> tuple[Mapping[str, Any], Mapping[str, Any]]:
    """Rupture({event_id, plane, solution}): the rupture of a ComCat event from its published products.

    The record of the event's origin is ``run['origin']``. Where the run holds the event's finite-fault model
    (``run['finite_fault']``) the rupture is its multi-planar surface, a ``rupture_model_file``; else the moment tensor
    (``run['moment_tensor']``) on the stated plane is the engine's ``rupture_dict``."""
    from ..authoring.rupture import finite_fault_rupture, moment_tensor_rupture

    if not isinstance(value, Mapping) or not value.get("event_id"):
        raise _refuse("RUPTURE_UNSTATED", "Rupture takes a mapping {event_id, plane, solution}: state event_id, the ComCat event whose products build the rupture.")
    origin = run.get("origin")
    if not isinstance(origin, Mapping):
        raise _refuse("RUPTURE_UNSTATED", f"the origin of event {value['event_id']!r} was not read.")
    if isinstance(run.get("finite_fault"), Mapping):
        document, facts = finite_fault_rupture(run["finite_fault"], origin)
        return {"rupture_model_file": RUPTURE_FILE}, {RUPTURE_FILE: {"text": document, "facts": {**facts, "event_id": value["event_id"], "product": "finite_fault"}}}
    plane, facts = moment_tensor_rupture(run.get("moment_tensor") or {}, origin, solution=value.get("solution"), plane=value.get("plane"))
    return {"rupture_dict": plane}, {"rupture_dict": {"facts": {**facts, "event_id": value["event_id"], "product": "moment_tensor"}}}


def sites(value: Any, *, run: Mapping[str, Any]) -> tuple[Mapping[str, Any], Mapping[str, Any]]:
    """Sites({vs30, extent, domain}): a site at every cell of ground of the Vs30 raster inside the extent, and inside the domain where one is stated, as ``site_model.csv``."""
    from trid3nt.routines._hydrology_common import _stage_uri_local

    from ..authoring.site_model import site_model_csv

    if not isinstance(value, Mapping) or value.get("vs30") is None or value.get("extent") is None:
        raise _refuse("SITES_UNSTATED", "Sites takes a mapping {vs30, extent, domain}: state the Vs30 raster and the extent whose ground is made into sites.")
    box = tuple(getattr(value["extent"], "bbox", value["extent"]))
    polygon = getattr(value.get("domain"), "geometry", None)
    raster = getattr(value["vs30"], "uri", value["vs30"])
    with tempfile.TemporaryDirectory(prefix="openquake-vs30-") as scratch:
        text, counts = site_model_csv(_stage_uri_local(str(raster), scratch, "vs30"), box, polygon)
    return {"site_model_file": SITE_MODEL_FILE}, {SITE_MODEL_FILE: {"text": text, "facts": {**counts, "extent": list(box), "domain": polygon is not None}}}
