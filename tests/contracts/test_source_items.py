"""Source item declarations have a closed, typed shape."""
import pytest
from pydantic import ValidationError
from trid3nt_contracts.source_spec import ItemSpec


def test_item_spec_restricts_kind_and_fields():
    assert ItemSpec(kind='query', endpoint='data').where == '1=1'
    assert ItemSpec(kind='manifest', endpoint='data').endpoint == 'data'
    with pytest.raises(ValidationError):
        ItemSpec(kind='other', endpoint='data')
    with pytest.raises(ValidationError):
        ItemSpec(kind='query', endpoint='data', unknown=True)
