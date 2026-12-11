"""`hermes plugins install | update | check-updates | validate | doctor`."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from hermes_plugin import Manifest

    from hermes.cli.context import Context
    from hermes.plugins.installation.fetch import Source
    from hermes.plugins.installation.records import CatalogPin

TRUST = "Plugins run inside Hermes with your permissions: install only plugins whose source you trust."


def _tty() -> bool:
    return sys.stdin.isatty() and sys.stdout.isatty()


def _ask(question: str) -> bool:
    try:
        return input(f"{question} [y/N] ").strip().lower() in ("y", "yes")
    except (EOFError, KeyboardInterrupt):
        return False


def panel(lines: list[str], title: str = "") -> str:
    """A rounded box as Rich's `Panel(expand=False)` draws it (plain, no colour)."""
    from hermes.cli.box_table import cell_len

    width = max([cell_len(line) for line in lines] + [cell_len(title) + 2])
    top = f"╭─ {title} " + "─" * (width - cell_len(title) - 1) + "╮" if title else "╭" + "─" * (width + 2) + "╮"
    body = [f"│ {line}{' ' * (width - cell_len(line))} │" for line in lines]
    return "\n".join([top, *body, "╰" + "─" * (width + 2) + "╯"])


def summary(manifest: Manifest, source: Source, missing: list[str]) -> list[str]:
    lines = [f"{manifest.name} ({manifest.id}) v{manifest.version}, plugin API {manifest.api}"]
    if manifest.description:
        lines.append(manifest.description)
    lines.append(f"From: {source.location}" + (f" ({source.subdir})" if source.subdir else "")
                 + (f" at {source.revision}" if source.revision else ""))
    offers = manifest.contributions()
    lines.append("Contributes: " + (", ".join(f"{n} {kind}" for kind, n in offers.items()) or "nothing"))
    if manifest.tools:
        lines.append("Tools: " + ", ".join(t.name for t in manifest.tools))
    if manifest.secrets:
        lines.append("Asks for: " + ", ".join(s.name for s in manifest.secrets))
    if manifest.python:
        lines.append("Python packages: " + ", ".join(manifest.python) + (" (missing: " + ", ".join(missing) + ")"
                                                                          if missing else ""))
    lines.append(TRUST)
    return lines


def _resolve(ctx: Context) -> tuple[Source, CatalogPin | None, bool] | int:
    from hermes.plugins.installation import catalog, fetch

    args = ctx.args
    try:
        source = fetch.parse(args.identifier, cwd=Path.cwd())
    except fetch.FetchError as error:
        print(f"Error: {error}")
        return 1
    pin = None
    if source.kind == "catalog":
        entry = catalog.find(source.location)
        if entry is None:
            print(f"'{source.location}' is not in the plugin catalog. Search it with: hermes plugins search "
                  f"{source.location}")
            return 1
        reason = catalog.recalled(entry.name, entry.repo)
        if reason and not args.allow_removed:
            print(f"Refusing to install {entry.name}: it was removed from the plugin catalog ({reason}). "
                  "--allow-removed overrides this.")
            return 1
        source, pin = entry.source(), entry.pin()
    if getattr(args, "ref", None):
        if source.kind == "path":
            print("Error: --ref applies to a git source, not a directory")
            return 1
        source = fetch.Source(source.kind, source.location, revision=args.ref, subdir=source.subdir,
                               catalog=source.catalog)
    return source, pin, bool(pin) or bool(getattr(args, "ref", None))


def install(ctx: Context) -> int:
    from hermes.plugins.installation import ops

    resolved = _resolve(ctx)
    if isinstance(resolved, int):
        return resolved
    source, pin, pinned = resolved
    args = ctx.args
    held: list[str] = []

    def confirm(manifest: Manifest, tree: Path) -> bool:
        missing = ops.missing_packages(manifest)
        print(panel(summary(manifest, source, missing), "Plugin"))
        if missing and not args.no_deps:
            print(f"Error: {manifest.id} needs Python packages this Hermes does not have: {', '.join(missing)}. "
                  "Installing plugin packages is not in this build yet; --no-deps installs it disabled.")
            return False
        held.extend(missing)
        return not _tty() or args.yes_deps or args.enable or _ask("Install it?")

    try:
        done = ops.install(ctx.home, source, force=args.force, catalog=pin, pinned=pinned, confirm=confirm)
    except ops.PluginOpError as error:
        print(f"Error: {error}")
        return 1
    target = ctx.home.path / "plugins" / done.id
    after = target / "after-install.md"
    print()
    if after.is_file():
        print(panel(after.read_text(encoding="utf-8-sig").rstrip().splitlines()))
    else:
        print(panel([f"Plugin installed: {args.identifier}", f"Location: {target}"], "✓ Installed"))
    print()
    turn_on = args.enable or (not args.no_enable and not held and _tty() and _ask(f"Enable {done.id} now?"))
    if turn_on and not held:
        try:
            ops.enable(ctx.home, done.id)
        except ops.PluginOpError as error:
            print(f"Installed, but not enabled: {error}")
            return 1
        print(f"✓ Plugin {done.id} enabled.")
    else:
        print(f"Enable it with: hermes plugins enable {done.id}")
    return 0


