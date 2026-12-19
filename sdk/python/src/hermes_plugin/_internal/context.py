"""What a plugin's code is handed: its own handle (`Plugin`) and, per call, a context naming the call.

Every value here is plain data or a method whose arguments and results are JSON values, so the same
API can later be served to a plugin running in another process.
"""

import logging
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

type JsonValue = bool | int | float | str | list[JsonValue] | dict[str, JsonValue] | None


class PluginError(Exception):
    """A failure the plugin reports in words a person should read (a tool's, a command's, an RPC's)."""


class ToolError(PluginError):
    """Raised by a tool handler: the model is told *message* as the tool's error, nothing is logged."""


class RpcError(PluginError):
    """Raised by an RPC handler: the client gets an `invalid_params` error with *message*."""


class SettingError(PluginError):
    """(API 1.6) Reading a `strict` setting whose stored value does not fit: its type or its choices. The message
    names the key, the value and what is accepted, in words for the person who set it."""

    def __init__(self, message: str, key: str, value: object) -> None:
        super().__init__(message)
        self.key, self.value = key, value


@dataclass(frozen=True, slots=True)
class Completion:
    """One answer from a side-task model. `data` is the parsed JSON object when JSON was asked for and the
    answer is one; else None."""

    text: str
    model: str
    data: Mapping[str, Any] | None = None


class NoModel(PluginError):
    """No model is configured for the side task (and none to fall back on)."""


@dataclass(frozen=True, slots=True)
class UrlRefusal:
    """(API 1.6) Why Hermes' browser would not open a URL. `message` is the sentence its browser tools give the model
    (`Blocked: ...`); `host`, `rule` and `source` name the `security.website_blocklist` entry that matched, empty for
    the other floors (a secret in the URL, a cloud-metadata address, a private address)."""

    message: str
    host: str = ""
    rule: str = ""
    source: str = ""


@dataclass(frozen=True, slots=True)
class UrlVerdict:
    """(API 1.6) `Plugin.check_url`'s answer: `url` normalised as Hermes requests it, and the refusal (None: open
    it)."""

    url: str
    refusal: UrlRefusal | None = None


@dataclass(frozen=True, slots=True)
class ChildPython:
    """(API 1.6) How to start a Python program of the plugin's own (`Plugin.python_child()`): `argv` runs Hermes'
    interpreter (append `-c ...`, `-m ...` or a script); `environ` is the environment Hermes gives its children
    (no provider credentials, the profile's `HERMES_HOME`) with the plugin's `[plugin] python` packages importable.
    Pass a credential the program needs in `environ` yourself, by name."""

    argv: tuple[str, ...]
    environ: Mapping[str, str]


@dataclass(frozen=True, slots=True)
class SessionFacts:
    """What Hermes knows about a stored session, read-only. `parent` is the session it was continued or
    delegated from; `delegated` says the parent delegated it (a subagent); `client` names the program
    that created it (`cli`, `tui`, `desktop`, a plugin's frontend)."""

    id: str
    source: str
    title: str = ""
    cwd: str = ""
    parent: str = ""
    delegated: bool = False
    client: str = ""
    started_at: float = 0.0
    cron_job: str = ""   # (1.6) the scheduler job a cron run's session belongs to


@dataclass(frozen=True, slots=True)
class PromptFacts:
    """What a prompt-section handler may look at: the new session, where it runs and who created it.
    `client` names the program that created the session (`cli`, `tui`, `desktop`, a plugin's frontend);
    `source` is how it started (`cli`, `oneshot`, `gateway`, `subagent`, `cron`, ...). (1.6) `terminal_backend` is
    where its commands run (`terminal.backend`: `local`, `docker`, a plugin's backend) and `terminal_home_mode`
    `terminal.home_mode` as set (`auto` when unset): a terminal backend's note to the model is written only while it is
    the one selected."""

    session_id: str
    platform: str
    source: str
    client: str = ""
    cwd: str = ""
    model: str = ""
    terminal_backend: str = "local"
    terminal_home_mode: str = "auto"


