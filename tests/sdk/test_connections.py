"""The inventory's nodes and the connections that reveal chains between them."""

from pathlib import Path
from typing import Annotated, Any

import pytest

from trid3nt.assist import inventory as inventory_module
from trid3nt.assist.connections import Need, candidates, declared_port, link_port, output_of, rank
from trid3nt.assist.inventory import inventory, node, python_node, source_port
from trid3nt.assist.ports import PASSES, Port, Raster, Terrain, satisfies
from trid3nt.entries import CATALOGS

ELEVATION = Port("raster", None, frozenset({"elevation"}))


def _ids(chains):
    return [[step.id for step in chain] for chain in chains]


def test_every_routine_is_a_node_stating_its_primary_port_and_the_folder_names_them():
    folder = {path.stem for path in Path(__file__).parents[2].joinpath("trid3nt", "routines").glob("[a-z]*.py")}
    assert set(CATALOGS["routine"]) == folder
    for step in inventory("routine"):
        assert step.primary is not None and step.primary.form != "unknown", step.id
        assert step.output.form != "unknown", step.id


def test_a_routine_states_what_it_takes_by_name_and_whether_its_output_keeps_the_meaning():
    merge, watershed, slope = node("merge_surfaces", "routine"), node("delineate_watershed", "routine"), node("grid_points", "routine")
    assert [port.name for port in merge.inputs] == ["layers", "other"] and merge.passes
    assert watershed.output == Port("vector", "polygon", frozenset({"hydrography"}))
    assert not watershed.passes and not slope.passes and slope.output == Port("raster")


def test_a_pass_through_node_gives_the_meaning_its_input_stated_and_an_unstated_one_gives_none():
    datum = node("to_datum", "routine")
    assert output_of(datum, Port("raster", None, frozenset({"bathymetry"}))).meaning == {"bathymetry"}
    assert output_of(datum, Port("raster")).meaning == frozenset()
    assert not satisfies(output_of(datum, Port("raster")), ELEVATION)


def test_a_source_states_the_data_classes_its_record_covers_and_a_request_narrows_them():
    assert source_port("usgs.three_dep.one_3_arcsec") == Port("raster", None, frozenset({"terrain"}))
    ehydro = source_port("usace.ehydro.survey_data")
    assert ehydro.form == "vector" and ehydro.geometry == "point" and ehydro.meaning == {"bathymetry", "channel survey"}
    assert source_port("usace.ehydro.survey_data", "bathymetry").meaning == {"bathymetry"}


def test_chains_are_revealed_by_walking_edges_and_never_written():
    found = _ids(candidates(Need(ELEVATION)))
    assert ["usace.ehydro.survey_data", "grid_soundings"] in found
    assert ["usgs.three_dep.one_3_arcsec", "condition_dem"] in found
    assert ["usgs.three_dep.one_3_arcsec"] in found and ["chs.nonna_10"] in found
    assert all(len(chain) == len(set(chain)) for chain in found)
    assert not any("native:slope" in chain for chain in found)


def test_a_value_in_hand_is_what_a_chain_starts_from():
    terrain = Port("raster", None, frozenset({"terrain"}))
    after_terrain = {chain[0].id for chain in candidates(Need(None, terrain)) if len(chain) == 1}
    assert {"condition_dem", "to_datum", "interpolate_surface", "native:slope"} <= after_terrain
    assert "delineate_watershed" in after_terrain and "grid_soundings" not in after_terrain
    assert _ids(candidates(Need(ELEVATION, terrain)))[:1] and all(len(chain) == 1 for chain in candidates(Need(ELEVATION, terrain)))
    basin = _ids(candidates(Need(Port("vector", "polygon", frozenset({"hydrography"})), terrain)))
    assert basin == [["delineate_watershed"]]


def test_unknown_never_satisfies_a_stated_requirement_so_a_missing_fact_hides_an_edge():
    nothing = Port()
    assert not any(chain[0].id == "to_datum" for chain in candidates(Need(None, nothing)))
    assert not any("native:slope" in chain for chain in _ids(candidates(Need(ELEVATION, Port("raster")))))
    assert candidates(Need(None, None)) == []


def test_a_qgis_algorithm_that_states_slope_is_not_elevation():
    slope = Port("raster", None, frozenset({"slope"}))
    assert ["usgs.three_dep.one_3_arcsec", "native:slope"] in _ids(candidates(Need(slope)))
    assert not satisfies(node("native:slope", "qgis").output, ELEVATION)
    assert node("native:slope", "qgis").facts["units"] == "degree"


def test_the_ranker_returns_the_candidates_it_was_given():
    need = Need(ELEVATION)
    found = candidates(need)
    assert rank(need, found) == found and rank(need, found[::-1]) == found[::-1]


def test_a_python_function_states_its_ports_in_its_signature_or_in_a_data_row():
    def lift(layer: Annotated[Any, Raster, Terrain], metres: float) -> Annotated[Any, Raster, PASSES]:
        """Raise a terrain raster."""

    step = python_node(lift)
    assert step.inputs == (Port("raster", None, frozenset({"terrain"}), "layer"),) and step.passes
    assert step.output.form == "raster" and step.help == "Raise a terrain raster."

    def bare(values, other=1):
        return values

    assert python_node(bare, row={"in": {"form": "vector", "geometry": "point"}, "out": {"form": "table"}}).inputs == (
        Port("vector", "point"),)
    assert python_node(bare).primary == Port(name="values") and python_node(bare).output == Port()
    with pytest.raises(ValueError):
        python_node(bare, row={"in": {"form": "cube"}})


def test_link_ports_follow_the_nodes_along_a_link_and_help_reads_the_same_query():
    from trid3nt import find
    from trid3nt.routines.condition_dem import condition_dem
    from trid3nt.routines.to_datum import to_datum

    link = find("terrain").fetch("usgs.three_dep.one_3_arcsec").pipe(condition_dem)
    assert link_port(link) == Port("raster", None, frozenset({"terrain"}))
    assert link_port(link.pipe(to_datum, target="NAVD88")).meaning == {"terrain"}
    assert link_port(link.pipe(lambda layer: layer)) == Port()
    assert link_port(find("terrain").fetch("usgs.three_dep.one_3_arcsec").pipe("native:slope")).meaning == {"slope"}
    helped = link.help()
    assert helped["output"] == {"form": "raster", "classes": ["terrain"], "geometry": None}
    assert {row["name"] for row in helped["operations"]} >= {"delineate_watershed", "native:slope"}


def test_a_declared_port_names_meanings_of_the_vocabulary_only():
    assert declared_port({"form": "raster", "classes": ["terrain"]}) == Port("raster", None, frozenset({"terrain"}))
    assert declared_port({"classes": ["slope", "elevation"]}).meaning == {"slope", "elevation"}
    for body in ({"form": "cube"}, {"classes": ["nonsense"]}, {"geometry": "ring"}, {"extra": 1}, []):
        with pytest.raises(ValueError):
            declared_port(body)


def test_every_meaning_a_node_or_a_source_states_is_in_the_vocabulary():
    from trid3nt.assist.connections import _vocabulary

    known = _vocabulary()
    assert {meaning for step in inventory("routine", "source", "qgis") for port in (*step.inputs, *step.outputs)
            for meaning in port.meaning} <= known


def test_the_inventory_is_read_once_and_refreshed_on_request():
    first = inventory("routine")
    assert inventory("routine") == first
    inventory_module.refresh()
    assert inventory("routine") is not first and [n.id for n in inventory("routine")] == [n.id for n in first]
