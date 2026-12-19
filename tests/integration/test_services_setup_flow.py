"""Setup driven as the desktop and the RPC server drive it: `start`, then one `answer` per step, no
terminal. The same answers leave the same files as `main`'s captured terminal run of the same scenario
(`contracts/setup/<scenario>.txt`), and branches another package builds end the step with words, never a
dead end.
"""

import json
import re
from pathlib import Path

from hermes.core.endpoint import provider_id
from hermes.core.secret import Secret
from hermes.services.setup import start
from hermes.services.setup.steps import (
    Answer,
    Cancel,
    Choice,
    Confirmed,
    Done,
    Keyed,
    Masked,
    Note,
    Outcome,
    Picked,
    SignedIn,
    SignIn,
    SignInFailed,
    Step,
    Text,
    Typed,
    YesNo,
)
from hermes.services.setup.wizard import Request

CONTRACTS = Path(__file__).resolve().parents[2] / "contracts" / "setup"
OPENROUTER = 2  # the provider menu's row (main's order)


def _file(scenario: str, name: str) -> str:
    """One file of `main`'s record, with the home path as `<HOME>`."""
    text = (CONTRACTS / f"{scenario}.txt").read_text()
    match = re.search(rf"^=== file {re.escape(name)} ===\n(.*?)(?=^=== |\Z)", text, re.M | re.S)
    assert match, name
    return match.group(1).rstrip("\n") + "\n"


def _run(home: Path, answers: list[Answer], request: Request = Request.SETUP) -> tuple[list[Step], Done]:
    wizard = start(home, {"HOME": str(home / "user")}, request)
    steps: list[Step] = []
    step = wizard.now
    for answer in answers:
        assert isinstance(step, Step), f"ended early: {step}"
        steps.append(step)
        step = wizard.answer(answer)
    assert isinstance(step, Done), f"still asking: {step}"
    return steps, step


def test_own_key_through_the_steps_writes_mains_files(tmp_path: Path) -> None:
    steps, done = _run(tmp_path, [
        Picked(2),  # Use my own API key
        Picked(OPENROUTER),
        Keyed(Secret("sk-or-v1-test")),
        Picked(0),  # the first model
        Picked(2),  # medium
        Picked(1),  # No thanks
    ])
    assert [type(s.ask) for s in steps] == [Choice, Choice, Masked, Choice, Choice, Choice]
    assert steps[0].ask == Choice("How do you want to power Hermes?", steps[0].ask.options)
    assert done.outcome is Outcome.COMPLETED and done.code == 0
    assert (tmp_path / "config.yaml").read_text() == _file("first-own-openrouter", "config.yaml")
    assert (tmp_path / ".env").read_text() == _file("first-own-openrouter", ".env")
    auth = json.loads((tmp_path / "auth.json").read_text())
    assert auth["active_provider"] is None
    assert "sk-or-v1-test" not in (tmp_path / "config.yaml").read_text()


def test_a_said_line_never_holds_the_key(tmp_path: Path) -> None:
    steps, done = _run(tmp_path, [Picked(2), Picked(OPENROUTER), Keyed(Secret("sk-or-v1-secret")), Picked(0),
                                  Picked(2), Picked(1)])
    said = [line.text for step in steps for line in step.said] + [line.text for line in done.said]
    assert not any("sk-or-v1-secret" in text for text in said)


def test_esc_at_the_chooser_writes_nothing(tmp_path: Path) -> None:
    _steps, done = _run(tmp_path, [Cancel()])
    assert done.outcome is Outcome.CANCELLED
    assert [line.text for line in done.said][-1].strip() == "Setup cancelled. Remaining sections were not changed."
    assert sorted(p.name for p in tmp_path.iterdir()) == []


def test_a_failed_free_tier_claim_says_why_and_offers_another_way(tmp_path: Path) -> None:
    wizard = start(tmp_path, {}, Request.SETUP)
    step = wizard.answer(Picked(0))
    assert isinstance(step, Step) and isinstance(step.ask, SignIn) and step.ask.welcome
    assert step.ask.provider == provider_id("nous")
    step = wizard.answer(SignInFailed(step.ask.provider, ("Service unavailable.",)))
    assert isinstance(step, Step) and isinstance(step.ask, Choice)
    assert step.ask.title == "Set up a model another way:"
    assert any(line.text == "⚠ Service unavailable." for line in step.said)
    assert not list(tmp_path.iterdir())


