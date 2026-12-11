"""The questions a tool puts to the user mid-turn, as the terminal shows and answers them.

A question opens with the agent's `QuestionOpened` and waits in `Modals` until the user answers
it, the turn cancels it (`QuestionClosed`), or its deadline passes. Each open question has a
frozen state (`ApprovalState`, `ClarifyState`, `SecretState`); `press` maps one key to the next
state or to a `Finished` answer; `panel`, `hint` and `composer` render a state as prompt_toolkit
fragments in the boxes, wording, choice order and skin colors of `main`'s approval, clarify and
skill-setup prompts. Lines `Modals` returns are the one-line summaries `main` leaves in the
scrollback when a prompt closes; the caller prints them.

The agent's question and reply types (`hermes.tools.ask`) are read structurally (the Protocols
below), and replies are built through `agent_reply`, which imports that module only when the
first answer is given: the chat's first frame never pays for the tools package.
"""

from __future__ import annotations

import importlib
import json
import re
import textwrap
import time
from collections import deque
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

if TYPE_CHECKING:
    from prompt_toolkit.formatted_text import StyleAndTextTuples as Fragments

    from hermes.cli.repl.skins import Skin
    from hermes.core.i18n import Strings

Answer = str | tuple[str, ...] | None
RESERVED_BELOW = 6  # rows under a panel: hint, rules, composer, status bar
_NUMBER_KEYS = "1234567890"
CURSOR = "\u276f"  # the highlighted row's mark, and the default prompt glyph


# -- the agent's questions, read by shape ----------------------------------------------------------


@runtime_checkable
class ApprovalShape(Protocol):
    title: str                         # why it needs permission
    detail: str                        # what will run
    choices: tuple[str, ...]


class ClarifyQuestionShape(Protocol):
    id: str
    question: str
    choices: tuple[str, ...]
    multi_select: bool


@runtime_checkable
class ClarifyShape(Protocol):
    questions: tuple[ClarifyQuestionShape, ...]


@runtime_checkable
class SecretShape(Protocol):
    name: str
    description: str


class OpenQuestionShape(Protocol):
    """`hermes.agent.OpenQuestion`: the first `answer` settles it."""

    @property
    def id(self) -> str: ...

    @property
    def question(self) -> object: ...

    def answer(self, reply: Any) -> bool: ...


# -- how a question ends ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Decided:
    decision: str                      # "once" | "session" | "always" | "deny"


@dataclass(frozen=True, slots=True)
class Answered:
    answers: Mapping[str, Answer]      # by question id; None was skipped, a missing id unanswered
    expired: bool = False              # the deadline passed with these answers locked


@dataclass(frozen=True, slots=True)
class Revealed:
    value: str | None                  # None declines


@dataclass(frozen=True, slots=True)
class Unanswered:
    outcome: str                       # an `Outcome` value: "timed_out" | "cancelled" | "undelivered"
    notice: str


Finished = Decided | Answered | Revealed | Unanswered


def agent_reply(finished: Finished) -> object:
    """The agent's `Reply` for *finished*. `hermes.tools.ask` is imported here, at the first answer,
    so the module costs nothing at start-up."""
    ask: Any = importlib.import_module("hermes.tools.ask")
    match finished:
        case Decided(decision):
            return ask.ApprovalReply(decision)
        case Answered(answers):
            return ask.ClarifyReply(dict(answers))
        case Revealed(value):
            return ask.SecretReply(value)
        case Unanswered(outcome, notice):
            return ask.NoReply(ask.Outcome(outcome), notice)


# -- the states ------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ApprovalState:
    command: str
    description: str
    choices: tuple[str, ...]           # decisions in the agent's order, "view" last for a long command
    selected: int = 0
    full: bool = False                 # the whole command is shown


@dataclass(frozen=True, slots=True)
class Item:
    id: str
    question: str
    choices: tuple[str, ...]
    multi: bool


@dataclass(frozen=True, slots=True)
class Memo:
    """How an answer was given, so returning to its question restores the cursor and checkboxes."""

    kind: str                          # "choice" | "other" | "multi" | "skipped"
    picked: tuple[str, ...] = ()
    other: str = ""


