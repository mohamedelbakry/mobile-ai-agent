"""SQL over his own database: reads only, bounded, and honest about errors."""

import tempfile
import unittest
from pathlib import Path

from app.db_tool import DatabaseError, query, tables
from app.store import open_db


class DbToolTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = open_db(str(Path(self.tmp.name) / "t.db"), "", "")
        self.db.execute("CREATE TABLE notes (id INTEGER PRIMARY KEY, body TEXT)")
        self.db.execute("INSERT INTO notes (body) VALUES ('first')")
        self.db.execute("INSERT INTO notes (body) VALUES ('second')")
        self.db.commit()

    def tearDown(self):
        self.db.close()
        self.tmp.cleanup()

    def test_tables_lists_names_and_counts(self):
        out = tables(self.db)
        self.assertIn("notes (2 rows)", out)

    def test_a_select_returns_rows(self):
        out = query(self.db, "SELECT body FROM notes ORDER BY id")
        self.assertIn("body", out)
        self.assertIn("first", out)
        self.assertIn("second", out)

    def test_a_write_is_refused(self):
        for sql in (
            "DELETE FROM notes",
            "UPDATE notes SET body = 'x'",
            "DROP TABLE notes",
            "INSERT INTO notes (body) VALUES ('x')",
        ):
            with self.assertRaises(DatabaseError):
                query(self.db, sql)
        self.assertEqual(len(query(self.db, "SELECT * FROM notes")), len("id | body\n1 | first\n2 | second"))

    def test_two_statements_are_refused(self):
        with self.assertRaises(DatabaseError):
            query(self.db, "SELECT 1; DROP TABLE notes")

    def test_a_missing_limit_is_added(self):
        from app.db_tool import _guard

        self.assertTrue(_guard("select * from notes").upper().endswith("LIMIT 50"))
        self.assertEqual(_guard("select 1 limit 5").upper().count("LIMIT"), 1)

    def test_a_bad_query_says_what_the_database_said(self):
        with self.assertRaises(DatabaseError) as ctx:
            query(self.db, "select nope from notes")
        self.assertIn("the query failed", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
