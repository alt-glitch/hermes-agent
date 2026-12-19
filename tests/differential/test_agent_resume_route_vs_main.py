"""A resumed session whose stored provider has no credentials here still opens and runs on the configured route,
as on `main`.

`main` (`cli_model_switch_mixin._restore_session_model`) re-resolves the credentials of a stored provider that
differs from the configured one, and "on failure the ambient credentials are kept so the session still opens". A
home whose old sessions ran on Nous Portal or OpenRouter, now set up with its own endpoint and no key for them, thus
keeps resuming those sessions. Here `main` writes a conversation against the scripted provider (the configured
route, server A); its row is then rewritten as one that ran elsewhere (a second scripted server B stands for the
stored endpoint), and each tree resumes it with `chat -q --resume`: both answer through A with the configured model
and send nothing to B. Outside requests go to a dead proxy, so a tree that picked the stored provider's real
endpoint fails instead of reaching it. Skipped without `HERMES_MAIN`.
"""

import json
import shutil
import sqlite3
import subprocess
import sys
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path

import pytest
from main_tree import hermes as main_hermes
from main_tree import launcher, requires_main
from test_cli_repl_vs_main import stop_daemons
from tests.e2e import fake_provider

pytestmark = requires_main

NEW = Path(sys.executable).with_name("hermes")
DEAD = "http://127.0.0.1:9"     # nothing listens: a request that leaves this machine fails at once
STORED_MODEL = "moonshotai/kimi-k3"


def _run(side: str, home: Path, work: Path, argv: list[str]) -> subprocess.CompletedProcess[str]:
    env = {"PATH": "/usr/bin:/bin", "HOME": str(home.parent / "user"), "TZ": "UTC", "NO_COLOR": "1",
           "TERM": "dumb", "HERMES_NO_UPDATE_CHECK": "1", "NO_PROXY": "127.0.0.1,localhost",
           "no_proxy": "127.0.0.1,localhost"}
    env.update({name: DEAD for name in ("HTTPS_PROXY", "HTTP_PROXY", "https_proxy", "http_proxy")})
    if side == "main":
        command = [str(launcher()), str(main_hermes()), *argv]
        env.update(BENCH_HOME=str(home), BENCH_CWD=str(work))
    else:
        command = [str(NEW), *argv]
        env.update(HERMES_HOME=str(home), PATH=f"{NEW.parent}:/usr/bin:/bin")
    try:
        return subprocess.run(command, capture_output=True, text=True, env=env, cwd=work,
                              stdin=subprocess.DEVNULL, timeout=300)
    finally:
        if side == "main":
            stop_daemons(home)


def _turns(log: Path) -> list[str]:
    """The models of the agent turns a scripted server was sent (titles and probes carry no tools)."""
    if not log.exists():
        return []
    return [str(r["body"].get("model")) for r in fake_provider.requests(log) if r["body"].get("tools")]


@pytest.fixture(scope="module")
def servers(tmp_path_factory: pytest.TempPathFactory) -> Iterator[tuple[Path, Path, Path, int, int]]:
    base = tmp_path_factory.mktemp("resume-route")
    configured, stored = base / "configured.jsonl", base / "stored.jsonl"
    a = fake_provider.serve([], configured, "Fake title")
    b = fake_provider.serve([], stored, "Fake title")
    try:
        yield base, configured, stored, a.server_address[1], b.server_address[1]
    finally:
        for server in (a, b):
            server.shutdown()
            server.server_close()


@pytest.fixture(scope="module")
def written(servers: tuple[Path, Path, Path, int, int]) -> tuple[Path, str, dict[str, object]]:
    base, _configured, _stored, port, _other = servers
    home, work = base / "written" / "home", base / "work"
    home.mkdir(parents=True)
    work.mkdir()
    (home / "config.yaml").write_text(f"model:\n  provider: custom\n  default: fake-model\n"
                                      f"  base_url: http://127.0.0.1:{port}/v1\n", encoding="utf-8")
    (home / ".env").write_text("OPENAI_API_KEY=sk-fake-key-for-tests\n", encoding="utf-8")
    done = _run("main", home, work, ["chat", "-Q", "-q", "hello"])
    assert done.returncode == 0, done.stdout + done.stderr
    with closing(sqlite3.connect(home / "state.db")) as conn:
        (session, config), = conn.execute("SELECT id, model_config FROM sessions").fetchall()
    return home, session, json.loads(config)


def _runtime(provider: str, base_url: str | None) -> dict[str, object]:
    route: dict[str, object] = {"provider": provider, "api_mode": "chat_completions", "model": STORED_MODEL,
                                "fallback_active": False}
    if base_url:
        route["base_url"] = base_url
    return route


# case -> (billing_provider, billing_base_url or "B", model_config: "keep" + gateway_runtime, or a bare pick)
CASES = {
    "nous, picked without a route": ("nous", None, {"model": STORED_MODEL, "provider": "nous"}),
    "nous, its route at its endpoint": ("nous", "B", "runtime"),
    "openrouter, a route without an endpoint": ("openrouter", None, "runtime"),
}


@pytest.mark.parametrize("case", list(CASES))
def test_resume_without_the_stored_providers_credentials_runs_on_the_configured_route_as_main(
        servers: tuple[Path, Path, Path, int, int], written: tuple[Path, str, dict[str, object]], tmp_path: Path,
        case: str) -> None:
    base, configured, stored, _port, other = servers
    source, session, config = written
    provider, url, shape = CASES[case]
    stored_url = f"http://127.0.0.1:{other}/v1" if url == "B" else None
    model_config = shape if isinstance(shape, dict) else {**config, "gateway_runtime": _runtime(provider, stored_url)}
    for side in ("main", "new"):
        home = tmp_path / side / "home"
        shutil.copytree(source, home, ignore=shutil.ignore_patterns("*.sock"))
        with closing(sqlite3.connect(home / "state.db")) as conn, conn:
            conn.execute("UPDATE sessions SET model = ?, billing_provider = ?, billing_base_url = ?, model_config = ? "
                         "WHERE id = ?", (STORED_MODEL, provider, stored_url, json.dumps(model_config), session))
        before = len(_turns(configured)), len(_turns(stored))
        done = _run(side, home, base / "work", ["chat", "-Q", "--resume", session, "-q", "again"])
        assert done.returncode == 0, (side, done.stdout, done.stderr)
        assert _turns(configured)[before[0]:] == ["fake-model"], side
        assert _turns(stored)[before[1]:] == [], side
