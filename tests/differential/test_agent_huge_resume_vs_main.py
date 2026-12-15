"""A huge stored chat resumed after the upgrade answers, as `main` answers it. The scale fixture's case: a
conversation of thousands of rows, many times the model's window, stored by `main` without token counts
(nothing anchors an estimate), resumed with `hermes -z ... --resume <id>` and with `hermes chat -q`. `main`'s
gateway runtime, which runs every `-z` and `chat -q` turn, compacts such a history before the turn (its session
hygiene: 85% of the window, whatever the estimate's anchor), so the model gets one summary request and then one
agent request that fits; the oversized history is never sent. (Its terminal UI and desktop run the agent's own
gate, which waits for a reading.)

The provider is the scripted one with a real window: every request over it, the agent's or the summarizer's,
is refused with the context-length 400 and consumes no step. Both sides start from the same `state.db`, which
`main`'s own `SessionDB` wrote. Compared: the exit code, what was printed, and every chat request in order,
the agent's without their system row and tools[] (each side keeps its own first request's bytes for those,
checked), the summarizer's whole; normalized as the compaction differential normalizes them. Title requests
are left out.
"""

import json
import os
import random
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from tests.differential import oneshot
from tests.differential.intended import as_intended
from tests.differential.test_agent_compaction_vs_main import MAIN_PYTHON, comparable, normalized
from tests.e2e import fake_provider

pytestmark = pytest.mark.skipif(not oneshot.available(), reason="main's tree is not on this machine")

SID = "20260101_090000_b16c4a"
WINDOW = 64_000
PREFIX_TOKENS = 10_000
SUMMARY = "## Active Task\nAnswer the latest question.\n\n## Goal\nKeep the release notes current."
WORDS = ["release", "notes", "deploy", "sqlite", "window", "summary", "parser", "cache", "branch", "review",
         "migration", "gateway", "token", "budget", "picture", "terminal", "profile", "session", "plugin", "cron"]

WRITE = """
import json, sys
from hermes_state import SessionDB
spec = json.load(open(sys.argv[1]))
db = SessionDB()
db.create_session(spec["sid"], "cli", model="fake-model")
for role, text in spec["rows"]:
    db.append_message(spec["sid"], role, text)
db.close()
print(json.dumps({"rows": len(spec["rows"])}))
"""


def stored_by_main(root: Path, pairs: int) -> Path:
    """A home whose `state.db` holds one conversation of *pairs* exchanges, about 2 KB a row, written by
    `main`'s `SessionDB` with no token counts."""
    home = root / "seed"
    home.mkdir(parents=True)
    rng = random.Random(11)
    rows = []
    for i in range(pairs):
        rows.append(("user", f"Question {i}: " + " ".join(rng.choice(WORDS) for _ in range(rng.randint(150, 400)))))
        rows.append(("assistant", f"Answer {i}: " + " ".join(rng.choice(WORDS) for _ in range(rng.randint(150, 400)))))
    spec = root / "seed.json"
    spec.write_text(json.dumps({"sid": SID, "rows": rows}))
    script = root / "write_main.py"
    script.write_text(WRITE)
    env = dict(os.environ, BENCH_HOME=str(home), BENCH_CWD=str(root), HERMES_HOME=str(home), TZ="UTC")
    env.pop("PYTHONPATH", None)
    done = subprocess.run([str(oneshot.BSH), str(MAIN_PYTHON), str(script), str(spec)], env=env,
                          capture_output=True, text=True, timeout=600)
    assert done.returncode == 0, done.stderr[-3000:]
    assert json.loads(done.stdout.strip().splitlines()[-1]) == {"rows": 2 * pairs}
    return home / "state.db"


def resumed(side: str, root: Path, db: Path, launch: tuple[str, ...]) -> tuple[int, str, list[dict]]:
    home, work, log = root / side / "home", root / side / "work", root / side / "requests.jsonl"
    home.mkdir(parents=True)
    work.mkdir(parents=True)
    shutil.copyfile(db, home / "state.db")
    server = fake_provider.serve([{"text": "Here is the latest answer."}], log, SUMMARY, measured=True,
                                 prefix_tokens=PREFIX_TOKENS, window=WINDOW)
    try:
        (home / "config.yaml").write_text(
            "model:\n  provider: custom\n  default: fake-model\n"
            f"  base_url: http://127.0.0.1:{server.server_address[1]}/v1\n  context_length: {WINDOW}\n"
            "auxiliary:\n  background_review:\n    enabled: false\n")
        (home / ".env").write_text("OPENAI_API_KEY=sk-fake-key-for-tests\n")
        env = dict(os.environ, HERMES_HOME=str(home), BENCH_HOME=str(home), BENCH_CWD=str(work), TZ="UTC",
                   NO_COLOR="1", TERM="dumb", HERMES_NO_UPDATE_CHECK="1")
        argv = [str(oneshot.BSH), str(oneshot.MAIN_BIN)] if side == "main" else [
            str(Path(sys.executable).parent / "hermes")]
        done = subprocess.run([*argv, *launch, "And the latest question?", "--resume", SID], env=env, cwd=work,
                              stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=600)
    finally:
        server.shutdown()
        server.server_close()
    # `main` titles the untitled conversation on a thread the process may or may not wait for; titles are
    # not what this compares
    return done.returncode, done.stdout, [b for b in normalized(log, home, work) if not _title(b)]


def _title(body: dict) -> bool:
    return (body.get("response_format") or {}).get("json_schema", {}).get("name") == "session_title"


@pytest.mark.parametrize("launch", [("-z",), ("chat", "-q")], ids=["oneshot", "chat-q"])
def test_a_huge_unmetered_chat_is_compacted_before_its_first_request_as_main_does(
        tmp_path: Path, launch: tuple[str, ...]) -> None:
    db = stored_by_main(tmp_path, 750)  # 1,500 rows, about 3 MB: some 12 windows
    theirs_code, theirs_out, theirs = resumed("main", tmp_path, db, launch)
    ours_code, ours_out, ours = resumed("ours", tmp_path, db, launch)
    assert theirs_code == 0 and "Here is the latest answer." in theirs_out
    # main: the history summarized before the turn (its input sampled to the cap), then one request that fits
    assert [bool(b.get("tools")) for b in theirs][:2] == [False, True]
    assert "chars elided" in json.dumps(theirs[0]["messages"])
    assert fake_provider.prompt_tokens(theirs[1], True, PREFIX_TOKENS) <= WINDOW
    assert ours_code == theirs_code
    if launch == ("-z",):  # `chat -q` frames its answer, which its own differential compares
        assert ours_out.strip() == theirs_out.strip()
    mine, main = comparable(ours), comparable(theirs)
    assert len(mine) == len(main)
    for n, (a, b) in enumerate(zip(mine, main, strict=True), start=1):
        assert a == as_intended(b), f"request {n} differs"
