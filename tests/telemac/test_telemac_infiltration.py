"""The infiltration surface, as the TELEMAC-2D wrapper produces it at the fill.

Every numeric assertion is a HAND-COMPUTED fixture. The steep-slope assertions
double as a parity check against the exact formula in the installed engine's
``runoff_scs_cn.f``, whose own branch is compiled off.
"""

from __future__ import annotations

import numpy as np
import pytest

from trid3nt.mesh.shared.nodes import reproject_nodes_to_utm
from trid3nt.engines.telemac.modules import T2D
from trid3nt.engines.telemac.errors import TelemacError
from trid3nt.runtime.module import SlotRefused
from trid3nt.engines.telemac.modules.telemac2d import (
    Infiltration, LANDCOVER_MANNING, _huang,
)


def test_huang_steep_slope_matches_telemac_rational():
    # CN2=80, slope 0.5 m/m -> CN2 * (322.79 + 15.63*0.5) / (0.5 + 323.52)
    a = 0.5
    factor = (322.79 + 15.63 * a) / (a + 323.52)
    assert _huang(80.0, a) == pytest.approx(80.0 * factor, abs=1e-9)


def test_huang_no_correction_below_014():
    assert _huang(80.0, 0.10) == pytest.approx(80.0, abs=1e-12)


def test_huang_clamps_above_14_and_caps_at_100():
    a_hi = 3.0
    factor_14 = (322.79 + 15.63 * 1.4) / (1.4 + 323.52)
    assert _huang(80.0, a_hi) == pytest.approx(80.0 * factor_14, abs=1e-9)
    assert _huang(99.0, 1.0) <= 100.0


#: Manning n by NLCD class as the cited tables state it: Kalyanapu, Burian and McPherson (2009) for shallow
#: overland flow where it has the class, else the HEC-RAS RAS Mapper range for the class (read at its mid).
_CITED_N = {11: 0.035, 21: 0.040, 22: 0.068, 23: 0.068, 24: 0.040, 31: 0.011, 41: 0.360, 42: 0.320,
            43: 0.400, 51: 0.035, 52: 0.400, 71: 0.368, 72: 0.035, 81: 0.325, 82: 0.030, 90: 0.086,
            95: 0.183}


def test_the_landcover_table_carries_the_cited_roughness_and_no_row_a_source_cannot_state():
    nlcd = LANDCOVER_MANNING["nlcd_class_code"]
    assert {code: row[0] for code, row in nlcd.items()} == _CITED_N
    assert nlcd[42] == (0.320, "forest")
    assert nlcd[24] == (0.040, "urban")
    assert nlcd[11] == (0.035, "river/open-water")
    assert all(len(row) == 2 for row in nlcd.values())
    # perennial ice/snow, unconsolidated shore, lichens and moss: no source states a roughness for them
    assert not {12, 32, 73, 74} & set(nlcd)


def test_no_shipped_row_stands_for_a_class_outside_the_table():
    import trid3nt.engines.telemac.modules.telemac2d as module

    assert not [name for name in vars(module) if "UNMAPPED" in name.upper()]


def test_reproject_to_utm_coweeta():
    # Coweeta NC ~ (-83.4, 35.05) -> UTM 17N = EPSG 32617.
    pts = np.array([[-83.40, 35.05], [-83.41, 35.06], [-83.39, 35.04]])
    xy, epsg = reproject_nodes_to_utm(pts)
    assert epsg == 32617
    assert xy.shape == (3, 2)
    # eastings ~ a few hundred km, northings ~ 3.88 M m in zone 17N.
    assert 2e5 < xy[:, 0].mean() < 8e5
    assert 3.8e6 < xy[:, 1].mean() < 3.95e6


#: Three nodes on a bed that rises 5 m over 10 m eastward: a 0.5 m/m slope.
_POINTS = np.array([[0.0, 0.0], [10.0, 0.0], [0.0, 10.0]])
_CELLS = np.array([[0, 1, 2]])
_BED = np.array([0.0, 5.0, 0.0])
_LONLAT = np.array([[-83.40, 35.05], [-83.399, 35.05], [-83.40, 35.051]])
#: The land cover under the three nodes: deciduous forest, developed low intensity and grassland.
_CODES = [41.0, 22.0, 71.0]
#: The GCN250 ARC II curve numbers under the same three nodes; no NLCD class implies them.
_CNS = [68.0, 77.0, 61.0]
_GCN_ARC_II = {"uri": "s3://gcn/gcn250.tif", "units": "curve_number_arc_ii"}


