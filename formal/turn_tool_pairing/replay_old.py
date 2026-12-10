"""Replay the TurnPairingOld counterexamples on the real baseline code (770108ef16).

A  TurnPairingOld.cfg               EveryCallAnsweredOnce  end to end through AIAgent.run_conversation
B  TurnPairingOld_PersistFail.cfg   ValidPrefixAtExit      end to end through AIAgent.run_conversation
C  TurnPairingOld_MidRoundCompress  EveryCallAnsweredOnce  function level (real ContextCompressor.compress)

Patched, and only these: the provider HTTP client (a fake OpenAI-compatible client), the tool
backends behind tools.calls.handle_function_call (fake image/terminal backends), the SQLite
write in B (the storage failure), the summariser LLM call and the model-metadata lookup in C.
Run with b.sh so the baseline tree is on PYTHONPATH and HERMES_HOME is a scratch dir.
"""
import copy
import json
import logging
import os
import sys
import tempfile
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

HOME = Path(os.environ["HERMES_HOME"]).resolve()
if "/_refs/tmp/" not in str(HOME):
    sys.exit(f"refusing to write config into {HOME}: point BENCH_HOME at a scratch dir")
HOME.mkdir(parents=True, exist_ok=True)
# One image worker: the second call of the batch waits in the pool, as in the TLC path.
(HOME / "config.yaml").write_text("image_gen:\n  max_parallel_requests: 1\n")
logging.disable(logging.CRITICAL)

from run_agent import AIAgent  # noqa: E402
from agent.agent_runtime_helpers import sanitize_api_messages  # noqa: E402


def say(n, action, text):
    print(f"  {n}. {action}: {text}", flush=True)


def tool_defs(*names):
    return [{"type": "function", "function": {"name": n, "description": n, "parameters": {
        "type": "object", "properties": {"prompt": {"type": "string"}, "command": {"type": "string"}}}}} for n in names]


def call(cid, name, **args):
    return SimpleNamespace(id=cid, type="function", function=SimpleNamespace(name=name, arguments=json.dumps(args)))


def reply(content="", finish_reason="stop", tool_calls=None):
    msg = SimpleNamespace(content=content, tool_calls=tool_calls)
    return SimpleNamespace(choices=[SimpleNamespace(message=msg, finish_reason=finish_reason)], model="m", usage=None)


def make_agent(*tools):
    scratch = Path(tempfile.mkdtemp(prefix="agent-", dir=HOME))
    (scratch / "logs").mkdir()
    with patch("tools.schemas.get_tool_definitions", return_value=tool_defs(*tools)), \
         patch("tools.schemas.check_toolset_requirements", return_value={}), \
         patch("agent.process_bootstrap.OpenAI"), patch("run_agent._hermes_home", scratch), \
         patch("agent.model_metadata.fetch_model_metadata", return_value={}):
        agent = AIAgent(api_key="k", base_url="https://openrouter.ai/api/v1", quiet_mode=True,
                        skip_context_files=True, skip_memory=True)
    agent.client = MagicMock()
    agent._cached_system_prompt = "You are helpful."
    agent._use_prompt_caching = False
    agent.compression_enabled = False
    agent.save_trajectories = False
    return agent


def show(rows, indent="       "):
    for m in rows:
        ids = [t["id"] for t in m.get("tool_calls") or []]
        tail = str(m.get("content"))[-96:].replace("\n", " ")
        print(f"{indent}{m.get('role'):9} {ids or ''}{m.get('tool_call_id', '')} {tail!r}")


def paired(rows):
    """Every assistant tool call answered in the tool run right after it (the model's Paired)."""
    for i, m in enumerate(rows):
        if m.get("role") == "assistant" and m.get("tool_calls"):
            run = []
            for r in rows[i + 1:]:
                if r.get("role") != "tool":
                    break
                run.append(r.get("tool_call_id"))
            if any(tc["id"] not in run for tc in m["tool_calls"]):
                return False
    return True


