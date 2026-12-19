"""`/save [json|md|html] [filename] [redact]` on the terminal UI and the desktop, as `main`'s terminal UI does it
against its gateway (ui-tui core.ts `save` + `session.export`, gateway/session_tui_ops.py): bare `/save` is JSON; a
typed filename is read from the conversation's folder, none is `<home>/sessions/saved/hermes_session_<id>.<fmt>`;
the words are the terminal UI's (`slashCmd.core.save.*`). The formats are `hermes.services.session_save`'s. Here
the server writes the file, so a desktop attached to a remote server saves on that machine (main's client writes
it): a `sessions.export` for the client to write is not built.

A chat's `/save <format> [filename] [redact]` is `main`'s gateway `_handle_save_command`: bare is the usage, the
export goes to the chat as a document named as typed (its folders dropped: a chat names no path on this machine)
ahead of "Export complete.", from a copy of its own that is removed once sent.
"""

import contextlib
import os
import tempfile
from pathlib import Path
from typing import Protocol

from hermes.core.config.views import SessionsSection
from hermes.core.paths import expand_user
from hermes.services.session_save import USAGE, Refused, default_name, parse, redacted, render, saved
from hermes.slash.reply import Call, Host, Reply, Tone
from hermes.store.session_export import Record, TooLarge, export_limit


class Saves(Host, Protocol):
    def session_record(self, limit: int = 0) -> Record | None:
        """The conversation's export record (`hermes.store.session_export.record`), None when nothing is stored;
        `TooLarge` past *limit* stored messages (0: no limit)."""
        ...

    def workdir(self) -> Path:
        """The conversation's folder: where a typed relative filename is read from."""
        ...


def save_app(call: Call[Saves]) -> Reply:
    host = call.host
    found = parse(call.args, default_format="json")
    if isinstance(found, Refused):
        return Reply.say(f"failed to save: {found.reason}", tone=Tone.ERROR)
    # A JSON snapshot carries every stored row and is built in memory: capped as `hermes sessions export` is
    # (`main`'s `load_save_snapshot`); a transcript is not.
    limit = export_limit(SessionsSection.of(host.config).max_export_messages)
    try:
        record = host.session_record(limit if found.format == "json" else 0)
    except TooLarge as error:
        return Reply.say(f"failed to save: {error}", tone=Tone.ERROR)
    if record is None or not record["messages"]:
        return Reply.say("no conversation yet")
    written = redacted(saved(record)) if found.redact else saved(record)
    if found.filename:
        path = Path(expand_user(found.filename, host.environ))
        path = path if path.is_absolute() else host.workdir() / path
    else:
        path = host.home.path / "sessions" / "saved" / default_name(record["id"], found.format)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(render(written, found.format), encoding="utf-8")
    except OSError as error:
        return Reply.say(f"failed to save: {error}", tone=Tone.ERROR)
    return Reply.say(f"conversation saved to: {path}")


class ChatSaves(Saves, Protocol):
    def send_document(self, path: Path, caption: str) -> bool:
        """Send *path*, alone in a folder of its own, to the chat as a document ahead of the reply; the folder is
        removed once sent. False when this chat cannot be sent a file."""
        ...


def save_chat(call: Call[ChatSaves]) -> Reply:
    host, t = call.host, call.host.strings
    found = parse(call.args)
    if isinstance(found, Refused):
        return Reply.say(USAGE if found.reason is None else f"{found.reason}\n\n{USAGE}")
    limit = export_limit(SessionsSection.of(host.config).max_export_messages)
    try:
        record = host.session_record(limit if found.format == "json" else 0)
    except TooLarge as error:
        return Reply.say(str(error))
    if record is None:
        return Reply.say(t("gateway.save.no_messages", session_id=host.session_id or ""))
    filename = os.path.basename(found.filename or "") or default_name(record["id"], found.format)
    written = redacted(saved(record)) if found.redact else saved(record)
    folder = Path(tempfile.mkdtemp(prefix="hermes_save_"))
    path = folder / filename
    try:
        path.write_text(render(written, found.format), encoding="utf-8")
        sent = host.send_document(path, t("gateway.save.caption", filename=filename))
    except OSError as error:
        sent, failed = False, t("gateway.save.failed", error=error)
    else:
        failed = None if sent else t("gateway.save.no_adapter")
    if not sent:   # the copy and its folder go; a typed "." or ".." names the folder itself (main: is a directory)
        with contextlib.suppress(OSError):
            if filename not in (".", ".."):
                path.unlink(missing_ok=True)
            folder.rmdir()
    return Reply.say(failed or t("gateway.save.complete"))
