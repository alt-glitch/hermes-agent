"""`hermes curator` leaves that read or change the skill library, run by both executables on generated homes.

A home holds skills the curator manages (pinned, stale, locked, nested), skills it could manage but has no marker
for (an older record, a record with `created_by: null`, no record), a bundled skill, a hub skill, an archived
skill and the curator's state (runs, a multi-line summary, a report that is gone). Each case runs a sequence of
command lines on both sides; every step's stdout, stderr and exit code must be equal, and so must the library
afterwards: which skill folders exist where, and each `.usage.json` record (stamps written during the run
masked). Timestamps are days in the past plus an hour, so "Nd ago" reads the same on both sides.
"""

import json
import re
import shutil
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from cli_pair import Ran, run
from main_tree import requires_main

pytestmark = requires_main

NOW = datetime.now(UTC)


def _ago(days: int) -> str:
    return (NOW - timedelta(days=days, hours=1)).isoformat()


def _skill(skills: Path, rel: str, name: str | None = None) -> None:
    folder = skills / rel
    folder.mkdir(parents=True, exist_ok=True)
    name = name or Path(rel).name
    (folder / "SKILL.md").write_text(f"---\nname: {name}\ndescription: test skill {name}\n---\n\nBody.\n")


def library(home: Path) -> None:
    skills = home / "skills"
    for name in ("alpha", "beta", "gamma", "delta", "eps", "zeta", "bund", "hubby"):
        _skill(skills, name)
    _skill(skills, "cat/nested", "nested")
    (skills / ".bundled_manifest").write_text("bund:abc123\n")
    (skills / ".hub").mkdir()
    (skills / ".hub" / "lock.json").write_text(json.dumps(
        {"version": 1, "installed": {"hubby": {"source": "github", "install_path": "hubby"}}}))
    _skill(skills, ".archive/old", "old")
    records = {
        "alpha": {"created_by": "agent", "use_count": 3, "last_used_at": _ago(10), "created_at": _ago(50),
                  "state": "active", "pinned": True},
        "beta": {"created_by": "agent", "created_at": _ago(40), "state": "stale"},
        "gamma": {"created_by": "agent", "view_count": 5, "last_viewed_at": _ago(2), "created_at": _ago(20),
                  "state": "active", "locked": True},
        "nested": {"created_by": "agent", "patch_count": 2, "last_patched_at": _ago(100), "created_at": _ago(120),
                   "state": "active"},
        "delta": {"use_count": 1, "last_used_at": _ago(5), "created_at": _ago(9)},
        "eps": {"created_by": None, "view_count": 2, "created_at": _ago(9)},
        "old": {"created_by": "agent", "state": "archived", "archived_at": _ago(3), "created_at": _ago(60)},
    }
    (skills / ".usage.json").write_text(json.dumps(records, indent=2))
    (skills / ".curator_state").write_text(json.dumps({
        "run_count": 4, "last_run_at": _ago(1), "last_report_path": str(home / "logs" / "curator" / "gone"),
        "last_run_summary": "archived 2 skills\nold → umbrella\nfoo → umbrella"}))


def recorded(home: Path) -> None:
    """The library with a record for every skill, so no row is backfilled with a creation stamp of "now"."""
    library(home)
    usage = home / "skills" / ".usage.json"
    records = json.loads(usage.read_text())
    records.update(zeta={"created_at": _ago(3), "use_count": 2}, bund={"created_at": _ago(4)},
                   hubby={"created_at": _ago(5), "view_count": 7, "last_viewed_at": _ago(1)})
    usage.write_text(json.dumps(records, indent=2))


def named(home: Path) -> None:
    """Skills whose name is not their folder's (`cat/dir-a` is `named-b`), a name that prefixes another's
    (`git`, `git-helpers`), and an archived `named-b` already there, so a second archive collides."""
    library(home)
    skills = home / "skills"
    _skill(skills, "cat/dir-a", "named-b")
    _skill(skills, "git")
    _skill(skills, "git-helpers")
    _skill(skills, ".archive/named-b", "named-b")
    usage = skills / ".usage.json"
    records = json.loads(usage.read_text())
    for name in ("named-b", "git", "git-helpers"):
        records[name] = {"created_by": "agent", "created_at": _ago(40), "use_count": 1, "last_used_at": _ago(35)}
    usage.write_text(json.dumps(records, indent=2))


