"""Local session index maintenance, `state.db` repair and legacy tool-call marker cleanup.

`hermes sessions discard` and `hermes sessions adopt` are the two verbs `main` built for its gateway-owned sessions.

`discard` (`main`'s `hermes_cli/sessions_discard.py`): a turn whose process died mid-way is left with an input whose
outcome is unknown. Here such an input never blocks the session (the next message runs), so acknowledging it only
clears the record; the lost input is not replayed. The words and exit codes are `main`'s.

`adopt` (`main`'s `hermes_cli/sessions_adopt.py`): in `main`, chats written before the gateway owned sessions had
to be claimed once by a native client before the webapp could continue them. This version keeps no ownership
receipts: every chat in the profile's store is open to the profile's clients as it stands, so there is nothing to
adopt; the command says so plainly and changes nothing.
"""

import json
import logging
import os
import shutil
import sqlite3
import sys
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from hermes.agent import profile_title
from hermes.agent.prompt import stored as prompt_stored
from hermes.cli.commands.sessions import _confirm as confirm
from hermes.cli.commands.sessions import _with_store, with_reader
from hermes.core.config.store import ConfigStore, Unreadable
from hermes.core.config.views import DatabaseSection
from hermes.core.ids import SessionId
from hermes.core.json import JsonObject, JsonValue
from hermes.model import ModelError, RouteError
from hermes.store import (
    StoreError,
    holders,
    lineage,
    maintenance,
    prompt_refresh,
    recovery,
    routing_repair,
    skill_turns,
)
from hermes.store import repair as state_repair
from hermes.store.admissions import Admissions
from hermes.store.sessions import TitleRefused, upgrade_state
from hermes.store.titles import next_title_in_lineage

if TYPE_CHECKING:
    from hermes.cli.context import Context
    from hermes.cli.table.sessions import (
        SessionsAdopt,
        SessionsCleanMarkers,
        SessionsDiscard,
        SessionsOptimize,
        SessionsOptimizeStorage,
        SessionsRecover,
        SessionsRefreshPrompts,
        SessionsRepair,
        SessionsRepairPrompts,
        SessionsRepairRouting,
        SessionsRetitleSkills,
        SessionsSetJournalMode,
    )
    from hermes.store.sessions import SessionStore

_MIB = 1024 ** 2
log = logging.getLogger(__name__)


def optimize(ctx: Context[SessionsOptimize]) -> int:
    try:
        original = maintenance.StoreFile.bind(ctx.home.path)
        if not ctx.args.force and (refusal := holders.refusal(original.path, "optimize")):
            print(refusal)
            return 1

        def run(store: SessionStore) -> int:
            print("Optimizing session store (FTS merge + VACUUM)…")
            target = original if original.identity else maintenance.StoreFile.bind(ctx.home.path)
            original.owner.check()
            report = maintenance.optimize(store.db, target)
            print(f"Optimized {report.indexes} FTS index(es).")
            before, after = report.before / _MIB, report.after / _MIB
            label = f"reclaimed {before - after:.1f} MB" if before >= after else f"grew by {after - before:.1f} MB"
            print(f"Database size: {before:.1f} MB -> {after:.1f} MB ({label})")
            return 0

        return _with_store(ctx, "optimize", run)
    except (OSError, sqlite3.Error, StoreError, ValueError) as error:
        print(f"Error: optimization failed: {error}")
        return 1


def clean_markers(ctx: Context[SessionsCleanMarkers]) -> int:
    print(f"{'Dry run — scanning' if ctx.args.dry_run else 'Scanning'} for stale tool-call marker rows (#78148)…")
    empty = "✓ No affected rows found — nothing to clean."
    try:
        target = maintenance.StoreFile.bind(ctx.home.path)
        if target.identity is None:
            print(empty)
            return 0
        if ctx.args.dry_run:
            ids = with_reader(ctx, "clean-markers", lambda reader: reader.db.read(maintenance.stale_markers), empty)
            if isinstance(ids, int):
                return ids
            print(f"Would clear {len(ids)} row(s): ids {ids}" if ids else empty)
            return 0

        def run(store: SessionStore) -> int:
            ids, backup = maintenance.clear_markers(store.db, target, backup=not ctx.args.no_backup)
            if backup:
                print(f"  backup: {backup}")
            print(f"✓ Cleared {len(ids)} row(s)." if ids else empty)
            return 0

        return _with_store(ctx, "clean-markers", run)
    except (OSError, sqlite3.Error, StoreError, ValueError) as error:
        print(f"Error: marker cleanup failed: {error}")
        return 1


