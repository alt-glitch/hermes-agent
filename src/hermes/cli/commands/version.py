"""`hermes --version`: the version label, install directory and method, Python and OpenAI SDK
versions, then one update-status line. Every fact comes from the install stamp
(`hermes.cli.install`): no git process runs while the stamp is current."""

from __future__ import annotations

import os
import re
import sys
from collections.abc import Iterator, Mapping
from typing import TYPE_CHECKING

from hermes.cli import install

if TYPE_CHECKING:
    from hermes.cli.context import Context
    from hermes.core.home import Home


def main(ctx: Context) -> int:
    # The tree holding this package is the install: src/hermes/cli/commands/version.py.
    root = os.path.dirname(
        os.path.dirname(os.path.dirname(os.path.dirname(os.path.realpath(os.path.dirname(__file__)))))
    )
    for line in report(root, ctx.home, ctx.environ):
        print(line)
    return 0


def report(root: str, home: Home, environ: Mapping[str, str]) -> Iterator[str]:
    """The report's lines, the update status last: a cold status may wait on the network."""
    facts, stamp = install.read(root, home, environ)
    root_settings = install.settings(stamp, os.path.join(home.root, "config.yaml"), facts.id)
    yield label(facts, root_settings, environ)
    yield f"Install directory: {facts.root}"
    yield f"Install method: {facts.method}"
    yield f"Python: {sys.version.split()[0]}"
    sdk = openai_version()
    yield f"OpenAI SDK: {sdk}" if sdk else "OpenAI SDK: Not installed"
    try:
        status = install.update_status(facts, home, environ, stamp)
    except Exception:  # the status is optional: git, the network or a config may fail in any way
        status = None
    stamp.save()
    line = status_line(status, install.update_command(facts, home, environ)) if status else None
    if line:
        yield line


def label(facts: install.Install, root_settings: install.Settings, environ: Mapping[str, str]) -> str:
    derived, commit = install.version(facts)
    stamp = facts.packaged
    if stamp.get("distribution") == "desktop-app":
        name = f"Hermes Agent v{derived}"
        tag = stamp.get("tag")
        if stamp.get("source") == "commit-build":
            return f"{name} · commit-build · {str(stamp.get('commit') or '')[:12]}"
        if tag:
            canary = isinstance(tag, str) and re.fullmatch(install.CANARY_TAG, tag.strip())
            return f"{name} · {'canary' if canary else 'stable'}"
        # The old installer shell: the shell never updates itself, the checkout under it does.
        return f"{name} · installer" if stamp.get("payload") == "bootstrap" else name
    base = f"Hermes Agent v{derived} ({install.RELEASE_DATE})"
    if environ.get("HERMES_IGNORE_USER_CONFIG") == "1":
        return base  # this run reads no config.yaml: no track to name
    try:
        channel = install.channel(facts, root_settings)
    except ValueError:
        return base  # no label beats a false one
    checkout = facts.checkout
    if channel != "main":
        head = checkout.head if checkout and facts.root_is_checkout else None
        return f"{base} · {channel}" + (f" · local {head[:12]}" if head else "")
    if checkout and checkout.upstream and checkout.local:
        upstream, local, ahead = checkout.upstream, checkout.local, checkout.ahead
    elif commit:  # no live upstream (no origin/main, no checkout): the build's own commit
        upstream = local = commit[:8]
        ahead = 0
    else:
        return base
    if ahead <= 0 or upstream == local:
        return f"{base} · upstream {upstream}"
    return f"{base} · upstream {upstream} · local {local} (+{ahead} carried {'commit' if ahead == 1 else 'commits'})"


def status_line(status: Mapping[str, object], command: str) -> str | None:
    behind = status.get("behind")
    if status.get("rollback"):
        return f"Newer than stable release v{status.get('sourceVersion')} — '{command}' moves back to it"
    if behind == install.NO_COUNT:
        return f"Update available — run '{command}'"
    if isinstance(behind, (int, float)) and behind > 0:
        return f"Update available: {behind} {'commit' if behind == 1 else 'commits'} behind — run '{command}'"
    return "Up to date" if behind == 0 else None


def openai_version() -> str | None:
    """`openai.__version__` read from the first sys.path entry holding it, without importing it."""
    for base in sys.path:
        text = _openai_source(base or os.getcwd())
        for line in (text or "").splitlines():
            stripped = line.strip()
            if stripped.startswith("__version__"):
                value = stripped.partition("=")[2].split("#", 1)[0].strip().strip("\"'")
                if value:
                    return value
                break
    return None


def _openai_source(base: str) -> str | None:
    try:
        with open(os.path.join(base, "openai", "_version.py"), encoding="utf-8-sig") as handle:
            return handle.read()
    except OSError, UnicodeDecodeError:
        pass
    if not base or os.path.isdir(base) or not os.path.exists(base):
        return None
    import zipimport

    try:
        importer = zipimport.zipimporter(base)
        return importer.get_data(os.path.join(importer.prefix, "openai", "_version.py")).decode("utf-8-sig")
    except OSError, zipimport.ZipImportError, UnicodeDecodeError:
        return None
