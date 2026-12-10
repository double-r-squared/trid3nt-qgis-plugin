"""Source item declarations have a closed, typed shape."""
import pytest
from pydantic import ValidationError
from trid3nt_contracts.source_spec import ItemSpec


def test_item_spec_restricts_kind_and_fields():
    assert ItemSpec(kind='query', endpoint='data').endpoint == 'data'
    assert ItemSpec(kind='query', endpoint='data', format='arcgis-image').format == 'arcgis-image'
    with pytest.raises(ValidationError):
        ItemSpec(kind='manifest', endpoint='data')
    with pytest.raises(ValidationError):
        ItemSpec(kind='rings', endpoint='data')
    with pytest.raises(ValidationError):
        ItemSpec(kind='other', endpoint='data')
    with pytest.raises(ValidationError):
        ItemSpec(kind='query', endpoint='data', unknown=True)


def test_tnm_query_requires_a_dataset():
    with pytest.raises(ValidationError):
        ItemSpec(kind='query', endpoint='data', format='tnm')
    assert ItemSpec(kind='query', endpoint='data', format='tnm', dataset='3DEP').dataset == '3DEP'


_NAME = r'(?P<ns>[ns])(?P<lat>\d+X\d+)_(?P<ew>[we])(?P<lon>\d+X\d+)'


def test_a_tile_list_declares_the_corner_its_filename_states_and_the_tile_side():
    item = ItemSpec(kind='query', endpoint='data', format='urllist', name_pattern=_NAME, name_decimal='X', tile_deg=0.25)
    assert item.tile_deg == 0.25
    for broken in ({}, {'name_pattern': _NAME}, {'tile_deg': 0.25}, {'name_pattern': r'(?P<lat>\d+)', 'tile_deg': 0.25}):
        with pytest.raises(ValidationError):
            ItemSpec(kind='query', endpoint='data', format='urllist', **broken)


def test_a_scheme_geopackage_declares_its_link_column():
    assert ItemSpec(kind='query', endpoint='data', format='geopackage', link_field='GeoTIFF_Link').link_field == 'GeoTIFF_Link'
    with pytest.raises(ValidationError):
        ItemSpec(kind='query', endpoint='data', format='geopackage')
