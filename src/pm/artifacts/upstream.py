"""`hermes pm lock` and `hermes pm update`: new pins, never younger than the release-age floor.

A release is locked only once it has been public for `RELEASE_AGE_DAYS` (3, as `uv.lock`'s
`exclude-newer`): a malicious release is usually caught and yanked within days, so a pin never
names one that has not had that time. `HERMES_PM_RELEASE_AGE_DAYS` overrides the floor (0 for
tests). Candidate versions are parsed into `Version`s where they enter; a prerelease is a
candidate only for a package that publishes nothing else (PM-09). Targets a package has no URL
template for keep the URLs they are pinned to.
"""

from __future__ import annotations

import argparse
import re
import subprocess
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Final

from pm.artifacts.download import get_json, hash_url, open_url
from pm.errors import InstallError
from pm.environments.install import Session
from pm.layout import Layout
from pm.artifacts.lockfile import ANY, Artifact, Lock, LockError, Pin, save_pins
from pm.artifacts.packages import PACKAGES, Role, Source, get, lookup
from pm.disk.receipt import Receipt
from pm.artifacts.target import ALL_TARGETS, Target
from pm.environments.venv import child_env
from pm.artifacts.version import Version

RELEASE_AGE_DAYS: Final = 3.0
_TERMUX_INDEX: Final = "https://packages.termux.dev/apt/termux-main/dists/stable/main/binary-aarch64/Packages"


def _floor(layout: Layout) -> timedelta:
    raw = layout.environ.get("HERMES_PM_RELEASE_AGE_DAYS", "").strip()
    try:
        return timedelta(days=float(raw)) if raw else timedelta(days=RELEASE_AGE_DAYS)
    except ValueError:
        return timedelta(days=RELEASE_AGE_DAYS)


@dataclass(frozen=True, slots=True)
class Release:
    version: Version
    published: datetime | None


@dataclass(frozen=True, slots=True)
class Decision:
    name: str
    locked: str | None
    version: str | None = None
    reason: str = ""
    artifacts: Mapping[str, tuple[Artifact, ...]] = field(default_factory=dict)

    @property
    def changed(self) -> bool:
        if self.version is None or self.locked is None:
            return self.version is not None
        try:
            return Version.parse(self.version) > Version.parse(self.locked)
        except ValueError:
            return self.version != self.locked


# --- release indexes ---------------------------------------------------------------------------


def _github_headers(environ: Mapping[str, str]) -> dict[str, str]:
    token = environ.get("GH_TOKEN") or environ.get("GITHUB_TOKEN")
    return {"Accept": "application/vnd.github+json", **({"Authorization": f"Bearer {token}"} if token else {})}


def _parse_time(raw: object) -> datetime | None:
    if not isinstance(raw, str):
        return None
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None


def _tag_pattern(source: Source) -> re.Pattern[str]:
    return re.compile(re.escape(source.tag).replace(re.escape("{version}"), "(?P<version>.+)") + "$")


def releases(source: Source, environ: Mapping[str, str]) -> list[Release]:
    """Every release *source* lists, newest first as the index orders them."""
    found: list[Release] = []
    if source.kind == "github":
        pattern = _tag_pattern(source)
        for page in (1, 2, 3):
            batch = get_json(f"https://api.github.com/repos/{source.repo}/releases?per_page=30&page={page}",
                             _github_headers(environ))
            if not isinstance(batch, list) or not batch:
                break
            for row in batch:
                match = pattern.match(str(row.get("tag_name", "")))
                if match and not row.get("draft") and (source.prereleases or not row.get("prerelease")):
                    found.extend(_release(match["version"], row.get("published_at")))
    elif source.kind == "npm":
        document = get_json(f"https://registry.npmjs.org/{source.repo}")
        times = document.get("time", {}) if isinstance(document, dict) else {}
        for version, published in times.items():
            found.extend(_release(version, published))
    elif source.kind == "node":
        index = get_json("https://nodejs.org/dist/index.json")
        for row in index if isinstance(index, list) else []:
            found.extend(_release(str(row.get("version", "")).removeprefix("v"), f"{row.get('date')}T00:00:00Z"))
    return found


def _release(text: str, published: object) -> list[Release]:
    try:
        return [Release(Version.parse(text), _parse_time(published))]
    except ValueError:
        return []  # not a version (a "created"/"modified" key, a nightly tag)


