"""Slash commands over the wire, from the one registry every surface shares (`hermes.slash`).

`commands.list` serves the commands the terminal runs, as `main`'s terminal UI offers them: registry
order, aliases after their command, minus the names its palette leaves out
(`Registry.terminal_ui_hidden`), each marked `shared` (offered on messaging too) or not.
`commands.run` runs a line through `hermes.slash.dispatch` on a host made of this server's session
and answers the reply as text. A reply's effect is applied here when the server can: a switch of
session goes back in `CommandResult.session`, an interrupt stops the running turn, a prompt to send
is sent as a turn under the command's own request id (so a retried command sends it once).
"""

import hashlib
import sqlite3
import subprocess
import time
import uuid
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from hermes.agent import (
    CheckpointError,
    CheckpointsOff,
    CompactionPolicy,
    Refined,
    Session,
    SessionBusy,
    SessionOptions,
)
from hermes.agent.checkpoints import CheckpointPolicy, CheckpointStore
from hermes.agent.compaction.partial import Preview, preview
from hermes.agent.notices import personality_switched, skills_reloaded
from hermes.agent.prompt import personality
from hermes.core.config.store import Config
from hermes.core.config.views import AgentSection, ModelSection
from hermes.core.delegation import ChildRunning
from hermes.core.ids import stored_session_id
from hermes.core.json import JsonMapping
from hermes.core.offered import SkillsReloaded
from hermes.core.units import epoch_seconds, seconds
from hermes.model import ModelError, RouteError, context_window
from hermes.model.credentials import AuthStore
from hermes.model.credentials.login import free_tier
from hermes.rpc import events as ev
from hermes.rpc import methods as m
from hermes.rpc.handlers import maintenance, turns
from hermes.rpc.handlers.processes import profile_folder_refusal
from hermes.rpc.handlers.records import message_ref, session_ref
from hermes.rpc.handlers.sessions import compact_now, rewind_through, stored_context
from hermes.rpc.server import Fail
from hermes.rpc.types import Command, NoticeId, RequestId, SessionId
from hermes.slash import Effect, Surface, answer, bind, dispatch, groups, live, registry, subcommands
from hermes.slash.agents import Activity, Delegated, Helper, Running, Started
from hermes.slash.goals import GoalManager, goal_budget
from hermes.slash.queue import Waiting
from hermes.slash.reply import Choice, SkillLine
from hermes.slash.reports import Facts
from hermes.slash.session import SideAnswer, Stopped
from hermes.slash.skills import offered_view
from hermes.store import lineage
from hermes.store.session_export import Record, TooLarge, record
from hermes.store.sessions import SessionReader, SessionStore

if TYPE_CHECKING:
    from hermes.agent import Checkpoint, CheckpointDiff, CompactionReport, ContextBreakdown, Rollback
    from hermes.core.i18n import Strings
    from hermes.rpc.assembly import Services
    from hermes.rpc.server import Call
    from hermes.slash import Reply
    from hermes.slash.reply import RetryTarget
    from hermes.tools.registry.surface import ToolSurface
    from hermes.tools.toolsets import Selection

# Commands a client draws itself: the composer, the screen, the window.
CLIENT = frozenset({"quit", "new", "clear", "redraw", "skin"})
SUBCOMMAND_TIMEOUT = seconds(1800)   # `/curator run` waits for its review pass, as `main`'s did (it had no limit)
# Commands `capabilities.commands_run` answers before the table, because they change what this server
# publishes: /title and /branch (sessions.changed), /model.
OWN = frozenset({"title", "branch", "model"})


def listed(strings: Strings) -> tuple[Command, ...]:
    table = registry()
    hidden = table.terminal_ui_hidden
    return tuple(
        Command(name=command.name, description=strings.get(f"slash.{command.name}.description") or command.description,
                aliases=tuple(alias for alias in command.aliases if alias not in hidden), args=command.args,
                category=command.category, runs="client" if command.name in CLIENT else "server",
                shared=table.shared(command))
        for command in table.commands if command.runs_on(Surface.CLI) and command.name not in hidden)


