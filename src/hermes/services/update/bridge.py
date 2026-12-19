"""The first update of a `main` install: `main`'s updater has moved the checkout to this tree.

`main`'s `hermes update` fetches, fast-forwards the checkout, then runs the new tree's
`hermes_cli/update_completion.py REQUEST RESULT` by path, with its store Python under `-I -S`, and
believes the RESULT file. That script lands here. From this point on the user's `hermes` is
whatever this function leaves behind, so it ends in exactly one of two states:

- the new tree installed (its own `pm install`, the step a fresh install runs) and its launcher
  answering, `main`'s files left for `pm gc` (its venv is still there until then); or
- the checkout back on the commit `main` ran, `main`'s pm records and launchers put back as they
  were, `main`'s launcher answering, and a message saying why and that nothing else changed.

Standard library only, plus `pm` from this tree's `src/` (itself standard library only).
"""

import json
import os
import shutil
import sys
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any, NamedTuple

from hermes.services.update.checkout import Outcome, Say, Tree, current_python, restart_gateway

#: A completion result's schema, as `main`'s parent checks it (`hermes_cli/update_completion.py`).
_RESULT_SCHEMA = 1
#: The install directory's records `main`'s pm reads, which this tree's pm converts and removes.
_STATE_DIRS = ("inputs", "locks", "bootstrap")


class Request(NamedTuple):
    """What `main`'s updater hands its completion (only the fields this side uses)."""

    root: Path
    home: Path
    update_id: str
    receipt: dict[str, Any]
    previous: str | None
    previous_version: str
    gateway_mode: bool
    restart_gateway: bool
    #: The pre-update snapshots `main`'s updater took: `{"snapshot": ID | None, "siblings": {NAME: ID}}`.
    snapshots: dict[str, object]

    @classmethod
    def parse(cls, data: Mapping[str, Any]) -> Request:
        receipt = data["receipt"]
        plan = data.get("plan") or {}
        previous = plan.get("expected_sha") if isinstance(plan, dict) else None
        return cls(
            root=Path(data["source"]),
            home=Path(data["home"]),
            update_id=str(receipt["update_id"]),
            receipt=dict(receipt),
            previous=previous if isinstance(previous, str) else None,
            previous_version=str(data.get("pre_update_version") or "the previous version"),
            gateway_mode=bool(data.get("gateway_mode")),
            restart_gateway=not data.get("no_gateway_restart"),
            snapshots={"snapshot": snapshot if isinstance(snapshot := data.get("snapshot_id"), str) else None,
                       "siblings": siblings if isinstance(siblings := data.get("sibling_snapshots"), dict) else {}},
        )


class Saved(NamedTuple):
    """Copies of `main`'s records this tree's `pm install` rewrites, to put back on failure."""

    directory: Path
    pairs: tuple[tuple[Path, Path], ...]  # (original, copy)

    @classmethod
    def take(cls, request: Request, environ: Mapping[str, str]) -> Saved:
        from pm import Layout

        layout = Layout.resolve(environ, checkout=request.root)
        directory = request.home / "cache" / "update-bridge" / request.update_id
        if directory.exists():
            shutil.rmtree(directory)
        directory.mkdir(parents=True)
        originals = [layout.store / "facts.json", request.root / ".hermes"]
        if layout.state.is_dir():
            originals += [p for p in layout.state.iterdir() if p.is_file() or p.name in _STATE_DIRS]
            runtime = layout.state / "pm-runtime"
            originals += [p for p in runtime.iterdir() if p.is_file()] if runtime.is_dir() else []
        pairs = []
        for index, original in enumerate(originals):
            if not original.exists():
                continue
            copy = directory / f"{index}-{original.name}"
            if original.is_dir():
                shutil.copytree(original, copy, symlinks=True)
            else:
                shutil.copy2(original, copy)
            pairs.append((original, copy))
        return cls(directory, tuple(pairs))

    def restore(self) -> None:
        for original, copy in self.pairs:
            if original.is_dir() and not original.is_symlink():
                shutil.rmtree(original)
            elif original.exists() or original.is_symlink():
                original.unlink()
            original.parent.mkdir(parents=True, exist_ok=True)
            if copy.is_dir():
                shutil.copytree(copy, original, symlinks=True)
            else:
                shutil.copy2(copy, original)

    def discard(self) -> None:
        shutil.rmtree(self.directory, ignore_errors=True)


