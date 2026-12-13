"""`hermes uninstall --data`: one home's user data removed, the installed code and every runtime it needs
left in place (`main`'s `plan_data_removal` / `remove_data`). The one mode that works on any install,
Nix, Docker and the desktop app included.

What stays: the code, the dependency environments (`<root>/installs`), the tool store (`<root>/tools`),
`<root>/bin` and `<root>/cache`, the locks live processes hold, the other profiles when the home is the
root, and the installer's checkout inside the home. A link is removed as an entry, never followed.
The desktop app's own data folder goes too when the home is the root (it belongs to the app, which
belongs to the root, never to a named profile).
"""

import shutil
import stat
from pathlib import Path
from typing import NamedTuple

from hermes.services.uninstall.guard import DATA_REMOVED_RECORD, Refused, located


class Plan(NamedTuple):
    home: Path
    remove: tuple[Path, ...]
    keep: tuple[Path, ...]


def plan(home: Path, code: Path, root: Path, account: Path, userdata: Path | None = None) -> Plan:
    """What `--data` removes from `home` (vetted by the caller) and what it keeps."""
    home = located(home, code, account)
    root = root.resolve()
    protected = {
        code.resolve(), root / "installs", root / "tools", root / "bin", root / "cache",
        root / "spawn-ledger.json", root / "spawn-ledger.json.lock", home / "gateway.lock", home / ".backup.lock",
        home / "runtime" / "active_sessions.lock", home / "cron" / ".tick.lock", home / DATA_REMOVED_RECORD,
    }
    if home == root:
        protected.add(root / "profiles")
    checkout = home / "hermes-agent"
    if (checkout / "src" / "hermes" / "__init__.py").is_file() or (checkout / "hermes_cli" / "__init__.py").is_file():
        protected.add(checkout)
    remove: list[Path] = []
    keep: set[Path] = set()

    def visit(path: Path) -> None:
        try:
            mode = path.lstat().st_mode
        except FileNotFoundError:
            return
        resolved = path.resolve()
        if any(path == kept or resolved == kept or path.is_relative_to(kept) for kept in protected):
            keep.add(path)
        elif path.is_symlink() or path.is_junction():
            remove.append(path)  # the entry, never its target
        elif any(kept.is_relative_to(path) for kept in protected):
            if stat.S_ISDIR(mode):
                for child in sorted(path.iterdir()):
                    visit(child)
            else:
                keep.add(path)
        else:
            remove.append(path)

    if home.is_dir():
        for child in sorted(home.iterdir()):
            visit(child)
    if userdata is not None and home == root and not userdata.resolve().is_relative_to(home):
        if userdata.resolve() == account.resolve() or home.is_relative_to(userdata.resolve()):
            raise Refused(f"desktop data directory must not contain the Hermes or user home: {userdata}")
        visit(userdata.parent.resolve() / userdata.name)
    return Plan(home, tuple(remove), tuple(sorted(keep)))


def remove(planned: Plan) -> tuple[list[Path], list[tuple[Path, str]]]:
    """Remove what `planned` lists; what went and what could not, with why. The home is then recorded as
    one Hermes emptied, so a later code uninstall still recognises it."""
    removed: list[Path] = []
    failed: list[tuple[Path, str]] = []
    for path in planned.remove:
        try:
            if path.parent.resolve() != path.parent:
                raise OSError("parent directory changed after confirmation; refusing to follow a link")
            mode = path.lstat().st_mode
            if path.is_symlink() or not stat.S_ISDIR(mode):
                path.unlink()
            elif path.is_junction():
                path.rmdir()
            else:
                shutil.rmtree(path)
            removed.append(path)
        except FileNotFoundError:
            continue
        except OSError as error:
            failed.append((path, str(error)))
    record = planned.home / DATA_REMOVED_RECORD
    try:
        if record.is_symlink():
            record.unlink()  # never write through a link into a file elsewhere
        record.write_text("Hermes removed this home's user data; installed code may remain.\n", encoding="utf-8")
    except OSError as error:
        failed.append((record, f"could not record that this is a Hermes home: {error}"))
    return removed, failed
