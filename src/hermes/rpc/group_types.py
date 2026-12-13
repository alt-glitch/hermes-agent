"""The wire values of a group's live turn: who answers now, and a turn that waits on the user after a
restart (main's `groups.state` member activity and its Retry/Discard pending actions).

A turn is named by its task (stable in the room log) and its attempt (a Retry is a new attempt), so a
Retry or Discard of an older attempt is refused, never applied to the next one.
"""

from dataclasses import dataclass

from hermes.store.rooms import Discussion, RoomId, Routing


@dataclass(frozen=True, slots=True, kw_only=True)
class GroupActivity:
    task: str
    attempt: int
    discussion: str
    member: str | None
    """The answering member's profile; None while the automatic router chooses who answers."""
    round_index: int = 0
    held: bool = False
    """The gateway stopped during this turn and its outcome is unknown: Retry or Discard."""

    @classmethod
    def of(cls, turn: Discussion | Routing) -> GroupActivity:
        if isinstance(turn, Routing):
            member = turn.lead.profile if turn.lead else None
            return cls(task=turn.request, attempt=turn.attempt, discussion=turn.post.event_id, member=member,
                       held=turn.held)
        return cls(task=turn.request, attempt=turn.attempt, discussion=turn.post.event_id,
                   member=turn.member.profile, round_index=turn.round_index, held=turn.held)


@dataclass(frozen=True, slots=True, kw_only=True)
class GroupTurn:
    room_id: RoomId
    task: str
    attempt: int