def choose(candidates: Iterable[Release], locked: str | None, *, floor: timedelta, now: datetime,
           same_major: bool, prereleases: bool) -> tuple[Release | None, str]:
    """The newest admissible release, or None and why none is."""
    base = None
    if locked:
        try:
            base = Version.parse(locked)
        except ValueError:
            base = None
    young = []
    admissible = []
    for release in candidates:
        if release.version.is_prerelease and not prereleases:
            continue
        if same_major and base is not None and release.version.release[:1] != base.release[:1]:
            continue
        if release.published is None or now - release.published < floor:
            young.append(release)
            continue
        admissible.append(release)
    if admissible:
        return max(admissible, key=lambda r: r.version.key), ""
    if young:
        newest = max(young, key=lambda r: r.version.key)
        return None, f"{newest.version} is younger than the {floor.days}-day release age"
    return None, "no release found"


# --- pinning -----------------------------------------------------------------------------------


def _urls(source: Source, version: str, target: Target) -> tuple[str, ...] | None:
    templates = lookup(source.urls, target)
    if templates is None:
        return None
    tag = source.tag.format(version=version)
    return tuple(t.format(version=version, tag=tag, repo=source.repo) for t in templates)


def pin_artifacts(pin: Pin | None, source: Source, version: str, *, skip: frozenset[str],
                  say: Callable[[str], None]) -> dict[str, tuple[Artifact, ...]]:
    """The artifact table for *version*: templated targets re-pinned (hashes reused for unchanged
    URLs), every other row kept as pinned."""
    current: dict[str, tuple[Artifact, ...]] = dict(pin.artifacts) if pin else {}
    known = {a.url: a.sha256 for row in current.values() for a in row}
    targets = [t for t in ALL_TARGETS if t.value not in skip and (pin is None or pin.for_target(t) is not None)]
    planned = {t: urls for t in targets if (urls := _urls(source, version, t)) is not None}
    if not planned:
        raise InstallError("lock", f"{source.repo} has no URL template for any pinned target")
    if len({urls for urls in planned.values()}) == 1 and (pin is None or ANY in current):
        planned_keys: dict[str, tuple[str, ...]] = {ANY: next(iter(planned.values()))}
    else:
        planned_keys = {t.value: urls for t, urls in planned.items()}
    # an "any" row covers every target: it replaces the per-target rows, and they replace it
    updated = {} if ANY in planned_keys else {k: v for k, v in current.items() if k != ANY and k not in planned_keys}
    for key, urls in planned_keys.items():
        say(f"  {key}:")
        row = []
        for url in urls:
            say(f"    {url}")
            digest = known.get(url) or hash_url(url)
            known[url] = digest
            say(f"      sha256 {digest}")
            row.append(Artifact(url, digest))
        updated[key] = tuple(row)
    return updated


def _published(source: Source, version: str, environ: Mapping[str, str]) -> datetime | None:
    for release in releases(source, environ):
        if release.version.text == version or str(release.version) == version:
            return release.published
    return None


# --- commands ----------------------------------------------------------------------------------


def lock(args: argparse.Namespace) -> int:
    layout = Layout.resolve()
    if args.name is None:
        return _relock(layout)
    package = get(args.name)
    if package.source is None:
        print(f"✗ {args.name}: no upstream URL template; edit src/pm/lock.json by hand")
        return 1
    published = _published(package.source, args.version, layout.environ)
    age = datetime.now(UTC) - published if published else None
    if age is None or age < _floor(layout):
        when = "an unknown date" if published is None else published.date().isoformat()
        print(f"✗ {args.name} {args.version} was published {when}; pm locks a release only once it is "
              f"{_floor(layout).days} days old (HERMES_PM_RELEASE_AGE_DAYS)")
        return 1
    base = Lock.load(layout.lock_file)
    artifacts = pin_artifacts(base.get(args.name), package.source, args.version, skip=frozenset(), say=print)
    save_pins(layout.lock_file, base, [Pin(args.name, args.version, artifacts)])
    print(f"pinned {args.name} {args.version} ({len(artifacts)} targets)")
    return 0


def _uv(layout: Layout, *arguments: str) -> subprocess.CompletedProcess[str]:
    session = Session(layout)
    with session.lock_install() as lease:
        python, uv = session.runtime(lease)
    from pm.environments.install import tool_env_of

    return subprocess.run([str(uv.executable), *arguments, "--project", str(layout.checkout), "--python",
                           str(python.executable)], cwd=layout.checkout, capture_output=True, text=True,
                          env=child_env(layout.environ, uv_cache=layout.uv_cache, extra=tool_env_of([python, uv])),
                          timeout=1800, check=False)


