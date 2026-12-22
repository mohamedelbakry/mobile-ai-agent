"""Speech out: a real audio file, and a voice note when a chat is bound."""

import base64
import json
import tempfile
import unittest
import wave
from pathlib import Path

import app.speech as speech_mod
from app.speech import SpeechError, duration_of, speak


class FakeReply:
    def __init__(self, status=200, payload=None, content=b"", text=""):
        self.status_code = status
        self._payload = payload or {}
        self.content = content
        self.text = text or json.dumps(self._payload)

    def json(self):
        return self._payload


def pcm_reply(seconds=1.0, rate=24000):
    pcm = b"\x00\x01" * int(rate * seconds)
    return FakeReply(
        200,
        {
            "candidates": [
                {
                    "content": {
                        "parts": [
                            {
                                "inlineData": {
                                    "mimeType": f"audio/L16;codec=pcm;rate={rate}",
                                    "data": base64.b64encode(pcm).decode("ascii"),
                                }
                            }
                        ]
                    }
                }
            ]
        },
    )


def wav_bytes(seconds=2.0, rate=16000):
    import io

    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(b"\x00\x01" * int(rate * seconds))
    return buffer.getvalue()


class SpeechTest(unittest.TestCase):
    def setUp(self):
        self.real = speech_mod.requests
        self.calls = []
        self.tmp = tempfile.TemporaryDirectory()
        self.out = Path(self.tmp.name) / "note.wav"

    def tearDown(self):
        speech_mod.requests = self.real
        self.tmp.cleanup()

    def fake(self, replies):
        calls = self.calls
        queue = list(replies)

        class FakeRequests:
            @staticmethod
            def post(url, headers=None, json=None, timeout=None):
                calls.append({"url": url, "json": json})
                return queue.pop(0) if queue else FakeReply(500, text="no reply queued")

        speech_mod.requests = FakeRequests()

    def test_gemini_pcm_becomes_a_playable_wav_of_the_right_length(self):
        self.fake([pcm_reply(seconds=1.5)])
        result = speak("أهلاً يا محمد", self.out, gemini_key="gm")
        self.assertEqual(result["provider"], "gemini")
        self.assertEqual(result["seconds"], 1.5)
        self.assertTrue(self.out.is_file())
        self.assertEqual(duration_of(self.out), 1.5)
        self.assertEqual(result["bytes"], self.out.stat().st_size)

    def test_gemini_busy_falls_back_to_groq_and_says_so(self):
        self.fake([FakeReply(503, text="high demand"), FakeReply(200, content=wav_bytes(2.0))])
        result = speak("hello", self.out, gemini_key="gm", groq_key="gsk")
        self.assertEqual(result["provider"], "groq")
        self.assertEqual(result["seconds"], 2.0)
        self.assertIn("/audio/speech", self.calls[1]["url"])
        self.assertEqual(self.calls[1]["json"]["response_format"], "wav")

    def test_arabic_text_picks_the_arabic_model(self):
        self.fake([FakeReply(200, content=wav_bytes(1.0))])
        speak("إزيك يا محمد", self.out, groq_key="gsk")
        self.assertEqual(self.calls[0]["json"]["model"], "canopylabs/orpheus-arabic-saudi")

    def test_english_text_picks_the_english_model(self):
        self.fake([FakeReply(200, content=wav_bytes(1.0))])
        speak("good morning", self.out, groq_key="gsk")
        self.assertEqual(self.calls[0]["json"]["model"], "canopylabs/orpheus-v1-english")

    def test_no_key_is_a_plain_sentence(self):
        with self.assertRaises(SpeechError) as ctx:
            speak("hi", self.out)
        self.assertIn("no key", str(ctx.exception))

    def test_empty_text_is_refused(self):
        with self.assertRaises(SpeechError) as ctx:
            speak("   ", self.out, gemini_key="gm")
        self.assertIn("no text", str(ctx.exception))

    def test_both_providers_failing_is_one_clear_error(self):
        self.fake([FakeReply(500, text="boom"), FakeReply(429, text="slow down")])
        with self.assertRaises(SpeechError) as ctx:
            speak("hi", self.out, gemini_key="gm", groq_key="gsk")
        message = str(ctx.exception)
        self.assertIn("no speech provider worked", message)
        self.assertIn("gemini", message)
        self.assertIn("groq", message)

    def test_a_non_audio_body_is_not_called_a_success(self):
        self.fake([FakeReply(200, payload={"candidates": [{"content": {"parts": [{}]}}]})])
        with self.assertRaises(SpeechError) as ctx:
            speak("hi", self.out, gemini_key="gm")
        self.assertIn("no audio", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
