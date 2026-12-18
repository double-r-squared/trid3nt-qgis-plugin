"""The OpenQuake job's pieces: the dictionary, the job.ini, the rupture, the site model, the exports read and the staging.

Offline. The finite-fault rows are two real subfaults of USGS's model of the 2019 Ridgecrest earthquake (ComCat ci38457511); the
export is the head of a real ``avg_gmf`` the engine wrote for a moment-tensor rupture of the 2020 Monte Cristo Range earthquake; the Vs30
grid is SYNTHETIC and exists to verify the plumbing only."""

from __future__ import annotations

import math
import xml.etree.ElementTree as ET

import numpy as np
import pytest
import rasterio
from rasterio.transform import from_origin

from trid3nt import case
from trid3nt.engines.openquake.authoring import finite_fault_rupture, moment_tensor_rupture, serialize, site_model_csv
from trid3nt.engines.openquake.authoring.rupture import mean_rake, moment_magnitude
from trid3nt.engines.openquake.authoring.staged_check import check_staged_run
from trid3nt.engines.openquake.errors import OpenquakeError
from trid3nt.engines.openquake.modules import OQ
from trid3nt.engines.openquake.modules.outputs import intensity_measures, points, unit_of

_NS = {"n": "http://openquake.org/xmlns/nrml/0.5"}

_SUBFAULTS = [
    {"segment": 1, "longitude": -117.6711, "latitude": 35.839, "depth_km": 1.1139, "strike": 139.0, "dip": 85.0, "rake": 186.2649,
     "slip_m": 1.794, "length_km": 5.0, "width_km": 2.23, "rupture_time_s": 4.6, "rise_time_s": 5.0},
    {"segment": 1, "longitude": -117.6347, "latitude": 35.805, "depth_km": 1.1139, "strike": 139.0, "dip": 85.0, "rake": 181.7026,
     "slip_m": 1.6493, "length_km": 5.0, "width_km": 2.23, "rupture_time_s": 4.8, "rise_time_s": 5.2}]
_FINITE = {"event_id": "ci38457511", "magnitude_mw": 7.0, "moment_nm": 4.1789483e19, "segments": [], "subfaults": _SUBFAULTS}
_ORIGIN = {"event_id": "ci38457511", "longitude": -117.5993333, "latitude": 35.7695, "depth_km": 8.0}

_AVG_GMF = """#,,,,,,"generated_by='OpenQuake engine 3.23.5', start_date='2026-12-15T11:27:10', checksum=758877185"
custom_site_id,lon,lat,gmv_PGA,gsd_PGA,gmv_PGV,gsd_PGV
9qevffgp,-1.18351E+02,3.75897E+01,3.43016E-02,1.00000E+00,2.55432E+00,1.00000E+00
9qey6g75,-1.18351E+02,3.76797E+01,4.08594E-02,1.00000E+00,3.00167E+00,1.00000E+00
"""


def test_the_dictionary_is_the_engines_own_job_surface():
    assert OQ.MODULE == "openquake" and len(OQ.MODULE_INPUT) == 194
    assert OQ.slot("gsim").type == "STRING" and OQ.slot("rupture_dict").type == "STRUCT"
    assert OQ.slot("intensity_measure_types").type == "ARRAY" and OQ.slot("truncation_level").type == "REAL"
    assert OQ.slot("number_of_ground_motion_fields").type == "INTEGER" and OQ.slot("ses_seed").engine_default == 42
    assert "scenario" in OQ.slot("calculation_mode").choices and OQ.slot("rupture_model_file").is_file
    assert "INTERNAL" not in {slot.desc for slot in OQ.MODULE_INPUT.values()} and "base_path" not in OQ.MODULE_INPUT
    assert not any(slot.mandatory for slot in OQ.MODULE_INPUT.values())


def test_a_keyword_the_engine_lacks_refuses_naming_the_nearest():
    with pytest.raises(Exception, match="Did you mean"):
        OQ.slot("number_of_ground_motion_field")


def test_a_template_value_the_dictionary_types_refuses_at_import():
    with pytest.raises(Exception, match="REAL"):
        type("Steering", (OQ,), {"truncation_level": "three"})


def test_the_job_is_written_as_the_engines_validators_read_it():
    text = serialize({"calculation_mode": "scenario", "intensity_measure_types": ["PGA", "SA(0.3)"], "mean": True,
                      "rupture_dict": {"lon": -117.8, "mag": 6.5}, "maximum_distance": 400})
    assert text.splitlines() == ["[job]", "calculation_mode = scenario", "intensity_measure_types = PGA, SA(0.3)", "mean = true",
                                 "rupture_dict = {'lon': -117.8, 'mag': 6.5}", "maximum_distance = 400"]
    with pytest.raises(OpenquakeError, match="nothing"):
        serialize({"gsim": None})
    with pytest.raises(OpenquakeError, match="line break"):
        serialize({"description": "a\nb"})


