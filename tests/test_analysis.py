"""CSV analysis: a profile you can check, a query you can trust, and a real ceiling."""

import tempfile
import unittest
from pathlib import Path

from app.analysis import MAX_ROWS, AnalysisError, ask, load, profile


class AnalysisTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "sales.csv"
        rows = ["month,amount,note"]
        for i in range(10):
            rows.append(f"2026-0{(i % 9) + 1},{(i + 1) * 100},row {i}")
        rows.append("2026-12,,empty note")
        self.path.write_text("\n".join(rows), encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def test_profile_names_the_columns_and_counts_empties(self):
        connection, table, rows = load(self.path)
        out = profile(connection, table, rows)
        self.assertIn("11 rows", out)
        self.assertIn("amount", out)
        self.assertIn("1 empty", out)

    def test_a_query_answers_the_question(self):
        connection, table, rows = load(self.path)
        out = ask(connection, f'SELECT count(*) AS n, sum(CAST(amount AS INTEGER)) AS total FROM "{table}"')
        self.assertIn("n", out)
        self.assertIn("5500", out)

    def test_a_write_is_refused(self):
        connection, table, rows = load(self.path)
        for sql in ("DELETE FROM data", "DROP TABLE data", "UPDATE data SET amount = '0'"):
            with self.assertRaises(AnalysisError):
                ask(connection, sql)

    def test_two_statements_are_refused(self):
        connection, table, rows = load(self.path)
        with self.assertRaises(AnalysisError):
            ask(connection, f'SELECT 1 FROM "{table}"; DROP TABLE "{table}"')

    def test_a_missing_limit_is_added(self):
        connection, table, rows = load(self.path)
        out = ask(connection, f'SELECT * FROM "{table}"', limit=5)
        self.assertEqual(len(out.splitlines()), 6, "header plus five rows")

    def test_the_ceiling_is_a_number_not_a_hope(self):
        big = Path(self.tmp.name) / "big.csv"
        big.write_text("a,b\n" + "\n".join("1,2" for _ in range(MAX_ROWS + 5)), encoding="utf-8")
        with self.assertRaises(AnalysisError) as ctx:
            load(big)
        self.assertIn(str(MAX_ROWS), str(ctx.exception))

    def test_csv_text_alone_is_enough_when_there_is_no_file(self):
        import tempfile as tf
        from pathlib import Path as P

        from app.analysis import add_analysis_tools
        from app.tools import Tools
        from app.workspace import Workspace

        tmp = tf.TemporaryDirectory()
        workspace = Workspace(P(tmp.name))
        tools = Tools()
        add_analysis_tools(tools, workspace)
        out = tools.call(
            "analyse_file",
            {"text": "a,b\n1,2\n3,4\n", "sql": "SELECT sum(CAST(a AS INTEGER)) AS total FROM data"},
        )
        tmp.cleanup()
        self.assertIn("2 rows", out)
        self.assertIn("4", out)

    def test_a_non_csv_is_refused_plainly(self):
        other = Path(self.tmp.name) / "x.xlsx"
        other.write_bytes(b"PK\x03\x04")
        with self.assertRaises(AnalysisError) as ctx:
            load(other)
        self.assertIn("not a CSV", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
