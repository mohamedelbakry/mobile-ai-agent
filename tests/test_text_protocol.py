"""Models without native tool calling can still drive tools, via plain JSON."""

import tempfile
import unittest

from app.agent import Agent, parse_text_tool_call
from app.llm import LLM
from app.workspace import Workspace
from app.tools import build_tools
from tests.mock_model import MockModel, say


class TextProtocolTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.workspace = Workspace(self.tmp.name)
        self.tools = build_tools(self.workspace, enable_browser=False, enable_shell=True)

    def tearDown(self):
        self.tmp.cleanup()

    def test_parse_bare_json(self):
        parsed = parse_text_tool_call('{"tool": "shell", "arguments": {"command": "ls"}}', self.tools)
        self.assertEqual(parsed, ("shell", {"command": "ls"}))

    def test_parse_fenced_json(self):
        text = 'Sure.\n```json\n{"tool": "read_file", "arguments": {"path": "a.txt"}}\n```'
        self.assertEqual(parse_text_tool_call(text, self.tools), ("read_file", {"path": "a.txt"}))

    def test_plain_answer_is_not_a_tool_call(self):
        self.assertIsNone(parse_text_tool_call("all done, nothing to run", self.tools))

    def test_unknown_tool_is_not_a_tool_call(self):
        self.assertIsNone(parse_text_tool_call('{"tool": "rm_rf", "arguments": {}}', self.tools))

    def test_loop_runs_a_text_protocol_tool(self):
        model = MockModel(
            [
                say('{"tool": "write_file", "arguments": {"path": "from_text.txt", "content": "ok"}}'),
                say("wrote it"),
            ]
        )
        base = model.start()
        llm = LLM(base, "m", "k", native_tools=False, retries=1)
        agent = Agent(llm, self.tools, max_steps=4)
        try:
            answer = agent.run("make the file")
        finally:
            model.stop()
        self.assertEqual(answer, "wrote it")
        # no tools field was sent, and the result came back as plain text
        self.assertNotIn("tools", model.requests[0])
        self.assertIn("TOOL RESULT", model.requests[1]["messages"][-1]["content"])


if __name__ == "__main__":
    unittest.main()
