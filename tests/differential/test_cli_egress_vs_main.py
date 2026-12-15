"""`hermes egress`, `hermes egress setup`, `hermes egress start`, `hermes egress stop`, `hermes egress restart`,
`hermes egress reload`, `hermes egress status`, `hermes egress disable` and `hermes egress config` run by both
executables on generated homes, with a stand-in iron-proxy (and Bitwarden `bws`) first on PATH.

The stand-in binds the listeners proxy.yaml names, answers the management API's reload for the minted key and
records the variables it was started with, so the comparison covers the files setup writes, the daemon's
lifecycle (pidfile, nonce, listening probe, reload, restart) and what reaches the daemon's environment. Each side
gets its own ports; random tokens, pids, ports and timestamps are normalized before comparing.
"""

import contextlib
import difflib
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest
from main_tree import environment, hermes, requires_main

from hermes.core.config.yaml import parse

pytestmark = requires_main

FAKES = Path(__file__).parent / "data" / "egress"
PROJECT = "0b9e1c2a-1f0d-4e55-9a5b-7d6c5e4f3a21"
_TOKEN = re.compile(r"-[0-9a-f]{32}")
_MASKED_TAIL = re.compile(r"\.\.\.[0-9a-f]{4}")


_MAIN_SECTION = "import sys\nfrom hermes_cli.status_report import egress_status_lines\n" \
                "sys.stdout.write('\\n'.join(egress_status_lines()[1:]))"
_OUR_SECTION = "import os, sys\nfrom pathlib import Path\nfrom hermes.tools.exec.egress import report\n" \
               "sys.stdout.write('\\n'.join(report.status_section(Path(os.environ['HERMES_HOME']), " \
               "dict(os.environ), {})[1:]))"


def _free_ports() -> Iterator[int]:
    """Ports P where P, P+1 and P+2 are free on loopback and on the docker bridge (when there is one)."""
    hosts = ["127.0.0.1"]
    bridge = subprocess.run(["ip", "-4", "-o", "addr", "show", "docker0"], capture_output=True, text=True, check=False)
    if match := re.search(r"inet (\d+\.\d+\.\d+\.\d+)/", bridge.stdout):
        hosts.append(match[1])
    port = 21000 + os.getpid() % 2000 * 10
    while True:
        port += 10
        try:
            for host in hosts:
                for offset in range(3):
                    with socket.socket() as s:
                        s.bind((host, port + offset))
        except OSError:
            continue
        yield port