class ServerHost:
    """A conversation this server holds, as a slash-command host (`hermes.slash.Host` and the
    capabilities over it): what `/status`, `/usage`, `/config`, `/context`, `/undo` and `/retry` read
    and change, from the stored conversation and, when this server has it open, its live session.
    The terminal UI and desktop (`RpcHost`) and a chat (`gateway.inbound.slash_host.GatewayHost`) are
    this with their own members. Display settings a command changes are the client's to apply; saved
    choices go to config.yaml through the handlers themselves."""

    def __init__(self, services: Services, session: SessionId | None, environ: Mapping[str, str],
                 config: Mapping[str, Any], strings: Strings, surface: Surface, cwd: Path) -> None:
        self.surface = surface
        self.home = services.home
        self.profile_owner = services.profile_owner
        self.environ = environ
        self.config = config
        self.strings = strings
        self.cwd = cwd
        self._services = services
        self._session = session
        self._settings: dict[str, Any] = {}
        self.side_source = "tui"   # what a `/bg` conversation is stored as (a chat's: its platform)

    @property
    def busy(self) -> bool:
        return self._session is not None and self._services.live.running(self._session) is not None

    @property
    def session_id(self) -> str | None:
        return self._session

    def messages(self) -> Sequence[Mapping[str, object]]:
        if self._session is None or self._services.catalog.get(self._session) is None:
            return ()
        rows, _more = self._services.catalog.messages(self._session, before=None, limit=10_000)
        return [{"role": row.role, "content": row.content, "timestamp": row.timestamp,
                 **({"tool_calls": row.tool_calls} if row.tool_calls else {}),
                 **{key: value for key, value in (("tool_call_id", row.tool_call_id), ("tool_name", row.tool_name),
                                                  ("display_kind", row.display_kind)) if value}} for row in rows]

    def setting(self, name: str) -> Any:
        return self._settings.get(name)

    def set_setting(self, name: str, value: Any) -> None:
        self._settings[name] = value

    def _stored(self) -> bool:
        return self._session is not None and self._services.catalog.get(self._session) is not None

    def stop_work(self) -> Stopped:
        """The running processes are taken first, so a turn that starts after the stop keeps its own; then the
        turn running now is stopped by its id (harness 24: never one that starts after the command), holding what
        is queued as the desktop's and the terminal UI's Stop do (harness 33: it waits for `turn.resume`), then
        those processes. Only what this server has open: a conversation it has not opened runs nothing here."""
        key = self._session
        if key is None:
            return Stopped(False, 0, 0)
        services = self._services
        running = [process.id for process in services.engine.processes(key) if not process.finished]
        now = services.live.running(key)
        turn = now is not None and services.live.interrupt(key, now, hold=True) is not None
        ended = [services.engine.stop_process(key, process) for process in running]
        return Stopped(turn, len(running), sum(1 for value in ended if value is not None and value.finished))

    def activity(self) -> Activity:
        """`/agents`: the conversations of this server with a turn running (starting: claimed, not yet announced;
        the row names the conversation by its id, where `main` prints the chat's route key), the background processes
        and delegations of the conversations it holds open, and its running side jobs (`/btw`, `/bg`)."""
        services, now = self._services, time.time()
        running = []
        for key in services.live.working():
            if services.live.running(key) is None:
                continue   # only inputs waiting (a queue a person's Stop holds, say): no agent at work
            turn = services.live.streams.state(key).turn
            opened = services.engine.peek(key)
            running.append(Running(str(key), seconds(now - turn.started_at if turn else 0), "",
                                   opened.route.model if opened else "", turn is None, key == self._session))
        processes, delegations = [], []
        for key in services.engine.open_keys():
            processes += [Started(str(row.id), seconds(now - row.started_at), row.command)
                          for row in services.engine.processes(key) if not row.finished]
            delegations += [Delegated(row.id, "running", " / ".join(child.goal for child in row.children),
                                      tuple(Helper(child.state.tools, child.state.activity) for child in row.children
                                            if isinstance(child.state, ChildRunning)))
                            for row in services.engine.delegations(key) if row.mode == "background" and not row.settled]
        return Activity(tuple(running), tuple(processes), services.live.side_jobs(), tuple(delegations))

    def waiting(self) -> tuple[Waiting, ...]:
        """The conversation's queue as its stream shows it (`queue.changed`), in the order it will run."""
        key = self._session
        if key is None:
            return ()
        rows = self._services.live.streams.state(key).queue
        return tuple(Waiting(row.request, row.text, row.held) for row in rows)

    def drop(self, request: str) -> bool:
        key = self._session
        return key is not None and self._services.live.unqueue(key, RequestId(request))

    def facts(self) -> Facts:
        """The open session's route; a conversation this server has not opened is described from what is
        stored and the configured route (main's terminal UI answers from a slash worker with no agent), and
        is not opened just to be read: a cron run stays read-only, an ended conversation stays ended."""
        services, key = self._services, self._session
        model = ModelSection.of(self.config)
        row = services.catalog.get(key) if key else None
        opened = services.engine.peek(key) if key else None
        route = opened.route if opened is not None else None
        reading = stored_context(services, key) if key and row else None
        saved = SessionStore(services.catalog.db).load_tip(stored_session_id(key)) if key and row else None
        anchor = saved.replay()[1] if saved is not None else None
        pinned = model.context_length if isinstance(model.context_length, int) and model.context_length > 0 else None
        window = context_window(route.model, route.provider, pinned) if route else (
            reading.context_max if reading else 0)
        mark = "pinned" if pinned else ("fallback" if route and not context_window(
            route.model, route.provider, base_url=route.endpoint.url, default=0) else "")
        base_url = str(model.base_url or "") or self.environ.get("OPENROUTER_BASE_URL", "")
        turns = AgentSection.of(self.config).max_turns
        return Facts(
            model=route.model if route else (row.model if row and row.model else str(model.default or "")),
            provider=route.provider if route else (row.provider if row and row.provider else str(model.provider or "")),
            base_url=route.endpoint.url if route else base_url,
            api_key=route.api_key.reveal() if route else _seeded_key(base_url, self.environ),
            toolsets=(), started=row.started_at if row else services.started,
            context_tokens=reading.context_used if reading else None, context_length=window,
            estimated=reading.estimated if reading else False, prompt_tokens=anchor.prompt if anchor else 0,
            max_turns=turns if isinstance(turns, int) and turns > 0 else None,
            verbose=self.setting("tool_progress") == "verbose",
            messages=sum(1 for message in self.messages() if message.get("role") != "system"),
            compressions=_compressions(services, key) if key and row else 0,
            threshold=CompactionPolicy.from_config(Config(dict(self.config)), window).threshold if window else 0,
            window_mark=mark)

    def resident(self) -> bool:
        """This server holds the conversation open (`main`'s resident agent)."""
        return self._session is not None and self._services.engine.peek(self._session) is not None

    def context_breakdown(self, *, expanded: bool = False) -> ContextBreakdown | None:
        """The open session's full reading; a stored conversation this server has not opened is priced from
        what is stored (`sessions.stored_context`), as `main`'s terminal UI does for an agentless session."""
        key = self._session
        if key is None or not self._stored():
            return None
        if (session := self._services.engine.peek(key)) is not None:
            return session.context_breakdown(expanded=expanded)
        return stored_context(self._services, key)

    def _writable(self, key: SessionId) -> None:
        """Raise ValueError with the user's words when the conversation may not change (a cron run)."""
        row = self._services.catalog.get(key)
        if row is not None and row.source == "cron":
            raise ValueError("This scheduled run is read-only.")

    def retry_target(self) -> RetryTarget | None:
        """The newest user turn `rewind(1)` would take. Raises ValueError with the user's words."""
        key = self._session
        if key is None or not self._stored():
            return None
        self._writable(key)
        return self._services.engine.use(key, live.retry_target)

    def rewind(self, turns: int) -> tuple[int, str, int] | None:
        """Take back the newest *turns* typed user turns (fewer when there are fewer), as
        `sessions.rewind` does, so every client following the conversation drops them."""
        key = self._session
        if key is None or not self._stored():
            return None
        self._writable(key)
        typed = self._services.engine.use(key, live.typed_uids)
        if not typed:
            return None
        taken = min(turns, len(typed))
        try:
            rewound = rewind_through(self._services, key, message_ref(typed[-taken]))
        except Fail as failure:   # busy, busy elsewhere, summarized by compaction, an attachment gone
            raise ValueError(failure.message) from None
        return taken, rewound.text, len(rewound.removed)

    def compress(self, focus: str | None, keep: int | None = None) -> CompactionReport:
        """`sessions.compress` without its client's review check (the user typed the command just now)."""
        key = self._session
        if key is None or not self._stored():
            raise ValueError("no active session for /compress")
        try:
            return compact_now(self._services, key, focus, keep=keep)
        except Fail as failure:
            raise ValueError(failure.message) from None

    def compress_preview(self, keep: int | None, *, spoken: bool) -> Preview:
        key = self._session
        if key is None or not self._stored():
            return preview((), 0, keep)
        return self._services.engine.compaction_preview(key, keep, spoken=spoken)

    def goals(self) -> GoalManager | None:
        """The conversation's standing goal, in this profile's state.db (`goals.max_turns` its budget)."""
        if self._session is None:
            return None
        return GoalManager(self._services.catalog.db, stored_session_id(self._session), goal_budget(self.config))

    def last_user_message(self) -> str:
        for message in reversed(self.messages()):
            if message.get("role") == "user":
                content = message.get("content")
                return content if isinstance(content, str) else ""
        return ""

    def ask_aside(self, question: str, words: Callable[[SideAnswer], str]) -> str | None:
        """`/btw`: answer *question* from a snapshot of the conversation beside its turns (`Session.side_question`:
        its next request plus the question, tools denied, nothing stored); *words* makes the line `later` sends.
        The task's id; None without a conversation to ask: none stored or nothing said yet (`main`'s gateway
        `btw.no_history`), or one that answering would resume (an ended conversation or a cron run this server
        has not open)."""
        key = self._session
        if key is None or not self._stored() or not self._services.catalog.last_message(key):
            return None
        services = self._services
        if services.engine.peek(key) is None:
            row = services.catalog.get(key)
            if row is not None and (row.ended or row.source == "cron"):
                return None   # answering would resume it (main's `prompt.btw` needs a live session too)
        task = f"btw_{uuid.uuid4().hex[:6]}"

        def answer() -> None:
            try:
                said = SideAnswer(task, services.engine.use(key, lambda session: session.side_question(question)))
            except (ModelError, RouteError, KeyError, OSError, ValueError) as error:
                said = SideAnswer(task, error=str(error), raised=True)
            self.later(words(said))

        services.live.aside(key, answer)
        return task

    def later(self, text: str) -> None:
        """*text* for this conversation after the command was answered (from any thread): a notice on its stream,
        which the terminal UI and the desktop show as it comes."""
        if (key := self._session) is not None:
            self._services.streams.emit(key, ev.Notice(id=NoticeId(uuid.uuid4().hex), level="info", text=text))

    def refine(self, focus: str) -> Refined | None:
        """`/refine [focus]`: the stored conversation reviewed now (`Session.refine`), opened when this server has
        not run it since it started (main cb97982de7: a reattached conversation refines from what is stored). What
        the review saves reaches this conversation's clients as the engine's review notice. A cron run is
        read-only (its conversation never reviews: `main`'s `skip_background_review`)."""
        key = self._session
        if key is None or not self._stored():
            return None
        self._writable(key)
        try:
            return self._services.engine.use(key, lambda session: session.refine(focus))
        except SessionBusy:
            raise ValueError(self.strings("gateway.shared.agent_running_retry_later", command="refine")) from None

    def reload_skills(self) -> SkillsReloaded:
        """`/reload skills`: this surface's skill commands in the conversation's folder scanned again, against
        what this server last offered for this surface and folder (`Services.skills_offered`)."""
        key, view = offered_view(self, self.workdir())
        return self._services.skills_offered.rescan(key, view)

    def note_skills(self, reloaded: SkillsReloaded) -> None:
        """`main`'s chat note: what changed rides on this conversation's next message, ahead of its words."""
        if self._session is not None and (reloaded.added or reloaded.removed):
            self._services.engine.note_next(self._session, skills_reloaded(reloaded.added, reloaded.removed))

    def session_record(self, limit: int = 0) -> Record | None:
        """`/save`: the conversation's export record as stored (`hermes sessions export`'s, for one session);
        `TooLarge` past *limit* stored rows (0: none), counted before anything is built."""
        if self._session is None:
            return None
        reader, stored = SessionReader(self._services.catalog.db), stored_session_id(self._session)
        if limit and reader.message_rows(stored, limit + 1) > limit:
            raise TooLarge(stored, limit)
        dump = reader.dump(stored)
        return None if dump is None else record(dump, stored_tools=False)

    def workdir(self) -> Path:
        """The conversation's folder as stored (it is not opened to be read); this host's folder for one not
        stored yet or whose folder is gone."""
        row = self._services.catalog.get(self._session) if self._session else None
        folder = Path(row.cwd) if row is not None and row.cwd else None
        return folder if folder is not None and folder.is_dir() else self.cwd

    def session_diff(self) -> CheckpointDiff | None:
        """`/diff session`: the folder now against the oldest snapshot kept of it (`main`'s
        `CheckpointManager.session_diff`); None when there is none."""
        policy = CheckpointPolicy.from_config(Config(dict(self.config)))
        if not policy.enabled:
            raise CheckpointsOff(self._session or "")
        store, work = CheckpointStore.of(self.home, self.environ, policy.limits), self.workdir()
        kept = store.checkpoints(work)
        return store.diff(work, kept[-1].hash) if kept else None

    def checkpoints(self) -> tuple[list[Checkpoint], str]:
        """`/rollback`'s list for the conversation's directory. A conversation not stored yet has no
        directory of its own: this host's, with nothing in it, when checkpoints are on."""
        key = self._session
        if key is None or not self._stored():
            if not CheckpointPolicy.from_config(Config(dict(self.config))).enabled:
                raise CheckpointsOff(key or "")
            return [], str(self.cwd)
        return self._services.engine.use(key, lambda session: (session.checkpoints(), str(session.cwd)))

    def roll_back(self, target: str, *, everything: bool) -> Rollback:
        """Restore the files only (the conversation is not taken back), as `main`'s messaging `/rollback`."""
        key = self._session
        if key is None or not self._stored():
            raise CheckpointError("No checkpoints found")
        self._writable(key)
        profile = self.home.path

        def restore(session: Session) -> Rollback:
            if refusal := profile_folder_refusal(profile, session.cwd):
                raise ValueError(refusal)
            return session.rollback(target, everything=everything, rewind=False)

        try:
            return self._services.engine.use(key, restore)
        except SessionBusy:
            raise ValueError("A turn is running: wait for it to finish, then /rollback.") from None

    def background(self, prompt: str, words: Callable[[SideAnswer], str]) -> str | None:
        """`/bg`: *prompt* as the first message of a conversation of its own (id `bg_<hex>`, stored like any
        other, on this conversation's route and in its directory, as `side_source`), run on a thread this server
        owns beside this conversation's turns; *words* makes the line `later` sends when it ends. The task's id;
        None without a conversation."""
        key = self._session
        if key is None:
            return None
        services, environ = self._services, self.environ
        parent = services.engine.peek(key)
        route = parent.route if parent is not None else None
        options = SessionOptions(source=self.side_source, platform=self.side_source,
                                 model=route.model if route else None, provider=route.provider if route else None)
        cwd = parent.cwd if parent is not None else self.cwd
        task = f"bg_{uuid.uuid4().hex[:6]}"

        def run() -> None:
            try:
                with Session.open(services.home, environ=environ, cwd=cwd, options=options, session_id=task) as side:
                    result = side.run_turn(prompt)
                said = SideAnswer(task, result.text or result.notice or "", result.error or "")
            except (ModelError, RouteError, KeyError, OSError, ValueError) as error:
                said = SideAnswer(task, error=str(error), raised=True)
            self.later(words(said))

        services.live.aside(key, run)
        return task

    def use_personality(self, name: str) -> None:
        if self._session is not None and (opened := self._services.engine.peek(self._session)) is not None:
            opened.set_personality(name or "none")

    def toggle_yolo(self) -> bool | None:
        """The open conversation's bypass (a new chat is open before its first message is stored)."""
        def flip(session: Session) -> bool:
            approvals = session.tool_state.approvals
            approvals.yolo = not approvals.yolo
            return approvals.yolo

        key = self._session
        if key is None:
            return None
        if (opened := self._services.engine.peek(key)) is not None:
            return flip(opened)
        if not self._stored():
            return None
        self._writable(key)
        return self._services.engine.use(key, flip)

    def tool_catalog(self) -> ToolSurface:
        """The open conversation's surface; before one is open, the surface a new terminal conversation
        would be built with from this profile's config (no MCP servers, no plugin tools)."""
        if self._session is not None and (opened := self._services.engine.peek(self._session)) is not None:
            return opened.surface
        from hermes.tools.registry.surface import build
        from hermes.tools.registry.types import SurfaceContext

        model = ModelSection.of(self.config)
        return build(SurfaceContext(platform="cli", model=str(model.default or ""), provider=str(model.provider or ""),
                                    oneshot=False, config=Config(dict(self.config)), environ=self.environ))

    def hermes(self, *argv: str) -> tuple[int, str]:
        """`hermes <argv>` for this profile, as the desktop's maintenance verbs run it (`/curator`, `/kanban`):
        no input, so a question it asks reads as declined, as in `main`'s gateway. The conversation's
        `HERMES_SESSION_*` values go with it (a chat's own platform and chat for `kanban notify-subscribe`)."""
        if (refused := subcommands.profile_refusal(argv)) is not None:
            return subcommands.USAGE_ERROR, refused
        session = {key: value for key, value in self.environ.items() if key.startswith("HERMES_SESSION_")}
        try:
            done = maintenance.perform(self.home, *argv, timeout=SUBCOMMAND_TIMEOUT, session=session)
        except subprocess.TimeoutExpired:
            return 124, f"hermes {argv[0]} did not finish within {SUBCOMMAND_TIMEOUT:.0f} seconds; it was stopped."
        return done.returncode, done.stdout

    def nous_signed_in(self) -> bool:
        snapshot = AuthStore.at(self.home.path).read()
        login = None if snapshot.corrupt else snapshot.provider_state("nous")
        token = login.get("access_token") if login else None
        return isinstance(token, str) and bool(token.strip())

    def nous_account_signed_in(self) -> bool:
        snapshot = AuthStore.at(self.home.path).read()
        if snapshot.corrupt:
            return False
        return free_tier.signed_in_account(snapshot.provider_state("nous"), epoch_seconds(time.time()))

    def platform_homes(self) -> dict[str, str | None]:
        messaging = self._services.messaging
        if messaging is None:
            raise Fail("unsupported", "Connect to a running gateway to inspect messaging.")
        return messaging.platform_homes()

    def selected_toolsets(self) -> Selection:
        if self._session and (active := self._services.engine.selected_toolsets(self._session)):
            return active
        from hermes.slash.reports import preview_selection

        platform = self.setting("platform")
        return preview_selection(self, platform if isinstance(platform, str) else "cli")


