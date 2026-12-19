"""A question or a secret prompt the agent puts to a person reaches the paired phones as `main`'s connector sends it.

`main`'s gateway serves the classic CLI's, the terminal UI's and the desktop's sessions (platform `local`); each asks
the clarify tool's whole batch as one `clarify` request (session_clarify_batch.py) and a skill's key as the masked
`secret` request (session_secret_prompt.py), and its connector notifies each from `on_session_prompt`, addressed
with the turn's origin. A messaging platform's question is asked where the person already is and notifies nothing
(`on_human_input_request` passes only approvals and `local` waits). This tree runs a real turn through its RPC server
with a scripted model whose tool asks; `main`'s plugin is handed the prompt as its gateway hands it
(main_mobile_prompt.py, under b.sh). A stand-in relay records each `/notify`; the opened notification must be equal:
title, subtitle, body (the first question with its options, or the secret's prompt), kind, thread, the id that
names the prompt and the question the app may answer by typing.
"""

import base64
import importlib
import json
import os
import shutil
import subprocess
import sys
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest
from hermes_plugin import testing
from hermes_plugin.hooks import QuestionOpen, TurnStart
from tests.differential.test_plugins_mobile_push_vs_main import INSTALL_KEY, PLUGIN, PREVIEW_KEY, opened
from tests.e2e import fake_provider
from tests.e2e.test_rpc_conversation import Peer

from hermes.core.redact import Mode, Redactor

HERE = Path(__file__).resolve().parent
pytestmark = [pytest.mark.platforms("posix"),
              pytest.mark.skipif(not os.environ.get("HERMES_BASELINE"), reason="HERMES_BASELINE is not set"),
              pytest.mark.skipif(not (PLUGIN / "plugin.yaml").is_file(), reason="no hermes-official-plugins checkout")]

CLARIFY = {"tool_calls": [{"name": "clarify", "arguments": {"questions": [
    {"question": "Which colour should the banner be? Token sk-proj-abcdefghijklmnopqrstuv1234",
     "choices": ["red", "blue"], "multi_select": True}, {"question": "Why?"}]}}]}
SKILL = """---
name: demo-keyed
description: Demo
required_environment_variables:
  - name: DEMO_API_KEY
    prompt: Enter demo key
    help: Demo account settings
---

Use the demo.
"""
VIEW = {"tool_calls": [{"name": "skill_view", "arguments": {"name": "demo-keyed"}}]}


class Relay:
    """Records every POST with its path (main's connector also reports Live Activity to `/activity`)."""

    def __init__(self) -> None:
        self.received: list[tuple[str, str, dict[str, Any]]] = []
        self.notified = threading.Event()
        relay = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                relay.received.append((self.path, self.headers.get("Authorization", ""), body))
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(b'{"status": "sent", "delivered": 1}')
                if self.path == "/notify":
                    relay.notified.set()

            def log_message(self, *_args: object) -> None:
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"

    def notifications(self, since: int) -> list[dict[str, Any]]:
        return [opened((bearer, body)) for path, bearer, body in self.received[since:] if path == "/notify"]


@pytest.fixture
def relay() -> Iterator[Relay]:
    server = Relay()
    yield server
    server.server.shutdown()
    server.server.server_close()


def _paired(home: Path, relay: Relay) -> None:
    """A profile `main` paired: relay URL and install key in its `.env`, the preview key in the profile, `main`'s
    catalog plugin installed."""
    key = home / "plugin-data" / "hermes-mobile-push" / "preview_key"
    key.parent.mkdir(parents=True)
    key.write_text(base64.b64encode(PREVIEW_KEY).decode())
    (home / ".env").write_text(f"HERMES_MOBILE_PUSH_RELAY_URL={relay.url}\n"
                               f"HERMES_MOBILE_PUSH_INSTALL_KEY={INSTALL_KEY}\nOPENAI_API_KEY=sk-fake\n")
    shutil.copytree(PLUGIN, home / "plugins" / "hermes-mobile-app-connector",
                    ignore=shutil.ignore_patterns("tests", "__pycache__"))


