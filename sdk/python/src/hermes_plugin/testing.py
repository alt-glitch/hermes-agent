"""Testing a plugin without Hermes: a `FakePlugin` handle and a loader that imports the plugin directory the way
Hermes does (as a package, so its modules import each other relatively).

    from hermes_plugin.testing import FakePlugin, load

    plugin = load("path/to/my-plugin")
    handle = FakePlugin.for_manifest(plugin.manifest, tmp_path, settings={"greeting": "Hi"})
    assert plugin.tool("greet", {"name": "Ada"}, handle) == "Hi, Ada!"

`FakePlugin` records what the plugin emitted (`emitted`) and answers `complete` with the function you give it
(or raises `NoModel`).
"""

import importlib
import importlib.machinery
import importlib.util
import logging
import os
import shutil
import sys
import types
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from hermes_plugin._internal.context import (
    ChildPython,
    CommandCall,
    Completion,
    NoModel,
    PluginError,
    RpcCall,
    SessionFacts,
    ToolCall,
    UrlRefusal,
    UrlVerdict,
)
from hermes_plugin._internal.manifest import Manifest, Ref
from hermes_plugin._internal.manifest import load as load_manifest


@dataclass
class FakeSessions:
    """Sessions as a test describes them: `facts` by id, `lineages` (root first) by any of their ids."""

    facts: dict[str, SessionFacts] = field(default_factory=dict)
    lineages: list[tuple[str, ...]] = field(default_factory=list)
    silent: tuple[str, ...] = ()
    recorded: list[tuple[str, str, str, str]] = field(default_factory=list)   # (id, source, title, text)

    def get(self, session_id: str) -> SessionFacts | None:
        return self.facts.get(session_id)

    def lineage(self, session_id: str) -> tuple[str, ...]:
        return next((line for line in self.lineages if session_id in line), (session_id,) if session_id else ())

    def delegator(self, session_id: str) -> str:
        facts = self.facts.get(session_id)
        return self.delegator(facts.parent) if facts and facts.delegated and facts.parent else session_id

    def resolve(self, name_or_id: str) -> str | None:
        found = next((f.id for f in self.facts.values() if name_or_id in (f.id, f.title)), None)
        return self.lineage(found)[-1] if found else None

    def silent_runs(self, *, limit: int = 1000) -> tuple[str, ...] | None:
        return self.silent[:limit]

    def latest(self, sources: Sequence[str] = (), *, workspace: Path | None = None,
               resumable: bool = False) -> str | None:
        rows = [f for f in self.facts.values() if not sources or f.source in sources
                or (f.source == "local" and f.client in sources)]
        if workspace is not None:
            rows = [f for f in rows if f.cwd and Path(f.cwd) == workspace]
        return max(rows, key=lambda f: f.started_at).id if rows else None

    def record(self, source: str, title: str, text: str) -> str:
        """Kept in `facts` (and `recorded`, with the text) under a new id."""
        session_id = f"recorded-{len(self.recorded) + 1}"
        self.facts[session_id] = SessionFacts(id=session_id, source=source, title=title)
        self.recorded.append((session_id, source, title, text))
        return session_id


@dataclass(frozen=True)
class FakeJob:
    """A job `FakeCron.ensure` created: what it was ensured with."""

    name: str
    prompt: str = ""
    schedule: str = ""
    repeat: int | None = None
    deliver: str | None = None
    toolsets: tuple[str, ...] = ()


@dataclass
class FakeCron:
    """Jobs as a test describes them, by id."""

    jobs: dict[str, FakeJob] = field(default_factory=dict)
    allowed: bool = False

    def ensure(self, name: str, *, prompt: str, schedule: str, repeat: int | None = None,
               deliver: str | None = None, toolsets: Sequence[str] = ()) -> str:
        if not name or name != name.strip():
            raise PluginError(f"a job name must not be empty or start or end with a space: {name!r}")
        named = [job_id for job_id, job in self.jobs.items() if job.name == name]
        if len(named) > 1:
            raise PluginError(f"{len(named)} scheduled jobs are named {name!r}")
        if named:
            return named[0]
        job_id = f"job-{len(self.jobs) + 1}"
        self.jobs[job_id] = FakeJob(name, prompt, schedule, repeat, deliver, tuple(toolsets))
        return job_id

    def scheduling_allowed(self) -> bool:
        return self.allowed