def test_a_finite_fault_is_one_planar_surface_per_subfault_at_its_own_magnitude():
    document, facts = finite_fault_rupture(_FINITE, _ORIGIN)
    root = ET.fromstring(document)
    rupture = root.find("n:multiPlanesRupture", _NS)
    surfaces = rupture.findall("n:planarSurface", _NS)

    assert float(rupture.find("n:magnitude", _NS).text) == 7.0 and len(surfaces) == 2 == facts["subfaults"]
    assert rupture.find("n:hypocenter", _NS).attrib == {"lon": "-117.599333", "lat": "35.769500", "depth": "8"}
    assert float(rupture.find("n:rake", _NS).text) == pytest.approx(facts["rake"], abs=1e-3)
    corners = {tag: surfaces[0].find(f"n:{tag}", _NS).attrib for tag in ("topLeft", "topRight", "bottomLeft", "bottomRight")}
    top, bottom = float(corners["topLeft"]["depth"]), float(corners["bottomLeft"]["depth"])
    assert math.isclose(top, 1.1139 - 2.23 / 2 * math.sin(math.radians(85)), abs_tol=1e-3)
    assert math.isclose(bottom, 1.1139 + 2.23 / 2 * math.sin(math.radians(85)), abs_tol=1e-3)
    from pyproj import Geod

    along = Geod(ellps="WGS84").inv(float(corners["topLeft"]["lon"]), float(corners["topLeft"]["lat"]),
                                    float(corners["topRight"]["lon"]), float(corners["topRight"]["lat"]))
    # the top edge runs the subfault's length along its strike
    assert math.isclose(along[2], 5000.0, rel_tol=1e-3) and math.isclose(along[0] % 360, 139.0, abs_tol=0.5)


def test_the_mean_rake_is_the_direction_of_the_slip_weighted_vectors():
    assert abs(mean_rake([{"slip_m": 1.0, "rake": 179.0}, {"slip_m": 1.0, "rake": -179.0}])) == pytest.approx(180.0)
    assert mean_rake([{"slip_m": 9.0, "rake": 10.0}, {"slip_m": 1.0, "rake": 100.0}]) < 20.0
    with pytest.raises(OpenquakeError, match="no net slip"):
        mean_rake([{"slip_m": 0.0, "rake": 10.0}])


def test_a_finite_fault_with_no_subfault_or_a_subfault_above_the_ground_refuses():
    with pytest.raises(OpenquakeError, match="no subfault"):
        finite_fault_rupture({"subfaults": []}, _ORIGIN)
    shallow = {**_FINITE, "subfaults": [{**_SUBFAULTS[0], "depth_km": 0.2}]}
    with pytest.raises(OpenquakeError, match="above the ground surface"):
        finite_fault_rupture(shallow, _ORIGIN)


_TENSOR = {"event_id": "nn00725272", "solutions": [
    {"code": "a", "scalar_moment_nm": 6.9e18, "planes": [{"strike": 340.0, "dip": 70.0, "rake": -30.0}, {"strike": 73.3, "dip": 78.18, "rake": -23.8}]},
    {"code": "b", "scalar_moment_nm": 7.0e18, "planes": [{"strike": 1.0, "dip": 2.0, "rake": 3.0}, {"strike": 4.0, "dip": 5.0, "rake": 6.0}]}]}
_TENSOR_ORIGIN = {"longitude": -117.8497, "latitude": 38.1689, "depth_km": 2.7}


def test_a_moment_tensor_is_the_engines_rupture_dict_on_the_stated_plane():
    rupture, facts = moment_tensor_rupture(_TENSOR, _TENSOR_ORIGIN, solution="a", plane=2)
    assert rupture == {"lon": -117.8497, "lat": 38.1689, "dep": 2.7, "mag": pytest.approx(moment_magnitude(6.9e18)),
                       "rake": -23.8, "strike": 73.3, "dip": 78.18}
    assert facts["plane"] == 2 and 6.4 < rupture["mag"] < 6.6


