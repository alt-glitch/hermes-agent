"""hermes-tern on plugin API 1, installed into a fresh home through the real `hermes plugins install`.

What it contributes is exercised end to end: its tools through `hermes -z` against the scripted model (links
saved under the conversation, an untrusted host refused, an enterprise host allowed by the setting), its
prompt section in the system prompt sent, its RPC methods and events through the real RPC server
(`plugin.call`, `plugin.event`: viewers, links, a chart spec from the side-task model), its session
environment, and `hermes tern` itself with a stand-in frontend (the real one is the plugin repository's).
"""

import json
import os
import shutil
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from tests.e2e import fake_provider
from tests.e2e.test_rpc_conversation import Peer

HERMES = Path(sys.executable).with_name("hermes")
TERN = Path(__file__).resolve().parents[2] / "plugins" / "hermes-tern"
STUB_FRONTEND = """\
import("node:fs").then(fs => {
  fs.writeFileSync(process.env.STUB_OUT, process.env.HERMES_TERN_LAUNCH);
  process.exit(75);
});
"""


def env_for(home: Path, **extra: str) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith(("HERMES_", "TERN_"))}
    return env | {"HERMES_HOME": str(home), "TZ": "UTC", "NO_COLOR": "1", **extra}


def hermes(home: Path, *args: str, cwd: Path, **extra: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run([str(HERMES), *args], cwd=cwd, env=env_for(home, **extra), stdin=subprocess.DEVNULL,
                          capture_output=True, text=True, timeout=120, check=False)


@pytest.fixture
def world(tmp_path: Path) -> Iterator[tuple[Path, Path, Any]]:
    home, work = tmp_path / "home", tmp_path / "work"
    home.mkdir()
    work.mkdir()
    plugin = tmp_path / "hermes-tern"
    shutil.copytree(TERN, plugin, ignore=shutil.ignore_patterns("__pycache__"))
    (plugin / "frontend" / "dist").mkdir(parents=True, exist_ok=True)
    (plugin / "frontend" / "dist" / "entry.js").write_text(STUB_FRONTEND)
    installed = hermes(home, "plugins", "install", str(plugin), "--enable", cwd=work)
    assert installed.returncode == 0, installed.stdout + installed.stderr
    assert "hermes tern is installed" in installed.stdout  # after-install.md is shown
    servers = []

    def model(steps: list[dict[str, Any]], aux_text: str = "Fake title") -> Path:
        log = tmp_path / f"requests-{len(servers)}.jsonl"
        server = fake_provider.serve(steps, log, aux_text=aux_text)
        servers.append(server)
        config = (home / "config.yaml").read_text().split("model:")[0]
        (home / "config.yaml").write_text(config + "model:\n  provider: custom\n  default: fake-model\n"
                                          f"  base_url: http://127.0.0.1:{server.server_address[1]}/v1\n")
        (home / ".env").write_text("OPENAI_API_KEY=sk-fake-key-for-tests\n")
        return log

    yield home, work, model
    for server in servers:
        server.shutdown()
        server.server_close()


def bodies(log: Path) -> list[dict[str, Any]]:
    return [json.loads(line)["body"] for line in log.read_text().splitlines() if line]


def test_validate_and_doctor_pass(world: tuple[Path, Path, Any]) -> None:
    home, work, _ = world
    assert hermes(home, "plugins", "validate", str(TERN), cwd=work).stdout.endswith("Validation passed.\n")
    doctor = hermes(home, "plugins", "doctor", "hermes-tern", "--ci", cwd=work)
    assert doctor.returncode == 0 and "OK:" in doctor.stdout, doctor.stdout


def test_pull_request_tools_through_the_model(world: tuple[Path, Path, Any]) -> None:
    home, work, model = world
    log = model([{"tool_calls": [
        {"name": "link_pull_request", "arguments": {"url": "https://github.com/acme/app/pull/7"}},
        {"name": "link_pull_request", "arguments": {"url": "https://git.evil.example/acme/app/pull/8"}},
        {"name": "link_pull_request", "arguments": {"url": "https://ghe.acme.test/acme/app/pull/9"}}]},
        {"tool_calls": [{"name": "list_pull_requests", "arguments": {}}]}, {"text": "Linked."}])
    config = home / "config.yaml"
    hosts = "plugins:\n  entries:\n    hermes-tern:\n      settings:\n        enterprise_hosts: [ghe.acme.test]\n"
    config.write_text(config.read_text().replace("plugins:\n", hosts, 1))
    done = hermes(home, "-z", "Link the PRs.", cwd=work)
    assert done.returncode == 0, done.stderr
    sent = bodies(log)
    assert "<pull_request_linking>" in sent[0]["messages"][0]["content"]
    assert "<tern_rendering>" not in sent[0]["messages"][0]["content"]  # not a session Tern created or shows
    results = [json.loads(m["content"]) for m in sent[1]["messages"] if m["role"] == "tool"]
    assert results[0]["number"] == 7 and results[0]["already_linked"] is False
    assert "not a GitHub host tern trusts" in results[1]["error"]
    assert results[2]["host"] == "ghe.acme.test"
    listed = json.loads([m for m in sent[2]["messages"] if m["role"] == "tool"][-1]["content"])
    assert [link["number"] for link in listed["linked"]] == [7, 9]
    stored = json.loads((home / "plugin-data" / "hermes-tern" / "pull-requests.json").read_text())
    assert len(next(iter(stored["conversations"].values()))) == 2


def test_rpc_methods_and_events_through_the_server(world: tuple[Path, Path, Any]) -> None:
    home, work, model = world
    model([], aux_text=json.dumps({"kind": "line", "series": []}))
    proc = subprocess.Popen([sys.executable, "-m", "hermes.rpc", "--stdio"], stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env_for(home), cwd=work)
    assert proc.stdin is not None and proc.stdout is not None
    stdin, stdout = proc.stdin, proc.stdout

    def send(text: str) -> None:
        stdin.write(text.encode() + b"\n")
        stdin.flush()

    peer = Peer(send, lambda timeout: stdout.readline().decode())
    try:
        peer.call("hello", {"protocol": 1, "client": "hermes-tern"})
        peer.call("session.follow", {"session": "chat-1"})

        def plugin(method: str, params: dict[str, Any]) -> Any:
            return peer.call("plugin.call", {"plugin": "hermes-tern", "method": method, "params": params,
                                             "session": "chat-1"})["result"]

        assert plugin("viewer.set", {"pid": os.getpid(), "tern": {"TERN_PANE": "42", "EVIL": "x"}}) == \
            {"ids": ["chat-1"]}
        assert plugin("viewer.shown", {"ids": ["chat-1"]}) == {"shown": True}
        assert plugin("pull_requests.linked", {}) == {"linked": [], "guides": {}}
        assert plugin("charts.author", {"job": "j1", "system": "Write a spec.", "user": "make test"}) == {"job": "j1"}
        event = peer.until("plugin.event", timeout=60, since=0)["event"]
        assert (event["plugin"], event["event"]) == ("hermes-tern", "charts.authored")
        assert event["payload"]["job"] == "j1" and event["payload"]["answer"] == {"kind": "line", "series": []}
        refused = peer.request("plugin.call", {"plugin": "hermes-tern", "method": "viewer.set", "params": {},
                                               "session": "chat-1"})
        peer.pump(lambda: refused in peer.replies)
        assert peer.replies[refused]["error"]["data"]["kind"] == "invalid_params"
        missing = peer.request("plugin.call", {"plugin": "hermes-tern", "method": "nope", "params": {}})
        peer.pump(lambda: missing in peer.replies)
        assert peer.replies[missing]["error"]["data"]["kind"] == "not_found"
    finally:
        stdin.close()
        proc.wait(timeout=10)


def test_session_environment_follows_the_pane(world: tuple[Path, Path, Any]) -> None:
    from hermes.core.home import Home
    from hermes.plugins import Plugins
    from hermes.plugins.bindings.env import session_env
    from hermes.plugins.bindings.rpc import call_rpc

    home, _work, _ = world
    plugins = Plugins.open(Home.at(home), {})
    try:
        assert session_env(plugins, "chat-9") == {}
        call_rpc(plugins, "hermes-tern", "viewer.set", {"pid": os.getpid(), "tern": {"TERN_PANE": "7"}},
                 session_id="chat-9")
        env = session_env(plugins, "chat-9")
        assert env["TERN_PANE"] == "7" and env["TERN_WINDOW_KEY"] is None
    finally:
        plugins.close()


def test_hermes_tern_launches_the_frontend_and_explains_a_non_tern_terminal(world: tuple[Path, Path, Any],
                                                                            tmp_path: Path) -> None:
    home, work, _ = world
    out = tmp_path / "spec.json"
    done = hermes(home, "tern", "-q", "hello", "--yolo", "--max-turns", "3", cwd=work, STUB_OUT=str(out))
    assert done.returncode == 1
    assert "did not answer the Tern Surface Protocol" in done.stderr
    spec = json.loads(out.read_text())
    assert spec["query"] == "hello" and spec["create"]["yolo"] is True
    assert spec["create"]["max_turns"] == 3 and spec["create"]["source"] == "tui"
    assert Path(spec["hermes"][0]).name in ("hermes", "python", Path(sys.executable).name)
    help_text = hermes(home, "tern", "--help", cwd=work).stdout
    assert "usage: hermes tern" in help_text and "--continue" in help_text


@pytest.mark.parametrize(("args", "model"), [
    (["-m", "before", "tern"], "before"),
    (["-m", "tern", "tern"], "tern"),
    (["--model=first", "tern", "-m", "last"], "last"),
])
def test_tern_launch_accepts_model_flags_before_or_after_the_command(
    world: tuple[Path, Path, Any], tmp_path: Path, args: list[str], model: str,
) -> None:
    home, work, _ = world
    out = tmp_path / "launch.json"
    done = hermes(home, *args, "--provider", "custom", cwd=work, STUB_OUT=str(out))
    assert "did not answer the Tern Surface Protocol" in done.stderr
    assert json.loads(out.read_text())["create"]["model"] == {"provider": "custom", "model": model}
