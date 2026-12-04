"""SYNTHETIC OFFLINE verification of canary spatial prerequisites."""

import math
from pathlib import Path

import pytest

if not (Path(__file__).resolve().parents[2] / "dev").is_dir():
    pytest.skip("dev/ is absent", allow_module_level=True)


def test_gdal_grid_options_match_port_huron_and_willamette():
    from dev.testing.canaries import CANARIES
    from dev.testing.spatial_steps import grid_options
    from pyproj import Transformer

    port = CANARIES["telemac_ice_cover_port_huron"].before[2].args
    expected_port = [379535.368, 384895.368, 4747399.995, 4759519.995]
    assert port["extent"] == expected_port
    assert port["resolution"] == [40, 40]
    assert port["radius"] == 9.14
    willamette = CANARIES["telemac_dye_release"].before
    box, projected, grid = willamette[:3]
    to = Transformer.from_crs("EPSG:4326", "EPSG:32610", always_xy=True)
    xs, ys = zip(*(to.transform(x, y) for x in box.args["bbox"][::2] for y in box.args["bbox"][1::2]))
    cell = CANARIES["telemac_dye_release"].args["mesh_resolution_m"]
    legacy = [float(f"{v:.10g}") for v in (math.floor(min(xs)/cell)*cell, math.ceil(max(xs)/cell)*cell,
                                              math.floor(min(ys)/cell)*cell, math.ceil(max(ys)/cell)*cell)]
    assert projected.args["crs"] == "EPSG:32610"
    assert grid.args["extent"] == legacy
    assert grid.args["resolution"] == [cell, cell]
    assert grid.args["radius"] == 22.2
    for args in (port, grid.args):
        opts = grid_options(extent=args["extent"], resolution=args["resolution"], radius=args["radius"])
        xmin, xmax, ymin, ymax = args["extent"]
        assert opts["outputBounds"] == [xmin, ymin, xmax, ymax]
        assert (opts["width"], opts["height"]) == (round((xmax-xmin)/cell) if args is grid.args else 134,
                                                    round((ymax-ymin)/cell) if args is grid.args else 303)
        assert opts["outputType"] == 6
        assert opts["zfield"] == "depth_below_datum_m"
        assert opts["where"] == "part = 'sounding'"
        assert opts["algorithm"] == (f"invdistnn:power=2.0:smoothing=0.0:radius={args['radius']}:"
                                     "max_points=12:min_points=1:nodata=-9999")


def test_grid_runs_gdal_and_preserves_survey_metadata(tmp_path):
    import geopandas as gpd
    import rasterio
    from shapely.geometry import Point
    from dev.testing.spatial_steps import grid_soundings_idw

    points = gpd.GeoDataFrame({"part": ["sounding", "sounding"], "depth_below_datum_m": [5., 9.],
                               "vertical_datum": ["CRD", "CRD"], "datum_offset_m": [1.5, 1.5],
                               "datum_offset_frame": ["NAVD88", "NAVD88"]},
                              geometry=[Point(5, 5), Point(15, 15)], crs="EPSG:32610")
    source = tmp_path / "points.gpkg"
    points.to_file(source, driver="GPKG")
    grid = grid_soundings_idw({"uri": str(source), "quantity": "depth_below_datum"},
                              [0, 20, 0, 20], [10, 10], 20, output=tmp_path / "grid.tif")
    assert grid["vertical_datum"] == "CRD"
    assert (grid["datum_offset_m"], grid["datum_offset_frame"]) == (1.5, 'NAVD88')
    assert grid["quantity"] == "depth_below_datum"
    with rasterio.open(grid["uri"]) as raster:
        assert (raster.width, raster.height, raster.nodata) == (2, 2, -9999)
        assert raster.crs.to_epsg() == 32610
        assert raster.read(1)[1, 0] == pytest.approx(5.0)
        assert raster.read(1)[0, 1] == pytest.approx(9.0)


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


def test_case_lane_executes_the_survey_grid_in_order(monkeypatch, tmp_path):
    from contextlib import nullcontext
    from types import SimpleNamespace
    import geopandas as gpd
    import rasterio
    from shapely.geometry import Point
    from dev.testing.case_lane import run_before
    from trid3nt import entries

    path = tmp_path / 'soundings.gpkg'
    gpd.GeoDataFrame({'part': ['sounding'], 'depth_below_datum_m': [5.0], 'vertical_datum': ['NAVD88']},
                     geometry=[Point(-123, 45)], crs='EPSG:4326').to_file(path, driver='GPKG')
    fetch = SimpleNamespace(fn=lambda: {'uri': str(path), 'quantity': 'depth_below_datum'})
    monkeypatch.setattr(entries, 'entry_named', lambda name: fetch if name == 'survey_source' else None)
    c = SimpleNamespace(root=tmp_path, bound=nullcontext)
    steps = [
        {'name': 'source', 'tool': 'survey_source', 'args': {}},
        {'name': 'projected', 'tool': 'reproject_vector', 'args': {'source': '$source', 'crs': 'EPSG:32610'}},
        {'name': 'bed', 'tool': 'grid_soundings_idw',
         'args': {'source': '$projected', 'extent': [499990, 500010, 4982940, 4982960],
                  'resolution': [10, 10], 'radius': 30}},
    ]
    result = run_before(c, steps, {'bed': {'layer': '$bed'}})['bed']['layer']
    assert result['vertical_datum'] == 'NAVD88'
    assert result['quantity'] == 'depth_below_datum'
    with rasterio.open(result['uri']) as raster:
        assert raster.crs.to_epsg() == 32610
        assert (raster.read(1) != raster.nodata).any()
    from trid3nt import case
    model = case(tmp_path / 'model').model('telemac_dye_release', bed={'layer': result})
    assert model.bed['layer']['vertical_datum'] == 'NAVD88'
