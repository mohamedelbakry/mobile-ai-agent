import unittest


class ToolNameCorrectionTest(unittest.TestCase):
    """A model that invents a tool name gets one corrective retry, not a raw error."""

    def test_unknown_tool_is_retried_with_the_real_list(self):
        import app.llm as mod

        calls = []

        class Reply:
            def __init__(self, status, payload, text=""):
                self.status_code = status
                self._payload = payload
                self.text = text
                self.headers = {}

            def json(self):
                return self._payload

        def fake_post(url, headers=None, json=None, timeout=None):
            calls.append(json)
            if len(calls) == 1:
                return Reply(
                    400,
                    {"error": {"code": "tool_use_failed"}},
                    '{"error":{"code":"tool_use_failed","message":"Model called python tool which was not enabled"}}',
                )
            return Reply(
                200,
                {"choices": [{"message": {"content": "ok", "tool_calls": []}}]},
            )

        real = mod.requests.post
        mod.requests.post = fake_post
        try:
            llm = mod.LLM("https://example.test/v1", "m", "k", retries=2)
            tools = [{"type": "function", "function": {"name": "python_run"}}]
            out = llm.complete([{"role": "user", "content": "hi"}], tools)
        finally:
            mod.requests.post = real
        self.assertEqual(out["content"], "ok")
        self.assertEqual(len(calls), 2)
        sent = calls[1]["messages"][-1]
        self.assertIn("python_run", sent["content"])
        self.assertIn("no tool called that", sent["content"])