@dataclass(frozen=True, slots=True)
class ClarifyState:
    items: tuple[Item, ...]
    active: int = 0
    selected: int = 0                  # len(choices) is the "Other" row
    checked: frozenset[int] = frozenset()
    typing: bool = False               # the answer is typed (an open question, or "Other")
    text: str = ""
    base: tuple[str, ...] | None = None    # checked choices the typed "Other" joins
    answers: Mapping[str, Answer] = field(default_factory=dict)
    memos: Mapping[str, Memo] = field(default_factory=dict)
    locks: int = 0                     # answers locked so far, re-locks included


@dataclass(frozen=True, slots=True)
class SecretState:
    name: str
    lines: tuple[str, ...]             # what the panel says the value is for
    text: str = ""


State = ApprovalState | ClarifyState | SecretState


def state_for(question: object, strings: Strings) -> State | None:
    """The opening state of *question*; None for a kind this terminal cannot show."""
    if isinstance(question, ClarifyShape):
        items = tuple(Item(q.id, q.question, tuple(q.choices), bool(q.multi_select and q.choices))
                      for q in question.questions)
        return _activate(ClarifyState(items), 0) if items else None
    if isinstance(question, ApprovalShape):
        choices = tuple(question.choices) + (("view",) if len(question.detail) > 70 else ())
        return ApprovalState(question.detail, question.title, choices)
    if isinstance(question, SecretShape):
        lines = tuple(question.description.splitlines()) or (
            strings("cli.tui.secret_prompt", var_name=question.name or strings("cli.tui.secret_fallback_name")),)
        return SecretState(question.name, lines)
    return None


# -- keys ------------------------------------------------------------------------------------------

KEYS = ("up", "down", "tab", "s-tab", "enter", "backspace", "escape", "c-u", "c-d", "<any>", "<bracketed-paste>")
"""The keys a caller routes to `press` while a question is open (prompt_toolkit names)."""

_ALIASES = {"c-m": "enter", "c-j": "enter", "c-i": "tab", "c-h": "backspace", "<bracketed-paste>": "paste"}


def _key(key: object, data: str) -> tuple[str, str]:
    """(name, text): a named key, or "char" / "paste" with the text it brings."""
    name = str(getattr(key, "value", key))
    name = _ALIASES.get(name, name)
    if name == "paste":
        return name, " ".join(data.splitlines())
    if len(name) == 1 and name.isprintable():
        return "char", name
    return name, ""


def press(state: State, key: object, data: str = "") -> State | Finished:
    """The state after *key* (a prompt_toolkit key or its name; *data* the text it typed), or the
    answer it gave. Keys a state has no use for leave it as it is."""
    name, text = _key(key, data)
    if isinstance(state, ApprovalState):
        return _press_approval(state, name, text)
    if isinstance(state, ClarifyState):
        return _press_clarify(state, name, text)
    return _press_secret(state, name, text)


def _press_approval(state: ApprovalState, name: str, text: str) -> State | Finished:
    last = len(state.choices) - 1
    if name == "up":
        return replace(state, selected=max(0, state.selected - 1))
    if name == "down":
        return replace(state, selected=min(last, state.selected + 1))
    if name == "char" and text in _NUMBER_KEYS and _NUMBER_KEYS.index(text) <= last:
        return _choose(replace(state, selected=_NUMBER_KEYS.index(text)))
    if name == "enter":
        return _choose(state)
    return state


def _choose(state: ApprovalState) -> State | Finished:
    chosen = state.choices[state.selected]
    if chosen != "view":
        return Decided(chosen)
    choices = tuple(c for c in state.choices if c != "view")
    return replace(state, choices=choices, full=True, selected=min(state.selected, len(choices) - 1))


def _edited(text: str, name: str, typed: str) -> str | None:
    """*text* after an editing key (typing, paste, Backspace, Ctrl+U); None for any other key."""
    edits = {"char": text + typed, "paste": text + typed, "backspace": text[:-1], "c-u": ""}
    return edits.get(name)


def _press_secret(state: SecretState, name: str, text: str) -> State | Finished:
    if (edited := _edited(state.text, name, text)) is not None:
        return replace(state, text=edited)
    if name == "enter":
        return Revealed(state.text or None)
    if name == "escape":
        return Revealed(None)
    return state


