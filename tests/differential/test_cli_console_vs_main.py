"""`hermes console` run by both programs on the same generated homes, fed the same lines.

Off a terminal (lines piped in): no banner and no prompt; read-only commands print what the command
prints; refusals (shell syntax, blocked commands and pairs, unknown words with suggestions, bad
arguments) go to stderr; `help`, `help <command>`, `history`, `exit`; a command that changes something
stops the console with "Confirmation required" (exit 1) and changes nothing. On a terminal (a pty): the
banner and `hermes> ` prompts, `[y/N]`, a "y" runs the command (the config file written as `main` writes
it), anything else prints "Cancelled.".

Each program's own install path (`hermes status`'s Project line, `hermes --version`) is masked.
"""

import os
import random
import re
import shutil
import subprocess
import time
from pathlib import Path

import pytest
from cli_pair import CAPTURE, NEW, REPO, Ran, run, tree
from main_tree import CHECKOUT, environment, hermes, requires_main

pytestmark = requires_main
# Each side's root, the same length: a path in a table wraps at the same column on both.
_DIR = {"main": "old", "new": "new"}

READS = ["help", "config path", "config env-path", "tools list", "memory status", "auth list", "hooks list",
         "slack manifest", "config check", "checkpoints status", "curator status", "pets list",
         "kanban boards list", "cron list", "cron status", "profile", "config show", "status", "version", "history"]
REFUSED = ["ls | x", "echo $(id)", "chat", "hermes update", "--help", "config edit", "kanban watch",
           "sessions delete x", "foo bar", "doctr", "doctor x", "logs -f", "logs -n 900", "logs -n x",
           "logs --lines", "sessions list --limit 0", "help cron list", "help nope", "", "hermes", "history", "quit",
           "status"]


def _masked(text: str) -> str:
    for install in (str(CHECKOUT), str(REPO)):
        text = text.replace(install, "<INSTALL>")
    text = re.sub(r"^Hermes Agent v.*$", "Hermes Agent <version>", text, flags=re.M)
    return re.sub(r"^(Install method|Python|OpenAI SDK|Up to date|Install directory).*\n", "", text, flags=re.M)


def _both(tmp_path: Path, lines: list[str], config: str = "") -> list[Ran]:
    results = []
    for side in ("main", "new"):
        root = tmp_path / _DIR[side]
        (root / "h").mkdir(parents=True, exist_ok=True)
        if config:
            (root / "h" / "config.yaml").write_text(config)
        ran = run(side, ["console"], root, stdin="".join(f"{line}\n" for line in lines), timeout=900)
        results.append(Ran(_masked(ran.out), _masked(ran.err), ran.code))
    return results


@pytest.mark.parametrize("lines", [READS, REFUSED], ids=["reads", "refused"])
def test_console_piped_matches_main(tmp_path: Path, lines: list[str]) -> None:
    main, new = _both(tmp_path, lines)
    assert new.err == main.err
    assert new.out == main.out
    assert new.code == main.code == 0


def test_console_needs_a_terminal_to_confirm(tmp_path: Path) -> None:
    main, new = _both(tmp_path, ["config path", "config set display.skin mono", "config path"],
                      config="display:\n  skin: default\n")
    assert new == main
    assert new.code == 1 and "Confirmation required: Update Hermes configuration?" in new.err
    for side in ("main", "new"):
        assert (tmp_path / _DIR[side] / "h" / "config.yaml").read_text() == "display:\n  skin: default\n"


def _on_a_terminal(side: str, root: Path, typed: str) -> tuple[str, int]:
    """`hermes console` with a pty as its terminal; *typed* is sent at once (the line discipline holds it)."""
    (root / "h").mkdir(parents=True, exist_ok=True)
    (root / "u").mkdir(parents=True, exist_ok=True)
    env = dict(CAPTURE, HOME=str(root / "u"), HERMES_HOME=str(root / "h"))
    if side == "new":
        command, cwd = [str(NEW), "console"], REPO
    else:
        assert CHECKOUT is not None
        base = environment()
        env.update({k: base[k] for k in ("PYTHONPATH", "__HERMES_ACTIVATED", "HERMES_RUNTIME_DIR")})
        command, cwd = [str(hermes()), "console"], CHECKOUT
    leader, follower = os.openpty()
    try:
        proc = subprocess.Popen(command, env=env, cwd=cwd, stdin=follower, stdout=follower, stderr=follower,
                                close_fds=True)
        os.close(follower)
        os.write(leader, typed.encode())
        chunks = []
        while True:
            try:
                chunk = os.read(leader, 65536)
            except OSError:          # EIO: every holder of the terminal has closed it
                break
            if not chunk:
                break
            chunks.append(chunk)
        code = proc.wait(timeout=300)
    finally:
        os.close(leader)
    return (chunks and b"".join(chunks).decode("utf-8", "replace").replace(str(root), "<ROOT>")) or "", code


