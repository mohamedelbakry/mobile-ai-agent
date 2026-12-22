import tempfile
import unittest
from pathlib import Path

from app.agent import Agent
from app.llm import LLM, LLMError
from app.workspace import Workspace
from app.sessions import RESET, SessionStore
from app.tools import build_tools
from tests.mock_model import MockModel, say, tool_call


class AgentLoopTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.workspace = Workspace(self.tmp.name, shell_timeout=10)
        self.tools = build_tools(self.workspace, enable_browser=False, enable_shell=True)

    def tearDown(self):
        self.tmp.cleanup()

    def _agent(self, script, max_steps=6):
        self.model = MockModel(script)
        base = self.model.start()
        llm = LLM(base, "mock-model", api_key="test", retries=1)
        return Agent(llm, self.tools, max_steps=max_steps, workspace=self.tmp.name)

    def test_full_turn_runs_a_tool_then_answers(self):
        agent = self._agent(
            [
                tool_call("write_file", {"path": "hello.txt", "content": "salam"}),
                say("done: hello.txt is written"),
            ]
        )
        try:
            answer = agent.run("write hello.txt")
        finally:
            self.model.stop()

        self.assertIn("done", answer)
        self.assertEqual((Path(self.tmp.name) / "hello.txt").read_text(), "salam")
        # the tool result really went back to the model
        second = self.model.requests[1]["messages"]
        self.assertEqual(second[-1]["role"], "tool")
        self.assertIn("wrote", second[-1]["content"])
        # and the tools were offered
        self.assertIn("tools", self.model.requests[0])
        self.assertEqual(self.model.requests[0]["messages"][0]["role"], "system")

    def test_shell_tool_through_the_loop(self):
        agent = self._agent(
            [
                tool_call("shell", {"command": "echo loop-shell"}),
                say("ran it"),
            ]
        )
        try:
            agent.run("run echo")
        finally:
            self.model.stop()
        tool_msg = self.model.requests[1]["messages"][-1]
        self.assertIn("loop-shell", tool_msg["content"])

    def test_tool_errors_are_reported_to_the_model_not_raised(self):
        agent = self._agent(
            [
                tool_call("read_file", {"path": "../../etc/passwd"}),
                say("could not read that"),
            ]
        )
        try:
            answer = agent.run("read passwd")
        finally:
            self.model.stop()
        self.assertIn("could not read", answer)
        self.assertIn("error", self.model.requests[1]["messages"][-1]["content"])

    def test_max_steps_guard(self):
        script = [tool_call("shell", {"command": "echo again"}) for _ in range(10)]
        agent = self._agent(script, max_steps=3)
        try:
            answer = agent.run("loop forever")
        finally:
            self.model.stop()
        self.assertIn("stopped after 3 steps", answer)
        self.assertEqual(len(self.model.requests), 3)

    def test_model_failure_is_a_message_not_a_crash(self):
        self.model = MockModel([], status=500)
        base = self.model.start()
        llm = LLM(base, "mock-model", api_key="test", retries=1)
        agent = Agent(llm, self.tools, max_steps=2)
        try:
            answer = agent.run("hi")
        finally:
            self.model.stop()
        self.assertIn("model error", answer)

    def test_history_is_kept_and_trimmed(self):
        agent = self._agent([say("a"), say("b"), say("c"), say("d")], max_steps=2)
        agent.history_limit = 6
        history: list[dict] = []
        try:
            for text in ("one", "two", "three", "four"):
                agent.run(text, history)
        finally:
            self.model.stop()
        self.assertEqual(history[0]["role"], "system")
        self.assertLessEqual(len(history), 6)
        self.assertEqual(history[-1]["role"], "assistant")
        roles = [m["role"] for m in history]
        self.assertNotIn(("tool", "assistant"), list(zip(roles, roles[1:])))

    def test_session_store_reset(self):
        agent = self._agent([say("x")])
        store = SessionStore(agent)
        try:
            store.respond("chat-1", "hello")
            self.assertEqual(store.respond("chat-1", RESET), "")
            self.assertEqual(store.history("chat-1"), [])
        finally:
            self.model.stop()


if __name__ == "__main__":
    unittest.main()
