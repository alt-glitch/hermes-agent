"""The programs execute_code ships into the child: the session kernel runner, and the `hermes_tools`
module scripts import (helpers plus one stub per sandbox tool).

The kernel speaks over its original stdin and stdout, kept on private descriptors: the host sends
one JSON line per message (`cell`, `reply`), the kernel answers with frames
`\\n<sentinel> <length>\\n<json>` (`call`, `done`). Every other byte on stdout is output a cell's
subprocesses wrote; the cell's own `print` is captured in-process. Fd 0 is /dev/null for the cell,
so nothing the cell starts can read the protocol."""

# Signatures, docstrings and argument maps: what `help(hermes_tools.<tool>)` shows a script.
STUBS: dict[str, tuple[str, str, str]] = {
    "web_search": ("query: str, limit: int = 5",
                   "Search the web. Returns dict with data.web list of {url, title, description}.",
                   '{"query": query, "limit": limit}'),
    "web_extract": ("urls: list, char_limit: int = None",
                    "Extract content from URLs (no LLM summarization). Returns dict with results list of {url, title, "
                    "content, error}. Pages over char_limit (default 15000) are head+tail truncated with the full text "
                    "stored on disk; the content footer gives the path. content is markdown.",
                    '{"urls": urls, "char_limit": char_limit}'),
    "read_file": ("path: str, offset: int = 1, limit: int = 2000",
                  'Read a file (1-indexed lines). Returns dict with "content" and "total_lines".',
                  '{"path": path, "offset": offset, "limit": limit}'),
    "write_file": ("path: str, content: str, cross_profile: bool = False",
                   "Write content to a file (always overwrites). Returns dict with status.",
                   '{"path": path, "content": content, "cross_profile": cross_profile}'),
    "search_files": ('pattern: str, target: str = "content", path: str = ".", file_glob: str = None, limit: int = 50, '
                     'offset: int = 0, output_mode: str = "content", context: int = 0, order: str = "discovery"',
                     'Search file contents (target="content") or find files by name (target="files"). Returns dict '
                     'with "matches".',
                     '{"pattern": pattern, "target": target, "path": path, "file_glob": file_glob, "limit": limit, '
                     '"offset": offset, "output_mode": output_mode, "context": context, "order": order}'),
    "patch": ("path: str = None, old_string: str = None, new_string: str = None, replace_all: bool = False, "
              "mode: str = None, patch: str = None, cross_profile: bool = False",
              "Targeted find-and-replace (path + old_string + new_string) or a V4A multi-file patch (patch alone). "
              "Returns dict with status.",
              '{"path": path, "old_string": old_string, "new_string": new_string, "replace_all": replace_all, '
              '"mode": mode, "patch": patch, "cross_profile": cross_profile}'),
    "terminal": ("command: str, timeout: int = None, workdir: str = None",
                 'Run a shell command (foreground only). Returns dict with "output" and "exit_code".',
                 '{"command": command, "timeout": timeout, "workdir": workdir}'),
}

_HELPERS = '''
def json_parse(text: str):
    """json.loads that tolerates control characters and a UTF-8 BOM (terminal() and web_extract() output)."""
    if isinstance(text, str) and text.startswith("\\ufeff"):
        text = text[1:]
    return json.loads(text, strict=False)


def shell_quote(s: str) -> str:
    """shlex.quote for dynamic text in terminal() commands: terminal(f"echo {shell_quote(x)}")."""
    return shlex.quote(s)


def retry(fn, max_attempts=3, delay=2):
    """Call fn until it returns, up to max_attempts times, sleeping delay * 2**attempt between tries."""
    error = None
    for attempt in range(max_attempts):
        try:
            return fn()
        except Exception as exc:
            error = exc
            if attempt < max_attempts - 1:
                time.sleep(delay * (2 ** attempt))
    raise error


def _decoded(raw):
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        return raw
'''

_KERNEL_CALL = '''
def _call(tool, args):
    import hermes_kernel_channel
    return _decoded(hermes_kernel_channel.call(tool, args))
'''

