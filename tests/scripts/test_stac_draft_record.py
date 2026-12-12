"""A STAC collection drafts a row: what it states is verbatim, what it cannot state is an open hole the row refuses to load with."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest
import yaml

from trid3nt.sources._router.spec import SpecLoadError, load_spec_from_path

ROOT = Path(__file__).resolve().parents[2]
COLLECTION = ROOT / "tests" / "fixtures" / "stac" / "jrc-gsw_collection.json"
API = "https://planetarycomputer.microsoft.com/api/stac/v1"


@pytest.fixture(scope="module")
def helper():
    spec = importlib.util.spec_from_file_location("stac_draft_record", ROOT / "scripts" / "stac_draft_record.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture()
def drafted(helper, tmp_path):
    record, corpus = helper.draft(json.loads(COLLECTION.read_text()), api=API, publisher="jrc")
    return helper.write(record, corpus, tmp_path), record, corpus


def test_what_the_collection_states_is_filled_verbatim(drafted):
    _, record, corpus = drafted
    assert record["stac_id"] == "jrc/jrc-gsw" and record["id"] == "jrc.jrc_gsw"
    assert record["geometry"] == "raster" and record["access"]["shape"] == "raster-cog"
    assert record["access"]["ingest"]["stac"] == {"root": API, "collection": "jrc-gsw"}
    cover = record["types"][0]
    assert cover["extent"]["rings"] == [[[-180.0, -56.0], [180.0, -56.0], [180.0, 78.0], [-180.0, 78.0], [-180.0, -56.0]]]
    assert (cover["window"]["earliest"], cover["window"]["latest"]) == ("1984-03-01T00:00:00Z", "2020-12-31T11:59:59Z")
    assert "license: proprietary" in corpus["caveats"] and "doi: 10.1038/nature20584" in corpus["caveats"]
    assert "Global" in corpus["intents"]


def test_what_it_cannot_state_is_an_open_hole(drafted):
    _, record, _ = drafted
    cover = record["types"][0]
    for hole in (cover["data_class"], cover["vertical_datum"], cover["provenance"], record["quantity"], record["access"]["auth"]):
        assert set(hole) == {"open_hole"} and hole["open_hole"]


def test_the_publisher_is_required(helper):
    with pytest.raises(KeyError):
        helper.draft({"title": "no id"}, api=API, publisher="jrc")


def test_a_row_with_an_open_hole_refuses_to_load_naming_it(drafted):
    folder, _, _ = drafted
    with pytest.raises(SpecLoadError) as refused:
        load_spec_from_path(folder / "record.yaml")
    assert "open hole" in str(refused.value) and "types[0].data_class" in str(refused.value)


def test_filling_every_hole_leaves_none_open(drafted):
    from trid3nt.sources._router.spec import open_holes

    _, record, _ = drafted
    paths = [where for where, _ in open_holes(record)]
    assert "types[0].data_class" in paths and "quantity" in paths and "access.auth" in paths
    assert open_holes({"quantity": "water_occurrence", "types": [{"data_class": "surface water"}]}) == []
