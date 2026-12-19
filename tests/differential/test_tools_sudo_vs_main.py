"""`sudo` in a terminal command gets the configured password on stdin, as in `main`.

Commands run with no terminal, so `sudo` cannot ask for a password. `main` (terminal_backends/sudo.py
`_transform_sudo_command`) turns every `sudo` at a command position into `sudo -S -p ''` and puts one line of
`SUDO_PASSWORD` per such `sudo` ahead of the command's stdin, never on its command line (e9742e202f). A stand-in
`sudo` on the scratch HOME's PATH checks the line it reads; one scripted `hermes -z` conversation runs through both
trees. The rewrite itself is compared with `main`'s on a corpus of command lines."""

import json
import re
from pathlib import Path

import pytest
from tests.differential import oneshot
from tests.differential.baseline import requires_baseline, run_baseline

from hermes.tools.exec.sudo import rewrite

PASSWORD = "hunter2-long-pass"
FAKE_SUDO = f"""#!/bin/sh
mode=
while :; do case "$1" in
  -A) mode=A; shift ;; -S) mode=S; shift ;; -p) shift 2 ;; -V) echo "Sudo version 1.9.15p5"; exit 0 ;; *) break ;;
esac; done
case $mode in
  A) pw=$("$SUDO_ASKPASS") || {{ echo "sudo: no askpass program specified" >&2; exit 1; }} ;;
  S) IFS= read -r pw || pw= ;;
  *) echo "sudo: a terminal is required to read the password; either use the -S option to read from standard input" >&2
     exit 1 ;;
esac
[ "$pw" = "{PASSWORD}" ] || {{ echo "sudo: 1 incorrect password attempt" >&2; exit 1; }}
[ "$1" = "-u" ] && shift 2
exec "$@"
"""
COMMANDS = ["sudo echo ran-as-root", "sudo -u bob echo one && sudo echo two", "sudo true; cat; echo end",
            'x=$(sudo echo inner) && echo "got $x"', "FOO=1 sudo env | grep -c FOO",
            # sudo fed its own input: the askpass form (main's sudo_askpass.py), and a sudo with its own -S
            "printf 'piped data\\n' | sudo tee out.txt; cat out.txt", "sudo tee here.txt <<EOF\nfrom a heredoc\nEOF",
            "printf 'x\\n' | sudo -S cat"]
STEPS = [*({"tool_calls": [{"name": "terminal", "arguments": {"command": c}}]} for c in COMMANDS), {"text": "done"}]


def _home(root: Path) -> Path:
    home = root / "account"
    (home / "bin").mkdir(parents=True)
    (home / ".profile").write_text('export PATH="$HOME/bin:$PATH"\n')
    sudo = home / "bin" / "sudo"
    sudo.write_text(FAKE_SUDO)
    sudo.chmod(0o755)
    return home


def _results(requests: list[dict]) -> list[str]:
    return [re.sub(r"bash: line \d+:", "bash: line N:", str(m["content"]))
            for m in requests[-1]["messages"] if m.get("role") == "tool"]


