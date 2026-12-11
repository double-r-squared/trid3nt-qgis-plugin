"""The bed rows and the ranked list they are laid in.

Offline. What is exercised is the DECISIONS - which source states what, what a
partial cover reports, and the order the sort lays them in.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from trid3nt.sources import _tile_mosaic


def test_coverage_is_the_painted_bed_not_the_delivered_footprint() -> None:
    """A tile that intersects the whole AOI can still leave a quarter of it
    nodata: BlueTopo publishes bed for navigationally significant water only, and
    crediting the footprint reported a bed the programme does not publish."""
    numpy = pytest.importorskip("numpy")
    from rasterio.crs import CRS
    from rasterio.transform import from_origin

    from trid3nt.routines._raster_layers import measures

    crs, transform = CRS.from_epsg(32616), from_origin(0.0, 10.0, 1.0, 1.0)
    grid = numpy.full((10, 10), 1.0, dtype="float32")
    grid[:, :4] = numpy.float32("nan")  # a delivered tile, 40% of it unpainted
    assert measures(grid, crs, transform)["coverage_fraction"] == pytest.approx(0.60)
    assert measures(numpy.full((4, 4), numpy.float32("nan")), crs, transform)["coverage_fraction"] == 0.0


def test_an_aoi_named_no_crs_is_gridded_in_its_own_utm_zone() -> None:
    """A fixed zone rotates a far AOI's grid against its tiles and leaves nodata
    wedges in the corners: Duck, NC grids in zone 18, the Florida panhandle in 16."""
    assert _tile_mosaic.own_utm((-75.80, 36.10, -75.70, 36.25)) == "EPSG:32618"
    assert _tile_mosaic.own_utm((-85.6, 30.0, -85.3, 30.1)) == "EPSG:32616"
    assert _tile_mosaic.own_utm((-75.80, -36.25, -75.70, -36.10)) == "EPSG:32718"


def test_a_tile_window_holds_the_grid_and_one_source_cell_beyond_it() -> None:
    """The grid spans columns 0.5 to 7.5 and rows 2.5 to 9.5: each edge rounds outward to 8 and 10 and takes one
    source cell more (the tile's own edge stops the rows), so an edge node of the grid stands on measured cells."""
    pytest.importorskip("rasterio")
    numpy = pytest.importorskip("numpy")
    from rasterio.io import MemoryFile
    from rasterio.transform import from_origin

    profile = dict(driver="GTiff", width=10, height=10, count=1, dtype="float32",
                   crs="EPSG:4326", transform=from_origin(0.0, 1.0, 0.1, 0.1))
    with MemoryFile() as memory:
        with memory.open(**profile) as ds:
            ds.write(numpy.ones((1, 10, 10), dtype="float32"))
        with memory.open() as ds:
            values, transform = _tile_mosaic._windowed(
                ds, 0.0, "EPSG:4326", (0.05, 0.05, 0.75, 0.75))
    assert values.shape == (9, 9)
    assert transform.c == pytest.approx(0.0) and transform.f == pytest.approx(0.9)
    assert transform.c + values.shape[1] * transform.a >= 0.75 + 0.1 - 1e-9


#: Every source a recipe may hand ``set_bed``: the rows whose quantity IS bed
#: elevation. Read off the tree rather than listed, so a new one joins the rule
#: by existing rather than by somebody remembering to add it here.
def _bed_capable_rows() -> dict:
    from trid3nt.sources._router.spec import compose_specs_from_tree

    return {name: spec for name, spec in compose_specs_from_tree().items()
            if spec.normalize.quantity == "elevation"}


def test_every_bed_capable_row_states_its_vertical_datum() -> None:
    rows = _bed_capable_rows()
    assert rows, "no elevation rows found"
    unstated = sorted(name for name, spec in rows.items()
                      if not spec.vertical_datum)
    assert not unstated, (
        f"{unstated} would paint a bed whose reference nobody carried")


def test_the_lake_row_pins_one_product_of_the_mixed_mosaic() -> None:
    """DEM_all merges the lake-datum grids, the NAVD88 coastal tiles, the same
    tiles on MHW and the EGM2008 global bases under one name, so the row that
    reads it as a bed names the ONE product it means."""
    from trid3nt.sources._router.spec import load_spec_from_path

    spec = load_spec_from_path(Path(
        "trid3nt/sources/noaa/ncei/great_lakes_bathymetry/"
        "record.yaml"))
    rule = spec.ingest["imageserver"]["export_query"]["mosaicRule"]
    assert "Name='greatlakes_lakedatum'" in rule
    assert spec.vertical_datum == "LWD_IGLD85"


def test_the_bathymetry_sources_are_found_through_their_class(
        class_routes_to_the_match) -> None:
    """A covered fetcher carries no corpus: its class is the door."""
    for fetcher in ("noaa.ocs.bluetopo", "noaa.ncei.great_lakes_bathymetry",
                    "noaa.ncei.cudem.one_9_arcsec", "noaa.ncei.etopo_2022",
                    "noaa.ncei.regional_coastal_dem", "noaa.ncei.tsunami_inundation_dem"):
        class_routes_to_the_match("bathymetry", fetcher)


#: The run's own AOI over the St. Clair River between Lake Huron and Lake
#: St. Clair, where the mosaic holds no sounding at all.
ST_CLAIR_RIVER_AOI = (-82.475404, 42.886362, -82.404648, 42.99302)


def _lake_spec():
    from trid3nt.sources._router.spec import load_spec_from_path

    return load_spec_from_path(Path(
        "trid3nt/sources/noaa/ncei/great_lakes_bathymetry/"
        "record.yaml"))


def test_the_lake_rings_stop_at_the_lakes_and_not_the_rivers_between_them() -> None:
    """The coverage extent is the footprint the soundings have: inside each lake
    and nowhere along the channels that join them."""
    from shapely.geometry import Point, Polygon

    rings = [Polygon(r) for r in _lake_spec().coverage[0].extent.rings]
    west, south, east, north = ST_CLAIR_RIVER_AOI
    for corner in ((west, south), (east, north), (east, south), (west, north)):
        assert not any(ring.contains(Point(*corner)) for ring in rings), corner
    # The lakes the corridor runs between are still covered, and so is the lake
    # the old rectangle around Erie was the only ring to reach.
    for lake in ((-82.35, 43.15), (-82.70, 42.45), (-81.50, 41.90)):
        assert any(ring.contains(Point(*lake)) for ring in rings), lake


def test_the_lake_grid_publishes_its_own_fill_as_nodata(monkeypatch) -> None:
    """Zero is what the mosaic writes where it sounded nothing, so a consumer
    reading coverage off the raster sees an absence rather than a flat bed at
    the datum plane."""
    import io

    import numpy as np
    import rasterio
    from rasterio import transform as rtransform

    from trid3nt.sources._router.errors import RouterEmptyError
    from trid3nt.sources._router.executors import raster_cog

    def _tiff(values):
        buf = io.BytesIO()
        with rasterio.open(
                buf, "w", driver="GTiff", height=2, width=2, count=1,
                dtype="float32", crs="EPSG:4326",
                transform=rtransform.from_bounds(-82.5, 42.8, -82.4, 42.9, 2, 2)
        ) as dst:
            dst.write(np.asarray(values, dtype="float32"), 1)
        return buf.getvalue()

    tp = "trid3nt.sources._router.transport"
    spec, params = _lake_spec(), {"bbox": list(ST_CLAIR_RIVER_AOI)}

    monkeypatch.setattr(f"{tp}.get_client", lambda: object())
    monkeypatch.setattr(f"{tp}.get_bytes",
                        lambda *a, **k: (_tiff([[0.0, -9.3], [0.0, -4.1]]),
                                         "image/tiff", "x"))
    with rasterio.open(io.BytesIO(raster_cog.execute(spec, params))) as src:
        band = src.read(1)
    assert np.isnan(band[0, 0]) and np.isnan(band[1, 0])
    assert band[0, 1] == pytest.approx(-9.3) and band[1, 1] == pytest.approx(-4.1)

    monkeypatch.setattr(f"{tp}.get_bytes",
                        lambda *a, **k: (_tiff([[0.0, 0.0], [0.0, 0.0]]),
                                         "image/tiff", "x"))
    with pytest.raises(RouterEmptyError) as raised:
        raster_cog.execute(spec, params)
    assert raised.value.error_code == "GREATLAKES_BATHYMETRY_EMPTY"


def test_every_bed_row_states_a_cell_and_a_frame_the_offset_service_names() -> None:
    """R8 and R17 on one line: a row states the cell its ask fetches and the zero
    it counts from, as a frame name an offset can be asked in."""
    from trid3nt.sources._router.spec import load_spec_from_path

    frames = {"navd88", "egm2008", "lwd_igld85"}
    for row in ("noaa.ncei.cudem.one_9_arcsec", "noaa.ncei.etopo_2022", "noaa.ncei.regional_coastal_dem"):
        spec = load_spec_from_path(Path("trid3nt/sources").joinpath(*row.split("."), "record.yaml"))
        coverage = next(c for c in spec.coverage if c.data_class == "bathymetry")
        assert coverage.resolution_m and coverage.resolution_m > 0
        assert (coverage.datum or "").lower() in frames


def test_the_composite_row_is_gone_from_the_registry() -> None:
    from trid3nt.entries import CATALOGS
    SOURCE_ENTRIES = CATALOGS["source"]

    assert "fetch_topobathy" not in SOURCE_ENTRIES


def _bed_rank(lon: float, lat: float) -> list[str]:
    from trid3nt.runtime.match import Need, match, sources_with_coverage

    choice = match(
        Need(slot="bed", data_class="bathymetry", lon=lon, lat=lat,
             frame="NAVD88", mesh_m=50.0),
        sources_with_coverage())
    return [row.fetcher for row in choice.rows if not row.excluded]


def test_the_bed_ladder_over_a_coastal_box_is_the_rows_in_the_sorts_own_order(
) -> None:
    """The ladder the bed ingestion lays: every bathymetry row that survives the
    place, in rank order, over the terrain the probe finds under all of them.

    The sort reads facts, not names: the measured records come first and the
    finest of them leads, and the global relief MODEL ranks below every one of
    them because of how its numbers were come by."""
    from trid3nt.runtime.match import Need, match, sources_with_coverage

    laid = _bed_rank(-85.50, 29.90)
    assert laid == ["usace.ehydro.survey_data", "noaa.ocs.bluetopo", "noaa.ncei.cudem.one_9_arcsec",
                    "noaa.ncei.etopo_2022"]

    terrain = match(
        Need(slot="bed terrain", data_class="terrain", lon=-85.50, lat=29.90,
             frame="NAVD88", mesh_m=50.0),
        sources_with_coverage())
    assert terrain.picked == "usgs.three_dep.one_3_arcsec"


def test_a_coast_with_a_regional_integration_ranks_it_above_the_coarser_beds(
) -> None:
    """Crescent City: CUDEM's hosted collection omits this coast and the CoNED
    integration covers it, and the sort says so without anyone naming a row."""
    laid = _bed_rank(-124.20, 41.75)
    assert laid.index("noaa.ncei.regional_coastal_dem") < laid.index("noaa.ocs.bluetopo")
    assert laid[-1] == "noaa.ncei.etopo_2022"


def test_the_alaskan_tsunami_dem_is_the_finest_bed_at_sand_point_on_mhw() -> None:
    """Sand Point is inside the row's outline, its datum is the run's MHW, and the
    mosaic is cut to the MHW grids finest cell first; the lower 48 is outside."""
    from pathlib import Path

    from trid3nt.sources._router.spec import load_spec_from_path

    spec = load_spec_from_path(Path(
        "trid3nt/sources/noaa/ncei/tsunami_inundation_dem/record.yaml"))
    rule = spec.ingest["imageserver"]["export_query"]["mosaicRule"]
    assert "VerticalDatum='MHW'" in rule
    assert '"sortField":"ZOrder","ascending":true' in rule
    assert spec.vertical_datum == "MHW"
    assert spec.ingest["imageserver"]["export_query"]["noData"] == "-9999"
    assert spec.ingest["imageserver"]["nodata_sentinel"] == -9999
    row = spec.coverage[0]
    assert row.extent.covers(-160.5, 55.35)
    assert not row.extent.covers(-82.5, 27.8)


def test_etopo_s_bathymetry_row_asks_for_the_sea_floor() -> None:
    from trid3nt.sources._router.registration import get_spec

    row = next(r for r in get_spec("noaa.ncei.etopo_2022").coverage if r.data_class == "bathymetry")
    assert row.ask == {"surface": "sea_floor"}
