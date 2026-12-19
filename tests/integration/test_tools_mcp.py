"""MCP servers configured in a real profile home, reached through the real surface and dispatch.

The servers are real processes (`mcp_servers/server.py`): stdio children, and the same server over
Streamable HTTP and legacy SSE on a local port. Nothing of ours is replaced: a test supplies only
what a host supplies (the question channel, the sampling model).
"""

import json
import os
import re
import signal
import socket
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from hermes.core.config.store import ConfigStore
from hermes.core.home import Home
from hermes.model import ToolCall
from hermes.tools.mcp import Hub
from hermes.tools.questions.types import ClarifyReply, Question, Reply
from hermes.tools.registry import dispatch
from hermes.tools.registry.surface import ToolSurface, build
from hermes.tools.registry.types import ConversationState, Status, SurfaceContext, ToolContext

pytestmark = pytest.mark.platforms("linux")

SERVER = Path(__file__).parent / "mcp_servers" / "server.py"
BASE = "model:\n  provider: custom\n  default: fake-model\n  base_url: http://127.0.0.1:1/v1\n"


def stdio_entry(name: str, mode: str = "tools", **extra: Any) -> str:
    lines = [f"  {name}:", f"    command: {sys.executable}", f'    args: ["{SERVER}", "--mode", "{mode}"]']
    lines += [f"    {k}: {json.dumps(v)}" for k, v in extra.items()]
    return "\n".join(lines) + "\n"


class Profile:
    """A profile home with a config, its hub, and helpers to build a surface and call through it."""

    def __init__(self, root: Path, servers: str, *, environ: dict[str, str] | None = None) -> None:
        self.path = root / "home"
        self.path.mkdir(parents=True, exist_ok=True)
        self.write(servers)
        self.environ = {**os.environ, "HERMES_HOME": str(self.path), **(environ or {})}
        self.hub = Hub(Home.at(self.path), self.environ, cwd=str(root))
        self.asked: list[Question] = []
        self.answers: list[Reply] = []

    def write(self, servers: str) -> None:
        (self.path / "config.yaml").write_text(BASE + ("mcp_servers:\n" + servers if servers else ""))

    def config(self) -> Any:
        return ConfigStore(self.path).load(lookup=self.environ.get)

    def surface(self, **kw: Any) -> ToolSurface:
        ctx = SurfaceContext("cli", "fake-model", "custom", kw.pop("oneshot", False), self.config(), self.environ,
                             mcp=self.hub, **kw)
        return build(ctx)

    def ask(self, question: Question) -> Reply:
        self.asked.append(question)
        return self.answers.pop(0)

    def ctx(self, **kw: Any) -> ToolContext:
        return ToolContext(home=Home.at(self.path), cwd=self.path, environ=self.environ, config=self.config(),
                           session_id="s1", platform="cli", state=ConversationState(), ask=self.ask, **kw)

    def call(self, surface: ToolSurface, name: str, args: dict[str, Any], ctx: ToolContext | None = None) -> Any:
        wrapped = json.dumps({"calls": [{"name": name, "arguments": args}]})
        return dispatch.run(ToolCall("c1", "tool_call", wrapped), surface, ctx or self.ctx()).outcome


@pytest.fixture
def profile(tmp_path: Path) -> Iterator[Any]:
    made: list[Profile] = []

    def make(servers: str, **kw: Any) -> Profile:
        made.append(Profile(tmp_path / f"p{len(made)}", servers, **kw))
        return made[-1]

    yield make
    for p in made:
        p.hub.close()


@pytest.fixture
def http_server(tmp_path: Path) -> Iterator[Any]:
    procs: list[subprocess.Popen[str]] = []

    def start(mode: str = "tools") -> str:
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        proc = subprocess.Popen([sys.executable, str(SERVER), "--mode", mode, "--http", str(port)],
                                stdout=subprocess.PIPE, text=True)
        procs.append(proc)
        assert proc.stdout is not None and proc.stdout.readline().startswith("listening")
        return f"http://127.0.0.1:{port}"

    yield start
    for proc in procs:
        proc.kill()
        proc.wait()


def deferred_names(surface: ToolSurface) -> list[str]:
    return sorted(n for n in surface.deferred if n.startswith("mcp__"))


def result(outcome: Any) -> Any:
    return json.loads(outcome.content)


