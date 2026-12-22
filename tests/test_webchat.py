import json
import unittest
import urllib.error
import urllib.request

from app.webchat import RateLimiter, key_matches, start_web_chat

TOKEN = "test-key-123"


class WebChatTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.replies = []

        def respond(key, text):
            cls.replies.append((key, text))
            return f"echo: {text}"

        cls.server = start_web_chat(0, respond, "testing", TOKEN, "Sanad")
        cls.port = cls.server.server_address[1]
        cls.base = f"http://127.0.0.1:{cls.port}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def get_json(self, path):
        status, body, _ = self.get(path)
        return status, json.loads(body)

    def get(self, path, headers=None):
        req = urllib.request.Request(self.base + path, headers=headers or {})
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, r.read().decode(), dict(r.headers)
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode(), dict(e.headers)

    def post(self, payload, headers=None):
        body = json.dumps(payload).encode()
        hdrs = {"Content-Type": "application/json"}
        hdrs.update(headers or {})
        req = urllib.request.Request(self.base + "/api/message", data=body, headers=hdrs)
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, json.loads(r.read().decode())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read().decode() or "{}")

    def test_chat_page_is_arabic_rtl_and_has_the_manifest(self):
        # The page itself needs the door key now; the plain URL gets the private note.
        status, body, headers = self.get("/chat", headers={"Cookie": f"sanad_key={TOKEN}"})
        self.assertEqual(status, 200)
        self.assertIn('dir="rtl"', body)
        self.assertIn("manifest.webmanifest", body)
        self.assertIn("env(safe-area-inset-bottom)", body)

    def test_root_redirects_to_chat(self):
        class NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, *args, **kwargs):
                return None

        opener = urllib.request.build_opener(NoRedirect)
        try:
            opener.open(self.base + "/", timeout=10)
            self.fail("expected a redirect")
        except urllib.error.HTTPError as e:
            self.assertEqual(e.code, 302)
            self.assertEqual(e.headers.get("Location"), "/chat")

    def test_app_is_an_alias(self):
        status, body, _ = self.get("/app", headers={"Cookie": f"sanad_key={TOKEN}"})
        self.assertEqual(status, 200)
        self.assertIn('dir="rtl"', body)

    def test_manifest_is_json(self):
        status, body, _ = self.get("/manifest.webmanifest")
        self.assertEqual(status, 200)
        data = json.loads(body)
        self.assertEqual(data["name"], "Sanad")
        self.assertEqual(data["display"], "standalone")

    def test_health_line(self):
        status, body, _ = self.get("/health")
        self.assertEqual(status, 200)
        self.assertIn("Sanad", body)

    def test_message_without_key_is_401(self):
        status, data = self.post({"message": "hi"})
        self.assertEqual(status, 401)
        self.assertEqual(data["error"], "unauthorized")

    def test_message_with_wrong_key_is_401(self):
        status, _ = self.post({"message": "hi"}, {"X-Sanad-Key": "wrong"})
        self.assertEqual(status, 401)

    def test_message_with_key_reaches_the_agent(self):
        import time

        status, data = self.post({"message": "hello"}, {"X-Sanad-Key": TOKEN})
        self.assertEqual(status, 202)
        job_id = data["id"]
        self.assertTrue(job_id)
        for _ in range(50):
            code, job = self.get_json(f"/api/reply?id={job_id}")
            if job.get("status") != "pending":
                break
            time.sleep(0.05)
        self.assertEqual(code, 200)
        self.assertEqual(job["status"], "done")
        self.assertEqual(job["reply"], "echo: hello")
        self.assertIn(("web", "hello"), self.replies)

    def test_unknown_job_is_404(self):
        status, _ = self.get_json("/api/reply?id=nope")
        self.assertEqual(status, 404)

    def test_empty_message_is_400(self):
        status, _ = self.post({"message": "   "}, {"X-Sanad-Key": TOKEN})
        self.assertEqual(status, 400)

    def test_query_key_sets_a_cookie(self):
        status, body, headers = self.get(f"/chat?k={TOKEN}")
        self.assertEqual(status, 200)
        cookie = headers.get("Set-Cookie", "")
        self.assertIn("sanad_key=", cookie)
        self.assertIn("HttpOnly", cookie)
        self.assertIn("Secure", cookie)

    def test_wrong_query_key_sets_no_cookie(self):
        _, _, headers = self.get("/chat?k=nope")
        self.assertNotIn("Set-Cookie", headers)


class RateLimitTest(unittest.TestCase):
    def test_limiter_trips(self):
        limiter = RateLimiter(limit=3, window=60)
        for i in range(3):
            self.assertTrue(limiter.allow("k", now=float(i)))
        self.assertFalse(limiter.allow("k", now=3.0))
        self.assertTrue(limiter.allow("k", now=100.0))

    def test_key_compare(self):
        self.assertTrue(key_matches("abc", "abc"))
        self.assertFalse(key_matches("abc", "abd"))
        self.assertFalse(key_matches("", ""))
        self.assertFalse(key_matches("abc", ""))