def test_a_moment_tensor_never_picks_the_plane_or_among_several_solutions():
    with pytest.raises(OpenquakeError, match="state plane") as plane:
        moment_tensor_rupture(_TENSOR, _TENSOR_ORIGIN, solution="a", plane=None)
    assert plane.value.error_code == "OPENQUAKE_MOMENT_TENSOR_PLANE"
    with pytest.raises(OpenquakeError, match="a, b") as solution:
        moment_tensor_rupture(_TENSOR, _TENSOR_ORIGIN, solution=None, plane=1)
    assert solution.value.error_code == "OPENQUAKE_MOMENT_TENSOR_SOLUTION"
    with pytest.raises(OpenquakeError, match="none the event holds"):
        moment_tensor_rupture(_TENSOR, _TENSOR_ORIGIN, solution="c", plane=1)
    lone = {"solutions": _TENSOR["solutions"][:1]}
    assert moment_tensor_rupture(lone, _TENSOR_ORIGIN, solution=None, plane=1)[1]["solution"] == "a"


def test_the_magnitude_is_the_iaspei_moment_magnitude():
    assert moment_magnitude(10 ** 9.1 * 10 ** 1.5) == pytest.approx(1.0)
    assert moment_magnitude(4.1789483e19) == pytest.approx(7.0, abs=0.05)
    with pytest.raises(OpenquakeError):
        moment_magnitude(0.0)


def _vs30(tmp_path, values, transform=None, crs="EPSG:4326"):
    path = tmp_path / "vs30.tif"
    array = np.array(values, dtype="float32")
    with rasterio.open(path, "w", driver="GTiff", height=array.shape[0], width=array.shape[1], count=1, dtype="float32",
                       crs=crs, transform=transform or from_origin(-118.0, 36.0, 0.5, 0.5), nodata=np.nan) as dst:
        dst.write(array, 1)
    return str(path)


def test_a_site_is_a_cell_of_ground_inside_the_extent_and_the_codes_are_no_site(tmp_path):
    # SYNTHETIC verification grid: 3 x 3 cells of half a degree, the ocean (600), a lake (603) and an unmeasured cell among them
    path = _vs30(tmp_path, [[300.0, 600.0, 450.0], [603.0, 760.0, np.nan], [250.0, 900.0, 1100.0]])
    text, counts = site_model_csv(path, (-118.0, 34.5, -116.5, 36.0))
    rows = text.splitlines()

    assert rows[0] == "lon,lat,vs30" and counts == {"kept": 6, "water_or_ice": 2, "unmeasured": 1}
    assert rows[1] == "-117.750000,35.750000,300" and "-117.250000,35.250000,760" in rows
    clipped, counts = site_model_csv(path, (-118.0, 35.5, -117.5, 36.0))
    assert clipped.splitlines()[1:] == ["-117.750000,35.750000,300"] and counts["kept"] == 1
    # a polygon keeps the cells whose centres it holds, not the cells of its bounding box
    triangle = {"type": "Polygon", "coordinates": [[[-118.0, 36.0], [-117.1, 36.0], [-118.0, 35.1], [-118.0, 36.0]]]}
    assert site_model_csv(path, (-118.0, 34.5, -116.5, 36.0), triangle)[0].splitlines()[1:] == ["-117.750000,35.750000,300"]
    assert site_model_csv(path, (-118.0, 35.1, -117.1, 36.0))[1]["kept"] == 2


def test_an_extent_over_no_ground_refuses_with_the_way_out(tmp_path):
    path = _vs30(tmp_path, [[600.0, 600.0], [601.0, 602.0]])
    with pytest.raises(OpenquakeError, match="reference_vs30_value") as refusal:
        site_model_csv(path, (-118.0, 35.0, -117.0, 36.0))
    assert refusal.value.error_code == "OPENQUAKE_VS30_NO_GROUND"


def test_a_vs30_raster_in_another_frame_is_read_in_longitude_and_latitude(tmp_path):
    from pyproj import Transformer

    x, y = Transformer.from_crs("EPSG:4326", "EPSG:32611", always_xy=True).transform(-117.5, 35.5)
    path = _vs30(tmp_path, [[400.0] * 4] * 4, transform=from_origin(x - 2000.0, y + 2000.0, 1000.0, 1000.0), crs="EPSG:32611")
    text, counts = site_model_csv(path, (-117.6, 35.4, -117.4, 35.6))
    assert counts["kept"] >= 1 and all(abs(float(row.split(",")[0]) + 117.5) < 0.1 for row in text.splitlines()[1:])


def test_the_export_is_one_point_per_site_for_each_intensity_measure():
    assert intensity_measures(_AVG_GMF) == ["PGA", "PGV"]
    pga = points(_AVG_GMF, "PGA")
    assert [f["geometry"]["coordinates"] for f in pga["features"]] == [[-118.351, 37.5897], [-118.351, 37.6797]]
    assert pga["features"][0]["properties"] == {"site": "9qevffgp", "value": 0.0343016, "unit": "g", "measure": "PGA", "geometric_std": 1.0}
    assert points(_AVG_GMF, "PGV")["features"][1]["properties"]["unit"] == "cm/s"
    with pytest.raises(OpenquakeError, match="no SA"):
        points(_AVG_GMF, "SA(0.3)")
    assert (unit_of("SA(0.3)"), unit_of("PGV"), unit_of("MMI")) == ("g", "cm/s", "")