@pytest.fixture()
def surface(monkeypatch):
    """The composite's reads stood in for: the accepted mesh and the raster."""
    import trid3nt.mesh.shared.nodes as nodes_mod

    codes = list(_CODES)
    cns = list(_CNS)
    monkeypatch.setattr(nodes_mod, "read_accepted_mesh_nodes",
                        lambda _uri, utm_epsg=None: (_POINTS, _CELLS, _BED, _LONLAT))
    monkeypatch.setattr(nodes_mod, "sample_layer_at_nodes",
                        lambda layer, lonlat, interp="nearest", fill_holes=True:
                        np.array(cns if "gcn" in layer["uri"] else codes))
    from types import SimpleNamespace

    def _expand(**over):
        return T2D.COMPOSITES["infiltration"].apply(Infiltration(**{
            "landcover": {"uri": "s3://lc/nlcd.tif", "units": "nlcd_class_code"},
            "curve_numbers": _GCN_ARC_II,
            "table": LANDCOVER_MANNING, "unmapped": None,
            "uniform_cn": None, "steep_slope_correction": False,
            "antecedent_moisture": "normal", "initial_abstraction": 1, **over}),
            {"mesh": {"artifact": SimpleNamespace(utm_epsg=32617),
                      "display_uri": "s3://m/mesh.2dm"}})

    _expand.codes = codes
    _expand.cns = cns
    return _expand


def _cn_column(files) -> list[float]:
    return [float(row.split()[2]) for row in files["rog_cn_map.dat"].splitlines()[1:]]


def _manning_per_node(files) -> list[float]:
    zones = dict(line.split() for line in files["rog_zones.dat"].splitlines())
    coef = {line.split()[0]: float(line.split()[2])
            for line in files["rog_friction.tbl"].splitlines() if line[:1].isdigit()}
    return [coef[zones[str(i)]] for i in range(1, len(zones) + 1)]


def test_the_surface_is_distributed_from_the_land_cover_by_the_table(surface):
    """The CN2 column is the GCN250 layer at each node; n is the NLCD class under it: 41 forest 0.36, 22 developed low 0.068, 71 grassland 0.368."""
    slots, files = surface()
    assert _cn_column(files) == [68.0, 77.0, 61.0]
    assert _manning_per_node(files) == [0.36, 0.068, 0.368]
    # The LAW the zones are read under is the DECK's own statement, not this
    # composite's: it writes the roughness file and the zones that index it.
    assert "LAW_OF_BOTTOM_FRICTION" not in slots
    assert slots["ANTECEDENT_MOISTURE_CONDITIONS"] == 2
    assert slots["OPTION_FOR_INITIAL_ABSTRACTION_RATIO"] == 1
    assert slots["FORMATTED_DATA_FILE_2"] == "rog_cn_map.dat"
    assert set(files) == {"rog_cn_map.dat", "rog_friction.tbl", "rog_zones.dat"}
    # the scatter IS the mesh, so the interpolation the engine performs is identity
    assert files["rog_cn_map.dat"].splitlines()[1] == "0.000 0.000 68.000"


def test_a_node_on_a_class_the_table_has_no_row_for_refuses_naming_each_code_and_its_nodes(surface):
    """Nodata (0) under two nodes and Alaska lichens (73) under one: nothing ships a row for either."""
    surface.codes[:] = [0.0, 73.0, 0.0]
    with pytest.raises(TelemacError) as refused:
        surface()
    assert refused.value.error_code == "TELEMAC_LANDCOVER_CLASS_UNSTATED"
    message = str(refused.value)
    assert "0 under 2 nodes" in message and "73 under 1 node" in message
    assert "unmapped" in message


