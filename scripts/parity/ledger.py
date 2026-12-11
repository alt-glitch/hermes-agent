"""The parity ledger: every user-facing feature of `main`, and its state in the rewrite.

    .venv/bin/python scripts/parity/ledger.py --results DIR [--homes REPORT ...] [--main PATH --refresh-main]
    .venv/bin/python scripts/parity/ledger.py --check [--results DIR]

Writes `PARITY.md` and `PARITY.json` at the repository root. `main`'s inventory is extracted from its
checkout with `--refresh-main --main PATH` into `contracts/parity/main/<surface>.tsv` (main is frozen, so the
files are committed); every run reads them. `--results` is the directory `scripts/test/shards.py --homes`
wrote (shard logs, JUnit files when present); `--homes` takes `scripts/compat/homes.py` report.json files
(a command `same` as `main` on a real home proves it, a difference fails it).

States: proven (a named comparison with `main` ran and passed), built (exists; nothing compares it), failing
(its comparison fails), absent, out by decision (`decisions.toml`), different on purpose (`intended.toml`).
Every row weighs one within its surface; the overall figure is proven rows over all rows not out by decision.

`--check` is the ratchet: it fails when a row listed in `contracts/parity/ratchet.tsv` is no longer proven
(with `--results`), or, without results, when such a row is gone from the rewrite or its proving tests are
gone; and when a declared map is stale. A normal run adds newly proven rows to the ratchet and refuses
(exit 1) to drop one unless `--accept-loss` is given.
"""

import argparse
import importlib
import json
import subprocess
import sys
import time
from collections import Counter, defaultdict
from collections.abc import Callable, Sequence
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from declared import Declared
from results import Outcome, Results, exists
from rows import Row, State, Surface, Verdict, read_tsv, write_tsv

REPO = Path(__file__).resolve().parents[2]
MAIN_DIR = Path("contracts/parity/main")
INVENTORY_DIR = Path("contracts/parity/inventory")
RATCHET = Path("contracts/parity/ratchet.tsv")
PLANS = Path("/home/dev/workspaces/_refs/notes/plans")
# Display order: these first, then any other module in surfaces/ by name.
FIRST_MODULES = ("cli", "tables", "content")
# Surfaces whose owner's plan claims the whole surface; elsewhere a row must be named in a running plan.
WHOLE = {"slash", "tools", "toolsets", "providers", "signin", "config", "skills", "optional-skills", "plugins",
         "plugin-hooks", "platforms", "gateway-api", "acp", "pm", "terminal-backends", "speech", "browser-backends",
         "cron", "installers", "desktop", "terminal"}


def load_surfaces() -> list[Surface]:
    names = sorted(p.stem for p in (Path(__file__).parent / "surfaces").glob("*.py") if not p.stem.startswith("_"))
    order = [*FIRST_MODULES, *(n for n in names if n not in FIRST_MODULES)]
    return [surface for name in order for surface in importlib.import_module(f"surfaces.{name}").SURFACES]


def main_rows(repo: Path, surfaces: Sequence[Surface], main: Path | None, refresh: bool) -> dict[str, list[Row]]:
    out: dict[str, list[Row]] = {}
    for surface in surfaces:
        path = repo / MAIN_DIR / f"{surface.name}.tsv"
        if refresh:
            assert main is not None, "--refresh-main needs --main"
            write_tsv(path, surface.main_rows(main))
        out[surface.name] = [row for row, _ in read_tsv(path)] if path.is_file() else []
    if refresh and main is not None:
        head = subprocess.run(["git", "-C", str(main), "rev-parse", "--short=10", "HEAD"], capture_output=True,
                              text=True, check=True).stdout.strip()
        (repo / MAIN_DIR / "SOURCE").write_text(f"main {head}\n", encoding="utf-8")
    return out


def inventories(repo: Path) -> dict[str, list[tuple[Row, dict[str, str]]]]:
    """Hand-written inventories by other leads (desktop, terminal), same columns plus `state` and `tests`."""
    return {path.stem: read_tsv(path) for path in sorted((repo / INVENTORY_DIR).glob("*.tsv"))}


