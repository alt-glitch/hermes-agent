"""Bot groups belong to the connected profile's running gateway."""

from collections.abc import Generator
from contextlib import contextmanager
from typing import TYPE_CHECKING, Protocol

from hermes.rpc import methods as m
from hermes.rpc.server import Call, Fail, Handlers
from hermes.store.rooms import Group, GroupMember, GroupVersion, Refused, RoomBook

if TYPE_CHECKING:
    from hermes.rpc.assembly import Services


class GroupHost(Protocol):
    def notify(self) -> None: ...
    def book(self, *, create: bool = False) -> RoomBook | None: ...
    def check_members(self, members: tuple[GroupMember, ...]) -> None: ...


def register(handlers: Handlers[Services]) -> None:
    handlers.add(m.GROUPS_SEND)(send)
    handlers.add(m.GROUPS_STOP)(stop)
    handlers.add(m.GROUPS_RESOLVE)(resolve_pause)
    handlers.add(m.GROUPS_LIST)(groups)
    handlers.add(m.GROUPS_CREATE)(create)
    handlers.add(m.GROUPS_RENAME)(rename)
    handlers.add(m.GROUPS_MEMBERS)(replace_members)
    handlers.add(m.GROUPS_SETTINGS)(configure)
    handlers.add(m.GROUPS_DISBAND)(disband)
    handlers.add(m.GROUPS_LOG)(history)


@contextmanager
def _access(call: Call[Services], *, create: bool = False) -> Generator[tuple[GroupHost, RoomBook]]:
    host = call.services.groups
    if host is None:
        raise Fail("unsupported", "Connect to a running gateway to use Group Chat.")
    try:
        book = host.book(create=create)
        if book is None:
            raise Fail("not_found", "This gateway has no groups.")
        yield host, book
    except Refused as exc:
        raise Fail("conflict", str(exc)) from exc


def groups(call: Call[Services], params: m.Empty) -> m.Groups:
    host = call.services.groups
    book = host.book() if host else None
    return m.Groups(groups=book.groups() if book else ())


def create(call: Call[Services], params: m.CreateGroup) -> Group:
    with _access(call, create=True) as (host, book):
        host.check_members(params.members)
        return book.create(params.room_id, params.name, params.members)


def rename(call: Call[Services], params: m.RenameGroup) -> Group:
    with _access(call) as (_, book):
        return book.rename(params.room_id, params.revision, params.name)


def replace_members(call: Call[Services], params: m.EditGroupMembers) -> Group:
    with _access(call) as (host, book):
        host.check_members(params.members)
        return book.replace_members(params.observed, params.request, params.members)


def configure(call: Call[Services], params: m.EditGroupSettings) -> Group:
    with _access(call) as (_, book):
        return book.configure(params.observed, params.request, params.settings)


def disband(call: Call[Services], params: GroupVersion) -> m.Ok:
    with _access(call) as (_, book):
        book.disband(params)
        return m.Ok()


def history(call: Call[Services], params: m.ReadGroup) -> m.GroupLog:
    if params.after < 0 or params.epoch < 0:
        raise Fail("invalid_params", "The group cursor cannot be negative.")
    with _access(call) as (_, book):
        group, events, pending = book.history(params.room_id, params.after, params.epoch)
        return m.GroupLog(group=group, events=events, pending=pending, pauses=book.pauses(group))


def resolve_pause(call: Call[Services], params: m.ResolveGroupPause) -> m.PostedGroup:
    with _access(call) as (host, book):
        seq, duplicate = book.resolve_pause(params.observed, params.discussion, params.action)
        host.notify()
        return m.PostedGroup(seq=seq, duplicate=duplicate)


def send(call: Call[Services], params: m.GroupPost) -> m.PostedGroup:
    with _access(call) as (host, book):
        seq, duplicate = book.post(params.room_id, params.epoch, params.revision, params.request, params.text)
        host.notify()
        return m.PostedGroup(seq=seq, duplicate=duplicate)


def stop(call: Call[Services], params: m.StopGroup) -> m.Ok:
    with _access(call) as (host, book):
        turn = book.next_turn(params.room_id)
        if turn is None or turn.post.event_id != params.discussion or turn.group.epoch != params.epoch:
            raise Fail("conflict", "The observed discussion has already ended.")
        if not book.finish(turn, cancelled=True):
            raise Fail("conflict", "The active agent changed. Refresh and try again.")
        host.notify()
        return m.Ok()
