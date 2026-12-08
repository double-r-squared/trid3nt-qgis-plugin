"""A processing-request answered by the session: the pure client seam offline,
and the QGIS-bound run in a subprocess under the interpreter that carries
``qgis.core`` and the Processing plugin, skipped honestly when absent."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
import unittest

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, os.path.dirname(__file__))

from plugin.net import trid3nt_client as tc  # noqa: E402
from stub_server import (  # noqa: E402
    PROCESSING_ALG_REQUEST_ROW,
    STUB_PROCESSING_ALG_REQUEST_ID,
    STUB_TOKEN,
    StubAgentServer,
)


class TestProcessingRoundTrip(unittest.TestCase):
    """The algorithm request surfaces as its own kind and the response resumes
    the paused turn with the layer summary."""

    def setUp(self):
        self.server = StubAgentServer()
        self.server.start()
        self.addCleanup(self.server.stop)
        self.client = tc.AgentClient(self.server.url, token=STUB_TOKEN)
        self.addCleanup(self.client.close)
        self.client.connect()
        self.client.create_case("processing test")

    def _await_kind(self, kind, deadline_s=10.0):
        deadline = time.monotonic() + deadline_s
        while time.monotonic() < deadline:
            ev = self.client.next_event(timeout=1.0)
            if ev is not None and ev.kind == kind:
                return ev
        self.fail(f"no {kind!r} event within {deadline_s}s")

    def test_algorithm_request_and_response(self):
        self.client.send_chat("please run-algorithm the slope")
        ev = self._await_kind("processing-request")
        self.assertEqual(ev.data["request_id"], STUB_PROCESSING_ALG_REQUEST_ID)
        self.assertEqual(ev.data["kind"], "algorithm")
        self.assertEqual(ev.data["algorithm"], PROCESSING_ALG_REQUEST_ROW["algorithm"])
        self.assertEqual(ev.data["params"], {"INPUT": "/case/staged-dem.tif", "Z_FACTOR": 1.0})
        self.assertEqual(ev.data["provider_version"], "native:3.40:stub")
        self.assertEqual(ev.data["output"], "OUTPUT")
        self.client.send_processing_response(
            ev.data["request_id"], "ok",
            result={"layer_name": "Slope", "kind": "raster", "band_count": 1},
        )
        chunk = self._await_kind("chunk")
        self.assertEqual(chunk.data["delta"], "Algorithm done: Slope on the map.")
        self._await_kind("turn-complete")
        sent = self.server.processing_responses[-1]
        self.assertEqual(sent["request_id"], STUB_PROCESSING_ALG_REQUEST_ID)
        self.assertEqual(sent["status"], "ok")
        self.assertEqual(sent["result"]["layer_name"], "Slope")

    def test_error_response_resumes_the_turn_honestly(self):
        self.client.send_chat("please run-algorithm the slope")
        ev = self._await_kind("processing-request")
        self.client.send_processing_response(
            ev.data["request_id"], "error", error="no layer named DEM"
        )
        chunk = self._await_kind("chunk")
        self.assertIn("no layer named DEM", chunk.data["delta"])
        self._await_kind("turn-complete")


def _qgis_python() -> str | None:
    for py in dict.fromkeys([shutil.which("python3") or "", "/usr/bin/python3"]):
        if not py or not os.path.exists(py):
            continue
        try:
            probe = subprocess.run(
                [py, "-c", "import qgis.core, osgeo.gdal"],
                capture_output=True, timeout=60,
                env={**os.environ, "QT_QPA_PLATFORM": "offscreen"},
            )
        except (OSError, subprocess.TimeoutExpired):
            continue
        if probe.returncode == 0:
            return py
    return None


@pytest.mark.qt_harness_shim
class TestProcessingInQgis(unittest.TestCase):
    """The QGIS-bound half: native:slope over a canvas DEM by name, and a
    snippet in the session, in a headless QgsApplication subprocess."""

    def test_harness(self):
        py = _qgis_python()
        if py is None:
            self.skipTest("no interpreter with qgis.core on this box")
        harness = os.path.join(os.path.dirname(__file__), "qt_processing_harness.py")
        proc = subprocess.run(
            [py, "-u", harness], capture_output=True, timeout=300, text=True,
            env={**os.environ, "QT_QPA_PLATFORM": "offscreen"},
        )
        self.assertEqual(
            proc.returncode, 0,
            f"processing harness failed (rc={proc.returncode})\n--- stdout ---\n"
            f"{proc.stdout}\n--- stderr ---\n{proc.stderr[-4000:]}",
        )
        self.assertIn("[processing] native:slope over the canvas DEM", proc.stdout)
        self.assertIn("[processing] linked slope attests the provider and refuses canvas aliases", proc.stdout)
        self.assertIn("[processing] linked clip returns the declared polygon output", proc.stdout)
        self.assertIn("[processing] run_pyqgis snippet read the project back", proc.stdout)
        self.assertIn("[processing] a raising snippet answers with its traceback", proc.stdout)
        self.assertIn("[processing] reproject -> IDW over the case layer", proc.stdout)
        self.assertIn("[processing] a capped painted layer reaches QGIS as its full source",
                      proc.stdout)
        self.assertIn("[processing] a painted layer named in a list reaches QGIS as its full source",
                      proc.stdout)
        self.assertIn("[processing] a painted layer with no full source is refused by name",
                      proc.stdout)
        self.assertIn("[processing] a case layer the store does not hold is refused by name",
                      proc.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=2)


class _Layer:
    def __init__(self, qgis_id, name, agent_id=None, source_uri=None):
        self._id, self._name = qgis_id, name
        self._props = {"trid3nt/layer_id": agent_id, "trid3nt/source_uri": source_uri}

    def customProperty(self, key):
        return self._props.get(key)


class _Project:
    def __init__(self, *layers):
        self._layers = {layer._id: layer for layer in layers}

    def mapLayer(self, qgis_id):
        return self._layers.get(qgis_id)

    def mapLayers(self):
        return dict(self._layers)

    def mapLayersByName(self, name):
        return [layer for layer in self._layers.values() if layer._name == name]


def test_a_layer_is_found_by_its_qgis_id_its_agent_id_or_its_canvas_name(monkeypatch):
    from plugin.render import processing

    uri = "s3://data/ehydro/soundings.gpkg"
    opened = []
    monkeypatch.setattr(processing, "_full_source",
                        lambda source, named, served: opened.append((source, named)) or source)
    soundings = _Layer("soundings_abc123", "USACE eHydro channel survey",
                       agent_id="ehydro_surveys-ehydro_surveys", source_uri=uri)
    project = _Project(soundings)
    for named in ("soundings_abc123", "ehydro_surveys-ehydro_surveys",
                  "USACE eHydro channel survey", uri):
        assert processing._layer_named(project, named, None) == uri
    assert [n for _, n in opened] == ["soundings_abc123", "ehydro_surveys-ehydro_surveys",
                                      "USACE eHydro channel survey", uri]
    assert processing._layer_named(project, "EPSG:32617", None) == "EPSG:32617"


def test_a_layer_the_dock_did_not_paint_is_its_own_source():
    from plugin.render.processing import _layer_named

    own = _Layer("dem_42", "My DEM")
    assert _layer_named(_Project(own), "My DEM", None) is own


def test_a_painted_layer_with_no_full_source_is_refused_by_name():
    from plugin.render.processing import _layer_named

    painted = _Layer("pts_7", "Soundings", agent_id="ehydro-1")
    with pytest.raises(ValueError, match="case layer 'Soundings' has no full source"):
        _layer_named(_Project(painted), "Soundings", None)


def test_a_layer_named_in_a_list_param_is_resolved_like_a_single_one(monkeypatch):
    from plugin.render import processing

    monkeypatch.setattr(processing, "_layer_named", lambda project, value, served: f"<{value}>")
    assert processing._resolved(None, ["Survey", ["dem-1"], 3], None) == ["<Survey>", ["<dem-1>"], 3]