def _press_clarify(state: ClarifyState, name: str, text: str) -> State | Finished:
    if state.typing:
        return _press_typing(state, name, text)
    item = state.items[state.active]
    other = len(item.choices)
    if name == "up":
        return replace(state, selected=max(0, state.selected - 1))
    if name == "down":
        return replace(state, selected=min(other, state.selected + 1))
    if name in ("tab", "s-tab"):
        return _activate(state, (state.active + (1 if name == "tab" else -1)) % len(state.items))
    if name == "char" and text == " " and item.multi:
        return replace(state, checked=state.checked ^ {state.selected})
    if name == "char" and text in _NUMBER_KEYS:
        index = _NUMBER_KEYS.index(text)
        if index > other:
            return state
        if item.multi:
            return replace(state, checked=state.checked ^ {index})
        if index == other:
            return replace(state, typing=True, text="")
        return _lock(state, item.choices[index], Memo("choice"))
    if name == "enter":
        return _enter_choice(state, item)
    return state


def _enter_choice(state: ClarifyState, item: Item) -> State | Finished:
    """Enter on the choice list: lock the highlighted choice or the checked ones; "Other" opens
    the typed answer, holding an earlier typed one for editing."""
    memo = state.memos.get(item.id) or Memo("")
    other = len(item.choices)
    if item.multi:
        picked = tuple(item.choices[i] for i in sorted(state.checked) if i < other)
        if other in state.checked:
            return replace(state, typing=True, text=memo.other, base=picked)
        return _lock(state, picked, Memo("multi", picked))
    if state.selected < other:
        return _lock(state, item.choices[state.selected], Memo("choice"))
    return replace(state, typing=True, text=memo.other if memo.kind == "other" else "")


def _press_typing(state: ClarifyState, name: str, text: str) -> State | Finished:
    if (edited := _edited(state.text, name, text)) is not None:
        return replace(state, text=edited)
    if name != "enter":
        return state
    typed, base = state.text.strip(), state.base
    if base is not None:
        return _lock(state, (*base, typed) if typed else base, Memo("multi", base, typed))
    if not typed:
        return _lock(state, None, Memo("skipped"))
    return _lock(state, typed, Memo("other", other=typed))


def _lock(state: ClarifyState, answer: Answer, memo: Memo) -> State | Finished:
    """Lock *answer* for the active question (over an earlier one) and move to the next one not
    answered; with none left, the batch is answered."""
    qid = state.items[state.active].id
    answers, memos = {**state.answers, qid: answer}, {**state.memos, qid: memo}
    state = replace(state, answers=answers, memos=memos, locks=state.locks + 1)
    total = len(state.items)
    for step in range(1, total + 1):
        candidate = (state.active + step) % total
        if state.items[candidate].id not in answers:
            return _activate(state, candidate)
    return Answered(answers)


def _activate(state: ClarifyState, index: int) -> ClarifyState:
    """Point the panel at question *index*, restoring how it was answered before."""
    item = state.items[index]
    state = replace(state, active=index, selected=0, checked=frozenset(), typing=not item.choices, text="",
                    base=None)
    memo = state.memos.get(item.id)
    if memo is None:
        return state
    answer = state.answers.get(item.id)
    if memo.kind == "choice" and isinstance(answer, str) and answer in item.choices:
        return replace(state, selected=item.choices.index(answer))
    if memo.kind == "other":
        return replace(state, selected=len(item.choices))
    if memo.kind == "multi":
        checked = {item.choices.index(c) for c in memo.picked if c in item.choices}
        return replace(state, checked=frozenset(checked | ({len(item.choices)} if memo.other else set())))
    return state


# -- rendering -------------------------------------------------------------------------------------


def _cells(text: str) -> int:
    from prompt_toolkit.utils import get_cwidth

    return get_cwidth(text)


def wrap(text: str, width: int, indent: str = "", *, keep_ws: bool = False) -> list[str]:
    """*text* in rows of at most *width* terminal cells; each source line on its own when
    *keep_ws* (a command keeps its spacing), else whitespace collapses as in prose."""
    width = max(8, width)
    rows: list[str] = []
    for part in text.expandtabs(4).splitlines() if keep_ws else [text]:
        if any(_cells(ch) > 1 if ch.isspace() else _cells(ch) != 1 for ch in part):
            rows.extend(_wrap_cells(part if keep_ws else " ".join(part.split()), width, indent, keep_ws) or [""])
        elif keep_ws:
            rows.extend(textwrap.wrap(part, width, subsequent_indent=indent, replace_whitespace=False,
                                      drop_whitespace=False) or [""])
        else:
            rows.extend(textwrap.wrap(part, width, subsequent_indent=indent, break_long_words=False,
                                      break_on_hyphens=False) or [""])
    return rows or [""]


