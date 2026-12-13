"""The bodies of `hermes pm install|status|env|doctor|repair|gc|environment`."""

import argparse
import contextlib
import json
import os
import sys
import time
from collections.abc import Sequence
from pathlib import Path
from typing import TextIO

from pm.artifacts.packages import PACKAGES, Role, closure, get
from pm.artifacts.target import Target
from pm.disk.lease import Lease
from pm.disk.receipt import Receipt
from pm.disk.store import StoreState
from pm.environments.generation import Family
from pm.environments.install import Session, selected_tools, tool_env_of
from pm.environments.state import InstallState, normalize
from pm.environments.venv import build as build_venv
from pm.environments.venv import child_env, inputs_digest
from pm.errors import InstallError
from pm.layout import Layout

_TEST_GROUPS = ("dev", "test")
_DEVELOPER_TOOLS = ("just",)


# --- progress ------------------------------------------------------------------------------


class Progress:
    """Download progress for one package: redrawn in place on a terminal, one line per 4 MiB in
    a piped log."""

    def __init__(self, name: str) -> None:
        self.name = name
        self.stream = next((s for s in (sys.stdout, sys.stderr) if _isatty(s)), None)
        self.last, self.last_time = 0, 0.0

    def __call__(self, done: int, total: int) -> None:
        if total <= 0:
            return
        if done < total:
            if self.stream is not None:
                if time.monotonic() - self.last_time < 0.1:
                    return
                self.last_time = time.monotonic()
            elif done - self.last < 4 * 1024 * 1024:
                return
        self.last = done
        mib = 1024 * 1024
        self._write(f"  {self.name}: {done / total * 100:5.1f}%  {done / mib:.1f} MiB / {total / mib:.1f} MiB")

    def _write(self, line: str) -> None:
        if self.stream is not None:
            self.stream.write("\r\x1b[2K" + line)
            self.stream.flush()
        else:
            print(line, flush=True)

    def finish(self) -> None:
        if self.stream is not None and self.last:
            self.stream.write("\r\x1b[2K")
            self.stream.flush()


def _isatty(stream: TextIO) -> bool:
    try:
        return stream.isatty()
    except (AttributeError, ValueError):
        return False


# --- install -------------------------------------------------------------------------------


def _flag_error(args: argparse.Namespace, session: Session | None) -> str | None:
    names, extras, target = args.names, args.extra, args.target
    if target:
        try:
            Target.parse(target)
        except ValueError as error:
            return str(error)
        if not names:
            return "--target requires explicit package names"
    if args.test_environment is not None and (extras or target or names or args.tools_only):
        return ("--test-environment builds beside the default closure; it does not take names, --extra, "
                "--target, or --tools-only")
    if args.tools_only and (extras or target or names):
        return "--tools-only installs the tool closure and then stops; it does not take names, --extra, or --target"
    if args.trust_recorded and (extras or target or names):
        return ("--trust-recorded installs the default closure and then stops; it does not take names, "
                "--extra, or --target")
    if extras and target:
        return "--extra syncs this install's venv and cannot combine with --target"
    if args.without and (extras or target or names):
        return "--without shapes the default closure; it does not take names, --extra, or --target"
    if args.without and session is not None:
        _packages, _extras, unknown = _split_without(session, args.without)
        if unknown:
            defaults = ", ".join(n for n in session.lock.names if n in PACKAGES and get(n).role is Role.DEFAULT)
            droppable = ", ".join(sorted(session.project().droppable()))
            return (f"--without accepts only optional default packages ({defaults}) or extras outside [all] "
                    f"({droppable}); not {', '.join(unknown)}")
    return None


def _split_without(session: Session, names: list[str]) -> tuple[list[str], list[str], list[str]]:
    droppable = session.project().droppable()
    packages, extras, unknown = [], [], []
    for raw in names:
        name = "chromium" if raw == "agent-browser" else raw
        if name in PACKAGES and get(name).role is Role.DEFAULT:
            packages.append(name)
        elif normalize(name) in droppable:
            extras.append(normalize(name))
        else:
            unknown.append(raw)
    return packages, extras, unknown


