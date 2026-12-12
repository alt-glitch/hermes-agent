"""The REPL as a slash-command host (`hermes.slash.Host`)."""

import time
from collections.abc import Mapping, MutableSequence, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any

from hermes.agent import Typed
from hermes.cli.repl.paste import expand
from hermes.core.config.views import AgentSection
from hermes.slash.registry import Surface
from hermes.slash.reply import RetryTarget, SkillLine
from hermes.slash.reports import Facts

if TYPE_CHECKING:
    from hermes.agent import ContextBreakdown
    from hermes.cli.repl.app import Repl
    from hermes.core.profiles.ownership import ProfileOwner
    from hermes.tools.toolsets import Selection


class SlashHost:
    surface = Surface.CLI

    def __init__(self, repl: Repl) -> None:
        self._repl = repl
        self.home = repl.conversation.home
        self.config = repl.conversation.config
        self.environ = repl.conversation.environ
        self.strings = repl.strings
        self.speech = repl.speech
        self.cwd = Path.cwd()

    @property
    def profile_owner(self) -> ProfileOwner | None:
        return self._repl.host.session.tool_state.profile_owner if self._repl.host else None

    @property
    def busy(self) -> bool:
        return bool(self._repl.host and self._repl.host.busy)

    @property
    def queued(self) -> MutableSequence[str]:
        """Prompts waiting for the next turn (`/queue list`, `edit`, `rm`, `move` change them)."""
        return self._repl.host.pending if self._repl.host else []

    @property
    def session_id(self) -> str | None:
        return self._repl.host.session.id if self._repl.host else None

    def expand(self, text: str) -> str:
        return expand(text)

    def retry_target(self) -> RetryTarget | None:
        """Inspect the same user turn Session.undo would take, without removing it."""
        host = self._repl.host
        if host is None:
            return None
        for message in reversed(host.session.transcript.users):
            if message.user_typed:
                uploads = any(isinstance(p, Typed) and p.uploads for p in message.parts)
                if message.images or uploads:
                    return RetryTarget(message.words, attachments=True)
                if skill := message.skill:
                    from hermes.core.config.store import Unreadable
                    from hermes.core.profiles.ownership import RunsElsewhere
                    from hermes.slash.skills import skill_revision

                    try:
                        revision = skill_revision(message.words, host.session.skill_context())
                    except (OSError, ValueError, Unreadable, RunsElsewhere) as error:
                        raise ValueError("The original skill is unavailable.") from error
                    if revision != skill.skill_revision:
                        raise ValueError("The original skill changed. Run the command again to use its new version.")
                    return RetryTarget(SkillLine(message.words, revision, skill.text))
                return RetryTarget(message.words)
        return None

    def rewind(self, turns: int) -> tuple[int, str, int] | None:
        """`Session.undo` for at most *turns* turns: the most there are, when there are fewer."""
        host = self._repl.host
        if host is None:
            return None
        for count in range(turns, 0, -1):
            undone = host.session.undo(count)
            if undone is not None:
                # The reply that anchored the context reading is gone: the meter falls back to the last
                # request's own prompt count, as main's does.
                meter = self._repl._meter
                meter.context, meter.estimated = meter.prompt, False
                return count, undone[0], undone[1]
        return None

    def facts(self) -> Facts:
        """The running conversation for `/status`, `/config`, `/usage`."""
        repl, conversation = self._repl, self._repl.conversation
        snap = repl._snapshot()
        route = repl.host.session.route if repl.host else None
        turns = AgentSection.of(self.config).max_turns
        return Facts(
            model=route.model if route else conversation.model, provider=route.provider if route else "",
            base_url=route.endpoint.url if route else "", api_key=route.api_key.reveal() if route else "",
            toolsets=self._toolsets(), started=time.time() - conversation.elapsed(),
            context_tokens=snap.context_tokens, context_length=snap.context_length, estimated=snap.estimated,
            prompt_tokens=repl._meter.prompt or 0,
            max_turns=turns if isinstance(turns, int) and turns > 0 else None,
            verbose=self.setting("tool_progress") == "verbose",
            messages=sum(1 for row in self.messages() if row.get("role") != "system"),
            compressions=int(getattr(repl, "compressions", 0) or 0))

    def context_breakdown(self, *, expanded: bool = False) -> ContextBreakdown | None:
        """`/context`: the open conversation's window by category (None before it opens)."""
        host = self._repl.host
        return host.session.context_breakdown(expanded=expanded) if host is not None else None

    def platform_homes(self) -> dict[str, str | None]:
        from hermes.core.config.store import ConfigStore
        from hermes.gateway import platform_fields
        from hermes.gateway.platforms import SPECS

        store = ConfigStore(self.home.path)
        user = store.user()
        values = {**self.environ, **store.env().resolve(self.environ)}
        if platform_fields.exclusive_relay(values, user):
            return {}
        return platform_fields.platform_homes(SPECS, user, values)

    def selected_toolsets(self) -> Selection:
        if self._repl.host and (active := self._repl.host.session.surface.selected_toolsets()):
            return active
        from hermes.slash.reports import preview_selection

        return preview_selection(self, "cli", self._repl.conversation.launch.options.toolsets)

    def _toolsets(self) -> tuple[str, ...]:
        """The toolsets this chat enables: `-t`, else `platform_toolsets.cli`, else the platform's default."""
        from hermes.tools import toolsets

        chosen = self._repl.conversation.launch.options.toolsets
        if chosen:
            return tuple(chosen)
        saved = (self.config.get("platform_toolsets") or {}).get("cli")
        if isinstance(saved, list):
            return tuple(str(name) for name in saved)
        return tuple(sorted(toolsets.platform_toolsets(toolsets.Table.load(), self.config, "cli")))

    def messages(self) -> Sequence[Mapping[str, Any]]:
        return self._repl.host.session.transcript.messages if self._repl.host else ()

    def setting(self, name: str) -> Any:
        if name == "help_header":
            return self._repl.view.skin.branding.get("help_header")
        return self._repl.settings.get(name)

    def set_setting(self, name: str, value: Any) -> None:
        self._repl.settings.set(name, value)
