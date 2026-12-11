"""SYNTHETIC OFFLINE verification of canary spatial prerequisites."""

import math
from pathlib import Path

import pytest

if not (Path(__file__).resolve().parents[2] / "dev").is_dir():
    pytest.skip("dev/ is absent", allow_module_level=True)






def test_survey_hull_merge_and_clip(tmp_path):
    import geopandas as gpd
    from shapely.geometry import box, Point
    from dev.testing.spatial_steps import clip_vector, convex_hull, extract_survey, merge_vectors

    def write(name, shapes, parts):
        path = tmp_path / f"{name}.gpkg"
        gpd.GeoDataFrame({"part": parts}, geometry=shapes, crs="EPSG:4326").to_file(path, driver="GPKG")
        return str(path)
    a = write("a", [box(0, 0, 1, 1), Point(5, 5)], ["survey", "sounding"])
    b = write("b", [box(2, 0, 3, 1)], ["survey"])
    water = write("water", [box(-1, -1, 4, 2)], ["water"])
    first = extract_survey(a, output=tmp_path / "a-survey.gpkg")
    second = extract_survey(b, output=tmp_path / "b-survey.gpkg")
    merged = merge_vectors([first, second], output=tmp_path / "merged.gpkg")
    hull = convex_hull(merged, output=tmp_path / "hull.gpkg")
    result = clip_vector(water, hull, output=tmp_path / "clipped.gpkg")
    assert gpd.read_file(result["uri"]).geometry.iloc[0].equals(box(0, 0, 3, 1))

