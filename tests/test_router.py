"""The router: the right model for the turn, and no failure when one provider blinks."""

import json
import unittest

import app.llm as llm_mod
from app.config import Settings
from app.llm import LLMError
from app.router import (
    Model,
    Router,
    build_models,
    has_image,
    is_simple,
    vision_candidates,
)


class FakeReply:
    def __init__(self, status=200, payload=None, text="", headers=None):
        self.status_code = status
        self._payload = payload or {}
        self.text = text or json.dumps(self._payload)
        self.headers = headers or {}

    def json(self):
        return self._payload


def ok(text="ready"):
    return FakeReply(200, {"choices": [{"message": {"content": text}}]})


class RouterTest(unittest.TestCase):
    def setUp(self):
        self.real = llm_mod.requests
        self.calls = []

    def tearDown(self):
        llm_mod.requests = self.real

    def fake(self, replies):
        """Replies is a list: one per POST, in order."""
        calls = self.calls
        queue = list(replies)

        class FakeRequests:
            @staticmethod
            def post(url, headers=None, json=None, timeout=None):
                calls.append({"url": url, "json": json, "headers": headers})
                reply = queue.pop(0) if queue else ok()
                return reply

        llm_mod.requests = FakeRequests()

    def models(self):
        return [
            Model("groq", "fast-model", "https://groq.test/v1", "k1", tier="fast"),
            Model("groq", "strong-model", "https://groq.test/v1", "k1", tier="strong"),
            Model("gemini", "gemini-strong", "https://gemini.test/v1", "k2", tier="strong"),
            Model("gemini", "gemini-fast", "https://gemini.test/v1", "k2", tier="fast"),
        ]

    # ---------------------------------------------------------------- selection
    def test_short_question_goes_to_the_fast_model(self):
        router = Router(self.models())
        order = [m.model for m in router.order([{"role": "user", "content": "ايه الوقت؟"}])]
        self.assertEqual(order[0], "fast-model")

    def test_long_turn_goes_to_the_strong_model(self):
        router = Router(self.models())
        order = [m.model for m in router.order([{"role": "user", "content": "س" * 900}])]
        self.assertEqual(order[0], "strong-model")

    def test_tool_round_goes_to_the_strong_model(self):
        router = Router(self.models())
        messages = [
            {"role": "user", "content": "check mail"},
            {"role": "assistant", "content": "", "tool_calls": [{"id": "1"}]},
            {"role": "tool", "content": "3 messages"},
        ]
        self.assertFalse(is_simple(messages))
        self.assertEqual(router.order(messages)[0].model, "strong-model")

    def test_image_goes_only_to_a_vision_model(self):
        messages = [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": "what is this"},
                    {"type": "image_url", "image_url": {"url": "data:image/png;base64,AA"}},
                ],
            }
        ]
        self.assertTrue(has_image(messages))
        pool = [
            Model("groq", "text-only", "https://groq.test/v1", "k1", tier="strong"),
            Model("gemini", "sees", "https://gemini.test/v1", "k2", tier="strong", vision=True),
        ]
        order = Router(pool).order(messages)
        self.assertEqual([m.model for m in order], ["sees"])

    # ------------------------------------------------------------------ fallback
    def test_429_moves_to_the_next_provider(self):
        self.fake(
            [
                FakeReply(429, {"error": "rate limit"}, text="rate limit exceeded"),
                ok("من جيميني"),
            ]
        )
        router = Router(self.models())
        out = router.complete([{"role": "user", "content": "مرحبا"}])
        self.assertEqual(out["content"], "من جيميني")
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(self.calls[1]["url"], "https://gemini.test/v1/chat/completions")
        self.assertEqual(router.tried[0], "groq/fast-model")

    def test_503_moves_to_the_next_provider(self):
        self.fake([FakeReply(503, {}, text="high demand"), ok("تمام")])
        out = Router(self.models()).complete([{"role": "user", "content": "hi"}])
        self.assertEqual(out["content"], "تمام")

    def test_every_provider_failing_is_one_clear_error(self):
        self.fake([FakeReply(500, {}, text="boom")] * 8)
        with self.assertRaises(LLMError) as ctx:
            Router(self.models()).complete([{"role": "user", "content": "hi"}])
        message = str(ctx.exception)
        self.assertIn("every free provider failed", message)
        self.assertIn("gemini/gemini-strong", message)

    def test_a_bad_key_falls_through_instead_of_failing(self):
        self.fake([FakeReply(401, {}, text="bad key"), ok("من جروك")])
        out = Router(self.models()).complete([{"role": "user", "content": "hi"}])
        self.assertEqual(out["content"], "من جروك")

    # -------------------------------------------------------------------- chain
    def test_chain_includes_every_provider_with_a_key(self):
        settings = Settings.from_env(
            {
                "MODEL_PROVIDER": "groq",
                "MODEL_API_KEY": "gsk_test",
                "GEMINI_API_KEY": "gm_test",
            }
        )
        models = build_models(settings)
        providers = {m.provider for m in models}
        self.assertEqual(providers, {"groq", "gemini"})
        self.assertTrue(any(m.tier == "fast" for m in models))

    def test_no_extra_key_means_one_provider(self):
        settings = Settings.from_env({"MODEL_PROVIDER": "groq", "MODEL_API_KEY": "gsk_test"})
        self.assertEqual({m.provider for m in build_models(settings)}, {"groq"})

    def test_vision_reads_with_gemini_first_then_groq(self):
        settings = Settings.from_env(
            {"MODEL_PROVIDER": "groq", "MODEL_API_KEY": "gsk", "GEMINI_API_KEY": "gm"}
        )
        names = [c["name"] for c in vision_candidates(settings)]
        self.assertTrue(names[0].startswith("gemini/"))
        self.assertTrue(any(n.startswith("groq/") for n in names))


if __name__ == "__main__":
    unittest.main()
