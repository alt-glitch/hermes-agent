"""Each platform capability against `main`: the same action on `main`'s adapter and on the rewrite's,
each against its own instance of the platform's stand-in (`tests/integration/<platform>_standin.py`),
and what the platform received compared field by field.

One case per ledger row `<platform>:<capability>` (`PARITY.md`, surface `platforms`), named
`test_capability[<row>]`; `scripts/parity/surfaces/platforms.py` maps the row to it by reading the
`CASES` of `tests/differential/capabilities/<platform>.py`. What a case does and how each side is
driven is in `capabilities/harness.py`; what is compared per platform (which calls, which body
fields, what is normalised because one side mints it) is in that platform's module docstring.

`main` runs in its own interpreter (`HERMES_BASELINE`), once per platform for all of that platform's
cases. Skipped unless `HERMES_BASELINE` is set (`tests/differential/baseline.py`).
"""

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from baseline import requires_baseline, run_baseline
from capabilities import (
    bluebubbles,
    buzz,
    discord,
    email,
    google_chat,
    line,
    matrix,
    mattermost,
    photon,
    relay,
    signal,
    simplex,
    slack,
    teams,
    telegram,
    whatsapp,
    whatsapp_cloud,
)
from capabilities.harness import MAIN_DRIVER, Rig, run_ours, serving, write_files

pytestmark = requires_baseline

MODULES = (signal, bluebubbles, buzz, email, line, mattermost, photon, simplex, telegram, whatsapp, whatsapp_cloud,
           slack, discord, matrix, google_chat, teams, relay)
RIGS: tuple[Rig, ...] = tuple(m.RIG for m in MODULES if m.RIG is not None)
BY_PLATFORM = {rig.platform: rig for rig in RIGS}
ROWS = [f"{rig.platform}:{capability}" for rig in RIGS for capability in rig.cases]
# `main`'s side of these platforms imports SDKs `main` installs on demand, from sites built on the work machine
# (each platform module's docstring says how); where a site is missing, that platform's rows skip and name it.
MAIN_SITES = {"discord": Path(discord.SITE), "google_chat": google_chat.MAIN_SITE,
              "slack": Path("/home/dev/workspaces/_refs/tmp/platforms/slack/site"),
              "telegram": Path("/home/dev/workspaces/_refs/tmp/gateway/mainhome/site"),
              "matrix": Path("/home/dev/workspaces/_refs/tmp/gateway/mainhome/site")}
ROW_SITES = {"discord:voice": Path(discord.VOICE_SITE)}   # a row whose main side needs more of main's packages


class MainRuns:
    """`main`'s side, run once per platform: per capability, what the case returned and what its
    stand-in received."""

    def __init__(self, files: Path) -> None:
        self.files = files
        self.done: dict[str, dict[str, tuple[Any, Any]]] = {}

    def of(self, rig: Rig) -> dict[str, tuple[Any, Any]]:
        if rig.platform not in self.done:
            standins = {capability: rig.standin() for capability in rig.cases}
            try:
                for capability, standin in standins.items():
                    if rig.prepare is not None:
                        rig.prepare(standin, rig.cases[capability], self.files)
                cases = [rig.main_case(capability, standin, self.files) for capability, standin in standins.items()]
                results = run_baseline(rig.main_setup + MAIN_DRIVER, cases)
                self.done[rig.platform] = {
                    capability: (results[f"{rig.platform}:{capability}"], rig.received(standin, rig.cases[capability]))
                    for capability, standin in standins.items()}
            finally:
                for standin in standins.values():
                    standin.close()
        return self.done[rig.platform]


@pytest.fixture(scope="module")
def files(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Path]:
    directory = write_files(tmp_path_factory.mktemp("capability-files"))
    with serving(directory):
        yield directory


@pytest.fixture(scope="module")
def main_runs(files: Path) -> MainRuns:
    return MainRuns(files)


@pytest.mark.parametrize("row", ROWS)
def test_capability(row: str, main_runs: MainRuns, files: Path) -> None:
    platform, _, capability = row.partition(":")
    site = MAIN_SITES.get(platform)
    if site is not None and not site.is_dir():
        pytest.skip(f"main's {platform} SDK site is not on this machine: {site}")
    if (row_site := ROW_SITES.get(row)) is not None and not row_site.is_dir():
        pytest.skip(f"main's packages for {row} are not on this machine: {row_site}")
    rig = BY_PLATFORM[platform]
    step = rig.cases[capability]
    theirs, theirs_received = main_runs.of(rig)[capability]
    standin = rig.standin()
    try:
        if rig.prepare is not None:
            rig.prepare(standin, step, files)
        ours = run_ours(rig, standin, step, files)
        ours_received = rig.received(standin, step)
    finally:
        standin.close()
    assert "error" not in theirs, theirs
    assert ours_received == theirs_received
    assert ours == theirs
