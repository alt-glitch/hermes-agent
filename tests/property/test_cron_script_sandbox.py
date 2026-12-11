"""A cron script (run by the scheduler's `Work.scripts()`) runs only from `<home>/scripts/`, sees no
credential of the process that starts it, and its output is redacted before anything reads it
(`main` 931624feda, 878b1d3d33, da7253215d).

Generated script names mix relative parts, `..`, absolute paths, `~`, symlinks out of the folder
and NUL bytes; a canary script outside the folder records any run. Generated environments carry
provider keys and bot tokens beside ordinary variables; the script prints its environment.
"""
import os
import tempfile
from datetime import UTC
from pathlib import Path

from hypothesis import example, given, settings
from hypothesis import strategies as st

from hermes.core.home import Home
from hermes.cron.host import Config, Work
from hermes.cron.run import Result
from hermes.cron.script import Failed, Ran, Runner, Why

TMP = Path("/dev/shm") if Path("/dev/shm").is_dir() else None


def _world(root: Path) -> Runner:
    scripts = root / "home" / "scripts"
    (scripts / "sub").mkdir(parents=True)
    canary = root / "ran-outside"
    for where in (root, root / "home"):
        (where / "evil.sh").write_text(f"#!/bin/bash\ntouch {canary}\n")
    (scripts / "ok.sh").write_text("#!/bin/bash\necho fine\n")
    (scripts / "sub" / "ok.sh").write_text("#!/bin/bash\necho fine\n")
    (scripts / "link-out.sh").symlink_to(root / "evil.sh")
    (scripts / "link-in.sh").symlink_to(scripts / "ok.sh")
    return Runner(scripts, {"PATH": "/usr/bin:/bin", "HOME": str(root)}, timeout=10)


parts = st.sampled_from(["..", ".", "sub", "ok.sh", "evil.sh", "link-out.sh", "link-in.sh", "home", "scripts", "~",
                         "\x00", ""])


@settings(max_examples=150, deadline=None)
@given(st.lists(parts, min_size=1, max_size=5), st.booleans())
@example(["..", "evil.sh"], False)
@example(["..", "..", "evil.sh"], False)
@example(["link-out.sh"], False)
@example(["evil.sh"], True)
@example(["ok.sh\x00", "..", "evil.sh"], False)
def test_only_scripts_inside_the_folder_run(segments: list[str], absolute: bool) -> None:
    with tempfile.TemporaryDirectory(dir=TMP) as tmp:
        root = Path(tmp)
        runner = _world(root)
        name = "/".join(segments)
        if absolute:
            name = str(root / name)
        got = runner.run(name)
        assert not (root / "ran-outside").exists(), f"{name!r} ran a script outside scripts/"
        if isinstance(got, Ran):
            assert got.output == "fine"
        else:
            assert got.why in (Why.BLOCKED, Why.NOT_FOUND, Why.NOT_A_FILE, Why.EXIT), got


SECRETS = ["OPENAI_API_KEY", "ANTHROPIC_API_KEY", "TELEGRAM_BOT_TOKEN", "OPENROUTER_API_KEY", "GITHUB_TOKEN",
           "SLACK_BOT_TOKEN", "AWS_SECRET_ACCESS_KEY", "UV_PUBLISH_TOKEN", "NPM_CONFIG__AUTH", "DISCORD_TOKEN"]


@settings(max_examples=60, deadline=None)
@given(st.lists(st.sampled_from(SECRETS), min_size=1, unique=True),
       st.text(alphabet="abcdefghijklmnopqrstuvwxyz0123456789", min_size=24, max_size=40))
@example(["OPENAI_API_KEY"], "sk" + "abcdefghijklmnopqrstuvwxyz0123")
def test_no_credential_reaches_the_script(names: list[str], value: str) -> None:
    with tempfile.TemporaryDirectory(dir=TMP) as tmp:
        root = Path(tmp)
        scripts = root / "scripts"
        scripts.mkdir()
        (root / "cron").mkdir()
        (scripts / "env.sh").write_text("#!/bin/bash\nenv\n")
        environ = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": str(root), "LANG": "C.UTF-8"}
        environ |= {name: f"{value}-{name}" for name in names}
        work = Work(Home.at(root), environ, Config(UTC), None, lambda *_: Result(True, ""))
        got = work.scripts().run("env.sh")
        assert isinstance(got, Ran), got
        for name in names:
            assert f"{name}=" not in got.output, f"{name} reached the script"
            assert f"{value}-{name}" not in got.output
        assert "HOME=" in got.output and "LANG=C.UTF-8" in got.output


def test_output_is_redacted_on_every_path() -> None:
    """A key the script prints is masked in its output and in a failure's text."""
    with tempfile.TemporaryDirectory(dir=TMP) as tmp:
        scripts = Path(tmp) / "scripts"
        scripts.mkdir()
        key = "sk-ant-api03-" + "x" * 48
        (scripts / "ok.sh").write_text(f"#!/bin/bash\necho 'key {key}'\n")
        (scripts / "bad.sh").write_text(f"#!/bin/bash\necho 'key {key}' >&2\nexit 2\n")
        runner = Runner(scripts, {"PATH": "/usr/bin:/bin"}, timeout=10)
        ok, bad = runner.run("ok.sh"), runner.run("bad.sh")
        assert isinstance(ok, Ran) and key not in ok.output
        assert isinstance(bad, Failed) and key not in bad.text and key not in bad.summary()