def _wrap_cells(part: str, width: int, indent: str, keep_ws: bool) -> list[str]:
    """Greedy wrap by cells for text with wide characters (CJK has no spaces to break at)."""
    rows: list[str] = []
    row, used = "", 0
    for token in re.findall(r"\s+|\S+", part):
        size = _cells(token)
        if used + size > width and row.strip():
            rows.append(row if keep_ws else row.rstrip())
            row, used = indent, _cells(indent)
            if not keep_ws:
                token = token.lstrip()
                size = _cells(token)
        for ch in token if used + size > width else (token,):
            if used + _cells(ch) > width and row.strip():
                rows.append(row)
                row, used = indent, _cells(indent)
            row, used = row + ch, used + _cells(ch)
    if row.strip():
        rows.append(row if keep_ws else row.rstrip())
    return rows


def box_width(title: str, lines: list[str], columns: int, *, low: int = 46, high: int = 76) -> int:
    """A panel's width inside its side borders: wide enough for the title and content, within the
    terminal."""
    longest = max([len(title), low - 4, *(len(line) for line in lines)])
    return min(max(longest + 4, low - 2), high - 2, max(24, columns - 6)) + 2


@dataclass(slots=True)
class Box:
    """A bordered panel as fragments, one row at a time."""

    border: str
    width: int
    out: Fragments = field(default_factory=list)

    def top(self, title: str = "", style: str = "") -> Box:
        if title:
            self.out += [(self.border, "╭─ "), (style, title),
                         (self.border, " " + "─" * max(0, self.width - _cells(title) - 3) + "╮\n")]
        else:
            self.out.append((self.border, "╭" + "─" * self.width + "╮\n"))
        return self

    def row(self, style: str, text: str) -> None:
        pad = " " * max(0, self.width - 2 - _cells(text))
        self.out += [(self.border, "│ "), (style, text + pad), (self.border, " │\n")]

    def blank(self) -> None:
        self.out.append((self.border, "│" + " " * self.width + "│\n"))

    def close(self) -> Fragments:
        self.out.append((self.border, "╰" + "─" * self.width + "╯\n"))
        return self.out


def _number(index: int) -> str:
    """The quick-select key of row *index*: 1-9, then 0, then none."""
    return str(index + 1) if index < 9 else ("0" if index == 9 else " ")


def _approval_label(choice: str, strings: Strings, kind: str = "cli.tui.approval_") -> str:
    """A decision's label on the panel, or (*kind* "cli.approval.outcome_") in the summary line;
    an id without one shows as itself."""
    key = kind + choice
    return text if (text := strings.get(key)) is not None else choice


def panel(state: State, strings: Strings, *, columns: int, rows: int, agent_name: str = "Hermes Agent") -> Fragments:
    """The bordered panel for *state* in a terminal of *columns* x *rows*."""
    if isinstance(state, ApprovalState):
        return _approval_panel(state, strings, columns, rows)
    if isinstance(state, ClarifyState):
        return _clarify_panel(state, strings, columns, rows, agent_name)
    return _secret_panel(state, strings, columns)


