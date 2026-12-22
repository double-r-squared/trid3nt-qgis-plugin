"""Routing-step flood totals from the report and system hydrographs from the binary output."""

from __future__ import annotations

import asyncio
import math
import tempfile
from datetime import datetime
from pathlib import Path

from ..authoring import coordinates, tables
from ..errors import SwmmError


def flooding(report, points, metric):
    """SWMM omits dry nodes from its summary, and prints an explicit sentence for an entirely dry network."""
    _, marker, summary = report.partition("Node Flooding Summary")
    totals = {}
    try:
        if not marker:
            raise ValueError
        body = summary.split("*****\n", 1)[-1].strip()
        if not body.startswith("No nodes were flooded."):
            heading, divider, data = body.partition("hr:min")
            if not divider or "Flooded" not in heading:
                raise ValueError
            for line in data.splitlines()[2:]:
                if not line.strip():
                    break
                node, hours, _, _, _, volume, *_ = line.split()
                if node not in points or node in totals or not all(math.isfinite(float(v)) for v in (hours, volume)):
                    raise ValueError
                totals[node] = (float(hours), float(volume))
            if not totals:
                raise ValueError
    except ValueError as exc:
        raise SwmmError("Require a complete Node Flooding Summary in swmm.rpt. Check REPORT_FLOWSTATS.",
                        error_code="SWMM_FLOOD_SUMMARY_UNREAD") from exc
    features = []
    for node, xy in points.items():
        hours, volume = totals.get(node, (0.0, 0.0))
        features.append({"type": "Feature", "geometry": {"type": "Point", "coordinates": xy},
                         "properties": {"node": node, "hours_flooded": hours, "flood_volume": volume,
                                        "volume_unit": "million litres" if metric else "million US gallons"}})
    return {"type": "FeatureCollection", "features": features}


def products(report, binary, points, captions):
    from swmm.toolkit import output
    from swmm.toolkit.shared_enum import FlowUnits, SystemAttribute, Time

    from trid3nt.render.charts import build_chart_payload
    from trid3nt.render.formats import Chart, Deliverable, Vector

    handle = output.init()
    try:
        output.open(handle, str(binary))
        system, flow, *_ = output.get_units(handle)
        end = output.get_times(handle, Time.NUM_PERIODS) - 1
        if end < 0:
            raise ValueError
        dates = [datetime(*output.decode_date(d)[:6]).isoformat() for d in output.get_date_series(handle, 0, end)]
        series = {key: output.get_system_series(handle, attr, 0, end)
                  for key, attr in (("runoff", SystemAttribute.RUNOFF_FLOW), ("outflow", SystemAttribute.OUTFALL_FLOWS))}
    except (ValueError, RuntimeError) as exc:
        raise SwmmError("Supply a complete swmm.out with reporting periods.", error_code="SWMM_BINARY_UNREAD") from exc
    finally:
        output.close(handle)
    features = flooding(report, points, system == 1)
    items = [Deliverable(product=Vector(features=features, stem="node-flooding"), caption=captions["flooding"],
                         style={"kind": "reference", "geometry": "point"})]
    for key, flows in series.items():
        values = [{"time": date, "flow": value} for date, value in zip(dates, flows, strict=True)]
        payload = build_chart_payload(
            vega_lite_spec={"data": {"values": values}, "mark": "line",
                            "encoding": {"x": {"field": "time", "type": "temporal", "title": "SWMM time"},
                                         "y": {"field": "flow", "type": "quantitative", "title": FlowUnits(flow).name}}},
            title=captions[key], caption=f"System {key} at the network's report step.")
        items.append(Deliverable(product=Chart(payload=payload), caption=captions[key]))
    return items


async def publish_outputs(deck, name, captions):
    from trid3nt.render.formats import publish
    from trid3nt.sources.cache import read_object_bytes_s3
    from trid3nt.store import objects as storage

    def read():
        inp = next(row["gs_uri"] for row in deck.staged["inputs"] if row["dest"] == "run.inp")
        points = coordinates(tables(read_object_bytes_s3(inp).decode()), deck.state.inputs["epsg"].value)
        prefix = f"s3://{storage.runs_bucket()}/{deck.run_id}"
        report = read_object_bytes_s3(f"{prefix}/swmm.rpt").decode("latin1").replace("\r\n", "\n")
        with tempfile.TemporaryDirectory() as folder:
            binary = Path(folder) / "swmm.out"
            binary.write_bytes(read_object_bytes_s3(f"{prefix}/swmm.out"))
            return products(report, binary, points, captions)

    published = await publish(run_id=deck.run_id, engine="swmm", name=name, items=await asyncio.to_thread(read))
    return published.layers[0]
