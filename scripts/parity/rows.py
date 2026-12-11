"""The ledger's data: one row per user-facing feature of `main`, and the state of each in the rewrite.

A surface module (`surfaces/<name>.py`) produces `Row`s for `main` and for the rewrite; the ledger joins
them on `(surface, id)` and decides a `State` per row. Rows are written as TSV with the columns of
`COLUMNS`, which is also the format other leads use for the inventories they write by hand
(`contracts/parity/inventory/<surface>.tsv`, optionally with `state` and `tests` columns).
"""

import csv
import enum
import io
import json
import os
import subprocess
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

COLUMNS = ("surface", "id", "label", "where")
# The optional columns of a hand-written inventory: the lead's own state and the tests behind it.
DECLARED_COLUMNS = ("state", "tests")


@dataclass(frozen=True, order=True)
class Row:
    """One feature: `id` is stable and unique within its surface; `where` is `path:line` in the tree it came from."""

    surface: str
    id: str
    label: str
    where: str


class State(enum.StrEnum):
    PROVEN = "proven"
    BUILT = "built"
    FAILING = "failing"
    ABSENT = "absent"
    OUT = "out by decision"
    DIFFERENT = "different on purpose"


@dataclass(frozen=True)
class Verdict:
    """A row's state and the evidence for it (test ids, a decisions.tsv line, a REASONS.md row)."""

    row: Row
    state: State
    owner: str
    evidence: tuple[str, ...] = ()
    rewrite_where: str = ""


@dataclass(frozen=True)
class Proofs:
    """Tests a surface module maps to its rows mechanically: row id to test ids (`path`, `path::name` or
    `path::name[param]`). `failing`: rows a test itself declares as not yet equal to `main` (a pending list
    the test asserts still differs), with that test as the evidence."""

    by_id: dict[str, tuple[str, ...]] = field(default_factory=dict)
    failing: dict[str, tuple[str, ...]] = field(default_factory=dict)


def no_proofs(repo: Path, rows: Sequence[Row]) -> Proofs:
    return Proofs()


@dataclass(frozen=True)
class Surface:
    """One surface of the ledger. Each module in `surfaces/` exports `SURFACES: tuple[Surface, ...]`.

    `main_rows(main_checkout)` and `rewrite_rows(repo)` return rows whose ids match where the feature is the
    same; a rewrite row with no `main` row is an addition. `proofs` maps row ids to the tests that compare
    them with `main` when the mapping is mechanical (by file name, by a table the test reads); everything
    else goes in `contracts/parity/proofs.toml`. `owner_of` names the lead whose plan owns a row.
    """

    name: str
    owner: str
    main_rows: Callable[[Path], list[Row]]
    rewrite_rows: Callable[[Path], list[Row]]
    proofs: Callable[[Path, Sequence[Row]], Proofs] = no_proofs
    owner_of: Callable[[Row], str] | None = None


def write_tsv(path: Path, rows: Iterable[Row]) -> None:
    out = io.StringIO()
    writer = csv.writer(out, delimiter="\t", lineterminator="\n", quoting=csv.QUOTE_MINIMAL)
    writer.writerow(COLUMNS)
    for row in sorted(set(rows)):
        writer.writerow([_one_line(getattr(row, c)) for c in COLUMNS])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(out.getvalue(), encoding="utf-8")


def read_tsv(path: Path) -> list[tuple[Row, dict[str, str]]]:
    """Rows of a TSV in `COLUMNS` order; extra columns (a lead's declared state and tests) come back as a dict."""
    with path.open(encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle, delimiter="\t")
        missing = set(COLUMNS) - set(reader.fieldnames or ())
        if missing:
            raise ValueError(f"{path}: missing columns {sorted(missing)}")
        return [
            (Row(*(rec[c] for c in COLUMNS)), {k: v for k, v in rec.items() if k not in COLUMNS and v})
            for rec in reader
        ]


def main_ids(repo: Path, surface: str) -> frozenset[str]:
    """The ids of `main`'s committed inventory for `surface` (empty before the first `--refresh-main`)."""
    path = repo / "contracts/parity/main" / f"{surface}.tsv"
    return frozenset(row.id for row, _extra in read_tsv(path)) if path.is_file() else frozenset()


def _one_line(text: str) -> str:
    return " ".join(str(text).split())


# Running code inside `main`'s interpreter: tables that are safe to import are read there, not parsed.
_MAIN_ROOT_ENV = "PARITY_MAIN_WRAPPER"


def main_python(main: Path) -> list[str]:
    """argv prefix that runs `main`'s Python in `main`'s environment (its `b.sh` sits beside the checkout)."""
    wrapper = Path(os.environ.get(_MAIN_ROOT_ENV, main.parent / "b.sh"))
    env_file = main.parent / "baseline.env"
    site = next(
        part
        for line in env_file.read_text().splitlines()
        if line.startswith("PYTHONPATH=")
        for part in line.split("=", 1)[1].split(":")
        if part.endswith("site-packages")
    )
    return [str(wrapper), str(Path(site).parents[2] / "bin" / "python")]


def run_in_main(main: Path, script: Path, scratch: Path, *args: str) -> object:
    """Run `script` with `main`'s Python (cwd = `main`, a scratch HERMES_HOME) and parse its stdout as JSON."""
    scratch.mkdir(parents=True, exist_ok=True)
    env = {**os.environ, "BENCH_HOME": str(scratch / "home"), "BENCH_CWD": str(main)}
    proc = subprocess.run(
        [*main_python(main), str(script), *args], env=env, capture_output=True, text=True, timeout=600, check=False
    )
    if proc.returncode != 0:
        raise RuntimeError(f"{script.name} in main failed ({proc.returncode}): {proc.stderr[-2000:]}")
    return json.loads(proc.stdout)


def where(root: Path, path: Path, line: int | None = None) -> str:
    rel = path.resolve().relative_to(root.resolve()).as_posix()
    return f"{rel}:{line}" if line else rel