def test_the_staged_check_refuses_a_file_the_job_names_and_the_run_lacks(tmp_path):
    (tmp_path / "job.ini").write_text("[job]\nrupture_model_file = rupture_model.xml\ngsim = BooreEtAl2014\n")
    with pytest.raises(OpenquakeError) as refusal:
        check_staged_run(tmp_path, steering="job.ini")
    assert refusal.value.error_code == "OPENQUAKE_FILE_UNSTAGED"
    (tmp_path / "rupture_model.xml").write_text("<nrml/>")
    check_staged_run(tmp_path, steering="job.ini")
    with pytest.raises(OpenquakeError) as missing:
        check_staged_run(tmp_path, steering="absent.ini")
    assert missing.value.error_code == "OPENQUAKE_JOB_MISSING"


_STATED = dict(calculation_mode="scenario", gsim="BooreEtAl2014", intensity_measure_types=["PGA"], truncation_level=0,
               number_of_ground_motion_fields=1, maximum_distance=400)
_RUPTURE = {"lon": -117.8, "lat": 38.1, "dep": 2.7, "mag": 6.5, "rake": -24.0, "strike": 73.0, "dip": 78.0}
_SITES = dict(region="-118 37.6, -117.4 37.6, -117.4 38.6, -118 38.6", region_grid_spacing=10, reference_vs30_value=760)


def test_a_bare_job_with_its_rupture_and_sites_stated_stages_the_job(tmp_path):
    form = case(tmp_path / "bare").model("openquake", **_STATED, rupture_dict=_RUPTURE, **_SITES).run(plan=True).form

    assert form.ready and form.checked, form
    assert set(form.deck.files) == {"job.ini"}


def test_a_bare_job_refuses_each_thing_it_leaves_unstated_by_its_own_code(tmp_path):
    def refusal(**stated):
        return case(tmp_path / "bare").model("openquake", **stated).run(plan=True).form.refusal

    assert "rupture_dict" in refusal(**_STATED)[1] and refusal(**_STATED)[0] == "OPENQUAKE_RUPTURE_UNSTATED"
    both = refusal(**_STATED, rupture_dict=_RUPTURE, rupture_model_file="rupture_model.xml")
    assert both[0] == "OPENQUAKE_RUPTURE_UNSTATED"
    unsited = refusal(**_STATED, rupture_dict=_RUPTURE)
    assert unsited[0] == "OPENQUAKE_SITES_UNSTATED"
    unmeasured = refusal(**_STATED, rupture_dict=_RUPTURE, region=_SITES["region"], region_grid_spacing=10)
    assert unmeasured[0] == "OPENQUAKE_VS30_UNSTATED" and "never defaulted" in unmeasured[1]
    gsim = {k: v for k, v in _STATED.items() if k != "gsim"}
    assert "State gsim" in refusal(**gsim, rupture_dict=_RUPTURE, **_SITES)[1]


def test_a_job_naming_a_file_it_does_not_stage_refuses_before_the_gate(tmp_path):
    form = case(tmp_path / "bare").model("openquake", **_STATED, rupture_model_file="rupture_model.xml", **_SITES).run(plan=True).form
    assert not form.ready and form.refusal[0] == "OPENQUAKE_FILE_UNSTAGED"


# THE WORKFLOW'S TWO DERIVATIONS, over the records a run reads, with the fetch and the read of a row stood in for.

import asyncio  # noqa: E402
from types import SimpleNamespace  # noqa: E402

from trid3nt.engines.openquake import workflow as wf  # noqa: E402
from trid3nt.engines.openquake.bare import BareOpenquakeWorkflow  # noqa: E402
from trid3nt.runtime.fill import Fill  # noqa: E402


class _Refused(Exception):
    def __init__(self, code):
        super().__init__(code)
        self.error_code = code


def _workflow():
    from trid3nt.engines.openquake.bare import DECLARED

    return DECLARED["openquake"].build()


def _fetches(monkeypatch, **held):
    """Stand in for the router: each source name answers its record, or raises the code it is given."""
    asked = []

    async def fetch(env, row, runner, **kwargs):
        asked.append(runner)
        answer = held[runner]
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(wf, "_fetch", fetch)
    return asked


def _derive(workflow, run, keywords, tmp_path):
    state = Fill(workflow)
    env = SimpleNamespace(run=run, sources={})
    asyncio.run(workflow._records(env, run["event_id"]))
    workflow._derive("Rupture", {"event_id": "event_id", "plane": "plane", "solution": "solution"}, env, state, tmp_path, keywords)
    return state, env