def repair(ctx: Context[SessionsRepair]) -> int:
    """`main`'s `sessions repair`: a malformed or write-rejecting `state.db` healed on a snapshot (`store.repair`),
    an older Hermes's file brought up to date by the store's upgrade; the way on when neither works."""
    path = ctx.home.path / "state.db"
    if not path.exists():
        print(f"No session database at {path} (nothing to repair).")
        return 0
    reason = state_repair.check(path)
    drifted = reason is None
    if drifted:
        try:
            reason = state_repair.drift(path)
        except sqlite3.Error as error:
            print(f"✗ Could not check session schema: {error}")
            return 1
    if reason is None:
        print(f"✓ {path} opens cleanly — no repair needed.")
        return 0
    print(f"✗ {path} does not open cleanly: {reason}")
    if ctx.args.check_only:
        return 1
    print("Repairing (a backup copy is made first)…")
    if drifted:
        return _brought_up_to_date(ctx, path)
    report = state_repair.repair(path, keep_backup=not ctx.args.no_backup)
    if isinstance(report, state_repair.Healed):
        return _repaired(path, report.backup, report.strategy)
    print(f"✗ Repair failed: {report.error}")
    if report.backup:
        print(f"  A backup is preserved at: {report.backup}")
    source = report.backup or path
    print("  Keep state.db and the backup; do not delete them.\n"
          "\n  Next step — offline recovery (never modifies the source):\n"
          f"    hermes sessions recover --source {source} \\\n"
          "        --inspect-only\n"
          "  If that reports the data is recoverable, rebuild it into\n"
          "  a NEW database (the active one is left untouched):\n"
          f"    hermes sessions recover --source {source} \\\n"
          "        --output recovered-state.db")
    return 1


def _brought_up_to_date(ctx: Context[SessionsRepair], path: Path) -> int:
    if refusal := holders.refusal(path, "repair"):
        print(f"✗ Repair failed: {refusal}")
        return 1
    kept = None
    if not ctx.args.no_backup:  # `main`'s raw copy and name, as for damage
        kept, refused = state_repair.backup(path)
        if kept is None:
            print(f"✗ Repair failed: pre-repair backup refused: {refused}")
            return 1
    try:
        upgrade_state(ctx.home.path, keep_backup=False)
    except (OSError, sqlite3.Error, StoreError) as error:
        print(f"✗ Repair failed: {error}")
        if kept:
            print(f"  A backup is preserved at: {kept}")
        return 1
    return _repaired(path, kept, "reconcile_declarative_schema")


def _repaired(path: Path, backup: Path | None, strategy: str) -> int:
    if backup:
        print(f"  backup: {backup}")
    print(f"  strategy: {strategy}")
    try:
        with closing(sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)) as conn:
            count = conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0]
    except sqlite3.Error:
        print("✓ Repaired.")
        return 0
    print(f"✓ Repaired — {count} sessions recovered.")
    return 0


def set_journal_mode(ctx: Context[SessionsSetJournalMode]) -> int:
    """`main`'s offline conversion of a store's journal mode (#100896): `database.journal_mode: delete` never
    applies itself to a WAL file, since other processes may hold uncheckpointed commits."""
    target = ctx.args.mode
    path = Path(ctx.args.db) if ctx.args.db else ctx.home.path / "state.db"
    if not path.exists():
        print(f"No database at {path} (nothing to convert).")
        return 1
    try:
        current, after = maintenance.set_journal_mode(path, target, force=ctx.args.force)
    except maintenance.JournalRefused as refused:
        print(f"✗ {refused}")
        return 1
    if current == after:
        print(f"✓ {path} is already journal_mode={target}.")
        return 0
    print(f"✓ {path}: journal_mode {current} → {after} (header verified).")
    configured = _configured_journal_mode(ctx)
    if configured != target:
        print(f"  Note: config.yaml has database.journal_mode: {configured} — the next open would switch the file "
              f"back. Set `database.journal_mode: {target}` in config.yaml to keep it.")
    return 0


