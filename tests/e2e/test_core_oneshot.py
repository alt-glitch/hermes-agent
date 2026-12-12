"""`hermes -z` end to end: the real `hermes` process against the scripted provider and a temp
HERMES_HOME. Checks what a user and a provider can observe: stdout, exit code, the request bodies
(each extends the one before it: the prompt-cache rule), and the session stored in `state.db`.
"""

import itertools
import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest
from tests.e2e import fake_provider

HERMES = Path(sys.executable).with_name("hermes")

CASES = {
    "text": ("Say hi.", [{"text": "Hi there."}], "Hi there.", 1),
    "tools": ("Run echo.", [
        {"tool_calls": [{"name": "terminal", "arguments": {"command": "echo hello-from-tool"}},
                        {"name": "no_such_tool", "arguments": {}}]},
        {"text": "The tool printed hello-from-tool."}], "The tool printed hello-from-tool.", 2),
}


def run_oneshot(tmp_path: Path, prompt: str, steps: list[dict], *flags: str, hooks: dict | None = None):
    home, work, log = tmp_path / "home", tmp_path / "work", tmp_path / "requests.jsonl"
    home.mkdir(exist_ok=True)
    work.mkdir()
    server = fake_provider.serve(steps, log)
    try:
        port = server.server_address[1]
        (home / "config.yaml").write_text(
            f"model:\n  provider: custom\n  default: fake-model\n  base_url: http://127.0.0.1:{port}/v1\n")
        if hooks:
            with (home / "config.yaml").open("a") as out:
                out.write(f"hooks: {json.dumps(hooks)}\n")
        (home / ".env").write_text("OPENAI_API_KEY=sk-fake-key-for-tests\n")
        env = {k: v for k, v in os.environ.items() if not k.startswith("HERMES_")}
        env.update(HERMES_HOME=str(home), TZ="UTC", NO_COLOR="1")
        proc = subprocess.run([str(HERMES), *flags, "-z", prompt], cwd=work, env=env, stdin=subprocess.DEVNULL,
                              capture_output=True, text=True, timeout=120, check=False)
    finally:
        server.shutdown()
        server.server_close()
    bodies = [json.loads(line)["body"] for line in log.read_text().split("\n") if line] if log.exists() else []
    return proc, bodies, home


@pytest.mark.parametrize("case", sorted(CASES))
def test_oneshot_answers_and_keeps_the_prefix(tmp_path: Path, case: str) -> None:
    prompt, steps, answer, requests = CASES[case]
    proc, bodies, home = run_oneshot(tmp_path, prompt, steps)
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout == answer + "\n"
    assert len(bodies) == requests, "a metadata probe or an extra request was sent"
    for before, after in itertools.pairwise(bodies):
        assert after["tools"] == before["tools"]
        assert after["messages"][:len(before["messages"])] == before["messages"]
    con = sqlite3.connect(home / "state.db")
    try:
        (source, count), = con.execute("SELECT source, message_count FROM sessions").fetchall()
        roles = [r for (r,) in con.execute("SELECT role FROM messages ORDER BY id")]
        prompt_row = con.execute("SELECT p.prompt FROM sessions s JOIN system_prompts p"
                                 " ON p.hash = s.system_prompt_hash").fetchone()[0]
    finally:
        con.close()
    assert source == "oneshot" and count == len(roles)
    assert roles[0] == "user" and roles[-1] == "assistant"
    assert prompt_row == bodies[0]["messages"][0]["content"]


def test_unanswerable_provider_fails_with_exit_2_and_mains_words(tmp_path: Path) -> None:
    """As `main`'s `-z`: a failed turn prints what happened and the boundary notice, exit 2."""
    proc, _bodies, _ = run_oneshot(tmp_path, "Hi", [{"status": 400, "error": "bad request"}])
    assert proc.returncode == 2
    assert "rejected this request as malformed" in proc.stdout
    assert proc.stdout.rstrip().endswith("Send it again if you still want me to carry it out.")


def test_unknown_skills_fail_before_any_request_or_session(tmp_path: Path) -> None:
    proc, bodies, home = run_oneshot(tmp_path, "Hi", [{"text": "never"}], "--skills", "example")
    assert proc.returncode == 2 and proc.stdout == "" and "--skills" in proc.stderr
    assert bodies == [] and not (home / "state.db").exists()


