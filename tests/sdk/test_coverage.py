"""Offline checks for observing a bed and acting on its coverage.

The rasters are synthetic fixtures for an isolated verification gate.
"""

from __future__ import annotations

import asyncio

import numpy as np
import pytest

from trid3nt import case, find
from trid3nt.inputs.coverage import ACCEPT, INTERPOLATE, WET_HOLE, acknowledge_coverage

from tests.sdk.test_fill_deck import _planned

pytestmark = pytest.mark.usefixtures("inline_runner")

_DYE = dict(
    release=[-122.669784, 45.518485], spill_duration_s=300.0, event_time="2024-03-01T12:00:00Z",
    mesh_resolution_m=40.0, DURATION=1800.0, discharge=56.6, level=0.0,
    domain=[[-122.6769, 45.5153], [-122.6615, 45.5153], [-122.6615, 45.5198], [-122.6769, 45.5198]])

_RING = {"type": "Polygon", "coordinates": [[[-122.6769, 45.5153], [-122.6615, 45.5153],
                                             [-122.6615, 45.5198], [-122.6769, 45.5198],
                                             [-122.6769, 45.5153]]]}


def _spotty(path, *, hole=(slice(16, 26), slice(36, 46))):
    import rasterio
    from rasterio.transform import from_bounds

    values = np.full((40, 80), -4.0, dtype="float32")
    values[hole] = np.nan
    with rasterio.open(path, "w", driver="GTiff", width=80, height=40, count=1, dtype="float32", nodata=float("nan"),
                       crs="EPSG:4326", transform=from_bounds(-122.68, 45.514, -122.66, 45.521, 80, 40)) as out:
        out.write(values, 1)
    return str(path)


def _linked(monkeypatch, path):
    from trid3nt.runtime import fill
    from trid3nt_contracts.execution import LayerURI

    async def fetch(*_args):
        return LayerURI(layer_id="bed", name="survey", uri=path, layer_type="raster", units="m")

    monkeypatch.setattr(fill, "_chain_fetch", fetch)
    return find("terrain").fetch("usgs.three_dep.one_3_arcsec")


def test_a_spotty_bed_warns_with_its_observed_coverage_and_runs(monkeypatch, tmp_path):
    calls = _planned(monkeypatch)
    m = case(tmp_path / "spotty").model("telemac_dye_release", **_DYE, bed=_spotty(tmp_path / "bed.tif"))
    form = m.run(plan=True).form
    assert form.ready and form.checked and form.refusal is None
    (short,) = form.warnings
    assert short.code == WET_HOLE and short.input == "bed" and short.cells > 0 and 0 < short.share < 1
    assert not short.accepted and short.farthest_px > 0
    covered = form.coverage["bed"]
    assert covered.shortfall == short and covered.unmeasured == short.share
    assert any(line.startswith("Over the WATER") for line in covered.text)
    assert any(line.startswith("Over the LAND") for line in covered.text)
    result = m.run()
    assert result.run_id == "RUNFILLDECK" and "solve" in calls


def test_the_same_bed_under_strict_refuses_with_observed_coverage(monkeypatch, tmp_path):
    _planned(monkeypatch)
    c = case(tmp_path / "spotty", strict=True)
    m = c.model("telemac_dye_release", **_DYE, bed=_spotty(tmp_path / "bed.tif"))
    form = m.run(plan=True).form
    assert not form.ready and form.refusal[0] == WET_HOLE and form.warnings == ()
    assert form.coverage["bed"].shortfall.farthest_px > 0
    assert m.run().code == WET_HOLE
    m.strict = False
    assert m.run(plan=True).form.ready


