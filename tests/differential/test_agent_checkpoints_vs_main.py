"""Filesystem checkpoints write `main`'s store and restore as `main` does. The same scripted
conversation (the model writes with `write_file`, `patch` and `terminal`) runs through `main`
(`hermes chat --checkpoints -q`, one process per turn, `--resume` after the first) and through
`Session` (opened with `SessionOptions(checkpoints=True)`, then resumed), each in its own home and
working directory. Compared:

- the store: its config and excludes, one ref per project, each snapshot's tree (equal file bytes
  give equal tree hashes), parent count, subject and body (the take time masked), `projects/*.json`
  keys and workdir, the agent-write ledger (paths and hashes), the files at the base;
- the reading of each other's store: `main` lists the rewrite's snapshots and the rewrite lists
  `main`'s, hash for hash;
- a safe restore after the user hand-edits a file the agent wrote: `main`'s `CheckpointManager.restore`
  run in its own interpreter, the rewrite's `Session.rollback`: the result's fields and every file
  left on disk;
- a project holding a nested git repository: the reason's note and the refused restore's message.
"""
from __future__ import annotations

import json
import os
import re
import signal
import sqlite3
import subprocess
import time
from pathlib import Path
from typing import Any

import pytest
from tests.differential import oneshot
from tests.e2e import fake_provider

from hermes.agent import CheckpointError, Session, SessionOptions
from hermes.agent.checkpoints import CheckpointStore
from hermes.core.home import Home

pytestmark = pytest.mark.skipif(not oneshot.available(), reason="main's tree is not on this machine")

MAIN_PYTHON = oneshot.MAIN_BIN.parent / "python"
CONFIG = "checkpoints:\n  max_file_size_mb: 1\n"


def call(name: str, **arguments: str) -> dict:
    return {"tool_calls": [{"name": name, "arguments": arguments}]}


EDITS = [
    ("Turn 1: make b, fix a, drop b.", [
        call("write_file", path="b.txt", content="bee\n"),
        call("patch", path="a.txt", old_string="one", new_string="uno"),
        call("terminal", command="rm b.txt"),
        {"text": "Turn 1 done."}]),
    ("Turn 2: make c and d.", [
        call("write_file", path="c.txt", content="sea\n"),
        call("terminal", command="ls"),
        call("terminal", command="echo x > d.txt"),
        call("write_file", path="sub/e.txt", content="e\n"),
        {"text": "Turn 2 done."}]),
]
NESTED = [("Turn 1: write.", [call("write_file", path="f.txt", content="f\n"), {"text": "done"}])]


def prepare_edits(work: Path) -> None:
    (work / "a.txt").write_text("one\n")
    (work / "node_modules").mkdir()
    (work / "node_modules" / "x.js").write_text("x\n")
    (work / ".env").write_text("SECRET=1\n")
    (work / "big.bin").write_bytes(b"\1" * (1024 * 1024 + 7))
    (work / "keep.log").write_text("log\n")


def prepare_nested(work: Path) -> None:
    (work / "top.txt").write_text("top\n")
    inner = work / "inner"
    inner.mkdir()
    env = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull,
           "GIT_AUTHOR_DATE": "2026-01-01T00:00:00Z", "GIT_COMMITTER_DATE": "2026-01-01T00:00:00Z"}
    for args in (["init", "-q"], ["-c", "user.email=a@b", "-c", "user.name=a", "commit", "-q", "--allow-empty",
                                  "-m", "x"]):
        subprocess.run(["git", *args], cwd=inner, env=env, check=True)


