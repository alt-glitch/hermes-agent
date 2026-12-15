"""A chat's `/update` followed in the chat, against `main`'s gateway (gateway/run_notifications_update.py).

`/update` leaves a marker naming the chat (`.update_pending.json`) and the update writes its output and exit status
to `.update_output.txt` and `.update_exit_code` in the home. The update restarts the gateway, so the gateway that
starts next finds them: with the exit status it sends the summary (success with the output's tail, or the
failure with its last lines); without it, it follows the update, streaming its output, and says how it ended.
Each side is its real gateway process on the Telegram stand-in (the harness of `test_slash_gateway_vs_main.py`),
started on a home holding those files; what the chat shows is compared as Telegram shows it.
"""

import json
from datetime import datetime

import pytest
from main_tree import requires_main
from test_slash_gateway_vs_main import USER, Chat, started
from tests.integration.waiting import until

pytestmark = [requires_main, pytest.mark.platforms("posix")]

MARKERS = (".update_pending.json", ".update_pending.claimed.json", ".update_output.txt", ".update_exit_code")


def _pending() -> str:
    return json.dumps({"platform": "telegram", "chat_id": str(USER), "chat_type": "dm", "user_id": str(USER),
                       "session_key": f"agent:main:telegram:dm:{USER}", "timestamp": datetime.now().isoformat()})


def _left(chat: Chat) -> list[str]:
    return [name for name in MARKERS if (chat.home / name).exists()]


@pytest.fixture(scope="module")
def shown(tmp_path_factory: pytest.TempPathFactory) -> dict[str, dict[bool, tuple[list[str], list[str]]]]:
    """run -> main? -> (what the chat showed, the marker files left)."""
    root = tmp_path_factory.mktemp("gateway-update-watch")
    out: dict[str, dict[bool, tuple[list[str], list[str]]]] = {"ended": {}, "failed": {}, "running": {}}
    ends = {"ended": ("Already up to date.\nRestarting gateways...\n", "0"),
            "failed": ("Updating 1a2b..3c4d\nerror: Your local changes would be overwritten by merge\n", "1")}
    for main in (True, False):
        for run, (output, code) in ends.items():
            with started(root / run / ("main" if main else "new")) as start:
                chat = start(main, files={".update_pending.json": _pending(), ".update_output.txt": output,
                                          ".update_exit_code": code})
                until(lambda c=chat: c.shown(), timeout=120, why="no update notice")
                until(lambda c=chat: not _left(c), timeout=60, why="the update markers were kept")
                out[run][main] = (chat.shown(), _left(chat))
        with started(root / "running" / ("main" if main else "new")) as start:
            chat = start(main, files={".update_pending.json": _pending(), ".update_output.txt": "Fetching origin\n"})
            until(lambda c=chat: c.shown(), timeout=120, why="the update's output was not streamed")
            (chat.home / ".update_exit_code").write_text("0", encoding="utf-8")
            until(lambda c=chat: len(c.shown()) >= 2, timeout=120, why="no word of the update's end")
            until(lambda c=chat: not _left(c), timeout=60, why="the update markers were kept")
            out["running"][main] = (chat.shown(), _left(chat))
    return out


def test_a_finished_update_is_summed_up_after_the_restart_as_main(shown: dict) -> None:
    theirs, ours = shown["ended"][True], shown["ended"][False]
    assert theirs[0][0].startswith("✅ Hermes update finished successfully.") and "Already up to date." in theirs[0][0]
    assert ours == theirs


def test_a_failed_update_says_so_with_its_last_lines_as_main(shown: dict) -> None:
    theirs, ours = shown["failed"][True], shown["failed"][False]
    assert theirs[0][0].startswith("❌ Hermes update failed") and "Last lines:" in theirs[0][0]
    assert ours == theirs


def test_a_running_update_is_streamed_then_its_end_said_as_main(shown: dict) -> None:
    theirs, ours = shown["running"][True], shown["running"][False]
    assert theirs[0] == ["Fetching origin", "✅ Hermes update finished."]
    assert ours == theirs