def _seeded_key(base_url: str, environ: Mapping[str, str]) -> str:
    """The key `main`'s CLI seeds before it resolves a provider (`cli_init_mixin`): OpenAI's, then
    OpenRouter's; OpenRouter's first for an openrouter.ai endpoint, where an OpenAI key only counts when
    it is an OpenRouter one."""
    openrouter, openai = environ.get("OPENROUTER_API_KEY", ""), environ.get("OPENAI_API_KEY", "")
    if "openrouter.ai" in base_url:
        return openrouter or (openai if openai.startswith("sk-or-") else "")
    return openai or openrouter


def _compressions(services: Services, key: SessionId) -> int:
    """How many times the conversation was compacted: its lineage's segments ended by compaction."""
    def count(conn: sqlite3.Connection) -> int:
        owners = lineage.conversation(conn, stored_session_id(key))
        if not owners:
            return 0
        marks = ",".join("?" * len(owners))
        query = f"SELECT COUNT(*) FROM sessions WHERE end_reason = 'compression' AND id IN ({marks})"
        return int(conn.execute(query, owners).fetchone()[0])

    return services.catalog.db.read(count)


class RpcHost(ServerHost):
    """One `commands.run` call as a slash-command host: the terminal UI's and the desktop's."""

    def __init__(self, services: Services, session: SessionId | None, environ: Mapping[str, str],
                 config: JsonMapping, strings: Strings) -> None:
        super().__init__(services, session, environ, config, strings, Surface.CLI, Path.cwd())

    def use_personality(self, name: str) -> None:
        """`main`'s terminal UI and desktop also tell the model at the next message (its pivot marker); its chats and
        its prompt change the persona alone."""
        super().use_personality(name)
        if self._session is not None:
            _name, prompt = personality.resolve(name or "none", Config(dict(self.config)))
            row = self._services.catalog.get(self._session)   # the next message is keyed by the conversation's root
            key = session_ref(row.id) if row is not None else self._session
            self._services.engine.note_next(key, personality_switched(prompt))