def test_an_event_with_a_finite_fault_model_is_its_multi_planar_rupture(monkeypatch, tmp_path):
    asked = _fetches(monkeypatch, **{wf._ORIGIN: _ORIGIN, wf._FINITE: _FINITE})
    keywords: dict = {}
    state, env = _derive(_workflow(), {"event_id": "ci38457511"}, keywords, tmp_path)

    assert keywords == {"rupture_model_file": "rupture_model.xml"} and asked == [wf._ORIGIN, wf._FINITE]
    assert "moment_tensor" not in env.run
    assert ET.parse(tmp_path / "rupture_model.xml").getroot().find("n:multiPlanesRupture", _NS) is not None
    verdict = state.inputs["rupture/event"]
    assert verdict.origin.value == "derived" and verdict.source == wf._FINITE and verdict.value["subfaults"] == 2


def test_an_event_usgs_never_inverted_falls_to_its_moment_tensor_on_the_stated_plane(monkeypatch, tmp_path):
    asked = _fetches(monkeypatch, **{wf._ORIGIN: _TENSOR_ORIGIN, wf._FINITE: _Refused("FINITE_FAULT_NO_PRODUCT"),
                                     wf._TENSOR: _TENSOR})
    keywords: dict = {}
    state, _ = _derive(_workflow(), {"event_id": "nn00725272", "solution": "a", "plane": 2}, keywords, tmp_path)

    assert keywords["rupture_dict"]["strike"] == 73.3 and "rupture_model_file" not in keywords and not list(tmp_path.iterdir())
    assert asked == [wf._ORIGIN, wf._FINITE, wf._TENSOR] and state.inputs["rupture/event"].source == wf._TENSOR


def test_the_tensor_stands_in_only_for_a_missing_model_and_never_picks_the_plane(monkeypatch, tmp_path):
    _fetches(monkeypatch, **{wf._ORIGIN: _TENSOR_ORIGIN, wf._FINITE: _Refused("FINITE_FAULT_UPSTREAM_ERROR"), wf._TENSOR: _TENSOR})
    with pytest.raises(_Refused):
        _derive(_workflow(), {"event_id": "x", "solution": "a", "plane": 1}, {}, tmp_path)
    _fetches(monkeypatch, **{wf._ORIGIN: _TENSOR_ORIGIN, wf._FINITE: _Refused("FINITE_FAULT_NO_PRODUCT"), wf._TENSOR: _TENSOR})
    with pytest.raises(OpenquakeError, match="state plane"):
        _derive(_workflow(), {"event_id": "x", "solution": "a"}, {}, tmp_path)


def test_the_vs30_raster_inside_the_extent_becomes_the_site_model(tmp_path):
    # SYNTHETIC verification grid
    path = _vs30(tmp_path, [[300.0, 600.0], [450.0, 760.0]])
    run = {"vs30": path, "extent": SimpleNamespace(bbox=(-118.0, 35.0, -117.0, 36.0)), "domain": None}
    work, keywords = tmp_path / "run", {}
    work.mkdir()
    state = Fill(_workflow())
    _workflow()._derive("Sites", {"vs30": "vs30", "extent": "extent", "domain": "domain"}, SimpleNamespace(run=run, sources={}), state, work, keywords)

    assert keywords == {"site_model_file": "site_model.csv"}
    assert (work / "site_model.csv").read_text().splitlines()[0] == "lon,lat,vs30" and len((work / "site_model.csv").read_text().splitlines()) == 4
    assert state.inputs["sites/vs30"].value == {"sites": 3, "extent": [-118.0, 35.0, -117.0, 36.0]}


def test_a_vs30_raster_and_the_engines_own_sites_are_one_question_asked_twice():
    refusal = BareOpenquakeWorkflow._site_refusal
    assert refusal({"region": "x"}, {"vs30": "s3://a/b.tif", "extent": (1, 2, 3, 4)}).error_code == "OPENQUAKE_SITES_AMBIGUOUS"
    assert refusal({}, {"vs30": "s3://a/b.tif"}).error_code == "OPENQUAKE_EXTENT_UNSTATED"
    assert refusal({}, {"vs30": "s3://a/b.tif", "extent": (1, 2, 3, 4)}) is None
    assert refusal({"sites": "1 2", "reference_vs30_value": 600}, {}) is None
    assert refusal({"site_model_file": "s.csv"}, {}) is None


