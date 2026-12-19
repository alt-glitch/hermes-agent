"""A group's turn for a member another computer's gateway serves (main's tui_gateway/hosted_room_peer_transport.py over
hosted_room_peer_http.py `PeerRunsHTTPClient`, driven by hosted_room_driver.py).

The home sends one dispatch per attempt to the endpoint the member's route names, with the route's grant, under the
idempotency key `room:<task>:<generation>`, keeps the run's receipt, and reads the run until it ends. What can be
proven failed before the member's gateway saw anything ends the turn with a reason (files on this route, no route
yet). What cannot be proven (an admission whose answer was lost twice, a run the member's gateway no longer knows,
a grant it no longer accepts) holds the turn. Retry reopens the same attempt once the member's gateway answers (main's
`_retry_deferred`): the driver finds the run it already started, or admits it under the same key, so it never runs
twice. Discard first closes the attempt's key on the member's gateway so it can never start there.
"""

import asyncio
import hashlib
import json
import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING

from hermes.core.json import JsonObject
from hermes.core.units import seconds
from hermes.gateway.bots import grants
from hermes.gateway.bots.grants import GrantError
from hermes.gateway.bots.peer_client import PeerClient, PeerError
from hermes.rpc.group_types import GroupApproval, GroupDecision, MemberAnswering, PeerRefused
from hermes.rpc.types import PromptId
from hermes.store.room_links import RemoteRun, RoomLinkRow
from hermes.store.rooms import Discussion, GroupMember, RoomBook, RoomId, Routing

if TYPE_CHECKING:
    from hermes.gateway.bots.rooms import MemberRun

log = logging.getLogger("hermes.gateway.groups")

TERMINAL = frozenset({"completed", "failed", "interrupted", "cancelled"})
ACTIVE = frozenset({"queued", "running", "waiting_for_approval", "stopping"})
GRANT_CODES = frozenset({"invalid_room_grant", "room_reauthorization_required", "room_execution_policy_changed",
                         "room_capability_catalog_changed"})
CLOSED_KEY = "idempotency_key_conflict"
"""The member's gateway refuses an attempt's key: a Discard closed it there (its answer was lost) or it ran other
input."""
NO_FILES = "This agent is on another computer: files cannot reach it in a group yet."
NOT_JOINED = "This agent on another computer has not joined the group yet."
NOT_COMPLETED = "The agent did not complete its turn."
RESTARTED = "The agent's computer restarted during its turn."
POLL_MIN, POLL_MAX = 0.1, 2.0
REVOKE_TIMEOUT = seconds(10)
"""An owed revoke is retried later: a member computer that is away is not waited on."""


@dataclass(slots=True)
class PeerRun:
    """A member attempt another computer's gateway runs now for this home. The driver task owning it updates
    *status* (the run as last read); the wire reads it for the group's activity and answers its approvals."""

    client: PeerClient
    grant: str
    receipt: RemoteRun
    started_at: float
    status: JsonObject = field(default_factory=dict)

    @property
    def task(self) -> str:
        return self.receipt.task_id

    @property
    def attempt(self) -> int:
        return self.receipt.execution_generation

    def answering(self) -> MemberAnswering | None:
        if self.status.get("status") not in ACTIVE:
            return None
        tool = self.status.get("tool")
        approvals = []
        controls = self.status.get("pending_controls")
        for control in controls if isinstance(controls, list) else ():
            if isinstance(control, dict) and control.get("kind") == "approval":
                offered = control.get("choices")
                listed = offered if isinstance(offered, list) else []
                choices: tuple[GroupDecision, ...] = tuple(c for c in ("once", "deny") if c in listed)
                approvals.append(GroupApproval(prompt=PromptId(str(control.get("prompt_id", ""))),
                                               title=str(control.get("description") or "Approval needed"),
                                               detail=str(control.get("command") or ""), choices=choices))
        return MemberAnswering(started_at=self.started_at, tool=tool if isinstance(tool, str) and tool else None,
                               approvals=tuple(approvals))

    def approve(self, prompt: PromptId, decision: GroupDecision) -> bool:
        """Answer the exact approval this run shows now, as main's `approve_receipt` sends it."""
        answering = self.answering()
        if answering is None or prompt not in {a.prompt for a in answering.approvals}:
            return False
        generation = self.status.get("execution_generation")
        body: JsonObject = {"choice": decision, "request_id": prompt}
        if isinstance(generation, int):
            body["execution_generation"] = generation
        try:
            self.client.act(self.grant, self.receipt, "approval", body)
        except PeerError as error:
            log.info("Group approval for %s not taken: %s", self.task, error)
            return False
        return True


