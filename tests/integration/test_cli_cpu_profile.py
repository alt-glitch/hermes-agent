"""Read profiles written by real commands, including a refusal before the first turn."""

import pstats
from pathlib import Path

import pytest
from tests.integration.test_cli_entry import run


@pytest.mark.parametrize("absolute", [False, True])
def test_profile_records_command_without_changing_stdout(tmp_path: Path, absolute: bool) -> None:
    home = tmp_path / "profile"
    home.mkdir()
    name = Path("nested/config.stats")
    path = tmp_path / name if absolute else home / "logs/profiles" / name
    done = run(["--cpu-profile", str(path if absolute else name), "config", "path"], home)
    assert done.returncode == 0 and done.stdout == run(["config", "path"], home).stdout
    assert done.stderr == f"CPU profiling enabled: {path}\n"
    assert "_dispatch" in pstats.Stats(str(path)).get_stats_profile().func_profiles
    report = path.with_suffix(".stats.txt").read_text()
    assert "cumulative" in report and "_dispatch" in report


def test_early_exit_still_writes_the_profile(tmp_path: Path) -> None:
    path = tmp_path / "quit"
    done = run(["--cpu-profile", str(path), "chat", "--safe-mode", "-c", "Missing", "-q", "Hi"], tmp_path)
    assert done.returncode == 1 and "No session found matching 'Missing'" in done.stderr
    assert "_dispatch" in pstats.Stats(str(path)).get_stats_profile().func_profiles
    assert "cumulative" in (tmp_path / "quit.txt").read_text()


def test_profile_parent_must_be_a_directory(tmp_path: Path) -> None:
    file = tmp_path / "keep"
    file.write_text("unchanged")
    done = run(["--cpu-profile", str(file / "out.stats"), "config", "path"], tmp_path)
    assert done.returncode == 1 and "Cannot start CPU profiling" in done.stderr
    assert file.read_text() == "unchanged"