def converse(side: str, root: Path, turns: list[tuple[str, list[dict]]], prepare) -> tuple[Path, Path, str]:
    home, work = root / side / "home", root / side / "work"
    home.mkdir(parents=True)
    work.mkdir(parents=True)
    prepare(work)
    server = fake_provider.serve([step for _, steps in turns for step in steps], root / side / "requests.jsonl")
    try:
        (home / "config.yaml").write_text("model:\n  provider: custom\n  default: fake-model\n"
                                          f"  base_url: http://127.0.0.1:{server.server_address[1]}/v1\n" + CONFIG)
        (home / ".env").write_text("OPENAI_API_KEY=sk-fake-key-for-tests\n")
        env = dict(os.environ, HERMES_HOME=str(home), BENCH_HOME=str(home), BENCH_CWD=str(work), TZ="UTC")
        session_id = ""
        for prompt, _steps in turns:
            if side == "main":
                argv = [str(oneshot.BSH), str(oneshot.MAIN_BIN), "chat", "--checkpoints",
                        *(["--resume", session_id] if session_id else []), "-q", prompt]
                done = subprocess.run(argv, env=env, cwd=work, capture_output=True, text=True, timeout=600,
                                      stdin=subprocess.DEVNULL)
                assert done.returncode == 0, done.stdout[-2000:] + done.stderr[-2000:]
                session_id = session_id or sqlite3.connect(home / "state.db").execute(
                    "SELECT id FROM sessions ORDER BY started_at LIMIT 1").fetchone()[0]
            else:
                options = SessionOptions(checkpoints=True)
                session = (Session.resume(Home.at(home), session_id, environ=env, options=options) if session_id
                           else Session.open(Home.at(home), environ=env, cwd=work, options=options))
                with session:
                    session.run_turn(prompt)
                    session_id = session.id
    finally:
        server.shutdown()
        server.server_close()
        stop_gateway(home)
    return home, work, session_id


def stop_gateway(home: Path) -> None:
    """`main`'s `chat -q` leaves a gateway serving the home until it idles out; stop it, so a later
    run in a home at the same path does not meet its open `state.db`."""
    try:
        pid = json.loads((home / "gateway.pid").read_text())["pid"]
        os.kill(pid, signal.SIGTERM)
    except (OSError, ValueError, KeyError):
        return
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline and Path(f"/proc/{pid}").exists():
        time.sleep(0.1)