def _configured_journal_mode(ctx: Context[SessionsSetJournalMode]) -> str:
    """`database.journal_mode`, `wal` when unset, unreadable or invalid (`main`'s `resolve_journal_mode`)."""
    try:
        raw = ConfigStore(ctx.home.path).load(lookup=ctx.environ.get).view(DatabaseSection).journal_mode
    except (OSError, Unreadable):
        return "wal"
    mode = raw.strip().lower() if isinstance(raw, str) else ""
    return mode if mode in ("wal", "delete") else "wal"


def optimize_storage(ctx: Context[SessionsOptimizeStorage]) -> int:
    """`main`'s search-index migration to the compact v23 layout: the store's FTS steps rebuild the index from
    the messages (no conversation data changes), then VACUUM returns the freed pages."""
    path = ctx.home.path / "state.db"
    if not path.exists() or not state_repair.fts_work(path):
        print("Search index is already on the compact layout — nothing to do.")
        return 0
    before = path.stat().st_size
    before_mb = before / _MIB
    vacuum = not ctx.args.no_vacuum
    free = shutil.disk_usage(path.parent).free
    need = before if vacuum else int(before * 0.3)
    print(f"Search-index optimization for {path}\n  Current database size: {before_mb:.1f} MB")
    vacuuming = " incl. VACUUM" if vacuum else ""
    print(f"  Free disk: {free / _MIB:.0f} MB (need ~{need / _MIB:.0f} MB to complete{vacuuming})")
    if free < need:
        print("\n⚠ Not enough free disk to complete safely. Free up space, or run with --no-vacuum "
              "(rebuilds the index but doesn't reclaim space until a later VACUUM).")
        return 1
    if before_mb > 500:
        print("  This may take a while on a large database. It runs in the foreground with progress below; "
              "safe to Ctrl-C and re-run (it resumes).")
    if not ctx.args.yes and (refused := confirm("Proceed? [y/N] ")) is not None:
        return refused
    if not ctx.args.force and (refusal := holders.refusal(path, "optimize-storage")):
        print(refusal)
        return 1
    print("Optimizing search-index storage…")
    try:
        upgrade_state(ctx.home.path, keep_backup=False)
        if vacuum:
            with closing(sqlite3.connect(path, isolation_level=None)) as conn:
                conn.execute("VACUUM")
    except (OSError, sqlite3.Error, StoreError) as error:
        print(f"Error: optimization failed: {error}\nNo data was lost. Re-run to resume.")
        return 1
    print("✓ Search index optimized.")
    with closing(sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)) as conn:
        after = conn.execute("PRAGMA page_count").fetchone()[0] * conn.execute("PRAGMA page_size").fetchone()[0]
    saved = before_mb - after / _MIB
    label = f"reclaimed {saved:.1f} MB" if saved >= 0 else f"grew by {-saved:.1f} MB"
    print(f"  Database size: {before_mb:.1f} MB -> {after / _MIB:.1f} MB ({label})")
    return 0