def session_id(room: str, profile: str) -> str:
    """The member's hidden room conversation as the home names it (main `prepare`'s logical session)."""
    return "roomlink_" + hashlib.sha256(f"{room}\0{profile}".encode()).hexdigest()[:32]


def _attempt(book: RoomBook, turn: Discussion | Routing, member: GroupMember, link: RoomLinkRow,
             catalog: grants.Catalog) -> RemoteRun:
    return RemoteRun(room_id=turn.group.room_id, home_install_id=book.authority, authority_gateway_id=book.authority,
                     authority_epoch=turn.group.epoch, member_id=member.member_id,
                     target_install_id=catalog.installation_id, target_profile=link.target_profile,
                     task_id=turn.request, execution_generation=turn.attempt)


def dispatch(book: RoomBook, turn: Discussion | Routing, member: GroupMember, link: RoomLinkRow,
             catalog: grants.Catalog, prompt: str) -> JsonObject:
    """main's `build_member_dispatch`: the seat, the attempt, the post it answers and the pinned digests."""
    return {"protocol_version": grants.PROTOCOL_VERSION, "room_id": turn.group.room_id,
            "home_install_id": book.authority, "authority_gateway_id": book.authority,
            "authority_epoch": turn.group.epoch, "member_id": member.member_id,
            "target_install_id": catalog.installation_id, "target_profile": link.target_profile,
            "task_id": turn.request, "execution_generation": turn.attempt, "source_event_seq": turn.post.seq,
            "cancellation_scope_id": link.cancellation_scope_id, "prompt": prompt,
            "prompt_digest": hashlib.sha256(prompt.encode("utf-8")).hexdigest(),
            "capability_digest": catalog.digest, "execution_policy_digest": catalog.policy.policy_digest,
            "trace_id": link.trace_id}


def _grant(book: RoomBook, client: PeerClient, link: RoomLinkRow) -> str:
    """The route's grant, renewed first when it can no longer start a turn soon (main `_refresh_grant`). A failed
    renewal tries the grant as it is, unless it is past its dispatch lifetime."""
    if not grants.needs_refresh(link.grant, time.time()):
        return link.grant
    try:
        fresh = str(client.refresh(link.grant).get("grant") or "")
    except PeerError:
        if grants.needs_refresh(link.grant, time.time(), leeway=0):
            raise
        return link.grant
    if not fresh:
        return link.grant
    book.renew_link(RoomId(link.room_id), link.member_id, link.grant, fresh)
    return fresh


type Outcome = tuple[str, str] | None
"""(answer, why it has none) for the room log, or None to hold the turn for Retry or Discard."""


class Stopped:
    """The user ended the discussion while the member's gateway ran its turn."""


STOPPED = Stopped()


class Closed:
    """The attempt's key is closed on the member's gateway, which confirmed nothing runs under it: an earlier Discard
    went through there though its answer was lost (main `_retry_peer`: the turn is cancelled)."""


CLOSED = Closed()


