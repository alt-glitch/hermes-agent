"""The backends that cannot run on this host, judged by what can be observed here: the settings each
reads (and which source wins), whether the terminal is offered, the refusal the model sees, and,
through local stand-ins, the requests and command lines they send. Managed Modal talks to a local
HTTP stand-in of the tool gateway that runs each command with bash; the `apptainer` on PATH is a
stand-in script that records its arguments and runs `exec`'s command with bash."""

import json
import os
import subprocess
import sys
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

from hermes.core.config.store import ConfigStore
from hermes.core.home import Home
from hermes.tools.exec import isolated, policy, unavailable
from hermes.tools.exec.terminal import terminal
from hermes.tools.registry.types import ConversationState, NoProvisioner, SurfaceContext, ToolContext
from hermes.tools.specs.terminal import terminal_available

pytestmark = pytest.mark.platforms("linux")


def _config(tmp: Path, yaml: str, environ: dict[str, str]) -> tuple[Home, Any]:
    home_dir = tmp / "home"
    home_dir.mkdir(exist_ok=True)
    (home_dir / "config.yaml").write_text(yaml, encoding="utf-8")
    home = Home.at(home_dir)
    return home, ConfigStore(Path(os.fspath(home))).load(lookup=environ.get)


def _surface(tmp: Path, yaml: str, environ: dict[str, str]) -> SurfaceContext:
    _, config = _config(tmp, yaml, environ)
    return SurfaceContext("cli", "m", "custom", True, config, environ)


def _tool(tmp: Path, yaml: str, environ: dict[str, str]) -> ToolContext:
    home, config = _config(tmp, yaml, environ)
    return ToolContext(home=home, cwd=tmp, environ=environ, config=config, session_id="b", platform="cli",
                       state=ConversationState())


BASE = {"PATH": os.environ["PATH"], "HOME": "/nonexistent"}


def test_a_written_key_beats_the_variable_which_beats_the_default(tmp_path: Path) -> None:
    _, config = _config(tmp_path, "terminal:\n  timeout: 42\n", BASE)
    env = {**BASE, "TERMINAL_TIMEOUT": "99", "TERMINAL_DOCKER_NETWORK": "false", "TERMINAL_ENV": "Docker",
           "TERMINAL_DOCKER_VOLUMES": '["/srv:/data"]', "TERMINAL_MAX_FOREGROUND_TIMEOUT": "120"}
    chosen = policy(config, env)
    assert (chosen.timeout, chosen.docker_network, chosen.backend, chosen.docker_volumes) == (
        42, False, "docker", ("/srv:/data",))
    assert chosen.max_foreground_timeout == 120 and chosen.container_memory == 5120
    assert not isolated(config, env)                       # a host path is mounted
    assert isolated(config, {**env, "TERMINAL_DOCKER_VOLUMES": '["named:/data"]'})


def test_a_bad_variable_is_reported_in_mains_words(tmp_path: Path) -> None:
    ctx = _tool(tmp_path, "", {**BASE, "TERMINAL_TIMEOUT": "soon"})
    answer = json.loads(terminal({"command": "true"}, ctx))
    assert answer["error"] == ("Failed to execute command: Invalid value for TERMINAL_TIMEOUT: 'soon' (expected "
                               "integer). Check ~/.hermes/.env or environment variables.")


def test_the_foreground_cap_follows_the_variable(tmp_path: Path) -> None:
    ctx = _tool(tmp_path, "", {**BASE, "TERMINAL_MAX_FOREGROUND_TIMEOUT": "5"})
    answer = json.loads(terminal({"command": "true", "timeout": 6}, ctx))
    assert "exceeds the 5s cap" in answer["promoted_from_foreground"]
    ctx.state.close()


@pytest.mark.parametrize(("env", "offered", "reason"), [
    ({"TERMINAL_ENV": "modal"}, False, "Modal backend selected but no direct Modal credentials/config was found."),
    ({"TERMINAL_ENV": "modal", "TERMINAL_MODAL_MODE": "direct"}, False, "with TERMINAL_MODAL_MODE=direct, but no"),
    ({"TERMINAL_ENV": "modal", "MODAL_TOKEN_ID": "i", "MODAL_TOKEN_SECRET": "s"}, True, None),
    ({"TERMINAL_ENV": "modal", "TOOL_GATEWAY_USER_TOKEN": "t"}, True, None),
    ({"TERMINAL_ENV": "daytona"}, False, "the 'daytona' backend is missing its API key or SDK"),
    ({"TERMINAL_ENV": "daytona", "DAYTONA_API_KEY": "k"}, True, None),
    ({"TERMINAL_ENV": "vercel_sandbox"}, False, "no supported auth configuration was found"),
    ({"TERMINAL_ENV": "vercel_sandbox", "VERCEL_TOKEN": "t"}, False, "must all be set together"),
    ({"TERMINAL_ENV": "vercel_sandbox", "VERCEL_TOKEN": "t", "VERCEL_PROJECT_ID": "p", "VERCEL_TEAM_ID": "x"},
     True, None),
    ({"TERMINAL_ENV": "vercel_sandbox", "VERCEL_OIDC_TOKEN": "o", "TERMINAL_VERCEL_RUNTIME": "node18"}, False,
     "Vercel Sandbox runtime 'node18' is not supported."),
    ({"TERMINAL_ENV": "ssh"}, False, "the SSH host and user are not configured"),
    ({"TERMINAL_ENV": "nosuch"}, False, "Unknown TERMINAL_ENV 'nosuch'."),
])
def test_the_terminal_is_offered_only_where_the_backend_can_run(tmp_path: Path, env: dict[str, str], offered: bool,
                                                                 reason: str | None) -> None:
    environ = {**BASE, **env}
    ctx = _surface(tmp_path, "", environ)
    assert terminal_available(ctx) is offered
    why = unavailable(policy(ctx.config, environ), environ, NoProvisioner(), lambda name: None)
    assert (why is None) if reason is None else (why is not None and reason in why)