class EnrollmentTest(unittest.TestCase):
    """A code, approved once, becomes one device. Nothing reusable travels."""

    @classmethod
    def setUpClass(cls):
        import tempfile

        from app.devices import DeviceStore
        from app.store import open_db

        cls.tmp = tempfile.TemporaryDirectory()
        cls.devices = DeviceStore(open_db(f"{cls.tmp.name}/d.db", "", ""))
        cls.server = start_web_chat(
            0, lambda k, t: "ok", "testing", TOKEN, "Sanad", devices=cls.devices
        )
        cls.base = f"http://127.0.0.1:{cls.server.server_address[1]}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.tmp.cleanup()

    def get(self, path, cookie=""):
        headers = {"Cookie": cookie} if cookie else {}
        req = urllib.request.Request(self.base + path, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, r.read().decode(), dict(r.headers)
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode(), dict(e.headers)

    def test_a_stranger_gets_the_way_in_not_a_dead_chat(self):
        status, body, _ = self.get("/chat")
        self.assertEqual(status, 200)
        self.assertIn("\u0637\u0644\u0628 \u0643\u0648\u062f", body)  # "طلب كود"
        self.assertNotIn('id="t"', body)
        self.assertNotIn("\u0627\u0644\u0645\u0641\u062a\u0627\u062d \u0645\u0634 \u0645\u0636\u0628\u0648\u0637", body)

    def test_the_whole_handshake(self):
        status, body, _ = self.get("/api/enroll/new")
        self.assertEqual(status, 200)
        started = json.loads(body)
        self.assertRegex(started["code"], r"^\d{6}$")

        status, body, _ = self.get(f"/api/enroll?id={started['id']}")
        self.assertEqual(json.loads(body)["status"], "pending")

        approved = self.devices.approve(started["code"])
        self.assertTrue(approved["ok"])

        status, body, headers = self.get(f"/api/enroll?id={started['id']}")
        info = json.loads(body)
        self.assertEqual(info["status"], "approved")
        self.assertNotIn("token", info, "the token goes in the cookie, not the body")
        cookie = headers.get("Set-Cookie", "")
        self.assertIn("HttpOnly", cookie)
        device_token = cookie.split(";")[0].split("=", 1)[1]

        # that cookie is now a door: the chat page loads, and posting works
        status, body, _ = self.get("/chat", cookie=f"sanad_key={device_token}")
        self.assertEqual(status, 200)
        self.assertIn('id="t"', body)

        # the same token is not handed out twice
        status, body, _ = self.get(f"/api/enroll?id={started['id']}")
        self.assertEqual(json.loads(body)["status"], "claimed")

    def test_a_revoked_device_is_out(self):
        started = json.loads(self.get("/api/enroll/new")[1])
        self.devices.approve(started["code"])
        _, _, headers = self.get(f"/api/enroll?id={started['id']}")
        token = headers["Set-Cookie"].split(";")[0].split("=", 1)[1]
        self.devices.revoke(1)
        self.devices.revoke(2)
        self.devices.revoke(3)
        status, body, _ = self.get("/chat", cookie=f"sanad_key={token}")
        self.assertNotIn('id="t"', body, "a revoked device gets the way-in page again")

    def test_the_master_key_can_approve_a_waiting_code(self):
        started = json.loads(self.get("/api/enroll/new")[1])
        body = json.dumps({"code": started["code"]}).encode()
        req = urllib.request.Request(
            f"{self.base}/api/approve?k={TOKEN}",
            data=body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=10) as r:
            self.assertEqual(r.status, 200)
            self.assertTrue(json.loads(r.read().decode())["ok"])

    def test_approving_needs_the_master_key_not_a_device(self):
        started = json.loads(self.get("/api/enroll/new")[1])
        body = json.dumps({"code": started["code"]}).encode()
        req = urllib.request.Request(
            f"{self.base}/api/approve?k=not-the-key",
            data=body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            urllib.request.urlopen(req, timeout=10)
            self.fail("expected 401")
        except urllib.error.HTTPError as e:
            self.assertEqual(e.code, 401)

    def test_the_master_key_can_revoke_a_device(self):
        started = json.loads(self.get("/api/enroll/new")[1])
        self.devices.approve(started["code"])
        _, _, headers = self.get(f"/api/enroll?id={started['id']}")
        token = headers["Set-Cookie"].split(";")[0].split("=", 1)[1]
        device_id = self.devices.devices()[-1]["id"]
        body = json.dumps({"device_id": device_id}).encode()
        req = urllib.request.Request(
            f"{self.base}/api/revoke?k={TOKEN}",
            data=body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=10) as r:
            self.assertTrue(json.loads(r.read().decode())["ok"])
        _, body, _ = self.get("/chat", cookie=f"sanad_key={token}")
        self.assertNotIn('id="t"', body, "the revoked device is out")

    def test_a_bad_code_approves_nothing(self):
        result = self.devices.approve("000000")
        self.assertFalse(result["ok"])


if __name__ == "__main__":
    unittest.main()


class KeepAliveTest(unittest.TestCase):
    """A 401 must not leave the body on the socket and corrupt the next request."""

    def test_bad_key_then_good_key_on_one_connection(self):
        import http.client

        server = start_web_chat(0, lambda k, m: f"echo: {m}", "t", TOKEN, "Sanad")
        port = server.server_address[1]
        try:
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
            conn.request("POST", "/api/message", body='{"message":"one"}',
                         headers={"Content-Type": "application/json", "X-Sanad-Key": "wrong"})
            first = conn.getresponse()
            first.read()
            self.assertEqual(first.status, 401)
            conn.request("POST", "/api/message", body='{"message":"two"}',
                         headers={"Content-Type": "application/json", "X-Sanad-Key": TOKEN})
            second = conn.getresponse()
            body = second.read().decode()
            self.assertEqual(second.status, 202)
            self.assertIn("id", body)
            conn.close()
        finally:
            server.shutdown()
            server.server_close()