def test_the_choice_writes_one_acknowledgement_for_the_exact_input_and_cut(monkeypatch, tmp_path):
    from trid3nt.assist.source import Source
    from trid3nt.inputs import review

    _planned(monkeypatch)
    c = case(tmp_path / "spotty", strict=True)
    raster = _spotty(tmp_path / "bed.tif")
    _linked(monkeypatch, raster)
    path = c.root / "case.py"
    script = ("from pathlib import Path\nfrom trid3nt import case, find\n"
              "c = case(Path(__file__).parent, strict=True)\n"
              f"m = c.model('telemac_dye_release', **{_DYE!r})\n"
              "m.bed = find('terrain').fetch('usgs.three_dep.one_3_arcsec')  # measured survey\n").encode()
    path.write_bytes(script)
    source = Source(path, script, script)
    m = source.model("telemac_dye_release")
    first = m.run(plan=True)
    assert first.code == WET_HOLE, first
    short = first.form.coverage["bed"].shortfall
    assert short.scope.slot == "bed" and short.scope.address == "bed.fetch.1"
    assert short.scope.region["type"] == "Polygon"
    assert [repair.operation for repair in short.repairs][-2:] == [INTERPOLATE, ACCEPT]
    assert all(repair.source != "usgs.three_dep.one_3_arcsec" for repair in short.repairs)

    from trid3nt.assist.source import _bytes

    lock = _bytes(path.parent / "trid3nt.lock")
    source.apply_coverage(m, short, short.repairs[-1], len(short.repairs), len(short.repairs))
    source.model("telemac_dye_release")
    source.write(lock_revision=lock)
    acknowledged = source.model("telemac_dye_release")
    second = acknowledged.run(plan=True)
    assert second.form.ready, second
    assert second.form.coverage["bed"].shortfall.accepted
    assert "# measured survey" in path.read_text() and "# rank " in path.read_text()
    graph = c.lock.__class__(c.root).data["chains"]["models"]["telemac_dye_release"]
    final = graph["links"][graph["slots"]["bed"]]
    assert final["output"] == short.scope.output
    acknowledged.domain = [[lon + 0.00001, lat] for lon, lat in _DYE["domain"]]
    assert acknowledged.run(plan=True).code == "COVERAGE_ACK_STALE"


def test_an_explicit_interpolation_writes_its_provenance_and_closes_the_shortfall(monkeypatch, tmp_path):
    from trid3nt.routines.interpolate_surface import interpolate_surface

    _planned(monkeypatch)
    c = case(tmp_path / "spotty", strict=True)
    m = c.model("telemac_dye_release", **_DYE)
    surface = _linked(monkeypatch, _spotty(tmp_path / "bed.tif"))
    m.bed = surface.pipe(interpolate_surface, region=_RING, algorithm="linear", max_distance=50)
    form = m.run(plan=True).form
    assert form.ready and form.warnings == (), form
    covered = form.coverage["bed"]
    assert covered.shortfall is None and covered.unmeasured == 0.0
    shares = dict(covered.shares)
    assert shares["filled"] > 0 and sum(shares.values()) == pytest.approx(1.0, abs=1e-3)


def test_a_ranked_merge_is_written_as_a_distinct_second_link(monkeypatch, tmp_path):
    from trid3nt.assist.source import Source
    from trid3nt.runtime import fill
    from trid3nt.sources._router.registration import get_spec
    from trid3nt.workspace.lock import Lock
    from trid3nt_contracts.execution import LayerURI

    _planned(monkeypatch)
    c = case(tmp_path / "merge", strict=True)
    first, second = "usgs.three_dep.one_3_arcsec", "copernicus.cop_dem_glo_30"
    limited = _spotty(tmp_path / "limited.tif")
    complete = _spotty(tmp_path / "complete.tif", hole=(slice(0, 0), slice(0, 0)))
    rows = [(name, row) for name in (first, second) for row in get_spec(name).coverage]
    monkeypatch.setattr(fill, "sources_with_coverage", lambda: rows)
    acquired = []

    async def fetch(_env, _decl, source, _request):
        acquired.append(source)
        return LayerURI(layer_id=source, name=source, uri=limited if source == first else complete,
                        layer_type="raster", units="m", vertical_datum="NAVD88")

    monkeypatch.setattr(fill, "_chain_fetch", fetch)
    path = c.root / "case.py"
    script = ("from pathlib import Path\nfrom trid3nt import case, find\n"
              "c = case(Path(__file__).parent, strict=True)\n"
              f"m = c.model('telemac_dye_release', **{_DYE!r})\n"
              f"m.bed = find('terrain').fetch({first!r})\n").encode()
    path.write_bytes(script)
    source = Source(path, script, script)
    model = source.model("telemac_dye_release")
    open_plan = model.run(plan=True)
    assert acquired == [first]
    short = open_plan.form.coverage["bed"].shortfall
    merge, = [repair for repair in short.repairs if repair.operation == "merge_surfaces"]
    assert merge.source == second
    source.apply_coverage(model, short, merge, 1, len(short.repairs))
    source.write()
    planned = source.model("telemac_dye_release").run(plan=True)
    assert planned.form.ready and acquired == [first, second], planned
    assert dict(planned.form.coverage["bed"].shares)[first] > 0.9
    graph = Lock(c.root).data["chains"]["models"]["telemac_dye_release"]
    final = graph["links"][graph["slots"]["bed"]]
    assert [graph["links"][name]["source"] for name in final["upstream"]] == [first, second]