def recover(ctx: Context[SessionsRecover]) -> int:
    """`main`'s offline recovery: on a disposable copy of the source, never touching the active database."""
    args = ctx.args
    source = Path(args.source)
    output = Path(args.output) if args.output is not None else None
    work_dir = Path(args.work_dir) if args.work_dir is not None else None
    report_path = Path(args.report) if args.report is not None else None
    if not args.inspect_only and output is not None and report_path is None:
        report_path = output.with_name(output.name + ".recovery.json")
    usage = ((args.inspect_only and output is not None, "--output cannot be used with --inspect-only."),
             (args.inspect_only and args.allow_partial, "--allow-partial cannot be used with --inspect-only."),
             (not args.inspect_only and output is None, "--output is required unless --inspect-only is used."),
             (report_path is not None and os.path.lexists(report_path.expanduser()),
              f"refusing to overwrite existing report: {report_path}"))
    for bad, message in usage:
        if bad:
            print(f"Error: {message}")
            return 2
    try:
        if args.inspect_only:
            report = recovery.inspect(source, work_dir=work_dir)
        else:
            print("Recovering canonical session data into a new database…")
            progress = _Progress()
            assert output is not None
            report = recovery.recover(source, output, work_dir=work_dir, batch_rows=args.chunk_size,
                                      allow_partial=args.allow_partial, progress=progress)
            progress.finish()
    except (recovery.RecoveryError, OSError, sqlite3.DatabaseError) as error:
        print(f"Error: session recovery failed: {error}\nThe supplied source database was not replaced or deleted.")
        return 1
    document = report.json()
    if report_path is None:
        print(json.dumps(document, indent=2, sort_keys=True))
    else:
        try:
            destination = report_path.expanduser().parent.resolve(strict=True) / report_path.name
            with destination.open("x", encoding="utf-8") as handle:
                json.dump(document, handle, indent=2, sort_keys=True)
                handle.write("\n")
        except OSError as error:
            print(f"Error: could not write recovery report: {error}")
            return 1
        print(f"Recovery report: {destination}")
    match report:
        case recovery.InspectReport():
            return 0 if report.recoverable else 1
        case recovery.RecoverReport():
            return _verdict(report, output, args.allow_partial)


class _Progress:
    """One live-updating `  <table>: n/total` line per table, as `main` draws it."""

    def __init__(self) -> None:
        self.table: str | None = None

    def __call__(self, info: recovery.Copying) -> None:
        table = info.table
        if table != self.table:
            self.finish()
            print(f"  {table}: ", end="", flush=True)
            self.table = table
        suffix = f"/{info.source_rows:,}" if info.source_rows is not None else ""
        print(f"\r  {table}: {info.copied_rows:,}{suffix}", end="", flush=True)

    def finish(self) -> None:
        if self.table is not None:
            print()


def _verdict(report: recovery.RecoverReport, output: Path | None, allow_partial: bool) -> int:
    if report.complete:
        print(f"✓ Recovered database verified at: {output}\n"
              "  The active session database was not changed.\n"
              "  Review the JSON report before installing this database.")
        return 0
    if allow_partial and report.verified:
        counts = report.verification.table_counts
        print(f"✓ Partial recovery output verified at: {output}")
        print(f"  Recovered {counts.get('sessions', 0):,} sessions and {counts.get('messages', 0):,} "
              "messages.\n  The active session database was not changed.\n"
              "  This output is incomplete. Review every skipped range and orphan count in the JSON report before "
              "installing it.")
        return 0
    print("✗ Recovery output did not pass every verification check.\n"
          "  Do not install it. Review the JSON report for partial data or errors.")
    return 1


def _tip(conn: sqlite3.Connection, session: SessionId) -> SessionId:
    """The session a conversation continues on: its newest member, *session* itself when it has no lineage."""
    root = lineage.root_of(conn, session)
    members = lineage.members(conn, root) if root is not None else []
    return members[-1] if members else session


def refresh_prompts(ctx: Context[SessionsRefreshPrompts]) -> int:
    """`main`'s request that continuing sessions rebuild their stored prompt once, on their next turn: an epoch in
    `state_meta`, so it works with the gateway running and across restarts; history and ids are kept."""
    def run(store: SessionStore) -> int:
        session = None
        if target := ctx.args.session:
            if (found := store.resolve_id(target)) is None:
                print(f"No session matches {target!r}.")
                return 1
            # A compacted conversation continues on its tip: a request keyed on the ended root never fires.
            session = store.db.read(lambda conn: _tip(conn, found))
            count = 1 if prompt_refresh.has_prompt(store.db, session) else 0
        else:
            count = prompt_refresh.stored_prompts(store.db)
        epoch = prompt_refresh.request(store.db, session)
        if ctx.args.json:
            print(json.dumps({"epoch": epoch, "session_id": session, "sessions": count}))
            return 0
        print(f"Requested a system prompt refresh for {session or 'every session in this profile'} ({count} "
              "session(s) with a stored prompt).")
        print("Each rebuilds its prompt from the current SOUL.md, skills and context files on its next turn "
              "(one prompt-cache miss per session); conversation history is kept.")
        return 0

    return _with_store(ctx, "refresh-prompts", run)


