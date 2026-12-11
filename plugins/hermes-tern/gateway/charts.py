"""Writes the spec of a background process's live chart with the side-task model ``tern_charts``.

The frontend (``frontend/src/processes/widgets/author.ts``) calls ``plugin.call {plugin: "hermes-tern",
method: "charts.author", session, params}`` once per process that has run for a while with output::

    {"job": "<id>", "system": "...", "user": "..."}

The call answers at once with ``{"job": "<id>"}``: the gateway serves one connection's requests in
order, and a model call can take a minute, which would hold up the pane's prompts. The model call
runs in a thread here. Its reply goes to the viewers of that session as the event ``charts.authored``
(``plugin.event``), with ``job`` and one of:

- ``answer``: the spec (a JSON object; the frontend validates it against the spec schema and the
  process's output, and asks once more with the errors when it does not fit);
- ``rejected``: ``{"answer", "errors"}``, when the model's text is not one JSON object (the frontend
  asks once more with the errors);
- ``unavailable``: no auxiliary model is configured;
- ``error``: anything else (the frontend counts it as one failed attempt).

The request is JSON mode without a schema: small open models answer a pasted schema with the schema
itself (Llama 3.1 8B, Gemma 3 12B and Qwen3 14B did, every time, retry included). The system prompt
documents the spec with examples instead.

The user text (the command and samples of its output) is redacted before it is sent. The task is
``tern_charts`` (declared in plugin.toml), so ``auxiliary.tern_charts`` in config.yaml picks its model;
without it, Hermes' side-task chain does (the main model first).
"""

from __future__ import annotations

import contextvars
import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from hermes_plugin import NoModel, Plugin, RpcCall, RpcError

logger = logging.getLogger(__name__)

TASK = "tern_charts"
METHOD = "charts.author"
EVENT = "charts.authored"
MAX_TOKENS = 3000
TIMEOUT_S = 90
# Model calls at once, across the gateway's panes; more wait their turn, up to MAX_PENDING in all.
WORKERS = 2
MAX_PENDING = 8
# The pane stops waiting after 120 s (author.ts REQUEST_TIMEOUT_MS), queue time included: a call
# that waited too long in the queue is answered at once instead of spending a model request.
DEADLINE_S = 110
MIN_CALL_S = 20
# Bounds on what a caller may send (any client this gateway authenticated can call the method).
MAX_JOB_CHARS = 64
MAX_TEXT_CHARS = 64 * 1024

INSTRUCTIONS = "Write the widget spec for this background process, as one JSON object."

_pool: ThreadPoolExecutor | None = None
_pool_lock = threading.Lock()
_pending = 0


def _executor() -> ThreadPoolExecutor:
    global _pool
    with _pool_lock:
        if _pool is None:
            _pool = ThreadPoolExecutor(max_workers=WORKERS, thread_name_prefix="tern-charts")
        return _pool


def _text(params: dict, key: str) -> str:
    value = params.get(key)
    if not isinstance(value, str) or not value.strip() or len(value) > MAX_TEXT_CHARS:
        raise RpcError(f"{key} must be a non-empty string of at most {MAX_TEXT_CHARS} characters")
    return value


def write_spec(plugin: Plugin, system: str, user: str, timeout: float = TIMEOUT_S) -> dict[str, Any]:
    """One model request; the reply as the event carries it (without ``job``)."""
    try:
        result = plugin.complete(TASK, system, f"{INSTRUCTIONS}\n\n{plugin.redact(user)}", json=True,
                                 max_tokens=MAX_TOKENS, timeout=timeout)
    except NoModel:
        return {"unavailable": True}
    except Exception as error:
        return {"error": f"{type(error).__name__}: {error}"}
    if result.data is None:
        return {"rejected": {"answer": result.text or "", "errors": ["the answer is not one JSON object"]}}
    return {"answer": dict(result.data)}


def author(params: dict, call: RpcCall) -> dict[str, str]:
    session_id, plugin = call.session_id, call.plugin
    if not session_id:
        raise RpcError("charts.author needs the session whose viewers get the reply")
    job = params.get("job")
    if not isinstance(job, str) or not job or len(job) > MAX_JOB_CHARS:
        raise RpcError(f"job must be a non-empty string of at most {MAX_JOB_CHARS} characters")
    system, user = _text(params, "system"), _text(params, "user")

    global _pending
    with _pool_lock:
        if _pending >= MAX_PENDING:
            raise RuntimeError(f"{MAX_PENDING} chart requests are already waiting; try again later")
        _pending += 1
    admitted = time.monotonic()

    def run() -> None:
        global _pending
        try:
            left = DEADLINE_S - (time.monotonic() - admitted)
            if left < MIN_CALL_S:
                reply = {"error": "the request waited too long for a free model slot"}
            else:
                reply = write_spec(plugin, system, user, timeout=min(TIMEOUT_S, left))
        except Exception as error:
            reply = {"error": f"{type(error).__name__}: {error}"}
        finally:
            with _pool_lock:
                _pending -= 1
        try:
            plugin.emit(session_id, EVENT, {"job": job, **reply})
        except Exception:
            logger.debug("hermes-tern: chart reply for %s not delivered", session_id, exc_info=True)

    # The thread keeps the call's context (the profile Hermes bound for this call).
    _executor().submit(contextvars.copy_context().run, run)
    return {"job": job}