def _main(tmp_path: Path, relay: Relay, hook: str, fields: dict[str, Any]) -> list[dict[str, Any]]:
    home = tmp_path / f"main-{hook}"
    _paired(home, relay)
    prefix = os.environ["HERMES_BASELINE"].split()
    env = {k: v for k, v in os.environ.items() if not k.startswith(("HERMES_", "PYTHONPATH"))}
    env.update(BENCH_HOME=str(home), HERMES_HOME=str(home), HERMES_RUNTIME_DIR=str(tmp_path / "rt"),
               HERMES_MOBILE_PUSH_RELAY_URL=relay.url, HERMES_MOBILE_PUSH_INSTALL_KEY=INSTALL_KEY)
    before = len(relay.received)
    done = subprocess.run([*prefix, str(HERE / "main_mobile_prompt.py"), str(PLUGIN), hook, json.dumps(fields)],
                          env=env, capture_output=True, text=True, timeout=300, check=False)
    assert done.returncode == 0, done.stderr[-4000:]
    return relay.notifications(before)


def _ours(tmp_path: Path, relay: Relay, session_id: str, source: str, steps: list[dict[str, Any]],
          answer: dict[str, Any], *, expect: bool) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Run one turn whose tool asks; answer the prompt once it is open (and, when *expect*, once its push arrived).
    Returns the prompt as the client saw it and the notifications other than the turn's reply."""
    home = tmp_path / f"ours-{source}-{session_id}"
    _paired(home, relay)
    (home / "skills" / "demo-keyed").mkdir(parents=True)
    (home / "skills" / "demo-keyed" / "SKILL.md").write_text(SKILL)
    model = fake_provider.serve([*steps, {"text": "Done."}], tmp_path / f"model-{source}-{session_id}.jsonl")
    (home / "config.yaml").write_text("plugins:\n  enabled: [hermes-mobile-app-connector]\nmodel:\n  provider: custom\n"
                                      f"  default: fake\n  base_url: http://127.0.0.1:{model.server_address[1]}/v1\n")
    env = {k: v for k, v in os.environ.items() if not k.startswith("HERMES_")} | {"HERMES_HOME": str(home), "TZ": "UTC"}
    proc = subprocess.Popen([sys.executable, "-m", "hermes.rpc", "--stdio"], stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env, cwd=tmp_path)
    assert proc.stdin is not None and proc.stdout is not None
    stdin, stdout = proc.stdin, proc.stdout

    def send(text: str) -> None:
        stdin.write(text.encode() + b"\n")
        stdin.flush()

    before = len(relay.received)
    relay.notified.clear()
    try:
        peer = Peer(send, lambda timeout: stdout.readline().decode())
        peer.call("hello", {"protocol": 1, "client": "e2e"})
        peer.call("session.follow", {"session": session_id})
        peer.call("turn.send", {"session": session_id, "request": "r1", "text": "Set it up.",
                                "create": {"source": source}})
        prompt = peer.until("prompt.opened", timeout=120)["event"]["prompt"]
        if expect:
            assert relay.notified.wait(60), "no notification reached the relay"
        assert peer.call("turn.respond", {"session": session_id, "prompt": prompt["id"], "answer": answer})["accepted"]
        assert peer.until("turn.finished", timeout=120)["event"]["outcome"] == "answered"
    finally:
        stdin.close()
        proc.wait(timeout=60)  # the plugin's hooks and its delivery thread finish before the server exits
        model.shutdown()
        model.server_close()
    return prompt, [n for n in relay.notifications(before) if n["public"].get("kind") != "reply"]


def _prompt_id(notifications: list[dict[str, Any]]) -> str:
    """The id our push names the prompt by: `main`'s gateway names it by its own opaque id, handed to `main`'s side
    as is, so the two notifications can be compared whole."""
    assert len(notifications) == 1, notifications
    return notifications[0]["private"]["hermes"]["request_id"]


def _origin(session_id: str, source: str) -> dict[str, str]:
    return {"profile": "default", "source": source, "session_id": session_id}


