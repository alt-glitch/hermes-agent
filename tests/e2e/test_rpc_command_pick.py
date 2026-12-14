"""A plugin command that asks (`CommandCall.ask_choice`, plugin API 1.6) through the real server's
`commands.run`: a client that draws pickers gets `main`'s questions one at a time as a `pick` effect and runs
the line again with its answers; a cancel gives the command's own cancel answer; a client that draws none gets
the command's typed listing, as before pickers. The command is the shipped advanced-delegation port's
`/delegation` (main: the mode picker, then next-session/now)."""

from pathlib import Path
from typing import Any

from ruamel.yaml import YAML
from tests.e2e import test_rpc_conversation as conversation

world, stdio = conversation.world, conversation.stdio  # the conversation tests' fixtures, shared

DELEGATION = """\
plugins:
  enabled: [advanced-delegation]
delegation:
  model: helper-model
  backends:
    model_map:
      options:
        - {name: fast, description: Cheap and quick., provider: openrouter, model: google/gemini-3-flash-preview}
        - {name: deep, description: Slow and careful., provider: openrouter, model: anthropic/claude-opus-5}
      default: fast
"""


def _server(world: Any, stdio: Any) -> tuple[Any, Path]:
    home, _log = world([])
    with (home / "config.yaml").open("a") as config:
        config.write(DELEGATION)
    # What `main` installed: the previous plugin's folder, which the shipped port stands in for.
    previous = home / "plugins" / "advanced-delegation"
    previous.mkdir(parents=True)
    (previous / "plugin.yaml").write_text("name: advanced-delegation\nversion: 1.2.1\nkind: standalone\n")
    peer, _ = stdio(None)
    return peer, home


def _ask(peer: Any, request: str, picked: list[str]) -> dict[str, Any]:
    """`/delegation` from a client that draws pickers, with the answers so far."""
    return peer.call("commands.run", {"request": request, "line": "/delegation", "pickers": True, "picked": picked})


def _mode(home: Path) -> object:
    return (YAML(typ="safe").load((home / "config.yaml").read_text())["delegation"]).get("backend")


def test_a_plugin_command_asks_one_question_at_a_time_and_runs_with_the_answers(world: Any, stdio: Any) -> None:
    peer, home = _server(world, stdio)
    first = _ask(peer, "p-1", [])
    pick = first["effect"]
    assert pick["kind"] == "pick" and pick["picked"] == []
    assert pick["title"] == "Delegation mode: Default. Switch to:"
    assert [c["key"] for c in pick["choices"]] == ["default", "model_map"]   # profile routes: nothing set up
    assert pick["choices"][0]["label"] == "Default (current)"
    assert first["output"] == pick["title"]
    second = _ask(peer, "p-2", ["model_map"])
    when = second["effect"]
    assert when["kind"] == "pick" and when["picked"] == ["model_map"]
    assert when["title"] == "Use Model routes from:"
    assert [c["key"] for c in when["choices"]] == ["next", "now"]
    assert _mode(home) is None                                              # nothing saved while asking
    done = _ask(peer, "p-3", ["model_map", "next"])
    assert done["effect"] is None
    assert done["output"].startswith("Delegation mode: Model routes, saved. It takes effect from the next session")
    assert _mode(home) == "model_map"


def test_a_cancelled_question_gets_the_commands_own_answer_and_changes_nothing(world: Any, stdio: Any) -> None:
    peer, home = _server(world, stdio)
    cancelled = _ask(peer, "c-1", ["model_map", ""])
    assert cancelled["effect"] is None
    assert cancelled["output"] == "Delegation mode unchanged: Default."
    listed = _ask(peer, "c-2", [""])
    assert listed["output"].startswith("Delegation mode: Default\n  1. Default")   # its typed listing
    forged = _ask(peer, "c-3", ["no-such-mode"])
    assert forged["output"] == listed["output"]                 # an answer the question did not offer: a cancel
    assert _mode(home) is None


def test_a_client_that_draws_no_picker_gets_the_typed_listing_as_before(world: Any, stdio: Any) -> None:
    peer, home = _server(world, stdio)
    said = peer.call("commands.run", {"request": "n-1", "line": "/delegation"})
    assert said["effect"] is None
    assert said["output"].startswith("Delegation mode: Default\n  1. Default")
    assert said["output"].endswith("(rebuilds its tools once).")
    assert _mode(home) is None
