"""The QGIS nodes read from the Processing registry, and the one algorithm the headless process runs."""

from pathlib import Path

import numpy as np
import pytest

from trid3nt import qgis_headless
from trid3nt.assist import inventory as inventory_module
from trid3nt.assist.inventory import inventory, node


def test_the_registry_lists_every_provider_the_machine_had_and_each_algorithm_becomes_a_node():
    registry = qgis_headless.registry()
    providers = {row["provider"] for row in registry["algorithms"]}
    assert {"native", "gdal"} <= providers and len(registry["algorithms"]) == len(inventory("qgis"))
    slope, clip, buffer = (node(name, "qgis") for name in ("native:slope", "native:clip", "native:buffer"))
    assert [port.name for port in slope.inputs] == ["INPUT"] and slope.output.form == "raster"
    assert [port.name for port in clip.inputs] == ["INPUT", "OVERLAY"] and clip.inputs[1].geometry == "polygon"
    assert clip.passes and clip.output.form == "vector" and buffer.output.geometry == "polygon"
    assert slope.facts["required"] == () and slope.facts["provider_version"].startswith("native:3.")


def test_a_machine_without_pyqgis_lists_the_algorithms_as_unavailable_and_not_missing(monkeypatch):
    monkeypatch.setattr(qgis_headless, "available", lambda: False)
    inventory_module.refresh()
    try:
        slope = node("native:slope", "qgis")
        assert not slope.available and "cannot run" in slope.why_not
        assert len(inventory("qgis")) == len(qgis_headless.registry()["algorithms"])
    finally:
        inventory_module.refresh()


def test_an_algorithm_that_reads_the_open_project_runs_only_in_the_live_session():
    rows = [row for row in qgis_headless.registry()["algorithms"]
            if any(item["type"] == "QgsProcessingParameterLayout" for item in row["parameters"])]
    assert rows and all(not node(row["id"], "qgis").available or "project" in node(row["id"], "qgis").why_not
                        for row in rows)


def test_a_statement_the_library_does_not_make_is_not_in_the_data_rows():
    import yaml

    rows = yaml.safe_load(Path(inventory_module.__file__).with_name("inventory_rows.yaml").read_text())
    assert "native:fillnodata" not in rows
    assert set(rows) <= {row["id"] for row in qgis_headless.registry()["algorithms"]}


@pytest.fixture
def pyqgis():
    if not qgis_headless.available():
        pytest.skip("PyQGIS is not importable by the system interpreter on this machine")


def test_the_headless_process_runs_one_algorithm_over_staged_files(pyqgis, tmp_path):
    import rasterio
    from rasterio.transform import from_origin

    source = tmp_path / "dem.tif"
    ramp = np.tile(np.arange(10, dtype="float32") * 10.0, (10, 1))
    with rasterio.open(source, "w", driver="GTiff", width=10, height=10, count=1, dtype="float32", crs=32610,
                       transform=from_origin(500000, 4000000, 30, 30)) as out:
        out.write(ramp, 1)
    out_dir = tmp_path / "out"
    out_dir.mkdir()
    answer = qgis_headless.run("native:slope", {"INPUT": str(source), "Z_FACTOR": 1.0}, out_dir)
    layer, = answer["layers"]
    assert layer["output"] == "OUTPUT" and layer["kind"] == "raster" and Path(layer["source"]).is_file()
    assert answer["provider_version"] == node("native:slope", "qgis").facts["provider_version"]
    with rasterio.open(layer["source"]) as done:
        interior = done.read(1)[2:-2, 2:-2]
    assert np.allclose(interior, np.degrees(np.arctan(10.0 / 30.0)), atol=0.1)


def test_an_algorithm_that_fails_in_qgis_raises_qgis_own_message(pyqgis, tmp_path):
    with pytest.raises(qgis_headless.QgisUnavailableError) as refused:
        qgis_headless.run("native:slope", {"INPUT": str(tmp_path / "missing.tif")}, tmp_path)
    assert refused.value.error_code == "QGIS_ALGORITHM_FAILED" and str(refused.value)


@pytest.mark.asyncio
async def test_a_piped_algorithm_publishes_its_output_as_a_case_layer_stating_what_its_row_states(
        pyqgis, tmp_path, fake_s3):
    import rasterio
    from rasterio.transform import from_origin
    from trid3nt.qgis import piped
    from trid3nt_contracts.execution import LayerURI

    source = tmp_path / "dem.tif"
    with rasterio.open(source, "w", driver="GTiff", width=10, height=10, count=1, dtype="float32", crs=32610,
                       transform=from_origin(500000, 4000000, 30, 30)) as out:
        out.write(np.tile(np.arange(10, dtype="float32") * 10.0, (10, 1)), 1)
    dem = LayerURI(layer_id="dem", name="dem", layer_type="raster", uri=str(source), quantity="elevation",
                   vertical_datum="NAVD88")
    layer = await piped("native:slope", dem, {"Z_FACTOR": 1.0})
    assert layer.algorithm == "native:slope" and layer.layer_type == "raster" and layer.crs == "EPSG:32610"
    assert (layer.quantity, layer.units) == ("slope", "degree") and layer.vertical_datum is None
