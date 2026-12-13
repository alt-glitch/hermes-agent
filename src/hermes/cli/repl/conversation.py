"""What every chat launch shares: the profile's config and strings, the view, and the session the
launch names (a new one, a stored one, or one that is missing)."""

import time
from collections.abc import Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

from hermes.cli.repl.display.view import View
from hermes.cli.repl.launch import Launch, Resolved, Target, resolve
from hermes.core.i18n import Strings

if TYPE_CHECKING:
    from hermes.agent import Ask, Session
    from hermes.core.home import Home
    from hermes.core.units import EpochSeconds
    from hermes.store.metrics import Metrics


@dataclass(frozen=True, slots=True)
class Styled:
    plain: str
    styled: str


class Conversation:
    def __init__(self, home: Home, environ: Mapping[str, str], launch: Launch, *, view: View | None = None,
                 clock: Any = time.monotonic) -> None:
        self.home = home
        self.environ = environ
        self.launch = launch
        self.config = _config(home, environ, launch)
        self.strings = Strings.for_profile(home.path, self.config, environ)
        self.view = view or View.for_terminal(self.config, self.strings, environ, home.path)
        self.target: Resolved = resolve(home.path, launch, Path.cwd())
        if self.target.target is Target.NO_MATCH and launch.create_if_missing:
            from hermes.cli.repl.named import claim

            if sid := claim(home.path, self.target.asked, launch.options.source):
                self.target = Resolved(Target.FOUND, sid, self.target.asked, reserved=True)
        self._clock = clock
        self._started = clock()
        self.session: Session | None = None
        self.metrics: Metrics | None = None   # the profile's shared-metrics recorder, made by the first open
        self.record_cwd = True   # False after `/new`: `main` stamps no directory on that row (e504e030e3)

    @property
    def missing(self) -> str | None:
        """What `--resume` named when no stored session matches."""
        return self.target.asked if self.target.target is Target.MISSING else None

    def refusal(self) -> str | None:
        """Why `--continue` cannot start at all (printed on stderr, exit 1), or None."""
        if self.target.target is Target.NO_MATCH:
            if self.launch.create_if_missing:
                from hermes.cli.repl.named import failure

                return failure(self.target.asked)
            return (f"No session found matching '{self.target.asked}'.\nUse 'hermes sessions list' to see available "
                    "sessions, or pass --create-if-missing to start a new session with that title.")
        if self.target.target is Target.NO_PREVIOUS:
            return ("No previous CLI session to continue. Start a new one with `hermes`, or list sessions with "
                    "`hermes sessions list`.")
        return None

    @property
    def resumed(self) -> bool:
        return self.target.target is Target.FOUND

    @property
    def profile_flag(self) -> str:
        return "" if self.home.profile.is_default else f" -p {self.home.profile.name}"

    def elapsed(self) -> float:
        return self._clock() - self._started

    def restart_clock(self) -> None:
        """A new conversation (`/new`, `/clear`) starts the session clock again, as main's does."""
        self._started = self._clock()

    @property
    def model(self) -> str:
        """The model the session will run (`--model`, else `model.default`), known before it opens."""
        section = self.config.get("model")
        configured = (section.get("default") or section.get("model")) if isinstance(section, Mapping) else section
        return str(self.launch.options.model or configured or "")

    def seed_skills(self) -> None:
        """Copy the bundled skills into a home that has never had them, so the banner a first run
        prints lists them; later runs leave the check to `Session.open`, behind the prompt."""
        if (self.home.path / "skills" / ".bundled_manifest").exists():
            return
        from hermes.core.config.store import Config
        from hermes.tools import sync_bundled_skills

        sync_bundled_skills(self.home, config=Config(dict(self.config)), environ=self.environ)

    def open(self, session_id: str | None = None, *, ask: Ask | None = None) -> Session:
        """The session this launch names, opened (the home's layout made first); a new one takes
        *session_id* when given (the REPL shows it before the session opens). *ask* is who answers
        the questions its tools put to the user (None: nobody can)."""
        from hermes.agent import Session, local_chat
        from hermes.agent.census import recorder
        from hermes.agent.prompt import DEFAULT_IDENTITY, SEEDED_SOULS
        from hermes.core.home import initialize

        initialize(self.home.path, DEFAULT_IDENTITY, seeded=SEEDED_SOULS)
        if self.metrics is None:
            self.metrics = recorder(self.home, self.environ)
        options = replace(self.launch.options.session(), metrics=self.metrics)
        if self.target.target is Target.FOUND and self.target.session_id and not self.target.reserved:
            cwd = Path.cwd() if self.launch.no_restore_cwd else None
            self.session = Session.resume(self.home, self.target.session_id, environ=self.environ, options=options,
                                          cwd=cwd, ask=ask)
        else:
            from hermes.cli.repl.launch import new_session_id
            from hermes.core.ids import session_id as parse_session_id

            if self.target.reserved:
                session_id = self.target.session_id
            session_id = parse_session_id(session_id) if session_id else new_session_id()
            local = replace(local_chat(options), record_cwd=self.record_cwd)
            self.session = Session.open(self.home, environ=self.environ, cwd=Path.cwd(), options=local,
                                        session_id=session_id, ask=ask)
        return self.session

    def ready(self, at: EpochSeconds) -> None:
        """The chat became usable at *at* (epoch seconds): `hermes.startup.latency` for the terminal,
        once per process, measured from the process's start (a dispatched Kanban worker is no person
        waiting on a prompt)."""
        if self.metrics is not None and not self.environ.get("HERMES_KANBAN_TASK"):
            self.metrics.ready("cli", at)

    def close(self) -> None:
        """The conversation is over: give the shared metrics' send pass its bounded wait."""
        if self.metrics is not None:
            self.metrics.close()

    def resumed_line(self) -> Styled | None:
        """`↻ Resumed session ID "title" (N user messages, M total messages)`."""
        if self.session is None or not self.resumed or self.target.reserved:
            return None
        rows = self.session.transcript.messages
        users = sum(1 for row in rows if row.get("role") == "user")
        key = "cli.resume.counts_one" if users == 1 else "cli.resume.counts_other"
        counts = self.strings(key, count=users, total=len(rows))
        label = self.strings("cli.resume.resumed_session")
        title = self.view.session_title(self.home, self.session.id, fresh=True) or ""
        plain = f"{label} {self.session.id}" + (f' "{title}"' if title else "") + f" {counts}"
        return Styled(plain, self.view.resumed_line(label, self.session.id, title, counts))


def _config(home: Home, environ: Mapping[str, str], launch: Launch) -> Mapping[str, Any]:
    from hermes.core.config.layers import effective
    from hermes.core.config.store import ConfigStore, Unreadable

    if launch.options.ignore_user_config:
        return effective({}, lookup=environ.get)
    try:
        return ConfigStore(home.path).load(lookup=environ.get).data
    except (Unreadable, OSError, ValueError):
        return effective({}, lookup=environ.get)
