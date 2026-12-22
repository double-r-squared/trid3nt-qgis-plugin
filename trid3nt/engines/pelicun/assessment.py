"""Building damage and repair costs conditional on a finished scenario's mean PGA."""

from __future__ import annotations

import csv
import json
import math
import time

from trid3nt_contracts import new_ulid

from .errors import PelicunError


def _need(code, field):
    return PelicunError(f"The assessment needs {field}.", error_code=f"PELICUN_{code}",
                        hint=f"Supply {field} for every selected building and rerun assessment.py.")


def shaking(c, run_id):
    """Read only the named case run's own completed PGA product."""
    record = next((run.record for run in reversed(list(c.runs)) if run.record.get("run_id") == run_id), {})
    uri = f"runs/{run_id}/gmf-PGA.geojson"
    if (record.get("template") == "openquake_scenario_shaking" and record.get("engine") == "openquake"
            and record.get("correct_end") is True and (record.get("stop") or {}).get("reason") == "end"
            and any(row.get("uri") == uri for row in record.get("outputs", []))):
        path = c.path(uri)
        if path.is_file():
            try:
                return json.loads(path.read_text())["features"]
            except (OSError, ValueError, KeyError, TypeError) as exc:
                raise _need("DEMAND_INVALID", "a readable PGA point layer") from exc
    raise PelicunError("No finished scenario with its PGA point layer was found.",
                       error_code="PELICUN_UPSTREAM_REQUIRED",
                       hint="Finish openquake_scenario_shaking with PGA in this case and state its run_id.")


def inventory(c, bbox):
    """Fetch and pin the NSI points for an explicit lon/lat window."""
    import pyogrio
    from trid3nt.entries import CATALOGS

    with c.bound():
        layer = CATALOGS["source"]["usace.nsi"].fn(bbox=list(bbox), purpose="Pelicun building inventory")
        return pyogrio.read_dataframe(c.path(layer.uri)).to_crs(4326)


def sample(sites, coordinates):
    """Nearest site by spherical distance, without extrapolation outside the site hull."""
    import numpy as np
    from scipy.spatial import cKDTree
    from shapely import MultiPoint, covers, points

    def sphere(xy):
        lon, lat = np.radians(xy).T
        return np.column_stack((np.cos(lat) * np.cos(lon), np.cos(lat) * np.sin(lon), np.sin(lat)))

    xy = [site["geometry"]["coordinates"][:2] for site in sites]
    props = [site["properties"] for site in sites]
    if not xy or any(p.get("measure") != "PGA" or p.get("unit") != "g" or
                     not isinstance(p.get("value"), (int, float)) or not math.isfinite(p["value"])
                     or p["value"] < 0 for p in props):
        raise _need("DEMAND_INVALID", "finite PGA in g")
    if not covers(MultiPoint(xy).convex_hull, points(coordinates)).all():
        raise _need("DEMAND_OUTSIDE", "a shaking field covering the inventory")
    _, indices = cKDTree(sphere(xy)).query(sphere(coordinates))
    return [props[i]["value"] for i in indices]


def buildings(frame, classifications, sites):
    """Join a stated selection of Hazus classifications to NSI by fd_id."""
    assets, coords = {}, {}
    for row in frame.itertuples():
        if not hasattr(row, "fd_id"):
            raise _need("INVENTORY_REQUIRED", "NSI fd_id")
        key = str(row.fd_id)
        if key not in classifications:
            continue
        labels = classifications[key]
        if key in assets or not labels.get("StructureType") or not labels.get("DesignLevel"):
            raise _need("CLASSIFICATION_REQUIRED", "unique fd_id, StructureType and DesignLevel")
        try:
            stories, cost = float(row.num_story), float(row.val_struct)
            occupancy = row.occtype.split("-")[0]
            if not occupancy or not stories.is_integer() or stories <= 0 or not math.isfinite(cost) or cost <= 0:
                raise ValueError
        except (AttributeError, TypeError, ValueError) as exc:
            raise _need("ASSET_INVALID", "NSI occtype, num_story and val_struct") from exc
        assets[key] = {k: labels[k] for k in ("StructureType", "DesignLevel", "HeightClass") if k in labels}
        assets[key].update(OccupancyClass=occupancy, NumberOfStories=int(stories), ReplacementCost=cost)
        coords[key] = [row.geometry.x, row.geometry.y]
    if not assets or assets.keys() != classifications.keys():
        raise _need("INVENTORY_REQUIRED", "selected NSI fd_id values within the requested bbox")
    demands = dict(zip(assets, sample(sites, list(coords.values())), strict=True))
    return assets, coords, demands


