"""TS05: an old_string that occurs exactly once verbatim is replaced by new_string byte for byte.

Escape repair (literal ``\\t``/``\\r`` turned into control characters, quote and backslash drift)
guesses at mis-serialized arguments. It may change only a match that is not verbatim.
"""

from hypothesis import example, given, settings
from hypothesis import strategies as st

from tools.fuzzy_match import fuzzy_find_and_replace

# Heavy in the characters every escape heuristic keys on.
_ALPHABET = ["\t", "\n", "\r\n", "\\", "n", "t", "r", '"', "'", "\u00a0", "\u2212", " ", "  ", "a", "-", "x"]
_text = st.lists(st.sampled_from(_ALPHABET), max_size=40).map("".join)


@st.composite
def _unique_edits(draw):
    content = draw(_text.filter(bool))
    i = draw(st.integers(0, len(content) - 1))
    j = draw(st.integers(i + 1, min(len(content), i + 16)))
    old = content[i:j]
    new = draw(_text)
    return content, i, j, old, new


def _occurs_once_at(content: str, old: str, i: int) -> bool:
    return content.find(old) == i and content.find(old, i + 1) == -1


@settings(max_examples=3000, deadline=None)
@given(_unique_edits())
# Tab-indented source: the literal \t inside the string literal must survive the edit.
@example(("def f():\n\tprint('a')\n\treturn 1\n", 9, 21, "\tprint('a')\n", "\tprint('a\\tb')\n"))
@example(("x\r\ny", 0, 3, "x\r\n", "a\\r\\nb"))
@example(("\tq = 1\n", 0, 7, "\tq = 1\n", "\tq = \"\\'\"\n"))
def test_unique_verbatim_old_string_is_spliced_verbatim(edit):
    content, i, j, old, new = edit
    if not old.strip() or old == new or not _occurs_once_at(content, old, i):
        return
    notes: list[str] = []
    result = fuzzy_find_and_replace(content, old, new, correction_notes=notes)
    assert result == (content[:i] + new + content[j:], 1, "exact", None)
    assert notes == []


@settings(max_examples=1000, deadline=None)
@given(_unique_edits())
def test_replace_all_of_verbatim_occurrences_is_str_replace(edit):
    content, _i, _j, old, new = edit
    if not old.strip() or old == new:
        return
    out, count, strategy, err = fuzzy_find_and_replace(content, old, new, replace_all=True)
    assert (out, count, strategy, err) == (content.replace(old, new), content.count(old), "exact", None)
