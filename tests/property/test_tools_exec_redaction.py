"""TS11: no output the model sees carries a fragment of a secret, wherever the cap cuts it.

A vendor-format secret sits at offset k in filler longer than the cap, k near the head and tail cut
points. Through the real terminal tool (a foreground `cat`, and a background `cat` read back with
wait, poll and log) no 8-character piece of the secret survives in the result, the spill file or
the completion notice. Baseline counterexample (`main`, `trunc2.py` in the bug-class notes): an
83-character `sk-ant-api03-` key starting one character before the tail cut came out as
`k-ant-api03-Zq7x…AA`, 82 of 83 characters; it is the first `@example`.
"""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

import pytest
from hypothesis import HealthCheck, example, given, settings
from hypothesis import strategies as st

from hermes.core.config.store import ConfigStore
from hermes.core.home import Home
from hermes.tools.exec import completions
from hermes.tools.exec.processes_tool import process_manage
from hermes.tools.exec.terminal import terminal
from hermes.tools.registry.types import ConversationState, ToolContext

pytestmark = pytest.mark.platforms("posix")

SECRETS = {
    "anthropic": "sk-ant-api03-" + "Zq7xK2mP9vR4tL8wN3jH6yB1cF5dG0sA" * 2 + "-AA",
    "github": "ghp_" + "R4tL8wN3jH6yB1cF5dG0sAZq7xK2mP9vXy12",
    "jwt": "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIiwibmFtZSI6IkpvaG4ifQ.SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJV",
}
LIMIT = 50_000


def _ctx(tmp: Path) -> ToolContext:
    (tmp / "home").mkdir()
    (tmp / "work").mkdir()
    environ = {"PATH": os.environ["PATH"], "HOME": str(tmp), "TMPDIR": str(tmp)}
    home = Home.at(tmp / "home")
    return ToolContext(home=home, cwd=tmp / "work", environ=environ, session_id="ts11", platform="cli",
                       config=ConfigStore(Path(os.fspath(home))).load(lookup=environ.get), state=ConversationState())


def _text(length: int, offset: int, secret: str) -> str:
    filler = ("." * 79 + "\n") * (length // 80 + 1)
    offset = max(0, min(offset, length - len(secret) - 2))
    return filler[:offset] + " " + secret + " " + filler[offset + len(secret) + 2:length]


def _fragments(secret: str, text: str) -> list[str]:
    return [secret[i:i + 8] for i in range(len(secret) - 7) if secret[i:i + 8] in text]


offsets = st.one_of(st.integers(19_800, 20_200), st.integers(-30_300, -29_700), st.integers(-250, -1))


@settings(max_examples=40, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(st.sampled_from(sorted(SECRETS)), st.integers(LIMIT + 1, 90_000), offsets)
@example("anthropic", 60_000, -30_001)
@example("anthropic", 60_000, 19_990)
def test_foreground_output_never_shows_a_fragment(kind: str, length: int, offset: int) -> None:
    secret = SECRETS[kind]
    with tempfile.TemporaryDirectory() as tmp:
        ctx = _ctx(Path(tmp))
        (ctx.cwd / "out.txt").write_text(_text(length, offset % length, secret), encoding="utf-8")
        answer = json.loads(terminal({"command": "cat out.txt"}, ctx))
        assert _fragments(secret, answer["output"]) == []
        assert _fragments(secret, Path(answer["full_output_path"]).read_text(encoding="utf-8")) == []
        ctx.state.close()


@settings(max_examples=12, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(st.sampled_from(sorted(SECRETS)), st.integers(200_001, 230_000),
       st.one_of(st.integers(-200_100, -199_900), st.integers(-2_100, -1_900), st.integers(-1_100, -900)))
@example("anthropic", 210_000, -200_001)
def test_background_views_never_show_a_fragment(kind: str, length: int, offset: int) -> None:
    secret = SECRETS[kind]
    with tempfile.TemporaryDirectory() as tmp:
        ctx = _ctx(Path(tmp))
        (ctx.cwd / "out.txt").write_text(_text(length, offset % length, secret), encoding="utf-8")
        sid = json.loads(terminal({"command": "cat out.txt", "background": True, "notify": True}, ctx))["session_id"]
        seen = [json.loads(process_manage({"action": a, "session_id": sid, **extra}, ctx))
                for a, extra in (("poll", {}), ("log", {"offset": 0, "limit": 5000}))]
        notices = completions(ctx.state)
        waited = json.loads(process_manage({"action": "wait", "session_id": sid, "timeout": 30}, ctx))
        views = [waited["output"], *(s.get("output_preview") or s.get("output") or "" for s in seen),
                 *(n.text for n in notices)]
        assert all(_fragments(secret, view) == [] for view in views)
        ctx.state.close()