@pytest.mark.parametrize("source", ["desktop", "tui"])
def test_a_question_in_hermes_own_session_notifies_as_with_main(tmp_path: Path, relay: Relay, source: str) -> None:
    prompt, ours = _ours(tmp_path, relay, "chat-q", source, [CLARIFY],
                         {"kind": "clarify", "answers": {"q0": ["red (Recommended)"], "q1": None}}, expect=True)
    wire = [{"qid": q["id"], "question": q["question"], "choices": q["choices"], "multi_select": q["multi_select"]}
            for q in prompt["questions"]]
    fields = {"kind": "clarify", "prompt_id": _prompt_id(ours), "params": {"questions": wire},
              "origin": _origin("chat-q", source)}
    theirs = _main(tmp_path, relay, "session_prompt", fields)
    assert len(theirs) == 1
    assert ours == theirs, json.dumps({"ours": ours, "main": theirs}, indent=1, sort_keys=True)
    private = theirs[0]["private"]
    assert private["title"] == "Question" and private["hermes"]["question_id"] == "q0"
    assert private["body"].startswith("Which colour should the banner be?")
    assert private["body"].endswith("\nOptions: red (Recommended), blue\nYou can choose more than one.")
    assert "abcdefghijklmnopqrstuv1234" not in private["body"]
    assert "Which colour" not in json.dumps(theirs[0]["public"])


def test_a_secret_prompt_notifies_as_with_main(tmp_path: Path, relay: Relay) -> None:
    prompt, ours = _ours(tmp_path, relay, "chat-s", "desktop", [VIEW], {"kind": "secret", "value": None},
                         expect=True)
    assert prompt["kind"] == "secret" and prompt["name"] == "DEMO_API_KEY"
    params = {"env_var": prompt["name"], "prompt": prompt["description"]}
    theirs = _main(tmp_path, relay, "session_prompt", {"kind": "secret", "prompt_id": _prompt_id(ours),
                                                       "params": params, "origin": _origin("chat-s", "desktop")})
    assert len(theirs) == 1
    assert ours == theirs, json.dumps({"ours": ours, "main": theirs}, indent=1, sort_keys=True)
    assert theirs[0]["private"]["title"] == "Secret needed"
    assert theirs[0]["private"]["body"] == "Enter demo key\nDemo account settings"


def test_mains_rule_for_a_messaging_platforms_question(tmp_path: Path, relay: Relay) -> None:
    """`main` passes a messaging platform's clarify nowhere: it is asked in the chat. (Not run on this tree: the
    only chat platform a test can script, loopback, runs its turns as the CLI's.)"""
    fields = {"kind": "clarify", "platform": "telegram", "session_id": "chat-t", "prompt": "Which colour?"}
    assert _main(tmp_path, relay, "human_input", fields) == []


PORT = Path(__file__).resolve().parents[2] / "plugins" / "hermes-mobile-app-connector"
LOADED = testing.load(PORT)
push: Any = importlib.import_module(f"{LOADED.package}.push")


class _Redacting(testing.FakePlugin):
    """The stand-in host, masking credentials as Hermes' own plugin handle does (`plugin.redact`: the redactor,
    forced on, as `main` masks a prompt's command before the lock screen)."""

    def redact(self, text: str) -> str:
        return str(Redactor().redact(text, Mode(force=True))) if text else text


def _connector(tmp_path: Path, relay: Relay, events: list[QuestionOpen]) -> list[dict[str, Any]]:
    """This tree's connector, its real handlers under the SDK's stand-in host paired to *relay*, told a desktop turn
    started and then each of *events*: what reached the relay's `/notify`."""
    home = tmp_path / "ours-vault"
    _paired(home, relay)
    shutil.rmtree(home / "plugins")   # the stand-in host loads the port itself
    plugin = _Redacting(id="hermes-mobile-app-connector", root=PORT, data_dir=tmp_path / "data", home=home,
                        secrets={"HERMES_MOBILE_PUSH_RELAY_URL": relay.url,
                                 "HERMES_MOBILE_PUSH_INSTALL_KEY": INSTALL_KEY})
    before = len(relay.received)
    push.turn_started(TurnStart(events[0].session_id, 1, "Sign me in.", "desktop"), plugin)
    for event in events:
        push.question_opened(event, plugin)
    push.DELIVERIES.close(5.0)   # sent, and its worker stopped
    return relay.notifications(before)


