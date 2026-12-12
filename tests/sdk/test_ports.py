from typing import Annotated, Any

from trid3nt.assist.connections import Need, candidates, rank
from trid3nt.assist.ports import (Bathymetry, Elevation, PASSES, Point, Port, Raster, Terrain, Vector, ancestors, is_a,
                                  port_of, satisfies)


def _port(form="raster", meaning=(), geometry=None):
    return Port(form, geometry, frozenset(meaning))


def test_a_child_meaning_is_its_parent_and_a_sibling_is_not():
    assert ancestors("bathymetry") == ("bathymetry", "elevation")
    assert is_a("channel survey", "elevation") and not is_a("elevation", "terrain")
    assert not is_a("bathymetry", "terrain")


def test_a_required_meaning_is_satisfied_only_by_a_producer_that_states_it_or_a_child():
    elevation = _port(meaning={"elevation"})
    assert satisfies(_port(meaning={"terrain"}), elevation)
    assert satisfies(_port(meaning={"terrain", "bathymetry"}), elevation)
    assert not satisfies(_port(meaning={"terrain", "soil"}), elevation)
    assert not satisfies(_port(meaning={"elevation"}), _port(meaning={"terrain"}))


def test_unknown_never_satisfies_a_stated_requirement_and_a_consumer_requiring_none_takes_the_form():
    assert not satisfies(_port(), _port(meaning={"elevation"}))
    assert satisfies(_port(), _port())
    assert satisfies(_port(meaning={"slope"}), _port())
    assert not satisfies(Port(), _port())


def test_forms_and_geometry_must_match():
    assert not satisfies(_port("vector"), _port("raster"))
    assert satisfies(_port("vector", geometry="point"), _port("vector"))
    assert not satisfies(_port("vector", geometry="polygon"), _port("vector", geometry="point"))
    assert not satisfies(_port("vector"), _port("vector", geometry="point"))


def test_an_annotation_states_a_port_and_its_pass_through():
    stated = port_of(Annotated[Any, Raster, Terrain, Bathymetry, PASSES], "layer")
    assert stated == (Port("raster", None, frozenset({"terrain", "bathymetry"}), "layer"), True)
    assert port_of(Annotated[Any, Vector, Point])[0].geometry == "point"
    assert port_of(Annotated[Any, Elevation])[0].form == "unknown"
    assert port_of(Any) is None and port_of(Annotated[float, "metres"]) is None


def test_the_interface_returns_chains_and_the_ranker_changes_no_candidate():
    need = Need(want=_port(meaning={"elevation"}))
    found = candidates(need)
    assert sorted(map(id, rank(need, found))) == sorted(map(id, found))
