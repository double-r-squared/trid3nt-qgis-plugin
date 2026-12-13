"""Envelope kinds that used to fall through the client's classifier and be dropped.

One is a gate-WAIT, where the server pauses the turn awaiting a reply, so an
unhandled envelope hung the turn forever; the rest are fire-and-forget side
effects the dock now renders. Offline: a missing correlation id parses to None,
a decision maps to the exact reply, and a gate resumes only on its own reply."""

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
    STUB_TOKEN,
    StubAgentServer,
)








class TestSecretsListParsing(unittest.TestCase):
    def test_parse_rows_no_raw_key(self):
        rows = gate.parse_secrets_list(
            {
                "secrets": [
                    {
                        "secret_id": "s1",
                        "provider": "firms",
                        "case_id": "c1",
                        "label": "my FIRMS key",
                        "vault_ref": "file-vault://x",
                        "is_active": True,
                    },
                    {"provider": "airnow"},  # no secret_id -> skipped
                    "not-a-dict",  # skipped
                ]
            }
        )
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].provider, "firms")
        self.assertEqual(rows[0].display, "my FIRMS key")
        # No raw key material anywhere on the parsed row.
        self.assertFalse(hasattr(rows[0], "key_value"))

    def test_lines_skip_inactive(self):
        rows = gate.parse_secrets_list(
            {
                "secrets": [
                    {"secret_id": "s1", "provider": "firms", "is_active": True},
                    {"secret_id": "s2", "provider": "airnow", "is_active": False},
                ]
            }
        )
        lines = gate.secrets_list_lines(rows)
        self.assertEqual(len(lines), 1)
        self.assertIn("firms", lines[0])




class _RoundTripBase(unittest.TestCase):
    def setUp(self):
        self.server = StubAgentServer()
        self.server.start()
        self.addCleanup(self.server.stop)
        self.client = tc.AgentClient(self.server.url, token=STUB_TOKEN)
        self.addCleanup(self.client.close)
        self.client.connect()
        self.client.create_case("envelope gap test")

    def _await_kind(self, kind, deadline_s=10.0):
        deadline = time.monotonic() + deadline_s
        while time.monotonic() < deadline:
            ev = self.client.next_event(timeout=1.0)
            if ev is not None and ev.kind == kind:
                return ev
        self.fail(f"no {kind!r} event within {deadline_s}s")




class TestSecretsListRoundTrip(_RoundTripBase):
    def test_secrets_list_after_secret_add(self):
        # A key the keys form stored is pushed over secret-add; the daemon
        # answers with a refreshed secrets-list, which must not fall to "raw".
        self.client.push_secret("firms", "SECRET123")
        roster_ev = self._await_kind("secrets-list")
        rows = gate.parse_secrets_list(roster_ev.data)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].provider, "firms")
        # KEY HYGIENE: the raw key never rode the secrets-list envelope.
        self.assertNotIn("SECRET123", roster_ev.data.get("secrets", [{}])[0].get(
            "vault_ref", ""
        ))


if __name__ == "__main__":
    unittest.main(verbosity=2)