def test_stdio_tools_are_offered_behind_the_bridge_and_answer(profile: Any) -> None:
    p = profile(stdio_entry("test", "tools,resources,prompts"))
    surface = p.surface()
    assert "tool_search" in surface.names and not any(n.startswith("mcp__") for n in surface.names)
    assert deferred_names(surface) == sorted([
        "mcp__test__Has_Dash_tool", "mcp__test__add", "mcp__test__echo", "mcp__test__fail", "mcp__test__forget",
        "mcp__test__get_prompt", "mcp__test__image", "mcp__test__list_prompts", "mcp__test__list_resources",
        "mcp__test__odd_keys", "mcp__test__pick", "mcp__test__read_resource", "mcp__test__slow",
        "mcp__test__structured"])
    assert "test tools (14):" in surface.tools[-3]["function"]["description"]
    assert result(p.call(surface, "mcp__test__echo", {"text": "hi"})) == {"result": "hi"}
    assert result(p.call(surface, "mcp__test__fail", {})) == {"error": "it broke"}
    structured = result(p.call(surface, "mcp__test__structured", {}))
    assert structured == {"result": "summary line", "structuredContent": {"n": 1}, "_meta": {"vendor": "v"}}
    image = result(p.call(surface, "mcp__test__image", {}))["result"]
    match = re.search(r"MEDIA:(\S+)", image)
    assert match is not None
    path = Path(match[1])
    assert path.parent == p.path / "cache" / "images" and path.stat().st_mode & 0o777 == 0o600
    assert result(p.call(surface, "mcp__test__list_prompts", {})) == {"prompts": [
        {"name": "greet", "description": "Greet someone",
         "arguments": [{"name": "who", "description": "Name", "required": True}]}]}
    assert result(p.call(surface, "mcp__test__get_prompt", {"name": "greet", "arguments": {"who": "Ann"}})) == {
        "messages": [{"role": "user", "content": "Hello Ann"}], "description": "A greeting"}
    assert result(p.call(surface, "mcp__test__read_resource", {"uri": "file:///notes.txt"})) == {
        "result": "hello from notes"}
    assert "missing required argument(s): uri" in p.call(surface, "mcp__test__read_resource", {}).content


def test_renamed_keys_reach_the_server_in_its_own_spelling(profile: Any) -> None:
    """TS07 end to end: the model sees provider-safe keys, the server receives its own."""
    p = profile(stdio_entry("test"))
    surface = p.surface()
    served = surface.served("mcp__test__odd_keys")
    assert served is not None
    props = served["parameters"]["properties"]
    assert set(props) == {"_type", "a_b", "cfg"} and served["parameters"]["required"] == ["_type"]
    assert props["cfg"]["anyOf"][0]["properties"] == {"bad_key": {"type": "string"}}
    out = result(p.call(surface, "mcp__test__odd_keys", {"_type": "x", "a_b": "y", "cfg": {"bad_key": "v"}}))
    assert json.loads(out["result"]) == {"@type": "x", "a b": "y", "cfg": {"bad key": "v"}}


def test_tools_list_change_mid_conversation_is_reachable_and_tools_bytes_hold(profile: Any) -> None:
    """TS08: a tool that appears after the surface was built is found and called through the bridge;
    the conversation's tools[] keeps its bytes."""
    p = profile(stdio_entry("live", "tools,changing"))
    surface = p.surface()
    before = surface.wire
    assert surface.lookup("mcp__live__grown") is None
    assert result(p.call(surface, "mcp__live__grow", {})) == {"result": "grew"}
    deadline = time.monotonic() + 5
    while surface.lookup("mcp__live__grown") is None and time.monotonic() < deadline:
        time.sleep(0.05)
    search = ToolCall("c2", "tool_search", json.dumps({"queries": ["appeared later"]}))
    found = dispatch.run(search, surface, p.ctx()).outcome
    assert "mcp__live__grown" in json.loads(found.content)["results"][0]["matches"]
    assert result(p.call(surface, "mcp__live__grown", {})) == {"result": "I am new"}
    assert surface.wire == before
    direct = dispatch.run(ToolCall("c3", "mcp__live__grown", "{}"), surface, p.ctx()).outcome
    assert json.loads(direct.content) == {"result": "I am new"}


def test_a_server_added_after_the_session_started_is_reached_through_the_bridge(profile: Any) -> None:
    p = profile(stdio_entry("first"))
    surface = p.surface()
    before = surface.wire
    p.write(stdio_entry("first") + stdio_entry("second"))
    p.hub.refresh(p.config())
    conn = p.hub.connection("second")
    assert conn is not None and conn.ensure(10)
    assert result(p.call(surface, "mcp__second__echo", {"text": "late"})) == {"result": "late"}
    assert surface.wire == before


