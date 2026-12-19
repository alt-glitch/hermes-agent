"""A chat's display commands: `/verbose`, `main`'s gateway `_handle_verbose_command`.

`/verbose` sets how much tool activity this chat platform shows (`display.platforms.<platform>.tool_progress`,
read again for the next message). It is off for chats until the profile opts in (`display.tool_progress_command`);
bare, it moves to the next mode after the one in force (off, new, all, verbose, log), else it sets the one named.
The terminal UI's `/verbose` is the client's (`main`'s Ink: its detail sections).
"""

from typing import Protocol

from hermes.slash.config import current, save
from hermes.slash.reply import Call, Host, Reply

MODES = ("off", "new", "all", "verbose", "log")
TRUE_WORDS = frozenset({"1", "true", "yes", "on"})   # `main`'s `is_truthy_value`


class ChatDisplay(Host, Protocol):
    def platform_key(self) -> str:
        """The chat platform's key under `display.platforms`."""
        ...

    def tool_progress(self) -> str:
        """The chat platform's tool progress mode in force, as config.yaml says it now."""
        ...


def _truthy(value: object) -> bool:
    if value is None:
        return False
    return value.strip().lower() in TRUE_WORDS if isinstance(value, str) else bool(value)


def verbose_chat(call: Call[ChatDisplay]) -> Reply:
    host, t = call.host, call.host.strings
    if not _truthy(current(host, ("display", "tool_progress_command"), None)):
        return Reply.say(t("gateway.verbose.not_enabled"))
    requested = call.args.strip().lower()
    if requested and requested not in MODES:
        return Reply.say(t("gateway.verbose.usage", modes="|".join(MODES)))
    now = host.tool_progress()
    mode = requested or MODES[(MODES.index(now if now in MODES else "all") + 1) % len(MODES)]
    platform = host.platform_key()
    described = t(f"gateway.verbose.mode_{mode}")
    if not save(host, ("display", "platforms", platform, "tool_progress"), mode):
        return Reply.say(f"{described}\n" + t("gateway.verbose.save_failed", error="config.yaml could not be written"))
    return Reply.say(f"{described}\n" + t("gateway.verbose.saved_suffix", platform=platform))
