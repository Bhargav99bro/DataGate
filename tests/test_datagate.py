import json
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path

from datagate.__main__ import Handler
from datagate.core import Gate, parse

ROOT = Path(__file__).resolve().parent.parent
HEADER = b"event_id,day,kind,amount_inr\n"


def sample(name):
    return (ROOT / "samples" / name).read_bytes()


class DataGateTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "test.sqlite3"
        self.gate = Gate(self.path)

    def run_sample(self, name):
        return self.gate.ingest(name, sample(name))

    def test_clean_block_fix_replay_and_restart(self):
        self.assertEqual(self.run_sample("01-clean.csv").rows, 3)
        first = self.gate.snapshot()[0]
        self.assertEqual(first, {"events": 3, "orders": 205000, "returns": 15000})
        blocked = self.run_sample("02-broken.csv")
        self.assertEqual((blocked.status, blocked.rows), ("blocked", 0))
        self.assertEqual([(i.line, i.rule) for i in blocked.issues], [(3, "duplicate"), (4, "amount")])
        self.assertEqual(first, self.gate.snapshot()[0])
        self.assertEqual(self.run_sample("03-fixed.csv").status, "published")
        self.assertEqual(self.run_sample("03-fixed.csv").status, "replayed")
        reopened = Gate(self.path)
        self.assertEqual(reopened.snapshot()[0], {"events": 6, "orders": 445000, "returns": 25000})
        self.assertEqual([r["status"] for r in reopened.snapshot()[2]],
                         ["replayed", "published", "blocked", "published"])

    def test_existing_event_blocks_entire_file(self):
        self.run_sample("01-clean.csv")
        result = self.gate.ingest("repeat.csv", HEADER + b"ORD-101,2026-12-02,order,2\nNEW,2026-12-02,order,3\n")
        self.assertEqual(result.issues[0].rule, "already_published")
        self.assertEqual(self.gate.snapshot()[0]["events"], 3)

    def test_unchanged_replayed_after_rename(self):
        first = sample("01-clean.csv")
        self.assertEqual(self.gate.ingest("first.csv", first).status, "published")
        self.assertEqual(self.gate.ingest("new name.csv", first).status, "replayed")

    def test_schema_drift(self):
        self.assertEqual(self.run_sample("04-schema-change.csv").issues[0].rule, "schema")

    def test_duplicate_headers_blocked(self):
        self.assertEqual(parse(b"event_id,event_id,kind,amount_inr\n")[1][0].rule, "schema")

    def test_reordered_headers_and_bom(self):
        rows, issues = parse("\ufeffkind,amount_inr,event_id,day\norder,3.75,A,2026-12-02\n".encode())
        self.assertFalse(issues)
        self.assertEqual(rows[0][-1], 375)

    def test_invalid_value_types(self):
        _, issues = parse(HEADER + b"bad id,2026-02-29,sale,1.001\n")
        self.assertEqual([i.rule for i in issues], ["event_id", "date", "kind", "amount"])

    def test_zero_and_scientific_notation_blocked(self):
        _, issues = parse(HEADER + b"A,2026-01-01,order,0\nB,2026-01-01,order,1e2\n")
        self.assertEqual([i.rule for i in issues], ["amount", "amount"])

    def test_width_and_empty_and_malformed(self):
        for data, expected in [(HEADER, "empty"), (HEADER + b"A,2026-01-01\n", "width"),
                               (HEADER + b'"unfinished', "csv"), (b"\xff", "csv")]:
            with self.subTest(expected=expected):
                self.assertEqual(parse(data)[1][0].rule, expected)

    def test_limit(self):
        self.assertEqual(parse(b"x" * 1_000_001)[1][0].rule, "size")

    def test_concurrent_replay(self):
        with ThreadPoolExecutor(4) as pool:
            parsed = list(pool.map(self.run_sample, ["01-clean.csv"] * 4))
        self.assertEqual(sorted(i.status for i in parsed), ["published", "replayed", "replayed", "replayed"])
        self.assertEqual(self.gate.snapshot()[0]["events"], 3)

    def test_real_http_route_and_rendered_dashboard(self):
        with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            server.gate = self.gate
            thread = threading.Thread(target=server.serve_forever)
            thread.start()
            client = HTTPConnection("127.0.0.1", server.server_port)
            try:
                for name, expected in [("01-clean.csv", "published"), ("02-broken.csv", "blocked"),
                                       ("03-fixed.csv", "published")]:
                    client.request("POST", "/sample/" + name, headers={"X-DataGate": "1"})
                    response = client.getresponse()
                    self.assertEqual(response.status, 200)
                    self.assertEqual(json.loads(response.read())["status"], expected)
                client.request("POST", "/ingest", HEADER + b"X,2026-12-03,order,10\n",
                               headers={"X-DataGate": "1", "X-Filename": "%3Cx%3E.csv"})
                response = client.getresponse()
                self.assertEqual(json.loads(response.read())["status"], "published")
                client.request("GET", "/?run=4")
                html = client.getresponse().read().decode()
                self.assertIn("₹4,210.00", html)
                self.assertIn("duplicate", html)
                self.assertIn("&lt;x&gt;.csv", html)
                self.assertNotIn("<x>.csv", html)
                client.request("POST", "/sample/01-clean.csv", headers={"Origin": "https://example.org"})
                response = client.getresponse()
                self.assertEqual(response.status, 403)
                response.read()
            finally:
                client.close()
                server.shutdown()
                thread.join()
