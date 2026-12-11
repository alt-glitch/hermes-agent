"""Run one `main` conversation whose delegate_task calls go to the background, playing the CLI host.

Run with `main`'s interpreter under `b.sh`: `python main_background.py <spec.json>`. `main`'s `-z`
and `chat -q` always join their children, so this drives its `AIAgent` in-process as an
interactive CLI session (`platform="cli"`, durable persistence) and does what the CLI does between
turns: drain the finished units' completion events, claim and acknowledge each (the durable
compare-and-set), and run its text as the next user turn. The spec names the checkout, the home,
the scripted provider's URL, the toolsets and the prompt. Prints one JSON line: every completion
text in the order it was delivered, and whether a second claim of each was refused.
"""
import json
import os
import sys
import time
from pathlib import Path


def main() -> None:
    spec = json.loads(Path(sys.argv[1]).read_text())
    os.environ["HERMES_HOME"] = spec["home"]
    os.environ.pop("HERMES_SINGLE_QUERY_SESSION", None)
    sys.path.insert(0, spec["checkout"])
    import agent.subagents.background as background
    from persistence_assembly import open_persistence, profile_scope
    from run_agent import AIAgent
    from terminal_backends.process_registry import process_registry

    agent = AIAgent(persistence=open_persistence(profile_scope(), eager=True), platform="cli", base_url=spec["url"],
                    api_key="sk-fake-key-for-tests", provider="custom", model="fake-model", quiet_mode=True,
                    skip_context_files=True, skip_memory=True, enabled_toolsets=spec["toolsets"], max_iterations=20)
    convo = agent.run_conversation(user_message=spec["prompt"])
    frames: list[str] = []
    refused_again: list[bool] = []
    deadline = time.time() + spec.get("timeout", 60)
    while time.time() < deadline:
        drained = []
        for event, text in process_registry.drain_notifications(session_key=agent.session_id):
            claim = background.claim_event_delivery(event, "cli-idle")
            if claim is None:
                continue
            background.complete_event_delivery(event, claim)
            refused_again.append(background.claim_event_delivery(event, "another-host") is None)
            drained.append(text)
        for text in drained:
            frames.append(text)
            convo = agent.run_conversation(user_message=text, conversation_history=convo["messages"])
        if not drained and background.active_count() == 0:
            time.sleep(1.0)
            if background.active_count() == 0 and process_registry.completion_queue.empty():
                break
        time.sleep(0.2)
    agent.close()
    print(json.dumps({"frames": frames, "refused_again": refused_again}))
    sys.stdout.flush()
    os._exit(0)  # main's background workers and pools are daemons; do not wait on their teardown


if __name__ == "__main__":
    main()