@pytest.mark.parametrize("site", ["127.0.0.1:8123", ""])
def test_a_browser_login_prompt_notifies_as_mains_vault_requests(tmp_path: Path, relay: Relay, site: str) -> None:
    """`main`'s desktop asks a site's one-time code (`vault.code`) and a login to save (`vault.save_login`, sign-in
    name and password on one card) as their own requests, and its connector pings "Input needed" with its own words
    for each. Here the browser vault asks them as secrets whose `purpose` says which (the fields
    test_tools_browser_vault.py proves the vault sets); the save's password, asked right after its name, pings no
    second time, as main's one card did not."""
    host = {"site": site} if site else {}
    ours = _connector(tmp_path, relay, [
        QuestionOpen("chat-v", "q-code", "secret", "The verification code sent you.", name=f"one-time code for {site}",
                     purpose="one_time_code", site=site),
        QuestionOpen("chat-v", "q-login", "secret", "The email you sign in with.", name=f"login for {site}",
                     purpose="save_login", site=site),
        QuestionOpen("chat-v", "q-password", "secret", "The password.", name=f"password for {site}",
                     purpose="save_login_password", site=site)])
    origin = _origin("chat-v", "desktop")
    theirs = [*_main(tmp_path / "code", relay, "session_prompt", {"kind": "vault.code", "prompt_id": "q-code",
                                                                    "params": {**host, "hint": ""}, "origin": origin}),
              *_main(tmp_path / "login", relay, "session_prompt", {
                  "kind": "vault.save_login", "prompt_id": "q-login",
                  "params": {"origin": f"http://{site}" if site else "", **host}, "origin": origin})]
    assert len(theirs) == 2
    assert ours == theirs, json.dumps({"ours": ours, "main": theirs}, indent=1, sort_keys=True)
    assert [n["private"]["title"] for n in theirs] == ["Input needed"] * 2
    assert [n["private"]["body"] for n in theirs] == (
        [f"Hermes needs a one-time code for {site}.", f"Save a login for {site}?"] if site
        else ["Hermes needs a one-time code.", "Save a login?"])


@pytest.mark.parametrize("command", ["sudo apt-get install -y ripgrep", ""])
def test_a_sudo_password_prompt_notifies_as_mains_sudo_request(tmp_path: Path, relay: Relay, command: str) -> None:
    """`main` asks a command's sudo password as its own `sudo` request and pings "Password needed" naming the command
    (credentials masked). Here the terminal asks it as a secret whose purpose is `sudo`, with the command."""
    ours = _connector(tmp_path, relay, [
        QuestionOpen("chat-v", "q-sudo", "secret", "Enter your password for sudo.", name="sudo password",
                     purpose="sudo", command=command)])
    theirs = _main(tmp_path / "sudo", relay, "session_prompt", {
        "kind": "sudo", "prompt_id": "q-sudo", "params": {"command": command} if command else {},
        "origin": _origin("chat-v", "desktop")})
    assert len(theirs) == 1
    assert ours == theirs, json.dumps({"ours": ours, "main": theirs}, indent=1, sort_keys=True)
    private = theirs[0]["private"]
    assert private["title"] == "Password needed" and theirs[0]["public"]["kind"] == "sudo"
    assert private["body"].startswith("Hermes needs your administrator password to continue.")


def test_a_sudo_prompts_command_reaches_the_lock_screen_masked(tmp_path: Path, relay: Relay) -> None:
    """The command is masked as Hermes masks credentials before a lock screen. (`main` writes `--token ***`; this
    build's redactor keeps the token's ends, `sk-pro...1234`: a redactor difference core owns, not the connector's.)"""
    command = "sudo apt-get install -y ripgrep --token sk-proj-abcdefghijklmnopqrstuv1234"
    (ours,) = _connector(tmp_path, relay, [QuestionOpen("chat-v", "q-sudo", "secret", "Enter your password for sudo.",
                                                        name="sudo password", purpose="sudo", command=command)])
    assert ours["private"]["body"].startswith("Hermes needs your administrator password to continue.\nCommand: sudo")
    assert "abcdefghijklmnopqrstuv1234" not in json.dumps(ours)
