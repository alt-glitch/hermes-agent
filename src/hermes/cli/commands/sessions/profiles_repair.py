"""`hermes sessions repair-profiles`: crossed-profile durable state settled across every profile's store, as `main`
has it (`hermes_cli/sessions_repair_profiles.py`, `sessions_cmd_repair_profiles.py`).

The per-profile stores and the identity fences are forward-only: new rows land under the right profile, but nothing
else walks the stores and settles what an older release left crossed. This names eleven kinds of crossing (one per
`_KINDS` row) and, with `--apply`, settles the repairable ones; the rest are reported with the reason.

Legacy `agent:main:` rows inside a named profile's store are reported unless `--legacy-main` says what they are: a
standalone gateway's own history (`rekey` to the profile's namespace, #113884) or a default chat that leaked in
(`move` to the root store, #102157). The row cannot tell the two apart, and a wrong guess hands a conversation to the
other bot. A profile whose config sets `gateway.standalone` runs its own gateway: its rows and routing are its own.

Report-only by default; `--apply` refuses while a gateway of any scanned home runs (it holds the routing index in
memory and writes it back), snapshots every store first, and is idempotent: a second run finds nothing.
"""

import contextlib
import json
import logging
import sqlite3
import sys
from collections.abc import Callable, Generator, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from hermes.cli.commands.sessions import _confirm as confirm
from hermes.core import fs
from hermes.core.home import PROFILES_DIR
from hermes.store import profile_repair as repair
from hermes.store.db import Database, StoreError

if TYPE_CHECKING:
    from hermes.cli.context import Context
    from hermes.cli.table.sessions import SessionsRepairProfiles

log = logging.getLogger(__name__)

VOICE_MODE_FILE = "gateway_voice_mode.json"
_KINDS = {
    "mislabelled": "profile_name disagrees with the row's own session key",
    "wrong_store": "rows in another profile's store",
    "legacy_main": "legacy agent:main rows inside a named profile's store",
    "stale_receipt": "local/API receipts an older repair left on agent:main",
    "unclaimed_namespace": "rows keyed to a profile that does not exist",
    "crossed_parent": "parent_session_id crossing profile namespaces",
    "routing_stray": "routing rows outside the default store",
    "routing_unclaimed": "routing rows for a profile that does not exist",
    "topic_profile_less": "Telegram topic bindings without their bot's profile",
    "voice_profile_less": "voice-mode entries without their bot's profile",
    "sessions_json_unclaimed": "sessions.json entries for a profile that does not exist",
}
_TRUE, _FALSE = frozenset({"1", "true", "yes", "on"}), frozenset({"0", "false", "no", "off"})

type Counts = dict[str, int]
type Fix = Callable[[Stores], Counts]


@dataclass(frozen=True, slots=True)
class Store:
    """One profile's home; `routing` marks the root, whose store holds the multiplexer's routing index."""
    profile: str
    home: Path
    routing: bool = False


@dataclass(slots=True)
class Finding:
    kind: str
    store: str
    subject: str
    detail: str
    action: str | None = None   # what --apply does; None: reported only
    reason: str | None = None   # why it is reported only
    fix: Fix | None = field(default=None, repr=False, compare=False)

    def as_json(self) -> dict[str, str | None]:
        return {"kind": self.kind, "store": self.store, "subject": self.subject, "detail": self.detail,
                "action": self.action, "reason": self.reason}


class Stores:
    """Every store of one run, each opened at most once. A report never creates or upgrades a file (an older
    store is read through a private upgraded copy); an apply opens each for writing, created when a move lands."""

    def __init__(self, *, writable: bool) -> None:
        self.writable = writable
        self._open: dict[Path, Database | None] = {}
        self._stack = contextlib.ExitStack()

    def db(self, store: Store) -> Database | None:
        from hermes.store.sessions import inspect_history, open_state

        if store.home not in self._open:
            if self.writable:
                db = open_state(store.home)
                self._stack.callback(db.close)
            else:
                reader = self._stack.enter_context(inspect_history(store.home))
                db = None if reader is None else reader.db
            self._open[store.home] = db
        return self._open[store.home]

    def read[T](self, store: Store, query: Callable[[sqlite3.Connection], T], empty: T) -> T:
        db = self.db(store)
        return empty if db is None else db.read(query)

    def write[T](self, store: Store, change: Callable[[sqlite3.Connection], T]) -> T:
        db = self.db(store)
        assert db is not None and self.writable
        return db.write(change)

    def close(self) -> None:
        self._stack.close()