def homes_evidence(reports: Sequence[Path], cli_ids: set[str]) -> dict[str, list[tuple[bool, str]]]:
    """cli row id -> [(same as main, `home command`)] from compat's real-home reports run with `--main`."""
    out: dict[str, list[tuple[bool, str]]] = defaultdict(list)
    for report in reports:
        for home in json.loads(report.read_text(encoding="utf-8")):
            for result in home["results"]:
                if result.get("same") is None:
                    continue
                words = [w for w in result["command"].split() if not w.startswith(("<", "("))]
                for cut in range(len(words), 0, -1):
                    candidate = " ".join(["hermes", *words[:cut]])
                    if candidate in cli_ids:
                        ok = result["verdict"] == "ok" and bool(result["same"])
                        out[candidate].append((ok, f"home {home['home']}: {result['command']}"))
                        break
    return out


def judge(repo: Path, surfaces: Sequence[Surface], main: dict[str, list[Row]], declared: Declared,
          results: Results | None, homes: dict[str, list[tuple[bool, str]]]) -> tuple[list[Verdict], list[Row]]:
    rewrite = {s.name: {r.id: r for r in s.rewrite_rows(repo)} for s in surfaces}
    verdicts: list[Verdict] = []
    for surface in surfaces:
        rows = main[surface.name]
        auto = surface.proofs(repo, rows)
        for row in rows:
            owner = surface.owner_of(row) if surface.owner_of else surface.owner
            here = rewrite[surface.name].get(row.id)
            if here is None and (target := declared.renamed(surface.name, row.id)):
                here = rewrite.get(target[0], {}).get(target[1])
            verdicts.append(_verdict(repo, surface.name, row, owner, here, declared, auto.by_id.get(row.id, ()),
                                     auto.failing.get(row.id, ()), results, homes.get(row.id, [])))
    for name, rows_extra in inventories(repo).items():
        verdicts.extend(_declared_verdict(repo, name, row, extra, declared, results) for row, extra in rows_extra)
    main_ids = {(s, r.id) for s, rows in main.items() for r in rows}
    renamed_targets = {declared.renamed(s, r.id) for s, rows in main.items() for r in rows} - {None}
    additions = [r for s in surfaces for r in rewrite[s.name].values()
                 if (s.name, r.id) not in main_ids and (s.name, r.id) not in renamed_targets
                 and not r.label.startswith("alias of")]
    return verdicts, additions


def _verdict(repo: Path, surface: str, row: Row, owner: str, here: Row | None, declared: Declared,
             auto: tuple[str, ...], known_failing: tuple[str, ...], results: Results | None,
             homes: list[tuple[bool, str]]) -> Verdict:
    for rule in declared.out:
        if rule.matches(surface, row.id):
            return Verdict(row, State.OUT, owner, (rule.evidence,))
    for rule in declared.intended:
        if rule.matches(surface, row.id):
            return Verdict(row, State.DIFFERENT, owner, (rule.evidence,), here.where if here else "")
    if here is None:
        return Verdict(row, State.ABSENT, owner)
    if known_failing:
        return Verdict(row, State.FAILING, owner, tuple(f"{t} (pending list)" for t in known_failing), here.where)
    tests = tuple(dict.fromkeys((*auto, *declared.tests_for(surface, row.id))))
    return _from_tests(repo, row, owner, here.where, tests, results, homes)


def _from_tests(repo: Path, row: Row, owner: str, where: str, tests: tuple[str, ...], results: Results | None,
                homes: list[tuple[bool, str]]) -> Verdict:
    failed = [f"{t} failed" for t in tests if results and results.outcome(repo, t) is Outcome.FAILED]
    failed += [f"{what} differs" for ok, what in homes if not ok]
    if failed:
        return Verdict(row, State.FAILING, owner, tuple(failed), where)
    passed = [t for t in tests if results and results.outcome(repo, t) is Outcome.PASSED]
    passed += [what for ok, what in homes if ok]
    if passed:
        return Verdict(row, State.PROVEN, owner, tuple(passed), where)
    unproven = tuple(f"{t} {results.outcome(repo, t) if results else _static(repo, t)}" for t in tests)
    return Verdict(row, State.BUILT, owner, unproven, where)


def _static(repo: Path, test_id: str) -> str:
    return "not run" if exists(repo, test_id) else str(Outcome.MISSING)


