"""Background work of a session, as values: its processes (`hermes.core.background.Process`: list, stop) and
its delegations (`hermes.core.delegation.Delegation`, including live stop and steer), and the checkpoints of its
folder (`rollback.list`, `rollback.diff`, `rollback.restore`: what `/rollback` is drawn from).

Only the server running a process can stop it. Completed commands also appear from the profile's
retained receipts. Only live changes reach the session stream as `process.changed`.
"""

from pathlib import Path
from typing import TYPE_CHECKING

from hermes.agent import SessionBusy
from hermes.agent.checkpoints.store import CheckpointError, CheckpointsOff, Rollback
from hermes.core.background import OutputChunk, Process
from hermes.rpc import events as ev
from hermes.rpc import methods as m
from hermes.rpc.handlers.records import message_ref
from hermes.rpc.live.sessions import Busy, BusyElsewhere
from hermes.rpc.server import Call, Fail, Handlers
from hermes.rpc.types import MessageId, SessionId

if TYPE_CHECKING:
    from hermes.agent import Session
    from hermes.rpc.assembly import Services


def register(handlers: Handlers[Services]) -> None:
    handlers.add(m.PROCESSES_LIST)(processes)
    handlers.add(m.PROCESSES_STOP)(stop)
    handlers.add(m.PROCESSES_FOLLOW)(follow)
    handlers.add(m.DELEGATIONS_LIST)(delegations)
    handlers.add(m.DELEGATIONS_CONTROL)(control_child)
    handlers.add(m.ROLLBACK_LIST)(rollback_list)
    handlers.add(m.ROLLBACK_DIFF)(rollback_diff)
    handlers.add(m.ROLLBACK_RESTORE)(rollback_restore)


_PAGE = 500   # `sessions.messages`' largest page
PROFILE_FOLDER = ("Not restored: this conversation works in {cwd}, which holds the Hermes profile, and a restore "
                  "there could overwrite the running server's own files. Nothing was changed.")


def profile_folder_refusal(profile: Path, cwd: Path) -> str | None:
    """Why no restore runs for a conversation working in the profile folder or above it: its snapshots hold the
    running server's own files (state.db, config.yaml), and any restore can put them back (with no agent-write
    ledger a plain restore is a full one, as in `main`, which does restore there)."""
    return PROFILE_FOLDER.format(cwd=cwd) if profile.resolve().is_relative_to(cwd.resolve()) else None


def control_child(call: Call[Services], params: m.ControlChild) -> m.ChildReceipt:
    return m.ChildReceipt(accepted=call.services.engine.control_child(params))


def delegations(call: Call[Services], params: m.SessionRef) -> m.DelegationList:
    return m.DelegationList(delegations=call.services.engine.delegations(params.session))


def processes(call: Call[Services], params: m.SessionRef) -> m.ProcessList:
    return m.ProcessList(processes=call.services.engine.processes(params.session))


def stop(call: Call[Services], params: m.StopProcess) -> Process:
    stopped = call.services.engine.stop_process(params.session, params.process)
    if stopped is None:
        raise Fail("not_found", f"no process {params.process} in {params.session}", path="$.process")
    return stopped


def _stored(call: Call[Services], session: SessionId) -> None:
    """A conversation these methods may open: stored, and not a cron run (opening one would adopt it; main's
    methods need a live session, which a scheduled run never is on its server)."""
    row = call.services.catalog.get(session)
    if row is None:
        raise Fail("not_found", "This conversation is unavailable.")
    if row.source == "cron":
        raise Fail("conflict", "This scheduled run is read-only.")


def rollback_list(call: Call[Services], params: m.SessionRef) -> m.RollbackList:
    """`main`'s `rollback.list` (tui_gateway/methods_tools.py): what its terminal UI and desktop draw `/rollback`
    from."""
    _stored(call, params.session)
    try:
        rows = call.services.engine.use(params.session, lambda session: session.checkpoints())
    except CheckpointsOff:
        return m.RollbackList(enabled=False)
    return m.RollbackList(enabled=True, checkpoints=tuple(
        m.RollbackCheckpoint(hash=row.hash, timestamp=row.timestamp, message=row.reason) for row in rows))


def rollback_diff(call: Call[Services], params: m.RollbackDiffRequest) -> m.RollbackDiff:
    """`main`'s `rollback.diff`: the stat and the diff (cut at 4000 characters) since a checkpoint."""
    _stored(call, params.session)
    try:
        found = call.services.engine.use(params.session, lambda session: session.checkpoint_diff(params.hash))
    except CheckpointsOff:
        raise Fail("invalid_params", "Checkpoints are not enabled for this conversation.") from None
    except CheckpointError as error:
        raise Fail("invalid_params", str(error)) from None
    return m.RollbackDiff(stat=found.stat, diff=found.diff[:4000])


def rollback_restore(call: Call[Services], params: m.RollbackRestoreRequest) -> m.RollbackRestored:
    """`main`'s `rollback.restore` (tui_gateway/methods_tools.py): one file is put back at once, even while a
    turn runs (it only touches the disk); the whole folder waits for an idle conversation (busy otherwise, `main`'s
    4009) and takes the newest turn back when it made or followed the checkpoint, announced as
    `history.rewound`. A restore that could not be done answers `success: false` in its words."""
    _stored(call, params.session)
    if not params.hash:
        raise Fail("invalid_params", "hash required", path="$.hash")
    services, key, file = call.services, params.session, params.file_path or None
    profile = services.home.path

    def restore(session: Session) -> Rollback:
        if refusal := profile_folder_refusal(profile, session.cwd):
            raise CheckpointError(refusal)
        return session.rollback(params.hash, file=file, everything=params.all, rewind=file is None)

    def change() -> tuple[tuple[Rollback, int], ev.Event | None]:
        before = _newest(services, key)
        rolled = services.engine.use(key, restore)
        if not rolled.turn_undone:
            return (rolled, 0), None
        after = _newest(services, key)
        kept = set(after)
        removed = tuple(uid for uid in before if uid not in kept)
        return (rolled, len(removed)), ev.HistoryRewound(removed=removed, last_message=after[-1] if after else None)

    try:
        rolled, removed = services.live.exclusive(key, change) if file is None else (
            services.engine.use(key, restore), 0)
    except CheckpointsOff:
        return m.RollbackRestored(success=False, error="Checkpoints are not enabled for this conversation.")
    except CheckpointError as error:
        return m.RollbackRestored(success=False, error=str(error))
    except (Busy, BusyElsewhere, SessionBusy):
        raise Fail("busy", "session busy: a whole-folder restore waits for the turn to end; /rollback <N> <file> "
                   "puts one file back now") from None
    done = rolled.restored
    return m.RollbackRestored(
        success=True, restored_to=done.restored_to, reason=done.reason, file=done.file or "",
        restored_files=done.restored_files or (), skipped_user_edits=done.skipped_user_edits,
        skipped_oversize=done.skipped_oversize, failed_deletes=done.failed_deletes, history_removed=removed)


def _newest(services: Services, key: SessionId) -> list[MessageId]:
    """The ids of the newest page of shown messages, oldest first (a turn taken back is the end of it)."""
    rows, _more = services.catalog.messages(key, before=None, limit=_PAGE)
    return [message_ref(row.uid) for row in rows]


def follow(call: Call[Services], params: m.FollowProcess) -> OutputChunk:
    chunk = call.services.engine.follow_process(params.session, params.process, params.after)
    if chunk is None:
        raise Fail("not_found", f"no process {params.process} running here in {params.session}", path="$.process")
    return chunk