def test_the_template_is_the_bare_model_with_its_judgments_stated(tmp_path):
    from trid3nt.entries import CATALOGS

    workflow = CATALOGS["template"]["openquake_scenario_shaking"].fn.workflow
    asserted = workflow.template.STEERING.ASSERTED
    assert asserted["gsim"] == "BooreEtAl2014" and asserted["calculation_mode"] == "scenario"
    assert asserted["truncation_level"] == 0 and asserted["number_of_ground_motion_fields"] == 1
    assert asserted["intensity_measure_types"] == ["PGA", "PGV", "SA(0.3)", "SA(1.0)"]
    vs30 = next(row for row in workflow.inputs if row.name == "vs30")
    link = vs30.default
    assert (link.kind, link.action) == ("fetch", "usgs.global_vs30")
    assert link.parent.parent.options["data_class"] == "soil" and link.parent.parent.options["of"] == "vs30"
    assert {row.name for row in workflow.template.INTERFACE.rows} == {"event_id", "plane", "solution", "extent", "domain", "vs30", "files"}
    assert {row.name for row in workflow.inputs} >= {"event_id", "plane", "solution", "extent", "domain", "vs30"}


def test_the_template_refuses_an_event_less_run_naming_the_ways_to_state_its_rupture(tmp_path):
    from trid3nt.entries import CATALOGS

    workflow = CATALOGS["template"]["openquake_scenario_shaking"].fn.workflow
    refused = workflow.judged(Fill(workflow))
    assert refused["rupture"].code == "OPENQUAKE_RUPTURE_UNSTATED" and "event_id" in refused["rupture"].reason
    assert "gsim" not in refused and "calculation_mode" not in refused


def test_the_exports_publish_as_one_point_layer_per_intensity_measure(monkeypatch):
    import trid3nt.render.formats as formats

    published = {}

    async def publish(*, run_id, engine, name, items):
        published.update(run_id=run_id, engine=engine, name=name, items=list(items))
        return SimpleNamespace(layers=tuple(f"layer-{item.caption}" for item in items))

    monkeypatch.setattr(formats, "publish", publish)
    monkeypatch.setattr(wf, "_exports", lambda run_id, stem: [f"{run_id}/{stem}1.csv"])
    monkeypatch.setattr(wf, "_text", lambda key: _AVG_GMF)
    layers = asyncio.run(wf.publish_outputs(run={"run_id": "r1"}, name="shaking"))

    assert layers == ["layer-mean PGA ground motion", "layer-mean PGV ground motion"]
    pga, pgv = published["items"]
    assert (published["engine"], published["run_id"]) == ("openquake", "r1")
    assert pga.role == "primary" and pga.style == {"kind": "reference", "geometry": "point"} and pga.product.units == "g"
    assert pgv.product.units == "cm/s" and len(pgv.product.features["features"]) == 2


def test_a_run_that_exported_no_mean_field_refuses_rather_than_publish_nothing(monkeypatch):
    monkeypatch.setattr(wf, "_exports", lambda run_id, stem: [])
    with pytest.raises(OpenquakeError) as refusal:
        asyncio.run(wf.publish_outputs(run={"run_id": "r1"}, name="shaking"))
    assert refusal.value.error_code == "OPENQUAKE_EXPORT_MISSING"


def test_event_fetch_rows_are_replayed_as_inputs_in_a_standalone_case(tmp_path):
    import os
    import subprocess
    import sys

    from trid3nt.assist.codegen import _render
    from trid3nt.runtime.fill import SourceRequest
    from trid3nt.workspace.model import Form

    root = tmp_path / "case"
    model = case(root).model("openquake_scenario_shaking")
    choices = {name: (SourceRequest(source, 1, 1, {"event_id": "ci38457511"}),)
               for name, source in (("origin_fetch", wf._ORIGIN), ("finite_fault_fetch", wf._FINITE),
                                    ("moment_tensor_fetch", wf._TENSOR))}
    text = _render("openquake_scenario_shaking", model, {}, Form({}, ready=True, choices=choices))
    root.mkdir(parents=True, exist_ok=True)
    script = root / "case.py"
    script.write_text(text)
    project = str(__import__("pathlib").Path(__file__).resolve().parents[2])
    env = {**os.environ, "PYTHONPATH": os.pathsep.join((project, os.environ.get("PYTHONPATH", "")))}
    result = subprocess.run([sys.executable, "-c", "import runpy, sys; runpy.run_path(sys.argv[1])", str(script)],
                            cwd=root, env=env, text=True, capture_output=True, check=False)
    assert result.returncode == 0, result.stderr
    assert all(f"m.{name}" in text for name in choices)


