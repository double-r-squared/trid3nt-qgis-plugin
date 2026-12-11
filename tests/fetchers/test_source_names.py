"""A source is named for its publisher: the dotted folder path, derived from the publisher's own STAC-convention id."""

from __future__ import annotations

import keyword
from pathlib import Path

import pytest
import yaml

from trid3nt.assist.entry_help import help as entry_help
from trid3nt.errors import DeclarationError
from trid3nt.sources._router.spec import SpecLoadError, load_spec_from_path
from trid3nt.sources.declared import source_name, source_node, source_rows

ROWS = source_rows()


@pytest.mark.parametrize(("stac_id", "name"), [
    ("usgs/3dep/1-3-arcsec", "usgs.three_dep.one_3_arcsec"),
    ("noaa/ncei/cudem/1-9-arcsec", "noaa.ncei.cudem.one_9_arcsec"),
    ("copernicus/cop-dem-glo-30", "copernicus.cop_dem_glo_30"),
    ("hifld/Fire_Stations", "hifld.fire_stations"),
    ("noaa/ncei/etopo-2022", "noaa.ncei.etopo_2022"),
])
def test_the_name_is_the_stac_id_per_segment(stac_id, name):
    assert source_name(stac_id) == name


def test_an_empty_segment_is_refused():
    with pytest.raises(ValueError):
        source_name("usgs//x")


@pytest.mark.parametrize("name", sorted(ROWS))
def test_every_row_states_its_publishers_id_and_sits_at_its_dotted_path(name):
    raw = yaml.safe_load(ROWS[name].read_text())
    assert raw["id"] == name
    assert source_name(raw["stac_id"]) == name
    assert "/" not in name and all(part.isidentifier() and not keyword.iskeyword(part) for part in name.split("."))
    assert ROWS[name].parent.parts[-len(name.split(".")):] == tuple(name.split("."))
    assert load_spec_from_path(ROWS[name]).stac_id == raw["stac_id"]


def test_no_row_sits_on_a_prefix_of_another():
    assert not [name for name in ROWS if any(other.startswith(name + ".") for other in ROWS)]


def test_a_row_whose_id_is_not_its_stac_ids_name_refuses(tmp_path: Path):
    path = tmp_path / "record.yaml"
    path.write_text("id: usgs.other\nstac_id: usgs/3dep/1-3-arcsec\n")
    with pytest.raises(SpecLoadError, match="not the dotted name"):
        load_spec_from_path(path)


def test_the_publishers_are_the_first_segments_of_the_rows():
    root = source_node("")
    assert root["children"] == sorted({name.split(".")[0] for name in ROWS})
    assert root["sources"] == list(ROWS)


def test_a_prefix_lists_everything_beneath_it():
    usgs = source_node("usgs")
    assert usgs["sources"] == [name for name in ROWS if name.startswith("usgs.")]
    assert "usgs.comcat" in usgs["children"] and "usgs.three_dep" in usgs["children"]
    assert source_node("usgs.comcat")["children"] == [
        "usgs.comcat.earthquakes", "usgs.comcat.finite_fault", "usgs.comcat.moment_tensor", "usgs.comcat.origin"]


def test_a_row_and_an_unknown_prefix_are_no_node():
    assert source_node("usgs.comcat.origin") is None
    assert source_node("nobody") is None


def test_help_lists_a_prefix_and_states_a_rows_stac_id():
    listed = entry_help("source:usgs.comcat")
    assert listed["kind"] == "source" and listed["children"] == source_node("usgs.comcat")["children"]
    assert entry_help("source:")["children"] == source_node("")["children"]
    assert entry_help("usgs.comcat")["sources"] == source_node("usgs.comcat")["sources"]
    assert entry_help("source:usgs.three_dep.one_3_arcsec")["stac_id"] == "usgs/3dep/1-3-arcsec"
    with pytest.raises(DeclarationError):
        entry_help("source:nobody")


def test_the_old_prefixed_names_are_gone():
    assert not [name for name in ROWS if name.startswith("fetch_") or "fetch_" in name]
