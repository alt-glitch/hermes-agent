"""Which calls of one reply may run together: the round's segments, in the order the model wrote the calls.

A call's `Access` is decided from its tool and arguments (a `tool_call` by the tool it names): `Exclusive` runs
alone (so does a call whose own declared budget outlasts a parallel segment's deadline, `registry.deadline`);
`Shared` runs beside the calls around it unless one of its path claims conflicts with a claim already in the run
(any overlap involving a writer). The plan keeps emission order exactly: a later call never starts before
an earlier exclusive one has ended, so results, side effects and their order are those of running every call one
after another (`main` agent/tool_dispatch_helpers.py `_plan_tool_batch_segments`, 271a9d8ec6: a single barrier call
used to force the whole reply onto the sequential path; cb1e059a98: a search must not see a patch half applied)."""

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import PurePath

from hermes.tools.connectors import bridge
from hermes.tools.registry import deadline, tool_search
from hermes.tools.registry.surface import ToolSurface
from hermes.tools.registry.types import ToolContext, ToolSpec, resolve_ref


@dataclass(frozen=True, slots=True)
class Claim:
    """A path a call reads or writes (canonical: resolved, case-folded where the file system folds case)."""

    path: str
    write: bool

    def conflicts(self, other: Claim) -> bool:
        """Either writes, and one path is the other or holds it."""
        if not (self.write or other.write):
            return False
        mine, theirs = PurePath(self.path).parts, PurePath(other.path).parts
        if not mine or not theirs:
            return False
        common = min(len(mine), len(theirs))
        return mine[:common] == theirs[:common]


@dataclass(frozen=True, slots=True)
class Shared:
    """May run beside other shared calls whose claims do not conflict with its own."""

    claims: tuple[Claim, ...] = ()


@dataclass(frozen=True, slots=True)
class Exclusive:
    """Runs alone: an interactive tool, a command, anything whose effects are not known in advance."""


type Access = Shared | Exclusive

EXCLUSIVE = Exclusive()


@dataclass(frozen=True, slots=True)
class Segment:
    """Consecutive calls of the reply (their indexes) that run together (`parallel`) or one after another."""

    parallel: bool
    calls: tuple[int, ...]


def access(name: str, arguments: str, surface: ToolSurface, ctx: ToolContext) -> Access:
    """The access of the call to *name* with *arguments* (its JSON text). A `tool_call` is judged as the tool it
    names; a pure connector batch is shared (network-bound, its own idempotency keys); anything unparseable runs
    alone and fails at dispatch as before."""
    try:
        args = json.loads(arguments or "{}")
    except json.JSONDecodeError:
        return EXCLUSIVE
    if not isinstance(args, dict):
        return EXCLUSIVE
    if name == tool_search.CALL:
        resolved = tool_search.resolve_call(args, surface)
        if isinstance(resolved, str):
            return EXCLUSIVE
        if isinstance(resolved, list):
            return Shared() if all(call.name.startswith(bridge.PREFIX) for call in resolved) else EXCLUSIVE
        name, args = resolved
    return _of(surface.lookup(name), args, ctx)


def _of(spec: ToolSpec | None, args: Mapping[str, object], ctx: ToolContext) -> Access:
    if spec is None:
        return EXCLUSIVE
    if spec.own_deadline is not None and (limit := deadline.limit(ctx.config, ctx.environ)) is not None \
            and spec.own_deadline > limit:
        return EXCLUSIVE   # the segment's deadline would cut its own budget short (`main` f30020ed5e)
    if spec.claims is not None:
        claims = resolve_ref(spec.claims)(args, ctx)
        return Shared(claims) if claims else EXCLUSIVE
    return Shared() if spec.parallel_safe else EXCLUSIVE


def plan(accesses: Sequence[Access]) -> tuple[Segment, ...]:
    """The segments for calls with these accesses, in order. A shared call joins the open run unless one of its claims
    conflicts with a claim already there, which closes the run first. A run of one call is sequential, and
    consecutive sequential calls form one segment."""
    segments: list[Segment] = []
    run: list[int] = []
    held: list[Claim] = []

    def sequential(calls: Sequence[int]) -> None:
        if segments and not segments[-1].parallel:
            segments[-1] = Segment(False, (*segments[-1].calls, *calls))
        elif calls:
            segments.append(Segment(False, tuple(calls)))

    def close() -> None:
        if len(run) >= 2:
            segments.append(Segment(True, tuple(run)))
        else:
            sequential(run)
        run.clear()
        held.clear()

    for index, this in enumerate(accesses):
        if isinstance(this, Exclusive):
            close()
            sequential((index,))
            continue
        if any(claim.conflicts(other) for claim in this.claims for other in held):
            close()
        held.extend(this.claims)
        run.append(index)
    close()
    return tuple(segments)