def products(assets, coords, demands, rows):
    from trid3nt.render.charts import build_chart_payload
    from trid3nt.render.formats import Chart, Deliverable, Vector

    features, costs = [], {}
    for row in rows:
        key = row["fd_id"]
        states = {f"DS{i}": float(row[f"DS{i}"]) for i in range(6)}
        cost = float(row["Cost"])
        if (key not in assets or key in costs or not math.isfinite(cost) or cost < 0
                or not math.isclose(sum(states.values()), 1) or min(states.values()) < 0):
            raise _need("LOSS_SAMPLE_INCOMPLETE", "one valid damage distribution and repair cost per asset")
        costs[key] = cost
        features.append({"type": "Feature", "geometry": {"type": "Point", "coordinates": coords[key]},
                         "properties": {"fd_id": key, **assets[key], "PGA_g": demands[key], **states, "Cost": cost}})
    if assets.keys() != costs.keys():
        raise _need("LOSS_SAMPLE_INCOMPLETE", "repair costs for all selected assets")
    chart = build_chart_payload(
        title="Expected repair cost", caption=f"Total for {len(costs)} selected NSI buildings at mean scenario PGA.",
        vega_lite_spec={"data": {"values": [{"loss": "Repair", "USD": math.fsum(costs.values())}]},
                        "mark": "bar", "encoding": {"x": {"field": "loss", "type": "nominal"},
                                                   "y": {"field": "USD", "type": "quantitative"}}})
    return [Deliverable(product=Vector(features={"type": "FeatureCollection", "features": features},
                                       stem="damage", units="USD"), caption="Building damage and repair cost",
                        style={"kind": "reference", "geometry": "point"}),
            Deliverable(product=Chart(payload=chart), caption="Aggregate repair cost")]


def _check(directory, *, inputs, **kwargs):
    if {item["dest"] for item in inputs} != {"asset.json", "demand.csv"}:
        raise _need("INPUT_UNSTAGED", "the staged inventory and PGA sample")


async def _solve(run_id, assets, demands):
    from trid3nt.solver.solver import dispatch_and_wait
    from trid3nt.solver.staging import new_rundir, stage_run
    from trid3nt.settings import setting

    work = new_rundir(run_id, stem="pelicun")
    (work / "asset.json").write_text(json.dumps({"Buildings": assets}, allow_nan=False))
    with (work / "demand.csv").open("w", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["fd_id", "PGA"])
        writer.writerows(demands.items())
    losses = "pelicun_losses.csv"
    staged = await stage_run(work, run_id, module="pelicun", steering="asset.json", results=[losses],
                             outputs=[losses, "pelicun_metrics.json", "pelicun.log"], mesh_inputs=[],
                             prefix="pelicun", sheet={}, server_facts={}, result_basename=losses, check=_check,
                             case={"module": "pelicun", "asset": "asset.json", "demand": "demand.csv"})
    result, _ = await dispatch_and_wait(solver="pelicun", manifest_uri=staged["manifest_uri"],
                                        cores=setting("CONTAINER_CORES"), module="pelicun",
                                        label="assessment", run_id=run_id)
    if result is None or result.status != "complete":
        raise PelicunError("Pelicun did not complete.", error_code=getattr(result, "error_code", None),
                           hint=getattr(result, "error_message", None) or "Check the staged Hazus classifications.")


def assess(c, *, run_id, bbox, classifications):
    """Run a separate Hazus IM assessment for the selected NSI buildings."""
    from trid3nt.render.formats import publish
    from trid3nt.runtime import journal
    from trid3nt.workspace.model import Result
    from trid3nt.workspace.runner import blocking
    from trid3nt.workspace.runs import logging_run

    start = time.monotonic()
    sites = shaking(c, run_id)
    assets, coords, demands = buildings(inventory(c, bbox), classifications, sites)
    identifier = new_ulid()
    with c.bound(), logging_run(identifier):
        blocking(lambda: _solve(identifier, assets, demands))
        c.lock.save()
        with c.path(f"runs/{identifier}/pelicun_losses.csv").open(newline="") as stream:
            items = products(assets, coords, demands, csv.DictReader(stream))
        token = journal.bind_outputs()
        try:
            published = blocking(lambda: publish(run_id=identifier, engine="pelicun", name="assessment", items=items))
        finally:
            outputs = journal.drain_outputs(token)
        record = journal.build_record(
            run_id=identifier, engine="pelicun", module="pelicun", template="assessment", case=c.name,
            inputs={"run_id": {"value": run_id, "source": "openquake_scenario_shaking"},
                    "bbox": {"value": bbox, "source": "usace.nsi"},
                    "classifications": {"value": classifications, "source": "assessment.py"}},
            result=published.layers[0], wall_seconds=time.monotonic() - start,
            origin=journal.run_origin(live_session=False), correct_end=True, outputs=outputs,
            notes=["Nearest-site mean PGA in g. Hazus IM damage and expected repair cost in USD."])
        journal.append_record(record)
        return Result(identifier, published.layers[0], c.runs[identifier].record, c.root)
