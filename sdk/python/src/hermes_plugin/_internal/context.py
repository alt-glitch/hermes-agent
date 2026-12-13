"""What a plugin's code is handed: its own handle (`Plugin`) and, per call, a context naming the call.

Every value here is plain data or a method whose arguments and results are JSON values, so the same
API can later be served to a plugin running in another process.
"""

import logging
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol


class PluginError(Exception):
    """A failure the plugin reports in words a person should read (a tool's, a command's, an RPC's)."""


class ToolError(PluginError):
    """Raised by a tool handler: the model is told *message* as the tool's error, nothing is logged."""


class RpcError(PluginError):
    """Raised by an RPC handler: the client gets an `invalid_params` error with *message*."""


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


@dataclass(frozen=True, slots=True)
class PromptFacts:
    """What a prompt-section handler may look at: the new session, where it runs and who created it.
    `client` names the program that created the session (`cli`, `tui`, `desktop`, a plugin's frontend);
    `source` is how it started (`cli`, `oneshot`, `gateway`, `subagent`, `cron`, ...)."""

    session_id: str
    platform: str
    source: str
    client: str = ""
    cwd: str = ""
    model: str = ""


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

    @property
    def home(self) -> Path:
        """(API 1.4) The profile's directory, for a plugin whose job is the profile itself (finding and cleaning
        up what sessions left in it). Hermes' own files there are not the plugin's to write."""
        ...

    @property
    def profiles(self) -> tuple[str, ...]:
        """(API 1.6) Every live profile of this Hermes install, `default` first: what a client that serves
        several profiles (the mobile apps' setup screen) offers to choose from."""
        ...

    @property
    def settings(self) -> Mapping[str, Any]:
        """The declared settings as the user set them (else their `env`, else their default), read now."""
        ...

    @property
    def log(self) -> logging.Logger:
        """Writes to the profile's log, tagged with the plugin's id."""
        ...

    @property
    def sessions(self) -> Sessions: ...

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
                 timeout: float | None = None) -> Completion:
        """One call to the model of side task *task* (declared in `[[task]]`: `auxiliary.<task>` in config,
        else the main model). Raises NoModel when none is configured, PluginError when the call fails."""
        ...

    def redact(self, text: str) -> str:
        """*text* with secrets (keys, tokens, passwords) masked as Hermes masks its own logs."""
        ...

    def program(self, name: str) -> Path | None:
        """A program Hermes provisions (`node`, `uv`), installing it when allowed; else one on PATH; else None.
        `chromium` is the browser Hermes' own browser tool launches for this profile (`browser.executable_path`,
        Hermes' Chromium, the Docker image's); a pinned path that is not a browser raises `PluginError`."""
        ...

    def on_close(self, callback: Callable[[], None]) -> None:
        """Run *callback* when the plugin stops in this process (disabled, updated, the process ends).
        Callbacks run newest first; one that raises is logged and the rest still run."""
        ...


@dataclass(frozen=True, slots=True)
class ToolCall:
    """One call of a plugin tool. `progress(text)` shows a line under the tool while it runs."""

    name: str
    plugin: Plugin
    session_id: str = ""
    call_id: str = ""
    cwd: Path = field(default_factory=Path.cwd)
    platform: str = "cli"
    progress: Callable[[str], None] = lambda text: None


@dataclass(frozen=True, slots=True)
class CommandCall:
    """One `/command` typed in a chat. `args` is the text after the command's name."""

    name: str
    args: str
    plugin: Plugin
    session_id: str = ""
    platform: str = "cli"


@dataclass(frozen=True, slots=True)
class RpcCall:
    """One call of a plugin RPC method by a client. `session_id` is the session the client named, if any."""

    method: str
    plugin: Plugin
    session_id: str = ""
    client: str = ""


@dataclass(frozen=True, slots=True)
class CliContext:
    """`hermes <command>` running. `hermes` is how to run this same Hermes for this profile (argv), for a
    program the plugin starts that calls back into Hermes."""

    plugin: Plugin
    hermes: tuple[str, ...]
    environ: Mapping[str, str]
    home: Path
    new_worktree: Callable[[Path], Path] | None = None
    """Make an isolated checkout for a new chat, starting at the named folder's HEAD."""
