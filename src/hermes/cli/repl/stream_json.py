"""The JSON-lines contract for a single query, from before setup to the process exit code.

The original stdout belongs exclusively to this writer. Human diagnostics, including setup prompts
and messages from plugins, use stderr. We consume the same turn events as the terminal.
"""

import json
import sys
import time
from collections.abc import Callable
from contextlib import redirect_stdout, suppress
from typing import TYPE_CHECKING

from hermes.agent import TextDelta, ToolFinished, ToolStarted, TurnEnded, UsageReported
from hermes.cli.context import NotBuilt, not_built_message
from hermes.core.json import parse_object
from hermes.core.redact import Mode, Redactor
from hermes.tools import Status

if TYPE_CHECKING:
    from typing import TextIO

    from hermes.agent import Event
    from hermes.cli.context import Context


class Stream:
    def __init__(self, output: TextIO, model: str) -> None:
        self._output = output
        self._start = time.monotonic()
        self._calls: dict[str, float] = {}
        self._tokens = {"input": 0, "output": 0, "total": 0, "cache_read": 0, "cache_write": 0}
        self._redactor = Redactor()
        self.session = ""
        self.text = ""
        self.error = ""
        self._emit("system", subtype="init", model=model, session_id="")

    def _emit(self, kind: str, **fields: object) -> None:
        record = {"type": kind, **fields, "timestamp": time.time_ns() // 1_000_000}
        with suppress(OSError):  # the reader stopped before the turn did
            self._output.write(json.dumps(record, ensure_ascii=False, allow_nan=False) + "\n")
            self._output.flush()

    def event(self, event: Event) -> None:
        match event:
            case TextDelta(text=text) if text:
                self._emit("text", text=text)
            case ToolStarted(call=call):
                self._calls[call.id] = time.monotonic()
                fields: dict[str, object] = {}
                with suppress(ValueError, RecursionError):
                    args = self._redactor.walk(parse_object(call.arguments))
                    json.dumps(args, allow_nan=False)  # Reject a float overflow before building the record.
                    fields["input"] = args
                self._emit("tool_use", name=call.name, tool_call_id=call.id, **fields)
            case ToolFinished(call=call, status=status, content=content):
                now = time.monotonic()
                duration = now - self._calls.pop(call.id, now)
                output = self._redactor.redact(content, Mode(force=True))
                if len(output) > 5000:
                    output = output[:5000] + "..."
                self._emit("tool_result", name=call.name, tool_call_id=call.id, output=output,
                           duration_ms=int(duration * 1000), is_error=status is not Status.OK)
            case UsageReported(usage=u):
                self._tokens["input"] += u.prompt_tokens
                self._tokens["output"] += u.completion_tokens
                self._tokens["total"] += u.total_tokens
                self._tokens["cache_read"] += u.cache_read_tokens
            case TurnEnded(result=result):
                self.text = result.text
                self.error = result.error

    def finish(self, code: int) -> int:
        error = self._redactor.redact(self.error, Mode(force=True, urls=True)) if self.error else ""
        self._emit("result", session_id=self.session, exit_code=code, text=self.text, tokens=self._tokens,
                   duration_ms=int((time.monotonic() - self._start) * 1000), **({"error": error} if error else {}))
        print(f"\nsession_id: {self.session}", file=sys.stderr)
        return code


def run(ctx: Context, chat: Callable[[Context, Stream], int]) -> int:
    args = ctx.args
    if not (getattr(args, "query", None) or getattr(args, "query_file", None)):
        print("Error: --format stream-json requires -q/--query.", file=sys.stderr)
        return 2
    if getattr(args, "tui", False) or getattr(args, "tui_native", False):
        print("Error: --format stream-json cannot be used with --tui.", file=sys.stderr)
        return 2
    stream = Stream(sys.stdout, getattr(args, "model", None) or "")
    with redirect_stdout(sys.stderr):
        try:
            code = chat(ctx, stream)
        except KeyboardInterrupt:
            code = 130
        except SystemExit as exc:
            code = exc.code if isinstance(exc.code, int) and exc.code else 1
        except NotBuilt as exc:
            code, stream.error = 2, not_built_message(exc.what).strip()
        except Exception as exc:  # Even an unexpected plugin initialization failure must close the protocol.
            code, stream.error = 1, f"credentials or agent init failed ({type(exc).__name__})"
    if code and not stream.error and code != 130:
        stream.error = "credentials or agent init failed"
    return stream.finish(code)