def _pin_names(document: str) -> list[str] | None:
    """The tool names of a stored tools[] pin (a versioned object or an older bare list; names or full
    definitions); None for a missing or malformed pin, which is never evidence (`main`'s
    `_repair_prompts_pin_names`)."""
    try:
        pin = json.loads(document) if document else None
    except ValueError:
        return None
    tools = pin.get("tools") if isinstance(pin, dict) else pin
    if not isinstance(tools, list):
        return None
    names = []
    for item in tools:
        function = item.get("function") if isinstance(item, dict) else None
        name = item if isinstance(item, str) else function.get("name") if isinstance(function, dict) else None
        if not isinstance(name, str) or not name:
            return None
        names.append(name)
    return names


@dataclass(frozen=True, slots=True)
class _Finding:
    session: SessionId
    chars: int
    reason: str
    targeted: bool = False   # named by the operator (main lists its keys in another order)

    def json(self) -> JsonObject:
        if self.targeted:
            return {"id": self.session, "reason": self.reason, "prompt_chars": self.chars}
        return {"id": self.session, "prompt_chars": self.chars, "reason": self.reason}


def repair_prompts(ctx: Context[SessionsRepairPrompts]) -> int:
    """`main`'s report (and, with --apply, clearing) of stored prompts degraded to a build without skill_manage
    (#122822). A scan clears only rows whose tools[] pin proves skill_manage was sent; a named session is the
    operator's override. A cleared prompt is rebuilt and stored on the session's next turn (`Session.resume`)."""
    args = ctx.args

    def run(store: SessionStore) -> int:
        findings: list[_Finding] = []
        unverifiable: list[_Finding] = []
        target = args.session_id
        found = None
        if target:
            if (found := store.resolve_id(target)) is None:
                print(f"No session matches {target!r}.")
                return 1
            if (row := prompt_refresh.stored_prompt(store.db, found)) is not None and row.prompt:
                findings.append(_Finding(found, len(row.prompt), "targeted clear", targeted=True))
        else:
            for row in prompt_refresh.stored_prompts_of(store.db):
                if not prompt_stored.lacks_skill_guidance(row.prompt):
                    continue
                pin = _pin_names(row.tools)
                if "skill_manage" in (pin or ()):
                    findings.append(_Finding(row.session_id, len(row.prompt), "skill_manage guidance missing while "
                                                                               "the tools[] pin carries skill_manage"))
                elif pin is None:
                    unverifiable.append(_Finding(row.session_id, len(row.prompt), "skills markers missing but the "
                                                                                   "tools[] pin is unavailable or "
                                                                                   "unreadable"))
                elif set(pin) == {"memory"}:  # also a legitimate toolsets=[memory] config: never auto-cleared
                    unverifiable.append(_Finding(row.session_id, len(row.prompt), "memory-only tools[] pin may be a "
                                                                                   "user toolset; clear explicitly by "
                                                                                   "SESSION_ID"))

        def payload(cleared: list[SessionId]) -> str:
            document: JsonObject = {"findings": [f.json() for f in findings],
                                    "unverifiable": [f.json() for f in unverifiable], "apply": args.apply,
                                    "cleared": list[JsonValue](cleared)}
            return json.dumps(document, indent=2)

        if not findings:
            if args.json:
                print(payload([]))
            elif target:
                print(f"{found} already has no stored prompt; nothing to clear.")
            else:
                print("No degraded stored system prompts found.")
                if unverifiable:
                    print(f"{len(unverifiable)} row(s) lacked enough tools[] evidence and were left unchanged.")
            return 0
        if not args.json:
            for finding in findings:
                print(f"  {finding.session}  ({finding.chars} chars) - {finding.reason}")
            if unverifiable:
                print(f"\nSkipped {len(unverifiable)} unverifiable row(s) without enough tools[] evidence.")
        if not args.apply:
            if args.json:
                print(payload([]))
            else:
                print(f"\n{len(findings)} stored prompt(s) can be repaired. Re-run with --apply to clear them; "
                      "the next turn rebuilds a healthy prompt (one prefix-cache break per session).")
            return 0
        if not args.json and (refused := confirm(f"Clear {len(findings)} stored prompt(s)? [y/N] ",
                                                 declined="Aborted - nothing was changed.",
                                                 unattended="--json")) is not None:
            return refused
        cleared = []
        for finding in findings:
            prompt_refresh.clear(store.db, finding.session)
            cleared.append(finding.session)
        if args.json:
            print(payload(cleared))
        else:
            print(f"\nCleared {len(cleared)} stored prompt(s); the next turn for each rebuilds and persists a "
                  "healthy prompt.")
            print("One 'Stored system prompt ... is null' warning per repaired session is expected on that rebuild.")
        return 0

    return _with_store(ctx, "repair-prompts", run)


