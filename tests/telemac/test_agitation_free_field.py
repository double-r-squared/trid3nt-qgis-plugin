"""The harbour template with and without a cut in its domain.

A domain with cuts reads a transect through them and reflects the coefficient
stated with it; a domain with none is solved free-field - no transect, no
reflecting face - and a coefficient stated with nothing cut, or a cut with no
coefficient, refuses."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from trid3nt.engines.telemac.errors import TelemacError


def _workflow():
    from trid3nt.entries import CATALOGS
    TEMPLATE_ENTRIES = CATALOGS["template"]

    return TEMPLATE_ENTRIES["artemis_harbor_agitation"].fn.workflow


_CLI = ("2 2 2 0.0 0.0 0.0 0.0 2 0.0 0.0 0.0 1 1\n"
        "2 2 2 0.0 0.0 0.0 0.0 2 0.0 0.0 0.0 2 2\n"
        "2 2 2 0.0 0.0 0.0 0.0 2 0.0 0.0 0.0 3 3\n")


def test_the_reflection_is_stated_or_not_and_no_structure_slot_exists():
    workflow = _workflow()
    row = workflow.input("reflection_coef")
    assert row.stated_only is True and row.required is False
    assert "structure" not in {row.name for row in workflow.inputs}


def test_a_free_field_boundary_reflects_nothing():
    from trid3nt.engines.telemac.modules.artemis import (
        KINC, KLOG, stamp_boundary_rows)

    rows = stamp_boundary_rows(_CLI, open_nodes=[0], structure_nodes=[],
                               height_m=2.0, reflection_coef=None).splitlines()
    kinds = [int(line.split()[0]) for line in rows]
    rp = [float(line.split()[6]) for line in rows]
    assert kinds == [KINC, KLOG, KLOG] and rp == [0.0, 0.0, 0.0]


def test_structure_faces_with_no_stated_reflection_refuse():
    from trid3nt.engines.telemac.modules.artemis import stamp_boundary_rows

    with pytest.raises(ValueError, match="never a default"):
        stamp_boundary_rows(_CLI, open_nodes=[0], structure_nodes=[2],
                            height_m=2.0, reflection_coef=None)


@pytest.mark.parametrize(("cuts", "reflection", "code"), [
    ({"type": "FeatureCollection", "features": []}, None, "ARTEMIS_REFLECTION_UNSTATED"),
    (None, 0.5, "ARTEMIS_REFLECTION_UNPAIRED")])
def test_a_reflection_without_its_cut_or_the_reverse_refuses(
        cuts, reflection, code):
    from trid3nt.engines.telemac.authoring.walked_boundary import (
        settle_harbour)

    with pytest.raises(TelemacError) as caught:
        asyncio.run(settle_harbour(
            mesh={}, files={}, cuts=cuts,
            wave_period_s=8.0, wave_height_m=1.0, wave_direction_deg=90.0,
            reflection_coef=reflection, result_basename="res.slf",
            deck="artemis_harbor_agitation", open_depth_threshold_m=-12.0))
    assert caught.value.error_code == code


def _recipe(untaken):
    from trid3nt.templates import mesh

    MESH = mesh("coast")

    env = SimpleNamespace(data={}, run={
        "domain": "domain-uri", "mesh_resolution_m": None, "mesh_grade": 0.2,
        "bed": "bed-uri",
        "open_depth_threshold_m": -12.0})
    return asyncio.run(_workflow()._recipe(env, MESH, untaken))


def test_the_coast_recipe_has_no_structure_op():
    with_structure = [op["op"] for op in _recipe(set())["ops"]]
    free_field = [op["op"] for op in _recipe({"transect"})["ops"]]
    assert free_field == with_structure
