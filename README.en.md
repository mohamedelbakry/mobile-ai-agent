# Mobile AI Agent

[![tests](https://github.com/mohamedelbakry/mobile-ai-agent/actions/workflows/tests.yml/badge.svg)](https://github.com/mohamedelbakry/mobile-ai-agent/actions/workflows/tests.yml)

A small, self-hosted AI agent with real tools — files, HTTP, web search, an optional
headless browser, and an optional shell — driven by a model in a loop and controlled
from Telegram. One dependency (`requests`), no framework.

## Status: local prototype, not a hardened service

Read this before trusting it with anything:

- **No live model call has been run.** The code is tested against a mock model, not
  against Groq or Gemini. `python -m app --check` is the first real check, with your key.
- **The Dockerfile has never been built.** It is written, not exercised.
- **The Telegram bot has only been tested against a mock Bot API**, never a real token.
- 54 tests pass on Python 3.10 and 3.12 in CI, with no network and no keys.

## Tools

| tool | purpose |
| --- | --- |
| `write_file` / `read_file` / `list_files` | file work, confined to one working directory |
| `http_fetch` | fetch URLs and APIs, HTML converted to text |
| `web_search` | DuckDuckGo results with snippets |
| `browser` | optional Playwright Chromium for JS pages |
| `shell` | **off by default**; enable with `ENABLE_SHELL=true` and read Security first |

Adding a tool is one function plus a JSON schema; nothing else changes.

## Security, plainly

There is no sandbox here. What exists:

- **File tools are confined to one directory.** Paths outside it are refused. That stops
  a tool wandering the machine; it is not isolation, because the process itself can read
  whatever the user can.
- **The shell is off by default.** When enabled, a command runs with the agent process's
  own permissions — it can read what that process can read and reach the network. The
  environment is scrubbed so the model never sees `MODEL_API_KEY` or the bot token, but
  that is hygiene, not protection.

The real boundary is the container or VM you run it in. If you want the shell, run the
whole thing in Docker or a dedicated VM, not on your main machine.

Telegram access fails closed: the bot requires `TELEGRAM_OWNER_ID` and refuses to start
without it. A stranger who messages it gets their own numeric id back and nothing else.

## Design notes

- **One protocol, any provider.** OpenAI-compatible `POST /chat/completions`, so Groq,
  Gemini, OpenRouter, Ollama or a local vLLM server are a config change.
- **A chain, not a single model.** The strongest model that fits the task and the
  fastest one when the turn is simple: a one-line question with no tool round yet
  goes to the small fast model, a tool-heavy or long turn goes to the strong one.
  On a 429, a 503, a timeout or any provider error the request moves to the next
  provider instead of failing. Add `GEMINI_API_KEY`, `CEREBRAS_API_KEY`,
  `OPENROUTER_API_KEY` or `COHERE_API_KEY` and the chain widens with no code change.
- **Uploads survive a restart.** The free host has no persistent disk, so every
  upload is also kept in the hosted database (base64, 4 MB per file, last 40) and
  put back on disk the moment a tool asks for it. Without that, a file he sends is
  gone at the next deploy.
- **A turn has a time budget.** One message gets 150 seconds of work; past that the
  agent stops itself and says so, and the chat queue has an outer wall so a stuck
  turn cannot leave the next message unanswered. The page shows "still working"
  with the seconds spent instead of a spinner that never ends.
- **No reusable secret in a URL or an app.** Access is per device: the page asks
  for a six-digit code that lives ten minutes, a person approves it once on the
  host (`python -m app --approve-code 123456`), and approval mints a device token
  stored only as a SHA-256 hash, handed to that page once and kept in an HttpOnly
  cookie. `--devices` lists them, `--revoke-device ID` kills one. Requests are
  logged with the path, the status and a short fingerprint of the key presented,
  never the key.
- **Speech out.** A `say` tool turns a reply into a real audio file and sends it
  as a Telegram voice note (Gemini TTS first, Groq's Orpheus as the fallback; the
  Arabic model is chosen for Arabic text). The file's duration is read back from
  the file itself before anything claims success. Over the web chat there is no
  file delivery yet, so the audio is written to the workspace and named in the reply.
- **Images read by Gemini first** (it reads a chart's title, lines and colours
  correctly; the small Groq vision model does not), with Groq as the fallback.
  Free tiers are busy sometimes: `--check` prints the whole chain and the vision
  order, and the start-up log prints it too.
- **Long polling, no webhook.** No public URL needed; runs behind NAT, on a phone in
  Termux, or in a free container. A small health endpoint is enabled when `PORT` is set.
- **Fails visibly.** Tool errors go back to the model as text, the loop has a step cap,
  and every failure path returns a sentence instead of a stack trace.
- **Text tool protocol.** Models without native tool calling can drive the same tools by
  replying with a small JSON object.

```bash
python -m unittest discover -s tests -t .   # 54 tests, no network, no key
```

## Run it

```bash
cp .env.example .env      # MODEL_API_KEY, TELEGRAM_BOT_TOKEN, TELEGRAM_OWNER_ID
pip install -r requirements.txt
python -m app             # Telegram bot, or the terminal UI with --cli
```

### On a free host (Render)

Hugging Face Spaces now need a paid plan to run a Docker Space. Render's free web
service does not: no card, 750 instance hours a month, deploy straight from this
public repo as a Docker service, `Free` instance type.

Environment: `MODEL_PROVIDER=groq`, `MODEL_API_KEY`, `TELEGRAM_BOT_TOKEN`,
`TELEGRAM_OWNER_ID`, `ENABLE_SHELL=false`, `ENABLE_BROWSER=false`, `DATA_DIR=/data`.

A free web service stops after 15 minutes with no inbound request, and a polling bot
only makes outbound calls, so the app pings its own public URL every 10 minutes
(`RENDER_EXTERNAL_URL` is read automatically). With no Telegram token yet it stays up
and `/` answers `waiting for Telegram credentials`, so the host does not restart-loop
it. Files are ephemeral on Render: anything the agent writes is lost on restart.

Keep keys in your own `.env`, never paste them into a chat, and rotate any key that leaks.

## Limits

- Refusals come from the model, not from this code. Open-weight models refuse less;
  nothing guarantees zero.
- No access to the owner's bank, cards or accounts behind a login.
- Free tiers rate limit and rename models; `MODEL_NAME` is a config value for a reason.

MIT licensed.