def retitle_skills(ctx: Context[SessionsRetitleSkills]) -> int:
    """`main`'s repair of titles a `/skill` turn's expanded body produced: each is titled again from what the user
    typed (dry run unless --apply); an answer that is not a title never replaces one; a taken title is numbered."""
    args = ctx.args
    limit = max(1, args.limit or 200)

    def generate(typed: str) -> str | None:
        try:
            made = profile_title(ctx.home, ctx.environ, typed) if typed.strip() else None
        except (ModelError, RouteError) as error:
            log.warning("retitle-skills: title generation failed: %s", error)
            return None
        return made[0] if made else None

    def run(store: SessionStore) -> int:
        candidates = store.db.read(lambda conn: skill_turns.scaffolded_sessions(conn, limit))
        if not candidates:
            print("No sessions were titled from a /skill invocation.")
            return 0
        print(f"{len(candidates)} session(s) opened with a /skill"
              f"{'' if args.apply else ' (dry run — pass --apply to write)'}:")
        changed = 0
        for row in candidates:
            new = generate(skill_turns.describe(row.content) or "")
            if not new or new == row.title:
                continue
            if not new[0].isalnum():   # the side model answered instead of titling: never worse than before
                print(f"  {row.session_id}\n    kept {row.title!r} — got {new!r}")
                continue
            print(f"  {row.session_id}\n    {row.title!r}\n    → {new!r}")
            changed += 1
            if not args.apply:
                continue
            try:
                store.rename(row.session_id, new)
            except TitleRefused:   # taken: numbered as the live auto-titler numbers (base #2, #3, ...)
                numbered = store.db.read(lambda conn, taken=new: next_title_in_lineage(conn, taken))
                try:
                    store.rename(row.session_id, numbered)
                    print(f"    (renamed to {numbered!r} — title was taken)")
                except TitleRefused as error:
                    print(f"    skipped: {error}")
                    changed -= 1
        if not changed:
            print("  every title already reflects the user's request.")
        elif args.apply:
            print(f"✓ Re-titled {changed} session(s).")
        return 0

    return _with_store(ctx, "retitle-skills", run)