def test_a_hole_in_the_raster_is_never_filled_with_a_mean_class(surface, monkeypatch):
    """A node the raster has no class under reads as nodata (0) and refuses; a filled hole would be a class nobody observed."""
    import trid3nt.mesh.shared.nodes as nodes_mod

    monkeypatch.setattr(nodes_mod, "sample_layer_at_nodes",
                        lambda layer, lonlat, interp="nearest", fill_holes=True:
                        np.array(_CNS if "gcn" in layer["uri"] else [41.0, 22.0, 41.5 if fill_holes else np.nan]))
    with pytest.raises(TelemacError) as refused:
        surface()
    assert refused.value.error_code == "TELEMAC_LANDCOVER_CLASS_UNSTATED"
    assert "class 0 under 1 node" in str(refused.value)


def test_a_row_the_run_states_serves_those_nodes_and_is_said_to_be_the_runs_own(surface, monkeypatch):
    import trid3nt.engines.telemac.modules.telemac2d as module

    said: list[str] = []
    monkeypatch.setattr("trid3nt.inputs.run_notes.journal_note", said.append)
    surface.codes[:] = [41.0, 0.0, 73.0]
    _slots, files = surface(unmapped=(0.045, "open-land"))
    assert _cn_column(files) == [68.0, 77.0, 61.0]
    assert _manning_per_node(files) == [0.36, 0.045, 0.045]
    assert any("stated by the run" in note and "0, 73" in note and "Manning n 0.045" in note for note in said)
    assert module.LANDCOVER_MANNING["nlcd_class_code"].keys().isdisjoint({0, 73})


def test_a_gcn250_hole_refuses_naming_the_node_count(surface):
    """GCN250 nodata (255) under one node and a raster hole under another: no source states a curve number there."""
    surface.cns[:] = [255.0, 77.0, np.nan]
    with pytest.raises(TelemacError) as refused:
        surface()
    assert refused.value.error_code == "TELEMAC_CURVE_NUMBER_UNSTATED"
    assert "under 2 of 3 mesh nodes" in str(refused.value)
    assert "uniform_cn" in str(refused.value)


def test_a_uniform_curve_number_stands_where_the_gcn250_layer_has_holes(surface):
    surface.cns[:] = [255.0, np.nan, 255.0]
    _slots, files = surface(uniform_cn=70.0)
    assert _cn_column(files) == [70.0, 70.0, 70.0]


@pytest.mark.parametrize("units, word", [("curve_number_arc_i", "curve_number_arc_i"),
                                          ("curve_number_arc_iii", "curve_number_arc_iii"),
                                          (None, "no product")])
def test_a_dry_or_wet_gcn250_layer_refuses_by_name(surface, units, word):
    """The engine converts CN2 by the condition keyword; a dry or wet raster beside it would convert twice."""
    with pytest.raises(SlotRefused) as refused:
        surface(curve_numbers={"uri": "s3://gcn/gcn250.tif", "units": units}, antecedent_moisture="wet")
    assert word in str(refused.value) and "'average'" in str(refused.value)


def test_no_curve_number_layer_and_no_uniform_value_refuses(surface):
    with pytest.raises(SlotRefused, match="reads no curve-number layer"):
        surface(curve_numbers=None)


def test_the_gcn250_average_layer_states_its_product_and_the_dry_and_wet_state_theirs():
    from trid3nt.sources._router.spec import compose_specs_from_tree
    from trid3nt.sources._router import router

    spec = compose_specs_from_tree()["fetch_gcn250_curve_numbers"]
    stamped = {}
    for moisture in ("dry", "average", "wet"):
        params = router.validate_params(spec, {"bbox": [-83.5, 35.0, -83.4, 35.1], "antecedent_moisture": moisture})
        stamped[moisture] = router.build_layer_uri(spec, params, "s3://b/x.tif").units
    assert stamped == {"dry": "curve_number_arc_i", "average": "curve_number_arc_ii", "wet": "curve_number_arc_iii"}
    default = router.build_layer_uri(spec, router.validate_params(spec, {"bbox": [-83.5, 35.0, -83.4, 35.1]}), "s3://b/x.tif")
    assert default.units == "curve_number_arc_ii"


def test_a_uniform_curve_number_overrides_the_field_and_keeps_the_roughness(surface):
    _slots, files = surface(uniform_cn=75.0)
    assert _cn_column(files) == [75.0, 75.0, 75.0]
    assert _manning_per_node(files) == [0.36, 0.068, 0.368]


