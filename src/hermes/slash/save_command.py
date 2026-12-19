"""`/save [json|md|html] [filename] [redact]` on the terminal UI and the desktop, as `main`'s terminal UI does it
against its gateway (ui-tui core.ts `save` + `session.export`, gateway/session_tui_ops.py): bare `/save` is JSON; a
typed filename is read from the conversation's folder, none is `<home>/sessions/saved/hermes_session_<id>.<fmt>`;
the words are the terminal UI's (`slashCmd.core.save.*`). The formats are `hermes.services.session_save`'s. Here
the server writes the file, so a desktop attached to a remote server saves on that machine (main's client writes
it): a `sessions.export` for the client to write is not built. A chat's `/save` sends the file as a document:
not built (`Say` carries no file yet).
"""

from pathlib import Path
from typing import Any, Protocol

from hermes.core.paths import expand_user
from hermes.services.session_save import Refused, default_name, parse, redacted, render, saved
from hermes.slash.reply import Call, Host, Reply, Tone


class Saves(Host, Protocol):
    def session_record(self) -> dict[str, Any] | None:
        """The conversation's export record (`hermes.store.session_export.record`), None when nothing is stored."""
        ...

    def workdir(self) -> Path:
        """The conversation's folder: where a typed relative filename is read from."""
        ...


def save_app(call: Call[Saves]) -> Reply:
    host = call.host
    found = parse(call.args, default_format="json")
    if isinstance(found, Refused):
        return Reply.say(f"failed to save: {found.reason}", tone=Tone.ERROR)
    record = host.session_record()
    if record is None or not record["messages"]:
        return Reply.say("no conversation yet")
    record = saved(record)
    if found.redact:
        record = redacted(record)
    if found.filename:
        path = Path(expand_user(found.filename, host.environ))
        path = path if path.is_absolute() else host.workdir() / path
    else:
        path = host.home.path / "sessions" / "saved" / default_name(str(record["id"]), found.format)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(render(record, found.format), encoding="utf-8")
    except OSError as error:
        return Reply.say(f"failed to save: {error}", tone=Tone.ERROR)
    return Reply.say(f"conversation saved to: {path}")
