"""What the gateway says in a chat, in `main`'s words (`locales/en.yaml`, the `gateway.*` keys).

Each constant names its locale key; a translated locale replaces them once `display.language`
is read here (not yet: English only).
"""

import functools
from collections.abc import Sequence

from hermes.core.config import yaml
from hermes.core.i18n import LOCALES

STOPPED = "⚡ Stopped. You can continue this session."                          # gateway.stop.stopped
NO_ACTIVE = "No active task to stop."                                            # gateway.stop.no_active
RESET_EXISTING = "✨ Session reset! Starting fresh."                             # gateway.reset.header_default
RESET_NEW = "✨ New session started!"                                            # gateway.reset.header_new
RESET_TITLED = "✨ New session started: {title}"                                 # gateway.reset.header_titled
RESTARTING = ("♻ Restarting gateway. If you aren't notified within 60 seconds, restart from the console with "
              "`hermes gateway restart`.")                                         # gateway.restart.restarting
RESTARTED = "♻ Gateway restarted successfully. Your session continues."           # gateway.notify.restarted
ONLINE = "♻️ Gateway online — Hermes is back and ready."                          # gateway.notify.online
SHUTTING_DOWN = ("⚠️ Hermes is shutting down — your current task will be interrupted. When it is back online, send "
                 "any message and I'll try to pick up where we left off.")
RESTARTING_NOTICE = ("⚠️ Hermes is restarting — your current task will be interrupted. Send any message after the "
                     "restart and I'll try to resume where you left off.")
NO_HOME = ("📬 No home channel is set for {platform}. A home channel is where Hermes delivers cron job results and "
           "cross-platform messages.\n\nType {sethome_cmd} to make this chat your home channel, or ignore to skip.")
DESTRUCTIVE_OPTOUT = ("\n\n\u2139\ufe0f Future /clear, /new, /reset, and /undo will run without confirmation. "
                      "Re-enable via `approvals.destructive_slash_confirm: true` in config.yaml.")
DESTRUCTIVE_OPTOUT_FAILED = ("\n\n⚠️ Could not save that preference (config.yaml is not writable), so /clear, /new, "
                             "/reset, and /undo will ask again next time. To silence it permanently, set "
                             "`approvals.destructive_slash_confirm: false` in config.yaml.")
BUSY_STATUS = ("**Busy input mode: `{mode}`\nMessages while busy: _{behavior}_\nChange with `/busy queue`, `/busy "
               "steer`, or `/busy interrupt`.")
BUSY_UNKNOWN = "Unknown mode `{arg}`. Use `/busy queue`, `/busy steer`, or `/busy interrupt`."
BUSY_SAVE_FAILED = "Busy input mode could not be saved to config. Mode unchanged."
BUSY_SET = "Busy input mode set to **`{mode}`** (saved).\n_{behavior}_"
SETHOME_OK = ("✅ Home channel set to **{name}** (ID: {chat_id}).\nCron jobs and cross-platform messages will be "
              "delivered here.")
SETHOME_FAILED = "Failed to save home channel: {error}"
STATUS_HEADER = "📊 **Hermes Gateway Status**"
QUEUED = "⏳ Queued for the next turn. I'll respond once the current task finishes."   # busy.queued_*
STEERED = "⏩ Steered into current run. Your message arrives after the next tool call."  # busy.steered_*
REDIRECTED = "↪ Redirected current run. I'll adjust using your correction."   # busy.redirected_*
INTERRUPTING = "⚡ Interrupting current task. I'll respond to your message shortly."     # busy.interrupting_*
QUEUE_USAGE = "Usage: /queue <prompt>"                                           # gateway.queue.usage
QUEUED_CMD = "Queued for the next turn."                                         # gateway.queue.queued
STEER_USAGE = "Usage: /steer <prompt>  (no agent is running; sending as a normal message)"
STEER_QUEUED = "⏩ Steer queued into current run — arrives after the next tool call: '{preview}'"
UNKNOWN_COMMAND = ("Unknown command `/{command}`. Type /help to see what's available, or resend without the "
                   "leading slash to send as a regular message.")
SLASH_REJECTED = ("⏳ Agent is running — `/{command}` can't run mid-turn. Wait for the current response or "
                  "`/stop` first.")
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
NO_PENDING_APPROVE = "No pending command to approve."
NO_PENDING_DENY = "No pending command to deny."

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


def approval_card(command: str, reason: str) -> str:
    """gateway.approval.text_card: the text form of the approval prompt."""
    why = reason or "dangerous command"
    return ("⚠️ **Hermes wants to run a command that needs your OK**\n```\n" + command + "\n```\n"
            f"Why it was flagged: {why}\n\nReply `/approve` to run it once, `/approve session` to allow this pattern "
            "for the rest of this session, `/approve always` to allow it permanently, or `/deny` to cancel.\n")


def approval_buttons_card(command: str, reason: str) -> str:
    """The approval card where the platform has buttons (`main`'s Telegram card, as Markdown)."""
    why = (reason or "dangerous command")[:500]
    return ("⚠️ **Hermes wants to run a command that needs your OK**\n\n```\n" + command + "\n```\n\n"
            f"Why it was flagged: {why}\n\nIf you don't answer within 5 minutes it will NOT run.")


def clarify_card(question: str, choices: Sequence[str]) -> str:
    lines = [f"❓ {question}"]
    if choices:
        lines += [f"  {i}. {choice}" for i, choice in enumerate(choices, 1)]
        lines.append("Reply with the number, the option text, or your own answer.")
    lines.append(CLARIFY_SKIP)
    return "\n".join(lines)


def reset_tip() -> str:
    """`main`'s `/new` footer: one of the startup tips (`locales/en.yaml` `tips.tNNN`), at random."""
    import random

    tip = random.choice(_tips()) if _tips() else ""
    return f"\n✦ Tip: {tip}" if tip else ""


@functools.cache
def _tips() -> tuple[str, ...]:
    """The English tips, read once from the locale catalog shipped beside the package."""
    try:
        tips = yaml.parse((LOCALES / "en.yaml").read_text(encoding="utf-8")).get("tips")
    except (OSError, UnicodeDecodeError, yaml.YamlError):
        return ()
    return tuple(str(v) for v in tips.values()) if isinstance(tips, dict) else ()
