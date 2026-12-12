"""``.env`` writes: ENV-ROUNDTRIP.

A value written for a name reads back as exactly that value, raw and resolved (``$`` never
expands what the writer wrote), whatever the file around it holds; every other assignment
keeps its value and every byte outside the edited assignment stays.
"""

import pytest
from hypothesis import example, given, settings
from hypothesis import strategies as st

from hermes.core.config.env import UNWRITABLE, EnvFile, quote

names = st.one_of(st.sampled_from(["OPENAI_API_KEY", "HOME", "A", "a", "_X1", "export"]),
                  st.from_regex(r"[A-Za-z_][A-Za-z0-9_]{0,8}", fullmatch=True))
NASTY = ["", "a#b", "a #b", "#x", "x'y", "'q'", '"q"', 'a"b', "a\\b", 'a\\"b', "\\", "a\\", "$x",
         "${HOME}", "a$HOME", "${UNSET_XYZ:-d}", "$$", "\\$x", "a=b", "=x", "export x", "  lead",
         "trail  ", "a\tb", "tab\t", "\\n", "a\\nb", "it's", "''", '""', "'a", "a'", '"a', 'a"',
         "`ls`", "$(ls)", "é", "日本", "x\xa0y", "a b c", ":a${}", "${A}${B:-}", "op://vault/item"]
values = st.one_of(st.sampled_from(NASTY),
                   st.text(st.characters(exclude_categories=("Cs",)), max_size=12)
                   .filter(lambda v: not UNWRITABLE.search(v)))


@st.composite
def env_texts(draw):
    """A .env as people and older writers leave it."""
    lines = []
    for _ in range(draw(st.integers(0, 6))):
        kind = draw(st.sampled_from(["assign", "assign", "export", "spaced", "comment", "blank",
                                     "bare", "multiline", "single", "junk"]))
        name, value = draw(names), draw(values)
        if kind == "assign":
            lines.append(f"{name}={quote(value)}")
        elif kind == "export":
            lines.append(f"export {name}={quote(value)}")
        elif kind == "spaced":
            lines.append(f"  {name} = {quote(value)}  # note")
        elif kind == "comment":
            lines.append(f"# {value}")
        elif kind == "blank":
            lines.append("")
        elif kind == "bare":
            lines.append(name)
        elif kind == "multiline":
            lines.append(f'{name}="first\nsecond"')
        elif kind == "single":
            lines.append(f"{name}='{value.replace(chr(39), '')}'".replace("\\", ""))
        else:
            lines.append(f"{name} junk here")
    newline = draw(st.sampled_from(["\n", "\r\n"]))
    return newline.join(lines) + (newline if lines and draw(st.booleans()) else "")


@given(env_texts(), names, values, st.dictionaries(names, values, max_size=3))
@example("A=1\n", "K", "${HOME}", {"HOME": "/home/u"})  # the old writer left it bare: it expanded
@example("", "K", "${UNSET_XYZ:-d}", {})
@example("", "K", ":a${}", {})
@example("K=old\nK=older\n", "K", "new", {})  # the last assignment is the one that reads
@settings(max_examples=500)
def test_written_value_reads_back(text, name, value, env):
    doc = EnvFile(text)
    before = doc.raw
    last = next((a for a in reversed(doc.assignments) if a.name == name), None)
    doc.set(name, value)
    again = EnvFile(doc.text)
    assert again.get(name) == stored(name, value)
    assert again.resolve(env)[name] == stored(name, value)
    assert {k: v for k, v in again.raw.items() if k != name} == {k: v for k, v in before.items() if k != name}
    if last is None:
        assert doc.text.startswith(text)
    else:
        assert doc.text[:last.start] == text[:last.start] and doc.text.endswith(text[last.end:])


@given(env_texts(), names)
@settings(max_examples=300)
def test_delete_removes_only_that_name(text, name):
    doc = EnvFile(text)
    before = doc.raw
    removed = doc.delete(name)
    again = EnvFile(doc.text)
    assert again.get(name) is None
    assert removed == any(a.name == name for a in EnvFile(text).assignments)
    assert again.raw == {k: v for k, v in before.items() if k != name}


CREDENTIAL = ("_API_KEY", "_TOKEN", "_SECRET", "_KEY")


def stored(name: str, value: str) -> str:
    """What a write keeps (main 0368a44b60): a credential's C0 controls and DEL go, any value's CR and LF go."""
    if name.upper().endswith(CREDENTIAL):
        return "".join(c for c in value if ord(c) >= 32 and ord(c) != 127)
    return value.replace("\n", "").replace("\r", "")


@given(names, st.sampled_from(["a\x00b", "a\x85b", "a\u2028b", "a\u2029b"]))
def test_unwritable_values_are_refused(name, value):
    if UNWRITABLE.search(stored(name, value)) is None:
        return  # a credential's NUL is dropped, so nothing unwritable is left
    with pytest.raises(ValueError):
        EnvFile("").set(name, value)


@given(st.sampled_from(["OPENAI_API_KEY", "GH_TOKEN", "X_SECRET", "SOME_KEY", "PLAIN", "HERMES_LANGUAGE"]),
       st.text(st.characters(codec="ascii"), max_size=12))
@example("OPENAI_API_KEY", "sk-\x00live\tkey\x7f\nnext\r")
@example("PLAIN", "a\tb\nc")
def test_a_written_value_loses_line_breaks_and_a_credential_its_controls(name, value):
    """main 0368a44b60: a key pasted with a NUL, a tab or a newline inside it is stored without them; any
    other value keeps its tabs and loses only CR and LF (one line per assignment)."""
    if UNWRITABLE.search(stored(name, value)):
        return  # refused (above)
    doc = EnvFile("")
    doc.set(name, value)
    assert EnvFile(doc.text).get(name) == stored(name, value)


@given(env_texts(), st.dictionaries(names, values, max_size=3))
@settings(max_examples=300)
def test_single_quoted_values_never_expand(text, env):
    doc = EnvFile(text)
    resolved = doc.resolve(env)
    for a in doc.assignments:
        if a.literal and a.value is not None and doc.get(a.name) == a.value:
            assert resolved[a.name] == a.value


@given(env_texts(), st.dictionaries(names, values, max_size=3))
@example("  TOKEN=' keep \n  these spaces  \n'  \n  B=ok", {})
def test_explicit_normalization_preserves_every_binding_and_is_idempotent(text: str, env: dict[str, str]) -> None:
    file = EnvFile(text)

    def bindings():
        return [(a.name, a.value, a.literal) for a in file.assignments], file.resolve(env)

    before = bindings()
    file.normalize()
    assert bindings() == before
    first = file.render()
    file.normalize()
    assert file.render() == first
