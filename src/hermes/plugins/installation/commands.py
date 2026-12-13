"""`hermes plugins install | update | check-updates | validate | doctor`."""

import json
import subprocess
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any

from hermes.plugins import requirements
from hermes.plugins.installation import previous
from hermes.plugins.scope import left_out

if TYPE_CHECKING:
    from hermes_plugin import Manifest

    from hermes.cli.context import Context
    from hermes.core.home import Home
    from hermes.plugins.installation.fetch import Source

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


def _consent_packages(manifest: Manifest, missing: list[str], *, no_deps: bool, yes_deps: bool) -> bool:
    """`main`'s question before a plugin's Python packages are prepared. A decline, `--no-deps` or a
    non-interactive run without `--yes-deps` installs the plugin and leaves it disabled."""
    if no_deps:
        print("--no-deps: skipping dependency consent; the plugin stays disabled.")
        return False
    print(f"\n{manifest.name} declares Python dependencies:")
    for pin in missing:
        print(f"  - {pin}")
    if yes_deps:
        print("Consent given up front — preparing them without prompting.\n")
        return True
    if not _tty():
        print("Non-interactive install — skipping dependency install. "
              "Run `hermes plugins enable` when ready to prepare them.\n")
        return False
    if _ask("  Prepare these with Hermes through PM now?"):
        return True
    print("Skipped — run `hermes plugins enable` when ready to prepare them.\n")
    return False


def install(ctx: Context) -> int:
    args = ctx.args
    return install_plugin(ctx.home, args.identifier, environ=ctx.environ, ref=getattr(args, "ref", "") or "",
                          allow_removed=args.allow_removed, force=args.force, no_deps=args.no_deps,
                          yes_deps=args.yes_deps, enable=args.enable, no_enable=args.no_enable)


def install_plugin(home: Home, identifier: str, *, environ: Mapping[str, str], ref: str = "",
                   allow_removed: bool = False, force: bool = False,
                   no_deps: bool = False, yes_deps: bool = False, enable: bool = False,
                   no_enable: bool = False) -> int:
    """`hermes plugins install IDENTIFIER` with its flags; prints its own report and returns the exit code."""
    from hermes.plugins.installation import ops

    if reason := left_out(identifier):   # a catalog name this version leaves out: nothing is fetched
        print(f"Not installed: {reason}")
        return 1
    try:
        source, pin = ops.resolve(identifier, ref=ref, allow_removed=allow_removed)
    except ops.PluginOpError as error:
        print(f"Error: {error}")
        return 1
    held: list[str] = []

    def confirm(manifest: Manifest, tree: Path) -> bool:
        missing = requirements.unmet(manifest, home, environ)
        print(panel(summary(manifest, source, missing), "Plugin"))
        if missing and not _consent_packages(manifest, missing, no_deps=no_deps, yes_deps=yes_deps):
            held.extend(missing)
        return not _tty() or yes_deps or enable or _ask("Install it?")

    try:
        done = ops.install(home, source, force=force, catalog=pin, pinned=bool(source.revision),
                           confirm=confirm)
    except ops.PluginOpError as error:
        print(f"Error: {error}")
        return 1
    target = home.path / "plugins" / done.id
    after = target / "after-install.md"
    print()
    if after.is_file():
        print(panel(after.read_text(encoding="utf-8-sig").rstrip().splitlines()))
    else:
        print(panel([f"Plugin installed: {identifier}", f"Location: {target}"], "✓ Installed"))
    print()
    turn_on = enable or (not no_enable and not held and _tty() and _ask(f"Enable {done.id} now?"))
    if turn_on and not held:
        try:
            ops.enable(home, done.id, environ)
        except ops.PluginOpError as error:
            print(f"Installed, but not enabled: {error}")
            return 1
        print(f"✓ Plugin {done.id} enabled.")
    else:
        print(f"Enable it with: hermes plugins enable {done.id}")
    return 0


def update(ctx: Context) -> int:
    return update_plugins(ctx.home, getattr(ctx.args, "name", None), yes=getattr(ctx.args, "yes", False))


def update_plugins(home: Home, name: str | None, *, yes: bool = False) -> int:
    """`hermes plugins update [NAME] [--yes]`: one plugin, or every one with an update (asking unless `yes`)."""
    from hermes.plugins.installation import ops

    names = [name] if name else [row["name"] for row in _updates(home) if row["update_available"]]
    if not names:
        print("All installed plugins are up to date.")
        return 0
    if not name and not yes:
        if not _tty():
            print("Plugins with updates: " + ", ".join(names) + "\nRun again with --yes to update them all.")
            return 1
        if not _ask(f"Update {', '.join(names)}?"):
            return 1
    failures = 0
    for plugin_id in names:
        try:
            done = ops.update(home, plugin_id)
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
    from hermes.plugins.runtime.discover import PREVIOUS_MANIFESTS, plugins_root

    target = ctx.args.target or "."
    path = Path(target).expanduser()
    if not (path / "plugin.toml").is_file():
        installed = plugins_root(ctx.home) / target
        old = next((folder for folder in (path, installed) if not (folder / "plugin.toml").is_file()
                    and any((folder / name).is_file() for name in PREVIOUS_MANIFESTS)), None)
        if old is not None:
            print("\n".join(previous.report(old)))
            return 1 if ctx.args.ci else 0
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
