"""A foreground command yielded to the background (`main` 463292351f) shows what it printed and nothing of the
script around it: whatever the chunks its output arrives in, `shell.WithoutEnd` gives back exactly the command's
output before the end line (the marker around the directory), holds nothing back for good, and gives back all of it
when the script was killed before printing that line. `main` leaves its wrapper's lines in the yielded process's
output (REASONS.md)."""

import uuid

from hypothesis import given
from hypothesis import strategies as st

from hermes.tools.exec import shell

TEXT = st.binary(max_size=300).filter(lambda b: b"__HERMES_CWD_" not in b)


def _chunks(data: bytes, cuts: list[int]) -> list[bytes]:
    points = sorted({min(c, len(data)) for c in cuts})
    return [data[a:b] for a, b in zip([0, *points], [*points, len(data)], strict=True)]


@given(printed=TEXT, cwd=st.text(min_size=1, max_size=40).filter(lambda t: "\n" not in t),
       cuts=st.lists(st.integers(0, 600), max_size=12), ended=st.booleans())
def test_the_output_is_the_commands_whatever_the_chunks(printed: bytes, cwd: str, cuts: list[int],
                                                        ended: bool) -> None:
    marker = f"__HERMES_CWD_{uuid.uuid4().hex[:12]}__"
    tail = f"\n{marker}{cwd}{marker}\n".encode() if ended else b""
    reader = shell.WithoutEnd(marker)
    shown = b"".join(reader.feed(chunk) for chunk in _chunks(printed + tail, cuts)) + reader.end()
    assert shown == printed