class Side:
    def __init__(self, root: Path, name: str, port: int, env: dict[str, str]) -> None:
        self.root, self.name, self.port, self.env = root, name, port, env
        self.home = root / "home"
        self.home.mkdir(parents=True)
        (root / "user").mkdir()
        self.bin = root / "bin"
        self.bin.mkdir()
        for fake in ("iron-proxy", "bws"):
            shutil.copy2(FAKES / fake, self.bin / fake)

    def environ(self) -> dict[str, str]:
        # COLUMNS: Rich wraps at 80 columns, so a pid one digit longer would move a line break.
        base = {"HOME": str(self.root / "user"), "NO_COLOR": "1", "TZ": "UTC", "HERMES_DISABLE_LAZY_INSTALLS": "1",
                "COLUMNS": "200",
                "UNRELATED_SECRET": "must-not-reach-the-daemon", **self.env}
        if self.name == "main":
            env = {**environment(), **base, "HERMES_HOME": str(self.home)}
            env["PATH"] = f"{self.bin}:{env['PATH']}"
            return env
        return {**base, "HERMES_HOME": str(self.home), "PATH": f"{self.bin}:/usr/bin:/bin"}

    def section(self) -> str:
        """The egress section `/status` appends (REPL, TUI, desktop, gateway), without its leading blank line."""
        code = (_MAIN_SECTION if self.name == "main" else _OUR_SECTION)
        python = hermes().with_name("python") if self.name == "main" else Path(sys.executable)
        done = subprocess.run([str(python), "-c", code], env=self.environ(), cwd=self.root, timeout=120,
                              capture_output=True, text=True, check=True)
        return self.normal(done.stdout)

    def run(self, *args: str, stdin: str = "") -> tuple[int, str]:
        env = self.environ()
        exe = [str(hermes())] if self.name == "main" else [str(Path(sys.executable).with_name("hermes"))]
        argv = [*exe, *args]
        if args[:2] == ("egress", "setup") and not any(a.startswith("--tunnel-port") for a in args):
            argv += ["--tunnel-port", str(self.port)]
        proc = subprocess.run(argv, env=env, cwd=self.root, timeout=120, input=stdin, text=True,
                              capture_output=True)
        # `main` injects Bitwarden secrets into every process at boot (`hermes secrets bitwarden`, a separate
        # feature) and warns on stderr when that is half set up; those lines are not egress output.
        stderr = "".join(line for line in proc.stderr.splitlines(keepends=True)
                         if not line.startswith("  Bitwarden Secrets Manager:"))
        return proc.returncode, self.normal(proc.stdout + stderr)

    def normal(self, text: str) -> str:
        text = text.replace(str(self.root), "$ROOT")
        for offset, name in ((0, "PORT"), (1, "PORT1"), (2, "PORT2")):
            text = text.replace(str(self.port + offset), name)
        text = _TOKEN.sub("-TOKEN", _MASKED_TAIL.sub("...TAIL", text))
        text = re.sub(r"pid[= ]\d+", "pid=N", text)
        text = re.sub(r"(-TOKEN|-[0-9a-f]{20,})…", "-TOKEN…", text)
        return re.sub(r"rotated-\d{8}T\d{6}", "rotated-TS", text)

    def file(self, relative: str) -> str:
        return self.normal((self.home / relative).read_text())

    def daemon_env(self) -> dict[str, object]:
        """What the daemon was started with. TMPDIR is set by `main`'s own boot in its process (the allowlist
        passes it on when present), not by anything egress does, so it is left out of the comparison."""
        seen = json.loads((self.home / "proxy" / "fake-env.json").read_text())
        return {"names": [n for n in seen["names"] if n != "TMPDIR"], "credentials": seen["credentials"]}

    def tokens(self) -> dict[str, str]:
        payload = json.loads((self.home / "proxy" / "mappings.json").read_text())
        return {t["env_name"]: t["proxy_token"] for t in payload["tokens"]}

    def stop(self) -> None:
        self.run("egress", "stop")


@pytest.fixture
def sides(tmp_path: Path) -> Iterator[tuple[Side, Side]]:
    ports = _free_ports()
    made: list[Side] = []

    def make(env: dict[str, str]) -> tuple[Side, Side]:
        main, ours = Side(tmp_path / "main", "main", next(ports), env), Side(tmp_path / "ours", "rewrite",
                                                                              next(ports), env)
        made.extend((main, ours))
        return main, ours

    yield make  # type: ignore[misc]
    for side in made:
        side.stop()


def _same(main: Side, ours: Side, *args: str, stdin: str = "") -> tuple[int, str]:
    expected = main.run(*args, stdin=stdin)
    got = ours.run(*args, stdin=stdin)
    diff = "\n".join(difflib.unified_diff(expected[1].splitlines(), got[1].splitlines(), "main", "rewrite",
                                         lineterm=""))
    assert got == expected, f"{args}: exit {expected[0]} -> {got[0]}\n{diff}"
    return expected


def _effective_proxy(side: Side) -> dict[str, object]:
    tree = parse((side.home / "config.yaml").read_text()) if (side.home / "config.yaml").exists() else {}
    proxy = tree.get("proxy") or {}
    return {"enabled": proxy.get("enabled", False), "tunnel_port": proxy.get("tunnel_port", 9090) == side.port,
            "credential_source": proxy.get("credential_source", "env"),
            "auto_install": proxy.get("auto_install", True), "enforce_on_docker": proxy.get("enforce_on_docker", True)}