def test_a_missing_sdk_disables_the_terminal_in_mains_words(tmp_path: Path,
                                                            monkeypatch: pytest.MonkeyPatch) -> None:
    # The SDK is an opt-in extra a development environment may hold (`uv sync --all-extras`): make this
    # interpreter unable to import it, as on an install that never asked for it. The session's provisioner
    # (`NoProvisioner`) cannot install it either.
    shadow = tmp_path / "no-sdk" / "modal"
    shadow.mkdir(parents=True)
    (shadow / "__init__.py").write_text("raise ImportError(\"No module named 'modal'\")\n")
    monkeypatch.syspath_prepend(str(shadow.parent))
    for name in [m for m in sys.modules if m == "modal" or m.startswith("modal.")]:
        monkeypatch.delitem(sys.modules, name)
    ctx = _tool(tmp_path, "", {**BASE, "TERMINAL_ENV": "modal", "MODAL_TOKEN_ID": "i", "MODAL_TOKEN_SECRET": "s"})
    answer = json.loads(terminal({"command": "true"}, ctx))
    assert answer["status"] == "disabled"
    assert answer["error"].startswith("Terminal tool disabled: environment creation failed (modal is not installed")


@pytest.fixture
def gateway() -> Iterator[tuple[str, list[dict[str, Any]]]]:
    """A stand-in for the managed tool gateway: it records requests and runs each exec with bash."""
    seen: list[dict[str, Any]] = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_: object) -> None:
            pass

        def _reply(self, body: dict[str, Any]) -> None:
            data = json.dumps(body).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_POST(self) -> None:
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"] or 0)) or b"{}")
            seen.append({"path": self.path, "auth": self.headers["Authorization"], "body": body})
            if self.path == "/v1/sandboxes":
                return self._reply({"id": "sb-1"})
            if self.path.endswith("/execs"):
                done = subprocess.run(["bash", "-c", body["command"]], capture_output=True, text=True, timeout=60,
                                      check=False)
                return self._reply({"execId": body["execId"], "status": "completed", "output": done.stdout,
                                    "returncode": done.returncode})
            return self._reply({})

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}", seen
    server.shutdown()


def test_managed_modal_keeps_the_directory_and_exports(tmp_path: Path, gateway: tuple[str, list]) -> None:
    url, seen = gateway
    ctx = _tool(tmp_path, "terminal:\n  backend: modal\n  modal_mode: managed\n  cwd: /tmp\n",
                {**BASE, "MODAL_GATEWAY_URL": url, "TOOL_GATEWAY_USER_TOKEN": "tok"})
    assert json.loads(terminal({"command": f"cd {tmp_path} && export M=1"}, ctx))["cwd"] == str(tmp_path)
    assert json.loads(terminal({"command": 'echo "$M $PWD"'}, ctx))["output"] == f"1 {tmp_path}"
    ctx.state.close()
    create = seen[0]
    assert (create["path"], create["auth"], create["body"]["logicalKey"]) == ("/v1/sandboxes", "Bearer tok", "default")
    assert (create["body"]["image"], create["body"]["memoryMiB"]) == ("nousresearch/hermes-sandbox:desktop", 5120)
    assert seen[-1] == {"path": "/v1/sandboxes/sb-1/terminate", "auth": "Bearer tok",
                        "body": {"snapshotBeforeTerminate": True}}


def test_singularity_command_lines(tmp_path: Path) -> None:
    bindir, log = tmp_path / "bin", tmp_path / "argv.log"
    bindir.mkdir()
    (bindir / "apptainer").write_text(
        f'#!/bin/bash\nprintf "%s\\n" "$*" >> {log}\n'
        'if [ "$1" = exec ]; then shift 2; exec "$@"; fi\n')
    (bindir / "apptainer").chmod(0o755)
    environ = {**BASE, "PATH": f"{bindir}:{os.environ['PATH']}"}
    ctx = _tool(tmp_path, "terminal:\n  backend: singularity\n  singularity_image: docker://debian:trixie-slim\n"
                          "  cwd: /tmp\n",
                environ)
    assert terminal_available(_surface(tmp_path, "terminal:\n  backend: singularity\n", environ))
    assert json.loads(terminal({"command": "cd /tmp && echo in-box"}, ctx))["output"] == "in-box"
    ctx.state.close()
    calls = log.read_text().splitlines()
    assert calls[0].startswith("instance start --containall --no-home --writable-tmpfs --memory 5120M --cpus 1.0 "
                               "docker://debian:trixie-slim hermes_")
    assert calls[1].startswith("exec instance://hermes_") and calls[-1].startswith("instance stop hermes_")
    assert isolated(ctx.config, environ)
