"""The bare EPANET entry: a supplied ``.inp`` is the model and the keyword floor overrides only its keyword sections."""

from __future__ import annotations

from pathlib import Path

import pytest

from trid3nt import case
from trid3nt.workflows.epanet.authoring import native

_INP = Path(__file__).resolve().parents[1] / "fixtures" / "epanet" / "verification.inp"


def _staged(c, form):
    return c.root / "cache" / "epanet" / form.deck.run_id


def test_a_supplied_network_stages_as_the_bytes_it_is_when_nothing_is_overridden(tmp_path):
    c = case(tmp_path / "bare")
    form = c.model("epanet", inp=str(_INP)).fill()
    assert form.ready and form.checked, form
    assert (_staged(c, form) / "run.inp").read_bytes() == _INP.read_bytes()
    assert not (_staged(c, form) / "supplied.inp").exists()


def test_a_stated_keyword_is_written_into_the_run_and_the_original_is_kept(tmp_path):
    c = case(tmp_path / "bare")
    model = c.model("epanet", inp=str(_INP), DURATION="48:00")
    form = model.fill()
    assert form.ready and form.checked, form
    staged = _staged(c, form)
    assert (staged / "supplied.inp").read_bytes() == _INP.read_bytes()
    assert native.held((staged / "run.inp").read_text())["TIMES_DURATION"] == "48:00"
    assert model["TIMES_DURATION"] == "48:00"
    assert model["OPTIONS_UNITS"] == "GPM"


def test_the_network_is_stated_or_the_run_refuses_by_name(tmp_path):
    form = case(tmp_path / "bare").model("epanet").fill()
    assert not form.ready and form.deck is None
    assert "inp" in form.refusal[1]


def test_a_keyword_value_outside_its_choices_refuses(tmp_path):
    with pytest.raises(Exception, match="does not take"):
        case(tmp_path / "bare").model("epanet", inp=str(_INP), HEADLOSS="Q-Z").fill()