# ---------------------------------------------------------------------------------------------
def replay_a():
    print("A. TurnPairingOld.cfg -> EveryCallAnsweredOnce (stop during a concurrent batch)")
    agent = make_agent("image_generate")
    started, finished, release, c1_running = [], {}, threading.Event(), threading.Event()

    def provider(**_):
        say(2, "ProviderReturnsToolCalls(TRUE,FALSE)",
            "the model asks for image_generate c1 and c2; both parallel-safe, so one concurrent batch")
        return reply(finish_reason="tool_calls", tool_calls=[
            call("c1", "image_generate", prompt="a red fox"), call("c2", "image_generate", prompt="a blue owl")])

    def backend(name, args, task_id, **kw):
        cid = kw.get("tool_call_id")
        started.append(cid)
        if cid == "c1":
            say(3, "ToolStarts(1)", "a worker thread runs image_generate c1 (the image backend call is in flight)")
            c1_running.set()
            release.wait(60)  # a remote call already sent does not poll the stop
        finished[cid] = f"REAL RESULT {cid}: image saved"
        return finished[cid]

    def user():
        c1_running.wait(30)
        agent.interrupt()
        say(4, "UserInterrupts", "you press stop: agent.interrupt() while c1 is running")

    agent.client.chat.completions.create.side_effect = provider
    with patch("tools.calls.handle_function_call", side_effect=backend), \
         patch.object(agent, "_persist_session"), patch.object(agent, "_save_trajectory"), \
         patch.object(agent, "_cleanup_task_resources"):
        say(1, "UserSends", "run_conversation('make two images')")
        threading.Thread(target=user, daemon=True).start()
        t0 = time.time()
        result = agent.run_conversation("make two images")
        rows = result["messages"]
        say(5, "ConcurrentBatchSettles",
            f"await_completion gave up after its grace wait ({time.time() - t0:.1f}s); "
            "_append_batch_results wrote one row per slot:")
        show(rows)
        release.set()
        time.sleep(0.5)
    say(6, "ToolReturns(1,\"real\")",
        f"after the turn, c1 returns {finished.get('c1')!r}; the transcript has no place for it")
    c1_row = next((m for m in rows if m.get("role") == "tool" and m.get("tool_call_id") == "c1"), {})
    lie = "was skipped" in str(c1_row.get("content")) and "c1" in started
    print(f"     tools started: {started}; c1's row says skipped: {lie}; c1 finished: {'c1' in finished}")
    return lie


# ---------------------------------------------------------------------------------------------
def replay_b():
    print("B. TurnPairingOld_PersistFail.cfg -> ValidPrefixAtExit (the tool-call row fails to save)")
    agent = make_agent("terminal")
    ran = []

    def provider(**_):
        say(2, "ProviderReturnsToolCalls(FALSE,FALSE)", "the model asks for terminal c1 and c2 (not parallel-safe: sequential)")
        return reply(finish_reason="tool_calls", tool_calls=[
            call("c1", "terminal", command="ls"), call("c2", "terminal", command="pwd")])

    agent.client.chat.completions.create.side_effect = provider
    agent._flush_messages_to_session_db = MagicMock(return_value=False)  # SQLite append fails
    with patch("tools.calls.handle_function_call", side_effect=lambda *a, **k: ran.append(k.get("tool_call_id")) or "out"), \
         patch.object(agent, "_persist_session"), patch.object(agent, "_save_trajectory"), \
         patch.object(agent, "_cleanup_task_resources"):
        say(1, "UserSends", "run_conversation('look around')")
        result = agent.run_conversation("look around")
    rows = result["messages"]
    say(3, "PersistFails", f"_flush_messages_to_session_db returned False before execution; turn exit "
        f"{result.get('turn_exit_reason')!r}, tools run: {ran}. Transcript handed back as history:")
    show(rows)
    print("     next request after sanitize_api_messages (the send-path repair):")
    show(sanitize_api_messages(list(rows) + [{"role": "user", "content": "next"}]))
    return not paired(rows)