def test_a_fitting_bed_offers_no_covering_operation(monkeypatch, tmp_path):
    _planned(monkeypatch)
    m = case(tmp_path / "complete", strict=True).model("telemac_dye_release", **_DYE)
    m.bed = _linked(monkeypatch, _spotty(tmp_path / "bed.tif", hole=(slice(0, 0), slice(0, 0))))
    form = m.run(plan=True).form
    assert form.ready and not form.warnings and form.coverage["bed"].shortfall is None


def test_removed_coverage_steps_refuse_as_unknown_api(tmp_path):
    from trid3nt.errors import DeclarationError
    from trid3nt.runtime.module import SlotRefused
    from trid3nt.workspace.template import load

    m = case(tmp_path / "history").model("telemac_dye_release", **_DYE)
    with pytest.raises(SlotRefused, match="steps"):
        m.steps = {"bed": [("accept", {"code": WET_HOLE})]}
    with pytest.raises(AttributeError, match="steps"):
        getattr(find("terrain"), "steps")
    with pytest.raises(DeclarationError) as refused:
        load(b"find('terrain').steps('interpolate_surface')", tmp_path / "historic.py")
    assert refused.value.error_code == "TEMPLATE_INVALID"
    with pytest.raises(DeclarationError):
        m.strict = "yes"


def test_a_node_left_with_no_bed_value_refuses_under_both_settings(monkeypatch, tmp_path):
    spotty = _spotty(tmp_path / "bed.tif")
    off = case(tmp_path / "off").model("telemac_dye_release", **_DYE, bed=spotty)
    on = case(tmp_path / "on", strict=True).model("telemac_dye_release", **_DYE)
    surface = _linked(monkeypatch, spotty)
    on.bed = surface
    short = on.run(plan=True).form.coverage["bed"].shortfall
    on.bed = surface.pipe(acknowledge_coverage, code=short.code, revision=short.scope.revision)
    for model in (off, on):
        form = model.run(plan=True).form
        assert not form.ready and form.refusal[0] == "MESH_BED_UNPAINTED", form.refusal
        assert form.deck is None and not form.checked


def test_a_datum_shortfall_offers_and_writes_the_ranked_move(monkeypatch, tmp_path):
    from trid3nt.assist.source import Source
    from trid3nt.runtime import fill
    from trid3nt_contracts.execution import LayerURI

    _planned(monkeypatch)
    c = case(tmp_path / 'datum', strict=True)
    raster = _spotty(tmp_path / 'bed.tif', hole=(slice(0, 0), slice(0, 0)))
    async def fetch(*args):
        return LayerURI(layer_id='bed', name='survey', uri=raster, layer_type='raster', units='m',
                        quantity='elevation', vertical_datum='CRD', datum_offset_m=1.5,
                        datum_offset_frame='NAVD88')
    monkeypatch.setattr(fill, '_chain_fetch', fetch)
    path = c.root / 'case.py'
    script = ('from pathlib import Path\nfrom trid3nt import case, find\n'
              'c = case(Path(__file__).parent, strict=True)\n'
              f'm = c.model("telemac_dye_release", **{_DYE!r})\n'
              'm.bed = find("terrain").fetch("usgs.three_dep.one_3_arcsec")\n').encode()
    path.write_bytes(script)
    source = Source(path, script, script)
    model = source.model('telemac_dye_release')
    first = model.run(plan=True)
    short = first.form.coverage['bed'].shortfall
    assert first.code == short.code
    assert [repair.operation for repair in short.repairs] == ['to_datum']
    source.apply_coverage(model, short, short.repairs[0], 1, 1)
    source.write()
    assert '.pipe(_trid3nt_to_datum' in path.read_text()
    planned = source.model('telemac_dye_release').run(plan=True)
    assert planned.form.ready, planned