def _relock(layout: Layout) -> int:
    print("→ Checking uv.lock…", flush=True)
    if _uv(layout, "lock", "--check").returncode == 0:
        print("✓ uv.lock is already current with pyproject.toml; nothing written")
        return 0
    print("uv.lock is out of date with pyproject.toml; relocking", flush=True)
    result = _uv(layout, "lock")
    if result.returncode != 0:
        print(f"✗ uv.lock refresh failed: {(result.stderr or result.stdout).strip()[-800:]}")
        return 1
    print("✓ uv.lock updated from pyproject.toml")
    print("Next: run `hermes pm install` to sync the environments")
    print("Then commit pyproject.toml and uv.lock together.")
    return 0


def _report(decisions: list[Decision]) -> None:
    width = max(len(d.name) for d in decisions)
    for d in decisions:
        if d.version is None:
            print(f"{d.name:<{width}}  {d.reason or 'up to date'}")
        elif not d.changed:
            print(f"{d.name:<{width}}  {d.locked} up to date")
        else:
            print(f"{d.name:<{width}}  {d.locked or '—'} → {d.version}")


def update(args: argparse.Namespace) -> int:
    if args.termux:
        ignored = [n for n, given in (("names", args.names), ("--target", args.target), ("--uv", args.uv),
                                      ("--pnpm", args.pnpm)) if given]
        if ignored:
            print(f"::warning::--termux repairs the termux pool pins only; ignoring {', '.join(ignored)}")
        return _termux(Layout.resolve(), check=args.check)
    layout = Layout.resolve()
    base = Lock.load(layout.lock_file)
    names = args.names or [n for n in base.names if n in PACKAGES and get(n).source is not None
                           and (get(n).role is not Role.INTERNAL or n == "uv")]
    if args.target and not args.check:
        print("::warning::--target is a CHECK-only cross-resolution flag; ignoring it for apply "
              "(the lockfile pins every target)")
        args.target = None
    decisions, failures = _resolve(layout, base, names)
    if not decisions:
        print("pm update: nothing to check (no resolvable packages)")
        return 0
    _report(decisions)
    if failures:
        print(f"pm update: resolution failed for {', '.join(failures)}; no changes applied")
        return 1
    changed = [d for d in decisions if d.changed]
    if args.check:
        if args.uv:
            print("uv deps: would run `uv lock --upgrade` + venv sync")
        if args.pnpm:
            print("pnpm deps: would run `pnpm update --recursive --lockfile-only --no-save`")
        return 1 if changed else 0
    code = _apply(layout, base, changed, frozenset(args.skip_target))
    if code == 0 and args.uv:
        code = _refresh_uv(layout)
    if code == 0 and args.pnpm:
        code = _refresh_pnpm(layout)
    return code


def _resolve(layout: Layout, base: Lock, names: list[str]) -> tuple[list[Decision], list[str]]:
    decisions, failures = [], []
    now, floor = datetime.now(UTC), _floor(layout)
    for name in names:
        package, pin = get(name), base.get(name)
        locked = pin.version if pin else None
        if package.source is None:
            decisions.append(Decision(name, locked, reason="no upstream source (pinned by hand)"))
            continue
        try:
            found = releases(package.source, layout.environ)
        except (OSError, ValueError) as error:
            decisions.append(Decision(name, locked, reason=f"resolve failed: {error}"))
            failures.append(name)
            continue
        best, why = choose(found, locked, floor=floor, now=now, same_major=package.source.kind == "node",
                           prereleases=package.source.prereleases)
        decisions.append(Decision(name, locked, best.version.text if best else None, why if best is None else ""))
    return decisions, failures


def _apply(layout: Layout, base: Lock, changed: list[Decision], skip: frozenset[str]) -> int:
    if not changed:
        print("pm update: nothing to update")
        return 0
    pins, failed = [], {}
    for decision in changed:
        source = get(decision.name).source
        assert source is not None and decision.version is not None
        try:
            artifacts = pin_artifacts(base.get(decision.name), source, decision.version, skip=skip,
                                      say=lambda _line: None)
        except (OSError, InstallError) as error:
            print(f"✗ {decision.name} pin failed: {error}")
            failed[decision.name] = str(error)
            continue
        pins.append(Pin(decision.name, decision.version, artifacts))
        print(f"✓ {decision.name} pinned {decision.locked or '—'} → {decision.version}")
    if not pins:
        print("pm update: every pin failed; lockfile untouched")
        return 1
    try:
        save_pins(layout.lock_file, base, pins)
    except LockError as error:
        print(f"✗ {error}")
        return 1
    code = _install_changed(layout, [p.name for p in pins])
    if failed:
        print(f"pm update: pinned {len(pins)}, failed {len(failed)}: {', '.join(failed)}")
        receipt = Receipt("update")
        for name, error in failed.items():
            receipt.step(f"pin {name}", False, error)
        receipt.finish(layout.receipts, 1)
        return 1
    return code