def test_lifecycle(sides) -> None:
    main, ours = sides({"OPENAI_API_KEY": "sk-host", "GOOGLE_API_KEY": "g-host", "AWS_ACCESS_KEY_ID": "AKIA"})
    for side in (main, ours):
        (side.home / ".env").write_text("GROQ_API_KEY=gsk-dotenv\n")
    for args in (["egress"], ["egress", "status"], ["egress", "config"], ["egress", "reload"],
                 ["egress", "start"]):
        _same(main, ours, *args)
    assert _same(main, ours, "egress", "setup")[0] == 0
    for relative in ("proxy/proxy.yaml",):
        assert ours.file(relative) == main.file(relative)
    assert json.loads(ours.file("proxy/mappings.json")) == json.loads(main.file("proxy/mappings.json"))
    assert _effective_proxy(ours) == _effective_proxy(main)
    modes = [{p.name: p.stat().st_mode & 0o777 for p in (s.home / "proxy").iterdir()} for s in (main, ours)]
    assert modes[1] == modes[0]
    first = ours.tokens()

    _same(main, ours, "egress", "status")
    assert _same(main, ours, "egress", "start")[0] == 0
    _same(main, ours, "egress", "status")
    _same(main, ours, "egress", "reload")
    _same(main, ours, "egress", "config")
    envs = [s.daemon_env() for s in (main, ours)]
    assert envs[1] == envs[0]
    assert "UNRELATED_SECRET" not in envs[1]["names"]
    assert envs[1]["credentials"] == {"OPENAI_API_KEY": "sk-host", "GEMINI_API_KEY": "g-host",
                                      "GROQ_API_KEY": "gsk-dotenv"}

    _same(main, ours, "egress", "setup")                       # running, no terminal: restarted
    assert ours.tokens() == first                              # tokens survive a re-setup
    _same(main, ours, "egress", "setup", "--rotate-tokens", "--no-restart")
    assert set(ours.tokens()) == set(first) and not set(ours.tokens().values()) & set(first.values())
    assert sorted(p.name.split(".rotated-")[0] for p in (ours.home / "proxy").glob("mappings.json.rotated-*")) \
        == ["mappings.json"]
    for args in (["egress", "start"], ["egress", "restart"], ["egress", "status", "--show-tokens"],
                 ["egress", "stop"], ["egress", "stop"], ["egress", "setup", "--restart"], ["egress", "stop"],
                 ["egress", "disable"], ["egress", "disable"], ["egress", "start"], ["egress", "config"]):
        _same(main, ours, *args)
    assert _effective_proxy(ours) == _effective_proxy(main)


@pytest.mark.parametrize("args", [["egress", "setup", "--tunnel-port", "0"],
                                  ["egress", "setup", "--tunnel-port", "65535"],
                                  ["egress", "setup", "--rotate-tokens"]])
def test_setup_edges(sides, args: list[str]) -> None:
    main, ours = sides({"MISTRAL_API_KEY": "m-1"})
    _same(main, ours, *args)
    assert _effective_proxy(ours) == _effective_proxy(main)


def test_setup_with_no_provider_keys(sides) -> None:
    main, ours = sides({})
    code, out = _same(main, ours, "egress", "setup")
    assert code == 1 and "No known provider API keys" in out


BITWARDEN = f"secrets:\n  bitwarden:\n    enabled: true\n    project_id: {PROJECT}\n"


def test_the_status_section_is_mains(sides) -> None:
    """`/status`'s egress section on each step of a lifecycle: none on a home that never set egress up, then
    the rows, masked tokens, uncovered providers and the next step, as `main`'s `egress_status_lines` gives
    them."""
    main, ours = sides({"OPENAI_API_KEY": "sk-host", "AWS_ACCESS_KEY_ID": "AKIA"})
    assert main.section() == ours.section() == ""
    for step in (["egress", "setup"], ["egress", "start"], ["egress", "stop"], ["egress", "disable"]):
        _same(main, ours, *step)
        expected = main.section()
        assert ours.section() == expected, step
        assert expected.startswith("Egress proxy status\n") and "AWS_ACCESS_KEY_ID" in expected


