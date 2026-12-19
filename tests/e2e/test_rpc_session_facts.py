"""What a client draws besides the transcript, through the real server and `fake_provider.py`:
the tools a conversation is sent (before its first message and after), the skills a fresh home
lists, the title `main` gives a conversation (derived at once, the model's after the answer), the
stored system prompt's size, the reasoning kept on a stored reply, and a failed turn's text in
`main`'s words. Compared with what `main`'s terminal UI shows (`contracts/tui/`)."""

import json
from pathlib import Path
from typing import Any

from tests.e2e import test_rpc_conversation as conversation

TOOL_TURN = conversation.TOOL_TURN
world, stdio = conversation.world, conversation.stdio  # the conversation tests' fixtures, shared

# main's panel in this home: 20 tools in 12 toolsets (contracts/tui/start/02-ready.txt and the
# toolsets the TUI judge saw main list), 39 skills in 10 categories.
MAIN_TOOLSETS = {"browser-use": ["browser_exec"], "clarify": ["clarify"], "code_execution": ["execute_code"],
                 "connections": ["manage_connections"], "delegation": ["delegate_task"],
                 "file": ["patch", "read_file", "search_files", "write_file"], "memory": ["memory"],
                 "other": ["tool_call", "tool_describe", "tool_search"]}


def stored_prompt(home: Path, session: str) -> str:
    import sqlite3

    with sqlite3.connect(home / "state.db") as conn:
        return conn.execute("SELECT COALESCE(p.prompt, s.system_prompt) FROM sessions s LEFT JOIN system_prompts p"
                            " ON p.hash = s.system_prompt_hash WHERE s.id = ?", (session,)).fetchone()[0]


def test_a_new_conversation_is_described_before_its_first_message_and_titled_after_it(stdio: Any) -> None:
    peer, log = stdio(TOOL_TURN)
    create = {"source": "tui", "cwd": str(Path(log).parent / "home")}
    info = peer.call("session.info", {"session": "chat-1", "create": create})
    groups = {group["toolset"]: sorted(group["tools"]) for group in info["tools"]}
    assert {name: groups.get(name) for name in MAIN_TOOLSETS} == MAIN_TOOLSETS
    assert sum(len(tools) for tools in groups.values()) == 20 and len(groups) == 12
    assert info["model"] == "fake-model" and info["context_window"] == 256_000
    skills = [s for s in peer.call("skills.list")["skills"] if s["enabled"] and s["available"]]
    assert (len(skills), len({s["category"] for s in skills})) == (39, 10)

    peer.call("session.follow", {"session": "chat-1"})
    peer.call("turn.send", {"session": "chat-1", "request": "r1", "text": "Run echo.", "create": create})
    usage = peer.until("turn.finished")["event"]["usage"]
    assert usage["api_calls"] == 2 and 0 < usage["model_seconds"] < 30
    # Ten input tokens and five output tokens per call. The context display counts the first
    # reading plus the tool result and final reply, separately from the two billed calls.
    assert (usage["input_tokens"], usage["output_tokens"]) == (20, 10)
    assert usage["context_tokens"] == 85
    # The newest request's whole prompt as the provider counted it (main's last_prompt_tokens, a chat footer's
    # reading; gateway's 19-12 ask): ten here, not the agent's reading after the reply.
    assert usage["prompt_tokens"] == 10
    titled = peer.until("session.updated", timeout=30, since=0)["event"]["session"]
    # With the turn's end (the derived title, unless the model's has landed already).
    assert titled["title"] in ("Run echo.", "Fake title") and titled["system_prompt_chars"] is not None
    kinds = [e["event"]["kind"] for e in peer.events]
    assert kinds.index("session.updated") > kinds.index("turn.finished")
    assert titled["system_prompt_chars"] == len(stored_prompt(Path(create["cwd"]), "chat-1"))
    peer.pump(lambda: any(e["event"]["kind"] == "session.updated" and e["event"]["session"]["title"] == "Fake title"
                          for e in peer.events))
    assert peer.call("sessions.get", {"session": "chat-1"})["title"] == "Fake title"
    titling = [json.loads(line)["body"] for line in Path(log).read_text().splitlines()]
    titling = [body for body in titling if not body.get("tools")]
    assert len(titling) == 1 and titling[0]["messages"][1] == {"role": "user", "content": "Run echo."}
    assert titling[0]["messages"][0]["content"].startswith("You name chat sessions.")
    assert titling[0]["response_format"]["json_schema"]["name"] == "session_title"
    # A user's own title is never replaced by a later model title.
    peer.call("sessions.update", {"session": "chat-1", "title": "Mine"})
    assert peer.call("sessions.get", {"session": "chat-1"})["title"] == "Mine"


def test_a_rejected_request_is_explained_in_mains_words(stdio: Any) -> None:
    peer, _log = stdio([{"status": 400, "error": "bad request from fake provider"}])
    peer.call("session.follow", {"session": "chat-2"})
    peer.call("turn.send", {"session": "chat-2", "request": "r1", "text": "fail now", "create": {"source": "tui"}})
    finished = peer.until("turn.finished")["event"]
    assert finished["outcome"] == "failed"
    assert finished["error"] == (
        "custom rejected this request as malformed, so the model didn't answer. Start a clean session with /new or "
        "switch models with /model; if it keeps happening, run `hermes doctor`.\n\n"
        "Provider said: HTTP 400: bad request from fake provider\n\n"
        "Your request was not processed. Send it again if you still want me to carry it out.")
    # The same failure as a value (terminal request R6): a surface offers the action by its reason, never by words.
    assert finished["failure"] == {"kind": "model", "reason": "format_error",
                                   "message": "bad request from fake provider", "provider": "custom",
                                   "model": "fake-model", "status": 400, "retry_after": None,
                                   "attempts": finished["failure"]["attempts"]}
    assert finished["failure"]["attempts"] >= 1
    assert peer.call("sessions.get", {"session": "chat-2"})["title"] == "fail now"


