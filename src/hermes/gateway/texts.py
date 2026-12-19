"""Gateway delivery notices, approval prompts and accepted text replies."""

from collections.abc import Sequence
from typing import TYPE_CHECKING

from hermes.gateway.types import Button, Buttons, Choice, Decision, OutApproval, Resolution

if TYPE_CHECKING:
    from hermes.core.i18n import Strings
    from hermes.rpc.types import ApprovalPrompt

RESTARTED = "♻ Gateway restarted successfully. Your session continues."           # gateway.notify.restarted
ONLINE = "♻️ Gateway online — Hermes is back and ready."                          # gateway.notify.online
SHUTTING_DOWN = ("⚠️ Hermes is shutting down — your current task will be interrupted. When it is back online, send "
                 "any message and I'll try to pick up where we left off.")
RESTARTING_NOTICE = ("⚠️ Hermes is restarting — your current task will be interrupted. Send any message after the "
                     "restart and I'll try to resume where you left off.")
NO_HOME = ("📬 No home channel is set for {platform}. A home channel is where Hermes delivers cron job results and "
           "cross-platform messages.\n\nType {sethome_cmd} to make this chat your home channel, or ignore to skip.")
QUEUED = "⏳ Queued for the next turn. I'll respond once the current task finishes."   # busy.queued_*
STEERED = "⏩ Steered into current run. Your message arrives after the next tool call."  # busy.steered_*
REDIRECTED = "↪ Redirected current run. I'll adjust using your correction."   # busy.redirected_*
INTERRUPTING = "⚡ Interrupting current task. I'll respond to your message shortly."     # busy.interrupting_*
# `main`'s one-time hint appended to the first busy acknowledgement a profile ever sends (`agent/onboarding.py`
# `_BUSY_INPUT_HINTS_GATEWAY`, latched as `onboarding.seen.busy_input_prompt` in config.yaml), by what the
# message did.
BUSY_TIPS = {
    "queue": ("💡 First-time tip — I queued your message instead of interrupting. Send `/busy interrupt` to make new "
              "messages stop the current task immediately, or `/busy status` to check. This notice won't appear "
              "again."),
    "steer": ("💡 First-time tip — I steered your message into the current run; it will arrive after the next tool "
              "call instead of interrupting. Send `/busy interrupt` or `/busy queue` to change this, or `/busy "
              "status` to check. This notice won't appear again."),
    "redirect": ("💡 First-time tip — I redirected the current run using your message. Completed work stays in "
                 "context, and `/stop` still cancels the task. Send `/busy queue` to wait for a separate turn, or "
                 "`/busy status` to check. This notice won't appear again."),
    "interrupt": ("💡 First-time tip — I just interrupted my current task to answer you. Send `/busy queue` to queue "
                  "follow-ups for after the current task instead, `/busy steer` to inject them mid-run without "
                  "interrupting, or `/busy status` to check. This notice won't appear again."),
}
STEER_QUEUED = "⏩ Steer queued into current run — arrives after the next tool call: '{preview}'"
INVALID_SESSION = ("This chat has an invalid session ID. Your message was not processed. "
                   "Ask the gateway administrator to repair the chat route, then resend it.")
BUSY_ELSEWHERE = ("⏳ Another turn is still running on this session. To protect the transcript, this message was "
                  "not processed. Wait for the active turn to finish, then resend it.")  # busy.another_turn_running
EMPTY_REPLY = ("⚠️ Processing completed but no response was generated. This may be a transient error — try "
               "sending your message again.")                                     # gateway.errors.no_response
GENERIC_FAILED = ("⚠️ Something went wrong and I couldn't finish this reply. Use /retry to try again, or /new to "
                  "start a fresh conversation. Technical details are in the gateway log (`hermes logs`).")
PROVIDER_FAILED = ("⚠️ The AI model service kept failing. Use /retry to try again, or /model to switch models. "
                   "Details are in the gateway log (`hermes logs`).")
DELIVERY_FAILED = ("⚠️ Message delivery failed after multiple attempts. Please try again — your request was "
                   "processed but the response could not be sent.")
MEDIA_FAILED = "⚠️ Couldn't deliver the {kind} attachment."                     # gateway.errors.media_*
SECRET_UNAVAILABLE = "🔒 This step needs a secret, which can only be entered in the Hermes app or terminal."
CLARIFY_SKIP = 'Reply "skip" to skip this question.'
APPROVAL_EXPIRED = "⌛ Approval expired"                                          # platform.telegram.approval
APPROVED = "✅ Command approved. The agent is resuming..."
DENIED = "❌ Command denied."
PAIRING_CODE = ("Hi! I don't recognize you yet, so I can't reply until the person running this bot approves you.\n\n"
                "Your pairing code: `{code}` (valid for 1 hour)\n\nIf you run this bot, open a terminal and run: "
                "`{approve_cmd}`. Otherwise send that command to the bot owner. After approval, send your message "
                "again.")                                                         # gateway.pairing.code_reply
PAIRING_LIMITED = "Too many pairing requests right now. Wait a few minutes, then send your message again."
DECLINE = "Hi! I'm a personal assistant and can only chat with my owner, so I can't help you directly. Sorry!"