class Sessions(Protocol):
    """Read access to the profile's stored sessions. Every method answers None/empty when the session is
    unknown or the store cannot be read; none raises."""

    def get(self, session_id: str) -> SessionFacts | None:
        """The session's facts."""
        ...

    def lineage(self, session_id: str) -> tuple[str, ...]:
        """Every id the conversation had, oldest first (compression gives a conversation a new id);
        `(session_id,)` when it never changed."""
        ...

    def delegator(self, session_id: str) -> str:
        """The top session of a subagent's delegation chain, else *session_id*."""
        ...

    def resolve(self, name_or_id: str) -> str | None:
        """The live id of the session an id, a unique id prefix or a title names."""
        ...

    def silent_runs(self, *, limit: int = 1000) -> tuple[str, ...] | None:
        """(API 1.6) The newest scheduled and webhook runs (at most *limit*) whose final reply was a silence
        marker such as `[SILENT]` by Hermes' own rule, so nothing was delivered: their session ids, newest
        first. None when the store cannot be read."""
        ...

    def latest(self, sources: Sequence[str] = (), *, workspace: Path | None = None,
               resumable: bool = False) -> str | None:
        """The most recently active session of *sources*. A workspace limits the search to that
        Git checkout, or the exact folder outside Git. With resumable=True only listable
        conversations with messages are eligible, excluding hidden and archived sessions."""
        ...

    def record(self, source: str, title: str, text: str) -> str:
        """(API 1.6) The one write: file a delivery the plugin made (a notification's whole text) as a stored
        conversation of one assistant row, titled *title*, so a client can open it by the returned id. *source*
        is `cron` or one of the plugin's own `[[platform]]` names. Raises PluginError for another source or when
        the store cannot be written."""
        ...


class Cron(Protocol):
    """(API 1.6) The profile's scheduled jobs, for a plugin that schedules one of its own (`main`'s
    cron.plugin_api)."""

    def ensure(self, name: str, *, prompt: str, schedule: str, repeat: int | None = None,
               deliver: str | None = None, toolsets: Sequence[str] = ()) -> str:
        """The id of the job named exactly *name*, created when none is (as `hermes cron add` creates one: *schedule*
        such as `in 1m`, `every 2h` or a cron expression; *deliver* a platform such as `push`; *toolsets* the only
        toolsets its run may use). An existing job is returned as stored, never updated, disabled ones included.
        Raises PluginError when two or more jobs have that name (nothing is created), for a name with leading or
        trailing spaces, or when the job cannot be created (the reason the cronjob tool would give). Looking up and
        creating is not atomic across processes: a plugin that can race with itself serializes its own calls."""
        ...

    def scheduling_allowed(self) -> bool:
        """Whether a scheduled run may schedule jobs (`cron.allow_agent_scheduling`): a tool called inside one
        (`ToolCall.cron_job` set) asks before it schedules a job that could schedule the next."""
        ...


@dataclass(frozen=True, slots=True)
class BackendInfo:
    """(API 1.6) One selectable backend of a family: Hermes' own or an enabled plugin's. `available` False carries
    the `reason` it cannot run (the user-facing fix). `route_keys` are a delegation backend's own route-entry keys
    an editor may write."""

    name: str
    label: str
    summary: str = ""
    available: bool = True
    reason: str = ""
    route_keys: tuple[str, ...] = ()


class Backends(Protocol):
    """(API 1.6) The backend families' selection, and the settings of the plugin's own backends.

    A family is `terminal` (`terminal.backend`), `delegation` (`delegation.backend`) or `memory`. Every write goes
    to the profile's own config.yaml in one locked, comment-preserving transaction and raises `PluginError` with
    the reason on a package-manager-managed install."""

    def list(self, family: str) -> tuple[BackendInfo, ...]:
        """Hermes' own backends first (`default` for delegation), then every enabled plugin's, unavailable ones
        included with their reason."""
        ...

    def selected(self, family: str) -> str:
        """The family's saved choice (its config key as config.yaml has it now; Hermes' default when unset)."""
        ...

    def select(self, family: str, name: str, *, now: CommandCall | None = None) -> None:
        """Save *name* as the family's choice. Running sessions keep what they were built with (a delegation
        backend is part of the cached prompt) and pick it up from their next session; `now` (the command being
        run) asks for that conversation's tools to be rebuilt at its next turn instead (one prompt-cache break;
        never a fork's or a subagent's). Raises `PluginError` for a backend that cannot run, before anything is
        written, and when `now` names no conversation."""
        ...

    def section(self, family: str) -> Mapping[str, JsonValue]:
        """The family's whole config section (`delegation`, `terminal`) as config.yaml has it now, read-only:
        what the family's backends are handed when they route."""
        ...

    def config(self, name: str) -> Mapping[str, JsonValue]:
        """The settings block of backend *name*, one this plugin declares (a delegation backend's is
        `delegation.backends.<name>`), as config.yaml has it now; empty when unset."""
        ...

    def update_config(self, name: str, change: Callable[[dict[str, JsonValue]], None]) -> None:
        """Read-modify-write that block: *change* edits a copy in place, and the result is saved in one
        transaction. Only a backend this plugin declares; anything else raises `PluginError`."""
        ...