def _admitted(book: RoomBook, turn: Discussion | Routing, member: GroupMember, prompt: str,
              ) -> PeerRun | tuple[str, str] | Closed | None:
    """Admit this attempt on the member's gateway, or find the run an earlier process admitted for it."""
    if isinstance(turn, Discussion) and turn.context[0] == turn.post and turn.post.attachments:
        return "", NO_FILES   # main: attachments_unsupported_on_route, a proven failure before submit
    link = book.peer_link(turn.group.room_id, member.member_id)
    if link is None:
        return "", NOT_JOINED
    try:
        catalog = grants.Catalog.parse(json.loads(link.catalog_json))
    except (ValueError, GrantError):
        return "", NOT_JOINED
    client = PeerClient(link.target_url)
    attempt = _attempt(book, turn, member, link, catalog)
    receipt = book.remote_run(attempt)
    try:
        grant = _grant(book, client, link)
        if receipt is None:
            answer = client.admit(grant, dispatch(book, turn, member, link, catalog, prompt), prompt)
            run_id = str(answer.get("run_id") or "")
            if not run_id:
                raise PeerError("peer did not return a run id", ambiguous=True)
            receipt = book.save_remote_run(
                replace(attempt, run_id=run_id, session_id=session_id(turn.group.room_id, link.target_profile)))
        if link.status == "unavailable":   # main: the next dispatch checks availability again
            book.route_status(turn.group.room_id, member.member_id, "ready")
    except PeerError as error:
        if error.code == CLOSED_KEY and _closed(client, link, attempt):
            client.close()
            return CLOSED
        client.close()
        if error.code in GRANT_CODES:
            book.route_status(turn.group.room_id, member.member_id, "needs_reauthorization")
        elif error.retryable and not error.ambiguous:   # nothing reached its gateway: main's `unavailable`
            book.route_status(turn.group.room_id, member.member_id, "unavailable")
        log.info("Group turn %s held: the member's gateway did not admit it (%s)", turn.run_request, error)
        return None
    return PeerRun(client, grant, receipt, time.time())


def _closed(client: PeerClient, link: RoomLinkRow, attempt: RemoteRun) -> bool:
    try:
        return client.close_admission(link.grant, attempt).get("closed") is True
    except PeerError:
        return False


def check_retry(book: RoomBook, turn: Discussion | Routing, member: GroupMember) -> None:
    """Before a held attempt is reopened (main `_retry_deferred`, `refresh_receipt`): the member's gateway must answer
    for it. A kept receipt whose run that gateway no longer holds is forgotten, so the reopened attempt is admitted
    again under its own key; one it holds is watched again. A gateway that does not answer, or no longer accepts the
    grant, keeps the turn held (main's refusal reasons)."""
    link = book.peer_link(turn.group.room_id, member.member_id)
    if link is None:
        return   # never joined: the reopened attempt ends as not joined, nothing can run there
    try:
        catalog = grants.Catalog.parse(json.loads(link.catalog_json))
    except (ValueError, GrantError):
        return
    receipt = book.remote_run(_attempt(book, turn, member, link, catalog))
    with PeerClient(link.target_url) as client:
        try:
            grant = _grant(book, client, link)
            if receipt is None:
                client.probe(grant)
            else:
                try:
                    client.run(grant, receipt)
                except PeerError as error:
                    if error.status != 404 or error.code != "run_not_found":
                        raise
                    book.drop_remote_run(receipt)
        except PeerError as error:
            if error.code in GRANT_CODES:
                book.route_status(turn.group.room_id, member.member_id, "needs_reauthorization")
            if error.code == "invalid_room_grant" or error.code == "room_reauthorization_required":
                raise PeerRefused(error.code, "The agent's computer no longer accepts this group's access. "
                                              "Seat it again, then retry.") from error
            raise PeerRefused("peer_unreachable", "The agent's computer did not answer. Try again when it is back.") \
                from error


def _read(book: RoomBook, run: PeerRun) -> Outcome | Closed | str:
    """The run's outcome once it ended, else its status now (a transient failure reads as still running)."""
    try:
        status = run.client.run(run.grant, run.receipt)
    except PeerError as error:
        if error.retryable:
            return "unreachable"
        if error.status == 404 and error.code == "run_not_found":
            return _missing(run)
        if error.code in GRANT_CODES:   # the member's gateway took the seat back: it needs seating again
            book.route_status(run.receipt.room_id, run.receipt.member_id, "needs_reauthorization")
        log.info("Group turn %s held: its run cannot be read (%s)", run.task, error)
        return None   # it no longer accepts the grant
    run.status = status
    state = status.get("status")
    if state == "unknown":
        # The member's gateway restarted mid-turn: acknowledge that exact admission, then the turn is over.
        try:
            run.client.act(run.grant, run.receipt, "resolve-unknown",
                           {"admission_id": status.get("admission_id"),
                            "execution_generation": status.get("execution_generation")})
        except PeerError as error:
            log.info("Group turn %s: resolve-unknown refused (%s)", run.task, error)
        return "", RESTARTED
    if state == "completed":
        return str(status.get("output") or ""), ""
    if state in TERMINAL:
        return "", NOT_COMPLETED
    return str(state)


