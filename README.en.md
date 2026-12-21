# Mobile AI Agent

[![tests](https://github.com/mohamedelbakry/mobile-ai-agent/actions/workflows/tests.yml/badge.svg)](https://github.com/mohamedelbakry/mobile-ai-agent/actions/workflows/tests.yml)

A small, self-hosted AI agent with real tools — shell, files, HTTP, web search and an
optional headless browser — driven by a model in a loop and controlled from Telegram.

Built to run free: a free-tier model (Groq / Gemini / OpenRouter) and a free container.
The whole agent is ~1,200 lines of plain Python with no framework and one dependency
(`requests`).

## What it does

The model is not chatting about work, it is doing it:

```
you:  write a python script that prints the current date, run it, and save the output to log.txt
bot:  ⚙ write_file(date.py) → ok
      ⚙ shell(python3 date.py) → 2026-12-22
      ⚙ write_file(log.txt) → ok
      done: log.txt has 2026-12-22
```

## Tools

| tool | purpose |
| --- | --- |
| `shell` | run any command inside the workspace |
| `write_file` / `read_file` / `list_files` | file work, path-checked |
| `http_fetch` | fetch URLs and APIs, HTML converted to text |
| `web_search` | DuckDuckGo results with snippets |
| `browser` | optional Playwright Chromium for JS pages |

Adding a tool is one function plus a JSON schema; nothing else changes.

## Design notes

- **One protocol, any provider.** The client speaks OpenAI-compatible
  `POST /chat/completions`, so Groq, Gemini, OpenRouter, Ollama or a local vLLM server
  are a config change, not a rewrite.
- **Sandbox by construction, not by prompt.** Paths are resolved against a workspace
  root and refused if they escape it; shell commands run with a cleaned environment so
  the model's API key and the bot token are never visible to a command it writes.
- **Long polling, no webhook.** The bot needs no public URL, so it runs behind NAT, on a
  phone in Termux, or on a free container. A tiny health endpoint is enabled when `PORT`
  is set, for hosts that expect an open port.
- **Fails visibly.** Tool errors go back to the model as text, the loop has a step cap,
  and every failure path returns a sentence instead of a stack trace.
- **Tested without a model.** A mock OpenAI-compatible server, a mock Telegram API and a
  mock website drive 44 tests: the full loop, tool calls, path escapes, secret leakage,
  retries, chunking, authorization and session trimming.

```bash
python -m unittest discover -s tests -t .   # 44 tests, no network, no key
```

## Run it

```bash
cp .env.example .env      # add MODEL_API_KEY and TELEGRAM_BOT_TOKEN
pip install -r requirements.txt
python -m app             # Telegram bot, or the terminal UI with --cli
```

Docker: `docker compose up -d --build`. Free hosting options and the phone-first
walkthrough are in the Arabic README (`README.md`).

## Honest limits

- Refusals come from the model, not from this code. Open-weight models refuse less;
  nothing guarantees zero.
- The sandbox has no access to the owner's bank or cards — it is a shell, files and the
  web inside one container.
- The sandbox is a guard rail, not a jail: it runs with the container user's permissions.
  Run it in Docker or a dedicated VM.
- Free tiers rate limit and rename models. `MODEL_NAME` is a config value for a reason.

MIT licensed.