def bare(home: Path) -> None:
    """Hand-made skills only: no records, no state, no archive."""
    for name in ("one", "two"):
        _skill(home / "skills", name)


def damaged(home: Path) -> None:
    library(home)
    (home / "skills" / ".usage.json").write_text("{not json")


def empty(_home: Path) -> None:
    pass


CONFIGS = {
    "": "",
    "disabled": "curator:\n  enabled: false\n",
    "tuned": "curator:\n  interval_hours: 48\n  stale_after_days: 7\n  archive_after_days: 60\n  consolidate: true\n",
    "zeros": "curator:\n  interval_hours: 0\n  stale_after_days: 0\n  archive_after_days: 0\n",
    "odd-hours": "curator:\n  interval_hours: 30\n",
    "prune-builtins": "curator:\n  prune_builtins: true\n",
}

STATUS_AND_LISTS = ["status", "list-unmanaged", "list-archived", "usage", "usage --sort name",
                    "usage --sort recent --provenance agent", "usage --provenance hub", "prune --dry-run"]
CASES = {
    # (home, config, steps; a step is a command line after `hermes curator`, with `<<text` for stdin)
    "reads": (library, "", STATUS_AND_LISTS),
    "usage-json": (recorded, "", ["usage --json", "usage --json --sort name --provenance agent",
                                  "usage --json --sort recent", "usage", "status"]),
    "name-vs-folder": (named, "", ["lock named-b", "status", "unlock named-b", "lock dir-a", "unlock dir-a",
                                   "pin named-b", "unpin named-b", "usage", "archive named-b", "list-archived",
                                   "restore named-b", "list-archived", "archive git-helpers", "restore git",
                                   "restore git-helpers", "status"]),
    "reads-disabled": (library, "disabled", ["status"]),
    "reads-tuned": (library, "tuned", ["status", "prune --dry-run"]),
    "reads-zeros": (library, "zeros", ["status", "prune --dry-run"]),
    "reads-odd-hours": (library, "odd-hours", ["status"]),
    "reads-prune-builtins": (library, "prune-builtins",
                             ["status", "list-unmanaged", "pin bund", "archive bund", "restore bund", "adopt bund"]),
    "reads-bare": (bare, "", [*STATUS_AND_LISTS, "adopt --all-unmanaged --dry-run"]),
    "reads-empty": (empty, "", [*STATUS_AND_LISTS, "pin nope", "archive nope", "restore nope", "lock nope",
                                "adopt --all-unmanaged"]),
    "reads-damaged-usage": (damaged, "", ["status", "list-unmanaged", "pin alpha", "lock alpha"]),
    "paused": (library, "", ["pause", "status", "resume", "status"]),
    "pins": (library, "", ["pin zeta", "pin hubby", "pin bund", "pin nope", "unpin alpha", "pin beta",
                           "unpin eps", "status", "list-unmanaged"]),
    "locks": (library, "", ["lock nope", "lock alpha", "unlock gamma", "lock nested", "lock hubby", "status"]),
    "adopt": (library, "", ["adopt", "adopt nope", "adopt hubby", "adopt bund", "adopt alpha",
                            "adopt --all-unmanaged --dry-run", "adopt delta zeta", "adopt --all-unmanaged eps",
                            "status"]),
    "adopt-all-declined": (library, "", ["adopt --all-unmanaged <<n", "adopt --all-unmanaged <<", "list-unmanaged"]),
    "adopt-all": (library, "", ["adopt --all-unmanaged --yes", "status", "list-unmanaged"]),
    "archive-restore": (library, "", ["archive alpha", "archive beta", "archive nope", "archive hubby", "archive bund",
                                      "restore old", "restore nope", "restore beta", "restore hubby",
                                      "archive gamma", "restore gamma", "archive gamma", "archive nested", "list-archived",
                                      "restore nested",
                                      "status"]),
    "archive-twice": (library, "", ["archive beta", "restore beta", "archive beta", "list-archived",
                                    "restore beta", "list-archived"]),
    "restore-over-existing": (library, "", ["archive beta", "pin zeta", "restore beta"]),
    "prune": (library, "", ["prune --days 1 --dry-run", "prune --days 0", "prune --days 1000",
                            "prune --days 30 <<n", "prune --days 30 -y", "status", "list-archived"]),
}