TABLE = bind(RpcHost).table(Surface.CLI, groups.BASE, groups.APP_STOP, groups.APP_STEER, groups.TERMINAL,
                             groups.REVIEW,
                             groups.TOOLSETS, groups.PLATFORMS, groups.APP_REPORTS, groups.CONFIG, groups.APP_CONTEXT, groups.APP_REWIND,
                             groups.APP_WORKFLOWS, groups.APPROVALS, groups.APP_COMPRESS,
                             groups.APP_QUEUE, groups.APP_YOLO, groups.APP_GOAL,
                             groups.APP_ASIDE, groups.APP_BACKGROUND, groups.REFINE, groups.APP_PERSONALITY,
                             groups.TOOLS,
                             groups.APP_DIFF, groups.PAUSE, groups.APP_INIT, groups.APP_FORMS, groups.SUBCOMMANDS,
                             groups.CRON, groups.BACKUP, groups.APP_RELOAD, groups.APP_SAVE, groups.APP_WORKTREE,
                             elsewhere=CLIENT | OWN)


def run(call: Call[Services], params: m.RunCommand, environ: Mapping[str, str], config: JsonMapping,
        strings: Strings, *, cwd: Path | None = None) -> m.CommandResult:
    host = RpcHost(call.services, params.session, environ, config, strings)
    host.cwd = cwd or call.services.home.path
    if call.connection.client == "tui" or (call.connection.authenticated_socket and
                                           call.connection.client in ("desktop", "web")):
        host.set_setting("platform", call.connection.client)
    reply = dispatch(params.line, host, TABLE, picked=params.picked if params.pickers else None)
    if params.answer and reply.confirm is not None:
        reply = answer(reply.confirm, params.answer, host, TABLE)
    return _applied(call, params, reply)


