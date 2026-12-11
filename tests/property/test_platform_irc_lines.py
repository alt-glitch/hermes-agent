"""GD-01 for IRC, whose unit is the byte: every protocol line the adapter writes for a reply fits
IRC's 512-byte line (`PRIVMSG <target> :<text>` and CRLF, 510 before CRLF), never holds a line
break of its own (it would end the line and start a raw command), and no word of the plain text is
lost when a long line is cut. Broken variant shown to fail (cutting at 450 characters instead of
450 bytes): `_refs/tmp/platforms/broken/irc-gd01.txt`.
"""
from __future__ import annotations

from hypothesis import example, given, settings
from hypothesis import strategies as st

from hermes.gateway.platforms.irc import lines_for, plain

_PIECES = [*"ab *_`[]()#\n\r", "é", "😀", "漢", "x" * 40, "\N{LINE SEPARATOR}"]
_TEXT = st.lists(st.sampled_from(_PIECES), max_size=300).map("".join)
_TARGET = st.sampled_from(["#lab", "alice", "#" + "c" * 200])


@given(_TEXT, _TARGET)
@example("漢" * 400, "#lab")
@example("hi\rQUIT :bye", "#lab")   # a bare CR would end the protocol line: `main` sent it raw
@settings(max_examples=400, deadline=None)
def test_every_line_fits_and_nothing_is_lost(text: str, target: str) -> None:
    lines = lines_for(text, target)
    for line in lines:
        assert len(f"PRIVMSG {target} :{line}\r\n".encode()) <= 512
        assert "\n" not in line and "\r" not in line
    assert "".join("".join(lines).split()) == "".join("".join(
        part for part in plain(text).replace("\r", "\n").split("\n") if part.strip()).split())
