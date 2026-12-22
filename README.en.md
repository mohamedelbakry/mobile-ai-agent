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
- 50 tests pass on Python 3.10 and 3.12 in CI, with no network and no keys.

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
- **Long polling, no webhook.** No public URL needed; runs behind NAT, on a phone in
  Termux, or in a free container. A small health endpoint is enabled when `PORT` is set.
- **Fails visibly.** Tool errors go back to the model as text, the loop has a step cap,
  and every failure path returns a sentence instead of a stack trace.
- **Text tool protocol.** Models without native tool calling can drive the same tools by
  replying with a small JSON object.

```bash
python -m unittest discover -s tests -t .   # 50 tests, no network, no key
```

## Run it

```bash
cp .env.example .env      # MODEL_API_KEY, TELEGRAM_BOT_TOKEN, TELEGRAM_OWNER_ID
pip install -r requirements.txt
python -m app             # Telegram bot, or the terminal UI with --cli
```

Keep keys in your own `.env`, never paste them into a chat, and rotate any key that leaks.

## Limits

- Refusals come from the model, not from this code. Open-weight models refuse less;
  nothing guarantees zero.
- No access to the owner's bank, cards or accounts behind a login.
- Free tiers rate limit and rename models; `MODEL_NAME` is a config value for a reason.

MIT licensed.
