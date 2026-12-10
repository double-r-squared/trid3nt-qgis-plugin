"""The shared tile reader's two rules: a tile's stated vertical datum against the record's declared one, and the coarsest cell painted first.

Offline, on tiles written here: what is exercised is which tile paints, which refuses and what the refusal names."""

from __future__ import annotations

import numpy as np
import pytest

pytest.importorskip("rasterio")

import rasterio
from rasterio.transform import from_origin
from rasterio.warp import transform_bounds

from trid3nt.sources import _tile_mosaic
from trid3nt.sources._tile_mosaic import DatumMismatch, painted_mosaic

_UTM = "EPSG:26916"
_BBOX = transform_bounds(_UTM, "EPSG:4326", 500100, 3299700, 500300, 3299900)


def _tile(path, value, *, crs=_UTM, cell=10.0, tags=None):
    """A 400 m square of constant ``value`` over the shared origin, in ``crs`` (a compound code states a vertical datum)."""
    size = int(400 / cell)
    with rasterio.open(path, "w", driver="GTiff", width=size, height=size, count=1, dtype="float32", crs=crs,
                       transform=from_origin(500000, 3300000, cell, cell)) as ds:
        ds.write(np.full((size, size), value, dtype="float32"), 1)
        if tags:
            ds.update_tags(**tags)
    return str(path)


def _merge(tiles, **kw):
    return painted_mosaic(tiles, _UTM, _BBOX, **kw)


def test_a_tile_naming_the_declared_datum_paints(tmp_path) -> None:
    grid, _t, _c, painted, _w = _merge([_tile(tmp_path / "a.tif", 3.0, crs="EPSG:26916+5703")], datum="NAVD88")
    assert painted == [True] and np.nanmax(grid) == pytest.approx(3.0)


def test_a_tile_naming_another_datum_refuses_naming_the_tile_the_stated_and_the_declared(tmp_path) -> None:
    tile = _tile(tmp_path / "msl.tif", 3.0, crs="EPSG:26916+5714")
    with pytest.raises(DatumMismatch) as raised:
        _merge([tile], datum="NAVD88")
    message = str(raised.value)
    assert tile in message and "MSL height" in message and "NAVD88" in message


def test_a_datum_stated_in_a_tag_is_read_against_the_frames_the_offset_fetch_knows(tmp_path) -> None:
    tidal = _tile(tmp_path / "tidal.tif", 3.0, tags={"TIFFTAG_IMAGEDESCRIPTION": "Topography-Bathymetry; MLLW"})
    with pytest.raises(DatumMismatch) as raised:
        _merge([tidal], datum="NAVD88")
    assert "mllw" in str(raised.value)
    same = _tile(tmp_path / "same.tif", 3.0, tags={"TIFFTAG_IMAGEDESCRIPTION": "Topography-Bathymetry; NAVD88"})
    assert _merge([same], datum="NAVD88")[3] == [True]


def test_a_tile_that_states_no_datum_is_the_declared_ones(tmp_path) -> None:
    stated = _tile(tmp_path / "plain.tif", 3.0)
    with rasterio.open(stated) as ds:
        assert _tile_mosaic.stated_datums(ds) == []
    assert _merge([stated], datum="NAVD88")[3] == [True]


def test_a_record_declaring_no_datum_checks_nothing(tmp_path) -> None:
    assert _merge([_tile(tmp_path / "msl.tif", 3.0, crs="EPSG:26916+5714")])[3] == [True]


def test_one_tile_of_many_refusing_refuses_the_read(tmp_path) -> None:
    good, bad = _tile(tmp_path / "good.tif", 1.0, crs="EPSG:26916+5703"), _tile(tmp_path / "bad.tif", 2.0, crs="EPSG:26916+5714")
    with pytest.raises(DatumMismatch):
        _merge([good, bad], datum="NAVD88")


def test_the_finer_cell_paints_last_whatever_the_order_the_tiles_are_listed_in(tmp_path) -> None:
    fine, coarse = _tile(tmp_path / "fine.tif", 2.0, cell=10.0), _tile(tmp_path / "coarse.tif", 1.0, cell=20.0)
    for tiles, fine_at in (([fine, coarse], 0), ([coarse, fine], 1)):
        grid, _t, _c, painted, winner = _merge(tiles)
        assert painted == [True, True]
        assert np.nanmin(grid) == pytest.approx(2.0) and np.nanmax(grid) == pytest.approx(2.0)
        assert set(np.unique(winner)) == {fine_at}


def test_tiles_of_one_cell_keep_their_listed_order(tmp_path) -> None:
    first, second = _tile(tmp_path / "first.tif", 1.0), _tile(tmp_path / "second.tif", 2.0)
    assert np.nanmax(_merge([first, second])[0]) == pytest.approx(2.0)
    assert np.nanmax(_merge([second, first])[0]) == pytest.approx(1.0)