def _missing(run: PeerRun) -> Outcome | Closed:
    """The member's gateway holds no run under this receipt. Asked by the attempt's key (never replaying it): a key
    it still maps to that run means it restarted during the turn and lost it, which ends the turn (main's member
    reports such a run `unknown` and the home settles it interrupted); a key it closes now never ran (main
    `_close_missing_peer_run`); anything else holds the turn."""
    try:
        closed = run.client.close_admission(run.grant, run.receipt)
    except PeerError as error:
        log.info("Group turn %s held: its lost run cannot be looked up (%s)", run.task, error)
        return None
    if closed.get("closed") is True:
        return CLOSED
    if str(closed.get("run_id") or "") == run.receipt.run_id:
        return "", RESTARTED
    return None


async def answer(book: RoomBook, turn: Discussion | Routing, member: GroupMember, prompt: str,
                 runs: dict[RoomId, PeerRun | MemberRun], pending: Callable[[], Awaitable[bool]],
                 ) -> Outcome | Stopped | Closed:
    """Run the attempt on the member's gateway: its outcome, None to hold it, STOPPED when the user ended the
    discussion meanwhile (its run is stopped there too), or CLOSED when its key was closed there. Polls back off from
    0.1 s to 2 s, as main's client."""
    admitted = await asyncio.to_thread(_admitted, book, turn, member, prompt)
    if not isinstance(admitted, PeerRun):
        return admitted
    run, room, delay = admitted, turn.group.room_id, POLL_MIN
    runs[room] = run
    try:
        while True:
            outcome = await asyncio.to_thread(_read, book, run)
            if not isinstance(outcome, str):
                return outcome
            if not await pending():
                await asyncio.to_thread(_stop, run)
                return STOPPED
            await asyncio.sleep(delay)
            delay = min(POLL_MAX, delay * 2)
    finally:
        runs.pop(room, None)
        run.client.close()


def _stop(run: PeerRun) -> bool:
    try:
        run.client.act(run.grant, run.receipt, "stop", {})
    except PeerError:
        return False
    return True


def close_attempt(book: RoomBook, turn: Discussion | Routing, member: GroupMember) -> bool:
    """Before a held attempt is discarded: make sure it never starts on the member's gateway (main `close_admission`;
    adf8ecd5d4: Discard never starts a peer turn). A run that did start is stopped. False when the member's gateway
    cannot say, so the turn stays held."""
    link = book.peer_link(turn.group.room_id, member.member_id)
    if link is None:
        return True
    try:
        catalog = grants.Catalog.parse(json.loads(link.catalog_json))
    except (ValueError, GrantError):
        return True
    attempt = _attempt(book, turn, member, link, catalog)
    receipt = book.remote_run(attempt)
    with PeerClient(link.target_url) as client:
        try:
            if receipt is None:
                closed = client.close_admission(link.grant, attempt)
                if closed.get("closed") is True:
                    return True
                receipt = replace(attempt, run_id=str(closed.get("run_id") or ""))
            if receipt.run_id:
                client.act(link.grant, receipt, "stop", {})
        except PeerError as error:
            if error.status == 404 and error.code == "run_not_found":
                return True
            log.info("Group turn %s stays held: its member's gateway did not close it (%s)", turn.request, error)
            return False
    return True


def pay_revokes(book: RoomBook) -> None:
    """Give back the grants this home owes member gateways (groups that ended, replaced grants at a group's end):
    each due one is revoked at its gateway; one that gateway no longer accepts is already dead. A gateway that does
    not answer is asked again later (main's owed-revoke cycle, 8eb5ea845a)."""
    for owed in book.owed_revokes():
        try:
            with PeerClient(owed.target_url, timeout=REVOKE_TIMEOUT) as client:
                client.revoke(owed.grant)
            paid = True
        except PeerError as error:
            paid = error.code in ("invalid_room_grant", "room_reauthorization_required")
        except GrantError:
            paid = False
        book.revoke_settled(owed, paid=paid)