def update(ctx: Context) -> int:
    from hermes.plugins.installation import ops

    name = getattr(ctx.args, "name", None)
    names = [name] if name else [row["name"] for row in _updates(ctx.home) if row["update_available"]]
    if not names:
        print("All installed plugins are up to date.")
        return 0
    if not name and not getattr(ctx.args, "yes", False):
        if not _tty():
            print("Plugins with updates: " + ", ".join(names) + "\nRun again with --yes to update them all.")
            return 1
        if not _ask(f"Update {', '.join(names)}?"):
            return 1
    failures = 0
    for plugin_id in names:
        try:
            done = ops.update(ctx.home, plugin_id)
        except ops.PluginOpError as error:
            print(f"✗ {plugin_id}: {error}")
            failures += 1
            continue
        print(f"✓ Plugin {plugin_id} updated to {done.manifest.version} ({done.record.revision[:12]}). "
              "New sessions use it; restart the gateway to load it there.")
    return 1 if failures else 0


def _updates(home: Any) -> list[dict[str, Any]]:
    from hermes.plugins.installation import catalog, fetch, records
    from hermes.plugins.runtime import discover

    rows = []
    for plugin_id, record in sorted(records.read(discover.plugins_root(home)).items()):
        latest = ""
        try:
            if record.catalog is not None:
                entry = catalog.find(record.catalog.name)
                latest = entry.sha if entry else ""
            elif record.source.startswith(("https://", "file://")):
                out = subprocess.run(["git", "ls-remote", record.source, "HEAD"], capture_output=True, text=True,
                                     timeout=60, check=False, env=fetch._git_env())
                latest = out.stdout.split()[0] if out.returncode == 0 and out.stdout.split() else ""
            elif Path(record.source).is_dir():
                latest = "sha256:" + fetch.digest(Path(record.source))
        except (OSError, subprocess.SubprocessError):
            latest = ""
        # A catalog install follows the catalog's reviewed pin; a `--ref` pin stays where it was put.
        movable = record.catalog is not None or not record.pinned
        rows.append({"name": plugin_id, "current": record.revision, "latest": latest,
                     "update_available": bool(latest) and latest != record.revision and movable})
    return rows


def check_updates(ctx: Context) -> int:
    rows = _updates(ctx.home)
    if getattr(ctx.args, "json", False):
        print(json.dumps(rows, indent=2))
        return 0
    if not rows:
        print("No plugins installed by Hermes to check.")
        return 0
    for row in rows:
        state = "update available" if row["update_available"] else "up to date" if row["latest"] else "unknown"
        print(f"{row['name']:24} {state:16} {row['current'][:12]} -> {row['latest'][:12] or '?'}")
    return 0


def validate(ctx: Context) -> int:
    from hermes.plugins.installation.validate import check

    path = Path(ctx.args.path).expanduser()
    results = check(path)
    failed = [r for r in results if not r[0]]
    if getattr(ctx.args, "json", False):
        print(json.dumps({"path": str(path), "ok": not failed,
                          "checks": [{"ok": ok, "check": what, "detail": detail} for ok, what, detail in results]},
                         indent=2))
        return 1 if failed else 0
    for ok, what, detail in results:
        print(f"{'✓' if ok else '✗'} {what}" + (f" — {detail}" if detail else ""))
    print("Validation failed." if failed else "Validation passed.")
    return 1 if failed else 0


def doctor(ctx: Context) -> int:
    from hermes.plugins.runtime.discover import plugins_root

    target = ctx.args.target or "."
    path = Path(target).expanduser()
    if not (path / "plugin.toml").is_file():
        installed = plugins_root(ctx.home) / target
        if not (installed / "plugin.toml").is_file():
            print(f"ERROR: {path.resolve()} holds no plugin.toml, and '{target}' is not an installed plugin id.")
            return 1 if ctx.args.ci else 0
        path = installed
    try:
        done = subprocess.run([sys.executable, "-m", "hermes.plugins.installation.doctor", str(path.resolve()),
                               str(ctx.home.path)], capture_output=True, text=True, timeout=120, check=False)
    except subprocess.TimeoutExpired:
        print("ERROR: the plugin did not finish loading within 120 s")
        return 1 if ctx.args.ci else 0
    lines = done.stdout.strip().splitlines() or [f"ERROR: the check itself failed: {done.stderr.strip()[-400:]}"]
    print("\n".join(lines))
    failed = any(line.startswith("ERROR") for line in lines)
    return 1 if failed and ctx.args.ci else 0
