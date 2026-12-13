"""The egress firewall on the docker backend: a real daemon and container (`debian:trixie-slim`), the proxy a
stand-in iron-proxy started by `hermes egress setup` / `start`. The container gets proxy tokens instead of the
real key, the proxy and CA variables, the CA file, and can reach the proxy's tunnel listener; a missing proxy or a
setting that would bypass it refuses the sandbox under `enforce_on_docker`, and runs it direct when that is off.
No secret value is ever in a `docker` argv (`main` d10ef89ee5: /proc/<pid>/cmdline is world-readable), and a
container made under other egress settings is never reused (`main`'s reuse fingerprint label).
Skipped where docker or its daemon is absent."""

import json
import os
import re
import shutil
import socket
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

from hermes.core.config.store import ConfigStore
from hermes.core.home import Home
from hermes.tools.exec.terminal import terminal
from hermes.tools.registry.types import ConversationState, ToolContext

IMAGE = "debian:trixie-slim"
FAKES = Path(__file__).parents[1] / "differential" / "data" / "egress"
REAL_KEY = "sk-real-openai-key-never-in-a-sandbox"
FORWARDED = "forwarded-tool-secret-value"


def _daemon() -> bool:
    docker = shutil.which("docker")
    if docker is None:
        return False
    try:
        return subprocess.run([docker, "version"], capture_output=True, timeout=20, check=False).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


pytestmark = [pytest.mark.platforms("linux"),
              pytest.mark.skipif(not _daemon(), reason="docker or its daemon is not available")]


def _port() -> int:
    hosts = ["127.0.0.1"]
    bridge = subprocess.run(["ip", "-4", "-o", "addr", "show", "docker0"], capture_output=True, text=True, check=False)
    if match := re.search(r"inet (\d+\.\d+\.\d+\.\d+)/", bridge.stdout):
        hosts.append(match[1])
    port = 31000 + os.getpid() % 2000 * 10
    while True:
        port += 10
        try:
            for host in hosts:
                for offset in range(3):
                    with socket.socket() as s:
                        s.bind((host, port + offset))
        except OSError:
            continue
        return port


class Profile:
    def __init__(self, tmp: Path) -> None:
        self.tmp, self.home, self.port = tmp, tmp / "home", _port()
        self.home.mkdir()
        (tmp / "work").mkdir()
        (tmp / "bin").mkdir()
        shutil.copy2(FAKES / "iron-proxy", tmp / "bin" / "iron-proxy")
        self.environ = {"PATH": f"{tmp / 'bin'}:{os.environ['PATH']}", "HOME": str(tmp), "TMPDIR": str(tmp)}

    def hermes(self, *args: str) -> str:
        done = subprocess.run([str(Path(sys.executable).with_name("hermes")), *args], capture_output=True, text=True,
                              timeout=120, check=False,
                              env={**self.environ, "HERMES_HOME": str(self.home), "OPENAI_API_KEY": REAL_KEY,
                                   "NO_COLOR": "1", "HERMES_DISABLE_LAZY_INSTALLS": "1"})
        assert done.returncode == 0, done.stdout + done.stderr
        return done.stdout

    def configure(self, terminal_yaml: str = "") -> None:
        """The terminal settings, keeping the `proxy` section setup wrote."""
        store = ConfigStore(self.home)
        store.update(lambda doc: doc.set(("terminal",), {"backend": "docker", "docker_image": IMAGE,
                                                         "container_persistent": False}))
        if terminal_yaml:
            for key, value in json.loads(terminal_yaml).items():
                store.update(lambda doc, key=key, value=value: doc.set(tuple(key.split(".")), value))

    def spy_on_docker(self) -> Path:
        """A `docker` first on PATH that appends each argv it is run with to a log, then runs the real one."""
        log, real = self.tmp / "docker-argv.log", shutil.which("docker")
        spy = self.tmp / "bin" / "docker"
        spy.write_text(f"#!/bin/sh\nprintf '%s\\0' \"$@\" >> '{log}'\nprintf '\\n' >> '{log}'\n"
                       f"exec '{real}' \"$@\"\n")
        spy.chmod(0o755)
        return log

    def token(self) -> str:
        return json.loads((self.home / "proxy" / "mappings.json").read_text())["tokens"][0]["proxy_token"]

    def context(self, session: str) -> ToolContext:
        environ = {**self.environ, "OPENAI_API_KEY": REAL_KEY, "MY_TOOL_SECRET": FORWARDED}
        return ToolContext(home=Home.at(self.home), cwd=(self.tmp / "work").resolve(), environ=environ,
                           config=ConfigStore(self.home).load(lookup=environ.get), session_id=session,
                           platform="cli", state=ConversationState())


