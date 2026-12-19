"""A chat's display commands: `/verbose` and `/footer`, `main`'s gateway `_handle_verbose_command` and
`_handle_footer_command`.

`/verbose` sets how much tool activity this chat platform shows (`display.platforms.<platform>.tool_progress`,
read again for the next message). It is off for chats until the profile opts in (`display.tool_progress_command`);
bare, it moves to the next mode after the one in force (off, new, all, verbose, log), else it sets the one named.
The terminal UI's `/verbose` is the client's (`main`'s Ink: its detail sections).

`/footer [on|off|status]` turns the runtime footer under each final reply on or off for every chat
(`display.runtime_footer.enabled`, as `main`'s chats save it), shows a preview line when it turns on, and says what
is in force for this platform on `status`.
"""

from typing import Protocol

from hermes.slash.config import current, save
from hermes.slash.reply import Call, Host, Reply

MODES = ("off", "new", "all", "verbose", "log")
FOOTER_STATES = {**dict.fromkeys(("on", "enable", "true", "1"), True),
                 **dict.fromkeys(("off", "disable", "false", "0"), False)}   # `main`'s `_FOOTER_STATE_BY_ARG`
DEFAULT_FOOTER = ("model", "context_pct", "cwd")
TRUE_WORDS = frozenset({"1", "true", "yes", "on"})   # `main`'s `is_truthy_value`


class ChatDisplay(Host, Protocol):
    def platform_key(self) -> str:
        """The chat platform's key under `display.platforms`."""
        ...

    def tool_progress(self) -> str:
        """The chat platform's tool progress mode in force, as config.yaml says it now."""
        ...

    def footer(self) -> tuple[bool, tuple[str, ...]]:
        """The runtime footer in force for this chat's platform: on or off, and its fields."""
        ...

    def footer_preview(self, fields: tuple[str, ...]) -> str:
        """The footer line *fields* make for the model this chat's next turn runs, before it has run ("" if none
        has data)."""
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


def footer_chat(call: Call[ChatDisplay]) -> Reply:
    host, t = call.host, call.host.strings
    arg = call.args.strip().lower()
    enabled, fields = host.footer()

    def state(on: bool) -> str:
        return t("gateway.footer.state_on") if on else t("gateway.footer.state_off")

    if arg in ("status", "?"):
        return Reply.say(t("gateway.footer.status", state=state(enabled), fields=", ".join(fields),
                           platform=host.platform_key()))
    if arg and arg not in FOOTER_STATES:
        return Reply.say(t("gateway.footer.usage"))
    on = FOOTER_STATES[arg] if arg else not enabled
    if not save(host, ("display", "runtime_footer", "enabled"), on):
        return Reply.say(t("gateway.config_save_failed", error="config.yaml could not be written"))
    preview = host.footer_preview(fields or DEFAULT_FOOTER) if on else ""
    example = t("gateway.footer.example_line", preview=preview) if preview else ""
    return Reply.say(t("gateway.footer.saved", state=state(on), example=example))
