"""The storage layer: a file by default, a hosted libSQL database when configured."""

import json
import os
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from app.memory import Memory
from app.store import SQLiteDB, TursoDB, TursoError, open_db


class FakeTurso:
    """Speaks enough of the pipeline protocol for the stores' statements."""

    def __init__(self, status=200):
        outer = self
        self.status = status
        self.requests = []

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):  # noqa: N802
                length = int(self.headers.get("Content-Length") or 0)
                payload = json.loads(self.rfile.read(length) or b"{}")
                outer.requests.append(
                    {"auth": self.headers.get("Authorization"), "body": payload}
                )
                results = []
                for request in payload.get("requests", []):
                    if request.get("type") != "execute":
                        continue
                    sql = (request["stmt"]["sql"] or "").strip().upper()
                    if sql.startswith("SELECT COUNT"):
                        results.append(
                            {
                                "type": "ok",
                                "response": {
                                    "type": "execute",
                                    "result": {
                                        "cols": [{"name": "n"}],
                                        "rows": [[{"type": "integer", "value": "3"}]],
                                        "affected_row_count": 0,
                                    },
                                },
                            }
                        )
                    elif sql.startswith("SELECT"):
                        results.append(
                            {
                                "type": "ok",
                                "response": {
                                    "type": "execute",
                                    "result": {
                                        "cols": [
                                            {"name": "id"},
                                            {"name": "text"},
                                            {"name": "tags"},
                                        ],
                                        "rows": [
                                            [
                                                {"type": "integer", "value": "1"},
                                                {"type": "text", "value": "likes coffee"},
                                                {"type": "null"},
                                            ]
                                        ],
                                        "affected_row_count": 0,
                                    },
                                },
                            }
                        )
                    elif sql.startswith("INSERT"):
                        results.append(
                            {
                                "type": "ok",
                                "response": {
                                    "type": "execute",
                                    "result": {
                                        "cols": [],
                                        "rows": [],
                                        "affected_row_count": 1,
                                        "last_insert_rowid": "1",
                                    },
                                },
                            }
                        )
                    else:
                        results.append(
                            {
                                "type": "ok",
                                "response": {
                                    "type": "execute",
                                    "result": {
                                        "cols": [],
                                        "rows": [],
                                        "affected_row_count": 1,
                                    },
                                },
                            }
                        )
                body = json.dumps({"results": results}).encode()
                self.send_response(outer.status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                return

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        self._thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def start(self):
        self._thread.start()
        return f"http://127.0.0.1:{self.port}"

    def stop(self):
        self.server.shutdown()
        self.server.server_close()


class OpenTests(unittest.TestCase):
    def test_a_path_gives_a_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = open_db(os.path.join(tmp, "memory.db"))
            self.assertIsInstance(db, SQLiteDB)
            db.close()

    def test_url_and_token_give_turso(self):
        db = open_db(None, "https://example.turso.io", "token")
        self.assertIsInstance(db, TursoDB)

    def test_libsql_url_becomes_the_https_endpoint(self):
        db = TursoDB("libsql://agent-memory-me.aws-eu-west-1.turso.io", "t")
        self.assertEqual(
            db.endpoint,
            "https://agent-memory-me.aws-eu-west-1.turso.io/v2/pipeline",
        )

    def test_no_path_and_no_turso_is_an_error(self):
        with self.assertRaises(ValueError):
            open_db(None)


class TursoTests(unittest.TestCase):
    def setUp(self):
        self.api = FakeTurso()
        self.base = self.api.start()
        self.db = TursoDB(self.base, "test-token")

    def tearDown(self):
        self.api.stop()

    def test_sql_is_sent_with_the_bearer_token(self):
        self.db.execute("SELECT 1")
        sent = self.api.requests[0]
        self.assertEqual(sent["auth"], "Bearer test-token")
        self.assertEqual(sent["body"]["requests"][0]["stmt"]["sql"], "SELECT 1")

    def test_rows_and_integers_come_back_as_python_values(self):
        row = self.db.execute("SELECT * FROM facts").fetchone()
        self.assertEqual(row["id"], 1)
        self.assertEqual(row["text"], "likes coffee")
        self.assertIsNone(row["tags"])

    def test_count_style_select(self):
        self.assertEqual(self.db.execute("SELECT COUNT(*) AS n FROM facts").fetchone()["n"], 3)

    def test_insert_reports_the_new_row(self):
        result = self.db.execute("INSERT INTO facts (text) VALUES (?)", ("x",))
        self.assertEqual(result.lastrowid, 1)

    def test_executescript_splits_statements(self):
        self.db.executescript("CREATE TABLE a (id INTEGER); CREATE INDEX b ON a (id);")
        executed = [
            request["stmt"]["sql"]
            for request in self.api.requests[0]["body"]["requests"]
            if request.get("type") == "execute"
        ]
        self.assertEqual(len(executed), 2)

    def test_a_bad_token_is_a_clear_error(self):
        api = FakeTurso(status=401)
        base = api.start()
        try:
            db = TursoDB(base, "bad")
            with self.assertRaises(TursoError):
                db.execute("SELECT 1")
        finally:
            api.stop()


class MemoryOverTursoTests(unittest.TestCase):
    """The memory code must run unchanged against the hosted store."""

    def setUp(self):
        self.api = FakeTurso()
        self.base = self.api.start()
        self.memory = Memory(TursoDB(self.base, "token"))

    def tearDown(self):
        self.api.stop()

    def test_add_reads_back_the_id(self):
        fact = self.memory.add("likes coffee")
        self.assertEqual(fact["id"], 1)

    def test_search_and_count_work(self):
        self.assertEqual(self.memory.count(), 3)
        hits = self.memory.search("coffee")
        self.assertEqual(hits[0]["text"], "likes coffee")

    def test_forget_reports_a_count(self):
        self.assertEqual(self.memory.forget(1), 1)


if __name__ == "__main__":
    unittest.main()
