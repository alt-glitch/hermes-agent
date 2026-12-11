"""Run one `main` conversation turn in-process and redirect it mid-request (`AIAgent.redirect`).

Run with `main`'s interpreter under `b.sh`: `python main_redirect.py <spec.json>`. The spec names the
checkout, the home, the scripted provider's URL and log, the prompt, and each redirect as
`[requests_seen, seconds_after, text]`: once the provider has logged that many chat requests,
wait, then redirect. Prints one JSON line: the turn's final text and the redirect answers.
"""
import json
import os
import sys
import threading
import time
from pathlib import Path


def main() -> None:
    spec = json.loads(Path(sys.argv[1]).read_text())
    os.environ["HERMES_HOME"] = spec["home"]
    sys.path.insert(0, spec["checkout"])
    from run_agent import AIAgent

    log = Path(spec["log"])
    agent = AIAgent(base_url=spec["url"], api_key="sk-fake-key-for-tests", provider="custom", model="fake-model",
                    quiet_mode=True, platform="cli", session_id=spec["session_id"],
                    # A surface shows the stream; `main` keeps only text it showed as the cut reply's.
                    stream_delta_callback=lambda _text: None)
    answers: list[bool] = []

    def chats() -> int:
        if not log.exists():
            return 0
        return sum(1 for line in log.read_text().splitlines() if '"/v1/chat/completions"' in line
                   and '"tools"' in line)

    def redirect() -> None:
        for seen, after, text in spec["redirects"]:
            while chats() < seen:
                time.sleep(0.02)
            time.sleep(after)
            answers.append(agent.redirect(text))

    thread = threading.Thread(target=redirect, daemon=True)
    thread.start()
    result = agent.run_conversation(spec["prompt"])
    thread.join(timeout=5)
    print(json.dumps({"final": result.get("final_response"), "answers": answers}))


if __name__ == "__main__":
    main()
