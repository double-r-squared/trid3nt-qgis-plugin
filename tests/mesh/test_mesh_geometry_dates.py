"""A vector file a mesh op reads may carry a date-typed column (a fetched flowline's dates): it reads as GeoJSON."""

from __future__ import annotations

import json

from trid3nt.tools.mesh.inputs import op_geometry


def test_a_date_column_reads_back_as_its_iso_text(tmp_path):
    import geopandas as gpd
    import pandas as pd
    from shapely.geometry import LineString

    path = tmp_path / "rivers.fgb"
    gpd.GeoDataFrame({"loaddate": [pd.Timestamp("2020-01-02T03:04:05")]},
                     geometry=[LineString([(0, 0), (1, 1)])], crs=4326).to_file(path, driver="FlatGeobuf")

    doc = op_geometry(str(path))

    assert doc["features"][0]["properties"]["loaddate"].startswith("2020-01-02T03:04:05")
    json.dumps(doc)