def install(args: argparse.Namespace) -> int:
    args.names = ["chromium" if n == "agent-browser" else n for n in args.names or ()]
    args.extra = list(dict.fromkeys(args.extra or ()))
    if error := _flag_error(args, None):
        print(f"✗ {error}")
        return 1
    session = Session(Layout.resolve(), trust_recorded=args.trust_recorded)
    if error := _flag_error(args, session):
        print(f"✗ {error}")
        return 1
    if args.target:
        return _stage_cross(session, args.names, Target.parse(args.target))
    bare = not args.names and not args.extra
    if bare and not args.without and _bare_is_current(session, args):
        return 0
    receipt = Receipt("sync")
    code = 1
    try:
        with session.lock_install() as lease:
            code = _install_locked(session, lease, args, receipt)
    finally:
        receipt.finish(session.layout.receipts, code)
    return code


def _bare_is_current(session: Session, args: argparse.Namespace) -> bool:
    """A no-op writes nothing. Only shell activation can skip checking the recorded digests."""
    if not session.layout.store.is_dir() or not session.layout.state.is_dir():
        return False
    if (session.layout.store / "facts.json").exists() or (session.layout.state / "facts.json").exists():
        return False  # main's records are still to be taken over
    state, records = session.state_dir.read(), session.store.read()
    roots = session.required() + _developer_tools(session, args)
    defaults = [] if args.tools_only else session.defaults(state)
    for name in closure(roots + defaults):
        entry = session.current_entry(name, state, records)
        if entry is None or not (session.trust_recorded or session.store.usable(entry, get(name), session.target)):
            return False
    if not args.tools_only and not (session.venv_current(state, records) and launcher_current(session)):
        return False
    if args.test_environment is not None and not _test_current(session, args.test_environment, state, records):
        return False
    for name in roots:
        print(f"✓ {name}")
    if not args.tools_only:
        print("✓ venv")
        if args.test_environment is not None:
            print("✓ test environment")
    for name in defaults:
        print(f"✓ {name}")
    return True


def _developer_tools(session: Session, args: argparse.Namespace) -> list[str]:
    """The tools a test environment's developer also gets (`just` runs the repo's recipes)."""
    return [n for n in _DEVELOPER_TOOLS if session.supported(n)] if args.test_environment is not None else []


def _install_tools(session: Session, lease: Lease, names: list[str], receipt: Receipt) -> int:
    failed = 0
    for name in names:
        progress = Progress(name)
        before = session.state_dir.read().tools.get(name)
        try:
            entry = session.install_tool(lease, name, progress)
            progress.finish()
            print(f"✓ {name}", flush=True)
            if entry.name != before:
                receipt.step(f"install {name}", True, entry.name)
                receipt.changed = True
        except InstallError as error:
            progress.finish()
            print(f"✗ {error}", flush=True)
            receipt.step(f"install {name}", False, str(error))
            failed += 1
    return failed


def _install_locked(session: Session, lease: Lease, args: argparse.Namespace, receipt: Receipt) -> int:
    state = session.state_dir.read()
    if args.without:
        packages, extras, _ = _split_without(session, args.without)
        state = state.decline(packages).remove_extras(extras)
    if args.names:
        state = state.accept(args.names)
    if args.extra:
        state = state.add_extras(args.extra)
    if session.state_dir.write(lease, state):
        receipt.changed = True
    if args.names:
        unknown = [n for n in args.names if n not in PACKAGES]
        for name in unknown:
            print(f"✗ {name}: not a pm package (known: {', '.join(sorted(PACKAGES))})")
        if unknown:
            return 1
        names = closure(args.names)
        failed = _install_tools(session, lease, names, receipt)
        if "python" in names and publish_launchers(session, existing_only=True):
            receipt.changed = True
        return 1 if failed else 0
    roots = session.required() + _developer_tools(session, args)
    shown = [n for n in closure(roots) if n in roots or get(n).role is not Role.INTERNAL]
    hidden = [n for n in closure(roots) if n not in shown]
    if _install_tools(session, lease, shown, receipt) or _quiet_tools(session, lease, hidden, receipt):
        return 1
    if args.tools_only:
        _install_defaults(session, lease, receipt)
        return 0
    failed = 0
    try:
        session.sync_venv(lease, receipt)
        if publish_launchers(session):
            receipt.changed = True
        print(f"✓ venv{' +' + ' +'.join(args.extra) if args.extra else ''}")
    except InstallError as error:
        print(f"✗ {error}")
        receipt.step("venv", False, str(error))
        failed += 1
    if args.test_environment is not None and not failed:
        try:
            _ensure_test_environment(session, lease, args.test_environment, receipt)
            print("✓ test environment")
        except InstallError as error:
            print(f"✗ {error}")
            failed += 1
    if not failed and not args.extra:
        _install_defaults(session, lease, receipt)
    return 1 if failed else 0


