"""One fixture case through chat and through the SDK meets the same gates in the same order.

In chat each gate is shown to a scripted person; in the SDK `m.run()` is the yes to running and every other gate is a
refusal whose hint names the same options. The answers written into case.py make a rerun meet no gate and no refusal.
The raster is a synthetic fixture for an isolated verification gate."""

from __future__ import annotations

import asyncio

import pytest

from trid3nt import case
from trid3nt.errors import DeclarationError
from trid3nt.inputs import review
from trid3nt.inputs.coverage import WET_HOLE
from trid3nt.runtime.script import review_coverage

from tests.sdk.test_coverage import _DYE, _linked, _spotty
from tests.sdk.test_fill_deck import _planned

pytestmark = pytest.mark.usefixtures("inline_runner")

_SCRIPT = ("from pathlib import Path\nfrom trid3nt import case, find\n"
           "c = case(Path(__file__).parent, strict=True)\n"
           f"m = c.model('telemac_dye_release', **{_DYE!r})\n"
           "m.bed = find('terrain').fetch('usgs.three_dep.one_3_arcsec')  # measured survey\n").encode()


def _planned_gap(monkeypatch, tmp_path):
    from trid3nt.assist.source import Source

    _planned(monkeypatch)
    c = case(tmp_path / "spotty", strict=True)
    _linked(monkeypatch, _spotty(tmp_path / "bed.tif"))
    path = c.root / "case.py"
    path.write_bytes(_SCRIPT)
    source = Source(path, _SCRIPT, _SCRIPT)
    model = source.model("telemac_dye_release")
    first = model.run(plan=True)
    assert first.code == WET_HOLE
    return path, source, model, first.form.coverage["bed"].shortfall


def test_chat_shows_each_gate_in_order_and_the_sdk_refuses_with_the_same_options(monkeypatch, tmp_path):
    path, source, model, short = _planned_gap(monkeypatch, tmp_path)
    shown = []

    async def person(question, options, warnings):
        shown.append((question, options, [caution.text for caution in warnings]))
        return options[-1]

    monkeypatch.setattr(review, "_HOST", {})
    with pytest.raises(DeclarationError) as refused:
        asyncio.run(review_coverage(model, source, short))
    assert refused.value.error_code == "GATE_ANSWER_REQUIRED"
    assert path.read_bytes() == _SCRIPT

    monkeypatch.setattr(review, "_HOST", {"show": person})
    asyncio.run(review_coverage(model, source, short))
    (question, options, _warned), = shown
    assert len(options) >= 2
    for option in options:
        assert option in refused.value.hint, (option, refused.value.hint)
    assert "case.py" in refused.value.hint

    # The answer is in case.py: a rerun with no host meets no gate and no refusal.
    monkeypatch.setattr(review, "_HOST", {})
    rerun = source.model("telemac_dye_release").run(plan=True)
    assert rerun.form.ready, rerun
    assert "# measured survey" in path.read_text() and "# rank " in path.read_text()


def test_the_run_gate_is_the_yes_in_the_sdk_and_a_question_in_chat_with_the_same_warnings(monkeypatch, tmp_path, caplog):
    import logging

    asked = []

    async def person(question, options, warnings):
        asked.append((question, options, [caution.text for caution in warnings]))
        return "yes"

    def run_it():
        token = review.bind_warnings()
        try:
            review.warn("telemac_dye_release: about 80 MB to fetch.", hint="A smaller bbox fetches less.")
            asyncio.run(review.confirm_run("Run telemac_dye_release?", details=["mesh_resolution_m = 40.0"]))
        finally:
            review.unbind_warnings(token)

    monkeypatch.setattr(review, "_HOST", {"show": person})
    run_it()
    assert asked == [("Run telemac_dye_release?\n- mesh_resolution_m = 40.0", ("yes", "no"),
                      ["telemac_dye_release: about 80 MB to fetch."])]

    monkeypatch.setattr(review, "_HOST", {})
    with caplog.at_level(logging.WARNING, logger="trid3nt.inputs.review"):
        run_it()
    assert "telemac_dye_release: about 80 MB to fetch." in caplog.text
    assert "A smaller bbox fetches less." in caplog.text
