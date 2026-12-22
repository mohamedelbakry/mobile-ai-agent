"""Files sent to the bot: download them, read what can be read, say the rest."""

import json
import os
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from app.attachments import Attachments


def build_pdf(text: str = "hello invoice") -> bytes:
    """A real, tiny PDF with one line of text, so extraction is actually tested."""
    objects = [
        b"<</Type/Catalog/Pages 2 0 R>>",
        b"<</Type/Pages/Kids[3 0 R]/Count 1>>",
        b"<</Type/Page/Parent 2 0 R/MediaBox[0 0 200 200]"
        b"/Resources<</Font<</F1 4 0 R>>>>/Contents 5 0 R>>",
        b"<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>",
    ]
    stream = f"BT /F1 12 Tf 20 100 Td ({text}) Tj ET".encode()
    objects.append(b"<</Length %d>>stream\n" % len(stream) + stream + b"\nendstream")
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for index, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += b"%d 0 obj" % index + body + b"endobj\n"
    xref_at = len(out)
    out += b"xref\n0 %d\n" % (len(objects) + 1)
    out += b"0000000000 65535 f \n"
    for offset in offsets:
        out += b"%010d 00000 n \n" % offset
    out += b"trailer<</Size %d/Root 1 0 R>>\nstartxref\n%d\n%%%%EOF\n" % (
        len(objects) + 1,
        xref_at,
    )
    return bytes(out)


class FakeTelegramFiles:
    def __init__(self, payload: bytes, status: int = 200):
        outer = self
        self.payload = payload
        self.status = status

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):  # noqa: N802
                if "/getFile" in self.path:
                    body = json.dumps(
                        {"ok": True, "result": {"file_path": "files/a.bin", "file_size": 123}}
                    ).encode()
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                else:
                    body = outer.payload
                    self.send_response(outer.status)
                    self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self):  # noqa: N802
                length = int(self.headers.get("Content-Length") or 0)
                self.rfile.read(length)
                body = json.dumps({"text": "remind me to call the bank"}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                return

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        self._thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def start(self):
        self._thread.start()
        return f"http://127.0.0.1:{self.port}"

    def stop(self):
        self.server.shutdown()
        self.server.server_close()


class AttachmentTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.tmp.cleanup()

    def _handler(self, payload: bytes, status: int = 200):
        self.api = FakeTelegramFiles(payload, status)
        base = self.api.start()
        return Attachments(
            token="t",
            directory=os.path.join(self.tmp.name, "att"),
            api_base=base,
            model_api_key="key",
            model_base_url=base,
        )

    def test_a_voice_note_is_transcribed(self):
        handler = self._handler(b"OggS fake audio")
        try:
            prompt = handler.handle({"voice": {"file_id": "v1"}, "caption": ""})
            self.assertIn("Transcription:", prompt)
            self.assertIn("call the bank", prompt)
        finally:
            self.api.stop()

    def test_a_pdf_is_read(self):
        handler = self._handler(build_pdf("invoice 42"))
        try:
            prompt = handler.handle({"document": {"file_id": "d1", "file_name": "bill.pdf"}})
            self.assertIn("Extracted text:", prompt)
            self.assertIn("invoice 42", prompt)
        finally:
            self.api.stop()

    def test_an_image_is_saved_and_described_honestly(self):
        handler = self._handler(b"\x89PNG fake")
        try:
            prompt = handler.handle(
                {"photo": [{"file_id": "p1"}], "caption": "what is this"}
            )
            self.assertIn("cannot see images", prompt)
            self.assertIn("what is this", prompt)
        finally:
            self.api.stop()

    def test_an_unknown_file_type_says_so(self):
        handler = self._handler(b"PK zip")
        try:
            prompt = handler.handle({"document": {"file_id": "d2", "file_name": "x.zip"}})
            self.assertIn("do not know how to read", prompt)
        finally:
            self.api.stop()

    def test_a_failed_download_is_a_sentence(self):
        handler = self._handler(b"nope", status=404)
        try:
            prompt = handler.handle({"document": {"file_id": "d3", "file_name": "x.pdf"}})
            self.assertIn("could not fetch it", prompt)
        finally:
            self.api.stop()

    def test_text_messages_are_left_alone(self):
        handler = self._handler(b"")
        try:
            self.assertEqual(handler.handle({"text": "hello"}), "")
        finally:
            self.api.stop()


if __name__ == "__main__":
    unittest.main()
