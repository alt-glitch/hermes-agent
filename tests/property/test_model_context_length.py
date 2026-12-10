"""CTX-LENGTH: a model id resolves to its own table row, whatever decorates it, and an endpoint is probed
once per kind.

* Decorations: a vendor prefix (also one the table itself scopes rows to, so ``zai-org/glm-5.3`` is
  ``glm-5.3``, not ``zai-org/glm-5``), a trailing date (``-YYYYMMDD``, ``-MMDD``), an OpenRouter routing
  variant (``:nitro``, ``:floor``, ``:free``) and any change of case leave a key's window unchanged.
* Siblings: an id never resolves to a key whose version is longer than its own (``glm-5`` is not
  ``glm-5.2``; ``grok-4-20260101`` is not ``grok-4.20``), whatever the trailing date.
* Probe once: repeated and concurrent resolutions of one model on one endpoint send each probe at most
  once, against a real local HTTP server that counts requests, whether the server answers, fails, or
  looks like Ollama.
"""

import json
import threading
import datetime
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from hypothesis import example, given, settings, strategies as st

from providers.metadata import DEFAULT_CONTEXT_LENGTHS, ModelId, get_model_context_length, table_lookup

KEYS = sorted(DEFAULT_CONTEXT_LENGTHS)
ROWS = {key.lower(): value for key, value in DEFAULT_CONTEXT_LENGTHS.items()}
LINEUP_DEFAULTS = [key for key in KEYS if key.endswith("-")]
VENDORS = ["", "acme/", "openrouter/", "accounts/fireworks/models/", "Vendor-AI/", "zai-org/", "deepseek-ai/",
           "moonshotai/"]
VARIANTS = ["", ":nitro", ":floor", ":free"]
# A lineup default (``solar-``) answers bare names that continue with a word no other row names.
LINEUP_WORDS = ["zeta", "chat", "flash", "lite"]

dates = st.one_of(
    st.just(""),
    st.dates(min_value=datetime.date(1900, 1, 1), max_value=datetime.date(2099, 12, 31)).map(lambda d: f"-{d:%Y%m%d}"),
    st.dates().map(lambda d: f"-{d:%m%d}"),
)
cases = st.one_of(st.none(), st.integers(min_value=0, max_value=2**64 - 1))  # None: as the vendor spells it


def decorate(key: str, vendor: str, date: str, variant: str, case: int | None) -> str:
    name, sep, rest = key.partition(":")
    if key in LINEUP_DEFAULTS:
        name += LINEUP_WORDS[len(date) % len(LINEUP_WORDS)]
    text = f"{vendor}{name}{date}{sep}{rest}{variant}"
    if case is None:
        return text
    return "".join(ch.upper() if case >> (i % 64) & 1 else ch.lower() for i, ch in enumerate(text))


def own_row(key: str, vendor: str, variant: str) -> int:
    """A decorated spelling that is itself a row (``glm-5.2`` + ``:free``, ``zai-org/`` + ``glm-5``)
    answers with that row."""
    spellings = (f"{vendor}{key}{variant}", f"{vendor}{key}", f"{key}{variant}", key)
    return next(ROWS[s.lower()] for s in spellings if s.lower() in ROWS)


@settings(max_examples=600, deadline=None)
@given(key=st.sampled_from(KEYS), vendor=st.sampled_from(VENDORS), date=dates, variant=st.sampled_from(VARIANTS),
       case=cases)
@example(key="glm-5", vendor="", date="-20250101", variant="", case=0)
@example(key="grok-4", vendor="", date="-20260101", variant="", case=0)
@example(key="deepseek-ai/DeepSeek-V3.2", vendor="", date="", variant="", case=None)
@example(key="zai-org/GLM-5", vendor="", date="", variant="", case=None)
@example(key="glm-5.2", vendor="", date="", variant=":free", case=0)
@example(key="solar-", vendor="", date="", variant="", case=0)
@example(key="glm-5.3", vendor="zai-org/", date="", variant="", case=None)
def test_decorated_key_resolves_to_its_row(key, vendor, date, variant, case):
    probe = decorate(key, vendor, date, variant, case)
    hit = table_lookup(probe)
    assert hit is not None and hit[1] == own_row(key, vendor, variant), (probe, hit)


def _truncated(key: str) -> str:
    """*key* without its last version component (``glm-5.2`` -> ``glm-5``), or *key* when it ends on a word."""
    name, sep, rest = key.partition(":")
    parsed = ModelId.parse(name)
    if not parsed.name_tokens or not parsed.name_tokens[-1][1].isdigit() or len(parsed.version) < 2:
        return key
    cut = name.rstrip("0123456789").rstrip("-._")
    return f"{cut}{sep}{rest}"


@settings(max_examples=600, deadline=None)
@given(key=st.sampled_from(KEYS), truncate=st.booleans(), date=dates, variant=st.sampled_from(VARIANTS))
@example(key="glm-5", truncate=False, date="-20250101", variant="")
@example(key="grok-4", truncate=False, date="-20260101", variant="")
@example(key="glm-5.2", truncate=True, date="-0101", variant="")
@example(key="grok-4.20", truncate=True, date="-20260101", variant="")
def test_never_resolves_to_a_longer_version(key, truncate, date, variant):
    probe = decorate(_truncated(key) if truncate else key, "", date, variant, 0)
    hit = table_lookup(probe)
    if hit is not None:
        matched, asked = ModelId.parse(hit[0]).version, ModelId.parse(probe).version
        assert len(matched) <= len(asked), (probe, hit)


class _Counting(BaseHTTPRequestHandler):
    """``GET /v1/models`` answers ``listing`` (or fails with ``status``); ``POST /api/show`` answers ``show``."""

    hits: Counter
    listing: dict
    status: int
    show: dict

    def _send(self, status: int, body: dict) -> None:
        payload = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_GET(self):
        self.hits[f"GET {self.path}"] += 1
        if self.path == "/v1/models":
            self._send(self.status, self.listing if self.status == 200 else {"error": "boom"})
        else:
            self._send(404, {"error": "not found"})

    def do_POST(self):
        self.hits[f"POST {self.path}"] += 1
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        self._send(200, self.show) if self.path == "/api/show" else self._send(404, {"error": "not found"})

    def log_message(self, format, *args):
        pass


SERVERS = {
    "openai-compatible": (200, {"object": "list", "data": [{"id": "bench-model", "object": "model"}]}, {}),
    "failing": (500, {}, {}),
    "ollama": (200, {"object": "list", "data": [{"id": "bench-model", "object": "model", "owned_by": "library"}]},
               {"parameters": "num_ctx 131072", "model_info": {"general.architecture": "llama",
                                                                "llama.context_length": 131072}}),
}


@pytest.fixture(params=sorted(SERVERS))
def counting_server(request):
    status, listing, show = SERVERS[request.param]
    handler = type("Handler", (_Counting,), {"hits": Counter(), "listing": listing, "status": status, "show": show})
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}/v1", handler.hits
    finally:
        server.shutdown()
        server.server_close()


def test_repeated_resolutions_probe_each_kind_once(counting_server):
    base_url, hits = counting_server

    def resolve(_):
        return get_model_context_length("bench-model", base_url=base_url)

    with ThreadPoolExecutor(max_workers=8) as pool:
        answers = list(pool.map(resolve, range(16)))
    answers += [resolve(i) for i in range(8)]

    assert len(set(answers)) == 1, answers
    assert hits, "the endpoint was never asked"
    assert all(count == 1 for count in hits.values()), dict(hits)