def test_the_status_section_of_a_proxy_enabled_but_never_set_up(sides) -> None:
    main, ours = sides({})
    for side in (main, ours):
        (side.home / "config.yaml").write_text("proxy:\n  enabled: true\n")
    expected = main.section()
    assert ours.section() == expected and "Next: run `hermes egress setup`" in expected


def _sleeper(env: dict[str, str]) -> int:
    """A `sleep` detached from this process (its parent shell exits, so init reaps it): an unrelated process
    whose pid a stale pidfile may name."""
    done = subprocess.run(["sh", "-c", "sleep 300 >/dev/null 2>&1 & echo $!"], env={"PATH": "/usr/bin:/bin", **env},
                          capture_output=True, text=True, check=True)
    return int(done.stdout.strip())


def _running(pid: int) -> bool:
    try:
        return Path(f"/proc/{pid}/stat").read_text().split(") ", 1)[1][0] not in "ZX"
    except (FileNotFoundError, IndexError):
        return False


@pytest.mark.parametrize("nonce", [False, True], ids=["unrelated", "carries-the-nonce"])
def test_a_reused_pid_is_ours_only_with_our_nonce(sides, nonce: bool) -> None:
    """`iron-proxy.pid` names a live process that is not iron-proxy (the pid was reused after a crash): status
    must say stopped and stop must leave it alone. One whose environment carries the persisted per-start nonce
    is ours whatever its name, and stop ends it."""
    main, ours = sides({"OPENAI_API_KEY": "sk-host"})
    pids = []
    for side in (main, ours):
        assert side.run("egress", "setup")[0] == 0
        env = {}
        if nonce:
            env["HERMES_IRON_PROXY_NONCE"] = "nonce-from-an-earlier-start"
            (side.home / "proxy" / "iron-proxy.nonce").write_text("nonce-from-an-earlier-start")
            (side.home / "proxy" / "iron-proxy.nonce").chmod(0o600)
        pids.append(_sleeper(env))
        (side.home / "proxy" / "iron-proxy.pid").write_text(f"{pids[-1]}\n")
    try:
        status = _same(main, ours, "egress", "status")[1]
        assert ("(stopped)" in status) is not nonce, status
        _same(main, ours, "egress", "stop")
        assert [_running(pid) for pid in pids] == [not nonce, not nonce]
    finally:
        for pid in pids:
            with contextlib.suppress(ProcessLookupError):
                os.kill(pid, signal.SIGKILL)


@pytest.mark.parametrize(("config", "env"), [
    ("proxy:\n  enabled: true\n  credential_source: bitwarden\n", {}),
    ("proxy:\n  enabled: true\n  credential_source: bitwarden\n  allow_env_fallback: true\n", {}),
    ("proxy:\n  enabled: true\n  credential_source: bitwarden\n" + BITWARDEN, {}),
    ("proxy:\n  enabled: true\n  credential_source: bitwarden\nsecrets:\n  bitwarden:\n    enabled: true\n",
     {"BWS_ACCESS_TOKEN": "0.bws"}),
    ("proxy:\n  enabled: true\n  credential_source: bitwarden\n  allow_env_fallback: true\n"
     "secrets:\n  bitwarden:\n    enabled: true\n    access_token_env: MY_BWS\n", {}),
])
def test_start_refuses_a_bitwarden_mode_it_cannot_honour(sides, config: str, env: dict[str, str]) -> None:
    main, ours = sides(env)
    for side in (main, ours):
        (side.home / "config.yaml").write_text("_config_version: 57\n" + config)
    code, out = _same(main, ours, "egress", "start")
    assert code == 1, out