def _declared_verdict(repo: Path, surface: str, row: Row, extra: dict[str, str], declared: Declared,
                      results: Results | None) -> Verdict:
    owner = extra.get("owner", surface)
    for rule in declared.out:
        if rule.matches(surface, row.id):
            return Verdict(row, State.OUT, owner, (rule.evidence,))
    state = extra.get("state", "built")
    if state in ("absent", "out by decision", "different on purpose"):
        return Verdict(row, State(state), owner, (f"declared by {surface} lead",))
    tests = tuple(t for t in extra.get("tests", "").split() if t)
    pytest_ids = tuple(t for t in tests if t.startswith("tests/"))
    if pytest_ids:
        return _from_tests(repo, row, owner, "declared", pytest_ids, results, [])
    if state == "proven" and tests:  # a judge outside pytest (screenshots, Electron e2e): the lead's word
        return Verdict(row, State.PROVEN, owner, tuple(f"declared: {t}" for t in tests), "declared")
    return Verdict(row, State.BUILT if state != "failing" else State.FAILING, owner, tests, "declared")


# --- ownership -------------------------------------------------------------------------------------------


def running_plans(plans: Path) -> dict[str, str]:
    return {p.stem: p.read_text(encoding="utf-8", errors="replace") for p in sorted(plans.glob("*.md"))
            if p.stem != "parity"}


def unowned(verdicts: Sequence[Verdict], plans: dict[str, str]) -> list[Verdict]:
    """Absent or built rows whose owner has no plan, or (outside whole-claimed surfaces) that no plan names."""
    everything = "\n".join(plans.values())
    gaps = []
    for v in verdicts:
        if v.state not in (State.ABSENT, State.BUILT):
            continue
        if v.owner not in plans:
            gaps.append(v)
        elif v.row.surface == "env" and v.owner != "core":
            continue  # a variable of a feature belongs to that feature's lead (`surfaces/content.py` owner_env)
        elif v.row.surface not in WHOLE and not _named(v.row, everything):
            gaps.append(v)
    return gaps


def _named(row: Row, text: str) -> bool:
    if row.surface in ("cli", "cli-flags"):
        words = [w for w in row.id.split()[1:] if not w.startswith(("-", "<"))]
        return not words or any(f"`{' '.join(words[:n])}`" in text or f"hermes {' '.join(words[:n])}" in text
                                for n in range(1, len(words) + 1))
    return row.id in text


# --- output ----------------------------------------------------------------------------------------------

ORDER = (State.PROVEN, State.BUILT, State.FAILING, State.ABSENT, State.OUT, State.DIFFERENT)


def bar(name: str, counts: Counter[State], width: int = 24) -> str:
    total = sum(counts.values())
    scored = total - counts[State.OUT]
    share = counts[State.PROVEN] / scored if scored else 0.0
    filled = round(share * width)
    return (f"{name:<18} {share * 100:5.1f}%|{'█' * filled}{' ' * (width - filled)}| {counts[State.PROVEN]}/{scored}"
            f" proven [built {counts[State.BUILT]}, failing {counts[State.FAILING]}, absent {counts[State.ABSENT]},"
            f" out {counts[State.OUT]}, different {counts[State.DIFFERENT]}]")


def render(verdicts: Sequence[Verdict], additions: Sequence[Row], gaps: Sequence[Verdict], meta: dict[str, str],
           fixes: list[str]) -> str:
    by_surface: dict[str, list[Verdict]] = defaultdict(list)
    for v in verdicts:
        by_surface[v.row.surface].append(v)
    overall: Counter[State] = Counter(v.state for v in verdicts)
    lines = ["# Parity with `main`", "", "```", bar("overall", overall)]
    lines += [bar(name, Counter(v.state for v in vs)) for name, vs in by_surface.items()]
    lines += ["```", "", _WEIGHTS.format(**meta), ""]
    lines += fixes
    lines += ["## Gaps nobody owns", "",
              "Absent or built rows that no running lead's plan claims (suggested owner first).", ""]
    for (surface, owner), group in sorted(_group(gaps, lambda v: (v.row.surface, v.owner)).items()):
        listed = ", ".join(f"`{v.row.id}`" for v in group[:40]) + (" ..." if len(group) > 40 else "")
        lines.append(f"- **{surface}** -> {owner} ({len(group)}): {listed}")
    lines += ["", "## Additions over `main`", "",
              "In the rewrite and not in `main`: each needs a reason or is drift.", ""]
    for surface, group in sorted(_group(additions, lambda r: r.surface).items()):
        lines.append(f"- **{surface}** ({len(group)}): " + ", ".join(f"`{r.id}`" for r in group))
    for name, vs in by_surface.items():
        lines += ["", f"## {name}", ""]
        for owner, group in sorted(_group([v for v in vs if v.state is not State.PROVEN], lambda v: v.owner).items()):
            lines.append(f"### {owner}")
            for state in ORDER[1:]:
                rows = [v for v in group if v.state is state]
                if rows:
                    lines.append(f"- {state} ({len(rows)}): " + "; ".join(_cell(v) for v in rows))
    return "\n".join(lines) + "\n"


