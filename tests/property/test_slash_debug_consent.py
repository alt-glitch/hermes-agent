"""`/debug` sends nothing without consent, for any words (`main` #94876: `/debug do not upload` is not consent).

The terminal UI's and desktop's `/debug` (`hermes.slash.debug_command.debug_app`) runs `hermes debug share` only for
`local` (nothing leaves the machine) or for `upload` with at most `nous` beside it; every other line shows the notice
for the destination it names. The host here records what would run and runs nothing.
"""

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from hypothesis import example, given
from hypothesis import strategies as st

from hermes.core.home import Home
from hermes.core.i18n import Strings
from hermes.services import diagnostics
from hermes.slash import Call, Surface, registry
from hermes.slash.debug_command import debug_app

STRINGS = Strings.for_profile(Path("/nonexistent"), {}, {})
FOUND = registry().resolve("debug")
assert FOUND is not None
DEBUG = FOUND
WORDS = st.lists(st.sampled_from(["upload", "UPLOAD", "nous", "Nous", "local", "do", "not", "please", "now", "--yes",
                                  "share", ""]) | st.text(max_size=8), max_size=5)


class Recorder:
    """A host that records the `hermes` argv a command would run."""

    surface = Surface.CLI
    busy = False
    session_id = None
    strings = STRINGS

    def __init__(self) -> None:
        self.config: Mapping[str, Any] = {}
        self.environ: Mapping[str, str] = {}
        self.home = Home.at(Path("/nonexistent/home"))
        self.cwd = Path("/nonexistent")
        self.ran: list[tuple[str, ...]] = []

    def messages(self) -> tuple[()]:
        return ()

    def setting(self, name: str) -> None:
        return None

    def set_setting(self, name: str, value: object) -> None:
        pass

    def hermes(self, *argv: str) -> tuple[int, str]:
        self.ran.append(argv)
        return 0, "ran\n"


@given(WORDS)
@example(["do", "not", "upload"])
@example(["upload", "please"])
@example(["nous"])
@example(["local", "upload"])
def test_debug_runs_a_share_only_on_consent_or_local(words: list[str]) -> None:
    host = Recorder()
    args = " ".join(words)
    said = debug_app(Call(DEBUG, "debug", args, host)).plain()
    lowered = frozenset(args.lower().split())
    local = "local" in lowered
    consent = "upload" in lowered and not lowered - {"upload", "nous"}
    if local:
        assert host.ran == [("debug", "share", "--yes", "--local")]
    elif consent:
        assert host.ran == [("debug", "share", "--yes", *(("--nous",) if "nous" in lowered else ()))]
    else:
        assert host.ran == []
        notice = diagnostics.NOUS_NOTICE if "nous" in lowered else diagnostics.PRIVACY_NOTICE
        assert said.startswith(notice) and "Nothing was uploaded." in said