def test_maximum_distance_bounds_corners_and_preserves_stated_distance():
    from pyproj import Geod

    extent = (-118.2, 35.3, -117.0, 36.3)
    geod = Geod(ellps="WGS84")
    expected = math.ceil(max(math.hypot(geod.inv(_ORIGIN["longitude"], _ORIGIN["latitude"], x, y)[2] / 1000,
                                        _ORIGIN["depth_km"])
                             for x in (extent[0], extent[2]) for y in (extent[1], extent[3])))
    assert wf._maximum_distance(SimpleNamespace(bbox=extent), _ORIGIN) == expected
    workflow = _workflow()
    state = Fill(workflow)
    state.inputs["maximum_distance"] = wf.Verdict(wf.ACCEPTED, 42)
    assert wf._own(workflow, state)["maximum_distance"] == 42


def test_written_case_plan_derives_distance_from_event_and_extent(monkeypatch, tmp_path):
    import runpy
    from trid3nt.assist.codegen import _render
    from trid3nt.workspace.model import Form

    _fetches(monkeypatch, **{wf._ORIGIN: _ORIGIN, wf._FINITE: _FINITE})
    root = tmp_path / "case"
    values = {k: v for k, v in _STATED.items() if k != "maximum_distance"}
    args = {**values, **_SITES, "event_id": "ci38457511", "extent": [-118.2, 35.3, -117.0, 36.3]}
    model = case(root).model("openquake")
    text = _render("openquake", model, args, Form({}, ready=True))
    root.mkdir(parents=True, exist_ok=True)
    script = root / "case.py"
    script.write_text(text.replace("m.run()", "m.run(plan=True)"))
    monkeypatch.chdir(root)
    form = runpy.run_path(str(script), run_name="__main__")["result"].form
    assert form.ready and form.checked, form
    assert form["derived/maximum_distance"].value == wf._maximum_distance((-118.2, 35.3, -117.0, 36.3), _ORIGIN)


# Recorded from the pinned image's AreaSourceClassicalPSHA demo at (0, 0).
_HAZARD_MAP = """# generated by OpenQuake 3.23.5
lon,lat,PGA-0.1,PGA-0.02,SA(1.0)-0.1
0.00000,0.00000,3.343993E-01,5.231194E-01,2.096170E-01
"""
_HAZARD_CURVE = """# generated by OpenQuake 3.23.5
lon,lat,depth,poe-0.0050000,poe-0.0057376
0.00000,0.00000,0.00000,9.999998E-01,9.999998E-01
"""


def test_classical_map_and_curve_read_recorded_exports():
    from trid3nt.engines.openquake.modules.outputs import hazard_curve, hazard_maps

    maps = hazard_maps(_HAZARD_MAP)
    assert [(m, p) for m, p, _ in maps] == [("PGA", "0.1"), ("PGA", "0.02"), ("SA(1.0)", "0.1")]
    feature = maps[0][2]["features"][0]
    assert feature["geometry"]["coordinates"] == [0.0, 0.0]
    assert feature["properties"]["value"] == pytest.approx(0.3343993)
    assert feature["properties"]["poe"] == 0.1 and feature["properties"]["unit"] == "g"
    assert hazard_curve(_HAZARD_CURVE, "PGA")


def test_classical_requires_source_and_gmpe_models_and_not_a_rupture():
    from trid3nt.entries import CATALOGS

    workflow = CATALOGS["template"]["openquake_hazard_map"].fn.workflow
    refused = workflow.judged(Fill(workflow))
    assert "rupture" not in refused
    for name in ("source_model_logic_tree_file", "gsim_logic_tree_file"):
        assert refused[name].code == "OPENQUAKE_KEYWORD_UNSTATED" and "files" in refused[name].reason
    assert OQ.slot("source_model_logic_tree_file").is_file and OQ.slot("gsim_logic_tree_file").is_file


def test_source_model_tree_dependencies_are_checked(tmp_path):
    (tmp_path / "job.ini").write_text("[job]\nsource_model_logic_tree_file = tree.xml\n")
    (tmp_path / "tree.xml").write_text('<logicTreeBranchSet uncertaintyType="sourceModel"><uncertaintyModel>source.xml</uncertaintyModel></logicTreeBranchSet>')
    with pytest.raises(OpenquakeError) as refusal:
        check_staged_run(tmp_path, steering="job.ini")
    assert refusal.value.error_code == "OPENQUAKE_FILE_UNSTAGED"
    (tmp_path / "source.xml").write_text("<sourceModel/>")
    check_staged_run(tmp_path, steering="job.ini")