_FILE_CALL = '''
from weakref import WeakSet

_rpc = (os.environ.get("HERMES_RPC_DIR"), os.environ.get("HERMES_RPC_TOKEN", ""))
_seq = [0]
_seq_lock = threading.Lock()
_stale = WeakSet()


def _bind(directory, token):
    global _rpc
    with _seq_lock:
        _rpc = directory, token
        _stale.update(t for t in threading.enumerate() if t is not threading.main_thread())


def _call(tool, args):
    with _seq_lock:
        directory, token = _rpc
        if not directory or threading.current_thread() in _stale:
            return {"error": "This tool call belongs to an inactive cell."}
        _seq[0] += 1
        seq = _seq[0]
    request, response = os.path.join(directory, "req_%06d" % seq), os.path.join(directory, "res_%06d" % seq)
    fd = os.open(request + ".tmp", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump({"tool": tool, "args": args, "seq": seq, "token": token}, fh)
    os.rename(request + ".tmp", request)
    deadline, pause = time.monotonic() + 300, 0.05
    while not os.path.exists(response):
        if _rpc[0] != directory:
            return {"error": "This tool call belongs to an inactive cell."}
        if time.monotonic() > deadline:
            raise RuntimeError("RPC timeout: no response for %s after 300s" % tool)
        time.sleep(pause)
        pause = min(pause * 1.2, 0.25)
    with open(response, encoding="utf-8") as fh:
        raw = fh.read()
    os.unlink(response)
    return _decoded(json.loads(raw))
'''


def tools_module(tools: frozenset[str], transport: str) -> str:
    """The `hermes_tools` source: helpers, the transport's `_call`, and a stub per sandbox tool."""
    head = '"""Hermes tools for execute_code scripts (generated)."""\nimport json, os, shlex, threading, time\n'
    stubs = "".join(f'\n\ndef {name}({sig}):\n    """{doc}"""\n    return _call({name!r}, {args})\n'
                    for name, (sig, doc, args) in sorted(STUBS.items()) if name in tools)
    return head + _HELPERS + (_KERNEL_CALL if transport == "kernel" else _FILE_CALL) + stubs


_PROGRAM_CALL = '''

class ToolError(Exception):
    """A tool call failed: .tool, .arguments, .status ("error", "denied", "invalid", "budget", "stopped", ...),
    .message (what the tool said)."""

    def __init__(self, tool, arguments, status, message):
        shown = ", ".join("%s=%r" % (k, v) for k, v in (arguments or {}).items() if v is not None)
        super().__init__("%s(%s): %s" % (tool, shown[:200], message))
        self.tool, self.arguments, self.status, self.message = tool, arguments, status, message


_rpc = _call


def _call(tool, args):
    reply = _rpc(tool, args)
    if not isinstance(reply, dict) or "ok" not in reply:
        raise ToolError(tool, args, "error", reply.get("error", "") if isinstance(reply, dict) else str(reply))
    if not reply["ok"]:
        raise ToolError(tool, args, reply.get("status", "error"), reply.get("error", ""))
    return _decoded(reply["result"])


def call_tool(name, **arguments):
    """Call any tool of this conversation by name (one tool_search found too). Returns its result like the
    functions here, and raises ToolError when it fails."""
    return _call(name, arguments)
'''


def program_module(functions: str, transport: str) -> str:
    """The code-mode `hermes_tools` source: helpers, the transport, `ToolError`, `call_tool` and *functions*
    (`signatures.function` of each tool the program may call)."""
    head = ('"""Hermes tools for execute_code programs (generated)."""\nfrom __future__ import annotations\n'
            "import json, os, shlex, threading, time\n")
    return head + _HELPERS + (_KERNEL_CALL if transport == "kernel" else _FILE_CALL) + _PROGRAM_CALL + functions


_LOCAL = r'''"""Hermes execute_code session kernel (generated): one cell per request, state kept between cells."""
import contextlib, io, itertools, json, os, queue, sys, threading, traceback, types
from weakref import WeakSet

_SENTINEL = os.environ.pop("HERMES_KERNEL_SENTINEL").encode()
_proto_in = os.fdopen(os.dup(0), "rb")
_proto_out = os.dup(1)
_null = os.open(os.devnull, os.O_RDONLY)
os.dup2(_null, 0)
os.close(_null)
sys.stdin = open(os.devnull)
_write_lock = threading.Lock()
_cells = queue.Queue()
_replies = {}
_ids = itertools.count(1)
_retired = WeakSet()


def _frame(message):
    body = json.dumps(message, ensure_ascii=False).encode("utf-8", "surrogatepass")
    data = b"\n" + _SENTINEL + b" " + str(len(body)).encode() + b"\n" + body
    with _write_lock:
        view = memoryview(data)
        while view:
            view = view[os.write(_proto_out, view):]


def _read():
    for line in _proto_in:
        try:
            message = json.loads(line)
        except ValueError:
            continue
        if message.get("t") == "reply" and message.get("id") in _replies:
            _replies[message["id"]].put(message.get("result", ""))
        elif message.get("t") == "cell":
            _cells.put(message)
    _cells.put(None)
    for waiting in list(_replies.values()):
        waiting.put('{"error": "Agent process disconnected"}')


def call(tool, args):
    """One tool call through the host; blocks until its answer arrives."""
    if threading.current_thread() in _retired:
        return json.dumps({"error": "No active execute_code cell: the cell this kernel call "
                                     "belonged to has settled, so its tool authority is retired."})
    call_id = next(_ids)
    box = _replies[call_id] = queue.Queue(1)
    try:
        _frame({"t": "call", "id": call_id, "tool": tool, "args": args})
        return box.get()
    finally:
        _replies.pop(call_id, None)


_channel = types.ModuleType("hermes_kernel_channel")
_channel.call = call
sys.modules["hermes_kernel_channel"] = _channel
'''