def test_portal_is_a_sign_in_step_the_client_runs(tmp_path: Path) -> None:
    """The chooser's Nous Portal is a `SignIn` step: a client that signed in answers `SignedIn` and picks a
    Nous model; one whose sign-in failed answers `SignInFailed` and the walk goes on, as `main`'s does."""
    for answer, routed in ((SignedIn(provider_id("nous")), True), (SignInFailed(provider_id("nous"), ("x",)), False)):
        home = tmp_path / str(routed)
        wizard = start(home, {}, Request.SETUP)
        step = wizard.answer(Picked(1))
        assert isinstance(step, Step) and isinstance(step.ask, SignIn) and step.ask.command == "hermes portal"
        step = wizard.answer(answer)
        while isinstance(step, Step):
            step = wizard.answer(Picked(0) if isinstance(step.ask, Choice) else Typed(""))
        assert step.outcome is Outcome.COMPLETED
        config = (home / "config.yaml").read_text()
        assert ("provider: nous" in config) is routed


def test_terminal_section_ssh_through_the_steps(tmp_path: Path) -> None:
    wizard = start(tmp_path, {"HOME": "/home/u", "USER": "u"}, Request.SECTION_TERMINAL)
    step = wizard.now
    asked: list[type] = []
    for answer in (Picked(3), Typed("box.example"), Typed("me"), Typed("2222"), Typed(""), Confirmed(False)):
        assert isinstance(step, Step)
        asked.append(type(step.ask))
        step = wizard.answer(answer)
    assert asked == [Choice, Text, Text, Text, Text, YesNo]
    assert isinstance(step, Done) and step.outcome is Outcome.COMPLETED
    env = (tmp_path / ".env").read_text().splitlines()
    assert "TERMINAL_SSH_HOST=box.example" in env and "TERMINAL_SSH_PORT=2222" in env
    assert "backend: ssh" in (tmp_path / "config.yaml").read_text()


def test_without_a_terminal_only_guidance(tmp_path: Path) -> None:
    wizard = start(tmp_path, {}, Request.SETUP, interactive=False)
    assert isinstance(wizard.now, Done) and wizard.now.outcome is Outcome.REFUSED and wizard.now.code == 0
    assert not (tmp_path / "config.yaml").exists()


LUMEN = """\
[plugin]
id = "lumen"
name = "Lumen"
version = "1.0.0"
api = "1.1"

[[provider]]
id = "lumen"
label = "Lumen Cloud"
wire = "chat"
base_url = "https://api.lumen.example/v1"
key_env = "LUMEN_API_KEY"
models = ["lumen-large", "lumen-small"]

[[provider]]
id = "lumen-login"
label = "Lumen Login"
wire = "chat"
base_url = "https://login.lumen.example/v1"
sign_in = "lumen:sign_in"
"""


def test_hermes_model_lists_a_plugin_provider_and_routes_to_it(tmp_path: Path) -> None:
    """`hermes model` offers the profile's enabled plugin providers after `main`'s rows: a keyed one takes its
    key and one of its models; one that signs in names `hermes auth add <id>` and opens the menu again."""
    folder = tmp_path / "plugins" / "lumen"
    folder.mkdir(parents=True)
    (folder / "plugin.toml").write_text(LUMEN)
    (tmp_path / "config.yaml").write_text("plugins:\n  enabled: [lumen]\n")
    wizard = start(tmp_path, {}, Request.MODEL)
    step = wizard.now
    assert isinstance(step, Step) and isinstance(step.ask, Choice)
    labels = step.ask.options
    keyed, login = labels.index("Lumen Cloud (plugin)"), labels.index("Lumen Login (plugin)")
    assert login == keyed + 1 and labels[-1] == "Leave unchanged"
    step = wizard.answer(Picked(login))
    assert isinstance(step, Step) and isinstance(step.ask, Note)
    assert "`hermes auth add lumen-login`" in " ".join(line.text for line in step.said)
    step = wizard.answer(Typed(""))
    assert isinstance(step, Step) and isinstance(step.ask, Choice)  # the provider menu again
    for answer in (Picked(keyed), Keyed(Secret("sk-lumen-1")), Picked(1), Picked(2)):
        assert isinstance(step, Step)
        step = wizard.answer(answer)
    assert isinstance(step, Done) and step.outcome is Outcome.COMPLETED
    config = (tmp_path / "config.yaml").read_text()
    assert "default: lumen-small" in config and "provider: lumen" in config and "sk-lumen-1" not in config
    assert "LUMEN_API_KEY=sk-lumen-1" in (tmp_path / ".env").read_text().splitlines()


