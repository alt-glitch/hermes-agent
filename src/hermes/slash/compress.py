"""`/compress [focus]` (alias `/compact`): summarize the conversation's older rows now, whatever the
automatic gates say, and say what changed in `main`'s words (`agent/manual_compression_feedback.py`
`summarize_manual_compression`): the terminal UI and desktop as `main`'s terminal UI prints the
summary (`✓ headline`, then the token line and any note), a chat as `main`'s gateway does (`🗜️`,
the focus, the token line, the note, then why a summary failed).

The arguments are parsed as every surface of `main` parses them (`hermes_cli/partial_compress.py`):
`--preview`/`--dry-run` and `--aggressive` anywhere, then `here [N]` / `up to here [N]` /
`--keep N` for the boundary-aware form, else a focus topic. `--aggressive` is refused as `main`
refuses it; the preview and the boundary-aware form are not in this build yet (the agent's
compaction summarizes the whole conversation).
"""

from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol

from hermes.core.redact import Mode, Redactor
from hermes.slash.dispatch import not_built
from hermes.slash.reply import Call, Host, Reply, Tone
from hermes.slash.session import app_busy

if TYPE_CHECKING:
    from hermes.agent import CompactionReport

AGGRESSIVE_UNSUPPORTED = ("--aggressive is not supported; use '/compress here [N]' to keep only recent exchanges, "
                          "or /undo to drop turns.")
_DATA_POLICY = ("The compression model may train on your data, and this chat holds a connected-app result, so "
                "nothing was summarized. Set a no-training model for compression (auxiliary.compression.model), "
                "or start a new chat with /new.")
_MIN_MESSAGES = 4


class Compacts(Host, Protocol):
    def compress(self, focus: str | None) -> CompactionReport:
        """Compact the conversation now. Raises ValueError with the words to show (a turn is running,
        the run is read-only, a memory checkpoint is required...)."""
        ...


@dataclass(frozen=True, slots=True)
class Request:
    preview: bool
    aggressive: bool
    partial: bool
    focus: str | None


def parse(raw: str) -> Request:
    """`main`'s `extract_compress_flags`, then `parse_partial_compress_args`."""
    kept, preview, aggressive = [], False, False
    for token in raw.split():
        low = token.lower()
        if low in ("--preview", "--dry-run", "--dryrun"):
            preview = True
        elif low == "--aggressive":
            aggressive = True
        else:
            kept.append(token)
    text = " ".join(kept).strip()
    lowered = text.lower()
    if lowered.startswith("up to here"):
        lowered = lowered[len("up to "):]
    head = lowered.split()[0] if lowered.split() else ""
    tokens = lowered.split()
    partial = head == "here" or (head in ("--keep", "-k") and len(tokens) >= 2) or head.startswith("--keep=")
    return Request(preview, aggressive, partial, None if partial or not text else text)


@dataclass(frozen=True, slots=True)
class Summary:
    noop: bool
    headline: str
    token_line: str
    note: str


def summary(report: CompactionReport) -> Summary:
    """`main`'s `summarize_manual_compression`, from what the compaction reports."""
    before, after = report.rows_before, report.rows_after
    # main's `noop` is "the history did not change": nothing to do, a refusal, an aborted summary.
    noop, note = report.outcome not in ("compacted", "fallback"), ""
    reason = report.error.strip()
    if report.outcome == "grew":
        headline = f"Compression refused (summary would grow the conversation): {before} messages preserved"
        note = "The generated summary was larger than what it would replace; no messages were removed."
    elif report.outcome == "aborted" and "data_policy_denied" in reason:
        headline, note, reason = f"Compression skipped: {before} messages preserved", _DATA_POLICY, ""
    elif report.outcome == "aborted":
        headline = f"Compression aborted: {before} messages preserved"
        note = "Summary generation failed; no messages were removed."
    elif report.outcome == "fallback":
        headline = f"Compressed with fallback: {before} → {after} messages"
        note = ("Summary generation failed; Hermes used limited fallback context "
                f"and removed {max(before - after, 0)} message(s).")
    elif report.outcome == "nothing":
        headline = f"No changes from compression: {before} messages"
    else:
        headline = f"Compressed: {before} → {after} messages"
        if after < before and report.tokens_after > report.tokens_before:
            note = ("Note: fewer messages can still raise this estimate when "
                    "compression rewrites the transcript into denser summaries.")
    if (noop and report.tokens_after == report.tokens_before) or report.outcome == "grew":
        token_line = f"Approx request size: ~{report.tokens_before:,} tokens (unchanged)"
    else:
        token_line = f"Approx request size: ~{report.tokens_before:,} → ~{report.tokens_after:,} tokens"
    if reason and report.outcome in ("aborted", "fallback"):
        note = f"{note} Reason: {_redacted(reason)}"
    return Summary(noop, headline, token_line, note)


def _redacted(text: str) -> str:
    """Provider error text crosses into the chat: always redacted, whatever the profile's setting."""
    return str(Redactor().redact(text, Mode(force=True)))


def _refused(call: Call[Compacts], request: Request, aggressive: str) -> Reply | None:
    if request.aggressive and not request.preview:
        return Reply.say(aggressive)
    if request.preview:
        return not_built("compress --preview")
    if request.partial:
        return not_built("compress here")
    return None


def compress_app(call: Call[Compacts]) -> Reply:
    """In the terminal UI and the desktop: `main`'s terminal UI lines for the compaction it ran."""
    request = parse(call.args)
    if (refused := _refused(call, request, AGGRESSIVE_UNSUPPORTED)) is not None:
        return refused
    if call.host.session_id is None:
        return Reply.say("no active session for /compress", tone=Tone.ERROR)
    if call.host.busy:
        return Reply.say(app_busy("compress"), tone=Tone.ERROR)
    try:
        found = summary(call.host.compress(request.focus))
    except ValueError as error:
        return Reply.say(str(error), tone=Tone.ERROR)
    lines = [("" if found.noop else "✓ ") + found.headline, f"  {found.token_line}"]
    return Reply.say(*lines, *([f"  {found.note}"] if found.note else []))


def compress_chat(call: Call[Compacts]) -> Reply:
    """In a chat: `main`'s gateway lines (`_manual_compression_reply_lines`)."""
    t, request = call.host.strings, parse(call.args)
    if len([row for row in call.host.messages() if row.get("role") != "system"]) < _MIN_MESSAGES:
        return Reply.say(t("gateway.compress.not_enough"))
    if (refused := _refused(call, request, t("gateway.compress.aggressive_unsupported"))) is not None:
        return refused
    try:
        report = call.host.compress(request.focus)
    except ValueError as error:
        return Reply.say(t("gateway.compress.failed", error=error))
    found = summary(report)
    lines = [f"🗜️ {found.headline}"]
    if request.focus:
        lines.append(t("gateway.compress.focus_line", topic=request.focus))
    lines.append(found.token_line)
    if found.note:
        lines.append(found.note)
    if report.outcome == "aborted":
        error = _redacted(report.error) if report.error else t("gateway.shared.unknown_error")
        lines.append(t("gateway.compress.aborted", error=error))
    return Reply.say(*lines)