def launcher(session: Session) -> tuple[Path, bytes] | None:
    """`<checkout>/.hermes/bin/hermes` (`hermes.cmd` on Windows) and its bytes: the store Python
    runs `pm.environments.boot` from this checkout. Installers link `~/.local/bin/hermes` (or put the folder on
    the Windows PATH) to it."""
    import shlex

    from pm.environments.boot import launcher_command

    state, records = session.state_dir.read(), session.store.read()
    python = session.current_entry("python", state, records)
    if python is None:
        return None
    command = launcher_command(session.tool("python", python).executable, session.layout.checkout / "src")
    folder = session.layout.checkout / ".hermes" / "bin"
    if os.name == "nt":
        line = subprocess_line(command)
        return folder / "hermes.cmd", f"@echo off\r\n{line} %*\r\nexit /b %ERRORLEVEL%\r\n".encode()
    return folder / "hermes", f"#!/bin/sh\nexec {shlex.join(command)} \"$@\"\n".encode()


def launcher_current(session: Session) -> bool:
    wanted = launcher(session)
    try:
        return (wanted is not None and (os.name == "nt" or os.access(wanted[0], os.X_OK))
                and wanted[0].read_bytes() == wanted[1])
    except OSError:
        return False


def publish_launchers(session: Session, *, existing_only: bool = False) -> bool:
    from pm.disk.fs import atomic_write

    wanted = launcher(session)
    if wanted is None or (existing_only and not wanted[0].exists()) or launcher_current(session):
        return False
    atomic_write(wanted[0], wanted[1], mode=0o755)
    return True


def subprocess_line(command: list[str]) -> str:
    import subprocess

    return subprocess.list2cmdline(command)


def _quiet_tools(session: Session, lease: Lease, names: list[str], receipt: Receipt) -> int:
    for name in names:
        try:
            session.install_tool(lease, name, None)
        except InstallError as error:
            print(f"✗ {error}")
            receipt.step(f"install {name}", False, str(error))
            return 1
    return 0


def _install_defaults(session: Session, lease: Lease, receipt: Receipt) -> None:
    """Optional defaults (the browser, computer use): a failure warns and never fails the install."""
    for name in session.defaults(session.state_dir.read()):
        if _install_tools(session, lease, [name], receipt):
            message = (f"optional {name} was not installed; its tools stay unavailable until "
                       f"`hermes pm install {name}` succeeds")
            print(f"⚠ {message}", flush=True)
            receipt.warn(message)


def _stage_cross(session: Session, names: list[str], target: Target) -> int:
    """Publish entries for another target (bundle CI); no install state names them."""
    cross = Session(Layout.resolve(target=target))
    failed = 0
    with cross.lock_store() as store_lease:
        for name in closure(names):
            try:
                pin = cross._pin(name)
                entry = cross.store.ensure(store_lease, get(name), pin, target, "",
                                           mirror_file=cross.layout.mirror_file, progress=Progress(name))
                print(f"✓ {name} (staged for {target.value}: {entry.name})")
            except InstallError as error:
                print(f"✗ {error}")
                failed += 1
    del session
    return 1 if failed else 0


# --- test environment ----------------------------------------------------------------------


type _TestPlan = tuple[str, frozenset[str], tuple[str, ...]]


def _test_plan(session: Session, raw: str, state: InstallState, records: StoreState) -> _TestPlan | None:
    project = session.project()
    wanted = [e.strip() for e in raw.split(",") if e.strip()] or ["all"]
    extras = frozenset(normalize(e) for e in wanted if normalize(e) in project.extras)
    groups = tuple(g for g in _TEST_GROUPS if g in _declared_groups(session.layout.checkout))
    python, uv = session.current_entry("python", state, records), session.current_entry("uv", state, records)
    if python is None or uv is None:
        return None
    inputs = inputs_digest(session.layout.checkout, extras=extras, groups=groups,
                           python=f"{python.name}:{python.digest}", uv=uv.name)
    return inputs, extras, groups