def test_classical_template_written_case_loads_in_a_separate_process(tmp_path):
    import os
    import subprocess
    import sys
    from pathlib import Path
    from trid3nt.assist.codegen import _render
    from trid3nt.workspace.model import Form

    root = tmp_path / "case"
    model = case(root).model("openquake_hazard_map")
    text = _render("openquake_hazard_map", model, {}, Form({}, ready=True))
    root.mkdir(parents=True, exist_ok=True)
    script = root / "case.py"
    script.write_text(text)
    project = str(Path(__file__).resolve().parents[2])
    env = {**os.environ, "PYTHONPATH": os.pathsep.join((project, os.environ.get("PYTHONPATH", "")))}
    result = subprocess.run([sys.executable, "-c", "import runpy, sys; runpy.run_path(sys.argv[1])", str(script)],
                            cwd=root, env=env, text=True, capture_output=True, check=False)
    assert result.returncode == 0, result.stderr


def test_classical_written_case_replays_its_checked_plan(monkeypatch, tmp_path):
    import runpy
    from trid3nt.assist.codegen import _render
    from trid3nt.workspace.model import Form

    raster = _vs30(tmp_path, [[300.0, 450.0], [500.0, 760.0]])
    tree = tmp_path / "tree.xml"
    tree.write_text('<logicTreeBranchSet uncertaintyType="sourceModel"><uncertaintyModel>source.xml</uncertaintyModel></logicTreeBranchSet>')
    source = tmp_path / "source.xml"
    source.write_text("<sourceModel/>")
    gsim = tmp_path / "gsim.xml"
    gsim.write_text("<logicTree/>")
    root = tmp_path / "case"
    model = case(root).model("openquake_hazard_map")
    args = {"vs30": str(raster), "extent": [-118.0, 35.0, -117.0, 36.0],
            "files": {"tree.xml": str(tree), "source.xml": str(source), "gsim.xml": str(gsim)},
            "source_model_logic_tree_file": "tree.xml", "gsim_logic_tree_file": "gsim.xml",
            "investigation_time": 50., "intensity_measure_types_and_levels": {"PGA": [0.01, 0.1, 1.0]},
            "truncation_level": 3., "maximum_distance": 200.}
    text = _render("openquake_hazard_map", model, args, Form({}, ready=True))
    root.mkdir(parents=True, exist_ok=True)
    script = root / "case.py"
    script.write_text(text.replace("m.run()", "m.run(plan=True)"))
    monkeypatch.chdir(root)
    form = runpy.run_path(str(script), run_name="__main__")["result"].form
    assert form.ready and form.checked, form
    assert {"job.ini", "tree.xml", "source.xml", "gsim.xml", "site_model.csv"} <= set(form.deck.files)


def test_classical_exports_publish_maps_and_curves(monkeypatch):
    import trid3nt.render.formats as formats

    made = []

    async def publish(*, run_id, engine, name, items):
        made.extend(items)
        return SimpleNamespace(layers=("layer",))

    monkeypatch.setattr(formats, "publish", publish)
    monkeypatch.setattr(wf, "_exports", lambda run_id, stem: [f"{stem}_1.csv"] if stem == "hazard_map-mean_" else ["hazard_curve-mean-PGA_1.csv"])
    monkeypatch.setattr(wf, "_text", lambda key: _HAZARD_MAP if key.startswith("hazard_map") else _HAZARD_CURVE)
    assert asyncio.run(wf.publish_outputs(run={"run_id": "r1"}, name="hazard", classical=True)) == ["layer"]
    assert len(made) == 4 and made[0].caption == "PGA hazard at 0.1 probability of exceedance"
    assert made[-1].caption == "PGA hazard curve" and isinstance(made[-1].product, formats.Chart)


def test_classical_curve_export_is_found_and_persisted_by_render(monkeypatch, fake_s3):
    from trid3nt.render import formats
    from trid3nt.runtime import run_output
    from trid3nt.store import objects

    fake_s3.store.update({"r1/hazard_map-mean_1.csv": _HAZARD_MAP.encode(),
                          "r1/hazard_curve-mean-PGA_1.csv": _HAZARD_CURVE.encode()})
    monkeypatch.setattr(fake_s3, "list_objects_v2", lambda *, Bucket, Prefix: {
        "Contents": [{"Key": key} for key in fake_s3.store if key.startswith(Prefix)]}, raising=False)
    monkeypatch.setattr(objects, "client", lambda: fake_s3)
    saved = {}

    async def persist(run_id, *, charts):
        saved.update(charts)

    monkeypatch.setattr(run_output, "persist_run_products", persist)
    monkeypatch.setattr(formats, "_record_views", lambda *args: None)
    layers = asyncio.run(wf.publish_outputs(run={"run_id": "r1"}, name="hazard", classical=True))
    assert len(layers) == 3
    assert "pga_hazard_curve" in saved
    assert saved["pga_hazard_curve"]["title"] == "PGA hazard curve"
