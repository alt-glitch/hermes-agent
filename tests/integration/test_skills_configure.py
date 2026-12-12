"""Run the real CLI checklist in a PTY, including cancel and a concurrent profile edit."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

from hermes.core.config.store import ConfigStore

HERMES = str(Path(sys.executable).with_name("hermes"))


def _environment(home: Path) -> dict[str, str]:
    return {**os.environ, "HERMES_HOME": str(home), "HERMES_BUNDLED_SKILLS": str(home / "empty"),
            "TERMINAL_CWD": str(home), "TERM": "xterm-256color"}


def _prepare(home: Path) -> ConfigStore:
    for name in ("day-log", "trip-log", "hermes-agent"):
        path = home / "skills" / "travel" / name
        path.mkdir(parents=True)
        (path / "SKILL.md").write_text(f"---\nname: {name}\ndescription: Travel log\n---\nWrite a story.\n")
    return ConfigStore(home)


def test_config_needs_a_terminal(tmp_path: Path) -> None:
    result = subprocess.run([HERMES, "skills", "config"], env=_environment(tmp_path), cwd=tmp_path, input="1\n2\n",
                            text=True, capture_output=True, check=False, timeout=10)
    assert result.returncode == 1 and "requires an interactive terminal" in result.stderr
    assert not (tmp_path / "config.yaml").exists()


@pytest.mark.skipif(os.name != "posix", reason="The PTY driver uses termios.")
def test_platform_categories_preserve_global_disables_and_unrelated_edits(tmp_path: Path) -> None:
    from tests.e2e.repl_pty import Terminal

    store = _prepare(tmp_path)
    store.set(("skills", "disabled"), ["day-log"])
    path = ("skills", "platform_disabled", "telegram")
    store.set(path, ["other"])
    with Terminal.spawn([HERMES, "skills", "config"], env=_environment(tmp_path), cwd=tmp_path) as term:
        term.wait_text("Configure skills for:")
        term.type("3\r")
        term.wait_text("Toggle by category")
        term.type("2\r")
        term.wait_text("travel (1 skills)")
        store.set(path, ["other", "new"])
        term.type(" ")
        term.wait_text("[ ] travel")
        term.press("enter")
        assert term.wait_exit(10) == 0
    assert store.user()["skills"] == {"disabled": ["day-log"],
                                      "platform_disabled": {"telegram": ["new", "other", "trip-log"]}}


@pytest.mark.skipif(os.name != "posix", reason="The PTY driver uses termios.")
def test_skill_picker_cancel_then_confirm_global_selection(tmp_path: Path) -> None:
    from tests.e2e.repl_pty import Terminal

    store = _prepare(tmp_path)
    for cancel in (True, False):
        with Terminal.spawn([HERMES, "skills", "config"], env=_environment(tmp_path), cwd=tmp_path) as term:
            term.wait_text("Configure skills for:")
            term.press("enter")
            term.wait_text("Toggle individual skills")
            term.press("enter")
            term.wait_text("day-log")
            assert "hermes-agent" not in term.transcript()
            term.type(" ")
            term.wait_text("[ ] day-log")
            term.type("q" if cancel else "\r")
            assert term.wait_exit(10) == 0
        if cancel:
            assert not (tmp_path / "config.yaml").exists()
    assert store.user()["skills"] == {"disabled": ["day-log"]}


def test_numbered_checklist_can_toggle_multiple_rows(monkeypatch: pytest.MonkeyPatch) -> None:
    from hermes.services.setup.menu import Choice

    monkeypatch.setattr("builtins.input", lambda _: "1,3")
    menu = Choice("Choose", ["A", "B", "C"], multi=True, chosen={0, 1})
    assert menu._numbered() == 0
    assert menu.chosen == {1, 2}
