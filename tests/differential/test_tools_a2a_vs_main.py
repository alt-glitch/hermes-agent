"""Compare the A2A client contract to main using fixture messages and no real peer."""

from pathlib import Path

from baseline import requires_baseline, run_baseline

from hermes.core.json import JsonObject
from hermes.tools.a2a import peer
from hermes.tools.a2a.history import Logs
from hermes.tools.specs import family_schemas

_MAIN = r"""
import json, sys
from plugins.platforms.a2a import protocol, tools
cases = json.load(sys.stdin)
schemas = {}
class Capture:
    def register_tool(self, *, name, schema, **kwargs):
        schemas[name] = schema
tools.register_tools(Capture())
for role, text in cases["messages"]:
    protocol.persist_message("chat", role, text, "task")
print(json.dumps({
    "schemas": schemas,
    "replies": [tools._reply_text_from_result(item) for item in cases["replies"]],
    "endpoints": [tools._rpc_url("https://example.org", card) for card in cases["cards"]],
    "messages": [[row["role"], row["text"]] for row in protocol.load_conversation("chat", limit=2)],
}))
"""


@requires_baseline
def test_registry_legacy_and_current_wire_and_history(tmp_path: Path) -> None:
    messages = [["agent", "old"], ["user", "green?"], ["agent", "yes"]]
    replies: list[JsonObject] = [
        {"parts": [{"type": "text", "text": "early"}]},
        {"message": {"parts": [{"kind": "text", "text": "legacy"}]}},
        {"task": {"artifacts": [{"parts": [{"text": "final"}]}],
                  "status": {"message": {"parts": [{"text": "interim"}]}}}},
        {"task": {"status": {"message": {"parts": [{"data": {"abc": 123}}]}}}},
        {"task": {"artifacts": [{"parts": [{"filename": "file", "url": "https://example.org/docs"}]}]}},
    ]
    cards: list[JsonObject] = [{}, {"url": "https://legacy.example.org"},
             {"supportedInterfaces": [{"protocolBinding": "GRPC", "url": "https://ignored.example.org"},
                                      {"protocolBinding": "JSONRPC", "url": "https://rpc.example.org"}]}]
    main = run_baseline(_MAIN, {"replies": replies, "cards": cards, "messages": messages}, home=str(tmp_path))
    assert main["schemas"] == family_schemas("a2a")
    assert [peer.unpack({"result": item}, "chat").text for item in replies] == main["replies"]
    remote = peer.Peer("test", "https://example.org")
    assert [peer.endpoint(remote, card)[0] for card in cards] == main["endpoints"]
    assert [list(pair) for pair in Logs(tmp_path).tail("chat", 2)] == main["messages"]
