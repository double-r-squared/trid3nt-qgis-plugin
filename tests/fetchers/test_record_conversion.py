"""Source records are the single declaration consumed by the router."""
import yaml
from trid3nt.sources._router.spec import load_spec_from_path


def test_record_loads_access_types_and_separate_corpus(tmp_path):
    record = {"id": "fetch_sample", "types": [{"data_class": "terrain", "provenance": "measured", "extent": {"kind": "surface"}, "footprint": [[[0, 0], [1, 0], [1, 1], [0, 1]]], "window": {"series": False}}], "geometry": "raster", "units": "m", "quantity": "elevation", "access": {"source_class": "sample", "shape": "raster-cog", "endpoints": {"data": {"url": "https://example.com"}}, "output": {"layer_type": "raster", "ext": "tif"}, "normalize": {"crs": "EPSG:4326"}, "cache": {"ttl_class": "static-30d"}, "payload_estimate": {"model": "bbox_area", "mb_per_sq_deg": 1}}}
    path = tmp_path / "record.yaml"
    path.write_text(yaml.safe_dump(record))
    (tmp_path / "corpus.yaml").write_text(yaml.safe_dump({"id": "fetch_sample", "intents": ["find terrain"], "docstring": "Terrain source", "caveats": ["Coverage varies"]}))
    spec = load_spec_from_path(path)
    assert spec.name == "fetch_sample"
    assert spec.coverage[0].data_class == "terrain"
    assert spec.normalize.units == "m" and spec.normalize.quantity == "elevation"
    assert spec.docstring == "Terrain source" and spec.caveats == ["Coverage varies"]
    assert spec.corpus == ["find terrain"]


def test_spec_only_intents_are_not_discarded():
    from trid3nt.sources._router.spec import compose_specs_from_tree
    from pathlib import Path

    source = Path(__file__).resolve().parents[2] / "trid3nt/sources"
    specs = compose_specs_from_tree(source)
    assert specs["fetch_landcover"].corpus
    assert specs["fetch_noaa_nwm_streamflow"].corpus