_CELL = r'''
_CAP = 5_000_000
NAMESPACE = {"__name__": "__main__", "__builtins__": __builtins__}
_sources = {}


def _edited(report):
    """Name a changed import once. A reload gives it a different spec."""
    edits = []
    for name, module in list(sys.modules.items()):
        try:
            fields = object.__getattribute__(module, "__dict__")
            path, spec = fields.get("__file__"), fields.get("__spec__")
            if not isinstance(name, str) or not isinstance(path, str) or not path.endswith(".py"):
                continue
            if (path.startswith(os.path.dirname(os.__file__) + os.sep) or
                    "site-packages" in path or "dist-packages" in path):
                continue
            stamp = os.stat(path).st_mtime_ns
        except (AttributeError, OSError, TypeError, ValueError):
            continue
        last = _sources.get(name)
        if last is None or last[0] is not spec:
            _sources[name] = spec, stamp
        elif report and last[1] != stamp:
            edits.append(name)
            _sources[name] = spec, stamp
    return sorted(edits)


def _clip(text):
    return text if len(text) <= _CAP else text[:_CAP]


def _run(code):
    stale = _edited(True)
    try:
        started_in = os.getcwd()
    except OSError:
        started_in = ""
    out, err = io.StringIO(), io.StringIO()
    status, trace = "ok", ""
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            exec(compile(code, "<cell>", "exec"), NAMESPACE)
    except SystemExit as exc:
        status, trace = "exit", "SystemExit: " + repr(exc.code)
    except BaseException:
        status, trace = "error", traceback.format_exc()
    _edited(False)
    return {"t": "done", "status": status, "stale_modules": stale,
            "stdout": _clip(out.getvalue()), "stderr": _clip(err.getvalue()),
            "traceback": trace, "cwd": started_in}
'''


KERNEL = _LOCAL + _CELL + r'''
def main():
    threading.Thread(target=_read, daemon=True).start()
    while (cell := _cells.get()) is not None:
        os.environ.update(cell.get("skill_env", {}))
        result = _run(cell.get("code", ""))
        _retired.update(t for t in threading.enumerate() if t is not threading.main_thread())
        result["execution_count"] = cell.get("n", 0)
        _frame(result)
        if result["status"] == "exit":
            break
    sys.stdout.flush()
    os._exit(0)


main()
'''


REMOTE_KERNEL = r'''"""Hermes session kernel using atomic files inside a private remote directory."""
import contextlib, io, json, os, shutil, sys, tempfile, time, traceback
import hermes_tools
''' + _CELL + r'''

_root = os.path.dirname(os.path.abspath(__file__))
_idle = float(sys.argv[1])
_request = os.path.join(_root, "cell")
_done = os.path.join(_root, "done")


def _capture(cell):
    # Subprocesses write directly to the descriptors. Never put their output in the job log.
    with tempfile.TemporaryFile(dir=_root) as out, tempfile.TemporaryFile(dir=_root) as err:
        saved = os.dup(1), os.dup(2)
        try:
            os.dup2(out.fileno(), 1)
            os.dup2(err.fileno(), 2)
            result = _run(cell["code"])
        finally:
            for fd, old in enumerate(saved, 1):
                os.dup2(old, fd)
                os.close(old)
        for key, stream in (("stdout", out), ("stderr", err)):
            stream.seek(0)
            result[key] = _clip(result[key] + stream.read(_CAP).decode("utf-8", "replace"))
        return result


def main():
    with open(os.path.join(_root, "ready"), "w") as fh:
        fh.write(str(os.getpid()))
    since = time.monotonic()
    while True:
        if not os.path.exists(_request):
            if time.monotonic() - since > _idle:
                return
            time.sleep(0.05)
            continue
        with open(_request, encoding="utf-8") as fh:
            cell = json.load(fh)
        os.unlink(_request)
        directory = os.path.join(_root, cell["rpc"])
        os.mkdir(directory, 0o700)
        hermes_tools._bind(directory, cell["token"])
        try:
            result = _capture(cell)
        finally:
            hermes_tools._bind(None, "")
            shutil.rmtree(directory, ignore_errors=True)
        with open(_done + ".tmp", "w", encoding="utf-8") as fh:
            json.dump(result, fh)
        os.replace(_done + ".tmp", _done)
        if result["status"] == "exit":
            return
        since = time.monotonic()


main()
os._exit(0)
'''