def _approval_panel(state: ApprovalState, strings: Strings, columns: int, rows: int) -> Fragments:
    """Title, command, choices, then the description: the description goes last and is cut first,
    so a short terminal never loses the command or the choices."""
    title = strings("cli.tui.approval_title")
    labels = [_approval_label(c, strings) for c in state.choices]
    preview = wrap(state.description, 60, keep_ws=True) + wrap(state.command, 60, keep_ws=True)
    for i, label in enumerate(labels):
        preview += wrap(f"{CURSOR + ' ' if i == state.selected else '  '}{label}", 60, "  ", keep_ws=True)
    box = Box("class:approval-border", box_width(title, preview, columns))
    inner = max(8, box.width - 2)
    command = wrap(state.command, inner, keep_ws=True)
    if not state.full and "view" in state.choices and len(command) > 4:
        command = command[:3] + wrap(strings("cli.tui.approval_choose_full", label=strings("cli.tui.approval_view")),
                                      inner, keep_ws=True)
    choice_rows = [(i, row) for i, label in enumerate(labels)
                   for row in wrap(f"{CURSOR if i == state.selected else ' '} {_number(i)}. {label}", inner, "    ",
                                    keep_ws=True)]
    room = max(0, rows - RESERVED_BELOW)
    compact = 5 + len(command) + len(choice_rows) > room
    chrome = 3 if compact else 5
    most = max(1, room - chrome - len(choice_rows))
    if len(command) > most:
        command = command[:max(1, most - 1)] + wrap(strings("cli.tui.approval_command_truncated"), inner,
                                                     keep_ws=True)
    left = max(0, min(room - chrome - len(command) - len(choice_rows) - (0 if compact else 1), 10))
    description = wrap(state.description, inner, keep_ws=True) if state.description and left >= 1 else []
    if len(description) > left:
        description = [*description[:max(1, left - 1)], strings("cli.tui.approval_description_truncated")]
    box.top().row("class:approval-title", title)
    if not compact:
        box.blank()
    for row in command:
        box.row("class:approval-cmd", row)
    if not compact:
        box.blank()
    for i, row in choice_rows:
        box.row("class:approval-selected" if i == state.selected else "class:approval-choice", row)
    if description and not compact:
        box.blank()
    for row in description:
        box.row("class:approval-desc", row)
    return box.close()


def _shown(answer: Answer) -> str:
    """A locked answer as `main` shows it: a multi-select answer as its JSON array."""
    if answer is None:
        return "—"
    return answer if isinstance(answer, str) else json.dumps(list(answer), ensure_ascii=False)


def _clarify_rows(state: ClarifyState, strings: Strings, width: int) -> tuple[list[tuple[str, str]], int, int]:
    """Every question's status row (✓ answered, ▸ active, · waiting), the locked answers, and the
    active question's choices; with the span of the highlighted row (start) and the active block's
    end, so a short terminal can show the part that matters."""
    out: list[tuple[str, str]] = []
    start: int | None = None
    end = 0
    for index, item in enumerate(state.items):
        answered, active = item.id in state.answers, index == state.active
        marker = "✓" if answered else ("▸" if active else "·")
        style = "class:clarify-selected" if active else "class:clarify-choice"
        out += [(style, row) for row in wrap(f"{marker} {item.question}", width, "  ")]
        if answered:
            answer = f"    {_shown(state.answers[item.id])}"
            out += [("class:clarify-answer", row) for row in wrap(answer, width, "    ")]
        if not active:
            continue
        for i, choice in enumerate(item.choices):
            on = i == state.selected and not state.typing
            box = ("[x] " if i in state.checked else "[ ] ") if item.multi else ""
            start = len(out) if on else start
            out += [("class:clarify-selected" if on else "class:clarify-choice", row)
                    for row in wrap(f"  {CURSOR if on else ' '} {box}{_number(i)}. {choice}", width, "      ")]
        if item.choices:
            style, label = _other_row(state, item, strings)
            start = len(out) if state.typing or state.selected == len(item.choices) else start
            out += [(style, row) for row in wrap(label, width, "      ")]
        elif state.typing:
            out += [("class:clarify-active-other", row)
                    for row in wrap("  " + strings("cli.tui.clarify_guidance"), width)]
        end = len(out)
    return out, end - 1 if start is None else start, end


def _other_row(state: ClarifyState, item: Item, strings: Strings) -> tuple[str, str]:
    """The "Other" row: where the typed answer goes, showing an earlier one."""
    other = len(item.choices)
    mid = f"{'[x]' if other in state.checked else '[ ]'} {_number(other)}" if item.multi else _number(other)
    typed = (state.memos.get(item.id) or Memo("")).other
    if typed:
        label = strings("cli.tui.clarify_other_answer", text=typed)
    else:
        label = strings("cli.tui.clarify_other_type_below" if state.typing else "cli.tui.clarify_other_type_answer")
    if state.typing:
        return "class:clarify-active-other", f"  {CURSOR} {mid}. {label}"
    if state.selected == other:
        return "class:clarify-selected", f"  {CURSOR} {mid}. {label}"
    return "class:clarify-choice", f"    {mid}. {label}"