def _cell(v: Verdict) -> str:
    return f"`{v.row.id}`" + (f" ({', '.join(v.evidence)})" if v.evidence and v.state is not State.BUILT else "")


def _group[T, K](items: Sequence[T], key: Callable[[T], K]) -> dict[K, list[T]]:
    out: dict[K, list[T]] = defaultdict(list)
    for item in items:
        out[key(item)].append(item)
    return dict(out)


_WEIGHTS = """Generated by `scripts/parity/ledger.py` from `main` at {main} and the test results in `{results}`
{homes}. Every row weighs one within its surface; surfaces are shown separately; the overall line is all
proven rows over all rows not out by decision. Proven means a named comparison with `main` (a
`*_vs_main` test, a golden-file test, a real-home check) ran and passed; a help page matching its golden file
does not prove its command. Built means it exists and nothing compares it. Rows declared by another lead
(desktop, terminal) carry that lead's state, checked against the same results."""


def _held(repo: Path) -> dict[tuple[str, str], str]:
    """Ratchet rows -> what proved them: `tests` (a pytest comparison) or `home` (a real-home report only)."""
    path = repo / RATCHET
    if not path.is_file():
        return {}
    rows = [line.split("\t") for line in path.read_text(encoding="utf-8").splitlines()[1:] if line]
    return {(r[0], r[1]): (r[2] if len(r) > 2 else "tests") for r in rows}


def ratchet(repo: Path, verdicts: Sequence[Verdict], *, write: bool, accept_loss: bool) -> list[str]:
    held = _held(repo)
    proven = {(v.row.surface, v.row.id): ("tests" if any(e.startswith("tests/") for e in v.evidence) else "home")
              for v in verdicts if v.state is State.PROVEN}
    lost = sorted(set(held) - set(proven))
    if write and (not lost or accept_loss):
        keep = proven if accept_loss else {**held, **proven}
        (repo / RATCHET).write_text("surface\tid\tby\n" + "".join(f"{s}\t{i}\t{keep[s, i]}\n" for s, i in sorted(keep)),
                                    encoding="utf-8")
    return [f"{s}\t{i}" for s, i in lost]