def test_setup_from_bitwarden_then_start_with_fresh_secrets(sides) -> None:
    main, ours = sides({"OPENAI_API_KEY": "sk-host", "BWS_ACCESS_TOKEN": "0.bws-token"})
    for side in (main, ours):
        # Only names the host also has: `main` injects every Bitwarden secret into its own process at boot (the
        # separate `hermes secrets bitwarden` feature), which would add names to a later env-based discovery.
        (side.bin / "bws-secrets.json").write_text(json.dumps({"OPENAI_API_KEY": "sk-from-bitwarden",
                                                               "not a name": "x"}))
    _same(main, ours, "egress", "setup", "--from-bitwarden")   # disabled: refused
    for side in (main, ours):
        (side.home / "config.yaml").write_text("_config_version: 57\n" + BITWARDEN)
    assert _same(main, ours, "egress", "setup", "--from-bitwarden")[0] == 0
    assert _effective_proxy(ours) == _effective_proxy(main)
    assert _effective_proxy(ours)["credential_source"] == "bitwarden"
    assert _same(main, ours, "egress", "start")[0] == 0
    envs = [s.daemon_env() for s in (main, ours)]
    assert envs[1] == envs[0]
    assert envs[1]["credentials"] == {"OPENAI_API_KEY": "sk-from-bitwarden"}
    calls = [[json.loads(line) for line in (s.bin / "bws-calls.jsonl").read_text().splitlines()] for s in (main, ours)]
    # Both sides also run `bws` while a process starts, to inject the project's secrets (main's start-up pull,
    # hermes.secrets here): setup's, start's and the boot's, with the same arguments.
    assert len(calls[1]) == len(calls[0]) == 3
    assert {tuple(c["argv"]) for c in calls[1]} == {tuple(c["argv"]) for c in calls[0]}
    assert all("OPENAI_API_KEY" not in c["env"] and "UNRELATED_SECRET" not in c["env"] for c in calls[1])
    _same(main, ours, "egress", "stop")
    _same(main, ours, "egress", "setup", "--no-restart")      # keeps bitwarden
    assert _effective_proxy(ours)["credential_source"] == "bitwarden"
    _same(main, ours, "egress", "setup", "--no-bitwarden")    # switches back, says so
    assert _effective_proxy(ours) == _effective_proxy(main)
    assert _effective_proxy(ours)["credential_source"] == "env"


def _online() -> bool:
    try:
        with socket.create_connection(("github.com", 443), timeout=5):
            return True
    except OSError:
        return False


@pytest.mark.skipif(not _online(), reason="the pinned iron-proxy release is downloaded from GitHub")
def test_install_fetches_the_pinned_binary(tmp_path: Path) -> None:
    """`hermes egress install` twice (the second verifies the copy), then `status` names it. Each side gets its own
    pm runtime directory, so nothing lands in a shared store; `main`'s pm prepares its own runtime there first,
    and those progress lines are pm's, not egress's."""
    outputs = []
    for name in ("main", "ours"):
        side = Side(tmp_path / name, "main" if name == "main" else "rewrite", 9090, {})
        runtime = tmp_path / f"rt-{name}"
        runtime.mkdir()
        side.env["HERMES_RUNTIME_DIR"] = str(runtime)
        (side.bin / "iron-proxy").unlink()
        steps = []
        for args in (["egress", "install"], ["egress", "install", "--force"], ["egress", "status"]):
            code, out = side.run(*args)
            out = "".join(line for line in out.replace(str(runtime), "$RT").splitlines(keepends=True)
                          if "Installing Python dependencies" not in line and "isolated Hermes runtime" not in line)
            steps.append((code, out))
        assert (runtime / "iron-proxy-0.39.0-linux-x64" / "iron-proxy").is_file()
        outputs.append(steps)
    installed = "✓ installed $RT/iron-proxy-0.39.0-linux-x64/iron-proxy  0.39.0"
    assert outputs[0][0][0] == 0 and installed in outputs[0][0][1]
    assert outputs[1] == outputs[0]