def test_a_depth_shortfall_offers_and_writes_the_ranked_move(monkeypatch, tmp_path):
    from trid3nt.assist.source import Source
    from trid3nt.runtime import fill
    from trid3nt_contracts.execution import LayerURI

    _planned(monkeypatch)
    c = case(tmp_path / 'datum', strict=True)
    raster = _spotty(tmp_path / 'bed.tif', hole=(slice(0, 0), slice(0, 0)))
    async def fetch(*args):
        return LayerURI(layer_id='bed', name='survey', uri=raster, layer_type='raster', units='m',
                        quantity='depth_below_datum_m', vertical_datum='NAVD88')
    monkeypatch.setattr(fill, '_chain_fetch', fetch)
    path = c.root / 'case.py'
    script = ('from pathlib import Path\nfrom trid3nt import case, find\n'
              'c = case(Path(__file__).parent, strict=True)\n'
              f'm = c.model("telemac_dye_release", **{_DYE!r})\n'
              'm.bed = find("terrain").fetch("usgs.three_dep.one_3_arcsec")\n').encode()
    path.write_bytes(script)
    source = Source(path, script, script)
    model = source.model('telemac_dye_release')
    first = model.run(plan=True)
    short = first.form.coverage['bed'].shortfall
    assert first.code == short.code
    assert [repair.operation for repair in short.repairs] == ['to_elevation']
    source.apply_coverage(model, short, short.repairs[0], 1, 1)
    source.write()
    assert '.pipe(_trid3nt_to_elevation' in path.read_text()
    planned = source.model('telemac_dye_release').run(plan=True)
    assert planned.form.ready, planned


@pytest.mark.parametrize(('bad_source', 'mode'), [('usgs.three_dep.one_3_arcsec', 'auto'), ('copernicus.cop_dem_glo_30', 'review')])
def test_a_merge_datum_refusal_expands_one_ranked_move(monkeypatch, tmp_path, bad_source, mode):
    from contextlib import nullcontext
    from trid3nt.assist.source import Source
    from trid3nt.inputs import review
    from trid3nt.runtime import fill
    from trid3nt.routines.to_datum import to_datum
    from trid3nt_contracts.execution import LayerURI

    _planned(monkeypatch)
    c = case(tmp_path / 'datum-merge', strict=True)
    first = _spotty(tmp_path / 'first.tif', hole=(slice(0, 0), slice(0, 0)))
    second = _spotty(tmp_path / 'second.tif', hole=(slice(0, 0), slice(0, 0)))
    async def fetch(env, head, source, request):
        crd = source == bad_source
        return LayerURI(layer_id=source, name=source, uri=first if crd else second,
                        layer_type='raster', units='m', quantity='elevation',
                        vertical_datum='CRD' if crd else 'NAVD88',
                        datum_offset_m=1.5 if crd else None, datum_offset_frame='NAVD88' if crd else None)
    monkeypatch.setattr(fill, '_chain_fetch', fetch)
    path = c.root / 'case.py'
    script = ('from pathlib import Path\nfrom trid3nt import case, find\n'
              'from trid3nt.routines.merge_surfaces import merge_surfaces\n'
              'c = case(Path(__file__).parent, strict=True)\n'
              f'm = c.model("telemac_dye_release", **{_DYE!r})\n'
              'm.bed = find("terrain").fetch("usgs.three_dep.one_3_arcsec").pipe(merge_surfaces, '
              'other=find("terrain").fetch("copernicus.cop_dem_glo_30"))\n').encode()
    path.write_bytes(script)
    model = Source(path, script, script).model('telemac_dye_release')
    asked = []
    if mode == 'review':
        async def choose(question, options, warnings):
            asked.append(question)
            return options[0]
        monkeypatch.setitem(review._HOST, 'show', choose)
    warned = []
    monkeypatch.setattr(review, 'warn', lambda text, hint=None: warned.append(text))
    with review.unattended() if mode == 'auto' else nullcontext():
        planned = model.run(plan=True)
    assert planned.form.ready, planned
    written = path.read_text()
    assert '.pipe(_trid3nt_to_datum' in written
    assert '# rank 1 of 1: align the vertical datum' in written
    merge = Source(path, path.read_bytes(), path.read_bytes()).model('telemac_dye_release')._chains['bed']
    moved = merge.parent if bad_source == 'usgs.three_dep.one_3_arcsec' else merge.args['other']
    assert moved.action is to_datum
    assert asked == [] and any('moved from CRD to NAVD88' in text or 'before the merge' in text for text in warned), warned
