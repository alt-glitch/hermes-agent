"""DuckDuckGo through the optional `ddgs` package (no key, search only).

`ddgs` can block inside native code while holding the GIL, so a search runs in a disposable child
process with a hard deadline, started and killed through the one spawn primitive.
"""

import json
import logging
import os
import sys
from typing import Any

from hermes.core import units
from hermes.model import Cancel
from hermes.tools.exec import child_environ
from hermes.tools.exec.spawn import run
from hermes.tools.web import shapes as shp
from hermes.tools.web.settings import WebSettings

logger = logging.getLogger("hermes.tools.web")

TIMEOUT_S = 30
_WORKER = """
import json, sys
request = json.load(sys.stdin)
try:
    from ddgs import DDGS
    rows = []
    with DDGS(timeout=10) as client:
        for i, hit in enumerate(client.text(request["query"], max_results=request["limit"])):
            if i >= request["limit"]:
                break
            rows.append({"title": str(hit.get("title", "")), "url": str(hit.get("href") or hit.get("url") or ""),
                         "description": str(hit.get("body", "")), "position": i + 1})
    json.dump({"ok": True, "results": rows}, sys.stdout)
except Exception as exc:
    json.dump({"ok": False, "error": f"{type(exc).__name__}: {exc}"}, sys.stdout)
"""


def available() -> bool:
    import importlib.util

    try:
        return importlib.util.find_spec("ddgs") is not None
    except (ImportError, ValueError):
        return False


def search(s: WebSettings, query: str, limit: int, cancel: Cancel | None = None) -> shp.SearchReply:
    if not available():
        return shp.search_fail("ddgs package is not installed — run `pip install ddgs`")
    env = child_environ(s.environ)
    env["PYTHONPATH"] = os.pathsep.join(p for p in sys.path if p)
    request = json.dumps({"query": query, "limit": max(1, int(limit))}).encode()
    stop = cancel or Cancel()
    try:
        done = run([sys.executable, "-I", "-c", _WORKER], cwd=str(s.home), env=env, timeout=units.seconds(TIMEOUT_S),
                   stdin=request,
                   merge=False, stop=lambda: stop.is_set)
    except OSError as error:
        return shp.search_fail(f"DuckDuckGo search failed: {error}")
    if done.interrupted:
        return shp.search_fail("DuckDuckGo search interrupted")
    if done.timed_out:
        return shp.search_fail(f"DuckDuckGo search timed out after {TIMEOUT_S}s — DuckDuckGo may be rate-limiting or "
                               "slow. Try again later or switch to a different search provider.")
    try:
        envelope: Any = json.loads(done.output.decode("utf-8", "replace").strip() or "null")
    except ValueError:
        return shp.search_fail("DuckDuckGo search failed: DDGS worker returned invalid JSON")
    if not isinstance(envelope, dict) or not envelope.get("ok"):
        error = envelope.get("error") if isinstance(envelope, dict) else None
        return shp.search_fail(f"DuckDuckGo search failed: {error or 'DDGS worker failed'}")
    return shp.search_ok(list(envelope.get("results") or []))
