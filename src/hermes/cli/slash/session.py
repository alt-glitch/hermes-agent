"""`/quit`, `/new`, `/clear`, `/redraw`, `/history`, `/title`, `/retry`, `/queue`, `/steer`, `/stop`:
the conversation itself. Each answers a `Reply`; the surface applies its effect."""

from __future__ import annotations

from hermes.cli.slash.reply import Call, Effect, Reply, Span, Tone

_PREVIEW = 80


def _preview(text: str) -> str:
    flat = " ".join(text.split())
    return flat if len(flat) <= _PREVIEW else flat[:_PREVIEW - 3] + "..."


def _indented(text: str, tone: Tone = Tone.PLAIN) -> Reply:
    return Reply(((Span("  "), Span(text, tone)),))


def quit_(call: Call) -> Reply:
    args = call.args.lower()
    if args in ("--delete", "-d"):
        return Reply(effect=Effect.EXIT, payload="delete")
    if args:
        return _indented(call.host.strings("cli.exit.unknown_argument", argument=call.args), Tone.DIM)
    return Reply(effect=Effect.EXIT)


def new(call: Call) -> Reply:
    return Reply(effect=Effect.NEW_SESSION, payload=call.args.strip())


def clear(call: Call) -> Reply:
    return Reply(effect=Effect.CLEAR)


def redraw(call: Call) -> Reply:
    return Reply(((Span("  "), Span(call.host.strings("cli.display.ui_redrawn"), Tone.DIM)),), Effect.REDRAW)


def history(call: Call) -> Reply:
    t = call.host.strings
    rows = [row for row in call.host.messages() if row.get("role") in ("user", "assistant") and row.get("content")]
    if not rows:
        return _indented(t("cli.history.empty"), Tone.DIM)
    lines = []
    for row in rows:
        who = t("cli.history.you") if row["role"] == "user" else t("cli.history.hermes")
        lines.append((Span(f"  {who}: ", Tone.ACCENT), Span(_preview(str(row["content"])))))
    return Reply(tuple(lines))


def title(call: Call) -> Reply:
    t = call.host.strings
    if not call.args:
        return _indented(t("cli.title.session_id", session_id=call.host.session_id or ""))
    return Reply(effect=Effect.SETTING, payload=f"title={call.args.strip()}")


def retry(call: Call) -> Reply:
    rows = call.host.messages()
    last = next((row for row in reversed(rows) if row.get("role") == "user"), None)
    if last is None:
        return _indented(call.host.strings("cli.retry.nothing"), Tone.DIM)
    return Reply(effect=Effect.SUBMIT, payload=str(last.get("content") or ""))


def queue(call: Call) -> Reply:
    if not call.args:
        return _indented(call.host.strings("cli.queue.usage_add"))
    return Reply(((Span("  "), Span(call.host.strings("cli.queue.queued", preview=_preview(call.args)))),),
                 Effect.QUEUE, call.args)


def steer(call: Call) -> Reply:
    t = call.host.strings
    if not call.args:
        return _indented(t("cli.steer.usage"))
    if call.host.busy:
        return Reply(((Span("  "), Span(t("cli.steer.queued", preview=_preview(call.args)))),),
                     Effect.STEER, call.args)
    return Reply(((Span("  "), Span(t("cli.steer.no_agent_queued", preview=_preview(call.args)))),),
                 Effect.QUEUE, call.args)


def stop(call: Call) -> Reply:
    return Reply(effect=Effect.INTERRUPT)