@pytest.mark.platforms("linux")
@pytest.mark.skipif(not oneshot.available(), reason="main's tree is not on this machine")
def test_sudo_reads_the_configured_password_from_stdin_as_in_main(tmp_path: Path,
                                                                    monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HOME", str(_home(tmp_path)))

    def password(home: Path, _port: int) -> None:
        with (home / ".env").open("a") as env:
            env.write(f"SUDO_PASSWORD={PASSWORD}\n")

    main = oneshot.invoke("main", tmp_path, "go", STEPS, "approvals:\n  mode: off\n", configured=password)
    ours = oneshot.invoke("ours", tmp_path, "go", STEPS, "approvals:\n  mode: off\n", configured=password)
    assert main[0] == ours[0] == 0, (main, ours)
    theirs, mine = _results(main[2]), _results(ours[2])
    assert "ran-as-root" in theirs[0] and "one\\ntwo" in theirs[1] and "got inner" in theirs[3], theirs
    assert "piped data\\npiped data" in theirs[5] and "from a heredoc" in theirs[6], theirs
    assert mine == theirs
    assert PASSWORD not in json.dumps(ours[2])


@pytest.mark.platforms("linux")
@pytest.mark.skipif(not oneshot.available(), reason="main's tree is not on this machine")
def test_without_a_password_sudo_fails_with_mains_tip(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """`hermes -z` cannot ask for a password: sudo fails as written and the result names SUDO_PASSWORD
    (`main` `_handle_sudo_failure`, a single-query run)."""
    monkeypatch.setenv("HOME", str(_home(tmp_path)))
    steps = [{"tool_calls": [{"name": "terminal", "arguments": {"command": "sudo echo x"}}]}, {"text": "done"}]
    main = oneshot.invoke("main", tmp_path, "go", steps, "approvals:\n  mode: off\n")
    ours = oneshot.invoke("ours", tmp_path, "go", steps, "approvals:\n  mode: off\n")
    theirs, mine = _results(main[2]), _results(ours[2])
    assert "Add SUDO_PASSWORD to" in theirs[0], theirs
    assert [re.sub(r"to \S+/\.env", "to HOME/.env", t) for t in mine] == [
        re.sub(r"to \S+/\.env", "to HOME/.env", t) for t in theirs]


CORPUS = ["sudo apt update", "sudo apt update && sudo -u bob ls", "FOO=1 sudo x", "echo $(sudo y)", "env A=1 sudo z",
          "env -u X sudo z", "env -i PATH=/bin sudo z", "bash -c 'sudo q'", "/usr/bin/sudo k | sudo tee f", "(sudo a)",
          "echo sudo", "time sudo t", '"sudo" x', "sudo", "ls; sudo rm -rf /tmp/x\nsudo id", "x=1; sudo -E make",
          "sudoedit f", "$SUDO ls", "su\\do ls", "sudo -n true || sudo -v", "a & sudo b", "echo 'sudo x'",
          "cd /tmp && sudo ./install.sh --yes", "env -- sudo z", "nice sudo x", "x=$(sudo cat f) | sudo tee g"]
# Where `main`'s scanner misses a sudo that runs (after `{`, `if`, `while`, `!`) or rewrites one inside a heredoc's
# text: here the first runs with its password, the second stays data (REASONS row).
BETTER = {"{ sudo x; }": ("{ sudo -S -p '' x; }", 1),
          "if sudo x; then echo; fi": ("if sudo -S -p '' x; then echo; fi", 1),
          "while sudo x; do :; done": ("while sudo -S -p '' x; do :; done", 1),
          "! sudo x": ("! sudo -S -p '' x", 1),
          "sudo cat <<EOF\nsudo\nEOF": ("sudo -S -p '' cat <<EOF\nsudo\nEOF", 1)}
MAIN = """
import json, sys
from terminal_backends.sudo import _rewrite_real_sudo_invocations
print(json.dumps([list(_rewrite_real_sudo_invocations(c)) for c in json.load(sys.stdin)]))
"""


@requires_baseline
def test_the_same_sudo_words_are_rewritten_as_in_main() -> None:
    theirs = run_baseline(MAIN, CORPUS + list(BETTER))
    assert [list(rewrite(c)) for c in CORPUS] == theirs[:len(CORPUS)]
    assert {c: rewrite(c) for c in BETTER} == BETTER
    assert all(count < BETTER[c][1] or text != BETTER[c][0] for c, (text, count) in zip(BETTER, theirs[len(CORPUS):],
                                                                                       strict=True))


ASKPASS_CORPUS = ["printf x | sudo tee f", "sudo tee f <<EOF\nx\nEOF", "sudo a && sudo b", "env A=1 sudo z < in",
                  "/usr/bin/sudo k | sudo tee g", "sudo -u bob cat", "sudo -S cat", "sudo -nS cat", "sudo -u S cat",
                  "sudo --askpass cat", "sudo -p S cat", "sudo a &", "(sudo a) & wait", "x=$(sudo id)", "echo none"]
ASKPASS_MAIN = """
import json, sys
from terminal_backends.sudo import _rewrite_real_sudo_invocations
from terminal_backends.sudo_askpass import (SUDO_ASKPASS_TIMEOUT_TOKEN, build_prologue, has_background_sudo,
                                            has_own_stdin_or_askpass, sudo_command_words)
def form(c):
    marked, n = _rewrite_real_sudo_invocations(c, askpass=True)
    if not n or has_own_stdin_or_askpass(c) or (words := sudo_command_words(c)) is None:
        return None
    return build_prologue(n, SUDO_ASKPASS_TIMEOUT_TOKEN, has_background_sudo(c), sudo_words=words) + marked
print(json.dumps([form(c) for c in json.load(sys.stdin)]))
"""


@requires_baseline
def test_the_askpass_form_is_mains_byte_for_byte() -> None:
    """A sudo fed its own input gets `main`'s askpass prologue and marks (sudo_askpass.py), the same shell text; one
    that brings its own -S / -A, or none at all, keeps the stdin form."""
    from hermes.tools.exec.sudo import _askpass

    assert [_askpass(c) for c in ASKPASS_CORPUS] == run_baseline(ASKPASS_MAIN, ASKPASS_CORPUS)