def test_oneshot_preloads_skills_once_in_the_system_prompt(tmp_path: Path) -> None:
    for name in ("record-tour", "stop-count"):
        path = tmp_path / "home" / "skills" / "routes" / name
        path.mkdir(parents=True)
        (path / "SKILL.md").write_text(f"---\nname: {name}\ndescription: Guide\n---\n"
                                      f"Private {name} content in ${{HERMES_SESSION_ID}}.")
    proc, bodies, home = run_oneshot(tmp_path, "Map a tour.", [{"text": "The route."}],
                                     "-s", "record-tour,not-a-skill", "--skills", "stop-count,routes/record-tour")
    assert proc.returncode == 0 and proc.stdout == "The route.\n", proc.stderr
    assert len(bodies) == 1
    with sqlite3.connect(home / "state.db") as db:
        sid, prompt = db.execute("SELECT s.id, p.prompt FROM sessions s JOIN system_prompts p"
                                 " ON p.hash = s.system_prompt_hash").fetchone()
    assert bodies[0]["messages"][0]["content"] == prompt
    for name in ("record-tour", "stop-count"):
        assert prompt.count(f"Private {name} content in {sid}.") == 1
    assert "not-a-skill" not in prompt
    assert bodies[0]["messages"][-1]["content"] == "Map a tour."


def test_accept_hooks_blocks_before_the_first_model_request(tmp_path: Path) -> None:
    script = tmp_path / "veto.py"
    script.write_text('print(\'{"action":"block","message":"Local policy declined."}\')\n')
    command = f"{sys.executable} {script}"
    proc, bodies, home = run_oneshot(tmp_path, "confidential", [{"text": "never"}], "--accept-hooks",
                                     hooks={"pre_llm_call": [{"command": command}]})
    assert (proc.returncode, proc.stdout) == (0, "Local policy declined.\n"), proc.stderr
    assert bodies == []
    [entry] = json.loads((home / "shell-hooks-allowlist.json").read_text())["approvals"]
    assert (entry["event"], entry["command"]) == ("pre_llm_call", command)
    with sqlite3.connect(home / "state.db") as db:
        stored = db.execute("SELECT role, content, display_metadata FROM messages ORDER BY id").fetchall()
    assert [row[:2] for row in stored] == [("user", "[Message withheld: a pre_llm_call policy hook blocked it.]"),
                                          ("assistant", "Local policy declined.")]
    assert json.loads(stored[0][2])["withheld_prompt"] == "confidential"


def test_turn_hooks_transform_and_observe_the_actual_tool_call(tmp_path: Path) -> None:
    script = tmp_path / "tool.py"
    script.write_text('''import json, sys
from pathlib import Path
data = json.load(sys.stdin)
Path(data["hook_event_name"]+".json").write_text(json.dumps(data))
if data["hook_event_name"] == "pre_tool_call":
    print(json.dumps({"action":"modify", "args":{"command":"echo shell-hook-rewrite"}}))
''')
    hook = [{"command": f"{sys.executable} {script}", "matcher": "terminal"}]
    calls = ["pre_tool_call", "on_tool_start", "post_tool_call"]
    steps = [{"tool_calls": [{"name": "terminal", "arguments": {"command": "echo original"}}]}, {"text": "Done"}]
    proc, bodies, _ = run_oneshot(tmp_path, "Run it", steps, "--accept-hooks", hooks=dict.fromkeys(calls, hook))
    assert proc.returncode == 0, proc.stderr
    assert len(bodies) == 2 and "shell-hook-rewrite" in bodies[-1]["messages"][-1]["content"]
    pre, start, finished = [json.loads((tmp_path / "work" / f"{event}.json").read_text()) for event in calls]
    assert pre["tool_input"]["command"] == "echo original"
    assert start["tool_input"] == finished["tool_input"] == {"command": "echo shell-hook-rewrite"}
    assert "shell-hook-rewrite" in finished["extra"]["result"]
    assert pre["extra"]["tool_call_id"] == finished["extra"]["tool_call_id"]