APPROVE_WORDS = frozenset({"approve", "yes", "ok", "okay", "confirm", "y", "👍"})
DENY_WORDS = frozenset({"deny", "no", "reject", "cancel", "n", "👎"})
ALWAYS_WORDS = frozenset({"always", "approve always", "always approve"})
SESSION_WORDS = frozenset({"session", "approve session", "session approve"})


def turn_failed(error: str | None) -> str:
    """The reply to a turn that failed: a model error gets the provider text, anything else the
    generic one (the error itself is in the log)."""
    return PROVIDER_FAILED if error and "model" in error.lower() else GENERIC_FAILED


def approval_card(prompt: ApprovalPrompt, labels: Strings, prefix: str) -> str:
    """The same choices as a button card, using this platform's command prefix."""
    body = labels("gateway.exec_approval.text_body", heading=f"⚠️ **{labels('gateway.exec_approval.header')}**",
                  command=prompt.detail, reason_label=labels("gateway.exec_approval.reason_label"),
                  reason=prompt.title or labels("gateway.exec_approval.default_reason"))
    choices = [labels(f"gateway.exec_approval.text_choice_{choice}", prefix=prefix) for choice in prompt.choices]
    if len(choices) < 2:
        return body + "".join(choices)
    return (body + labels("gateway.exec_approval.text_choice_joiner").join(choices[:-1])
            + labels("gateway.exec_approval.text_choice_last", choice=choices[-1]))


def approval_window(seconds: float, labels: Strings) -> str:
    """`main`'s one wording of an approval's time limit (`approval/context.py` `format_approval_window`): 300 ->
    "5 minutes", 90 -> "90 seconds", 7200 -> "2 hours"."""
    whole = max(round(seconds), 0)
    count, unit = ((whole // 3600, "hour") if whole and whole % 3600 == 0 else
                   (whole // 60, "minute") if whole and whole % 60 == 0 else (whole, "second"))
    return labels(f"approval.window.{unit}_{'one' if count == 1 else 'other'}", count=count)


def approval_choices(prompt_id: str, decisions: Sequence[str], labels: Strings) -> tuple[Choice, ...]:
    """The answers an approval card offers, each with the gateway's button: `main`'s base wording
    (`gateway.exec_approval.action_*`: Allow Once, Allow Session, Always Allow, Deny) and the data a press
    brings back (`ea:<decision>:<prompt>`)."""
    offered = [Decision(d) for d in decisions if d in Decision.__members__.values()]
    return tuple(Choice(d, Button(labels(f"gateway.exec_approval.action_{d.value}"), f"ea:{d.value}:{prompt_id}"))
                 for d in offered)


def approval_rows(choices: Sequence[Choice]) -> Buttons:
    """The choices' buttons two to a row (`main`'s Telegram layout, the gateway's for any other adapter)."""
    row = [choice.button for choice in choices]
    return tuple(tuple(row[i:i + 2]) for i in range(0, len(row), 2))


def approval_parts(command: str, reason: str, window: str | None,
                   choices: tuple[Choice, ...] = ()) -> OutApproval:
    """The approval card's words (`main`'s `gateway.exec_approval.*`) and its choices, for an adapter that
    draws the card itself; *window* is how long the approval waits (`approval_window`; None: it does not
    expire)."""
    return OutApproval("Hermes wants to run a command that needs your OK", command, "Why it was flagged",
                       reason or "dangerous command",
                       f"If you don't answer within {window} it will NOT run." if window else None, choices)


def approval_buttons_card(command: str, reason: str, window: str | None) -> str:
    """The approval card where the platform has buttons (`main`'s Telegram card, as Markdown)."""
    parts = approval_parts(command, reason, window)
    card = (f"⚠️ **{parts.header}**\n\n```\n{parts.command}\n```\n\n"
            f"{parts.reason_label}: {parts.reason[:500]}")
    return card + (f"\n\n{parts.deadline}" if parts.deadline else "")


def resolution_line(resolution: Resolution, labels: Strings) -> str:
    """What a pressed card says it came to (`main`'s Telegram words: `platform.telegram.approval.resolved_*` "by"
    the presser's first name; a card no longer waiting: `expired_detail`)."""
    if resolution.decision is None:
        return labels("platform.telegram.approval.expired_detail",
                      label=labels("platform.telegram.approval.expired"))
    return labels("platform.telegram.approval.resolved_by_user",
                  label=labels(f"platform.telegram.approval.resolved_{resolution.decision.value}"),
                  user=resolution.by or labels("platform.telegram.user_fallback"))


def resolved_card(card: OutApproval, resolution: Resolution, labels: Strings) -> str:
    """A pressed card as Markdown (`main`'s Telegram `edit_keeping_prompt`): the card without its deadline line,
    then "— " and what it came to."""
    body = approval_buttons_card(card.command, card.reason, None)
    return f"{body}\n\n— {resolution_line(resolution, labels)}"


def clarify_card(question: str, choices: Sequence[str]) -> str:
    lines = [f"❓ {question}"]
    if choices:
        lines += [f"  {i}. {choice}" for i, choice in enumerate(choices, 1)]
        lines.append("Reply with the number, the option text, or your own answer.")
    lines.append(CLARIFY_SKIP)
    return "\n".join(lines)
