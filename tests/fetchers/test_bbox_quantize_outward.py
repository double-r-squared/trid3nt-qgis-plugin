"""A quantized request box always contains the box that was asked for."""

import pytest

from trid3nt.sources._router.params import _quantize_bbox


@pytest.mark.parametrize("directive", [None, "round_6dp", "round_4dp"])
def test_decimal_quantizing_never_moves_an_edge_inward(directive):
    asked = (-128.63333333333333, 44.86666666666667, -123.36666666666666, 49.13333333333333)
    west, south, east, north = _quantize_bbox(asked, directive)
    assert west <= asked[0] and south <= asked[1]
    assert east >= asked[2] and north >= asked[3]


def test_an_already_round_box_is_unchanged():
    assert _quantize_bbox((-127.0, 45.0, -125.0, 47.0), "round_6dp") == (-127.0, 45.0, -125.0, 47.0)