@dataclass
class FakePlugin:
    """A `hermes_plugin.Plugin` for tests: values in, a record of what came out."""

    id: str
    root: Path
    data_dir: Path
    home: Path = Path(".")
    root_home: Path = Path(".")
    version: str = "0"
    profile: str = "default"
    settings: Mapping[str, Any] = field(default_factory=dict)
    secrets: Mapping[str, str] = field(default_factory=dict)
    events: Sequence[str] = ()
    sessions: FakeSessions = field(default_factory=FakeSessions)
    cron: FakeCron = field(default_factory=FakeCron)
    state: object = None   # what the plugin's `setup` returned, when the test ran it
    completer: Callable[[str, str, str, bool], Completion] | None = None
    emitted: list[tuple[str, str, Mapping[str, Any]]] = field(default_factory=list)
    auth: dict[str, Mapping[str, Any]] = field(default_factory=dict)
    closers: list[Callable[[], None]] = field(default_factory=list)
    refused_urls: Mapping[str, UrlRefusal] = field(default_factory=dict)
    images_sent: list[tuple[str, bytes]] = field(default_factory=list)
    log: logging.Logger = field(default_factory=lambda: logging.getLogger("hermes.plugins.test"))

    @classmethod
    def for_manifest(cls, manifest: Manifest, data_dir: Path, *, root: Path | None = None,
                     settings: Mapping[str, Any] | None = None, **values: Any) -> FakePlugin:
        """A handle for *manifest*, its settings at their defaults unless *settings* says otherwise."""
        merged = {s.key: s.default for s in manifest.settings} | dict(settings or {})
        data_dir.mkdir(parents=True, exist_ok=True)
        return cls(id=manifest.id, root=root or Path("."), data_dir=data_dir, version=manifest.version,
                   settings=merged, events=manifest.events, **values)

    def secret(self, name: str) -> str | None:
        return self.secrets.get(name)

    def set_setting(self, key: str, value: Any) -> None:
        self.settings = {**self.settings, key: value}

    def auth_state(self, name: str) -> Mapping[str, Any] | None:
        return self.auth.get(name)

    def set_auth_state(self, name: str, state: Mapping[str, Any] | None) -> None:
        if state is None:
            self.auth.pop(name, None)
        else:
            self.auth[name] = dict(state)

    def emit(self, session_id: str, event: str, payload: Mapping[str, Any]) -> bool:
        if self.events and event not in self.events:
            raise PluginError(f"{event!r} is not declared in events")
        self.emitted.append((session_id, event, dict(payload)))
        return True

    def complete(self, task: str, system: str, user: str, *, json: bool = False, max_tokens: int | None = None,
                 timeout: float | None = None, temperature: float | None = None,
                 images: Sequence[tuple[str, bytes]] = ()) -> Completion:
        if self.completer is None:
            raise NoModel("no model in this test")
        self.images_sent.extend(images)
        return self.completer(task, system, user, json)

    def check_url(self, url: str, *, private_ok: bool = True) -> UrlVerdict:
        return UrlVerdict(url, self.refused_urls.get(url))

    def redact(self, text: str) -> str:
        return text

    def program(self, name: str) -> Path | None:
        found = shutil.which(name)
        return Path(found) if found else None

    def python_child(self) -> ChildPython:
        """This test's interpreter with the test's import path (the plugin's packages are what the test has
        installed)."""
        return ChildPython((sys.executable, "-P"), {"PYTHONPATH": os.pathsep.join(p for p in sys.path if p)})

    def on_close(self, callback: Callable[[], None]) -> None:
        self.closers.append(callback)

    def close(self) -> None:
        while self.closers:
            self.closers.pop()()


@dataclass
class LoadedPlugin:
    """A plugin directory imported for a test."""

    manifest: Manifest
    package: str

    def function(self, ref: Ref) -> Callable[..., Any]:
        return getattr(importlib.import_module(f"{self.package}.{ref.module}"), ref.attribute)

    def tool(self, name: str, args: Mapping[str, Any], plugin: Any, **call: Any) -> Any:
        """Call tool *name* as Hermes would (`call` fills `ToolCall`: session_id, cwd, platform ...)."""
        tool = next(t for t in self.manifest.tools if t.name == name)
        return self.function(tool.handler)(dict(args), ToolCall(name=name, plugin=plugin, **call))

    def command(self, name: str, args: str, plugin: Any, **call: Any) -> Any:
        command = next(c for c in self.manifest.commands if c.name == name)
        return self.function(command.handler)(CommandCall(name=name, args=args, plugin=plugin, **call))

    def rpc(self, method: str, params: Mapping[str, Any], plugin: Any, **call: Any) -> Any:
        row = next(r for r in self.manifest.rpc if r.method == method)
        return self.function(row.handler)(dict(params), RpcCall(method=method, plugin=plugin, **call))


def load(directory: str | Path) -> LoadedPlugin:
    """Parse *directory*'s plugin.toml and import the directory as a package."""
    root = Path(directory).resolve()
    manifest = load_manifest(root)
    namespace = "hermes_plugin_tests"
    if namespace not in sys.modules:
        module = types.ModuleType(namespace)
        module.__path__ = []
        sys.modules[namespace] = module
    package = f"{namespace}.{manifest.id.replace('-', '_')}"
    if package not in sys.modules:
        init = root / "__init__.py"
        if init.is_file():
            spec = importlib.util.spec_from_file_location(package, init, submodule_search_locations=[str(root)])
        else:
            spec = importlib.machinery.ModuleSpec(package, None, is_package=True)
            spec.submodule_search_locations = [str(root)]
        assert spec is not None
        module = importlib.util.module_from_spec(spec)
        sys.modules[package] = module
        if spec.loader is not None:
            spec.loader.exec_module(module)
    return LoadedPlugin(manifest, package)
