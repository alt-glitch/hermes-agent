"""The safety net under the bridge: `main`'s launcher started on this tree.

`main`'s launcher (`<checkout>/.hermes/bin/hermes`, and `hermes-acp` beside it) runs the store
Python on an inline script that puts the checkout on `sys.path` and imports `hermes_bootstrap`
before anything else. While that launcher is still in place over this tree (the bridge was
killed, or the machine stopped mid-update), the import lands in this tree's root
`hermes_bootstrap.py`, which calls `hand_over`: install this tree the way the bridge does, then
replace the process with the new launcher, carrying the arguments over. It never returns.
"""

from __future__ import annotations

import os
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path

from hermes.services.update.checkout import Say, Tree, current_python

_GUARD = "HERMES_BRIDGE_HANDOVER"


def arguments(orig_argv: Sequence[str]) -> list[str]:
    """The `hermes` arguments `main`'s launcher was given, mapped onto this tree's commands.

    `main`'s launchers run `python -I -c CODE ARGS...`; CODE names the entry point: `hermes-acp`'s
    imports `acp_adapter`, `hermes-agent` passes `--run-module run_agent`.
    """
    argv = list(orig_argv)
    code = argv[argv.index("-c") + 1] if "-c" in argv[:-1] else ""
    rest = argv[argv.index("-c") + 2 :] if code else argv[1:]
    if "acp_adapter" in code:
        return ["acp", *rest]
    if rest[:1] == ["--run-module"]:
        return rest[2:]  # `hermes-agent` (main's run_agent CLI): the chat with the same arguments
    return rest


def hand_over(root: Path, orig_argv: Sequence[str], environ: Mapping[str, str], say: Say) -> None:
    tree = Tree(root)
    if environ.get(_GUARD):
        say(
            "hermes: the new launcher did not start; run `hermes pm install` from "
            f"{root} with PYTHONPATH=src to repair it."
        )
        raise SystemExit(1)
    if not tree.launcher_is_new():
        say("Finishing the update to the new Hermes (one time)…")
        outcome = tree.install(current_python(), environ, say)
        if not outcome.ok or not tree.launcher_is_new():
            say(f"✗ Could not finish the update: {outcome.detail}")
            say(f"  Retry with network access: cd {root} && PYTHONPATH=src {current_python()} -m pm install")
            raise SystemExit(1)
    launcher = str(tree.launcher)
    os.execve(launcher, [launcher, *arguments(orig_argv)], {**environ, _GUARD: "1"})


def main(root: Path) -> None:
    hand_over(root, sys.orig_argv, os.environ, lambda line: print(line, flush=True))
