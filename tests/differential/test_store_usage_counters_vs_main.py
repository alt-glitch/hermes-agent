"""A session's token counters in `state.db` are `main`'s, cached prompt tokens counted once.

`main` stores the prompt the cache did not serve as `input_tokens` and what the cache served as `cache_read_tokens`
(`agent/usage_pricing.normalize_usage`); reports add the two back together. The rewrite stored the whole prompt as
input as well, so every report counted cached tokens twice (harness invariant 66; a 10-token prompt with 4 cached
read 14). Each tree runs the same two turns against a provider that reports cached tokens, and the session rows
must hold the same counters. Skipped without `HERMES_MAIN`.
"""

import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path

from main_tree import hermes as main_hermes
from main_tree import launcher, requires_main
from test_cli_repl_vs_main import stop_daemons
from tests.e2e import fake_provider

pytestmark = requires_main

NEW = Path(sys.executable).with_name("hermes")
COUNTERS = ("input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens", "reasoning_tokens")


def _run(side: str, home: Path, argv: list[str]) -> subprocess.CompletedProcess[str]:
    work = home.parent / "work"
    work.mkdir(exist_ok=True)
    env = {"PATH": "/usr/bin:/bin", "HOME": str(home.parent / "user"), "TZ": "UTC", "NO_COLOR": "1",
           "TERM": "dumb", "HERMES_NO_UPDATE_CHECK": "1"}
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


def _counters(side: str, base: Path) -> tuple[int, ...]:
    """Two turns, 4 then 8 of a 10-token prompt served by the cache; the session row's counters after them."""
    server = fake_provider.serve([{"text": "Hello.", "cached": 4}, {"text": "Again.", "cached": 8}],
                                 base / f"{side}.jsonl")
    try:
        home = base / side / "home"
        home.mkdir(parents=True)
        (home / "config.yaml").write_text(f"model:\n  provider: custom\n  default: fake-model\n"
                                          f"  base_url: http://127.0.0.1:{server.server_address[1]}/v1\n",
                                          encoding="utf-8")
        (home / ".env").write_text("OPENAI_API_KEY=sk-fake-key-for-tests\n", encoding="utf-8")
        done = _run(side, home, ["chat", "-Q", "-q", "hello"])
        assert done.returncode == 0, (side, done.stdout, done.stderr)
        with closing(sqlite3.connect(home / "state.db")) as conn:
            (session,), = conn.execute("SELECT id FROM sessions").fetchall()
        done = _run(side, home, ["chat", "-Q", "--resume", session, "-q", "again"])
        assert done.returncode == 0, (side, done.stdout, done.stderr)
        with closing(sqlite3.connect(home / "state.db")) as conn:
            return conn.execute(f"SELECT {', '.join(COUNTERS)} FROM sessions WHERE id = ?", (session,)).fetchone()
    finally:
        server.shutdown()
        server.server_close()


def test_cached_prompt_tokens_are_counted_once_as_in_main(tmp_path: Path) -> None:
    ours, mains = _counters("new", tmp_path), _counters("main", tmp_path)
    assert ours == mains
    assert dict(zip(COUNTERS, ours, strict=True)) == {"input_tokens": 6 + 2, "output_tokens": 10,
                                                      "cache_read_tokens": 4 + 8, "cache_write_tokens": 0,
                                                      "reasoning_tokens": 0}