@pytest.fixture(scope="module", autouse=True)
def image() -> None:
    if subprocess.run(["docker", "image", "inspect", IMAGE], capture_output=True, check=False).returncode != 0:
        subprocess.run(["docker", "pull", IMAGE], capture_output=True, check=True, timeout=600)


@pytest.fixture
def profile(tmp_path: Path) -> Iterator[Profile]:
    made = Profile(tmp_path)
    made.hermes("egress", "setup", "--tunnel-port", str(made.port))
    made.hermes("egress", "start")
    yield made
    made.hermes("egress", "stop")


def run(ctx: ToolContext, command: str) -> dict:
    try:
        return json.loads(terminal({"command": command}, ctx))
    finally:
        ctx.state.close()


def test_the_sandbox_holds_a_token_reaches_the_proxy_and_trusts_its_ca(profile: Profile) -> None:
    profile.configure()
    token = profile.token()
    out = run(profile.context("conv-a"), 'printf "%s|%s|%s|%s|" "$OPENAI_API_KEY" "$HTTPS_PROXY" "$NODE_OPTIONS" '
                                         '"$REQUESTS_CA_BUNDLE"; test -s /etc/ssl/certs/hermes-egress-ca.crt && '
                                         f'echo -n ca; (exec 3<>/dev/tcp/host.docker.internal/{profile.port}) && '
                                         'echo -n "|reached"')
    assert out["exit_code"] == 0, out
    assert out["output"] == (f"{token}|http://host.docker.internal:{profile.port}|--use-openssl-ca|"
                             "/etc/ssl/certs/hermes-egress-ca.crt|ca|reached")
    assert REAL_KEY not in out["output"]


@pytest.mark.parametrize(("setting", "named"), [
    ('{"terminal.docker_forward_env": ["https_proxy"]}', "docker_forward_env would inject"),
    ('{"terminal.docker_env": {"HTTPS_PROXY": "http://elsewhere:1"}}', "docker_env in config.yaml overrides"),
    ('{"terminal.docker_extra_args": ["-iteOPENAI_API_KEY=x"]}', "docker_extra_args would override"),
    ('{"terminal.docker_extra_args": ["--network=host"]}', "docker_extra_args would override"),
])
def test_a_setting_that_would_bypass_the_proxy_refuses_the_sandbox(profile: Profile, setting: str,
                                                                   named: str) -> None:
    profile.configure(setting)
    out = run(profile.context("conv-b"), "echo should-not-run")
    assert "should-not-run" not in json.dumps(out)
    assert named in json.dumps(out)


def test_a_stopped_proxy_refuses_unless_enforcement_is_off(profile: Profile) -> None:
    profile.configure()
    profile.hermes("egress", "stop")
    refused = run(profile.context("conv-c"), "echo should-not-run")
    assert f"iron-proxy is enabled but not running on port {profile.port}" in json.dumps(refused)
    ConfigStore(profile.home).set(("proxy", "enforce_on_docker"), False)
    direct = run(profile.context("conv-d"), 'echo "[$HTTPS_PROXY]"')
    assert direct["output"] == "[]", direct


def test_no_secret_value_is_in_a_docker_argv(profile: Profile) -> None:
    profile.configure('{"terminal.docker_forward_env": ["MY_TOOL_SECRET"]}')
    log = profile.spy_on_docker()
    out = run(profile.context("conv-e"), 'printf "%s|%s" "$OPENAI_API_KEY" "$MY_TOOL_SECRET"')
    assert out["output"] == f"{profile.token()}|{FORWARDED}", out
    argvs = [line.split(b"\0") for line in log.read_bytes().split(b"\0\n") if line]
    assert any(argv[:1] == [b"run"] for argv in argvs) and any(argv[:1] == [b"exec"] for argv in argvs), argvs
    seen = b"\0".join(b"\0".join(argv) for argv in argvs)
    for secret in (profile.token(), FORWARDED, REAL_KEY):
        assert secret.encode() not in seen


def test_a_container_from_other_egress_settings_is_not_reused(profile: Profile) -> None:
    """The same conversation asks for a sandbox before and after the proxy is switched on: the first container
    (made direct) must not be picked up by the second, which would run with no proxy and no tokens."""
    profile.configure()
    ConfigStore(profile.home).set(("proxy", "enabled"), False)
    before = profile.context("conv-f")
    try:
        direct = json.loads(terminal({"command": 'printf "%s|%s" "$(hostname)" "$HTTPS_PROXY"'}, before))
        ConfigStore(profile.home).set(("proxy", "enabled"), True)
        proxied = run(profile.context("conv-f"), 'printf "%s|%s" "$(hostname)" "$OPENAI_API_KEY"')
    finally:
        before.state.close()
    first, no_proxy = direct["output"].split("|")
    second, key = proxied["output"].split("|")
    assert no_proxy == "" and first
    assert second != first and key == profile.token()