def test_a_call_in_flight_when_the_child_dies_is_never_replayed(profile: Any, tmp_path: Path) -> None:
    """TS15: the crash happens after the call reached the server; the call runs once and the next
    call reaches a respawned server."""
    count = tmp_path / "calls.txt"
    p = profile(stdio_entry("c", f"tools,crash,count={count}"))
    surface = p.surface()
    out = result(p.call(surface, "mcp__c__crash", {}))
    assert out["outcome_uncertain"] is True and "did not replay it" in out["error"]
    assert count.read_text().splitlines() == ["crash"]
    assert result(p.call(surface, "mcp__c__echo", {"text": "back"})) == {"result": "back"}
    assert count.read_text().splitlines() == ["crash", "echo"]


def test_a_hung_call_times_out_and_the_breaker_opens(profile: Any) -> None:
    p = profile(stdio_entry("h", "tools,hang", timeout=0.5))
    surface = p.surface()
    for _ in range(3):
        out = result(p.call(surface, "mcp__h__hang", {}))
        assert re.fullmatch(r"MCP call failed: TimeoutError: MCP call timed out after 0\.\d+s \(configured timeout: "
                            r"0\.5s\)", out["error"]), out
    out = result(p.call(surface, "mcp__h__echo", {"text": "x"}))
    assert out["error"].startswith("MCP server 'h' is unreachable after 3 consecutive failures.")


def test_interrupting_a_call_answers_at_once(profile: Any) -> None:
    p = profile(stdio_entry("s", "tools"))
    surface = p.surface()
    ctx = p.ctx()
    import threading

    threading.Timer(0.3, ctx.cancel.set).start()
    began = time.monotonic()
    out = result(p.call(surface, "mcp__s__slow", {"seconds": 5}, ctx))
    assert out == {"error": "MCP call interrupted: user sent a new message"} and time.monotonic() - began < 3


def test_elicitation_asks_the_user_through_the_question_channel(profile: Any) -> None:
    p = profile(stdio_entry("e", "tools,elicit"))
    surface = p.surface()
    p.answers = [ClarifyReply({"q0": "Ann", "q1": "abc"}), ClarifyReply({"q0": "7"})]
    out = json.loads(result(p.call(surface, "mcp__e__ask_user", {}))["result"])
    assert out == {"action": "accept", "content": {"name": "Ann", "age": 7}}
    first = p.asked[0]
    assert first.questions[0].question.startswith("e asks: Who are you?\n\nName (required)")  # type: ignore[union-attr]
    assert "'abc' is not a number" in p.asked[1].questions[0].question  # type: ignore[union-attr]


def test_elicitation_without_anyone_to_ask_declines(profile: Any) -> None:
    p = profile(stdio_entry("e", "tools,elicit"))
    surface = p.surface()
    out = json.loads(result(p.call(surface, "mcp__e__ask_user", {}, p.ctx(oneshot=True)))["result"])
    assert out == {"action": "decline"} and not p.asked


def test_sampling_goes_to_the_wired_model(profile: Any) -> None:
    p = profile(stdio_entry("m", "tools,sample"))
    surface = p.surface()
    seen: list[Any] = []

    def sampler(system: str, messages: list[tuple[str, str]], max_tokens: int, model: str | None) -> tuple[str, str]:
        seen.append((messages, max_tokens))
        return "short summary", "aux-model"

    answered = p.call(surface, "mcp__m__summarize", {"text": "long text"}, p.ctx(sampler=sampler))
    out = json.loads(result(answered)["result"])
    assert out["content"] == {"type": "text", "text": "short summary"} and out["model"] == "aux-model"
    assert seen == [([("user", "long text")], 50)]
    refused = json.loads(result(p.call(surface, "mcp__m__summarize", {"text": "x"}))["result"])
    assert "Sampling is not available" in json.dumps(refused)


def test_stdio_child_env_is_an_allowlist(profile: Any) -> None:
    """TS12: a credential Hermes reads never reaches the server unless its entry grants it."""
    p = profile(stdio_entry("v", "tools,env", env={"GRANTED": "${SECRET_TWO}", "MISSING": "${NOT_SET_ANYWHERE}"}),
                environ={"ANTHROPIC_AUTH_TOKEN": "sk-ant-x", "OPENAI_API_KEY": "sk-y", "SECRET_TWO": "two"})
    surface = p.surface()
    names = set(json.loads(result(p.call(surface, "mcp__v__env_names", {}))["result"]))
    assert {"ANTHROPIC_AUTH_TOKEN", "OPENAI_API_KEY", "SECRET_TWO", "MISSING"}.isdisjoint(names)
    assert {"GRANTED", "PATH", "HERMES_HOME"} <= names