def repair_routing(ctx: Context[SessionsRepairRouting]) -> int:
    """`main`'s report (and, with --apply, repair) of gateway conversations whose rows lost their routing identity
    (#82616): each orphan re-stamped from the keyed session it unambiguously continues (`store.routing_repair`)."""
    args = ctx.args
    owner = ctx.home.profile.name

    def run(store: SessionStore) -> int:
        found = store.db.read(lambda conn: routing_repair.orphans(conn, owner, max_gap=args.max_gap_seconds))
        adoptable = [o for o in found if o.adoptable]
        for orphan in found:
            print(f"{orphan.orphan_id}  ({orphan.source}, {orphan.message_count} messages)")
            if orphan.adoptable:
                print(f"  → adopt into {orphan.session_key} (from {orphan.donor_id}, evidence: {orphan.evidence})")
            else:
                print(f"  ✗ not repairable — {orphan.reason}")
        if not found:
            print("✓ No gateway sessions are missing their routing identity.")
            return 0
        if not adoptable:
            print(f"\n{len(found)} orphaned session(s) found, none unambiguously repairable. Nothing to do.")
            return 0
        if not args.apply:
            print(f"\n{len(adoptable)} of {len(found)} orphaned session(s) can be repaired. "
                  "Re-run with --apply to perform them.")
            return 0
        print("\nStop the gateway before applying — a running gateway still holds the old routing mapping in memory.")
        if (refused := confirm(f"Adopt {len(adoptable)} orphaned session(s)? [y/N] ",
                               declined="Aborted — nothing was changed.", unattended=None)) is not None:
            return refused
        repaired = 0
        for orphan in adoptable:
            assert orphan.donor_id is not None
            if store.db.write(lambda conn, o=orphan.orphan_id, d=orphan.donor_id:
                              routing_repair.adopt(conn, o, d, owner)):
                repaired += 1
                print(f"✓ {orphan.orphan_id} now owns {orphan.session_key}")
            else:
                print(f"✗ {orphan.orphan_id} was not adopted (the row changed since it was reported)")
        print(f"\nRepaired {repaired} of {len(adoptable)} session(s).")
        return 0

    return _with_store(ctx, "repair-routing", run)


NOTHING_TO_ADOPT = ("Nothing to adopt: in this version every chat in this profile is open to its gateway's clients "
                    "(the Webapp included) as it is; {count} chat(s) found, none changed.")


def _by_title(store: SessionStore, name: str) -> str | None:
    row = store.db.read(lambda conn: conn.execute("SELECT id FROM sessions WHERE title = ? ORDER BY started_at DESC "
                                                  "LIMIT 1", (name,)).fetchone())
    return None if row is None else str(row[0])


def _confirm_discard(session: str, rows: list[str]) -> bool:
    print(f"Discard {len(rows)} lost turn(s) on session {session}? They are acknowledged, not replayed.")
    for row in rows:
        print(f"  {row}")
    try:
        return input("Proceed? [y/N] ").strip().lower() in {"y", "yes"}
    except EOFError:
        return False


def discard(ctx: Context[SessionsDiscard]) -> int:
    """Acknowledge a session's lost turns (unknown admissions): every one, or those named by `--admission`."""
    args = ctx.args

    def run(store: SessionStore) -> int:
        session = store.resolve_id(args.session) or _by_title(store, args.session)
        if session is None:
            print(f"Error: No session found matching '{args.session}'. Use 'hermes sessions list' to see available "
                  "sessions.", file=sys.stderr)
            return 1
        ledger = Admissions(store.db)
        unknown = ledger.unknown(session)
        chosen = unknown
        if args.admission:
            wanted = set(args.admission)
            chosen = [row for row in unknown if row.id in wanted]
            if missing := sorted(wanted - {row.id for row in chosen}):
                print("Error: Not an unknown (lost) admission of this session: " + ", ".join(missing),
                      file=sys.stderr)
                return 1
        if not chosen:
            print(f"Nothing to discard: session {session} has no unknown admission.")
            return 0
        if not args.yes:
            if not sys.stdin.isatty():
                print("Refusing to discard without confirmation on a non-interactive stdin; pass --yes.",
                      file=sys.stderr)
                return 2
            if not _confirm_discard(session, [row.id for row in chosen]):
                print("Cancelled; nothing was discarded.")
                return 1
        for row in chosen:
            ledger.finish(row.id, "discarded")
            print(f"Discarded {row.id}")
        return 0

    return _with_store(ctx, "discard", run)


def adopt(ctx: Context[SessionsAdopt]) -> int:
    """Nothing to adopt in this version (module docstring): the count of the profile's chats, nothing changed."""
    path = ctx.home.path / "state.db"
    count = 0
    if path.exists():
        try:
            with closing(sqlite3.connect(f"file:{path}?mode=ro", uri=True)) as conn:
                count = conn.execute("SELECT COUNT(*) FROM sessions WHERE parent_session_id IS NULL").fetchone()[0]
        except sqlite3.Error as error:
            print(f"Error: could not read {path}: {error}", file=sys.stderr)
            return 1
    print(NOTHING_TO_ADOPT.format(count=count))
    return 0