def _clarify_panel(state: ClarifyState, strings: Strings, columns: int, rows: int, agent_name: str) -> Fragments:
    title = strings("cli.tui.clarify_title", agent_name=agent_name)
    count = len(state.items)
    header = strings(f"cli.tui.clarify_question_count_{'one' if count == 1 else 'other'}", count=count)
    preview, _, _ = _clarify_rows(state, strings, 60)
    box = Box("class:clarify-border", box_width(title, [header, *(text for _, text in preview)], columns))
    body, start, end = _clarify_rows(state, strings, max(8, box.width - 2))
    budget = max(1, rows - RESERVED_BELOW - 3)
    if len(body) > budget:
        first = max(0, min(min(start, end - budget), len(body) - budget))
        body = body[first:first + budget]
    box.top(title, "class:clarify-title").row("class:clarify-question", header)
    for style, text in body:
        box.row(style, text)
    return box.close()


def _secret_panel(state: SecretState, strings: Strings, columns: int) -> Fragments:
    title = strings("cli.tui.secret_title")
    lines = [*state.lines, strings("cli.tui.secret_body")]
    box = Box("class:sudo-border", box_width(title, lines, columns))
    rows = [row for line in lines[:-1] for row in wrap(line, box.width - 2)]
    box.top(title, "class:sudo-title").blank()
    for row in rows:
        box.row("class:sudo-text", row)
    box.blank()
    box.row("class:sudo-text", lines[-1])
    box.blank()
    return box.close()


def hint(state: State, strings: Strings, remaining: float | None) -> Fragments:
    """The row under the panel: the keys, and the seconds left when the question has a deadline."""
    if isinstance(state, ApprovalState):
        key = "cli.tui.hint_approval"
    elif isinstance(state, ClarifyState):
        key = "cli.tui.hint_clarify_freetext" if state.typing else "cli.tui.hint_clarify_batch"
    else:
        key = "cli.tui.hint_secret"
    countdown = f"  ({max(0, int(remaining))}s)" if remaining is not None else ""
    return [("class:hint", "  " + strings(key)), ("class:clarify-countdown", countdown)]


def composer(state: State, strings: Strings, glyph: str = CURSOR) -> Fragments:
    """The input row while *state* is open: its mark before the prompt glyph, then what is typed
    (a secret as one `*` per character) or what to type."""
    suffix = f"{glyph} "
    if isinstance(state, ApprovalState):
        return [("class:prompt-working", f"⚠ {suffix}")]
    if isinstance(state, ClarifyState):
        if not state.typing:
            return [("class:prompt-working", f"? {suffix}")]
        lead, text, placeholder = ("class:clarify-selected", f"✎ {suffix}"), state.text, "cli.tui.placeholder_answer"
    else:
        lead, text, placeholder = ("class:sudo-prompt", f"🔑 {suffix}"), "*" * len(state.text), \
            "cli.tui.placeholder_secret"
    if not text:
        return [lead, ("[SetCursorPosition]", ""), ("class:placeholder", strings(placeholder))]
    return [lead, ("", text), ("[SetCursorPosition]", "")]


def style(skin: Skin) -> dict[str, str]:
    """The prompt_toolkit classes the panels use, from the skin's colors as `main` maps them."""
    title, text = skin.color("banner_title", "#FFD700"), skin.color("banner_text", "#FFF8DC")
    dim, rule = skin.color("banner_dim", "#555555"), skin.color("input_rule", "#CD7F32")
    warn, error = skin.color("ui_warn", "#FF8C00"), skin.color("ui_error", "#FF6B6B")
    return {
        "hint": f"{dim} italic", "placeholder": f"{dim} italic", "prompt-working": f"{dim} italic",
        "clarify-border": rule, "clarify-title": f"{title} bold", "clarify-question": f"{text} bold",
        "clarify-choice": dim, "clarify-selected": f"{title} bold", "clarify-active-other": f"{title} italic",
        "clarify-answer": "#98FB98", "clarify-countdown": rule,
        "sudo-prompt": f"{error} bold", "sudo-border": rule, "sudo-title": f"{error} bold", "sudo-text": text,
        "approval-border": rule, "approval-title": f"{warn} bold", "approval-desc": f"{text} bold",
        "approval-cmd": f"{dim} italic", "approval-choice": dim, "approval-selected": f"{title} bold",
    }