@dataclass(frozen=True, slots=True)
class ProviderRow:
    """(API 1.6) A model provider the profile can use now: Hermes' own or a plugin's with credentials present, or
    a custom endpoint (`custom` True, `base_url` set)."""

    id: str
    label: str
    custom: bool = False
    base_url: str = ""


class ModelFacts(Protocol):
    """(API 1.6) What Hermes knows about models, for a plugin's own model pickers (never a copy of the catalog)."""

    def providers(self) -> tuple[ProviderRow, ...]: ...

    def models(self, provider: str) -> tuple[str, ...]:
        """The models Hermes lists for *provider* (the catalog's, or the endpoint's when it lists them)."""
        ...

    def efforts(self, provider: str, model: str) -> tuple[str, ...]:
        """The reasoning levels *model* takes on *provider* (empty: none, or unknown)."""
        ...

    def known(self, provider: str) -> bool:
        """Whether *provider* names a provider or custom endpoint Hermes can resolve."""
        ...


@dataclass(frozen=True, slots=True)
class Profiles:
    """(API 1.6) The Hermes profiles on this machine and the one this command runs in."""

    names: tuple[str, ...]
    active: str


class Plugin(Protocol):
    """The plugin in one profile: who it is, its settings and data, and what Hermes does for it."""

    @property
    def id(self) -> str: ...

    @property
    def version(self) -> str: ...

    @property
    def root(self) -> Path:
        """The plugin's directory (read it, never write it: an update replaces it)."""
        ...

    @property
    def profile(self) -> str:
        """The profile's name (`default` for the root profile)."""
        ...

    @property
    def data_dir(self) -> Path:
        """`<profile>/plugin-data/<id>/`, created on first use; kept across updates, removed with the plugin
        only when the user asks. When only the folder the previous Hermes kept for the same id exists
        (`plugin-data/agent-plugin-<slug>-<digest>/`), that folder, opened in place."""
        ...

    def cache_dir(self, kind: str) -> Path:
        """(API 1.6) One of Hermes' own cache folders in the profile, created owner-only: `generated/audio`,
        `generated/images`, `generated/videos` (what generation tools make), `screenshots`, `images`, `audio`,
        `videos`, `documents` (the folders a `MEDIA:` line may name), `web` (page text kept for the agent). The
        plugin may write and prune its own files there; any other kind raises PluginError."""
        ...

    @property
    def home(self) -> Path:
        """(API 1.4) The profile's directory, for a plugin whose job is the profile itself (finding and cleaning
        up what sessions left in it). Hermes' own files there are not the plugin's to write."""
        ...

    @property
    def root_home(self) -> Path:
        """(API 1.6) The root profile's directory (equal to `home` in the root profile), for a store a named
        profile inherits from the root (`main`'s google accounts). Hermes' own files there are not the plugin's
        to write."""
        ...

    @property
    def settings(self) -> Mapping[str, Any]:
        """The declared settings as the user set them (else their `env`, else their default), read now. (1.6) A
        `strict` setting whose stored value does not fit raises `SettingError` when it is read (the rest of the
        mapping reads normally); `config` names where else the value may be stored; `env_first` lets the
        variable win over a stored value."""
        ...

    @property
    def log(self) -> logging.Logger:
        """Writes to the profile's log, tagged with the plugin's id."""
        ...

    @property
    def sessions(self) -> Sessions: ...

    @property
    def cron(self) -> Cron:
        """(API 1.6) The profile's scheduled jobs."""
        ...

    def secret(self, name: str) -> str | None:
        """A secret declared in `[plugin] secrets`, from the profile's `.env` or the environment. Asking for
        an undeclared name raises PluginError."""
        ...

    def auth_state(self, name: str) -> Mapping[str, Any] | None:
        """(API 1.1) The sign-in state the plugin keeps in Hermes' credential store under *name* (declared in
        `[plugin] auth`; `auth.json` `providers.<name>`, where `main`'s plugins kept theirs), or None."""
        ...

    def set_auth_state(self, name: str, state: Mapping[str, Any] | None) -> None:
        """(API 1.1) Replace (None: remove) that state, in one locked write of the store. An undeclared name
        raises PluginError."""
        ...

    def set_setting(self, key: str, value: Any) -> None:
        """Save one of the plugin's declared settings (what `hermes plugins config` would save): a `secret`
        setting goes to the profile's `.env`, the others to `config.yaml`. An undeclared key, or a value not of
        the declared type, raises PluginError."""
        ...

    def emit(self, session_id: str, event: str, payload: Mapping[str, Any]) -> bool:
        """Send event *event* (declared in `events`) to every client showing *session_id*. True when one
        was; False when none is (or no client is attached in this process)."""
        ...

    def complete(self, task: str, system: str, user: str, *, json: bool = False, max_tokens: int | None = None,
                 timeout: float | None = None, temperature: float | None = None,
                 images: Sequence[tuple[str, bytes]] = ()) -> Completion:
        """One call to the model of side task *task* (declared in `[[task]]`: `auxiliary.<task>` in config,
        else the main model). Raises NoModel when none is configured, PluginError when the call fails.

        (1.6) *images* are `(mime type, bytes)` pictures sent after *user* (the model must read pictures). An empty
        *system* sends no system message.
        *timeout* and *temperature* are the plugin's defaults: `auxiliary.<task>.timeout` / `.temperature` win, and
        for a task declared with `inherit`, so do the inherited task's (`auxiliary.vision.temperature`)."""
        ...

    def check_url(self, url: str, *, private_ok: bool = True) -> UrlVerdict:
        """(API 1.6) Whether Hermes' browser would open *url*, by the floors its own browser tools apply: a URL that
        carries a credential, a cloud-metadata address, then (unless *private_ok*, for a browser that runs on this
        machine) a private address, then the user's `security.website_blocklist`. Only *url* itself is judged: a
        redirect or an in-page navigation is the caller's to check."""
        ...

    def redact(self, text: str) -> str:
        """*text* with secrets (keys, tokens, passwords) masked as Hermes masks its own logs."""
        ...

    def redact_value(self, value: JsonValue) -> JsonValue:
        """(API 1.6) A copy of a config-shaped value (mappings, lists, scalars) with every value under a
        credential-named key masked, as `hermes config show` shows it (`sk-p...7890`)."""
        ...

    def program(self, name: str) -> Path | None:
        """A program Hermes provisions (`node`, `uv`), installing it when allowed; else one on PATH; else None.
        `chromium` is the browser Hermes' own browser tool launches for this profile (`browser.executable_path`,
        Hermes' Chromium, the Docker image's); a pinned path that is not a browser raises `PluginError`."""
        ...

    def python_child(self) -> ChildPython:
        """(API 1.6) How to start a Python child that imports the plugin's packages (a helper that outlives one
        call: a bot, a server). The child is the plugin's to stop."""
        ...

    @property
    def backends(self) -> Backends:
        """(API 1.6) Backend selection and the plugin's own backends' settings."""
        ...

    @property
    def state(self) -> object:
        """(API 1.6) What `[plugin] setup` returned in this process (None without one, or before it ran): the
        plugin's own objects that outlive one call (running jobs, a client), owned by this activation. Close what
        it holds in an `on_close` callback."""
        ...

    @property
    def models(self) -> ModelFacts:
        """(API 1.6) The profile's model providers, their models and reasoning levels, for the plugin's own
        pickers and checks."""
        ...

    def profiles(self) -> Profiles:
        """(API 1.6) The Hermes profiles on this machine, and this one."""
        ...

    def on_close(self, callback: Callable[[], None]) -> None:
        """Run *callback* when the plugin stops in this process (disabled, updated, the process ends).
        Callbacks run newest first; one that raises is logged and the rest still run."""
        ...