# The effects only a client can apply, by the name the wire gives them.
_CLIENT_EFFECTS: dict[Effect, Literal["exit", "new_session", "clear", "redraw", "setting", "draft", "commands"]] = {
    Effect.EXIT: "exit", Effect.NEW_SESSION: "new_session", Effect.CLEAR: "clear", Effect.REDRAW: "redraw",
    Effect.SETTING: "setting", Effect.DRAFT: "draft", Effect.COMMANDS: "commands"}


def _typed(reply: Reply, session: SessionId | None = None, output: str | None = None) -> m.CommandResult:
    """*reply* on the wire: its text, its lines with their tones, and what the client applies."""
    confirm, pick = reply.confirm, reply.pick
    lines = list(reply.lines)
    while lines and not "".join(span.text for span in lines[-1]).strip():   # `main` strips each answer's end
        lines.pop()
    text = "\n".join("".join(span.text for span in line) for line in lines) if output is None else output
    if confirm is not None:
        text = "\n".join(filter(None, (text, confirm.title, confirm.detail)))
    kind = _CLIENT_EFFECTS.get(reply.effect)
    return m.CommandResult(
        output=text, session=session,
        lines=tuple(tuple(m.CommandSpan(text=span.text, tone=span.tone.value) for span in line) for line in lines),
        effect=m.CommandConfirm(command=confirm.command, title=confirm.title, detail=confirm.detail,
                                choices=_choices(confirm.choices)) if confirm
        else m.CommandPick(title=pick.title, choices=_choices(pick.choices), picked=pick.picked) if pick
        else m.CommandEffect(kind=kind, value=reply.payload) if kind else None)


