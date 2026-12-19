"""`hermes.core.paths.expand_vars` and `expand_user` against the standard library they stand in for.

Config paths (`terminal.cwd: $HOME/work`, `~/notes`) are expanded from an explicit environment instead of the process
one, so a profile's own variables count; `main` called `os.path.expandvars` and `os.path.expanduser` on the process
environment. The oracle is `posixpath` (what `main` ran on Linux and macOS) in a child whose whole environment is the
one under test. The Windows half differs from `ntpath` (quoting, `$$`, `%%`): reported to core, not asserted here.
"""

import json
import subprocess
import sys

from hypothesis import given, settings
from hypothesis import strategies as st

from hermes.core.paths import expand_user, expand_vars

ORACLE = """
import json, sys, posixpath
texts = json.load(sys.stdin)
print(json.dumps([[posixpath.expandvars(t), posixpath.expanduser(t)] for t in texts]))
"""

NAMES = ["HOME", "WORK", "A", "B_2", "USERPROFILE", "root"]
VALUES = ["/h/me", "/h/me/", "v", "", "$A", "${B_2}", "/w/", "/"]
PIECES = ["$", "${", "}", "{", "%", "$$", "~", "/", "\\", "x", "/tmp", "'", "-", ":", " ", "é"]


@st.composite
def cases(draw: st.DrawFn) -> tuple[dict[str, str], list[str]]:
    environ = draw(st.dictionaries(st.sampled_from(NAMES), st.sampled_from(VALUES), max_size=5))
    if draw(st.integers(0, 3)):   # mostly a HOME: without one both sides read the password database
        environ["HOME"] = draw(st.sampled_from(VALUES))
    name = st.sampled_from(NAMES)
    piece = st.one_of(st.sampled_from(PIECES), name, name.map(lambda n: "$" + n), name.map(lambda n: "${" + n + "}"))
    lead = st.sampled_from(["", "~", "~/", "~root", "~root/", "~nobody-here/", "~$HOME/"])
    text = st.tuples(lead, st.lists(piece, max_size=6).map("".join)).map("".join)
    texts = draw(st.lists(text, min_size=20, max_size=20))
    return environ, texts


def mains(environ: dict[str, str], texts: list[str]) -> list[list[str]]:
    """The standard library's answers, in a process whose environment is exactly *environ*."""
    done = subprocess.run([sys.executable, "-I", "-c", ORACLE], input=json.dumps(texts), capture_output=True,
                          text=True, env=environ, timeout=60, check=True)
    return json.loads(done.stdout)


@settings(max_examples=40, deadline=None)
@given(data=st.data())
def test_expansion_is_the_standard_librarys(data: st.DataObject) -> None:
    environ, texts = data.draw(cases())
    expected = mains(environ, texts)
    got = [[expand_vars(t, environ, nt=False), expand_user(t, environ, nt=False)] for t in texts]
    differ = [(t, g, e) for t, g, e in zip(texts, got, expected, strict=True) if g != e]
    assert not differ, (environ, differ[:5])
