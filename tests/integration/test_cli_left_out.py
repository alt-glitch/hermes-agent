"""Commands for features left out of this version (operator, 2026-12-13; SPEC-v1 section 6) as a process: each
keeps `main`'s command row and flags, prints one plain sentence saying the feature is not available and what
happens instead, exits cleanly, and leaves the feature's settings and files exactly as they were."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

NEW = Path(sys.executable).parent / "hermes"


def run(root: Path, *argv: str) -> subprocess.CompletedProcess[str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("HERMES_")}
    env.update(HERMES_HOME=str(root / "h"), HOME=str(root / "u"), NO_COLOR="1")
    return subprocess.run([str(NEW), *argv], env=env, capture_output=True, text=True, stdin=subprocess.DEVNULL,
                          timeout=60, check=False)


def files(root: Path) -> dict[str, bytes]:
    return {str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


@pytest.mark.parametrize("flags", [(), ("--dry-run",), ("--json",), ("--dry-run", "--json")])
def test_codex_runtime_migrate_says_the_runtime_is_left_out(tmp_path: Path, flags: tuple[str, ...]) -> None:
    """Configured as `main` would run it: the codex runtime selected, an MCP server to project, and a codex config
    with the user's own text and an old managed block."""
    (tmp_path / "h").mkdir()
    (tmp_path / "u" / ".codex").mkdir(parents=True)
    (tmp_path / "h" / "config.yaml").write_text(
        "_config_version: 57\nmodel:\n  provider: openai-codex\n  default: gpt-5.5\n"
        "  openai_runtime: codex_app_server\n"
        "mcp_servers:\n  files:\n    command: npx\n    args: [-y, '@modelcontextprotocol/server-filesystem', /tmp]\n")
    (tmp_path / "u" / ".codex" / "config.toml").write_text(
        'model = "gpt-5.5"\n\n# BEGIN hermes-managed\n[mcp_servers.old]\ncommand = "x"\n# END hermes-managed\n')
    before = files(tmp_path)
    done = run(tmp_path, "codex-runtime", "migrate", *flags)
    assert (done.returncode, done.stderr) == (0, "")
    assert done.stdout == ("The codex app-server runtime is not available in this version of Hermes, so there is "
                           "nothing to migrate: ~/.codex/config.toml was not changed. Turns use Hermes' own "
                           "runtime.\n")
    assert files(tmp_path) == before


@pytest.mark.parametrize("flags", [(), ("--port", "0"), ("--status",), ("--stop",),
                                   ("--host", "0.0.0.0", "--insecure")])
def test_serve_points_at_the_gateway(tmp_path: Path, flags: tuple[str, ...]) -> None:
    """`hermes serve` (main's headless web server): one sentence naming the gateway as the desktop's backend,
    exit 1, nothing started, stopped or written; the dashboard's settings stay as they were."""
    (tmp_path / "h").mkdir()
    (tmp_path / "h" / "config.yaml").write_text(
        "dashboard:\n  port: 9119\n  sessions: gateway\nwebapp:\n  enabled: true\n")
    before = files(tmp_path)
    done = run(tmp_path, "serve", *flags)
    assert (done.returncode, done.stderr) == (1, "")
    assert done.stdout == ("`hermes serve` is not part of this build of Hermes: the gateway is the backend for Hermes "
                           "Desktop and remote clients (`hermes gateway run`, or let Hermes Desktop start it), and the "
                           "web dashboard is not part of this build. Nothing was started or stopped.\n")
    assert files(tmp_path) == before


@pytest.mark.parametrize("argv", [("webapp",), ("webapp", "--status"), ("webapp", "--no-open", "--port", "9200"),
                                  ("webapp", "register", "--lan"), ("webapp", "password", "--username", "me")])
def test_webapp_says_it_is_left_out(tmp_path: Path, argv: tuple[str, ...]) -> None:
    """`hermes webapp` and its `register`/`password` (main's browser-hosted desktop behind the dashboard's
    sign-in): one sentence, exit 1, config.yaml's webapp settings and the home left as they were."""
    (tmp_path / "h").mkdir()
    (tmp_path / "h" / "config.yaml").write_text("webapp:\n  enabled: true\n  host: 127.0.0.1\n  port: 9120\n")
    before = files(tmp_path)
    done = run(tmp_path, *argv)
    assert (done.returncode, done.stderr) == (1, "")
    assert done.stdout == ("The Webapp (Hermes Desktop in a browser) is not part of this build of Hermes: use Hermes "
                           "Desktop or `hermes --tui`. Nothing was changed; the webapp settings in config.yaml are "
                           "kept.\n")
    assert files(tmp_path) == before


@pytest.mark.parametrize("flags", [("--probe",), ("--serve",), ("--serve", "--json")])
def test_gateway_tickets_says_it_is_left_out(tmp_path: Path, flags: tuple[str, ...]) -> None:
    """`hermes gateway tickets` (main's ticket channel for its desktop's HTTP calls over SSH): one sentence on
    stderr naming `gateway attach`, nothing on stdout for a client reading JSON lines, exit 1, no gateway
    started and nothing written; a bare call is still argparse's usage error (exit 2)."""
    (tmp_path / "h").mkdir()
    before = files(tmp_path)
    done = run(tmp_path, "gateway", "tickets", *flags)
    assert (done.returncode, done.stdout) == (1, "")
    assert done.stderr == ("`hermes gateway tickets` is not part of this build of Hermes: Hermes Desktop takes its "
                           "single-use ticket from `hermes gateway attach`, on this machine and over SSH. No gateway "
                           "was started and no ticket was minted.\n")
    assert files(tmp_path) == before
    assert run(tmp_path, "gateway", "tickets").returncode == 2