def _choices(choices: tuple[Choice, ...]) -> tuple[m.CommandChoice, ...]:
    return tuple(m.CommandChoice(key=c.key, label=c.label, detail=c.detail) for c in choices)


def _applied(call: Call[Services], params: m.RunCommand, reply: Reply) -> m.CommandResult:
    match reply.effect:
        case Effect.SKILL:
            key = params.session or SessionId("skill_" + hashlib.sha256(params.request.encode()).hexdigest()[:20])
            create = params.create or (None if params.session else m.NewSession())
            turns.send(call, m.Send(session=key, request=params.request, text=reply.payload, skill=True, create=create))
            return _typed(reply, key if create else None, f"Invoked {reply.payload.split()[0]}.")
        case Effect.RESUME:
            return _typed(reply, SessionId(reply.payload))
        case Effect.INTERRUPT if params.session is not None:   # a person's stop: the turn running now, held queue
            if (now := call.services.live.running(params.session)) is not None:
                call.services.live.interrupt(params.session, now, hold=True)
        case Effect.SUBMIT if params.session is None and reply.payload:
            key = SessionId("setup_" + hashlib.sha256(params.request.encode()).hexdigest()[:20])
            turns.send(call, m.Send(session=key, request=params.request, text=reply.payload,
                                    create=params.create or m.NewSession()))
            return _typed(reply, key)
        case Effect.SUBMIT if params.session is not None and isinstance(reply.payload, SkillLine):
            # A retried skill turn: the text it was first sent with, checked against the revision it was reviewed at.
            turns.send(call, m.Send(session=params.session, request=params.request, text=str(reply.payload),
                                    skill=True), skill_revision=reply.payload.revision,
                       skill_replay=reply.payload.replay)
        case Effect.SUBMIT | Effect.QUEUE | Effect.STEER if params.session is not None and reply.payload:
            mode = "steer" if reply.effect is Effect.STEER else "queue"
            turns.send(call, m.Send(session=params.session, request=params.request, text=reply.payload, mode=mode,
                                    create=params.create if reply.effect is Effect.SUBMIT else None))
        case _:
            pass
    return _typed(reply)
