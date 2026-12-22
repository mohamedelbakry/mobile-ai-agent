import tempfile
import unittest
from pathlib import Path

from app.vision import VisionError, look


class FakeReply:
    def __init__(self, status=200, payload=None, text=""):
        self.status_code = status
        self._payload = payload or {}
        self.text = text

    def json(self):
        if isinstance(self._payload, Exception):
            raise self._payload
        return self._payload


class VisionTest(unittest.TestCase):
    def setUp(self):
        import app.vision as mod

        self.mod = mod
        self.real = mod.requests
        self.calls = []
        self.tmp = tempfile.TemporaryDirectory()
        self.image = Path(self.tmp.name) / "shot.png"
        self.image.write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 60)

    def tearDown(self):
        self.mod.requests = self.real
        self.tmp.cleanup()

    def fake(self, reply):
        calls = self.calls

        class FakeRequests:
            @staticmethod
            def post(url, headers=None, json=None, timeout=None):
                calls.append({"url": url, "headers": headers, "json": json})
                return reply

        self.mod.requests = FakeRequests()

    def test_image_goes_as_a_data_url(self):
        self.fake(FakeReply(200, {"choices": [{"message": {"content": "رقم 4271"}}]}))
        out = look(self.image, "ايه الرقم؟", api_key="k")
        self.assertEqual(out, "رقم 4271")
        sent = self.calls[0]
        self.assertTrue(sent["url"].endswith("/chat/completions"))
        parts = sent["json"]["messages"][0]["content"]
        self.assertEqual(parts[0]["text"], "ايه الرقم؟")
        self.assertTrue(parts[1]["image_url"]["url"].startswith("data:image/png;base64,"))

    def test_missing_key_is_refused_before_any_request(self):
        self.fake(FakeReply(200, {}))
        with self.assertRaises(VisionError) as ctx:
            look(self.image, "x", api_key="")
        self.assertIn("no model key", str(ctx.exception))
        self.assertEqual(self.calls, [])

    def test_missing_file_is_refused(self):
        self.fake(FakeReply(200, {}))
        with self.assertRaises(VisionError):
            look(Path(self.tmp.name) / "nope.png", "x", api_key="k")

    def test_model_not_on_key_is_a_clear_sentence(self):
        self.fake(FakeReply(404, {"error": {"message": "model not found"}}))
        with self.assertRaises(VisionError) as ctx:
            look(self.image, "x", api_key="k")
        self.assertIn("does not have the model", str(ctx.exception))

    def test_rejection_carries_the_reason(self):
        self.fake(FakeReply(400, {"error": {"message": "image too large"}}))
        with self.assertRaises(VisionError) as ctx:
            look(self.image, "x", api_key="k")
        self.assertIn("image too large", str(ctx.exception))

    def test_odd_response_is_a_sentence(self):
        self.fake(FakeReply(200, {"unexpected": True}))
        with self.assertRaises(VisionError) as ctx:
            look(self.image, "x", api_key="k")
        self.assertIn("unexpected", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