def _masked(value: object) -> object:
    """A stamp written during the run reads `<now>`; everything else as it is."""
    if isinstance(value, str):
        try:
            stamp = datetime.fromisoformat(value)
        except ValueError:
            return value
        if (stamp if stamp.tzinfo else stamp.replace(tzinfo=UTC)) >= NOW - timedelta(minutes=1):
            return "<now>"
    return value


def _library(home: Path) -> tuple[list[str], object]:
    """The skill folders (relative SKILL.md paths, archive suffixes reduced to their shape) and the records."""
    skills = home / "skills"
    folders = sorted(path.parent.relative_to(skills).as_posix() for path in skills.rglob("SKILL.md")
                     if ".curator_backups" not in path.parts)
    usage = skills / ".usage.json"
    try:
        data = json.loads(usage.read_text()) if usage.exists() else None
    except ValueError:
        data = usage.read_text()
    if isinstance(data, dict):
        data = {name: {key: _masked(value) for key, value in record.items()} if isinstance(record, dict) else record
                for name, record in data.items()}
    return [_stamp_suffix(folder) for folder in folders], data


# A second archive of one name goes to "<folder>-<UTC second>": the second differs between the two runs.
_ARCHIVE_STAMP = re.compile(r"-\d{14}\b")


def _stamp_suffix(folder: str) -> str:
    head, _, tail = folder.rpartition("-")
    return f"{head}-<YYYYmmddHHMMSS>" if head and len(tail) == 14 and tail.isdigit() else folder


def _side(tmp_path: Path, side: str, seed: Path, config: str, steps: list[str]) -> tuple[list[Ran], object]:
    root = tmp_path / side
    shutil.copytree(seed, root / "h")
    if config:
        (root / "h" / "config.yaml").write_text(config)
    ran = []
    for step in steps:
        line, marker, stdin = step.partition(" <<")
        out, err, code = run(side, ["curator", *line.split()], root, stdin=stdin if marker else None)
        ran.append(Ran(_ARCHIVE_STAMP.sub("-<YYYYmmddHHMMSS>", out), err, code))
    return ran, _library(root / "h")


@pytest.mark.parametrize("case", list(CASES))
def test_curator_matches_main(tmp_path: Path, case: str) -> None:
    build, config, steps = CASES[case]
    seed = tmp_path / "seed"
    seed.mkdir()
    build(seed)
    main_ran, main_library = _side(tmp_path, "main", seed, CONFIGS[config], steps)
    new_ran, new_library = _side(tmp_path, "new", seed, CONFIGS[config], steps)
    for step, old, new in zip(steps, main_ran, new_ran, strict=True):
        assert new == old, f"hermes curator {step}"
    assert new_library == main_library


def test_text_counter_prints_where_main_stops(tmp_path: Path) -> None:
    """A counter written as text: main's usage table stops with a traceback; ours prints it as its number. The
    --json form prints the record as written on both sides (contracts/intended/REASONS.md)."""
    seed = tmp_path / "seed"
    seed.mkdir()
    recorded(seed)
    usage = seed / "skills" / ".usage.json"
    usage.write_text(usage.read_text().replace('"view_count": 7,', '"view_count": "7",'))
    steps = ["usage --json", "usage"]
    (main_json, main_table), _ = _side(tmp_path, "main", seed, "", steps)
    (new_json, new_table), _ = _side(tmp_path, "new", seed, "", steps)
    assert new_json == main_json and '"view_count": "7"' in new_json.out
    assert main_table.code == 1 and "ValueError" in main_table.err
    assert new_table.code == 0 and new_table.err == ""
    assert "  hubby                                     hub          0     7      0     7  1d ago\n" in new_table.out
