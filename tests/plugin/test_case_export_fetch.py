"""``fetch_case_export``: the case folder's zip saved whole, or an honest refusal and no file."""

from __future__ import annotations

import http.server
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from plugin.net import trid3nt_client as tc  # noqa: E402


class _Door(http.server.BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        if "case_id=01KNOWN" in self.path:
            self.send_response(200)
            self.send_header("Content-Type", "application/zip")
            self.end_headers()
            self.wfile.write(b"PK-the-zip")
        else:
            self.send_response(404)
            self.end_headers()
            self.wfile.write(b'{"error":"no case folder holds the id"}')

    def log_message(self, *_args):
        pass


class TestFetchCaseExport(unittest.TestCase):
    def setUp(self):
        self.door = http.server.HTTPServer(("127.0.0.1", 0), _Door)
        threading.Thread(target=self.door.serve_forever, daemon=True).start()
        self.addCleanup(self.door.server_close)
        self.addCleanup(self.door.shutdown)
        self.base = f"http://127.0.0.1:{self.door.server_port}"
        self.scratch = Path(tempfile.mkdtemp())

    def test_the_zip_is_saved_whole(self):
        target = str(self.scratch / "case.zip")
        self.assertEqual(tc.fetch_case_export(self.base, "01KNOWN", target), target)
        self.assertEqual(Path(target).read_bytes(), b"PK-the-zip")
        self.assertEqual([p.name for p in self.scratch.iterdir()], ["case.zip"])

    def test_a_refusal_carries_the_agents_message_and_leaves_no_file(self):
        with self.assertRaises(tc.CaseListRequestError) as refused:
            tc.fetch_case_export(self.base, "01OTHER", str(self.scratch / "case.zip"))
        self.assertIn("no case folder holds the id", str(refused.exception))
        self.assertEqual(list(self.scratch.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
