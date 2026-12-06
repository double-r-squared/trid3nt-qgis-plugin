"""Source item declarations have a closed, typed shape."""
import pytest
from pydantic import ValidationError
from trid3nt_contracts.source_spec import ItemSpec


def test_item_spec_restricts_kind_and_fields():
    assert ItemSpec(kind='query', endpoint='data').endpoint == 'data'
    assert ItemSpec(kind='manifest', endpoint='data').endpoint == 'data'
    assert ItemSpec(kind='query', endpoint='data', format='arcgis-image').format == 'arcgis-image'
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
