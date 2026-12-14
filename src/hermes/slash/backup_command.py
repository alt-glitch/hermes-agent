"""`/backup` in the terminal UI and the desktop: `main`'s classic CLI `/backup snapshot|export|import`
(hermes_cli/cli_backup_command.py over its `/snapshot`, `/export` and `/import` handlers, which its terminal UI ran
through its private CLI), with `snapshot restore` refused there as `main`'s terminal UI refuses it: it changes
config and state on disk under a server that holds them."""

import json
import tarfile
from contextlib import suppress
from pathlib import Path

from hermes.core.profiles import archive, names
from hermes.core.units import ByteCount
from hermes.services.backup import snapshot
from hermes.services.backup.commands import shown
from hermes.slash.reply import Call, Host, Reply

# `main`'s terminal UI (tui_gateway `_cmd_snapshot`).
RESTORE_REFUSED = ("/backup snapshot restore is blocked in the TUI because it changes config/state on disk while "
                   "the live agent has cached settings. Run it in the classic CLI, then restart the TUI.")
KEEP = 20   # `main`'s `/backup snapshot prune` default


def _take(words: list[str], flag: str) -> tuple[list[str], str | None, bool]:
    """`main`'s `_take_flag`: *flag* and its value out of *words*; False when the value is missing."""
    if flag not in words:
        return words, None, True
    at = words.index(flag)
    if at + 1 >= len(words):
        return words, None, False
    return words[:at] + words[at + 2:], words[at + 1], True


def _size(size: ByteCount) -> str:
    if size < 1024:
        return f"{size} B"
    return f"{size / 1024:.0f} KB" if size < 1024 * 1024 else f"{size / 1024 / 1024:.1f} MB"


def _snapshot(host: Host, words: list[str]) -> list[str]:
    t, home = host.strings, host.home.path
    sub = words[0].lower() if words else "list"
    if sub in ("restore", "rewind"):
        return [RESTORE_REFUSED]
    if sub in ("list", "ls"):
        ids = snapshot.listed(home)
        if not ids:
            return [f"  {t('cli.commands.snapshot.none_yet')}", f"  {t('cli.commands.snapshot.create_hint')}"]
        out = [f"  {t('cli.commands.snapshot.list_header', dir=shown(home, host.environ))}", "",
               f"  {t('cli.commands.snapshot.col_num'):>3}  {t('cli.commands.snapshot.col_id'):<35} "
               f"{t('cli.commands.snapshot.col_files'):>5} {t('cli.commands.snapshot.col_size'):>10} "
               f"{t('cli.commands.snapshot.col_label')}",
               f"  {'─' * 3}  {'─' * 35} {'─' * 5} {'─' * 10} {'─' * 20}"]
        for n, snap in enumerate(ids, 1):
            try:
                meta = json.loads((home / snapshot.FOLDER / snap / "manifest.json").read_text(encoding="utf-8"))
            except (OSError, ValueError):
                meta = {}
            out.append(f"  {n:3}  {snap:<35} {meta.get('file_count', 0):>5} {_size(meta.get('total_size', 0)):>10} "
                       f"{meta.get('label') or ''}")
        return out
    if sub == "create":
        taken = snapshot.take(home, " ".join(words[1:]) or None)
        return [f"  {t('cli.commands.snapshot.created', snapshot_id=taken.id)}" if taken
                else f"  {t('cli.commands.snapshot.nothing_to_snapshot')}"]
    if sub == "prune":
        keep = KEEP
        if len(words) > 1:
            if not words[1].isdecimal():   # a negative count would remove the newest instead of the oldest
                return [f"  {t('cli.commands.snapshot.usage_prune')}"]
            keep = int(words[1])
        root = home / snapshot.FOLDER
        deleted = snapshot.prune(root, keep) if root.is_dir() else 0
        return [f"  {t('cli.commands.snapshot.pruned', deleted=deleted, keep=keep)}"]
    return [f"  {t('cli.commands.snapshot.unknown_subcommand', subcommand=sub)}",
            f"  {t('cli.commands.snapshot.usage')}"]


def _export(host: Host, words: list[str]) -> list[str]:
    t = host.strings
    rest, output, ok = _take(words, "-o")
    if not ok:
        return [f"  {t('cli.commands.export.usage')}"]
    raw = rest[0] if rest else host.home.profile.name
    try:
        profile = names.parse(raw)
        chosen = output or str(archive.managed_output(host.home.root, profile, host.environ))
        destination = str(Path(chosen)).removesuffix(".tar.gz").removesuffix(".tgz") + ".tar.gz"
        written = archive.export_profile(host.home.store, profile, destination)
    except (ValueError, OSError) as error:
        return [f"  {t('cli.commands.shared.error', error=error)}"]
    return [f"  {t('cli.commands.export.exported', name=raw, path=written)}",
            f"  {t('cli.commands.export.share_hint')}"]


def _import(host: Host, words: list[str]) -> list[str]:
    t = host.strings
    rest, name, ok = _take(words, "--name")
    if not ok or not rest:
        return [f"  {t('cli.commands.import.usage')}"]
    try:   # a path may hold spaces
        imported = archive.import_profile(host.home, Path(" ".join(rest)), host.environ, name=name)
    except (ValueError, OSError, EOFError, tarfile.TarError) as error:
        return [f"  {t('cli.commands.shared.error', error=error)}"]
    profile = imported.profile.name
    out = [f"  {t('cli.commands.import.imported', name=profile, path=imported.path)}"]
    # `main` writes the shell wrapper when it can and says nothing otherwise.
    if names.alias_collision(profile, host.home, host.environ) is None:
        with suppress(names.WrapperError):
            wrapper = names.write_wrapper(profile, profile, host.environ)
            out.append(f"  {t('cli.commands.import.wrapper_created', path=wrapper)}")
    return [*out, f"  {t('cli.commands.import.use_it', name=profile)}"]


def backup(call: Call[Host]) -> Reply:
    """`/backup <snapshot|export|import> ...`; bare or another word lists the three, as `main` does."""
    words = call.args.split()
    sub = words[0].lower() if words else ""
    if sub == "snapshot":
        return Reply.say(*_snapshot(call.host, words[1:]))
    if sub == "export":
        return Reply.say(*_export(call.host, words[1:]))
    if sub == "import":
        return Reply.say(*_import(call.host, words[1:]))
    return Reply.say(*(f"  {line}" for line in call.host.strings("commands.backup_usage").splitlines()))