@dataclass(frozen=True, slots=True)
class ToolCall:
    """One call of a plugin tool. `progress(text)` shows a line under the tool while it runs. `surface` (1.6) is
    where the conversation is shown (`cli`, `tui`, `desktop`, `telegram`, ..., `cron`, `api_server`): equal to
    `platform` except in a delegated child, whose `platform` is `subagent` (main's `session_surface()`)."""

    name: str
    plugin: Plugin
    session_id: str = ""
    call_id: str = ""
    cwd: Path = field(default_factory=Path.cwd)
    platform: str = "cli"
    progress: Callable[[str], None] = lambda text: None
    surface: str = ""
    mask: Callable[[str], str] = lambda text: text

    def redact(self, text: str) -> str:
        """(API 1.6) *text* as a browser result may reach the model: secrets masked (`Plugin.redact`), and every
        value `browser_vault` filled into a page in this conversation, wherever it appears (a page that echoes a
        typed password, a URL that carries it)."""
        return self.mask(text)


@dataclass(frozen=True, slots=True)
class Choice:
    """(API 1.6) One answer a picker offers: `value` is what the call returns."""

    value: str
    label: str
    description: str = ""


def _nobody(title: str, choices: Sequence[Choice]) -> str | None:
    return None


@dataclass(frozen=True, slots=True)
class CommandCall:
    """One `/command` typed in a chat. `args` is the text after the command's name. `surface` (1.6) is where the
    conversation is shown (equal to `platform` except in a delegated child, whose `platform` is `subagent`)."""

    name: str
    args: str
    plugin: Plugin
    session_id: str = ""
    platform: str = "cli"
    surface: str = ""
    ask: Callable[[str, Sequence[Choice]], str | None] = _nobody

    def ask_choice(self, title: str, choices: Sequence[Choice]) -> str | None:
        """(API 1.6) Put *title* and *choices* to the person who typed the command and return the chosen value,
        or None when they cancelled or nothing on this surface can ask (then answer with text that says how to
        choose by typing the command's arguments)."""
        return self.ask(title, choices)