def _declared_groups(checkout: Path) -> frozenset[str]:
    import tomllib

    with (checkout / "pyproject.toml").open("rb") as handle:
        return frozenset((tomllib.load(handle).get("dependency-groups") or {}).keys())


def _test_current(session: Session, raw: str, state: InstallState, records: StoreState) -> bool:
    plan = _test_plan(session, raw, state, records)
    selected = Family(session.layout.test_family).selected()
    return plan is not None and selected is not None and selected.manifest.get("inputs") == plan[0]


def _ensure_test_environment(session: Session, lease: Lease, raw: str, receipt: Receipt) -> None:
    state, records = session.state_dir.read(), session.store.read()
    plan = _test_plan(session, raw, state, records)
    if plan is None:
        raise InstallError("test environment", "python and uv are not installed")
    inputs, extras, groups = plan
    family = Family(session.layout.test_family)
    selected = family.selected()
    if selected is not None and selected.manifest.get("inputs") == inputs:
        return
    python, uv = session.runtime(lease)
    with family.acquire(on_wait=session.waiting("test environment")) as family_lease:
        build_venv(family, family_lease, python=python.executable, uv=uv.executable,
                   checkout=session.layout.checkout, inputs=inputs, extras=extras, groups=groups,
                   env=child_env(session.layout.environ, uv_cache=session.layout.uv_cache,
                                 extra=tool_env_of([python, uv])))
    receipt.changed = True


# --- status, env, doctor -------------------------------------------------------------------


def env(args: argparse.Namespace) -> int:
    layout = Layout.resolve()
    tools = selected_tools(layout, args.names)
    # Each package prepends its PATH entries, so the last one composed comes first.
    composed = tool_env_of(list(reversed(tools)))
    print(json.dumps(composed, indent=2, sort_keys=True))
    return 0


def doctor(args: argparse.Namespace) -> int:
    session = Session(Layout.resolve())
    inventory = session.inventory()
    bad = 0
    for name in session.lock.names:
        if name not in PACKAGES:
            continue
        package, target = get(name), session.target
        soft = package.role in (Role.OPTIONAL, Role.DEFAULT, Role.INTERNAL)
        if not session.supported(name):
            pinned = ", ".join(sorted(t.value for t in session.lock[name].targets))
            print(f"- {name}: n/a on {target.value} (pinned for {pinned})")
            continue
        store, entry = inventory.get(name, (session.store, None))
        if entry is None:
            if store is not session.store:
                print(f"✗ {name}: bundled entry is missing or outdated")
                bad += 1
                continue
            print(f"{'?' if soft else '✗'} {name}: {'not installed' if name not in inventory else 'outdated'}")
            bad += 0 if soft else 1
            continue
        try:
            problem = store.verify(entry)
        except OSError as error:
            print(f"✗ {name}: could not be verified: {error}")
            bad += 1
            continue
        from pm.disk.store import check_entry

        if missing := check_entry(package, store.path(entry.name), target):
            print(f"✗ {name}: installed but failed verification: {missing}")
            bad += 1
        elif problem:
            print(f"✗ {name}: {problem}")
            bad += 1
        else:
            print(f"✓ {name} {entry.version}")
    bad += _doctor_uv_cache(session.layout.uv_cache, repair=args.repair)
    return 1 if bad else 0


def _corrupt_cache_entries(cache: Path) -> dict[str, list[Path]]:
    """Unpacked wheels in uv's cache whose dist-info has no RECORD (a torn unpack)."""
    found: dict[str, list[Path]] = {}
    archives = cache / "archive-v0"
    for archive in sorted(archives.iterdir()) if archives.is_dir() else ():
        infos = list(archive.glob("*.dist-info"))
        if infos and not all((info / "RECORD").is_file() for info in infos):
            found.setdefault(infos[0].name.split("-")[0].lower(), []).append(archive)
    return found


