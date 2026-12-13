"""The config upgrade on disk (`hermes.core.config.upgrade`), at the kernel's interface, on real homes.

For any supported older stamp and any `.env`: one pass copies `config.yaml` and `.env` first (`main`'s
`<name>.bak-<UTC>` names, the bytes as they were, owner-only), writes the file stamped with this build's version
keeping the user's comments, and a second pass finds nothing due. A current, newer, below-the-floor or unstamped
file is left exactly as it is; an unreadable one raises and is never replaced. What each step does to a document
is `main`'s (`tests/differential/test_config_upgrade_vs_main.py`); this holds the pass around the steps.
"""

import os
import stat
import tempfile
from pathlib import Path

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from hermes.core.config import migrations, schema, upgrade
from hermes.core.config.migration_table import SUPPORT_FLOOR
from hermes.core.config.store import Unreadable
from hermes.core.config.yaml import parse

NOW = 1_767_225_600.0   # 2026-01-01T00:00:00Z


def _context(raw, text):
    return migrations.Context(defaults=schema.defaults(), home_label="~/.hermes", config_text=text)


def _files(root: Path) -> dict[str, bytes]:
    return {p.name: p.read_bytes() for p in root.iterdir() if p.is_file()}


@given(st.integers(SUPPORT_FLOOR, migrations.CONFIG_VERSION - 1), st.sampled_from(["", "OPENAI_API_KEY=sk-1\n"]),
       st.booleans())
@settings(max_examples=40, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
def test_an_older_file_is_copied_first_upgraded_once_and_keeps_its_comments(tmp_path: Path, stamp: int, env: str,
                                                                          quoted: bool) -> None:
    with tempfile.TemporaryDirectory(dir=tmp_path) as scratch:
        root = Path(scratch)
        stamp_text = f'"{stamp}"' if quoted else str(stamp)
        text = f"# kept by the user\n_config_version: {stamp_text}\ndisplay:\n  skin: dark  # mine\n"
        (root / "config.yaml").write_text(text)
        if env:
            (root / ".env").write_text(env)
        assert upgrade.due(parse(text))
        done = upgrade.upgrade(root, _context, environ={}, clock=lambda: NOW)
        assert done is not None and (done.from_version, done.to_version) == (stamp, migrations.CONFIG_VERSION)
        names = ["config.yaml.bak-20260101T000000Z"] + ([".env.bak-20260101T000000Z"] if env else [])
        assert [p.name for p in done.backups] == names
        assert (root / names[0]).read_text() == text
        assert all(stat.S_IMODE((root / n).stat().st_mode) == 0o600 for n in names)
        written = (root / "config.yaml").read_text()
        assert parse(written)["_config_version"] == migrations.CONFIG_VERSION
        assert "# kept by the user" in written and "# mine" in written
        before = _files(root)
        assert upgrade.upgrade(root, _context, environ={}, clock=lambda: NOW + 1) is None
        assert _files(root) == before


@pytest.mark.parametrize("text", [
    f"_config_version: {migrations.CONFIG_VERSION}\ndisplay:\n  skin: dark\n",
    f"_config_version: {migrations.CONFIG_VERSION + 1}\n",
    f"_config_version: {SUPPORT_FLOOR - 1}\n",
    "display:\n  skin: dark\n",
    "",
])
def test_a_file_with_nothing_due_is_left_exactly_as_it_is(tmp_path: Path, text: str) -> None:
    if text:
        (tmp_path / "config.yaml").write_text(text)
    before = {p.name: (p.read_bytes(), p.stat().st_mtime_ns) for p in tmp_path.iterdir()}
    assert upgrade.upgrade(tmp_path, _context, environ={}) is None
    assert {p.name: (p.read_bytes(), p.stat().st_mtime_ns) for p in tmp_path.iterdir()} == before


def test_a_stamp_main_reads_as_zero_or_none(tmp_path: Path) -> None:
    assert upgrade.stamp_of({}) is None
    assert upgrade.stamp_of({"_config_version": True}) == 0
    assert upgrade.stamp_of({"_config_version": "x"}) == 0
    assert upgrade.stamp_of({"_config_version": -4}) == 0
    assert upgrade.stamp_of({"_config_version": " 40 "}) == 40


def test_an_unstamped_home_still_setting_agent_browser_values_is_carried_over(tmp_path: Path) -> None:
    (tmp_path / ".env").write_text("AGENT_BROWSER_HEADED=1\n")
    browser = migrations.BrowserEnvironment(env={"AGENT_BROWSER_HEADED": "1"})
    ctx = lambda raw, text: migrations.Context(defaults=schema.defaults(), home_label="~",  # noqa: E731
                                               browser=browser, config_text=text)
    done = upgrade.upgrade(tmp_path, ctx, environ={}, clock=lambda: NOW)
    assert done is not None and done.from_version is None and done.backups == ()   # no file was there to copy
    assert parse((tmp_path / "config.yaml").read_text())["_config_version"] == migrations.CONFIG_VERSION
    assert upgrade.upgrade(tmp_path, ctx, environ={}, clock=lambda: NOW) is None


def test_an_unreadable_file_raises_and_is_never_replaced(tmp_path: Path) -> None:
    (tmp_path / "config.yaml").write_text("_config_version: 30\nmodel: [unclosed\n")
    before = _files(tmp_path)
    with pytest.raises(Unreadable):
        upgrade.upgrade(tmp_path, _context, environ={})
    assert _files(tmp_path) == before
    assert upgrade.unreadable(Unreadable(tmp_path / "config.yaml", ValueError("bad"))) == (
        "config.yaml could not be read, so it was not upgraded: bad")


def test_two_copies_in_one_second_are_both_kept(tmp_path: Path) -> None:
    for attempt in range(2):
        (tmp_path / "config.yaml").write_text(f"_config_version: 50\n# attempt {attempt}\n")
        done = upgrade.upgrade(tmp_path, _context, environ={}, clock=lambda: NOW)
        assert done is not None
    assert sorted(p.name for p in tmp_path.glob("config.yaml.bak-*")) == [
        "config.yaml.bak-20260101T000000Z", "config.yaml.bak-20260101T000000Z.1"]


def test_the_effects_of_a_pass_run_once_before_its_write(tmp_path: Path) -> None:
    """A pass from an old stamp queues effects (folders to make, `.env` keys to clear or drop) that run before
    the file is written, so an interrupted pass leaves the file due and the next one runs them again."""
    os.makedirs(tmp_path, exist_ok=True)
    (tmp_path / "config.yaml").write_text("_config_version: 12\n")
    (tmp_path / ".env").write_text("OPENAI_API_KEY=sk-1\n")
    done = upgrade.upgrade(tmp_path, _context, environ={}, clock=lambda: NOW)
    assert done is not None and done.to_version == migrations.CONFIG_VERSION
    assert (tmp_path / "logs" / "curator").is_dir()   # v23's folder
    assert (tmp_path / ".env.bak-20260101T000000Z").read_text() == "OPENAI_API_KEY=sk-1\n"
