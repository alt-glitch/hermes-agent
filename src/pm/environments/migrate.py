"""Taking over a machine `main`'s pm provisioned, in one step per file.

`main` left, per store, `<store>/facts.json` (schema 1: one row per package, `previous` rows for
other checkouts' pins, `owners` = install keys), and per checkout `installs/<key>/` with
`facts.json` (the venv pointer), `declined-packages.json`, `declined-extras.json`, `inputs/`,
`locks/`, `bootstrap/`, `pm-runtime/` and `environments/<id>/` (leased through
`leases/<family>/<id>/<uuid>` files `main` holds a kernel lock on).

The store record is converted under the store lock: every row whose entry directory exists
becomes a `store.json` entry (its digest recomputed with pm's own tree digest, once), then
`facts.json` goes. The install dir is converted under the install lock: the declined records
become the install state's intent, then `main`'s pointer files go. A crash between the two writes
of either step leaves both files; the next run converts again (adding only what is missing) and
finishes. `main`'s generations stay until `collect_legacy` finds no lease held on them.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any

from pm.disk.fs import Corrupt, Missing, decode_json, lock_is_held, read_state, remove_tree, tree_digest
from pm.disk.lease import Lease
from pm.disk.store import EntryRecord, Store

if TYPE_CHECKING:
    from pm.environments.install import Session

_LEGACY_FILES = ("facts.json", "declined-packages.json", "declined-extras.json", "publication.json", ".install.lock")
_LEGACY_DIRS = ("inputs", "locks", "bootstrap")


def take_over(session: Session, install: Lease) -> None:
    store_facts = session.layout.store / "facts.json"
    converted = store_facts.exists()
    if converted:
        with session.lock_store() as store_lease:
            convert_store(session.store, store_lease, session.layout.installs)
    state_dir = session.layout.state
    if converted or any((state_dir / name).exists() for name in (*_LEGACY_FILES[:3], *_LEGACY_DIRS)):
        _convert_install(session, install)


def _rows(value: Any) -> list[tuple[str, dict[str, Any]]]:
    packages = value.get("packages", {}) if isinstance(value, dict) else {}
    rows = []
    for name, fact in packages.items():
        if not isinstance(fact, dict):
            continue
        previous = fact.get("previous") if isinstance(fact.get("previous"), list) else []
        rows.extend((name, row) for row in (fact, *previous) if isinstance(row, dict))
    return rows


def convert_store(store: Store, lease: Lease, installs: Path) -> None:
    """Record every entry `main`'s `<store>/facts.json` names (its owners as users), then drop
    that file. Called under the store lock, before anything judges what the store records."""
    facts = store.root / "facts.json"
    if not facts.exists():
        return
    found = read_state(facts, lambda value: value)
    state = store.read()
    main_installs = installs.iterdir() if installs.is_dir() else ()
    unowned = frozenset(str(d) for d in main_installs if (d / "facts.json").exists())
    if not isinstance(found, (Missing, Corrupt)):
        for name, row in _rows(found):
            match row:
                case {"entry": str(entry), "version": str(version), "target": str(target), "artifacts": list(shas)}:
                    pass
                case _:
                    continue  # a row from before identities were recorded: nothing proves what it holds
            path = store.path(entry)
            if entry in state.entries or not path.is_dir() or "/" in entry or entry.startswith("."):
                continue
            owners = row.get("owners")
            if isinstance(owners, list):
                users = frozenset(str(installs / owner) for owner in owners if isinstance(owner, str))
            else:
                users = unowned  # main kept a row with no owners as long as anything might use it
            state = state.with_entry(EntryRecord(entry, name, version, target, tuple(map(str, shas)),
                                                 tree_digest(path), users))
    store.write(lease, state)
    remove_tree(facts) if facts.is_dir() else facts.unlink(missing_ok=True)


def _declined(path: Path) -> list[str]:
    try:
        data = decode_json(path.read_bytes())
    except (OSError, ValueError):
        return []
    names = data.get("declined") if isinstance(data, dict) else None
    return [n for n in names or () if isinstance(n, str)]


def _convert_install(session: Session, lease: Lease) -> None:
    state_dir = session.layout.state
    state = session.state_dir.read()
    packages = ["chromium" if n == "agent-browser" else n for n in _declined(state_dir / "declined-packages.json")]
    state = state.decline(packages).remove_extras(_declined(state_dir / "declined-extras.json"))
    records = session.store.read()
    for name in session.lock.names:  # the entries main recorded this checkout as using, at the locked pins
        entry = records.find(session.lock[name], session.target)
        if entry is not None and str(state_dir) in entry.users and name not in state.tools:
            state = state.with_tool(name, entry.name)
    session.state_dir.write(lease, state)
    for name in ("selected.json", ".prepare.lock"):
        (state_dir / "pm-runtime" / name).unlink(missing_ok=True)
    for name in _LEGACY_FILES:
        (state_dir / name).unlink(missing_ok=True)
    for name in _LEGACY_DIRS:
        remove_tree(state_dir / name)


def collect_legacy(state_dir: Path) -> list[str]:
    """Remove `main`'s venv and pm-runtime generations no `main` process still leases, in an
    install dir pm has taken over. A dir `main` still records (its `facts.json`) belongs to a
    checkout that still runs `main`'s pm, whose selected generation is in use."""
    if (state_dir / "facts.json").exists():
        return []
    removed = []
    for family, generations in (("environments", state_dir / "environments"),
                                ("pm-runtime", state_dir / "pm-runtime" / "generations")):
        for generation in sorted(generations.iterdir()) if generations.is_dir() else ():
            leases = state_dir / "leases" / family / generation.name
            held = any(lock_is_held(f) for f in leases.iterdir()) if leases.is_dir() else False
            if held:
                continue
            if remove_tree(generation):
                removed.append(f"{family}/{generation.name}")
            remove_tree(leases)
    for leftover in (state_dir / "pm-runtime", state_dir / "environments", state_dir / "leases"):
        if leftover.is_dir() and not _has_files(leftover):
            remove_tree(leftover)
    return removed


def _has_files(root: Path) -> bool:
    return any(p.is_file() for p in root.rglob("*"))