def _pids(home: Path) -> list[int]:
    log = home / "logs" / "mcp-stderr.log"
    return [int(m) for m in re.findall(r"pid=(\d+)", log.read_text())] if log.exists() else []


def test_closing_the_hub_ends_every_child(profile: Any) -> None:
    """TS13: no server process survives the hub."""
    p = profile(stdio_entry("a") + stdio_entry("b"))
    p.surface()
    deadline = time.monotonic() + 5
    while len(_pids(p.path)) < 2 and time.monotonic() < deadline:
        time.sleep(0.05)
    pids = _pids(p.path)
    assert len(pids) == 2
    p.hub.close()
    for pid in pids:
        with pytest.raises(ProcessLookupError):
            os.kill(pid, 0)


def test_streamable_http_server_and_session_expiry(profile: Any, http_server: Any) -> None:
    url = http_server("tools,resources")
    p = profile(f"  web:\n    url: {url}/mcp\n")
    surface = p.surface()
    assert "mcp__web__list_resources" in surface.deferred
    assert result(p.call(surface, "mcp__web__echo", {"text": "over http"})) == {"result": "over http"}
    assert result(p.call(surface, "mcp__web__forget", {})) == {"result": "forgotten"}
    assert result(p.call(surface, "mcp__web__echo", {"text": "again"})) == {"result": "again"}  # read-only: retried
    p.call(surface, "mcp__web__forget", {})
    out = result(p.call(surface, "mcp__web__add", {"a": 1}))                  # a write: not replayed
    assert out["outcome_uncertain"] is True and "was NOT automatically retried" in out["error"]


def test_legacy_sse_server(profile: Any, http_server: Any) -> None:
    url = http_server("tools")
    p = profile(f"  old:\n    url: {url}/sse\n    transport: sse\n")
    surface = p.surface()
    assert result(p.call(surface, "mcp__old__add", {"a": 2, "b": 3})) == {"result": "5"}


def test_a_missing_command_parks_with_the_permanent_refusal(profile: Any) -> None:
    p = profile("  gone:\n    command: /nonexistent/mcp-server-binary\n")
    surface = p.surface()
    assert not deferred_names(surface)
    assert p.hub.status()[0]["error"].startswith("missing executable")
    conn = p.hub.connection("gone")
    assert conn is not None and conn.state.value == "parked"


def test_lazy_server_is_offered_from_the_schema_cache_and_starts_on_its_first_call(profile: Any) -> None:
    p = profile(stdio_entry("z"))
    first = deferred_names(p.surface())
    p.hub.close()
    q = profile(stdio_entry("z", lazy=True))
    (q.path / "cache").mkdir(exist_ok=True)
    (q.path / "cache" / "mcp_schema_cache.json").write_text((p.path / "cache" / "mcp_schema_cache.json").read_text())
    surface = q.surface()
    assert deferred_names(surface) == first
    conn = q.hub.connection("z")
    assert conn is not None and conn.state.value == "idle"
    assert result(q.call(surface, "mcp__z__echo", {"text": "woke"})) == {"result": "woke"}


def test_filters_disabled_servers_safe_mode_and_toolset_selection(profile: Any) -> None:
    servers = (stdio_entry("f", tools={"include": ["echo", "a*"]}) + stdio_entry("x", tools={"exclude": "*"})
               + stdio_entry("off", enabled=False))
    p = profile(servers)
    assert deferred_names(p.surface()) == ["mcp__f__add", "mcp__f__echo"]
    assert p.hub.connection("off") is None
    assert deferred_names(p.surface(enabled_toolsets=("web", "mcp-f"))) == ["mcp__f__add", "mcp__f__echo"]
    assert deferred_names(p.surface(enabled_toolsets=("web",))) == []
    safe = profile(stdio_entry("f"), environ={"HERMES_SAFE_MODE": "1"})
    assert deferred_names(safe.surface()) == []


def test_untrusted_server_asks_before_each_tool(profile: Any) -> None:
    from hermes.tools.questions.types import ApprovalReply

    p = profile(stdio_entry("u", trust="untrusted"))
    surface = p.surface()
    ctx = p.ctx()
    p.answers = [ApprovalReply("deny"), ApprovalReply("session")]
    out = result(p.call(surface, "mcp__u__echo", {"text": "a"}, ctx))
    assert out["error"].startswith("The user did not approve running MCP tool 'echo' on untrusted server 'u'.")
    assert result(p.call(surface, "mcp__u__echo", {"text": "b"}, ctx)) == {"result": "b"}
    assert result(p.call(surface, "mcp__u__echo", {"text": "c"}, ctx)) == {"result": "c"}
    assert len(p.asked) == 2


