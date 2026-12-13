"""ByteRover memory through its `brv` CLI: a query before each turn, the turn curated afterwards, built-in memory
writes and the rows a compaction drops mirrored, and three tools (`brv_query`, `brv_curate`, `brv_status`).

The working directory is `<profile>/byterover/` (the context tree). `brv` is found on PATH or where its installers
put it. Curation runs in the background, one turn at a time; closing the provider waits for it (10 s at most).
`memory.byterover.auto_extract: false` turns off every automatic curation; the tools still work.
"""

import json
import os
import shutil
import subprocess
import threading
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

from hermes_plugin import Plugin
from hermes_plugin.memory import JsonMapping, MemoryProvider

QUERY_TIMEOUT = 10  # brv query should be fast
CURATE_TIMEOUT = 120  # brv curate may run an LLM
MIN_QUERY = 10  # shorter messages are noise
MIN_OUTPUT = 20
_TRUE = {"1", "true", "yes", "on"}
_FALSE = {"0", "false", "no", "off"}


def _flag(value: object, default: bool) -> bool:
    if isinstance(value, bool | int | float):
        return bool(value)
    if isinstance(value, str):
        word = value.strip().lower()
        return True if word in _TRUE else False if word in _FALSE else default
    return default


def _schema(name: str, description: str, arg: str = "", arg_description: str = "") -> dict:
    properties = {arg: {"type": "string", "description": arg_description}} if arg else {}
    return {"name": name, "description": description,
            "parameters": {"type": "object", "properties": properties, "required": [arg] if arg else []}}


QUERY_SCHEMA = _schema(
    "brv_query", "Search ByteRover's persistent knowledge tree for relevant context. Returns memories, project "
    "knowledge, architectural decisions, and patterns from previous sessions. Use for any question where past context "
    "would help.",
    "query", "What to search for.")
CURATE_SCHEMA = _schema(
    "brv_curate", "Store important information in ByteRover's persistent knowledge tree. Use for architectural "
    "decisions, bug fixes, user preferences, project patterns — anything worth remembering across sessions. "
    "ByteRover's LLM automatically categorizes and organizes the memory.", "content", "The information to remember.")
STATUS_SCHEMA = _schema("brv_status", "Check ByteRover status — CLI version, context tree stats, cloud sync state.")


def _error(message: str) -> str:
    return json.dumps({"error": message}, ensure_ascii=False)


def find_brv() -> str | None:
    """`brv` on PATH, else where its npm or script installers put it."""
    home = Path.home()
    candidates = (home / ".brv-cli/bin/brv", Path("/usr/local/bin/brv"), home / ".npm-global/bin/brv")
    return shutil.which("brv") or next((str(c) for c in candidates if c.exists()), None)