def test_the_steep_slope_correction_reads_the_meshs_own_gradient(surface):
    """The slope is the bed's over the one element every node belongs to, so
    all three take the same factor."""
    _slots, files = surface(steep_slope_correction=True)
    assert _cn_column(files) == pytest.approx(
        [round(_huang(cn, 0.5), 3) for cn in (68.0, 77.0, 61.0)])


def test_the_antecedent_moisture_words_map_to_the_engines_three_conditions(surface):
    assert surface(antecedent_moisture="dry")[0]["ANTECEDENT_MOISTURE_CONDITIONS"] == 1
    assert surface(antecedent_moisture="II")[0]["ANTECEDENT_MOISTURE_CONDITIONS"] == 2
    assert surface(antecedent_moisture="wet")[0]["ANTECEDENT_MOISTURE_CONDITIONS"] == 3
    assert surface(antecedent_moisture=3)[0]["ANTECEDENT_MOISTURE_CONDITIONS"] == 3


def test_a_fourth_moisture_word_refuses_rather_than_seating_amc_ii(surface):
    with pytest.raises(ValueError, match="not an SCS condition"):
        surface(antecedent_moisture="saturated")


def test_the_surface_names_no_runoff_model_and_the_template_does(surface):
    """Four rainfall-runoff models read the same field: which one runs is the
    template's assertion, not the composite's."""
    from trid3nt.templates import get

    steering = get("telemac_rain_on_grid").fn.workflow.steering

    slots, _files = surface()
    assert "RAINFALL_RUNOFF_MODEL" not in slots
    assert steering.ASSERTED["RAINFALL_RUNOFF_MODEL"] == 1


def test_the_land_cover_is_read_as_class_codes_never_blended(surface, monkeypatch):
    """Land cover is CATEGORICAL: a node between two classes takes one of them,
    never a code interpolated between them."""
    import trid3nt.mesh.shared.nodes as nodes_mod

    kernels: list[tuple[str, str, bool]] = []
    monkeypatch.setattr(nodes_mod, "sample_layer_at_nodes",
                        lambda layer, lonlat, interp="nearest", fill_holes=True:
                        kernels.append((layer["uri"], interp, fill_holes))
                        or np.array(_CNS if "gcn" in layer["uri"] else _CODES))
    surface()
    assert sorted(kernels) == [("s3://gcn/gcn250.tif", "nearest", False), ("s3://lc/nlcd.tif", "nearest", False)]


@pytest.mark.parametrize("layer, fragment", [
    ({"uri": "s3://lc/esri.tif", "units": "esri_io_lulc_class_code"},
     "no roughness table for esri_io_lulc_class_code land cover"),
    ({"uri": "s3://lc/unstated.tif"}, "states no classification"),
    ({"uri": "s3://lc/unstated.tif", "units": ""}, "states no classification"),
])
def test_a_land_cover_with_no_table_refuses_by_name(surface, layer, fragment):
    """An Esri raster is never read against the NLCD table, and a raster that states no classification is read against none."""
    with pytest.raises(SlotRefused) as refused:
        surface(landcover=layer)
    assert fragment in str(refused.value)
    assert "nlcd_class_code" in str(refused.value)
    assert "fetch_landcover" in str(refused.value)


def test_the_nlcd_path_is_unchanged_by_the_classification_key(surface):
    """The classification picks the table; the NLCD rows and their deck values are the ones that ran before."""
    _slots, files = surface(landcover={"uri": "s3://lc/nlcd.tif", "units": "nlcd_class_code"})
    assert _cn_column(files) == [68.0, 77.0, 61.0]
    assert _manning_per_node(files) == [0.36, 0.068, 0.368]


def test_the_outlet_rating_reads_the_same_classification_key():
    """The rating curve's roughness comes off the table the deck's does, so an Esri land cover refuses there too."""
    from trid3nt.engines.telemac.authoring.rating_curve import _outlet_manning

    with pytest.raises(SlotRefused, match="no roughness table for esri_io_lulc_class_code"):
        _outlet_manning({"uri": "s3://lc/esri.tif", "units": "esri_io_lulc_class_code"}, _LONLAT,
                        LANDCOVER_MANNING, None)