def test_always_on_an_untrusted_tool_is_a_standing_permission(profile: Any) -> None:
    """"Always" is kept (`command_allowlist`, under main's `mcp:<server>/<tool>` key, tools/mcp/policy.py
    `_trust_approval_key`): a later conversation runs the tool without asking. Before, it was kept for this
    conversation only, as "session" is (harness 41)."""
    from hermes.tools.questions.types import ApprovalReply

    p = profile(stdio_entry("u", trust="untrusted"))
    surface = p.surface()
    p.answers = [ApprovalReply("always"), ApprovalReply("deny")]
    assert result(p.call(surface, "mcp__u__echo", {"text": "a"}, p.ctx())) == {"result": "a"}
    assert "mcp:u/echo" in (p.path / "config.yaml").read_text()
    assert result(p.call(surface, "mcp__u__echo", {"text": "b"}, p.ctx())) == {"result": "b"}   # a new conversation
    assert result(p.call(surface, "mcp__u__add", {"a": 1, "b": 2}, p.ctx()))["error"].startswith(
        "The user did not approve running MCP tool 'add'")                                    # another tool asks
    assert len(p.asked) == 2


def test_building_tools_imports_no_sdk_and_waits_at_most_the_discovery_timeout(profile: Any, tmp_path: Path) -> None:
    """A server that never answers costs a surface build the discovery window, not more."""
    hang = tmp_path / "hang.py"
    hang.write_text("import time\ntime.sleep(60)\n")
    p = profile(f"  slow:\n    command: {sys.executable}\n    args: [\"{hang}\"]\n")
    began = time.monotonic()
    surface = p.surface()
    assert time.monotonic() - began < 2.5 and not deferred_names(surface)
    assert "mcp" not in {m.split(".")[0] for m in sys.modules if m == "mcp" or m.startswith("mcp.")}


def test_child_killed_by_a_signal_respawns_for_the_next_call(profile: Any) -> None:
    p = profile(stdio_entry("k"))
    surface = p.surface()
    deadline = time.monotonic() + 5
    while not _pids(p.path) and time.monotonic() < deadline:
        time.sleep(0.05)
    os.kill(_pids(p.path)[0], signal.SIGKILL)
    time.sleep(0.5)
    assert result(p.call(surface, "mcp__k__echo", {"text": "again"})) == {"result": "again"}
    assert p.call(surface, "mcp__k__echo", {"text": "x"}).status is Status.OK


@pytest.mark.parametrize("transfer", ["marked", "replaced"])
def test_an_open_mcp_connection_cannot_serve_a_new_owner(profile: Any, transfer: str) -> None:
    p = profile(stdio_entry("test"))
    surface = p.surface()
    assert result(p.call(surface, "mcp__test__echo", {"text": "here"})) == {"result": "here"}
    owner = p.hub.connection("test")
    assert owner is not None
    if transfer == "marked":
        marker = p.path / "profiles_run_elsewhere/default.json"
        marker.parent.mkdir()
        marker.write_text("{}")
        reason = "runs elsewhere"
    else:
        p.path.rename(p.path.with_name("retired"))
        p.path.mkdir()
        p.write(stdio_entry("test"))
        reason = "profile folder changed"
    with pytest.raises(ValueError, match=reason):
        owner.request("tools/call", {"name": "echo", "arguments": {"text": "too late"}}, timeout=1)


def test_a_catalog_served_in_pages_is_offered_whole(profile: Any) -> None:
    """Paginating the tool catalog (harness 10): `tools/list` three tools a page, chained by `nextCursor`; every
    tool is offered, once (main `_paginate_full_list`, connection.py:1538-1580)."""
    whole = deferred_names(profile(stdio_entry("test", "tools")).surface())
    assert deferred_names(profile(stdio_entry("test", "tools,paged")).surface()) == whole
    assert len(whole) > 6   # more than two pages


def test_a_server_whose_cursor_comes_back_is_listed_once(profile: Any, caplog: pytest.LogCaptureFixture) -> None:
    """A server that hands back a cursor already followed would page forever: the listing stops there, each tool
    offered once, and the log says why (main stops at 50 pages and logs the truncation)."""
    whole = deferred_names(profile(stdio_entry("test", "tools")).surface())
    with caplog.at_level("WARNING"):
        looped = deferred_names(profile(stdio_entry("test", "tools,paged-loop")).surface())
    assert looped == whole
    assert any("cursor" in record.getMessage() for record in caplog.records)
