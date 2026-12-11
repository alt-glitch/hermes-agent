"""T23 (bug class, desktop-tui-state.md): the text sent equals the on-screen draft with every
collapsed paste expanded in on-screen order, across pastes landing anywhere in the draft, equal
looking pastes, and typing around them.

The draft is modeled as atoms: a typed character, or a paste (its own text). Each operation
inserts at an atom boundary; a paste over the threshold enters the draft as its placeholder line.
The counterexample from main's terminal UI: two 6-line tracebacks sharing their first 16 and last
28 characters, A pasted at the end, then B at the start, sent A's body first."""

from __future__ import annotations

import tempfile
from datetime import datetime
from pathlib import Path

from hypothesis import example, given, settings
from hypothesis import strategies as st

from hermes.cli.repl.paste import Pastes, expand

_HEAD, _TAIL = "Traceback (most ", "File x.py, line 1, in <mod>\n"
TRACE_A = _HEAD + "recent call A):\n1\n2\n3\n4\n" + _TAIL
TRACE_B = _HEAD + "recent call B):\n5\n6\n7\n8\n" + _TAIL

typed = st.tuples(st.just("type"), st.text(alphabet="ab \n[]#:", min_size=1, max_size=6))
pasted = st.tuples(st.just("paste"),
                   st.one_of(st.text(alphabet="xy\n", max_size=40), st.sampled_from([TRACE_A, TRACE_B])))
operations = st.lists(st.tuples(st.one_of(typed, pasted), st.integers(min_value=0)), max_size=12)


def _run(ops: list[tuple[tuple[str, str], int]], folder: Path) -> tuple[str, str]:
    pastes = Pastes(folder, lines=5, chars=60, now=lambda: datetime(2026, 1, 1))
    atoms: list[tuple[str, str]] = []  # (on-screen text, text it stands for)
    for (kind, text), where in ops:
        at = where % (len(atoms) + 1)
        if kind == "type":
            new = [(ch, ch) for ch in text]
        elif pastes.over_threshold(text):
            new = [(pastes.collapse(text), text)]
        else:
            new = [(ch, ch) for ch in text]
        atoms[at:at] = new
    return "".join(screen for screen, _ in atoms), "".join(meant for _, meant in atoms)


@settings(max_examples=300, deadline=None)
@given(operations)
@example([(("paste", TRACE_A), 0), (("paste", TRACE_B), 0)])
@example([(("type", "see "), 0), (("paste", TRACE_A), 4), (("paste", TRACE_B), 0), (("paste", TRACE_A), 99)])
def test_sent_text_is_the_draft_in_screen_order(ops: list[tuple[tuple[str, str], int]]) -> None:
    with tempfile.TemporaryDirectory() as folder:
        draft, meant = _run(ops, Path(folder))
        assert expand(draft) == meant