def _doctor_uv_cache(cache: Path, *, repair: bool) -> int:
    corrupt = _corrupt_cache_entries(cache)
    if not corrupt:
        print(f"✓ uv cache: no corrupt entries in {cache}")
        return 0
    names = ", ".join(sorted(corrupt))
    if not repair:
        print(f"✗ uv cache: corrupt entries for {names} in {cache}; run `hermes pm doctor --repair` "
              "(installs also remove them when they hit one)")
        return 1
    from pm.disk.fs import remove_tree

    for paths in corrupt.values():
        for path in paths:
            remove_tree(path)
    left = _corrupt_cache_entries(cache)
    if left:
        print(f"✗ uv cache: still corrupt after cleaning: {', '.join(sorted(left))} in {cache}")
        return 1
    print(f"✓ uv cache: removed corrupt entries for {names}; they are fetched again on next use")
    return 0


# --- repair, gc, environment ---------------------------------------------------------------


def repair(args: argparse.Namespace) -> int:
    session = Session(Layout.resolve())
    receipt = Receipt("repair")
    code = 1
    try:
        with session.lock_install() as lease:
            session.sync_venv(lease, receipt, rebuild=True)
            print("✓ venv")
            code = 0
    except InstallError as error:
        print(f"✗ {error}")
        receipt.step("venv", False, str(error))
        return 1
    finally:
        receipt.finish(session.layout.receipts, code)
    print("Restart Hermes to use the repaired dependency environment.")
    return 0


def gc(args: argparse.Namespace) -> int:
    from pm.disk.collect import collect

    report = collect(Layout.resolve(), say=print)
    print(f"gc: removed {len(report.store_removed)}, kept {report.store_kept}; removed {report.generations} "
          f"dependency generations, {report.runtimes} PM runtime generations, {report.install_states} install "
          "state dir(s) of deleted checkouts")
    if report.leased:
        pinned = ", ".join(sorted(f"{name[:8]}..." for name in report.leased))
        print(f"gc: kept {len(report.leased)} leased generation(s) a running process still pins: {pinned}")
    return 0


def environment(args: argparse.Namespace) -> int:
    if bool(args.extra) == bool(args.requirement):
        print("hermes pm environment: pass --extra or --requirement (not both)", file=sys.stderr)
        return 2
    sys.stdout.flush()
    saved = os.dup(1)
    os.dup2(2, 1)  # progress from pm and its children goes to stderr; stdout carries only the path
    try:
        with contextlib.redirect_stdout(sys.stderr):
            python = environment_python(Layout.resolve(), args.name, extras=args.extra,
                                        requirements=args.requirement)
    except InstallError as error:
        print(f"hermes pm environment: {error}", file=sys.stderr)
        return 1
    finally:
        sys.stdout.flush()
        os.dup2(saved, 1)
        os.close(saved)
    print(python)
    return 0


def environment_python(layout: Layout, name: str, *, extras: Sequence[str] = (),
                       requirements: Sequence[str] = (), constraints: Sequence[str] = ()) -> Path:
    """Build or reuse the side environment *name* and return its interpreter."""
    if not name or "/" in name or "\\" in name or name.startswith("."):
        raise InstallError("environment", f"{name!r} is not an environment name")
    session = Session(layout, say=lambda line: print(line, file=sys.stderr))
    if extras:
        project = session.project()
        unknown = [e for e in extras if normalize(e) not in project.extras]
        if unknown:
            raise InstallError("environment", f"{unknown[0]!r} is not an extra declared in "
                                              f"{layout.checkout / 'pyproject.toml'}")
        _, requirements = project.expand(frozenset(normalize(e) for e in extras))
    family = Family(layout.side_family(name))
    with session.lock_install() as lease:
        python, uv = session.runtime(lease)
        inputs = inputs_digest(layout.checkout, extras=frozenset(), groups=(), python=python.entry.name,
                               uv=uv.entry.name, requirements=sorted(requirements), constraints=constraints)
        selected = family.selected()
        if selected is not None and selected.manifest.get("inputs") == inputs:
            return selected.python
        with family.acquire() as family_lease:
            generation = build_venv(family, family_lease, python=python.executable, uv=uv.executable,
                                    checkout=layout.checkout, inputs=inputs, extras=frozenset(), groups=(),
                                    env=child_env(layout.environ, uv_cache=layout.uv_cache,
                                                  extra=tool_env_of([python, uv])),
                                    requirements=sorted(requirements), constraints=sorted(constraints))
    return generation.python

