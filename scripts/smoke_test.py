"""Live check: does this model/key actually drive the tools end to end?

    python scripts/smoke_test.py

It asks the agent to write a file and read it back, inside ./data/smoke.
Nothing outside that folder is touched.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import Settings, load_env_file  # noqa: E402
from app.llm import LLM  # noqa: E402
from app.agent import Agent  # noqa: E402
from app.workspace import Workspace  # noqa: E402
from app.tools import build_tools  # noqa: E402


def main() -> int:
    load_env_file()
    settings = Settings.from_env()
    problems = settings.problems()
    if problems:
        for problem in problems:
            print(f"✗ {problem}")
        print("\nFill them in .env first (see README).")
        return 2

    workspace = Path("data/smoke")
    workdir = Workspace(workspace, shell_timeout=30)
    tools = build_tools(workdir, enable_shell=True)
    llm = LLM(
        settings.base_url,
        settings.model,
        settings.api_key,
        native_tools=settings.native_tools,
        chat_path=settings.chat_path,
        send_temperature=settings.send_temperature,
    )
    agent = Agent(llm, tools, max_steps=6, workspace=str(workdir.root))

    print(f"model: {settings.model} @ {settings.base_url}{settings.chat_path}\n")
    answer = agent.run(
        "Write a file called smoke.txt with the text 'agent is alive', then read it "
        "back with read_file and tell me its exact contents."
    )
    print("\n=== answer ===")
    print(answer)

    target = workspace / "smoke.txt"
    if target.is_file() and "alive" in target.read_text(encoding="utf-8"):
        print("\n✓ end to end: the model called tools and the file exists")
        return 0
    print("\n✗ the file was not created - check the answer above")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
