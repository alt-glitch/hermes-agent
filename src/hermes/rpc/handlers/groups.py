"""Bot groups belong to the connected profile's running gateway."""

from collections.abc import Generator
from contextlib import contextmanager
from typing import TYPE_CHECKING, Protocol

from hermes.rpc import methods as m
from hermes.rpc.server import Call, Fail, Handlers
from hermes.store.rooms import Group, GroupMember, Refused, RoomBook

if TYPE_CHECKING:
    from hermes.rpc.assembly import Services


class GroupHost(Protocol):
    def book(self, *, create: bool = False) -> RoomBook | None: ...
    def check_members(self, members: tuple[GroupMember, ...]) -> None: ...


def register(handlers: Handlers[Services]) -> None:
    handlers.add(m.GROUPS_LIST)(groups)
    handlers.add(m.GROUPS_CREATE)(create)
    handlers.add(m.GROUPS_RENAME)(rename)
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


def history(call: Call[Services], params: m.ReadGroup) -> m.GroupLog:
    if params.after < 0 or params.epoch < 0:
        raise Fail("invalid_params", "The group cursor cannot be negative.")
    with _access(call) as (_, book):
        group, events = book.history(params.room_id, params.after, params.epoch)
        return m.GroupLog(group=group, events=events)