def check_structure(repo: Path, surfaces: Sequence[Surface], main: dict[str, list[Row]],
                    declared: Declared) -> list[str]:
    """Without test results: every ratchet row still has `main`'s row and a rewrite row, and a row a test proved
    still has a proving test that exists (a row proved on a real home needs the next report to re-prove it)."""
    verdicts, _ = judge(repo, surfaces, main, declared, None, {})
    by_key = {(v.row.surface, v.row.id): v for v in verdicts}
    problems = []
    for (surface, row_id), by in sorted(_held(repo).items()):
        v = by_key.get((surface, row_id))
        if v is None:
            problems.append(f"{surface}\t{row_id}: no longer in main's inventory")
        elif v.state not in (State.BUILT, State.PROVEN):
            problems.append(f"{surface}\t{row_id}: now {v.state}")
        elif by == "tests" and not v.evidence:
            problems.append(f"{surface}\t{row_id}: no test proves it any more")
        elif any(e.endswith(str(Outcome.MISSING)) for e in v.evidence):
            problems.append(f"{surface}\t{row_id}: a proving test is gone ({'; '.join(v.evidence)})")
    return problems


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--main", type=Path, help="main's checkout (only needed with --refresh-main)")
    ap.add_argument("--refresh-main", action="store_true", help="re-extract main's inventory")
    ap.add_argument("--results", type=Path, help="the shards directory (or one pytest log) of the latest full run")
    ap.add_argument("--results-commit", default="", help="the commit the run tested (default: RUN in --results)")
    ap.add_argument("--homes", type=Path, action="append", default=[], help="compat homes report.json (repeatable)")
    ap.add_argument("--plans", type=Path, default=PLANS, help="the leads' plans, for ownership")
    ap.add_argument("--check", action="store_true", help="ratchet only: exit 1 if a proven row is no longer proven")
    ap.add_argument("--accept-loss", action="store_true", help="let the ratchet drop rows that are no longer proven")
    args = ap.parse_args()

    started = time.monotonic()
    surfaces = load_surfaces()
    main_inv = main_rows(REPO, surfaces, args.main, args.refresh_main)
    declared = Declared.load(REPO)
    for surface in surfaces:
        declared.stale += [f"proofs.toml [{surface.name}] {k!r} matches no row of main"
                           for k in declared.unused_keys(surface.name, {r.id for r in main_inv[surface.name]})]
    if args.check and not args.results:
        problems = check_structure(REPO, surfaces, main_inv, declared) + declared.stale
        print("\n".join(problems) or f"ratchet holds ({time.monotonic() - started:.1f}s)")
        return 1 if problems else 0
    results = Results.load(args.results, REPO, args.results_commit) if args.results else None
    cli_ids = {r.id for r in main_inv.get("cli", []) + main_inv.get("cli-flags", [])}
    verdicts, additions = judge(REPO, surfaces, main_inv, declared, results, homes_evidence(args.homes, cli_ids))
    lost = ratchet(REPO, verdicts, write=not args.check, accept_loss=args.accept_loss)
    if args.check:
        print("\n".join(lost + declared.stale) or "ratchet holds")
        return 1 if lost or declared.stale else 0
    gaps = unowned(verdicts, running_plans(args.plans))
    stamp = REPO / MAIN_DIR / "SOURCE"
    source = stamp.read_text(encoding="utf-8").split()[-1] if stamp.is_file() else "?"
    homes = f"and real-home reports {', '.join(map(str, args.homes))}" if args.homes else "(no real-home report)"
    tested = f" (run on {results.commit})" if results and results.commit else ""
    meta = {"main": source, "results": f"{args.results}{tested}", "homes": homes}
    fixes = _fixes_section(REPO)
    (REPO / "PARITY.md").write_text(render(verdicts, additions, gaps, meta, fixes), encoding="utf-8")
    (REPO / "PARITY.json").write_text(json.dumps(_as_json(verdicts, additions, gaps, meta), indent=1) + "\n",
                                      encoding="utf-8")
    print(bar("overall", Counter(v.state for v in verdicts)))
    for line in declared.stale:
        print(f"stale: {line}")
    if lost:
        print("no longer proven (ratchet kept; --accept-loss to drop):\n" + "\n".join(lost))
    return 1 if lost else 0


def _fixes_section(repo: Path) -> list[str]:
    try:
        fixes = importlib.import_module("fixes")
    except ModuleNotFoundError:
        return []
    path = repo / "contracts/parity/fixes.tsv"
    if not path.is_file():
        return []
    lines = ["## What broke before, tested here", "",
             "Fix commits in `main` per surface, and the share in clusters whose bug class a property test names.",
             "", "```"]
    bars = fixes.bar(path)
    all_tested, all_total = sum(t for t, _ in bars.values()), sum(n for _, n in bars.values())
    for surface, (tested, total) in [("overall", (all_tested, all_total)), *sorted(bars.items())]:
        share = tested / total if total else 0.0
        filled = round(share * 24)
        drawn = "█" * filled + " " * (24 - filled)
        lines.append(f"{surface:<18} {share * 100:5.1f}%|{drawn}| {tested}/{total} fix commits")
    lines += ["```", "", "Largest untested clusters:", ""]
    lines += [f"- {surface}: `{cluster}`, {count} fix commits{f' (class {cls})' if cls else ''}"
              for surface, cluster, count, cls in fixes.largest_untested(path, 10)]
    return [*lines, ""]


def _as_json(verdicts: Sequence[Verdict], additions: Sequence[Row], gaps: Sequence[Verdict],
             meta: dict[str, str]) -> dict[str, object]:
    surfaces: dict[str, Counter[str]] = defaultdict(Counter)
    for v in verdicts:
        surfaces[v.row.surface][str(v.state)] += 1
    return {
        "meta": meta,
        "surfaces": {k: dict(c) for k, c in surfaces.items()},
        "rows": [{"surface": v.row.surface, "id": v.row.id, "label": v.row.label, "where": v.row.where,
                  "state": str(v.state), "owner": v.owner, "evidence": list(v.evidence),
                  "rewrite_where": v.rewrite_where} for v in verdicts],
        "additions": [{"surface": r.surface, "id": r.id, "where": r.where} for r in additions],
        "unowned": [{"surface": v.row.surface, "id": v.row.id, "suggested_owner": v.owner} for v in gaps],
    }


if __name__ == "__main__":
    sys.exit(main())
