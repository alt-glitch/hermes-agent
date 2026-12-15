"""The emergency stop (`hermes pause`) in a Telegram chat, against `main`'s gateway.

`main` (`gateway/run_inbound.py` `_hm_estop_gate`, `agent/estop.py`): while `<home>/ESTOP` exists a message
that would start a new turn is answered with the paused notice (its reason, "run `hermes resume`"), the
model is not asked and nothing is stored. Work already running is never stopped: a turn running when the
pause lands finishes; a message sent to it then is taken by the busy mode (a redirect or a steer joins the
running work; a queued one is held when its own turn would start); the commands `main`'s table knows are
answered; `/retry` is refused before it rewinds anything (c4199a773a). A name the table does not know (a
skill, a typo) is a turn and is held. Removing the sentinel lets the next message run, and the turn `/retry`
was refused for is still there to retry.

Each side is its real gateway with the Telegram stand-in and the fake model (the harness of
`test_slash_gateway_vs_main.py`); the sentinel is written and removed as `hermes pause` / `hermes resume` do.
Both homes have seen `main`'s one-time busy tip and profile offer (`onboarding.seen`): the rewrite has neither
yet (plans/gateway-v1.md), and the tip is not what this compares. `main`'s Telegram follow-up grace window
(`HERMES_TELEGRAM_FOLLOWUP_GRACE_SECONDS`) is off for the same reason.
"""

import json
import threading
from pathlib import Path

import pytest
from main_tree import requires_main
from test_slash_gateway_vs_main import USER, Chat, started
from tests.integration.waiting import until

pytestmark = [requires_main, pytest.mark.platforms("posix")]

NOTICE = "⏸️ Hermes is paused (maintenance). New work is on hold; run hermes resume to pick things back up."  # as shown
SEEN = {"onboarding": {"seen": {"busy_input_prompt": True, "profile_build_offered": True}}}
NOTE = "\n\n[System note: This is the user's very first message ever."   # main's first-contact note (not built)

Shown = list[tuple[str, list[str]]]


def _engage(home: Path) -> None:
    body = {"engaged_at": "2026-12-13T00:00:00+00:00", "reason": "maintenance"}
    (home / "ESTOP").write_text(json.dumps(body, indent=2) + "\n", encoding="utf-8")


def _status(text: str) -> bool:
    return "Agent Running" in text


def _since(chat: Chat, before: int) -> list[str]:
    """What the chat showed from *before* on, once its work is over, but for `idle`'s `/status` answers."""
    until(lambda: any(not _status(text) for text in chat.shown()[before:]), timeout=120,
          why="the chat showed nothing")
    chat.idle()
    return [text for text in chat.shown()[before:] if not _status(text)]


def _step(chat: Chat, text: str) -> list[str]:
    """*text* from the user and what the chat showed for it (`main` batches a text for a moment, so its answer
    can follow a `/status` sent after it)."""
    before = len(chat.shown())
    chat.standin.user_says(text, chat=USER, user=USER)
    return _since(chat, before)


def _conversation(chat: Chat, release: threading.Event, mode: str) -> Shown:
    """A turn held open in the model; the pause lands; a follow-up reaches the running turn; the turn is let
    go (unless the follow-up redirected it). A redirect or a steer is acknowledged, so the turn is let go once it was; a queued follow-up is not,
    and is let go once the gateway fetched it: whether it is queued then or arrives after the turn, it is
    held, so either way the chat shows the same."""
    before = len(chat.shown())
    chat.standin.user_says("first", chat=USER, user=USER)
    until(lambda: len(chat.asked()) == 1, timeout=120, why="the first turn never reached the model")
    _engage(chat.home)
    if mode == "queue":
        chat.standin.user_says("second", chat=USER, user=USER)
        until(lambda: any(u.get("message", {}).get("text") == "second" for u in chat.standin.delivered),
              timeout=120, why="the gateway never fetched the follow-up")
    else:
        chat.say("second")
    if mode != "interrupt":   # a redirect abandons the held call; letting it go would only race main's retry of it
        release.set()
    else:
        # The redirect's answer belongs to this step: under load `main` shows it after its /status already
        # reads idle, and the next step would collect it (seen as ['Second answer.', NOTICE] vs [NOTICE]).
        until(lambda: "Second answer." in chat.shown()[before:], timeout=120,
              why="the redirected turn never answered")
    shown: Shown = [("first, second", _since(chat, before))]
    shown += [(text, _step(chat, text)) for text in ("hello", "/whoami", "/not-a-command", "/systematic-debugging",
                                                      "/retry")]
    (chat.home / "ESTOP").unlink()
    return shown + [(text, _step(chat, text)) for text in ("/retry", "and now")]


@pytest.fixture(scope="module", params=["queue", "interrupt", "steer"])
def sides(request: pytest.FixtureRequest,
          tmp_path_factory: pytest.TempPathFactory) -> dict[bool, tuple[Shown, list[str]]]:
    root = tmp_path_factory.mktemp(f"gateway-pause-{request.param}")
    out: dict[bool, tuple[Shown, list[str]]] = {}
    for main in (True, False):
        release = threading.Event()
        script = [{"text": "First answer.", "until": release}, {"text": "Second answer."},
                  {"text": "Retried answer."}, {"text": "After resume."}]
        with started(root / ("main" if main else "new")) as start:
            chat = start(main, script, {"display": {"busy_input_mode": request.param}, **SEEN},
                         environ={"HERMES_TELEGRAM_FOLLOWUP_GRACE_SECONDS": "0"})
            try:
                out[main] = (_conversation(chat, release, request.param), chat.asked())
            finally:
                release.set()
    (root / "shown.json").write_text(json.dumps({"main": out[True][0], "rewrite": out[False][0]}, indent=1,
                                                ensure_ascii=False))
    return out


def _unordered_first(shown: Shown) -> Shown:
    return [(shown[0][0], sorted(shown[0][1])), *shown[1:]]


def test_a_paused_chat_answers_as_mains(request: pytest.FixtureRequest,
                                       sides: dict[bool, tuple[Shown, list[str]]]) -> None:
    theirs, ours = sides[True][0], sides[False][0]
    assert dict(theirs)["hello"] == [NOTICE]
    if request.node.callspec.params["sides"] == "queue":
        # The queued follow-up is held as its turn would start, which in `main` races the delivery of the
        # first answer (seen both ways round): the first step is compared without its order.
        theirs, ours = _unordered_first(theirs), _unordered_first(ours)
    assert ours == theirs


HELD = ("hello", "/not-a-command", "/systematic-debugging")


def test_the_model_is_asked_only_for_running_work_and_after_resume(
        sides: dict[bool, tuple[Shown, list[str]]]) -> None:
    """As many turns reach the model as in `main`, none for a message the pause held, and the last for the
    message after `hermes resume`. (What each turn's prompt carries besides the user's words differs for
    reasons of their own: `main`'s first-contact note and its redirect and steer wrappers.)"""
    theirs, ours = sides[True][1], sides[False][1]
    assert len(ours) == len(theirs)
    for asked in (theirs, ours):
        assert not [text for text in asked if any(text.startswith(word) for word in HELD)]
        assert asked[-1] == "and now"