# ---------------------------------------------------------------------------------------------
def replay_c():
    print("C. TurnPairingOld_MidRoundCompress.cfg -> EveryCallAnsweredOnce "
          "(function level: no loop caller compresses while a call is pending)")
    from agent.context_compressor import ContextCompressor

    def tc(cid, name):
        return {"id": cid, "type": "function", "function": {"name": name, "arguments": "{}"}}

    # The 9-step shortest TLC path holds 6 rows; compress() refuses <= 6 rows with
    # protect_first_n=1 (context_compressor.py:4976), so this replays an 11-step path of the
    # same config: round 1 closes normally, round 2 carries the unknown tool name.
    msgs = [{"role": "system", "content": "sys"}, {"role": "user", "content": "JOB: tidy the repo"}]
    say(1, "UserSends", "user row 'JOB: tidy the repo' (cron single-prompt shape: the only user row)")
    msgs.append({"role": "assistant", "content": "", "tool_calls": [tc("c1", "terminal"), tc("c2", "terminal")]})
    say(2, "ProviderReturnsToolCalls(FALSE,FALSE)", "assistant[c1, c2] (terminal: sequential)")
    say(3, "ToolStarts(1)", "terminal c1 runs")
    msgs.append({"role": "tool", "tool_call_id": "c1", "content": "file " * 3000})
    say(4, "ToolReturns(1,\"real\")", "tool row c1 (large output)")
    say(5, "ToolStarts(2)", "terminal c2 runs")
    msgs.append({"role": "tool", "tool_call_id": "c2", "content": "dir " * 300})
    say(6, "ToolReturns(2,\"real\")", "tool row c2")
    say(7, "RoundCompletes", "every call of round 1 answered")
    msgs.append({"role": "assistant", "content": "", "tool_calls": [tc("c3", "terminal"), tc("c4", "no_such_tool")]})
    msgs.append({"role": "tool", "tool_call_id": "c4", "content": "Error: unknown tool 'no_such_tool'"})
    say(8, "ProviderReturnsToolCalls(FALSE,TRUE)", "assistant[c3 terminal, c4 no_such_tool] + the error row for c4")
    say(9, "ToolStarts(3)", "the executor is running c3; no result row yet")
    with patch("agent.context_compressor.get_model_context_length", return_value=8000):
        cc = ContextCompressor(model="test-model", quiet_mode=True, protect_first_n=1, protect_last_n=4)
    cc._session_id = "replay"
    with patch.object(cc, "_generate_summary", return_value="## Goal\nsummary of round 1"):  # the summariser LLM
        out = cc.compress(copy.deepcopy(msgs), current_tokens=10**6, force=True)
    say(10, "CompressorRuns", "ContextCompressor.compress(force=True) summarises round 1, keeps the pending "
        "assistant[c3, c4] verbatim and re-appends the in-flight task after it:")
    show(out)
    out.append({"role": "tool", "tool_call_id": "c3", "content": "REAL RESULT c3"})
    say(11, "ToolReturns(3,\"real\")", "the executor appends tool row c3 after the replayed user row")
    wire = sanitize_api_messages(copy.deepcopy(out))
    print("     next request after sanitize_api_messages:")
    show(wire[-4:])
    stubbed = any(m.get("role") == "tool" and m.get("tool_call_id") == "c3" and "Result unavailable" in str(m.get("content"))
                  for m in wire)
    dropped = not any(m.get("role") == "tool" and m.get("content") == "REAL RESULT c3" for m in wire)
    print(f"     c3 stubbed on the wire: {stubbed}; c3's real result dropped: {dropped}")
    return stubbed and dropped


results = {"A": replay_a(), "B": replay_b(), "C": replay_c()}
labels = {
    "A": "EveryCallAnsweredOnce (stop during a concurrent batch: a started tool is written 'skipped', end to end)",
    "B": "ValidPrefixAtExit (tool-call row fails to save: calls left unanswered at turn exit, end to end)",
    "C": "EveryCallAnsweredOnce (mid-round compress: real result dropped, call stubbed; function level only)",
}
if all(results.values()):
    print("REPRODUCED: " + "; ".join(labels[k] for k in "ABC"))
    sys.exit(0)
print("NOT REPRODUCED: " + "; ".join(labels[k] for k, ok in results.items() if not ok))
sys.exit(1)