class ByteRover(MemoryProvider):
    name = "byterover"

    def __init__(self, plugin: Plugin) -> None:
        self._plugin = plugin
        self._cwd = plugin.home / "byterover"
        self._auto = True
        self._turns = 0
        self._last_sync: threading.Thread | None = None
        self._pending = 0
        self._idle = threading.Condition()

    def configure(self, settings: Mapping[str, object]) -> None:
        self._auto = _flag(settings.get("auto_extract"), True)

    def is_available(self) -> bool:
        return find_brv() is not None

    def unavailable_reason(self) -> str:
        return "" if find_brv() else "brv CLI not found. Install: npm install -g byterover-cli"

    def initialize(self, session_id: str, **kwargs: object) -> None:
        self._turns = 0
        self._cwd.mkdir(parents=True, exist_ok=True)

    def system_prompt_block(self) -> str:
        if not find_brv():
            return ""
        return ("# ByteRover Memory\nActive. Persistent knowledge tree with hierarchical context.\n"
                "Use brv_query to search past knowledge, brv_curate to store important facts, brv_status to check "
                "state.")

    # --- the CLI ---------------------------------------------------------------------------------------------

    def _run(self, args: list[str], timeout: int) -> tuple[bool, str]:
        """(succeeded, its output or the reason it failed)."""
        brv = find_brv()
        if not brv:
            return False, "brv CLI not found. Install: npm install -g byterover-cli"
        self._cwd.mkdir(parents=True, exist_ok=True)
        env = dict(os.environ)
        if key := self._plugin.secret("BRV_API_KEY"):  # the profile's own key (its .env), as `main` reads it
            env["BRV_API_KEY"] = key
        env["PATH"] = str(Path(brv).parent) + os.pathsep + env.get("PATH", "")
        try:
            done = subprocess.run([brv, *args], capture_output=True, text=True, encoding="utf-8", errors="replace",
                                  timeout=timeout, cwd=self._cwd, env=env, stdin=subprocess.DEVNULL, check=False)
        except subprocess.TimeoutExpired:
            return False, f"brv timed out after {timeout}s"
        except OSError as error:
            return False, str(error) if not isinstance(error, FileNotFoundError) else "brv CLI not found"
        out, err = done.stdout.strip(), done.stderr.strip()
        return (True, out) if done.returncode == 0 else (False, err or out or f"brv exited {done.returncode}")

    def _query(self, query: str) -> tuple[bool, str]:
        return self._run(["query", "--", query.strip()[:5000]], QUERY_TIMEOUT)

    def _curate(self, content: str) -> tuple[bool, str]:
        return self._run(["curate", "--", content], CURATE_TIMEOUT)

    def _curate_later(self, content: str, what: str, done: str = "") -> threading.Thread:
        def work() -> None:
            try:
                self._curate(content)
                if done:
                    self._plugin.log.info(done)
            finally:
                with self._idle:
                    self._pending -= 1
                    if not self._pending:
                        self._idle.notify_all()

        thread = threading.Thread(target=work, name=f"brv-{what}", daemon=True)
        with self._idle:
            self._pending += 1
        thread.start()
        return thread

    # --- the turn --------------------------------------------------------------------------------------------

    def prefetch(self, query: str, *, session_id: str = "") -> str:
        """Asked before the model call, so the context is ready for it (waits for `brv query`, 10 s at most)."""
        if not query or len(query.strip()) < MIN_QUERY:
            return ""
        ok, out = self._query(query)
        out = out.strip() if ok else ""
        return f"## ByteRover Context\n{out}" if len(out) > MIN_OUTPUT else ""

    def sync_turn(self, user: str, assistant: str, *, session_id: str = "") -> None:
        self._turns += 1
        if not self._auto or len(user.strip()) < MIN_QUERY:
            return
        if self._last_sync is not None and self._last_sync.is_alive():  # one curation of a turn at a time
            self._last_sync.join(timeout=5.0)
        self._last_sync = self._curate_later(f"User: {user[:2000]}\nAssistant: {assistant[:2000]}", "sync")

    def on_memory_write(self, action: str, target: str, content: str, metadata: JsonMapping) -> None:
        if self._auto and action in {"add", "replace"} and content:
            label = "User profile" if target == "user" else "Agent memory"
            self._curate_later(f"[{label}] {content}", "memwrite")

    def on_pre_compress(self, messages: Sequence[JsonMapping]) -> str:
        if not self._auto or not messages:
            return ""
        parts = [f"{m.get('role', '')}: {str(m.get('content', ''))[:500]}" for m in messages[-10:]
                 if m.get("role") in {"user", "assistant"} and isinstance(m.get("content"), str)
                 and str(m.get("content")).strip()]
        if parts:
            self._curate_later("[Pre-compression context]\n" + "\n".join(parts), "flush",
                               done=f"ByteRover pre-compression flush: {len(parts)} messages")
        return ""

    # --- the tools -------------------------------------------------------------------------------------------

    def get_tool_schemas(self) -> Sequence[JsonMapping]:
        return [QUERY_SCHEMA, CURATE_SCHEMA, STATUS_SCHEMA]

    def handle_tool_call(self, name: str, args: JsonMapping, **kwargs: object) -> str:
        tools: dict[str, tuple[str, str, Callable[[str], tuple[bool, str]], Callable[[str], dict]]] = {
            "brv_query": ("query", "Query failed", self._query, _found),
            "brv_curate": ("content", "Curate failed", self._curate,
                           lambda _: {"result": "Memory curated successfully."}),
            "brv_status": ("", "Status check failed", lambda _: self._run(["status"], 15), lambda out: {"status": out}),
        }
        if name not in tools:
            return _error(f"Unknown tool: {name}")
        arg, failed, run, answer = tools[name]
        value = str(args.get(arg) or "") if arg else ""
        if arg and not value:
            return _error(f"{arg} is required")
        ok, out = run(value)
        return json.dumps(answer(out)) if ok else _error(out or failed)

    def shutdown(self) -> None:
        with self._idle:
            self._idle.wait_for(lambda: self._pending == 0, timeout=10.0)


def _found(output: str) -> dict:
    output = output.strip()
    if len(output) < MIN_OUTPUT:
        return {"result": "No relevant memories found."}
    return {"result": output[:8000] + "\n\n[... truncated]" if len(output) > 8000 else output}


def open_provider(plugin: Plugin) -> ByteRover:
    return ByteRover(plugin)
