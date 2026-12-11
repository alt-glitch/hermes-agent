"""Run `main`'s conversation turns in-process and let its background memory/skill review run.

Run with `main`'s interpreter under `b.sh`: `python main_review.py <spec.json>`. The spec names the
checkout, the home, the scripted provider's URL and log, the prompts, the notification mode
(`display.memory_notifications`) and, per turn after the first, how many chat requests the provider
must have logged before it starts (0: wait for the previous turn's review to finish first). Prints
one JSON line: the review lines the host was given and each turn's reply.
"""
import json
import os
import sys
import threading
import time
from pathlib import Path


def _reviewing() -> bool:
    return any(thread.name == "bg-review" for thread in threading.enumerate())


def _settle() -> None:
    deadline = time.monotonic() + 60
    while _reviewing() and time.monotonic() < deadline:
        time.sleep(0.05)


def main() -> None:
    spec = json.loads(Path(sys.argv[1]).read_text())
    os.environ["HERMES_HOME"] = spec["home"]
    sys.path.insert(0, spec["checkout"])
    from run_agent import AIAgent

    log = Path(spec["log"])

    def chats() -> int:
        if not log.exists():
            return 0
        return sum(1 for line in log.read_text().splitlines() if '"/v1/chat/completions"' in line
                   and '"tools"' in line)

    lines: list[str] = []
    agent = AIAgent(base_url=spec["url"], api_key="sk-fake-key-for-tests", provider="custom", model="fake-model",
                    quiet_mode=True, platform="cli", session_id="review-case")
    agent.background_review_callback = lines.append   # how the gateway and the TUI are told
    agent.memory_notifications = spec["notifications"]
    agent._safe_print = lambda *_args, **_kwargs: None
    history, replies = None, []
    for n, prompt in enumerate(spec["prompts"]):
        gate = spec["gates"][n] if n < len(spec["gates"]) else 0
        if gate:
            while chats() < gate:
                time.sleep(0.02)
        else:
            _settle()
        result = agent.run_conversation(prompt, conversation_history=history)
        history = result["messages"]
        replies.append(result.get("final_response"))
    _settle()
    print(json.dumps({"lines": lines, "replies": replies}))


if __name__ == "__main__":
    main()
