"""First-time `hermes setup` on a computer where another agent was used: `main` asks "Coming from another agent?"
and installs its `agent-importers` plugin to import (hermes_cli/setup_agent_import.py). That plugin is left out of
this version (operator, 2026-12-13; REASONS), so setup says what it found and that nothing is imported, then goes
on to the usual chooser; the other agent's files are left as they are. The desktop drives the same wizard and never
had the step."""

from pathlib import Path

from hermes.services.migrate.agents import NOT_HERE
from hermes.services.setup.commands import start
from hermes.services.setup.steps import Cancel, Choice, Done, Outcome, Step
from hermes.services.setup.wizard import Request


def _account(tmp_path: Path) -> tuple[Path, Path]:
    account, home = tmp_path / "user", tmp_path / "hermes"
    (account / ".openclaw" / "workspace").mkdir(parents=True)
    (account / ".openclaw" / "openclaw.json").write_text('{"agents": {}}\n')
    home.mkdir()
    return account, home


def _first(home: Path, account: Path, *, cli: bool) -> tuple[Step, Done]:
    wizard = start(home, {"HOME": str(account)}, Request.SETUP, cli=cli)
    step = wizard.now
    assert isinstance(step, Step)
    done = wizard.answer(Cancel())
    assert isinstance(done, Done)
    return step, done


def _tree(root: Path) -> dict[str, bytes | None]:
    return {str(p.relative_to(root)): p.read_bytes() if p.is_file() else None for p in sorted(root.rglob("*"))}


def test_a_terminal_setup_says_what_it_found_is_not_imported_and_goes_on(tmp_path: Path) -> None:
    account, home = _account(tmp_path)
    before = _tree(account)
    step, done = _first(home, account, cli=True)
    said = [line.text.strip() for line in step.said]
    assert "◆ Coming from another agent?" in said
    assert "Found on this computer: OpenClaw (~/.openclaw)." in said
    assert NOT_HERE in said
    assert isinstance(step.ask, Choice) and step.ask.title == "How do you want to power Hermes?"
    assert done.outcome is Outcome.CANCELLED
    assert _tree(account) == before
    assert sorted(p.name for p in home.iterdir()) == []


def test_with_an_importer_this_hermes_can_run_it_names_the_command(tmp_path: Path) -> None:
    account, home = _account(tmp_path)
    (home / "plugins" / "agent-importers").mkdir(parents=True)
    (home / "plugins" / "agent-importers" / "plugin.toml").write_text('name = "agent-importers"\n')
    step, _done = _first(home, account, cli=True)
    said = [line.text.strip() for line in step.said]
    assert "Import it after setup with: hermes migrate openclaw" in said
    assert NOT_HERE not in said


def test_nothing_found_or_the_desktop_driving_shows_no_such_step(tmp_path: Path) -> None:
    account, home = _account(tmp_path)
    desktop, _ = _first(home, account, cli=False)
    bare = tmp_path / "bare"
    bare.mkdir()
    terminal, _ = _first(home, bare, cli=True)
    for step in (desktop, terminal):
        assert not any("another agent" in line.text for line in step.said)
        assert isinstance(step.ask, Choice) and step.ask.title == "How do you want to power Hermes?"