def test_console_confirms_on_a_terminal(tmp_path: Path) -> None:
    typed = "config set display.skin mono\ny\nconfig set display.skin ares\nn\nhistory\nexit\n"
    seen = {}
    for side in ("main", "new"):
        root = tmp_path / _DIR[side]
        (root / "h").mkdir(parents=True)
        (root / "h" / "config.yaml").write_text("display:\n  skin: default\n")
        seen[side] = _on_a_terminal(side, root, typed)
        seen[side] = (*seen[side], (root / "h" / "config.yaml").read_text(), tree(root / "h").keys())
    assert seen["new"][0] == seen["main"][0]
    assert seen["new"][1] == seen["main"][1] == 0
    assert seen["new"][2] == seen["main"][2]
    assert "skin: mono" in seen["new"][2] and "Cancelled." in seen["new"][0]


def test_console_cron_actions_on_a_terminal(tmp_path: Path) -> None:
    seen = {}
    for side in ("main", "new"):
        root = tmp_path / _DIR[side]
        made = run(side, ["cron", "create", "every 1h", "say hi", "--name", "j1"], root)
        assert made.code == 0, made
        seen[side] = _on_a_terminal(side, root, "cron pause j1\ny\ncron resume j1\ny\nexit\n")[0]
    masked = [re.sub(r"\([0-9a-f]{12}\)", "(<id>)", seen[s]) for s in ("main", "new")]
    assert masked[1] == masked[0]
    assert "Paused job: j1 (<id>) [paused]" in masked[1] and "Resumed job: j1 (<id>) [scheduled]" in masked[1]


SESSION_LINES = ["sessions list", "sessions list --limit 2", "sessions stats", "sessions list --limit x",
                 "sessions list --limit 201", "sessions list --bogus", "sessions stats now"]


@pytest.mark.parametrize("seed", range(16))
def test_console_sessions_list_and_stats_read_as_mains(tmp_path: Path, seed: int) -> None:
    """`sessions list` and `sessions stats` are the console's own (`main`'s `_format_sessions`, its
    "Listable sessions" count), not the CLI's table: one generated state.db (compression chains, forks,
    subagent runs, archived and hidden rows, internal sources) copied to each side's home."""
    from test_cli_sessions_vs_main import build

    made = tmp_path / "made"
    made.mkdir()
    build(random.Random(seed), made, time.time())
    for side in ("main", "new"):
        shutil.copytree(made, tmp_path / _DIR[side] / "h")
    main, new = _both(tmp_path, SESSION_LINES)
    assert new == main
    assert "Listable sessions: " in new.out and "sessions list: unrecognized arguments: --bogus" in new.err


def test_console_sessions_without_a_history(tmp_path: Path) -> None:
    """A profile that never chatted: `main`'s console stops with a traceback (it opens a reader on a missing
    state.db); this one answers as an empty history and keeps no state.db (contracts/intended/REASONS.md)."""
    root = tmp_path / _DIR["new"]
    (root / "h").mkdir(parents=True)
    ran = run("new", ["console"], root, stdin="sessions list\nsessions stats\n")
    assert (ran.out, ran.err, ran.code) == (
        "No sessions found.\nTotal sessions: 0\nListable sessions: 0\nTotal messages: 0\n", "", 0)
    assert not (root / "h" / "state.db").exists()


def test_console_answers_a_confirmed_commands_own_question(tmp_path: Path) -> None:
    """After the console's yes, a family command's own question is answered for it (`memory reset` gets
    `--yes`, `main`'s `_apply_confirmed_defaults`): the stores are emptied with no second prompt; a no leaves them."""
    seen = {}
    for side in ("main", "new"):
        root = tmp_path / _DIR[side]
        memories = root / "h" / "memories"
        memories.mkdir(parents=True)
        (memories / "MEMORY.md").write_text("the user likes tea\n")
        (memories / "USER.md").write_text("name: Sam\n")
        typed = "memory reset --target user\nn\nmemory reset\ny\nexit\n"
        out, code = _on_a_terminal(side, root, typed)
        seen[side] = (out, code, sorted(p.name for p in memories.iterdir()),
                      {p.name: p.read_text() for p in memories.iterdir()})
    assert seen["new"] == seen["main"]
    assert seen["new"][1] == 0 and "Cancelled." in seen["new"][0]
    assert "the user likes tea" not in "".join(seen["new"][3].values()), "the confirmed reset did not run"