def test_a_refused_credential_ends_the_turn_with_the_auth_reason(stdio: Any) -> None:
    peer, _log = stdio([{"status": 401, "error": "invalid api key"}] * 4)
    peer.call("session.follow", {"session": "chat-4"})
    peer.call("turn.send", {"session": "chat-4", "request": "r1", "text": "hello", "create": {"source": "tui"}})
    finished = peer.until("turn.finished")["event"]
    assert finished["outcome"] == "failed" and finished["error"]
    assert finished["failure"]["kind"] == "model" and finished["failure"]["reason"] == "auth"
    assert finished["failure"]["status"] == 401 and finished["failure"]["provider"] == "custom"


def test_an_answered_turn_carries_no_failure(stdio: Any) -> None:
    peer, _log = stdio([{"text": "Hi."}])
    peer.call("session.follow", {"session": "chat-5"})
    peer.call("turn.send", {"session": "chat-5", "request": "r1", "text": "hello", "create": {"source": "tui"}})
    finished = peer.until("turn.finished")["event"]
    assert finished["outcome"] == "answered" and finished["failure"] is None and finished["error"] is None


def test_a_stored_reply_keeps_its_reasoning(stdio: Any) -> None:
    peer, _log = stdio([{"reasoning": "Thinking it over.", "text": "Done."}])
    peer.call("session.follow", {"session": "chat-3"})
    peer.call("turn.send", {"session": "chat-3", "request": "r1", "text": "think", "create": {"source": "tui"}})
    peer.until("turn.finished")
    reply = peer.call("sessions.messages", {"session": "chat-3"})["messages"][-1]
    assert reply["role"] == "assistant"
    assert [(p["kind"], p["text"]) for p in reply["parts"]] == [("reasoning", "Thinking it over."), ("text", "Done.")]


def test_first_uses_of_the_agent_stack_at_once_never_deadlock(stdio: Any) -> None:
    """Six verbs that import the agent and tool packages, sent together to a fresh server: each is
    answered (CPython deadlocked two of them on its per-module import locks before `_app.Modules`)."""
    names = ("skills.list", "tools.list", "models.list", "config.get", "commands.list", "memory.get")
    for _ in range(3):
        peer, _log = stdio([])
        idents = [peer.request(name) for name in names]
        replies = peer.replies
        peer.pump(lambda replies=replies, idents=idents: all(ident in replies for ident in idents), timeout=60)
        assert [("result" in replies[ident]) for ident in idents] == [True] * len(names)


def test_terminal_history_has_an_owner_and_no_gateway_route(stdio: Any) -> None:
    """The original gateway can adopt this terminal chat on resume."""
    import os
    import sqlite3

    peer, log = stdio([{"text": "Hello there."}])
    home = Path(log).parent / "home"
    sid = "local-" + "ab" * 32
    create = {"source": "cli", "cwd": str(home)}
    peer.call("session.follow", {"session": sid})
    peer.call("turn.send", {"session": sid, "request": "r1", "text": "hi", "create": create})
    assert peer.until("turn.finished")["event"]["outcome"] == "answered"
    with sqlite3.connect(home / "state.db") as conn:
        row = conn.execute("SELECT source, created_source, user_id, session_key, chat_id, chat_type, origin_json, cwd"
                           " FROM sessions WHERE id = ?", (sid,)).fetchone()
    assert row == ("cli", "cli", f"uid:{os.getuid()}", None, None, None, None, str(home))


def test_a_providers_credential_reaches_the_picker_as_its_state(stdio: Any) -> None:
    """§12 on the wire: each catalogue provider carries its credential state (`ready`, `refresh_due`, `cooling`
    with `until`, `sign_in_again`, `missing`), not only `configured`; the fake provider's custom endpoint is ready,
    a provider with nothing set is missing."""
    peer, _log = stdio([])
    providers = {p["id"]: p for p in peer.call("models.list")["providers"]}
    states = {ident: p["credential"]["state"] for ident, p in providers.items() if p.get("credential")}
    assert states and set(states.values()) <= {"ready", "refresh_due", "cooling", "sign_in_again", "missing"}
    assert "missing" in states.values()
    assert all((p["credential"]["state"] != "missing") == p["configured"] or ident == "custom"
               for ident, p in providers.items() if p.get("credential"))


def test_commands_are_listed_for_a_conversation_whose_folder_is_gone(stdio: Any, tmp_path: Path) -> None:
    """The terminal UI lists its commands for the conversation (`Palette`): a stored conversation whose folder was
    removed since (a pruned worktree) still gets every command, its project's skills aside."""
    peer, _log = stdio([{"text": "Noted."}])
    work = tmp_path / "gone"
    work.mkdir()
    peer.call("session.follow", {"session": "chat-9"})
    peer.call("turn.send", {"session": "chat-9", "request": "r1", "text": "hi",
                            "create": {"source": "tui", "cwd": str(work)}})
    peer.until("turn.finished")
    everywhere = {entry["name"] for entry in peer.call("commands.list", {})["commands"]}
    work.rmdir()
    listed = {entry["name"] for entry in peer.call("commands.list", {"session": "chat-9", "cwd": str(tmp_path)})
              ["commands"]}
    assert "save" in listed and listed == everywhere
