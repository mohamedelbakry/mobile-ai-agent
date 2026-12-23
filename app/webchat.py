"""The chat page and the HTTP endpoint behind it.

One page, one endpoint, one shared key. The Android app is a WebView that loads
/chat and posts to /api/message, so this module is what makes the agent reachable
from a phone that has no Telegram and no Google Play.

Auth is a shared secret (WEB_CHAT_TOKEN): accepted as the X-Sanad-Key header, or
as ?k= on /chat once, which sets an HttpOnly cookie so the page's own JavaScript
never has to hold the key. A key that is missing or wrong is a 401, and a small
per-minute limit means a leaked key cannot hammer the model or the owner's mail.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import queue
import threading
import time
import uuid
from collections import defaultdict, deque
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlparse

from .health import PRIVACY

COOKIE = "sanad_key"
MAX_BODY = 32_000
MAX_UPLOAD = 12_000_000  # a phone photo or a one-minute voice note, not a video
RATE_LIMIT = 20  # requests per minute per key
RATE_WINDOW = 60.0
MAX_MESSAGE = 4_000

ENROLL_PAGE = """<!DOCTYPE html>
<html lang="ar" dir="rtl">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="theme-color" content="#0b0f14">
<title>\u0633\u0646\u062f</title>
<style>
  html, body { margin: 0; height: 100%; background: #0b0f14; color: #e8eef6;
    font-family: system-ui, -apple-system, "Segoe UI", Roboto, sans-serif; }
  main { min-height: 100%; display: flex; flex-direction: column; gap: 16px;
    align-items: center; justify-content: center; padding: 26px; text-align: center; }
  h1 { font-size: 26px; margin: 0; color: #60a5fa; }
  p { margin: 0; line-height: 1.7; font-size: 16px; color: #b9c6d4; max-width: 34ch; }
  button { padding: 14px 22px; border-radius: 14px; border: 0; background: #2563eb;
    color: #fff; font: inherit; font-weight: 700; font-size: 17px; }
  button[disabled] { opacity: .5; }
  #code { font-size: 44px; letter-spacing: 8px; font-weight: 800; color: #60a5fa;
    direction: ltr; }
  .err { color: #ffd7d7; }
</style>
</head>
<body>
<main>
  <h1>\u0633\u0646\u062f</h1>
  <p>\u062f\u0647 \u0645\u0633\u0627\u0639\u062f \u062e\u0627\u0635 \u0628\u0645\u062d\u0645\u062f\u060c \u0645\u0634 \u0644\u0644\u0639\u0627\u0645.</p>
  <p>\u0639\u0634\u0627\u0646 \u062a\u062f\u062e\u0644 \u0645\u0646 \u0627\u0644\u062c\u0647\u0627\u0632 \u062f\u0647\u060c \u0627\u0637\u0644\u0628 \u0643\u0648\u062f \u0648\u0627\u0628\u0639\u062a\u0647 \u0644\u0645\u062d\u0645\u062f.</p>
  <button id="go">\u0637\u0644\u0628 \u0643\u0648\u062f \u062f\u062e\u0648\u0644</button>
  <div id="out"></div>
</main>
<script>
(function () {
  var go = document.getElementById('go'), out = document.getElementById('out');
  function show(html, cls) { out.innerHTML = html; if (cls) out.className = cls; }
  go.addEventListener('click', function () {
    go.disabled = true;
    show('...');
    fetch('/api/enroll/new', { credentials: 'same-origin' })
      .then(function (r) { return r.json(); })
      .then(function (d) {
        if (!d.code) throw new Error(d.error || '\u0645\u0634 \u0642\u0627\u062f\u0631 \u0623\u0637\u0644\u0628 \u0643\u0648\u062f');
        show('<div id="code">' + d.code + '</div><p>\u0627\u0628\u0639\u062a \u0627\u0644\u0643\u0648\u062f \u062f\u0647 \u0644\u0645\u062d\u0645\u062f. \u0628\u064a\u0635\u0644\u062d \u0644\u0645\u062f\u0629 10 \u062f\u0642\u0627\u064a\u0642.</p><p id="wait">\u0645\u0633\u062a\u0646\u064a \u0627\u0644\u0645\u0648\u0627\u0641\u0642\u0629...</p>');
        var started = Date.now();
        (function poll() {
          fetch('/api/enroll?id=' + encodeURIComponent(d.id), { credentials: 'same-origin' })
            .then(function (r) { return r.json(); })
            .then(function (s) {
              if (s.status === 'approved' || s.status === 'claimed') { location.replace('/chat'); return; }
              if (s.status === 'expired') { show('<p class="err">\u0627\u0644\u0643\u0648\u062f \u0627\u0646\u062a\u0647\u062a \u0645\u062f\u062a\u0647\u060c \u0627\u0637\u0644\u0628 \u0648\u0627\u062d\u062f \u062c\u062f\u064a\u062f.</p>'); go.disabled = false; return; }
              if (Date.now() - started > 11 * 60 * 1000) { show('<p class="err">\u0627\u0644\u0643\u0648\u062f \u0627\u0646\u062a\u0647\u062a \u0645\u062f\u062a\u0647.</p>'); go.disabled = false; return; }
              setTimeout(poll, 3000);
            })
            .catch(function () { setTimeout(poll, 4000); });
        })();
      })
      .catch(function (e) { show('<p class="err">' + e.message + '</p>'); go.disabled = false; });
  });
})();
</script>
</body>
</html>
"""

PAGE = """<!DOCTYPE html>
<html lang="ar" dir="rtl">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="theme-color" content="#0b0f14">
<title>\u0633\u0646\u062f</title>
<style>
  html, body { margin: 0; height: 100%; background: #0b0f14; color: #e8eef6;
    font-family: system-ui, -apple-system, "Segoe UI", Roboto, sans-serif; }
  main { min-height: 100%; display: flex; flex-direction: column; gap: 14px;
    align-items: center; justify-content: center; padding: 28px; text-align: center; }
  h1 { font-size: 26px; margin: 0; color: #60a5fa; }
  p { margin: 0; line-height: 1.7; font-size: 16px; color: #b9c6d4; max-width: 32ch; }
</style>
</head>
<body>
<main>
  <h1>\u0633\u0646\u062f</h1>
  <p>\u062f\u0647 \u0645\u0633\u0627\u0639\u062f \u062e\u0627\u0635 \u0628\u0645\u062d\u0645\u062f\u060c \u0645\u0634 \u0644\u0644\u0639\u0627\u0645.</p>
  <p>\u0627\u0641\u062a\u062d\u0647 \u0645\u0646 \u0627\u0644\u0644\u064a\u0646\u0643 \u0627\u0644\u062e\u0627\u0635 \u0628\u064a\u0643 \u0623\u0648 \u0645\u0646 \u0627\u0644\u062a\u0637\u0628\u064a\u0642.</p>
</main>
</body>
</html>
"""

PAGE = """<!DOCTYPE html>
<html lang="ar" dir="rtl">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="theme-color" content="#0b0f14">
<link rel="manifest" href="/manifest.webmanifest">
<title>\u0633\u0646\u062f</title>
<style>
  :root { color-scheme: dark; }
  * { box-sizing: border-box; }
  html, body { margin: 0; padding: 0; background: #0b0f14; color: #e8eef6;
    font-family: system-ui, -apple-system, "Segoe UI", Roboto, sans-serif; }
  body { min-height: 100vh; display: flex; flex-direction: column; }
  header { padding: 12px 14px; font-weight: 600; border-bottom: 1px solid #1b2530;
    position: sticky; top: 0; background: #0b0f14; }
  #log { flex: 1; overflow-y: auto; padding: 12px 12px 96px; -webkit-overflow-scrolling: touch; }
  .msg { max-width: 88%; margin: 6px 0; padding: 9px 12px; border-radius: 14px;
    line-height: 1.45; white-space: pre-wrap; word-wrap: break-word; font-size: 15px; }
  .me { margin-inline-start: auto; background: #1d4ed8; color: #fff; }
  .it { margin-inline-end: auto; background: #16202b; }
  .err { background: #3b1d1d; color: #ffd7d7; }
  form { position: fixed; inset-inline: 0; bottom: 0; display: flex; gap: 8px;
    padding: 8px 10px calc(8px + env(safe-area-inset-bottom)); background: #0e151d;
    border-top: 1px solid #1b2530; }
  textarea { flex: 1; resize: none; min-height: 42px; max-height: 120px; padding: 10px;
    border-radius: 12px; border: 1px solid #26333f; background: #101a24; color: inherit;
    font: inherit; font-size: 16px; }
  button { padding: 0 16px; border-radius: 12px; border: 0; background: #2563eb;
    color: #fff; font: inherit; font-weight: 600; }
  button[disabled] { opacity: .5; }
  button.mini { padding: 0 10px; background: #16202b; border: 1px solid #26333f;
    font-size: 18px; line-height: 1; }
  button.mini.on { background: #7f1d1d; border-color: #b91c1c; }
</style>
</head>
<body>
<header>\u0633\u0646\u062f</header>
<div id="log"></div>
<form id="f">
  <button id="pick" class="mini" type="button" title="\u0627\u0631\u0641\u0642 \u0635\u0648\u0631\u0629 \u0623\u0648 \u0645\u0644\u0641">\U0001F4CE</button>
  <button id="rec" class="mini" type="button" title="\u0633\u062c\u0644 \u0635\u0648\u062a">\U0001F3A4</button>
  <textarea id="t" rows="1" placeholder="\u0627\u0643\u062a\u0628..." autocomplete="off"></textarea>
  <button id="b" type="submit">\u0625\u0631\u0633\u0627\u0644</button>
</form>
<input id="file" type="file" accept="image/*,application/pdf,audio/*,.txt,.csv,.docx,.xlsx,.json,.md" style="display:none">
<input id="mic" type="file" accept="audio/*" capture="microphone" style="display:none">
<script>
(function () {
  var log = document.getElementById('log'), form = document.getElementById('f');
  var input = document.getElementById('t'), button = document.getElementById('b');
  var KEY = new URLSearchParams(location.search).get('k');

  function add(text, cls) {
    var d = document.createElement('div');
    d.className = 'msg ' + cls;
    d.textContent = text;
    log.appendChild(d);
    log.scrollTop = log.scrollHeight;
    return d;
  }

  input.addEventListener('input', function () {
    input.style.height = 'auto';
    input.style.height = Math.min(input.scrollHeight, 120) + 'px';
  });

  var pick = document.getElementById('pick'), rec = document.getElementById('rec');
  var fileInput = document.getElementById('file'), micInput = document.getElementById('mic');
  var pending = [];

  // One upload at a time, progress shown in the chat itself, and a plain Arabic
  // sentence when it fails - never a silent nothing.
  function upload(blob, name, label, isVoice) {
    var waiting = isVoice
      ? '\U0001F3A4 \u0628\u064A\u0641\u0631\u0651\u063A \u0627\u0644\u0635\u0648\u062A...'
      : '\u23F3 ' + label;
    var chip = add(waiting, 'it');
    return new Promise(function (resolve) {
      var xhr = new XMLHttpRequest();
      xhr.open('POST', '/api/upload');
      xhr.setRequestHeader('X-File-Name', encodeURIComponent(name || 'file'));
      xhr.setRequestHeader('Content-Type', blob.type || 'application/octet-stream');
      if (KEY) xhr.setRequestHeader('X-Sanad-Key', KEY);
      xhr.upload.onprogress = function (e) {
        if (e.lengthComputable) {
          chip.textContent = waiting + ' ' + Math.round(e.loaded / e.total * 100) + '%';
        }
      };
      xhr.onload = function () {
        var data = {};
        try { data = JSON.parse(xhr.responseText); } catch (err) {}
        if (xhr.status === 200 && data.path) {
          if (isVoice && data.transcript) {
            chip.className = 'msg me';
            chip.textContent = '\U0001F3A4 ' + data.transcript;
          } else {
            chip.className = 'msg it';
            chip.textContent = '\U0001F4CE ' + label;
          }
          return resolve(data.path);
        }
        chip.className = 'msg err';
        if (xhr.status === 401) chip.textContent = '\u0627\u0644\u0645\u0641\u062a\u0627\u062d \u0645\u0634 \u0645\u0638\u0628\u0648\u0637.';
        else if (data.error) chip.textContent = '\u0645\u0634 \u0639\u0627\u0631\u0641 \u0623\u0631\u0641\u0639 \u0627\u0644\u0645\u0644\u0641: ' + data.error;
        else chip.textContent = '\u0645\u0634 \u0639\u0627\u0631\u0641 \u0623\u0631\u0641\u0639 \u0627\u0644\u0645\u0644\u0641 (' + xhr.status + ')';
        resolve(null);
      };
      xhr.onerror = function () {
        chip.className = 'msg err';
        chip.textContent = '\u0627\u0644\u0631\u0641\u0639 \u0641\u0634\u0644\u060c \u062c\u0631\u0628 \u062a\u0627\u0646\u064a';
        resolve(null);
      };
      xhr.send(blob);
    });
  }

  pick.addEventListener('click', function () { fileInput.click(); });
  fileInput.addEventListener('change', function () {
    var f = fileInput.files && fileInput.files[0];
    fileInput.value = '';
    if (!f) return;
    upload(f, f.name || 'file', f.name || '\u0645\u0644\u0641').then(function (p) {
      if (p) pending.push(p);
    });
  });

  var recorder = null, chunks = [], recording = false;
  rec.addEventListener('click', function () {
    if (recording) {
      if (recorder && recorder.state !== 'inactive') recorder.stop();
      return;
    }
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia || !window.MediaRecorder) {
      micInput.click();  // old browser: let the phone's own recorder app do it
      return;
    }
    navigator.mediaDevices.getUserMedia({ audio: true }).then(function (stream) {
      chunks = [];
      recorder = new MediaRecorder(stream);
      recorder.ondataavailable = function (e) { if (e.data && e.data.size) chunks.push(e.data); };
      recorder.onstop = function () {
        recording = false;
        rec.textContent = '\U0001F3A4';
        rec.className = 'mini';
        stream.getTracks().forEach(function (t) { t.stop(); });
        var type = (chunks[0] && chunks[0].type) || 'audio/webm';
        var ext = type.indexOf('mp4') >= 0 ? '.m4a' : '.webm';
        upload(new Blob(chunks, { type: type }), 'voice' + ext, '\u0641\u0648\u064a\u0633 \u0646\u0648\u062a', true).then(function (p) {
          if (p) pending.push(p);
        });
      };
      recorder.start();
      recording = true;
      rec.textContent = '\u23F9';
      rec.className = 'mini on';
    }).catch(function () {
      micInput.click();
    });
  });
  micInput.addEventListener('change', function () {
    var f = micInput.files && micInput.files[0];
    micInput.value = '';
    if (!f) return;
    upload(f, f.name || 'voice.m4a', '\u0641\u0648\u064a\u0633 \u0646\u0648\u062a', true).then(function (p) {
      if (p) pending.push(p);
    });
  });

  form.addEventListener('submit', function (e) {
    e.preventDefault();
    var text = input.value.trim();
    if (!text && !pending.length) return;
    var sent = pending.slice();
    input.value = '';
    input.style.height = 'auto';
    if (text) add(text, 'me');
    button.disabled = true;
    var thinking = add('...', 'it');
    var headers = { 'Content-Type': 'application/json' };
    if (KEY) headers['X-Sanad-Key'] = KEY;
    fetch('/api/message', {
      method: 'POST',
      headers: headers,
      credentials: 'same-origin',
      body: JSON.stringify({ message: text, files: sent })
    }).then(function (r) {
      if (r.status === 401) throw new Error('\u0627\u0644\u0645\u0641\u062a\u0627\u062d \u0645\u0634 \u0645\u0638\u0628\u0648\u0637. \u0627\u0641\u062a\u062d \u0627\u0644\u0635\u0641\u062d\u0629 \u0645\u0646 \u0627\u0644\u062a\u0637\u0628\u064a\u0642.');
      if (r.status === 429) throw new Error('\u0627\u0633\u062a\u0646\u0649 \u0634\u0648\u064a\u0629\u060c \u0641\u064a \u0631\u0633\u0627\u064a\u0644 \u0643\u062a\u064a\u0631.');
      if (!r.ok) throw new Error('\u062d\u0635\u0644\u062a \u0645\u0634\u0643\u0644\u0629 (' + r.status + ')');
      return r.json();
    }).then(function (data) {
      pending = [];
      return waitForReply(data.id, thinking);
    }).catch(function (err) {
      thinking.className = 'msg err';
      thinking.textContent = err.message;
    }).then(function () {
      button.disabled = false;
      input.focus();
    });
  });

  // The server answers at once and the work continues behind it, so a long
  // task cannot hit the host's proxy timeout.
  function waitForReply(id, bubble) {
    var waited = 0;
    return new Promise(function (resolve) {
      function tick() {
        fetch('/api/reply?id=' + encodeURIComponent(id), { credentials: 'same-origin' })
          .then(function (r) { return r.json(); })
          .then(function (job) {
            if (job.status === 'done') {
              bubble.textContent = job.reply || '(\u0645\u0641\u064a\u0634 \u0631\u062f)';
              return resolve();
            }
            if (job.status === 'error') {
              bubble.className = 'msg err';
              bubble.textContent = '\u062e\u0637\u0623 \u0641\u064a \u0627\u0644\u062a\u0646\u0641\u064a\u0630: ' + (job.error || '');
              return resolve();
            }
            waited += 1500;
            if (waited >= 20000 && bubble.className.indexOf('err') < 0) {
              bubble.textContent = '\u0644\u0633\u0647 \u0634\u063a\u0627\u0644... (' +
                Math.round(waited / 1000) + ' \u062b\u0627\u0646\u064a\u0629)';
            }
            if (waited > 600000) {
              bubble.className = 'msg err';
              bubble.textContent = '\u0627\u0644\u0631\u062f \u0628\u064a\u0623\u062e\u062f \u0648\u0642\u062a \u0637\u0648\u064a\u0644';
              return resolve();
            }
            setTimeout(tick, 1500);
          })
          .catch(function () { setTimeout(tick, 2500); });
      }
      setTimeout(tick, 800);
    });
  }
})();
</script>
</body>
</html>
"""

MANIFEST = {
    "name": "Sanad",
    "short_name": "\u0633\u0646\u062f",
    "description": "\u0645\u0633\u0627\u0639\u062f \u0645\u062d\u0645\u062f \u0627\u0644\u0634\u062e\u0635\u064a",
    "start_url": "/chat",
    "scope": "/",
    "display": "standalone",
    "background_color": "#0b0f14",
    "theme_color": "#0b0f14",
    "dir": "rtl",
    "lang": "ar",
    "icons": [{"src": "/icon.svg", "sizes": "any", "type": "image/svg+xml", "purpose": "any"}],
}

ICON = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 192 192">'
    '<rect width="192" height="192" rx="36" fill="#0b0f14"/>'
    '<text x="96" y="124" font-family="sans-serif" font-size="72" font-weight="700" '
    'fill="#60a5fa" text-anchor="middle">\u0633\u0646\u062f</text></svg>'
)


class RateLimiter:
    """A small per-key sliding window."""

    def __init__(self, limit: int = RATE_LIMIT, window: float = RATE_WINDOW) -> None:
        self.limit = limit
        self.window = window
        self.hits: dict[str, deque] = defaultdict(deque)
        self.lock = threading.Lock()

    def allow(self, key: str, now: float | None = None) -> bool:
        moment = time.monotonic() if now is None else now
        with self.lock:
            bucket = self.hits[key]
            while bucket and moment - bucket[0] > self.window:
                bucket.popleft()
            if len(bucket) >= self.limit:
                return False
            bucket.append(moment)
            return True


def key_matches(given: str, expected: str) -> bool:
    if not expected:
        return False
    return hmac.compare_digest(str(given or ""), str(expected))


class Jobs:
    """One worker, a queue, and a place to read the answer when it is ready.

    A chat request must not hold the HTTP connection open for a whole tool
    chain: the free host's proxy gives up long before a chart plus a vision call
    finishes. So POST hands back an id immediately and the page polls for the
    reply. One worker on purpose - two charts rendering at once on a small
    instance is how the process gets killed.
    """

    def __init__(self, respond, keep: int = 200, timeout: int = 200) -> None:
        self.respond = respond
        self.keep = max(10, int(keep))
        # Backstop: the agent stops itself at its own turn budget, and this is the
        # outer wall so one stuck turn cannot hold the queue forever.
        self.timeout = max(1, int(timeout))
        self.stuck = 0
        self._jobs = {}
        self._order = deque()
        self._lock = threading.Lock()
        self._queue = queue.Queue()
        self._worker = threading.Thread(target=self._run, daemon=True)
        self._worker.start()
        threading.Thread(target=self.watchdog, daemon=True).start()

    def submit(self, message: str) -> str:
        job_id = uuid.uuid4().hex[:16]
        with self._lock:
            self._jobs[job_id] = {"status": "pending", "reply": "", "error": ""}
            self._order.append(job_id)
            while len(self._order) > self.keep:
                self._jobs.pop(self._order.popleft(), None)
        self._queue.put((job_id, message, time.monotonic()))
        return job_id

    def get(self, job_id: str):
        with self._lock:
            job = self._jobs.get(job_id)
            return dict(job) if job else None

    def _work(self, message: str) -> dict:
        box: dict = {}

        def call() -> None:
            try:
                box["reply"] = self.respond("web", message)
            except Exception as exc:  # noqa: BLE001 - the job must always end
                box["error"] = type(exc).__name__

        worker = threading.Thread(target=call, daemon=True)
        worker.start()
        worker.join(self.timeout)
        if worker.is_alive():
            # It is still running and cannot be killed. Answer the owner instead of
            # leaving the bubble spinning, and let the next message through.
            self.stuck += 1
            print(
                f"job timed out after {self.timeout}s; {self.stuck} stuck so far",
                flush=True,
            )
            return {
                "status": "done",
                "reply": (
                    "\u23f1\ufe0f \u0627\u0644\u0631\u062f \u0627\u062a\u0623\u062e\u0631 "
                    "\u0623\u0643\u062a\u0631 \u0645\u0646 \u0627\u0644\u0645\u0639\u062a\u0627\u062f\u060c "
                    "\u0648\u0642\u0641\u062a \u0627\u0644\u0634\u063a\u0644 \u0639\u0634\u0627\u0646 "
                    "\u0645\u0634 \u064a\u0639\u0637\u0644 \u0628\u0627\u0642\u064a \u0631\u0633\u0627\u064a\u0644\u0643. "
                    "\u062c\u0631\u0651\u0628 \u062a\u0628\u0639\u062a\u0647 \u062a\u0627\u0646\u064a "
                    "\u0623\u0648 \u062c\u0632\u0626\u0647 \u0644\u062e\u0637\u0648\u0627\u062a \u0623\u0635\u063a\u0631."
                ),
                "error": "",
            }
        if "error" in box:
            return {"status": "error", "reply": "", "error": box["error"]}
        return {"status": "done", "reply": box.get("reply") or "", "error": ""}

    def _run(self) -> None:
        while True:
            job_id, message, queued_at = self._queue.get()
            waited = time.monotonic() - queued_at
            if waited > 5:
                print(f"job waited {waited:.0f}s in the queue", flush=True)
            try:
                result = self._work(message)
            except Exception as exc:  # noqa: BLE001
                # Whatever went wrong, this job ends and the loop keeps going: a
                # worker that dies leaves every later message pending forever.
                print(f"job crashed: {type(exc).__name__}", flush=True)
                result = {"status": "error", "reply": "", "error": type(exc).__name__}
            try:
                with self._lock:
                    if job_id in self._jobs:
                        self._jobs[job_id] = result
            except Exception as exc:  # noqa: BLE001
                print(f"could not store a result: {type(exc).__name__}", flush=True)

    def watchdog(self, every: float = 15.0) -> None:
        """Bring the worker back if it ever stops, and say so in the log.

        The queue is the only way a message becomes an answer. If its thread is
        gone, nothing else notices: the page just spins. This notices.
        """
        while True:
            time.sleep(every)
            if not self._worker.is_alive():
                print("worker was gone; restarting it", flush=True)
                self._worker = threading.Thread(target=self._run, daemon=True)
                self._worker.start()


def _make_handler(respond, status: str, token: str, agent_name: str, attach=None, devices=None, uploads=None, gmail=None):
    line = f"{agent_name} is up ({status})" if status else f"{agent_name} is running"
    limiter = RateLimiter()
    jobs = Jobs(respond)

    class Handler(BaseHTTPRequestHandler):
        server_version = "sanad"
        protocol_version = "HTTP/1.1"

        def _send(self, code, body: bytes, ctype: str, extra=None) -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            for name, value in (extra or {}).items():
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(body)

        def _text(self, code, text: str, ctype: str = "text/plain; charset=utf-8") -> None:
            self._send(code, text.encode("utf-8"), ctype)

        def _cookie_key(self) -> str:
            raw = self.headers.get("Cookie")
            if not raw:
                return ""
            jar = SimpleCookie()
            try:
                jar.load(raw)
            except Exception:
                return ""
            morsel = jar.get(COOKIE)
            return morsel.value if morsel else ""

        def _given_key(self, query: dict) -> str:
            return (
                self.headers.get("X-Sanad-Key")
                or (query.get("k", [""])[0] if query else "")
                or self._cookie_key()
            )

        def _authorized(self, given: str) -> bool:
            """The owner's own master key, or a live enrolled device."""
            if key_matches(given, token):
                return True
            if devices is not None:
                try:
                    return bool(devices.check(given))
                except Exception:
                    return False
            return False

        def log_message(self, *args) -> None:
            return

        def log_request(self, code="-", size="-") -> None:
            """One line per request: path, status, and a fingerprint of the key.

            Never the key itself, and never the query string - the fingerprint is
            enough to tell a device apart from a stranger without keeping a secret
            in the log.
            """
            try:
                parsed = urlparse(self.path or "/")
                given = (
                    self.headers.get("X-Sanad-Key")
                    or (parse_qs(parsed.query).get("k", [""])[0])
                    or self._cookie_key()
                )
                fingerprint = hashlib.sha256(given.encode("utf-8")).hexdigest()[:8] if given else "-"
                print(
                    f"req {self.command} {parsed.path} {code} key={fingerprint}",
                    flush=True,
                )
            except Exception:
                return

        def do_GET(self) -> None:  # noqa: N802
            parsed = urlparse(self.path or "/")
            path = parsed.path.rstrip("/") or "/"
            query = parse_qs(parsed.query)

            if path == "/api/reply":
                job = jobs.get((query.get("id", [""])[0] or "").strip())
                if job is None:
                    return self._text(404, json.dumps({"error": "no such job"}),
                                      "application/json")
                return self._text(200, json.dumps(job, ensure_ascii=False),
                                  "application/json")
            if path == "/health":
                return self._text(200, line + "\n")
            if path == "/gmail/auth/start":
                # Only the owner starts a consent, and only for a few minutes.
                if gmail is None or not gmail.ready:
                    return self._text(503, "gmail is not configured on this service\n")
                if not self._authorized(self._given_key(query)):
                    return self._text(401, "this link is the owner's to make\n")
                try:
                    state = gmail.start()
                except Exception as exc:  # noqa: BLE001 - report, never leak
                    return self._text(400, f"could not start: {str(exc)[:120]}\n")
                return self._send(
                    302, b"", "text/plain; charset=utf-8", {"Location": gmail.url(state)}
                )
            if path == "/gmail/auth/callback":
                # Google sends the person here with a code. The state must be one
                # this service minted, unused and fresh, and the account that
                # consented must be the owner's, or nothing is stored.
                if gmail is None or not gmail.ready:
                    return self._text(503, "gmail is not configured on this service\n")
                refused = query.get("error", [""])[0]
                if refused:
                    return self._text(400, f"google said no: {refused[:80]}\n")
                try:
                    gmail.finish(
                        query.get("code", [""])[0], query.get("state", [""])[0]
                    )
                except Exception as exc:  # noqa: BLE001 - report, never leak
                    return self._text(400, f"gmail auth failed: {str(exc)[:200]}\n")
                return self._text(200, "Sanad is connected to Gmail.\n")
            if path == "/privacy":
                return self._text(200, PRIVACY)
            if path == "/manifest.webmanifest":
                return self._send(
                    200,
                    json.dumps(MANIFEST, ensure_ascii=False).encode("utf-8"),
                    "application/manifest+json; charset=utf-8",
                )
            if path == "/icon.svg":
                return self._send(200, ICON.encode("utf-8"), "image/svg+xml")
            if path == "/api/enroll/new":
                if devices is None:
                    return self._text(503, json.dumps({"error": "enrollment is off"}), "application/json")
                if not limiter.allow("enroll:" + str(self.client_address[0]), ):
                    return self._text(429, json.dumps({"error": "slow down"}), "application/json")
                return self._text(200, json.dumps(devices.start()), "application/json")
            if path == "/api/enroll":
                if devices is None:
                    return self._text(503, json.dumps({"error": "enrollment is off"}), "application/json")
                info = devices.collect(query.get("id", [""])[0])
                extra = {}
                if info.get("status") == "approved" and info.get("token"):
                    extra["Set-Cookie"] = (
                        f"{COOKIE}={info.pop('token')}; Path=/; Max-Age=31536000; "
                        "HttpOnly; Secure; SameSite=Strict"
                    )
                return self._send(
                    200, json.dumps(info).encode("utf-8"), "application/json", extra
                )
            if path in ("/chat", "/app"):
                extra = {}
                given = query.get("k", [""])[0]
                if given and key_matches(given, token):
                    extra["Set-Cookie"] = (
                        f"{COOKIE}={given}; Path=/; Max-Age=2592000; HttpOnly; "
                        "Secure; SameSite=Strict"
                    )
                if not self._authorized(self._given_key(query)):
                    # No key and no enrolled device: show the way in, not a dead chat.
                    return self._send(
                        200, ENROLL_PAGE.encode("utf-8"), "text/html; charset=utf-8", extra
                    )
                return self._send(200, PAGE.encode("utf-8"), "text/html; charset=utf-8", extra)
            if path == "/":
                return self._send(302, b"", "text/plain; charset=utf-8", {"Location": "/chat"})
            return self._text(404, "not found\n")

        def do_POST(self) -> None:  # noqa: N802
            parsed = urlparse(self.path or "/")
            path = parsed.path.rstrip("/") or "/"
            # Read the body before any early return: an unread body on a
            # keep-alive connection corrupts the next request on the socket.
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                length = 0
            limit = MAX_UPLOAD if path == "/api/upload" else MAX_BODY
            if length < 0 or length > limit:
                return self._text(413, json.dumps({"error": "too large"}), "application/json")
            body = self.rfile.read(length) if length else b""
            if path not in ("/api/message", "/api/upload", "/api/approve", "/api/revoke"):
                return self._text(404, "not found\n")
            query = parse_qs(parsed.query)
            given = self._given_key(query)
            if not self._authorized(given):
                return self._text(401, json.dumps({"error": "unauthorized"}), "application/json")
            if not limiter.allow(given):
                return self._text(429, json.dumps({"error": "rate limited"}), "application/json")

            if path == "/api/upload":
                if attach is None:
                    return self._text(
                        503,
                        json.dumps({"error": "uploads are off"}, ensure_ascii=False),
                        "application/json",
                    )
                if not body:
                    return self._text(400, json.dumps({"error": "empty file"}), "application/json")
                raw_name = unquote(self.headers.get("X-File-Name") or "upload")
                try:
                    saved = attach.save_upload(body, raw_name)  # type: ignore[attr-defined]
                    if uploads is not None:
                        try:
                            uploads.save(  # type: ignore[attr-defined]
                                saved, raw_name, self.headers.get("Content-Type") or ""
                            )
                        except Exception as exc:  # a lost copy is not a lost upload
                            print(f"could not keep a copy: {type(exc).__name__}", flush=True)
                    description = attach.describe(saved)  # type: ignore[attr-defined]
                except Exception as exc:  # a bad file is a sentence, not a stack trace
                    return self._text(
                        400,
                        json.dumps({"error": str(exc)[:200]}, ensure_ascii=False),
                        "application/json",
                    )
                transcript = ""
                if "\nTranscription:\n" in description:
                    transcript = description.split("\nTranscription:\n", 1)[1]
                    transcript = transcript.split("\n\nThe owner's message with it:")[0].strip()
                return self._text(
                    200,
                    json.dumps(
                        {
                            "path": str(saved),
                            "name": saved.name,
                            "description": description,
                            "transcript": transcript,
                        },
                        ensure_ascii=False,
                    ),
                    "application/json",
                )

            if path == "/api/revoke":
                if devices is None:
                    return self._text(503, json.dumps({"error": "enrollment is off"}), "application/json")
                if not key_matches(given, token):
                    return self._text(401, json.dumps({"error": "unauthorized"}), "application/json")
                try:
                    payload = json.loads(body.decode("utf-8", "replace"))
                except Exception:
                    return self._text(400, json.dumps({"error": "bad json"}), "application/json")
                result = devices.revoke(payload.get("device_id"))
                return self._text(
                    200 if result.get("ok") else 400, json.dumps(result), "application/json"
                )

            if path == "/api/approve":
                # The human step. Only the owner's master key can approve a code,
                # and only for a code that is actually waiting. A free plan has no
                # shell, so this is how the host is asked to let one device in;
                # the CLI does the same thing on a machine with a shell.
                if devices is None:
                    return self._text(503, json.dumps({"error": "enrollment is off"}), "application/json")
                if not key_matches(given, token):
                    return self._text(401, json.dumps({"error": "unauthorized"}), "application/json")
                if not body:
                    return self._text(400, json.dumps({"error": "no code"}), "application/json")
                try:
                    payload = json.loads(body.decode("utf-8", "replace"))
                    code = str(payload.get("code") or "")
                except Exception:
                    return self._text(400, json.dumps({"error": "bad json"}), "application/json")
                result = devices.approve(code)
                return self._text(
                    200 if result.get("ok") else 400,
                    json.dumps(result),
                    "application/json",
                )

            if not body:
                return self._text(400, json.dumps({"error": "bad length"}), "application/json")
            try:
                payload = json.loads(body.decode("utf-8", "replace"))
                message = str(payload.get("message") or "").strip()
            except Exception:
                return self._text(400, json.dumps({"error": "bad json"}), "application/json")
            files = payload.get("files") or []
            if not isinstance(files, list):
                files = []
            files = [str(item) for item in files[:6] if str(item).strip()]
            if not message and not files:
                return self._text(400, json.dumps({"error": "empty message"}), "application/json")
            if files and attach is not None:
                described = []
                for item in files:
                    if not attach.owns(item):  # type: ignore[attr-defined]
                        described.append(f"(unknown file: {item})")
                        continue
                    try:
                        described.append(attach.describe(item))  # type: ignore[attr-defined]
                    except Exception as exc:
                        described.append(f"(could not read {item}: {exc})")
                message = (message + "\n\n" + "\n\n".join(described)).strip()
            if len(message) > MAX_MESSAGE:
                message = message[:MAX_MESSAGE]
            job_id = jobs.submit(message)
            return self._text(
                202, json.dumps({"id": job_id, "status": "pending"}), "application/json"
            )

    return Handler


def start_web_chat(
    port: int,
    respond,
    status: str = "",
    token: str = "",
    agent_name: str = "Sanad",
    attach=None,
    devices=None,
    uploads=None,
    gmail=None,
) -> ThreadingHTTPServer:
    """Serve the chat page, the manifest and /api/message on `port`."""
    server = ThreadingHTTPServer(
        ("0.0.0.0", int(port)), _make_handler(respond, status, token, agent_name, attach, devices, uploads, gmail)
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server
