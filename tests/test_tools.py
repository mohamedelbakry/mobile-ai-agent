import tempfile
import unittest

from app.workspace import Workspace
from app.tools import build_tools, html_to_text
from tests.mock_model import MockWeb


class ToolTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.workspace = Workspace(self.tmp.name, shell_timeout=10)
        self.tools = build_tools(self.workspace, enable_browser=False, enable_shell=True)
        self.web = MockWeb()
        self.base = self.web.start()

    def tearDown(self):
        self.web.stop()
        self.tmp.cleanup()

    def test_schemas_are_well_formed(self):
        schemas = self.tools.schemas()
        self.assertTrue(schemas)
        for schema in schemas:
            self.assertEqual(schema["type"], "function")
            self.assertTrue(schema["function"]["name"])
            self.assertEqual(schema["function"]["parameters"]["type"], "object")

    def test_unknown_tool_returns_error_string(self):
        out = self.tools.call("nope", {})
        self.assertIn("unknown tool", out)

    def test_bad_arguments_do_not_raise(self):
        out = self.tools.call("write_file", {"path": "x.txt"})
        self.assertIn("bad arguments", out)

    def test_file_tools_roundtrip(self):
        self.assertIn("wrote", self.tools.call("write_file", {"path": "a.txt", "content": "hi"}))
        self.assertEqual(self.tools.call("read_file", {"path": "a.txt"}), "hi")
        self.assertIn("a.txt", self.tools.call("list_files", {}))

    def test_shell_tool_is_off_by_default(self):
        tools = build_tools(self.workspace, enable_browser=False)
        self.assertNotIn("shell", tools.names())
        self.assertIn("write_file", tools.names())

    def test_shell_tool(self):
        out = self.tools.call("shell", {"command": "echo hello-tool"})
        self.assertIn("hello-tool", out)

    def test_http_fetch_converts_html(self):
        out = self.tools.call("http_fetch", {"url": self.base + "/page"})
        self.assertIn("HTTP 200", out)
        self.assertIn("Hello", out)
        self.assertIn("world", out)
        self.assertNotIn("<h1>", out)

    def test_http_fetch_json(self):
        out = self.tools.call("http_fetch", {"url": self.base + "/json"})
        self.assertIn('"value": 42', out)

    def test_http_fetch_rejects_bad_url(self):
        self.assertIn("error", self.tools.call("http_fetch", {"url": "file:///etc/passwd"}))

    def test_html_to_text_drops_scripts(self):
        text = html_to_text("<p>a</p><script>evil()</script><p>b</p>")
        self.assertIn("a", text)
        self.assertIn("b", text)
        self.assertNotIn("evil", text)


if __name__ == "__main__":
    unittest.main()
