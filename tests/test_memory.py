"""Memory: the agent has to still know things after a restart."""

import os
import tempfile
import unittest

from app.agent import Agent
from app.llm import LLM
from app.memory import Memory, add_memory_tools
from app.tools import Tools
from tests.mock_model import MockModel, say


class MemoryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "memory.db")
        self.memory = Memory(self.path)

    def tearDown(self):
        self.memory.close()
        self.tmp.cleanup()

    def test_add_and_read_back_after_reopening(self):
        self.memory.add("Prefers answers in Egyptian Arabic", "language")
        self.memory.close()
        again = Memory(self.path)
        try:
            rows = again.recent()
            self.assertEqual(len(rows), 1)
            self.assertIn("Arabic", rows[0]["text"])
        finally:
            again.close()
        self.memory = Memory(self.path)

    def test_same_fact_twice_is_one_row(self):
        self.memory.add("His phone is 01022351036")
        self.memory.add("His phone is 01022351036")
        self.assertEqual(self.memory.count(), 1)

    def test_search_finds_by_a_word(self):
        self.memory.add("Works on a Render deployment for his agent")
        self.memory.add("Dislikes long preambles")
        hits = self.memory.search("render")
        self.assertEqual(len(hits), 1)
        self.assertIn("Render", hits[0]["text"])

    def test_forget_by_id_and_by_query(self):
        self.memory.add("Old fact about Melbet")
        self.memory.add("Another fact about Melbet")
        self.assertEqual(self.memory.forget(query="melbet"), 2)
        self.assertEqual(self.memory.count(), 0)
        second = self.memory.add("Keep me")
        self.assertEqual(self.memory.forget(second["id"]), 1)
        self.assertEqual(self.memory.count(), 0)

    def test_context_is_capped(self):
        for i in range(60):
            self.memory.add(f"fact number {i} " + ("x" * 80))
        block = self.memory.context_for("fact number 7")
        self.assertLessEqual(len(block), 1300)
        self.assertIn("memory file", block)

    def test_empty_memory_gives_no_block(self):
        self.assertEqual(self.memory.context_for("anything"), "")

    def test_tools_remember_recall_forget(self):
        tools = Tools()
        add_memory_tools(tools, self.memory)
        self.assertIn("remember", tools.names())
        self.assertIn("saved fact #", tools.call("remember", {"text": "Lives in Egypt"}))
        self.assertIn("Lives in Egypt", tools.call("recall", {"query": "egypt"}))
        self.assertIn("forgot 1", tools.call("forget", {"query": "egypt"}))
        self.assertEqual(self.memory.count(), 0)


class MemoryInPromptTests(unittest.TestCase):
    """A remembered fact must reach the model at the start of a conversation."""

    def test_fact_is_in_the_system_prompt_once(self):
        tmp = tempfile.TemporaryDirectory()
        memory = Memory(os.path.join(tmp.name, "memory.db"))
        memory.add("His name is Mohamed and he writes in Egyptian Arabic")
        model = MockModel([say("hi"), say("again")])
        base = model.start()
        try:
            agent = Agent(llm=LLM(base, "mock", "key"), tools=Tools(), memory=memory)
            history: list[dict] = []
            agent.run("hello", history)
            first_prompt = history[0]["content"]
            self.assertIn("Mohamed", first_prompt)
            self.assertIn("memory file", first_prompt)
            agent.run("second question", history)
            self.assertEqual(history[0]["content"], first_prompt)
            self.assertEqual(history[0]["content"].count("His name is Mohamed"), 1)
        finally:
            model.stop()
            memory.close()
            tmp.cleanup()


if __name__ == "__main__":
    unittest.main()
