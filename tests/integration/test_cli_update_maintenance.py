"""`hermes update`'s post-update maintenance as the command line runs it (`migrate_profiles`): every profile's
legacy Relay exporter variables migrated, best effort per profile, as `main`'s `_run_post_update_maintenance`
(a failure is logged and the rest goes on): a profile whose `.env` cannot be read is named and skipped, the
others are migrated, and nothing escapes into the update after its code moved."""

import os
from pathlib import Path

import pytest

from hermes.cli.commands.update import migrate_profiles
from hermes.core.home import Home, ProfileId

pytestmark = pytest.mark.platforms("posix")


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads a mode-000 file")
def test_one_unreadable_profile_never_stops_the_others(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    root = tmp_path / "root"
    (root / "profiles" / "broken").mkdir(parents=True)
    (root / "profiles" / "work").mkdir(parents=True)
    (root / ".env").write_text("HERMES_NEMO_RELAY_ATIF_ENABLED=true\n")
    (root / "profiles" / "work" / ".env").write_text("HERMES_NEMO_RELAY_ATOF_ENABLED=1\n")
    broken = root / "profiles" / "broken" / ".env"
    broken.write_text("HERMES_NEMO_RELAY_ATIF_ENABLED=true\n")
    broken.chmod(0)
    try:
        migrate_profiles(Home.of(root, ProfileId.DEFAULT))
    finally:
        broken.chmod(0o600)
    said = capsys.readouterr().out
    assert f"Relay exporter migration skipped for {root / 'profiles' / 'broken'}" in said
    assert "NeMo Relay exporter configuration migrated" in said
    assert (root / "relay-plugins.toml").is_file() and (root / "profiles" / "work" / "relay-plugins.toml").is_file()
    assert not (root / "profiles" / "broken" / "relay-plugins.toml").exists()
    assert broken.read_text() == "HERMES_NEMO_RELAY_ATIF_ENABLED=true\n"
