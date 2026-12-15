"""``usgs.global_vs30``: the declaration states its request, its actual output and its coverage, and the read stamps the grid's frame.

Offline: the grid is a SYNTHETIC verification raster served in place of the published file."""

from __future__ import annotations

import contextlib
from pathlib import Path

import numpy as np
import rasterio
from rasterio.io import MemoryFile
from rasterio.transform import from_origin

from trid3nt.runtime.match import Need, match, sources_with_coverage
from trid3nt.sources._router.errors import RouterError
from trid3nt.sources._router.executors import raster_cog
from trid3nt.sources._router.registration import get_spec

_ROW = Path(raster_cog.__file__).resolve().parents[2] / "usgs" / "global_vs30"


def test_the_row_declares_its_request_its_output_and_its_coverage():
    spec = get_spec("usgs.global_vs30")

    assert set(spec.params) == {"bbox"} and spec.params["bbox"].required
    assert (spec.output.layer_type, spec.output.ext, spec.output.role) == ("raster", "tif", "input")
    assert spec.normalize.crs == "EPSG:4326" and spec.normalize.units == "m/s"
    coverage = spec.coverage[0]
    assert (coverage.data_class, coverage.resolution_m) == ("soil", 925.0)
    assert coverage.extent.kind == "surface" and "600" in coverage.extent.note
    ring = coverage.extent.rings[0]
    assert (min(x for x, _ in ring), max(x for x, _ in ring), min(y for _, y in ring), max(y for _, y in ring)) == (-180.0, 180.0, -56.0, 84.0)
    assert (_ROW / "corpus.yaml").is_file() and (_ROW / "__init__.py").is_file()


def test_the_match_ranks_it_first_for_a_vs30_need_on_land_and_excludes_it_where_the_grid_ends():
    land = match(Need("vs30", "soil", of="vs30", lon=-117.6, lat=35.8, geometry="raster"), sources_with_coverage())
    assert land.rows[0].fetcher == "usgs.global_vs30" and not land.rows[0].excluded
    assert all(row.excluded for row in land.rows[1:])
    pole = match(Need("vs30", "soil", of="vs30", lon=0.0, lat=-80.0, geometry="raster"), sources_with_coverage())
    assert next(row for row in pole.rows if row.fetcher == "usgs.global_vs30").excluded


def _served(monkeypatch, array, transform, crs=None):
    """Serve ``array`` as the one file the transport opens."""
    memory = MemoryFile()
    with memory.open(driver="GTiff", height=array.shape[0], width=array.shape[1], count=1, dtype="float32", crs=crs,
                     transform=transform, nodata=np.nan) as dst:
        dst.write(array.astype("float32"), 1)
    import trid3nt.sources._router.transport as transport

    @contextlib.contextmanager
    def opened(url):
        with memory.open() as src:
            yield src

    monkeypatch.setattr(transport, "open_windowed_cog", opened)


def test_a_grid_that_states_no_frame_is_read_in_the_one_the_row_declares(monkeypatch):
    # SYNTHETIC verification grid: the published file is a GMT grd that names no coordinate system
    _served(monkeypatch, np.array([[300.0, 600.0], [450.0, 760.0]]), from_origin(-118.0, 36.0, 0.5, 0.5))
    data = raster_cog.execute(get_spec("usgs.global_vs30"), {"bbox": (-118.0, 35.0, -117.0, 36.0)})
    with MemoryFile(data) as memory, memory.open() as grid:
        assert grid.crs.to_epsg() == 4326 and grid.read(1).tolist() == [[300.0, 600.0], [450.0, 760.0]]


def test_a_window_with_no_cell_at_all_is_empty_not_ground(monkeypatch):
    _served(monkeypatch, np.full((2, 2), np.nan), from_origin(-118.0, 36.0, 0.5, 0.5))
    try:
        raster_cog.execute(get_spec("usgs.global_vs30"), {"bbox": (-118.0, 35.0, -117.0, 36.0)})
    except RouterError as empty:
        assert "no valid pixels" in str(empty)
    else:
        raise AssertionError("an all-nodata window must refuse")
