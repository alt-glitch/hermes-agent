"""`/reload skills` on every surface: the profile's skills scanned again and compared with what this server last
offered (`hermes.core.offered.Offered`). In a chat the change also rides on the conversation's next message to the model
(`main`'s `_pending_skills_reload_notes`); `main`'s terminal UI only reports it (`skills.reload`). `/reload mcp` and
the terminal's `.env` reload are not built.
"""

from typing import Protocol

from hermes.core.i18n import Strings
from hermes.core.offered import SkillsReloaded
from hermes.slash.dispatch import not_built
from hermes.slash.reply import Call, Effect, Host, Reply, Tone


class ReloadsSkills(Host, Protocol):
    def reload_skills(self) -> SkillsReloaded:
        """Scan the skills this surface offers again; what changed since this server last offered them."""
        ...

    def note_skills(self, reloaded: SkillsReloaded) -> None:
        """Tell the model on this conversation's next message what *reloaded* found (nothing when it found no
        change)."""
        ...


def reload_chat(call: Call[ReloadsSkills]) -> Reply:
    """`/reload mcp|skills` in a chat (`main`'s gateway `_handle_reload_command`): bare or unknown lists them."""
    t, sub = call.host.strings, (call.args.split() or [""])[0].lower()
    if sub == "mcp":
        return not_built("reload mcp")
    if sub != "skills":
        return Reply.say(*t("commands.reload_usage").split("\n"))
    reloaded = call.host.reload_skills()
    call.host.note_skills(reloaded)
    return Reply.say(*_chat_words(t, reloaded).split("\n"))


def reload_app(call: Call[ReloadsSkills]) -> Reply:
    """`/reload [mcp|skills]` in the terminal UI and the desktop, in the words of `main`'s `skills.reload`
    (tui_gateway/methods_tools.py) and its client's usage line (ui-tui ops.ts `reloadEnv.usage`)."""
    sub = (call.args.split() or [""])[0].lower()
    if sub == "mcp":
        return not_built("reload mcp")
    if sub == "":
        return not_built("reload (.env)")
    if sub != "skills":
        return Reply.say("usage: /reload [mcp [now|always]|skills]", tone=Tone.ERROR)
    reloaded = call.host.reload_skills()
    lines = ["Reloading skills...", *(() if reloaded.added or reloaded.removed else ("No new skills detected.",))]
    for label, items in (("Added skills:", reloaded.added), ("Removed skills:", reloaded.removed)):
        if items:
            lines += [label, *(f"  - {name}" for name, _about in items)]
    # `main`'s client fetches its command catalog again after every reload (ui-tui ops.ts `reloadSkills`).
    return Reply.say(*lines, f"{reloaded.total} skill(s) available", effect=Effect.COMMANDS)


def _chat_words(t: Strings, reloaded: SkillsReloaded) -> str:
    """`main`'s gateway `_handle_reload_skills_command` lines."""
    lines = [t("gateway.reload_skills.header")]
    if not reloaded.added and not reloaded.removed:
        lines.append(t("gateway.reload_skills.no_new"))
    for header, items in (("gateway.reload_skills.added_header", reloaded.added),
                          ("gateway.reload_skills.removed_header", reloaded.removed)):
        if items:
            lines += [t(header), *(t("gateway.reload_skills.item_with_desc", name=name, desc=about) if about
                                   else t("gateway.reload_skills.item_no_desc", name=name) for name, about in items)]
    lines.append(t("gateway.reload_skills.total", count=reloaded.total))
    return "\n".join(lines)