TIERED = """\
[plugin]
id = "tiered"
name = "Tiered"
version = "1.0.0"
api = "1.6"

[[provider]]
id = "tiered"
label = "Tiered Cloud"
transport = "tiered:stream"
keys = ["TIERED_KEY", "TIERED_OTHER_KEY"]
check_key = "tiered:check_key"
models = ["tiered-large"]
"""

TIERED_CODE = """\
from hermes_plugin.provider import KeyCheck


def stream(call):
    yield {"choices": [{"index": 0, "delta": {"content": "x"}, "finish_reason": "stop"}]}


def check_key(key, plugin):
    if key.startswith("free-"):
        return KeyCheck(ok=False, lines=("  This key is on the free tier.",
                                         "Not saving Tiered as the default provider."))
    return KeyCheck(ok=True, lines=("  Tier check: paid",))
"""


def test_a_plugin_providers_key_check_can_refuse_the_key(tmp_path: Path) -> None:
    """(1.6) `[[provider]] check_key` runs on the key the person gives (`main`'s `validate_setup_api_key`: the
    google plugin refused a free-tier Gemini key there); a refusal saves no route, an accepted key goes on."""
    said: dict[str, list[str]] = {}
    for key in ("free-123", "paid-456"):
        home = tmp_path / key
        folder = home / "plugins" / "tiered"
        folder.mkdir(parents=True)
        (folder / "plugin.toml").write_text(TIERED)
        (folder / "tiered.py").write_text(TIERED_CODE)
        (home / "config.yaml").write_text("plugins:\n  enabled: [tiered]\n")
        wizard = start(home, {}, Request.MODEL)
        step = wizard.now
        assert isinstance(step, Step) and isinstance(step.ask, Choice)
        step = wizard.answer(Picked(step.ask.options.index("Tiered Cloud (plugin)")))
        assert isinstance(step, Step)
        step = wizard.answer(Keyed(Secret(key)))
        said[key] = [line.text for line in step.said]
        if key.startswith("free-"):
            assert isinstance(step, Done) and "provider: tiered" not in (home / "config.yaml").read_text()
        else:
            assert isinstance(step, Step) and isinstance(step.ask, Choice)   # on to the model menu
    assert said["free-123"][-2:] == ["  This key is on the free tier.", "Not saving Tiered as the default provider."]
    assert "  Tier check: paid" in said["paid-456"]


LEVELED = TIERED.replace('models = ["tiered-large"]\n', 'models = ["tiered-large", "tiered-small", "tiered-fixed", '
                         '"tiered-other"]\nefforts = { "tiered-large" = ["low", "high", "xhigh"], '
                         '"tiered-small" = ["minimal", "low"], "tiered-fixed" = [] }\n')


def test_a_plugin_providers_levels_per_model_are_what_the_effort_step_offers(tmp_path: Path) -> None:
    """(1.6) `[[provider]] efforts`: `hermes model` offers exactly a listed model's levels (main's
    `setup_reasoning_efforts`, google-ai-ultra's thinking levels), skips the step for a model listed with none, and
    offers the whole ladder for a model not listed."""
    offered: dict[str, tuple[str, ...] | None] = {}
    for model in ("tiered-large", "tiered-small", "tiered-fixed", "tiered-other"):
        home = tmp_path / model
        folder = home / "plugins" / "tiered"
        folder.mkdir(parents=True)
        (folder / "plugin.toml").write_text(LEVELED)
        (folder / "tiered.py").write_text(TIERED_CODE)
        (home / "config.yaml").write_text("plugins:\n  enabled: [tiered]\n")
        wizard = start(home, {}, Request.MODEL)
        step = wizard.now
        assert isinstance(step, Step) and isinstance(step.ask, Choice)
        step = wizard.answer(Picked(step.ask.options.index("Tiered Cloud (plugin)")))
        step = wizard.answer(Keyed(Secret("paid-1")))
        assert isinstance(step, Step) and isinstance(step.ask, Choice)
        step = wizard.answer(Picked(step.ask.options.index(model)))
        offered[model] = step.ask.options[:-2] if isinstance(step, Step) and isinstance(step.ask, Choice) else None
        assert "provider: tiered" in (home / "config.yaml").read_text()
    ladder = ("minimal", "low", "medium", "high", "xhigh", "max", "ultra")
    assert offered == {"tiered-large": ("low", "high", "xhigh"), "tiered-small": ("minimal", "low"),
                       "tiered-fixed": None, "tiered-other": ladder}
