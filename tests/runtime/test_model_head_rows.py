"""Canonical MODFLOW input matching and explicitly stated alternatives."""

import pytest

from trid3nt import case, find
from trid3nt.entries import CATALOGS
from trid3nt.inputs import DepthBelowSurface, ThicknessBelowSurface, Transmissivity
from trid3nt.inputs.slots import CONDUCTIVITY, THICKNESS, WATER_TABLE, ingest_slot
from trid3nt.runtime.match import Need, ranked_choice, sources_with_coverage


@pytest.mark.parametrize("name,data_class,quantity,alternative", [
    ("water_table", "groundwater level", "water_table_elevation", "usgs.conus_surficial_groundwater.water_table_depth"),
    ("conductivity", "aquifer property", "aquifer_hydraulic_conductivity", "usgs.conus_surficial_groundwater.transmissivity"),
])
def test_automatic_matching_excludes_other_physical_measures(name, data_class, quantity, alternative):
    need = Need(slot=name, data_class=data_class, of=quantity, lon=-100.0, lat=35.0,
                frame="NAVD88", mesh_m=100.0)
    choice, survivors = ranked_choice(need, sources_with_coverage())
    assert not choice.picked and alternative not in survivors


@pytest.mark.parametrize("template", ["modflow_water_table", "modflow_plume"])
def test_each_template_declares_one_canonical_input_per_aquifer_measure(template):
    rows = {row.name: row for row in CATALOGS["template"][template].fn.workflow.inputs}
    assert rows["conductivity"].observes == "aquifer_hydraulic_conductivity"
    assert rows["water_table"].observes == "water_table_elevation"
    assert rows["thickness"].observes == "aquifer_saturated_thickness"
    # Thickness is stated or found, never defaulted: with nothing found the fill refuses the need by name.
    assert rows["thickness"].default is None and rows["thickness"].data_class == "aquifer property"
    assert not {"conductivity_layers", "layer_surfaces", "transmissivity", "water_table_depth",
                "saturated_thickness"} & rows.keys()


@pytest.mark.parametrize("slot,wire,form,value", [
    (CONDUCTIVITY, {"transmissivity": 140.0}, Transmissivity, 140.0),
    (WATER_TABLE, {"depth_below_surface": 2.0}, DepthBelowSurface, 2.0),
    (THICKNESS, {"thickness_below_surface": 30.0}, ThicknessBelowSurface, 30.0),
])
def test_explicit_object_forms_are_typed_at_ingestion(slot, wire, form, value):
    result = ingest_slot(slot, wire)
    assert isinstance(result, form) and result.value == value


def test_stating_typed_alternatives_replaces_each_default_find(tmp_path):
    model = case(tmp_path).model("modflow_water_table")
    model.conductivity = Transmissivity(find("aquifer property", of="aquifer_transmissivity").fetch(
        "usgs.conus_surficial_groundwater.transmissivity"))
    model.water_table = DepthBelowSurface(find("groundwater level", of="water_table_depth").fetch(
        "usgs.conus_surficial_groundwater.water_table_depth"))
    assert model._chains["conductivity"].form is Transmissivity
    assert model._chains["water_table"].form is DepthBelowSurface
    model.conductivity = 5.0
    assert "conductivity" not in model._chains and model.conductivity == 5.0
