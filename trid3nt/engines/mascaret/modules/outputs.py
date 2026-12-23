"""Peak water level and discharge at every computational section, the longitudinal profile and the hydrographs."""

from __future__ import annotations

import asyncio
from collections import defaultdict

from .. import authoring


def points(names, rows, at):
    """One point per computational section: its bed, its peaks and when the discharge peaked."""
    column = {name: 3 + names.index(name) for name in ("ZREF", "Z", "Q", "Y")}
    by_section = defaultdict(list)
    for row in rows:
        by_section[row[1]].append(row)
    sections = sorted(by_section)
    where = at([by_section[number][0][2] for number in sections])
    features = []
    for number, xy in zip(sections, where, strict=True):
        series = by_section[number]
        peak = max(series, key=lambda row: row[column["Q"]])
        features.append({"type": "Feature", "geometry": {"type": "Point", "coordinates": xy},
                         "properties": {"abscissa_m": series[0][2], "bed_elevation_m": series[0][column["ZREF"]],
                                        "peak_water_level_m": max(r[column["Z"]] for r in series),
                                        "peak_depth_m": max(r[column["Y"]] for r in series),
                                        "peak_discharge_m3s": peak[column["Q"]], "peak_discharge_at_s": peak[0]}})
    return {"type": "FeatureCollection", "features": features}, by_section


def products(opt_text, at, captions):
    from trid3nt.render.charts import build_chart_payload
    from trid3nt.render.formats import Chart, Deliverable, Vector

    names, rows = authoring.results(opt_text)
    features, by_section = points(names, rows, at)
    sections = sorted(by_section)
    chosen = sorted({sections[round(i * (len(sections) - 1) / 4)] for i in range(5)})
    profile = [{"abscissa_km": f["properties"]["abscissa_m"] / 1000, "line": label, "elevation_m": f["properties"][key]}
               for f in features["features"] for label, key in (("bed", "bed_elevation_m"), ("peak water level", "peak_water_level_m"))]
    peaks = [{"abscissa_km": f["properties"]["abscissa_m"] / 1000, "peak_discharge_m3s": f["properties"]["peak_discharge_m3s"]}
             for f in features["features"]]
    flow = 3 + names.index("Q")
    hydrographs = [{"hours": row[0] / 3600, "discharge_m3s": row[flow], "section": f"{by_section[number][0][2] / 1000:g} km"}
                   for number in chosen for row in by_section[number]]
    charts = (
        ("profile", profile, {"x": {"field": "abscissa_km", "type": "quantitative", "title": "Distance along the reach (km)"},
                              "y": {"field": "elevation_m", "type": "quantitative", "title": "Elevation (m)", "scale": {"zero": False}},
                              "color": {"field": "line", "type": "nominal", "title": ""}}),
        ("attenuation", peaks, {"x": {"field": "abscissa_km", "type": "quantitative", "title": "Distance along the reach (km)"},
                                "y": {"field": "peak_discharge_m3s", "type": "quantitative", "title": "Peak discharge (m3/s)"}}),
        ("hydrographs", hydrographs, {"x": {"field": "hours", "type": "quantitative", "title": "Time (h)"},
                                      "y": {"field": "discharge_m3s", "type": "quantitative", "title": "Discharge (m3/s)"},
                                      "color": {"field": "section", "type": "nominal", "title": "Section", "sort": None}}))
    items = [Deliverable(product=Vector(features=features, stem="reach-peaks"), caption=captions["peaks"],
                         style={"kind": "reference", "geometry": "point"})]
    for key, values, encoding in charts:
        payload = build_chart_payload(vega_lite_spec={"data": {"values": values}, "mark": "line", "encoding": encoding},
                                      title=captions[key], caption=captions[key])
        items.append(Deliverable(product=Chart(payload=payload), caption=captions[key]))
    return items


async def publish_outputs(deck, name, captions):
    from trid3nt.render.formats import publish
    from trid3nt.sources.cache import read_object_bytes_s3
    from trid3nt.store import objects as storage

    def read():
        staged = {row["dest"]: row["gs_uri"] for row in deck.staged["inputs"]}
        reach = authoring.geometry(read_object_bytes_s3(staged[authoring.GEOMETRY]).decode("latin-1"))
        at = authoring.place(deck.state.inputs["reach"].value, reach)
        text = read_object_bytes_s3(f"s3://{storage.runs_bucket()}/{deck.run_id}/{authoring.RESULT}").decode("latin-1")
        return products(text, at, captions)

    published = await publish(run_id=deck.run_id, engine="mascaret", name=name, items=await asyncio.to_thread(read))
    return published.layers[0]
