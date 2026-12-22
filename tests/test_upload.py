"""Uploads from the chat page: a photo or a voice note reaches the same path Telegram uses."""

import json
import tempfile
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from app.attachments import Attachments
from app.webchat import start_web_chat

TOKEN = "upload-key-123"


class UploadTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.attach = Attachments(token="", directory=Path(cls.tmp.name) / "attachments")
        cls.attach.transcribe = lambda path: "إزيك يا محمد، ده فويس نوت"  # no network
        cls.seen = []

        def respond(key, text):
            cls.seen.append(text)
            return f"echo: {text}"

        cls.server = start_web_chat(0, respond, "testing", TOKEN, "Sanad", attach=cls.attach)
        cls.base = f"http://127.0.0.1:{cls.server.server_address[1]}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.tmp.cleanup()

    def upload(self, data: bytes, name: str, key: str = TOKEN):
        headers = {"X-File-Name": name, "Content-Type": "audio/mp4"}
        req = urllib.request.Request(
            f"{self.base}/api/upload?k={key}", data=data, headers=headers, method="POST"
        )
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, json.loads(r.read().decode())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read().decode() or "{}")

    def message(self, payload):
        body = json.dumps(payload).encode()
        req = urllib.request.Request(
            f"{self.base}/api/message?k={TOKEN}",
            data=body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.loads(r.read().decode())

    def test_a_voice_note_is_saved_and_transcribed(self):
        status, data = self.upload(b"fake-audio-bytes" * 10, "voice.m4a")
        self.assertEqual(status, 200)
        self.assertTrue(Path(data["path"]).is_file())
        self.assertIn("Transcription:", data["description"])
        self.assertIn("إزيك يا محمد", data["description"])

    def test_the_message_carries_the_attachment_description(self):
        status, data = self.upload(b"fake-audio" * 20, "note.m4a")
        self.assertEqual(status, 200)
        self.message({"message": "اسمع ده", "files": [data["path"]]})
        sent = self.seen[-1]
        self.assertIn("اسمع ده", sent)
        self.assertIn("Transcription:", sent)
        self.assertIn("إزيك يا محمد", sent)

    def test_a_file_with_no_text_is_still_a_message(self):
        status, data = self.upload(b"\x89PNG\r\n\x1a\n" + b"0" * 40, "shot.png")
        self.assertEqual(status, 200)
        self.message({"message": "", "files": [data["path"]]})
        self.assertIn("look_at_image", self.seen[-1])

    def test_a_path_outside_the_upload_folder_is_refused(self):
        self.message({"message": "x", "files": ["/etc/passwd"]})
        self.assertIn("unknown file", self.seen[-1])
        self.assertNotIn("root:", self.seen[-1])

    def test_upload_without_the_key_is_401(self):
        status, _ = self.upload(b"x", "a.m4a", key="wrong")
        self.assertEqual(status, 401)

    def test_an_empty_upload_is_a_plain_error(self):
        status, data = self.upload(b"", "empty.m4a")
        self.assertEqual(status, 400)
        self.assertIn("empty", json.dumps(data))


class HostWiringTest(unittest.TestCase):
    """The path this deployment runs: no Telegram token, web chat only."""

    def test_the_no_telegram_host_path_passes_attachments(self):
        import os
        from unittest import mock

        from app import __main__ as entry

        captured = {}

        def fake_start(
            port,
            respond,
            status="",
            token="",
            name="Sanad",
            attach=None,
            devices=None,
            uploads=None,
            gmail=None,
        ):
            captured["attach"] = attach
            captured["devices"] = devices
            captured["uploads"] = uploads
            raise SystemExit(0)

        env = {
            "PORT": "10000",
            "WEB_CHAT_TOKEN": "x",
            "MODEL_PROVIDER": "groq",
            "MODEL_API_KEY": "k",
            "DATA_DIR": tempfile.mkdtemp(),
        }
        with mock.patch.object(entry, "start_web_chat", fake_start), mock.patch.object(
            entry, "load_env_file", lambda *a, **k: None
        ), mock.patch.dict(os.environ, env, clear=True):
            with self.assertRaises(SystemExit):
                entry.main([])
        self.assertIsNotNone(captured.get("attach"), "uploads must be wired on the host path")
        self.assertIsNotNone(
            captured.get("devices"), "enrollment must reach the server on the host path"
        )
        self.assertIsNotNone(
            captured.get("uploads"), "kept uploads must reach the server on the host path"
        )


if __name__ == "__main__":
    unittest.main()
