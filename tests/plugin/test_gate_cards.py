"""Gate request parsing and the round trip over the wire.

No QGIS required - Qt widgets are excluded.
"""

from __future__ import annotations

import os
import sys
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, os.path.dirname(__file__))

from plugin.net import trid3nt_client as tc  # noqa: E402
from plugin.ui import gate  # noqa: E402
from stub_server import (  # noqa: E402
    GATE_REQUEST_ROW,
    STUB_GATE_ID,
    STUB_TOKEN,
    StubAgentServer,
)


class TestGateParsing(unittest.TestCase):
    def test_parse_gate_request_fields(self):
        request = gate.parse_gate_request(GATE_REQUEST_ROW)
        self.assertEqual(request.gate_id, STUB_GATE_ID)
        self.assertEqual(request.options, ["yes", "no"])
        self.assertTrue(gate.is_yes_no(request))
        self.assertEqual(request.warnings[0]["hint"], "A smaller bbox fetches less.")
        self.assertIn("grid_resolution_m = 30.0", request.question)

    def test_a_gate_with_no_id_or_no_option_is_unusable(self):
        self.assertIsNone(gate.parse_gate_request({"question": "x", "options": ["yes"]}))
        self.assertIsNone(gate.parse_gate_request({"gate_id": "g", "question": "x", "options": []}))
        self.assertIsNone(gate.parse_gate_request("not-a-dict"))

    def test_a_list_gate_is_not_yes_no(self):
        request = gate.parse_gate_request(
            {"gate_id": "g", "question": "Which?", "options": ["1. a", "2. b"], "warnings": [{"text": "w"}]})
        self.assertFalse(gate.is_yes_no(request))
        self.assertEqual(request.warnings, [{"text": "w", "hint": None}])
        self.assertEqual(gate.answered_line(request, "2. b"), "Chose: 2. b")
        self.assertEqual(gate.answered_line(gate.parse_gate_request(GATE_REQUEST_ROW), "yes"), "Answered yes.")


class TestGateRoundTrip(unittest.TestCase):
    """answer_gate round trips against the stub's gated 'simulate' turn."""

    def setUp(self):
        self.server = StubAgentServer()
        self.server.start()
        self.addCleanup(self.server.stop)
        self.client = tc.AgentClient(self.server.url, token=STUB_TOKEN)
        self.addCleanup(self.client.close)
        self.client.connect()
        self.client.create_case("gate test")

    def _await_kind(self, kind, deadline_s=10.0):
        deadline = time.monotonic() + deadline_s
        while time.monotonic() < deadline:
            ev = self.client.next_event(timeout=1.0)
            if ev is not None and ev.kind == kind:
                return ev
        self.fail(f"no {kind!r} event within {deadline_s}s")

    def test_yes_round_trip(self):
        self.client.send_chat("simulate a flood here")
        request = gate.parse_gate_request(self._await_kind("gate-request").data)
        self.assertEqual(request.gate_id, STUB_GATE_ID)
        # the run must NOT have started: no chunk before the answer
        self.client.answer_gate(request.gate_id, "yes")
        chunk = self._await_kind("chunk")
        self.assertEqual(chunk.data["delta"], "Starting the run.")
        self._await_kind("turn-complete")
        self.assertEqual(self.server.confirmations[-1], {"gate_id": STUB_GATE_ID, "answer": "yes"})

    def test_no_round_trip(self):
        self.client.send_chat("simulate a flood here")
        request = self._await_kind("gate-request")
        self.client.answer_gate(request.data["gate_id"], "no")
        done = self._await_kind("turn-complete")
        self.assertTrue(done.data.get("cancelled"))
        self.assertEqual(self.server.confirmations[-1]["answer"], "no")


if __name__ == "__main__":
    unittest.main(verbosity=2)
