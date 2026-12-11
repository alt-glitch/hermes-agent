"""Run `main`'s conversation turns in-process, then its `/context` breakdown (`agent/context_breakdown.py`).

Run with `main`'s interpreter under `b.sh`: `python main_context.py <spec.json>`. The spec names the
checkout, the home, the scripted provider's URL and the prompts. Prints one JSON line: the breakdown
payload, the prompt's tiers and memory blocks, tools[], and the history it was computed over.
"""
import json
import os
import sys
from pathlib import Path


def main() -> None:
    spec = json.loads(Path(sys.argv[1]).read_text())
    os.environ["HERMES_HOME"] = spec["home"]
    sys.path.insert(0, spec["checkout"])
    from agent.context_breakdown import _memory_blocks, compute_session_context_breakdown
    from agent.system_prompt import build_system_prompt_parts
    from run_agent import AIAgent

    agent = AIAgent(base_url=spec["url"], api_key="sk-fake-key-for-tests", provider="custom", model="fake-model",
                    quiet_mode=True, platform="cli", session_id="context-case")
    history = None
    for prompt in spec["prompts"]:
        result = agent.run_conversation(prompt, conversation_history=history)
        history = result["messages"]
    parts = build_system_prompt_parts(agent)
    memory, user = _memory_blocks(agent)
    payload = compute_session_context_breakdown(agent, history)
    payload.pop("prompt_cache", None)
    print(json.dumps({"payload": payload, "parts": {k: parts.get(k, "") for k in ("stable", "context", "volatile")},
                      "memory": [b for b in (memory, user) if b], "tools": agent.tools, "history": history},
                     default=str))


if __name__ == "__main__":
    main()
