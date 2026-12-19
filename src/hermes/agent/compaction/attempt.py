"""One compaction attempt, from rows to new rows: plan the window, summarize it (or fall back to
a deterministic summary), save the originals, assemble, and refuse any result that would grow."""

import enum
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from hermes.agent.compaction.assembly import assemble, commit
from hermes.agent.compaction.cut_plan import Window, pending_round, plan, spared_round
from hermes.agent.compaction.media import strip_history
from hermes.agent.compaction.policy import CompactionPolicy, rough_rows, texts
from hermes.agent.compaction.row_kinds import Entry, as_written, is_carrier, is_real_user, prior_content, rows_of
from hermes.agent.compaction.skills import view_names
from hermes.agent.compaction.stubs import Archive
from hermes.agent.compaction.summary import Source, auto_focus, fallback, finish, lost_skills, request
from hermes.core.ids import SessionId


class Outcome(enum.StrEnum):
    COMPACTED = "compacted"            # the model's summary replaced the window
    FALLBACK = "fallback"              # the summary failed; a deterministic one replaced the window
    NOTHING = "nothing"                # no window to summarize
    ABORTED = "aborted"                # the summary failed in a way that leaves the rows unchanged
    GREW = "grew"                      # the result would have been larger; refused


class SummaryFailed(Exception):
    """The summarizer gave no usable summary. *terminal*: abort, keep the rows unchanged;
    otherwise a deterministic summary is used. *cooldown*: seconds before automatic compaction
    may ask again."""

    def __init__(self, message: str, *, terminal: bool, cooldown: float) -> None:
        super().__init__(message)
        self.terminal, self.cooldown = terminal, cooldown


Summarize = Callable[[tuple[dict[str, Any], ...]], str]


@dataclass(frozen=True, slots=True)
class Place:
    """Where the session lives: archives go under `home`, the model reads them via `display_home`."""

    home: Path
    display_home: str
    session_id: SessionId
    today: str                         # YYYY-MM-DD in the user's zone


@dataclass(frozen=True, slots=True)
class Result:
    outcome: Outcome
    rows: tuple[Entry, ...] = ()               # the new rows, when COMPACTED or FALLBACK
    summarized: int = 0                        # rows the summary replaced
    carrier: int = -1                          # index of the row holding the summary
    kept_tail: int = 0                         # trailing original rows carried over verbatim (or stubbed)
    error: str = ""
    cooldown: float = 0.0                      # seconds to hold automatic compaction (a failed summary)

    @property
    def aborted(self) -> bool:
        """The summary failed and the rows are unchanged."""
        return self.outcome is Outcome.ABORTED


@dataclass(frozen=True, slots=True)
class _Scan:
    turns: tuple[Entry, ...]
    tail_start: int
    carriers: set[int]
    previous: str
    previous_skills: tuple[str, ...] = ()


def compact(rows: Sequence[Entry], policy: CompactionPolicy, place: Place, summarize: Summarize,
            *, focus: str | None = None, memory: str = "") -> Result:
    """Never raises for a failed summary: the outcome says what happened. *memory* is what the
    memory provider wants the summary to keep."""
    window = plan(rows, policy)
    if window is None:
        return Result(Outcome.NOTHING)
    view = [*window.rows[:window.start], *rows[window.start:window.end], *window.rows[window.end:]]
    scan = _scan(view, window)
    if not scan.turns:
        return Result(Outcome.NOTHING)
    sentinel = texts()["post"]["no_user_task"]
    has_user = any(map(is_real_user, rows)) or bool(scan.previous and sentinel not in scan.previous)
    # `main` names only the skills whose calls are among the summarized rows: a result whose call
    # rode an earlier summary's row (or stays behind it, stranded) left without its marker (REASONS.md).
    skills = tuple(lost_skills([*scan.turns, *_stranded(view, window, scan)], view_names(view)))
    # The summarizer reads what the user wrote: the recall fenced onto a message is not part of it.
    source = Source(tuple(map(as_written, scan.turns)), scan.previous, has_user,
                    focus or auto_focus([as_written(row) for row in view]), place.session_id, place.today, skills,
                    memory, scan.previous_skills)
    outcome, error, cooldown = Outcome.COMPACTED, "", 0.0
    try:
        summary = finish(summarize(request(source, policy)), source)
    except (SummaryFailed, ValueError) as failure:
        error = str(failure)
        terminal = isinstance(failure, SummaryFailed) and failure.terminal
        cooldown = failure.cooldown if isinstance(failure, SummaryFailed) else 60.0
        if terminal or policy.abort_on_failure:
            return Result(Outcome.ABORTED, error=error, cooldown=cooldown)
        outcome, summary = Outcome.FALLBACK, fallback(source, error)
    archive = Archive(place.home, place.display_home, place.session_id)
    committed = commit(rows, window, archive)
    built = assemble(committed, window, scan.tail_start, scan.carriers, summary, archive, rows)
    spared = pending_round(built.rows) if spared_round(rows, policy) else range(0)
    new = tuple(strip_history(built.rows, spared))
    if rough_rows(rows_of(new), policy.image_cost) > rough_rows(rows_of(rows), policy.image_cost):
        return Result(Outcome.GREW, error=error, cooldown=cooldown)
    return Result(outcome, new, window.end - window.start, built.carrier,
                  len(rows) - max(window.end, scan.tail_start), error, cooldown)


def _stranded(view: Sequence[Entry], window: Window, scan: _Scan) -> list[Entry]:
    """Kept tool results whose call leaves with the summary: assembly drops them too."""
    kept = [row for row in (prior_content(r) for r in view[:window.start]) if row is not None]
    tail = [view[i] for i in range(scan.tail_start, len(view)) if i not in scan.carriers]
    declared = {str(c.get("id")) for row in (*kept, *tail) for c in row.calls}
    return [row for row in tail if row.role == "tool" and row.call_id not in declared]


def _scan(view: Sequence[Entry], window: Window) -> _Scan:
    """Earlier summaries anywhere in the rows: their text seeds the update, and their rows leave
    the window (a merged one gives back the row it was merged into)."""
    carriers = {i for i, row in enumerate(view) if is_carrier(row)}
    if not carriers:
        return _Scan(tuple(view[window.start:window.end]), window.end, carriers, "")
    newest = max(carriers)
    summaries = [summary for i in sorted(carriers) if (summary := view[i].summary) is not None]
    previous = "\n\n".join(s.body for s in summaries if s.body)
    skills = tuple(dict.fromkeys(name for s in summaries for name in s.skills))
    taken = [prior_content(view[i]) if i in carriers else view[i] for i in range(window.start, newest)]
    taken.append(prior_content(view[newest]))
    turns = tuple(row for row in taken if row is not None) + tuple(view[newest + 1:window.end])
    return _Scan(turns, newest + 1 if newest >= window.end else window.end, carriers, previous, skills)
