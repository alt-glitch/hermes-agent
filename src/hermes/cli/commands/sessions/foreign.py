"""Import a named or selected coding-agent log into this profile's CLI history."""

import os
import sys
from contextlib import closing
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING

from hermes.agent.conversation.foreign import LABELS, Conversation, ForeignSource, Log, discover
from hermes.store.foreign import import_history
from hermes.store.sessions import open_state

if TYPE_CHECKING:
    from collections.abc import Mapping

    from hermes.cli.context import Context
    from hermes.cli.table.sessions import SessionsImport


def _named(path: Path, source: ForeignSource | None) -> Log:
    if not path.is_file():
        raise ValueError(f"file not found: {path}")
    if source is None:
        if ".codex" in path.parts or path.name.startswith("rollout-"):
            source = "codex"
        elif ".claude" in path.parts or (path.suffix == ".jsonl" and "claude" in str(path)):
            source = "claude"
        else:
            raise ValueError("Cannot infer source from path; pass --from claude|codex.")
    return Log(source, path, path.stat())


def _pick(source: ForeignSource | None, environ: Mapping[str, str]) -> Log | None:
    choices: list[Log] = []
    for log in discover(source, environ):
        try:
            chat = log.read(limit=None)
        except (ValueError, OSError):
            continue
        if not choices:
            print("Foreign sessions (newest first):")
        choices.append(log)
        folder = f"  ({os.path.basename(chat.cwd.rstrip('/')) or chat.cwd})" if chat.cwd else ""
        date = datetime.fromtimestamp(log.info.st_mtime)
        print(f"  {len(choices):>2}. {date:%Y-%m-%d %H:%M}  [{LABELS[log.source]}] {chat.title[:60]}"
              f"{folder}  [{len(chat.turns)} turns]")
        if len(choices) == 25:
            break
    if not choices:
        where = LABELS[source] if source else "Claude Code or Codex CLI"
        print(f"No {where} sessions found on this machine.")
        return None
    if not sys.stdin.isatty():
        print("Non-interactive terminal — pass the file path directly:\n"
              "  hermes sessions import --from claude|codex <path>")
        return None
    try:
        choice = input(f"Import which session? [1-{len(choices)}, empty to cancel] ").strip()
    except (EOFError, KeyboardInterrupt):
        print()
        return None
    if not choice:
        return None
    try:
        index = int(choice)
    except ValueError:
        print(f"Not a number: {choice}")
        return None
    if not 1 <= index <= len(choices):
        print(f"Out of range: {index}")
        return None
    return choices[index - 1]


def _title(log: Log, chat: Conversation) -> str:
    line = chat.turns[0].content.splitlines()[0].strip() or log.path.stem
    if len(line) > 60:
        line = line[:59] + "…"
    return f"Imported from {LABELS[log.source]}: {line}"


def main(ctx: Context[SessionsImport]) -> int:
    source = ctx.args.from_source
    try:
        log = _named(Path(ctx.args.path).expanduser(), source) if ctx.args.path else _pick(source, ctx.environ)
        if log is None:
            return 1
        chat = log.read(limit=None)
        with closing(open_state(ctx.home.path)) as db:
            result = import_history(db, messages=chat.records(), profile=ctx.home.profile.name,
                                    title=_title(log, chat), cwd=chat.directory(), origin=None)
    except (OSError, ValueError) as error:
        print(f"Error: {error}")
        return 1
    print(f"✓ Imported {LABELS[log.source]} session as {result.session}")
    print(f"  Continue it with:  hermes --resume {result.session}")
    return 0
