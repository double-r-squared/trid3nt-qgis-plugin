"""A static site or a row of sites must fit on the proof sheet."""

from pathlib import Path

import numpy as np
import pytest

if not (Path(__file__).resolve().parents[2] / "dev").is_dir():
    pytest.skip("dev/ is absent: the dev tools are not on the remote",
                allow_module_level=True)

from dev.packet import render_all_layers_proof as proof  # noqa: E402


@pytest.mark.parametrize("bounds", [(0., 0., 0., 0.), (0., 0., 1., 0.), (0., 0., 0., 1.)])
def test_a_degenerate_site_layer_renders_a_sheet(monkeypatch, tmp_path, bounds):
    payload = {"bbox_ll": bounds, "count": 1, "vertices": 1, "wireframe": False}
    layer = {"name": "PGA hazard", "layer_type": "vector", "role": "primary"}
    monkeypatch.setattr(proof, "load_layer", lambda _: payload)

    def basemap(bbox, max_tiles):
        x, y = proof.MR.ll_to_merc(np.array([bbox[0], bbox[2]]), np.array([bbox[1], bbox[3]]))
        return np.zeros((2, 2, 3)), (x[0], x[1], y[0], y[1])

    monkeypatch.setattr(proof, "_basemap", basemap)
    monkeypatch.setattr(proof, "_draw", lambda *args, **kwargs: None)
    output = tmp_path / "sheet.png"
    result = proof.render_sheet([layer], output, title="site", max_tiles=1)
    assert output.is_file() and result["panels"] == 2