@dataclass(frozen=True, slots=True)
class RpcCall:
    """One call of a plugin RPC method by a client. `session_id` is the session the client named, if any."""

    method: str
    plugin: Plugin
    session_id: str = ""
    client: str = ""


class CliUI(Protocol):
    """(API 1.6) The terminal's pickers, as `hermes setup` draws them (arrow keys, or a numbered list without a
    terminal). Each returns None (or False) when the person cancels."""

    def choose(self, title: str, choices: Sequence[Choice], *, selected: str = "") -> str | None: ...

    def checklist(self, title: str, choices: Sequence[Choice], *,
                  selected: Sequence[str] = ()) -> tuple[str, ...] | None: ...

    def ask(self, prompt: str, *, default: str = "", secret: bool = False) -> str | None: ...

    def confirm(self, prompt: str, *, default: bool = False) -> bool: ...


def _no_installer(name: str) -> Path:
    raise PluginError(f"{name} cannot be installed from here: run `hermes` on the machine itself")


@dataclass(frozen=True, slots=True)
class CliContext:
    """`hermes <command>` running. `hermes` is how to run this same Hermes for this profile (argv), for a
    program the plugin starts that calls back into Hermes. (1.6) `ui` asks on the terminal (None without one)."""

    plugin: Plugin
    hermes: tuple[str, ...]
    environ: Mapping[str, str]
    home: Path
    new_worktree: Callable[[Path], Path] | None = None
    """Make an isolated checkout for a new chat, starting at the named folder's HEAD."""
    ui: CliUI | None = None
    install_program: Callable[[str], Path] = _no_installer
    """(API 1.6) Install a program Hermes provisions (`chromium`, `node`, `uv`, ...) now, as `hermes` itself would
    on first use, and return its path; raises PluginError with the reason. For a setup command the person ran."""