def _install_changed(layout: Layout, names: list[str]) -> int:
    from pm.commands import _install_tools

    session = Session(layout)
    receipt = Receipt("update")
    code = 1
    try:
        with session.lock_install() as lease:
            ours = [n for n in names if n in session.state_dir.read().tools or n in session.required()]
            failed = _install_tools(session, lease, ours, receipt)
            session.sync_venv(lease, receipt)
            print("✓ venv")
            code = 1 if failed else 0
    except InstallError as error:
        print(f"✗ {error}")
    finally:
        receipt.finish(layout.receipts, code)
    return code


def _refresh_uv(layout: Layout) -> int:
    result = _uv(layout, "lock", "--upgrade")
    if result.returncode != 0:
        print(f"✗ Python lock refresh failed: {(result.stderr or result.stdout).strip()[-800:]}")
        return 1
    print("✓ uv.lock refreshed")
    return _install_changed(layout, [])


def _refresh_pnpm(layout: Layout) -> int:
    if not (layout.checkout / "pnpm-workspace.yaml").is_file():
        print("✗ pnpm: this checkout has no pnpm workspace")
        return 1
    from pm.api import ensure_tool, tool_env

    pnpm = ensure_tool(layout, "pnpm")
    result = subprocess.run([str(pnpm.executable), "update", "--recursive", "--lockfile-only", "--no-save"],
                            cwd=layout.checkout, env=tool_env(layout, (), dict(layout.environ)), check=False)
    if result.returncode != 0:
        print("✗ pnpm update failed")
        return 1
    print("✓ pnpm-lock.yaml refreshed")
    return 0


# --- termux --------------------------------------------------------------------------------------


def _termux_index() -> dict[str, dict[str, str]]:
    """Termux's package index: package -> {Version, Filename, SHA256}."""
    with open_url(_TERMUX_INDEX) as response:
        text = response.read().decode("utf-8", "replace")
    packages: dict[str, dict[str, str]] = {}
    for stanza in text.split("\n\n"):
        fields = dict(line.split(": ", 1) for line in stanza.splitlines() if ": " in line)
        if "Package" in fields:
            packages[fields["Package"]] = fields
    return packages


def _termux(layout: Layout, *, check: bool) -> int:
    base = Lock.load(layout.lock_file)
    rows = [(name, i, a) for name in base.names
            for i, a in enumerate(base[name].artifacts.get("linux-arm64-bionic", ())) if "packages.termux.dev" in a.url]
    index = _termux_index()
    stale = []
    for name, i, artifact in rows:
        package = artifact.filename.split("_", 1)[0]
        current = index.get(package)
        if current is None or not artifact.url.endswith(current.get("Filename", "")):
            stale.append((name, i, artifact, current))
    if not stale:
        print(f"termux pins: {len(rows)} rows still served by the pool")
        return 0
    width = max(len(name) for name, *_ in stale)
    for name, _, artifact, current in stale:
        old = artifact.filename.split("_")[1] if "_" in artifact.filename else artifact.filename
        print(f"{name:<{width}}  {old}: the pool no longer carries it" if current is None
              else f"{name:<{width}}  {old} → {current['Version']}")
    if check:
        return 1
    pins = []
    for name, i, _artifact, current in stale:
        if current is None:
            continue
        pin = base[name]
        row = list(pin.artifacts["linux-arm64-bionic"])
        url = f"https://packages.termux.dev/apt/termux-main/{current['Filename']}"
        row[i] = Artifact(url, current["SHA256"].lower())
        pins.append(Pin(name, pin.version, {**pin.artifacts, "linux-arm64-bionic": tuple(row)}))
    if pins:
        save_pins(layout.lock_file, base, pins)
        print(f"✓ {len(pins)} termux pins repinned; restage the bionic payload to pick them up")
    return 1 if len(pins) < len(stale) else 0