def git(store: Path, *args: str) -> str:
    env = {**os.environ, "GIT_DIR": str(store), "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull}
    return subprocess.run(["git", *args], env=env, capture_output=True, text=True, check=True).stdout


def facts(home: Path, work: Path) -> dict:
    base, store = home / "checkpoints", home / "checkpoints" / "store"
    refs = git(store, "for-each-ref", "--format=%(refname)").split()
    history = [[(tree, len(parents.split()), subject, re.sub(r"Taken-At: [0-9.]+", "Taken-At: T", body))
                for tree, parents, subject, body in (line.split("\x01") for line in
                git(store, "log", ref, "--format=%T%x01%P%x01%s%x01%b%x02").split("\x02") if line.strip())]
               for ref in refs]
    projects = [json.loads(p.read_text()) for p in sorted((store / "projects").glob("*.json"))]
    ledgers = {k.replace(str(work), "$WORK"): v["sha256"] for p in (store / "ledgers").glob("*.json")
               for k, v in json.loads(p.read_text()).items()}
    return {
        "config": sorted(git(store, "config", "--local", "-l").splitlines()),
        "exclude": (store / "info" / "exclude").read_text(),
        "base": sorted(p.name for p in base.iterdir()),
        "store": sorted(p.name for p in store.iterdir() if p.name not in ("hooks", "description", "branches")),
        "refs": [r.rsplit("/", 1)[0] for r in refs],
        "history": history,
        "projects": [(sorted(p), p["workdir"].replace(str(work), "$WORK")) for p in projects],
        "ledgers": ledgers,
        "lock": (home / ".checkpoints.lock").exists(),
    }


def main_python(home: Path, work: Path, code: str) -> Any:
    env = dict(os.environ, BENCH_HOME=str(home), BENCH_CWD=str(work), TZ="UTC")
    done = subprocess.run([str(oneshot.BSH), str(MAIN_PYTHON), "-c", code], env=env, capture_output=True,
                          text=True, timeout=300, check=True)
    return json.loads(done.stdout.strip().splitlines()[-1])


def main_list(home: Path, work: Path) -> list[dict]:
    return main_python(home, work, "import json; from agent.checkpoints.manager import CheckpointManager as M; "
                       f"print(json.dumps(M(enabled=True).list_checkpoints({str(work)!r})))")


def disk(work: Path) -> dict[str, bytes]:
    return {p.relative_to(work).as_posix(): p.read_bytes() for p in sorted(work.rglob("*"))
            if p.is_file() and ".git" not in p.relative_to(work).parts}


def ours_listed(home: Path, work: Path) -> list[dict]:
    return [{"hash": c.hash, "short_hash": c.short_hash, "timestamp": c.timestamp, "reason": c.reason,
             "files_changed": c.files_changed, "insertions": c.insertions, "deletions": c.deletions}
            for c in CheckpointStore.of(Home.at(home), os.environ).checkpoints(work)]


def test_a_conversation_leaves_mains_store_and_a_safe_restore_leaves_mains_files(tmp_path: Path) -> None:
    sides = {side: converse(side, tmp_path, EDITS, prepare_edits) for side in ("main", "ours")}
    (main_home, main_work, _), (our_home, our_work, our_id) = sides["main"], sides["ours"]
    assert facts(our_home, our_work) == facts(main_home, main_work)
    assert [c["reason"] for c in main_list(main_home, main_work)] == [
        "before write_file", "before terminal: echo x > d.txt", "before write_file", "before terminal: rm b.txt",
        "before patch", "before write_file"]
    # each reads the other's store
    assert main_list(our_home, our_work) == ours_listed(our_home, our_work)
    assert ours_listed(main_home, main_work) == main_list(main_home, main_work)

    for work in (main_work, our_work):
        (work / "c.txt").write_text("my own words\n")
    oldest = main_list(main_home, main_work)[-1]["hash"]
    theirs = main_python(main_home, main_work, (
        "import json; from agent.checkpoints.manager import CheckpointManager as M; "
        f"print(json.dumps(M(enabled=True, max_file_size_mb=1).restore({str(main_work)!r}, {oldest!r}, safe=True)))"))
    env = dict(os.environ, HERMES_HOME=str(our_home))
    with Session.resume(Home.at(our_home), our_id, environ=env, options=SessionOptions(checkpoints=True)) as session:
        ours = session.rollback(str(len(session.checkpoints()))).restored
    assert (ours.reason, ours.restored_files, ours.skipped_user_edits, ours.skipped_oversize) == (
        theirs["reason"], tuple(theirs["restored_files"]), tuple(theirs["skipped_user_edits"]),
        tuple(theirs["skipped_oversize"]))
    assert disk(our_work) == disk(main_work)
    assert [re.sub("[0-9a-f]{8}", "$HASH", c["reason"]) for c in main_list(our_home, our_work)] == [
        re.sub("[0-9a-f]{8}", "$HASH", c["reason"]) for c in main_list(main_home, main_work)]


def test_a_nested_repository_is_named_and_blocks_a_restore_as_in_main(tmp_path: Path) -> None:
    sides = {side: converse(side, tmp_path, NESTED, prepare_nested) for side in ("main", "ours")}
    (main_home, main_work, _), (our_home, our_work, our_id) = sides["main"], sides["ours"]
    assert facts(our_home, our_work) == facts(main_home, main_work)
    listed = main_list(main_home, main_work)
    assert listed[0]["reason"] == "before write_file [nested git repos not captured: inner]"
    theirs = main_python(main_home, main_work, (
        "import json; from agent.checkpoints.manager import CheckpointManager as M; "
        f"print(json.dumps(M(enabled=True).restore({str(main_work)!r}, {listed[0]['hash']!r}, safe=True)))"))
    env = dict(os.environ, HERMES_HOME=str(our_home))
    with Session.resume(Home.at(our_home), our_id, environ=env, options=SessionOptions(checkpoints=True)) as session, \
            pytest.raises(CheckpointError) as refused:
        session.rollback("1")
    assert str(refused.value) == theirs["error"]