def stores_of(root: Path) -> list[Store]:
    """The root (it holds the routing index: the multiplexer's routing home is its launch home) and every live
    named profile, whether or not it has written a `state.db` yet."""
    from hermes.core.home import ProfileStore

    named = ProfileStore(root).profiles()
    return [Store("default", root, routing=True), *(Store(p.name, root / PROFILES_DIR / p.name) for p in named)]


def _config(home: Path) -> dict[str, Any]:
    from hermes.core.config import yaml

    try:
        tree = yaml.parse((home / "config.yaml").read_bytes().decode("utf-8-sig"))
    except (OSError, ValueError):
        return {}
    return tree if isinstance(tree, dict) else {}


def standalone(home: Path) -> bool:
    """`gateway.standalone: true` in the profile's own config: it opts out of the host multiplexer."""
    from hermes.core.scalars import parse_bool

    section = _config(home).get("gateway")
    return isinstance(section, dict) and parse_bool(section.get("standalone"), default=False)


def multiplexes(root: Path, environ: Mapping[str, str]) -> bool:
    """Does the default gateway serve every profile? The live gateway's recorded `served_profiles`, else whether
    the operator set the flag at all (`main` retired an explicit false: the gateway multiplexes anyway), else
    False: an unset flag is the gateway's own decision at boot, never guessed here."""
    from hermes.cli.commands.profile import gateway

    if gateway(root) is not None:
        try:
            record = json.loads((root / "gateway_state.json").read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            record = None
        served = record.get("served_profiles") if isinstance(record, dict) else None
        if isinstance(served, list):
            return bool(served)
    raw = environ.get("GATEWAY_MULTIPLEX_PROFILES", "").strip().lower()
    if raw in _TRUE or raw in _FALSE:
        return True
    tree = _config(root)
    section = tree.get("gateway")
    nested = section.get("multiplex_profiles") if isinstance(section, dict) else None
    return (tree.get("multiplex_profiles") if tree.get("multiplex_profiles") is not None else nested) is not None


def live_gateways(stores: list[Store]) -> list[tuple[str, int | None]]:
    from hermes.cli.commands.profile import gateway

    return [(s.profile, running.pid) for s in stores if (running := gateway(s.home)) is not None]


class Plan:
    def __init__(self, stores: list[Store], *, legacy_main: str, multiplexed: bool) -> None:
        self.stores = stores
        self.by_profile = {s.profile: s for s in stores}
        self.routing = next((s for s in stores if s.routing), None)
        self.legacy_main = legacy_main
        self.multiplexed = multiplexed
        # A profile that still opts out of the host multiplexer is an island: its agent:main rows and its routing
        # index are its own live gateway's state, never strays.
        self.islands = {s.profile for s in stores if s.profile != "default" and standalone(s.home)}
        self.findings: list[Finding] = []
        self._moves: dict[tuple[Path, Path], Move] = {}

    @property
    def repairable(self) -> list[Finding]:
        return [f for f in self.findings if f.fix is not None]

    def scan(self, handles: Stores) -> Plan:
        for store in self.stores:
            self._sessions(handles, store)
            self._topics(handles, store)
        for store in self.stores:
            self._routing(handles, store)
        if self.routing is not None:
            self._voice_modes(handles, self.routing)
            self._sessions_json(self.routing)
        return self

    # -- sessions ----------------------------------------------------------------------------------------------

    def _sessions(self, handles: Stores, store: Store) -> None:
        found = handles.read(store, lambda conn: repair.crossed(conn, store.profile), repair.Crossed())
        moving: set[str] = set()
        held = held_lineages([r for r in found.foreign if self._would_move(store, r)])
        for row in found.foreign:
            if row["id"] in held:
                moving.add(row["id"])  # neither relabelled nor severed in place: it is a stray
                self.findings.append(Finding(
                    "wrong_store", store.profile, row["id"],
                    f"key {row['session_key']!r} ({row['message_count']} messages) sits in the {store.profile} store",
                    reason=held[row["id"]]))
                continue
            self._foreign(store, row, moving)
        self._stale_receipts(handles, store)
        for row in found.mislabelled:
            if row["id"] in moving:
                continue  # the move stamps the right label
            if store.profile != "default" and row["session_key"].startswith(repair.LEGACY_MAIN):
                continue  # the named profile may own a standalone gateway's legacy chat: only --legacy-main says
            self.findings.append(Finding(
                "mislabelled", store.profile, row["id"],
                f"profile_name={row['profile_name']!r} but key {row['session_key']!r} belongs to "
                f"{row['key_profile']!r}", action=f"relabel to {row['key_profile']!r}",
                fix=lambda h, st=store, sid=row["id"]: {"relabelled": h.write(st, lambda c: repair.relabel(c, [sid]))}))
        for row in found.crossed_parents:
            if row["id"] in moving:
                continue  # the import drops a parent that is not in the target store
            self.findings.append(Finding(
                "crossed_parent", store.profile, row["id"],
                f"{row['key_profile']!r} row inherits from parent {row['parent_session_id']} keyed under "
                f"{row['parent_profile']!r}", action="sever parent_session_id",
                fix=lambda h, st=store, sid=row["id"]: {"severed": h.write(st, lambda c: repair.sever(c, [sid]))}))

    def _would_move(self, store: Store, row: dict[str, Any]) -> bool:
        """Does the plan copy this row to another store (`_foreign`'s decision, made before it)?"""
        if row["key_profile"] == "default" and store.profile != "default":
            return store.profile not in self.islands and self.legacy_main == "move" and self.routing is not None
        return row["key_profile"] in self.by_profile

    def _foreign(self, store: Store, row: dict[str, Any], moving: set[str]) -> None:
        owner, sid = row["key_profile"], row["id"]
        detail = f"key {row['session_key']!r} ({row['message_count']} messages) sits in the {store.profile} store"
        if owner == "default" and store.profile != "default":
            self._legacy_main(store, row, moving)
            return
        if owner not in self.by_profile:
            self.findings.append(Finding(
                "unclaimed_namespace", store.profile, sid, detail,
                reason=f"no live profile named {owner!r}; create it, then rerun, or "
                       f"`hermes profile migrate-identity {owner} <target>`"))
            return
        moving.add(sid)
        self.findings.append(Finding("wrong_store", store.profile, sid, detail, action=f"move to the {owner} store",
                                     fix=self._move(store, self.by_profile[owner]).fix_for(sid)))

    def _stale_receipts(self, handles: Stores, store: Store) -> None:
        """Receipts an older `--legacy-main rekey` left on `agent:main:` while their row moved on: the row already
        says whose chat it is, so aligning the receipt is not a choice (every reset or compression rereads it)."""
        if store.profile == "default" or store.profile in self.islands:
            return
        for sid in handles.read(store, lambda conn: repair.stale_receipts(conn, store.profile), []):
            self.findings.append(Finding(
                "stale_receipt", store.profile, sid,
                f"session row is on agent:{store.profile}: but its receipt still routes agent:main:",
                action=f"rekey the receipt to agent:{store.profile}:",
                fix=lambda h, st=store, i=sid: _rekey(h, st, i, receipt=True)))

    def _legacy_main(self, store: Store, row: dict[str, Any], moving: set[str]) -> None:
        if store.profile in self.islands:
            return  # agent:main is the namespace its own standalone gateway minted, not a default-profile leak
        sid = row["id"]
        detail = (f"legacy default-namespace key {row['session_key']!r} ({row['message_count']} messages) "
                  f"in the {store.profile} store")
        if self.legacy_main == "rekey":
            self.findings.append(Finding("legacy_main", store.profile, sid, detail,
                                         action=f"rekey to agent:{store.profile}:",
                                         fix=lambda h, st=store, i=sid: _rekey(h, st, i, receipt=False)))
        elif self.legacy_main == "move" and self.routing is not None:
            moving.add(sid)
            self.findings.append(Finding("legacy_main", store.profile, sid, detail,
                                         action="move to the default store",
                                         fix=self._move(store, self.routing).fix_for(sid)))
        else:
            self.findings.append(Finding(
                "legacy_main", store.profile, sid, detail,
                reason="either a standalone gateway's own history (--legacy-main rekey) or a default chat that "
                       "leaked in (--legacy-main move); the row cannot say which"))

    def _move(self, src: Store, dst: Store) -> Move:
        return self._moves.setdefault((src.home, dst.home), Move(src, dst))

    # -- topics, routing, voice mode, sessions.json ------------------------------------------------------------

    def _topics(self, handles: Stores, store: Store) -> None:
        for row in handles.read(store, repair.profile_less_topics, []):
            self.findings.append(Finding(
                "topic_profile_less", store.profile, f"chat {row['chat_id']} thread {row['thread_id']}",
                f"telegram topic binding labelled 'default' but keyed {row['session_key']!r}",
                action=f"relabel to {row['key_profile']!r}",
                fix=lambda h, st=store, r=row: h.write(st, lambda c: repair.relabel_topics(c, [r]))))

    def _routing(self, handles: Stores, store: Store) -> None:
        if store.profile in self.islands:
            return  # an opted-out profile owns its routing index
        for row in handles.read(store, repair.routing_rows, []):
            owner = repair.key_profile(row["session_key"])
            if owner is None:
                continue
            subject = f"{row['session_key']} (scope {row['scope']!r})"
            if store.routing:
                if owner not in self.by_profile:
                    self.findings.append(Finding(
                        "routing_unclaimed", store.profile, subject,
                        f"routing row for a namespace no live profile claims ({owner!r}); every inbound event on "
                        "it logs a missing-profile error", action="delete",
                        fix=lambda h, st=store, r=row: {"routing_deleted": h.write(
                            st, lambda c: repair.delete_routes(c, [(r["scope"], r["session_key"])]))}))
                continue
            if not row["scope"] and not (owner == "default" and self.legacy_main == "move"):
                # An un-scoped local/API route lives in its owning profile's store; a legacy-main move hands its
                # session, and so its route, to the default store.
                continue
            if owner == store.profile and not self.multiplexed:
                continue  # a standalone gateway's own index lives in its own store
            routing = self.routing
            if routing is None:
                continue
            self.findings.append(Finding(
                "routing_stray", store.profile, subject,
                f"routing row in the {store.profile} store; the index lives in the default store",
                action="move to the default store (existing row there wins)",
                fix=lambda h, st=store, r=row, rs=routing: _move_route(h, st, rs, r)))

    def _voice_modes(self, handles: Stores, store: Store) -> None:
        path = store.home / VOICE_MODE_FILE
        data = _json_file(path)
        if data is None:
            return
        for key in sorted(k for k in data if isinstance(k, str) and k.count(":") == 1):
            platform, chat = key.split(":", 1)
            owners: set[str] = set()
            for each in self.stores:
                owners |= handles.read(each, lambda conn, p=platform, c=chat: repair.chat_profiles(conn, p, c), set())
            if not owners or "default" in owners:
                continue  # the default bot speaks there: the unprefixed key is its own
            if len(owners) > 1:
                self.findings.append(Finding(
                    "voice_profile_less", store.profile, key,
                    f"voice mode entry without a profile; chat is held by {sorted(owners)}",
                    reason="more than one non-default bot speaks in this chat"))
                continue
            owner = next(iter(owners))
            self.findings.append(Finding(
                "voice_profile_less", store.profile, key,
                f"voice mode {data[key]!r} without a profile; chat is held only by {owner!r}",
                action=f"rekey to {owner}:{key}", fix=lambda _h, k=key, o=owner: _rekey_voice(path, k, o)))

    def _sessions_json(self, store: Store) -> None:
        path = store.home / "sessions" / "sessions.json"
        data = _json_file(path)
        if data is None:
            return
        for key in sorted(k for k in data if isinstance(k, str) and not k.startswith("_")):
            owner = repair.key_profile(key)
            if owner is None or owner in self.by_profile:
                continue
            self.findings.append(Finding(
                "sessions_json_unclaimed", store.profile, key,
                f"sessions.json mirror entry for a namespace no live profile claims ({owner!r}); the legacy import "
                "re-injects it into routing on every boot", action="delete entry",
                fix=lambda _h, k=key: _drop_mirror_entry(path, k)))

    # -- apply -------------------------------------------------------------------------------------------------

    def apply(self, handles: Stores, snapshot: Callable[[Store], str | None]) -> dict[str, Any]:
        """Every repairable fix, after one snapshot of each existing store. Each fix re-checks its precondition, so
        a partial run leaves a state the next run completes; one failing row does not abandon the rest."""
        snapshots = {s.profile: snapshot(s) for s in self.stores if (s.home / "state.db").exists()}
        totals: Counts = {}
        failures: list[dict[str, str]] = []
        for finding in self.repairable:
            assert finding.fix is not None
            try:
                for key, count in finding.fix(handles).items():
                    totals[key] = totals.get(key, 0) + int(count)
            except (OSError, ValueError, sqlite3.Error, StoreError) as error:
                log.warning("repair-profiles: %s on %s failed", finding.kind, finding.subject, exc_info=True)
                failures.append({"kind": finding.kind, "subject": finding.subject,
                                 "error": f"{type(error).__name__}: {error}"})
        return {"snapshots": snapshots, "totals": totals, "failures": failures}


def _rekey(handles: Stores, store: Store, sid: str, *, receipt: bool) -> Counts:
    renamed = handles.write(store, lambda conn: repair.rekey_legacy_main(conn, [sid], store.profile))
    # A stale receipt's row was renamed already: the aligned receipt is what this repair did.
    return {"receipts_rekeyed": 1} if receipt else {"rekeyed": renamed}


def _move_route(handles: Stores, store: Store, routing: Store, row: dict[str, Any]) -> Counts:
    """The row as it is at apply time: a legacy-main rekey earlier in this run may have renamed its key, and one pass
    then finishes both repairs instead of adopting the old key and leaving the renamed row for a second run."""
    keys = [row["session_key"]]
    if keys[0].startswith(repair.LEGACY_MAIN):
        keys.append(repair.namespace(store.profile) + keys[0][len(repair.LEGACY_MAIN):])
    current = handles.write(store, lambda conn: repair.routing_row(conn, row["scope"], keys))
    if current is None:
        return {}
    entry = (current["scope"], current["session_key"], current["entry_json"], current["updated_at"])
    adopted = handles.write(routing, lambda conn: repair.adopt_routes(conn, [entry]))
    deleted = handles.write(store, lambda conn: repair.delete_routes(conn, [entry[:2]]))
    return {"routing_adopted": adopted, "routing_deleted": deleted}


class Move:
    """Every session moving from one store to another, moved together: export all, import all (parents first, so a
    moved child keeps its moved parent), then delete from the source. A row that fails is that row's alone: the
    rest still move, and only its lineage (descendants, and the parent it still points at here) waits with it."""

    def __init__(self, src: Store, dst: Store) -> None:
        self.src, self.dst = src, dst
        self.ids: list[str] = []
        self._result: dict[str, Counts] | None = None
        self._errors: dict[str, Exception] = {}

    def fix_for(self, sid: str) -> Fix:
        self.ids.append(sid)
        return lambda handles: self._outcome(handles, sid)

    def _outcome(self, handles: Stores, sid: str) -> Counts:
        result = self.run(handles)
        if sid in self._errors:
            raise self._errors[sid]
        return result.get(sid, {"missing": 1})

    def run(self, handles: Stores) -> dict[str, Counts]:
        if self._result is not None:
            return self._result
        payloads: dict[str, dict[str, Any] | None] = {}
        for sid in self.ids:
            try:
                payloads[sid] = handles.write(self.src, lambda conn, s=sid: repair.export_session(conn, s))
            except repair.Ledgered as error:  # it gained ledger rows since the scan: never copied
                self._errors[sid] = error
        ordered = parents_first([p for p in payloads.values() if p is not None])
        result = {sid: {"missing": 1} for sid, p in payloads.items() if p is None and sid not in self._errors}
        for payload in ordered:
            sid, parent = payload["session"]["id"], payload["session"].get("parent_session_id")
            if parent in self._errors:
                # Imported now, it would land without its parent and never regain the link.
                self._errors[sid] = StoreError(
                    f"its parent {parent} did not move; kept in the {self.src.profile} store with it")
                continue
            try:
                outcome = handles.write(self.dst,
                                        lambda conn, p=payload: repair.import_session(conn, p, self.dst.profile))
            except (sqlite3.Error, StoreError) as error:
                self._errors[sid] = error
                continue
            if handles.write(self.dst, lambda conn, s=sid: repair.count_messages(conn, s)) < len(payload["messages"]):
                log.warning("repair-profiles: %s copied into %s with fewer messages than the source; source row kept",
                            sid, self.dst.profile)
                result[sid] = {"copied_incomplete": 1}
                continue
            result[sid] = {outcome: 1}
        # Deleting a row detaches its children still in the source; a child that did not move must find its parent
        # there on the next run.
        awaited = {p["session"].get("parent_session_id") for p in ordered if p["session"]["id"] in self._errors}
        for payload in ordered:
            sid = payload["session"]["id"]
            if sid not in result or sid in awaited or "copied_incomplete" in result[sid]:
                continue
            try:
                if handles.write(self.src, lambda conn, s=sid: repair.delete_moved(conn, s)):
                    result[sid]["moved"] = 1
            except (sqlite3.Error, StoreError) as error:
                self._errors[sid] = error
        self._result = result
        return result


def held_lineages(foreign: list[dict[str, Any]]) -> dict[str, str]:
    """Stray rows that must stay put, with the reason: a row the gateway ledger references cannot be deleted from
    its store, so a copy would leave the session in both; the strays linked to it by parent stay with it."""
    by_id = {row["id"]: row for row in foreign}
    groups: dict[str, set[str]] = {sid: {sid} for sid in by_id}
    for row in foreign:
        parent = row.get("parent_session_id")
        if isinstance(parent, str) and parent in by_id and groups[parent] is not groups[row["id"]]:
            merged = groups[parent] | groups[row["id"]]
            for sid in merged:
                groups[sid] = merged
    held: dict[str, str] = {}
    for sid, row in by_id.items():
        anchors = sorted(m for m in groups[sid] if by_id[m].get("ledgered"))
        if row.get("ledgered"):
            held[sid] = "has gateway admission/worker history, which a move cannot carry"
        elif anchors:
            held[sid] = f"its lineage holds {anchors[0]}, which has gateway admission/worker history"
    return held


def parents_first(payloads: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Every parent in the batch before its children (a cycle, impossible in a well-formed store, keeps the order)."""
    pending = {p["session"]["id"]: p for p in payloads}
    ordered: list[dict[str, Any]] = []
    while pending:
        ready = [sid for sid, p in pending.items() if p["session"].get("parent_session_id") not in pending]
        for sid in ready or list(pending):
            ordered.append(pending.pop(sid))
    return ordered


def _json_file(path: Path) -> dict[str, Any] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _rekey_voice(path: Path, key: str, owner: str) -> Counts:
    data = _json_file(path)
    if data is None or key not in data:
        return {}
    data.setdefault(f"{owner}:{key}", data.pop(key))
    fs.write_json(path, data)
    return {"voice_rekeyed": 1}


def _drop_mirror_entry(path: Path, key: str) -> Counts:
    data = _json_file(path)
    if data is None or key not in data:
        return {}
    del data[key]
    fs.write_json(path, data, mode=0o600)
    return {"sessions_json_dropped": 1}


def _snapshot(store: Store) -> str | None:
    from hermes.services.backup import take_snapshot

    try:
        taken = take_snapshot(store.home, "repair-profiles")
    except OSError as error:
        log.warning("repair-profiles: snapshot of %s failed: %s", store.home, error)
        return None
    return taken.id if taken is not None else None


def _report(findings: list[Finding]) -> None:
    grouped: dict[str, list[Finding]] = {}
    for finding in findings:
        grouped.setdefault(finding.kind, []).append(finding)
    for kind, rows in grouped.items():
        print(f"\n{_KINDS.get(kind, kind)} ({len(rows)}):")
        for finding in rows:
            print(f"  [{finding.store}] {finding.subject}\n      {finding.detail}")
            print(f"      → {finding.action}" if finding.action else f"      ✗ not repaired — {finding.reason}")


@contextlib.contextmanager
def _scanned(stores: list[Store], *, legacy_main: str, writable: bool, root: Path,
             environ: Mapping[str, str]) -> Generator[tuple[Plan, Stores]]:
    handles = Stores(writable=writable)
    try:
        plan = Plan(stores, legacy_main=legacy_main, multiplexed=multiplexes(root, environ))
        yield plan.scan(handles), handles
    finally:
        handles.close()


def repair_profiles(ctx: Context[SessionsRepairProfiles]) -> int:
    args = ctx.args
    root = ctx.home.root
    stores = stores_of(root)
    names = ", ".join(s.profile for s in stores)
    if args.apply and (live := live_gateways(stores)):
        # Before any store is opened for writing: the live gateway holds the routing index in memory and would
        # write it back over the repair.
        running = ", ".join(f"{profile} (pid {pid})" for profile, pid in live)
        print(f"A gateway is running for: {running}. It holds the routing index in memory and would write it back "
              "over this repair. Stop it (`hermes gateway stop`), then re-run --apply.", file=sys.stderr)
        return 1
    with _scanned(stores, legacy_main=args.legacy_main, writable=args.apply, root=root, environ=ctx.environ) as (
            plan, handles):
        findings, repairable = plan.findings, plan.repairable
        if args.json and not args.apply:
            print(json.dumps({"stores": [s.profile for s in stores], "findings": [f.as_json() for f in findings],
                              "repairable": len(repairable)}, indent=2))
            return 0
        if not args.json:
            print(f"Scanned {len(stores)} profile store(s): {names}")
            if not findings:
                print("✓ No crossed-profile state found.")
                return 0
            _report(findings)
        if not args.apply:
            print(f"\n{len(repairable)} of {len(findings)} finding(s) can be repaired. "
                  "Re-run with --apply to perform them.")
            return 0
        if not repairable:
            print(json.dumps({"findings": [f.as_json() for f in findings], "applied": {}}, indent=2)
                  if args.json else "\nNothing to repair.")
            return 0
        if not args.yes and not args.json and (refused := confirm(
                f"\nApply {len(repairable)} repair(s)? A snapshot of every store is taken first. [y/N] ",
                declined="Aborted — nothing was changed.")) is not None:
            return refused
        result = plan.apply(handles, _snapshot)
    if args.json:
        print(json.dumps({"findings": [f.as_json() for f in findings], "applied": result}, indent=2))
    else:
        for profile, snap in result["snapshots"].items():
            print(f"  snapshot [{profile}]: {snap or 'FAILED'}")
        applied = ", ".join(f"{k}={v}" for k, v in sorted(result["totals"].items()) if v)
        print(f"\nApplied: {applied or 'nothing'}")
        for failure in result["failures"]:
            print(f"  ✗ {failure['kind']} {failure['subject']}: {failure['error']}")
        print("Re-run without --apply to confirm the stores are clean.")
    return 1 if result["failures"] else 0