def complete_from_main(request_path: Path, result_path: Path, environ: Mapping[str, str], say: Say) -> int:
    request = Request.parse(json.loads(request_path.read_text(encoding="utf-8-sig")))
    tree = Tree(request.root)
    say("")
    say("→ This update moves Hermes to its new codebase. Installing it (one time)…")
    try:
        saved = Saved.take(request, environ)
    except OSError as error:
        return _finish(
            request,
            result_path,
            Outcome(False, f"could not save the current install: {error}"),
            say,
            rolled_back=_roll_back(tree, request, None, environ, say),
        )
    installed = tree.install(current_python(), environ, say)
    if installed.ok:
        installed = tree.answers(environ)
    if installed.ok and not tree.launcher_is_new():
        installed = Outcome(False, "the installer did not publish the new launcher")
    if installed.ok:
        saved.discard()
        # What main's completion does once its code moved (state.db guard, every profile's config, the Relay
        # migration, the safety nets against main's own snapshots), by the new code before it reads the enabled
        # plugins and the gateway restarts (a home main left at its own schema has no config step due).
        tree.complete_from_main(request.home, request.snapshots, environ, say)
        prepared = tree.prepare_plugins(request.home, environ, say)  # main's enabled plugins, before the restart
        if not prepared.ok:
            say(f"  ⚠ {prepared.detail}")
        # A chat `/update` (gateway_mode): `main`'s gateway is the caller and restarts itself afterwards.
        if request.restart_gateway and not request.gateway_mode:
            restarted = restart_gateway(tree.launcher, request.home, environ)
            if restarted is not None:
                say(f"  {restarted.mark} {restarted.detail}")
        return _finish(request, result_path, installed, say, rolled_back=None)
    say(f"  ✗ {installed.detail}")
    return _finish(request, result_path, installed, say, rolled_back=_roll_back(tree, request, saved, environ, say))


def _roll_back(tree: Tree, request: Request, saved: Saved | None, environ: Mapping[str, str], say: Say) -> Outcome:
    """Put `main` back: its commit, its pm records and launchers; then check its `hermes` answers."""
    say("→ Putting the previous version back…")
    previous = request.previous or _orig_head(tree)
    if previous is None:
        return Outcome(False, "the previous commit is unknown")
    moved = tree.git("reset", "--hard", "--quiet", previous)
    if moved.returncode != 0:
        return Outcome(False, f"git could not move the checkout back: {moved.stderr.strip()}")
    if saved is not None:
        try:
            saved.restore()
        except OSError as error:
            return Outcome(False, f"could not restore the previous launcher and records: {error}")
        saved.discard()
    return tree.answers(environ)


def _orig_head(tree: Tree) -> str | None:
    done = tree.git("rev-parse", "--verify", "ORIG_HEAD")
    return done.stdout.strip() if done.returncode == 0 else None


def _finish(request: Request, result_path: Path, outcome: Outcome, say: Say, rolled_back: Outcome | None) -> int:
    tree = Tree(request.root)
    if outcome.ok:
        say(f"✓ Hermes now runs the new codebase ({tree.short()}). Your chats, memories and settings are kept.")
        code = 0
    elif rolled_back is not None and rolled_back.ok:
        say("")
        say(f"✗ The update could not install the new version: {outcome.detail}")
        say(f"  Hermes is back on {request.previous_version}, as before this update; your home was not changed.")
        say("  Run `hermes update` again once the cause is fixed (often: a network connection).")
        code = 1
    else:
        why = rolled_back.detail if rolled_back is not None else "not attempted"
        say("")
        say(f"✗ The update could not install the new version: {outcome.detail}")
        say(f"  Going back to {request.previous_version} also failed: {why}")
        say(
            f"  To finish the update by hand: cd {request.root} && {current_python()} -m pm install"
            " (with PYTHONPATH=src)"
        )
        code = 1
    receipt = dict(request.receipt)
    receipt["steps"] = [
        *receipt.get("steps", []),
        {
            "name": "bridge",
            "ok": outcome.ok,
            "detail": outcome.detail,
            "at": _now(),
        },
    ]
    receipt["outcome"] = "success" if code == 0 else "failure"
    receipt["finished_at"] = _now()
    if code == 0 and request.gateway_mode:
        _write_atomic(request.home / ".update_exit_code", "0")
    _write_atomic(
        result_path,
        json.dumps(
            {
                "schema": _RESULT_SCHEMA,
                "update_id": request.update_id,
                "exit_code": code,
                "receipt": receipt,
                "windows_resume": None,
                "pm_receipt": None,
            }
        ),
    )
    return code


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime())


def _write_atomic(path: Path, text: str) -> None:
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(text, encoding="utf-8")
    os.replace(temporary, path)


def main(argv: list[str]) -> int:
    """`hermes_cli/update_completion.py REQUEST RESULT`, as `main`'s updater runs it."""
    if len(argv) != 2:
        print("usage: update_completion.py REQUEST RESULT", file=sys.stderr)
        return 2

    def say(line: str) -> None:
        print(line, flush=True)

    return complete_from_main(Path(argv[0]), Path(argv[1]), os.environ, say)