# -- the open questions ----------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Timeouts:
    """Seconds a shown question waits for the user; None waits as long as it takes."""

    approval: float | None = 300
    clarify: float | None = 90
    secret: float | None = 120

    @classmethod
    def from_config(cls, config: Mapping[str, Any]) -> Timeouts:
        """`approvals.timeout` (300); `clarify.timeout`, else `agent.clarify_timeout` (90; <= 0 is
        no limit)."""

        def read(section: str, key: str) -> float | None:
            value = config.get(section)
            raw = value.get(key) if isinstance(value, Mapping) else None
            try:
                return float(raw) if isinstance(raw, int | float | str) else None
            except ValueError:
                return None

        approval = read("approvals", "timeout")
        clarify = read("clarify", "timeout")
        clarify = read("agent", "clarify_timeout") if clarify is None else clarify
        clarify = 90 if clarify is None else clarify
        return cls(300 if approval is None else approval, clarify if clarify > 0 else None, 120)

    def of(self, state: State) -> float | None:
        if isinstance(state, ApprovalState):
            return self.approval
        return self.clarify if isinstance(state, ClarifyState) else self.secret


@dataclass(slots=True)
class _Open:
    question: OpenQuestionShape
    state: State
    deadline: float | None = None


class Modals:
    """The questions waiting for the user, oldest shown first; one at a time, as `main` shows
    them. Call from the surface's thread only."""

    def __init__(self, strings: Strings, skin: Skin, *, timeouts: Timeouts | None = None,
                 clock: Callable[[], float] = time.monotonic, reply: Callable[[Finished], object] = agent_reply,
                 summaries: bool = True) -> None:
        self.strings = strings
        self.agent_name = skin.brand("agent_name", "Hermes Agent")
        symbol = skin.brand("prompt_symbol", CURSOR).split()
        self.glyph = symbol[-1] if symbol else CURSOR
        self.timeouts = timeouts or Timeouts()
        self._clock = clock
        self._reply = reply
        self._summaries = summaries   # `display.persist_prompts`
        self._queue: deque[_Open] = deque()

    @property
    def open(self) -> bool:
        return bool(self._queue)

    @property
    def waiting(self) -> tuple[str, ...]:
        """The ids of the questions waiting here, the one shown first."""
        return tuple(entry.question.id for entry in self._queue)

    @property
    def current(self) -> State | None:
        return self._queue[0].state if self._queue else None

    def opened(self, question: OpenQuestionShape) -> None:
        """Queue *question* (`QuestionOpened.question`); one this terminal cannot show is refused
        at once."""
        state = state_for(question.question, self.strings)
        if state is None:
            question.answer(self._reply(Unanswered("undelivered", "this terminal cannot show that question")))
            return
        self._queue.append(_Open(question, state))
        if len(self._queue) == 1:
            self._start()

    def closed(self, question_id: str, outcome: object) -> list[str]:
        """The agent closed *question_id* (`QuestionClosed`); the lines to print when it was still
        open here (the turn was stopped, or the agent gave up on it)."""
        for entry in self._queue:
            if entry.question.id == question_id:
                break
        else:
            return []
        front = entry is self._queue[0]
        self._queue.remove(entry)
        if front and self._queue:
            self._start()
        value = str(getattr(outcome, "value", outcome))
        if value == "timed_out":
            return self._ended(entry.state, Unanswered(value, ""))
        return self._cancelled(entry.state)

    def key(self, key: object, data: str = "") -> list[str]:
        """Route one key to the question shown; the lines to print."""
        if not self._queue:
            return []
        entry = self._queue[0]
        result = press(entry.state, key, data)
        if isinstance(result, ApprovalState | ClarifyState | SecretState):
            lines = self._locked(entry.state, result)
            entry.state = result
            return lines
        return self._locked(entry.state, result) + self._finish(result)

    def tick(self) -> list[str]:
        """Answer the shown question as timed out once its deadline passes; the lines to print."""
        if not self._queue or self._queue[0].deadline is None or self._clock() < self._queue[0].deadline:
            return []
        state = self._queue[0].state
        waited = int(self.timeouts.of(state) or 0)
        if isinstance(state, ClarifyState):
            return self._finish(Answered(dict(state.answers), expired=True))
        return self._finish(Unanswered("timed_out", f"the user did not answer within {waited}s"))

    def withdraw(self) -> list[str]:
        """Close every waiting question as cancelled (Ctrl+C stops the turn they belong to), as
        `main` closes its open prompt before it stops the turn; the lines to print."""
        lines: list[str] = []
        while self._queue:
            entry = self._queue.popleft()
            entry.question.answer(self._reply(Unanswered("cancelled", "")))
            lines += self._cancelled(entry.state)
        return lines

    def clear(self) -> None:
        """Forget every question (the turn ended; the agent has closed them all)."""
        self._queue.clear()

    def panel(self, columns: int, rows: int) -> Fragments:
        state = self.current
        return panel(state, self.strings, columns=columns, rows=rows, agent_name=self.agent_name) if state else []

    def hint(self) -> Fragments:
        if not self._queue:
            return []
        entry = self._queue[0]
        remaining = entry.deadline - self._clock() if entry.deadline is not None else None
        return hint(entry.state, self.strings, remaining)

    def composer(self) -> Fragments:
        state = self.current
        return composer(state, self.strings, self.glyph) if state else []

    # -- internals ---------------------------------------------------------------------------------

    def _start(self) -> None:
        entry = self._queue[0]
        limit = self.timeouts.of(entry.state)
        entry.deadline = self._clock() + limit if limit is not None else None

    def _finish(self, finished: Finished) -> list[str]:
        entry = self._queue.popleft()
        if self._queue:
            self._start()
        entry.question.answer(self._reply(finished))
        return self._ended(entry.state, finished)

    def _summary(self, icon: str, label: str, detail: str, outcome: str) -> list[str]:
        if not self._summaries:
            return []
        detail, outcome = (_squash(text) for text in (detail, outcome))
        return ["\n" + self.strings("cli.session.persist_prompt_summary", icon=icon, label=label, detail=detail,
                                    outcome=outcome)]

    def _locked(self, before: State, after: State | Finished) -> list[str]:
        """The summary of a clarify answer just locked (each lock, as `main` prints them)."""
        if not isinstance(before, ClarifyState):
            return []
        match after:
            case ClarifyState(answers=answers, locks=locks) if locks > before.locks:
                pass
            case Answered(answers=answers, expired=False):
                pass
            case _:
                return []
        item = before.items[before.active]
        answer = answers.get(item.id)
        shown = "" if answer is None else _shown(answer)
        return self._summary("?", self.strings("cli.clarify.label"), item.question, shown)

    def _ended(self, state: State, finished: Finished) -> list[str]:
        t = self.strings
        if isinstance(state, ApprovalState):
            if isinstance(finished, Decided):
                return self._approved(state, _approval_label(finished.decision, t, _OUTCOME))
            late = self._approved(state, t("cli.approval.timed_out_no_response"))
            return ["  " + t("cli.approval.timeout_denying"), *late]
        if isinstance(state, ClarifyState):
            if isinstance(finished, Answered) and not finished.expired:
                return []
            return ["\n" + t("cli.clarify.timed_out_locked_answers", timeout=int(self.timeouts.clarify or 0))]
        if isinstance(finished, Revealed):
            return [] if finished.value else ["  ⏭ Secret entry skipped"]
        return ["  ⏱ Timeout — secret capture cancelled"]

    def _cancelled(self, state: State) -> list[str]:
        """What `main` prints when an interrupt clears an open prompt: an approval reads as denied,
        a secret as skipped, a clarify batch as nothing more."""
        if isinstance(state, ApprovalState):
            return self._approved(state, _approval_label("deny", self.strings, _OUTCOME))
        return ["  ⏭ Secret entry skipped"] if isinstance(state, SecretState) else []

    def _approved(self, state: ApprovalState, outcome: str) -> list[str]:
        return self._summary("⚠", self.strings("cli.approval.label"), state.command, outcome)


_OUTCOME = "cli.approval.outcome_"


def _squash(text: str, limit: int = 120) -> str:
    text = " ".join(text.split())
    return text[:limit - 1] + "…" if len(text) > limit else text


__all__ = [
    "KEYS", "RESERVED_BELOW", "Answered", "ApprovalState", "Box", "ClarifyState", "Decided", "Finished", "Modals",
    "Revealed", "SecretState", "State", "Timeouts", "Unanswered", "agent_reply", "box_width", "composer", "hint",
    "panel", "press", "state_for", "style", "wrap",
]
