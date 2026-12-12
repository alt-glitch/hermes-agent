"""Only a person's first-run choice can claim a trial. All Portal replies here are scripted."""

import json
import os
import stat
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

import pytest

from hermes.core import platform
from hermes.model.credentials.login import free_tier
from hermes.model.credentials.oauth import TokenReply, TokenRequest
from hermes.services.setup import commands, install, locations, terminal, welcome
from hermes.services.setup.steps import Choice, Picked, Step
from hermes.store import MessageRecord, SessionRecord, SessionStore, open_state


@pytest.fixture
def account(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    monkeypatch.setattr(sys, "stdin", SimpleNamespace(isatty=lambda: True))
    monkeypatch.setattr(platform, "is_container", lambda: False)
    monkeypatch.setattr(locations, "SYSTEM_UNITS", tmp_path / "system")
    monkeypatch.setattr(locations, "_registry_home", lambda: "")
    monkeypatch.setattr(welcome, "transport", lambda: pytest.fail("unexpected activation"))
    (tmp_path / "account").mkdir()
    (tmp_path / "home").mkdir()
    return {"HOME": str(tmp_path / "account"), "USERPROFILE": str(tmp_path / "account"),
            "HERMES_PORTAL_BASE_URL": "http://127.0.0.1:9"}


def _created(request: TokenRequest) -> TokenReply:
    assert request.url == "http://127.0.0.1:9/api/anonymous/create"
    assert json.loads(request.body) == {}
    return TokenReply(201, b'{"token":"anon_synthetic","idle_ttl_days":30}')


def test_only_choosing_free_mints_and_the_primer_names_the_model(
        tmp_path: Path, account: dict[str, str], monkeypatch: pytest.MonkeyPatch) -> None:
    home = tmp_path / "home"
    wizard = commands.start(home, account, cli=True)
    assert isinstance(wizard.now, Step) and isinstance(wizard.now.ask, Choice)
    assert wizard.now.ask.options[0].startswith("Free, start now")
    assert not list(home.iterdir())
    chosen: list[str] = []
    output: list[str] = []

    def answer(step: Step) -> Picked:
        assert isinstance(step.ask, Choice)
        chosen.append(step.ask.title)
        return Picked(0 if len(chosen) == 1 else 1)

    def create(request: TokenRequest) -> TokenReply:
        assert chosen == ["How do you want to power Hermes?"]
        return _created(request)

    monkeypatch.setattr(welcome, "transport", lambda: create)
    monkeypatch.setattr(terminal, "answer", answer)
    result = terminal.run(wizard, commands.terminal_sign_in(home, account), write=output.append)
    assert chosen == ["How do you want to power Hermes?", "Help improve Hermes?"]
    assert result.code == 0
    assert "✓ Free tier ready: nous/welcome. No account or API key needed." in "".join(output)
    assert "✓ Hermes is ready. Model: nous/welcome (free)" in "".join(output)
    assert "anon_synthetic" not in "".join(output) + (home / "config.yaml").read_text()
    state = json.loads((home / "auth.json").read_text())["providers"]["nous"]
    assert free_tier.free_inference_active(state, {})
    assert state["anon_token"] == "anon_synthetic"
    assert json.loads((home / "shared/nous_auth.json").read_text())["welcome_claim"] is True
    assert json.loads(install.markers(account)[0].read_text()) == {}
    if os.name == "posix":
        for path in (home / "auth.json", home / "shared/nous_auth.json", install.markers(account)[0]):
            assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert not welcome.eligible(home, account)


@pytest.mark.parametrize("case", ["piped", "ci", "container", "spawned", "key", "named", "disabled",
                                  "other", "marker", "profile", "onboarded", "login", "shared", "damaged"])
def test_existing_or_unattended_installations_never_offer_or_claim(
        case: str, tmp_path: Path, account: dict[str, str], monkeypatch: pytest.MonkeyPatch) -> None:
    home = tmp_path / "home"
    if case == "piped":
        monkeypatch.setattr(sys, "stdin", SimpleNamespace(isatty=lambda: False))
    if case == "ci":
        account["CI"] = "1"
    if case == "container":
        monkeypatch.setattr(platform, "is_container", lambda: True)
    if case == "spawned":
        account["HERMES_NONINTERACTIVE"] = "yes"
    if case == "key":
        account["OPENAI_API_KEY"] = "synthetic"
    if case == "named":
        home = home / "profiles/desk"
        home.mkdir(parents=True)
    cases = {
        "disabled": (home / "config.yaml", "nous: {guest: false}"),
        "other": (Path(account["HOME"]) / ".hermes/.env", "OPENROUTER_API_KEY=synthetic"),
        "marker": (install.markers(account)[0], "{}"),
        "profile": (home / "profiles/desk/config.yaml", "agent: {}"),
        "onboarded": (home / "config.yaml", "onboarding: {run: false}"),
        "login": (home / "auth.json", '{"providers":{"nous":{"auth_method":"anonymous"}}}'),
        "shared": (home / "shared/nous_auth.json", '{"refresh_token":"synthetic"}'),
        "damaged": (home / "auth.json", "{"),
    }
    if case in cases:
        file, data = cases[case]
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(data)
    before = {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}
    assert welcome.claim(home, account) == welcome.UNAVAILABLE
    assert {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()} == before
    # Entering the wizard itself makes a pre-setup backup of an existing config.
    wizard = commands.start(home, account, cli=True)
    assert isinstance(wizard.now, Step) and isinstance(wizard.now.ask, Choice)
    assert not any("Free, start now" in row for row in wizard.now.ask.options)


def test_prior_chat_in_another_channel_blocks_a_trial_without_writing_there(
        tmp_path: Path, account: dict[str, str]) -> None:
    other = Path(account["HOME"]) / ".hermes-canary"
    other.mkdir()
    home = tmp_path / "home"
    with closing(open_state(other)) as db:
        assert welcome.eligible(home, account)
        SessionStore(db).create(SessionRecord("id", "cli", "test", 1, None, "default", None, "", "", "", ""),
                                MessageRecord("user", "hello", 1))
    before = {p: p.read_bytes() for p in other.iterdir() if p.is_file()}
    assert not welcome.eligible(home, account)
    assert {p: p.read_bytes() for p in other.iterdir() if p.is_file()} == before


def test_two_installations_can_claim_only_once(
        tmp_path: Path, account: dict[str, str], monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[str] = []

    def post(request: TokenRequest) -> TokenReply:
        seen.append(request.url)
        return _created(request)

    monkeypatch.setattr(welcome, "transport", lambda: post)
    homes = (tmp_path / "home", tmp_path / "another")
    homes[1].mkdir()
    with ThreadPoolExecutor(max_workers=2) as pool:
        answers = list(pool.map(lambda path: welcome.claim(path, account), homes))
    assert answers.count(None) == answers.count(welcome.UNAVAILABLE) == 1
    assert len(seen) == 1
    assert sum((path / "auth.json").exists() for path in homes) == 1
    assert not any(welcome.eligible(home, account) for home in homes)


def test_failed_claim_leaves_the_trial_available_and_does_not_show_portal_payload(
        tmp_path: Path, account: dict[str, str], monkeypatch: pytest.MonkeyPatch) -> None:
    home = tmp_path / "home"
    monkeypatch.setattr(welcome, "transport", lambda: lambda _: TokenReply(503, b'{"message":"synthetic-secret"}'))
    assert welcome.claim(home, account) == free_tier.words(free_tier.SERVER_ERROR)
    assert not (home / "auth.json").exists()
    assert not install.markers(account)[0].exists()
    assert welcome.eligible(home, account)

@pytest.mark.parametrize("shared", [False, True])
def test_interrupted_claim_consumes_the_existing_reservation(
        tmp_path: Path, account: dict[str, str], shared: bool) -> None:
    home = tmp_path / "home"
    marker = install.markers(account)[0]
    marker.parent.mkdir(parents=True)
    marker.write_text('{"trial":"reserved"}')
    assert welcome.eligible(home, account)
    state = {"auth_method": "anonymous", "anon_token": "anon_scripted", "welcome_claim": True}
    target = home / ("shared/nous_auth.json" if shared else "auth.json")
    target.parent.mkdir(exist_ok=True)
    target.write_text(json.dumps(state if shared else {"providers": {"nous": state}}))
    assert not welcome.eligible(home, account)
    assert json.loads(marker.read_text()) == {}
    target.unlink()
    assert not welcome.eligible(home, account)


def test_auto_provider_is_not_a_pin(tmp_path: Path, account: dict[str, str]) -> None:
    home = tmp_path / "home"
    (home / "config.yaml").write_text("model: {provider: auto}\n")
    assert welcome.eligible(home, account)
