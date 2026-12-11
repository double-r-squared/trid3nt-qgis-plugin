"""Synthetic checks for an explicit depth-to-elevation move."""

import numpy as np
import pytest
import rasterio
from rasterio.transform import from_origin

from trid3nt import case, find
from trid3nt.inputs.bed import bed
from trid3nt.inputs.user_input import UserInputError


def _depth(tmp_path):
    path = tmp_path / 'depth.tif'
    with rasterio.open(path, 'w', driver='GTiff', width=2, height=1, count=1, dtype='float32',
                       crs='EPSG:32610', transform=from_origin(500000, 5000020, 10, 10)) as dst:
        dst.write(np.array([[3.0, 7.0]], dtype='float32'), 1)
    return {'uri': str(path), 'name': 'survey', 'layer_type': 'raster', 'quantity': 'depth_below_datum_m',
            'units': 'm', 'vertical_datum': 'NAVD88'}


def test_depth_raster_requires_a_visible_move(tmp_path):
    with case(tmp_path / 'case').bound(), pytest.raises(UserInputError, match='to_elevation') as refused:
        bed(_depth(tmp_path), frame='NAVD88')
    assert refused.value.remedies == ('to_elevation',)


def test_explicit_move_converts_values_and_preserves_datum(tmp_path):
    from trid3nt.routines.to_elevation import to_elevation

    c = case(tmp_path / 'case')
    with c.bound():
        result = to_elevation(_depth(tmp_path))
        with rasterio.open(c.path(result.uri)) as src:
            assert np.allclose(src.read(1), [[-3.0, -7.0]])
        assert bed(result, frame='NAVD88').source == result
    assert result.vertical_datum == 'NAVD88'
    assert result.quantity == 'bed_elevation_m'
    assert find('bathymetry').fetch('usgs.three_dep.one_3_arcsec').pipe(to_elevation).action is to_elevation


def test_move_refuses_an_elevation(tmp_path):
    from trid3nt.routines import OpsError
    from trid3nt.routines.to_elevation import to_elevation

    with pytest.raises(OpsError, match='depth'):
        to_elevation({**_depth(tmp_path), 'quantity': 'bed_elevation_m'})
