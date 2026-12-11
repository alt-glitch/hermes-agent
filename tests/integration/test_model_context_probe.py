"""The live context-window probe: one request to the endpoint's catalog, after the conversation started,
kept in the file `main` keeps.

`contracts/intended/fixtures/provider_wire_context.json` holds `main`'s answers, captured with its
network replaced (`_refs/tmp/model-wire/scripts/capture_context.py`): the window its
`_resolve_endpoint_context_length` takes from each `/models` payload (one GET of `{base}/models`), and
the windows its `get_cached_context_length` reads from a `context_length_cache.yaml` this module wrote.
"""
from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

from hermes.model import ChatRequest, RouteRequest, complete, context_window, resolve
from hermes.model.context_probe import CACHE_FILE, cached_windows, probe_context

MAIN = json.loads((Path(__file__).resolve().parents[2] / "contracts" / "intended" / "fixtures"
                   / "provider_wire_context.json").read_text(encoding="utf-8"))
CHAT_OK = (b'data: {"choices": [{"index": 0, "delta": {"content": "hi"}}]}\n\n'
           b'data: {"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]}\n\ndata: [DONE]\n\n')


class Endpoint:
    """An OpenAI-compatible stand-in: GET /v1/models serves *catalog*, POST answers a chat reply."""

    def __init__(self, catalog: dict[str, Any]) -> None:
        self.seen: list[tuple[str, str, str]] = []
        endpoint = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                endpoint.seen.append(("GET", self.path, self.headers.get("Authorization") or ""))
                body = json.dumps(catalog).encode() if self.path == "/v1/models" else b"{}"
                self.send_response(200 if self.path == "/v1/models" else 404)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self) -> None:
                self.rfile.read(int(self.headers["Content-Length"]))
                endpoint.seen.append(("POST", self.path, self.headers.get("Authorization") or ""))
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Content-Length", str(len(CHAT_OK)))
                self.end_headers()
                self.wfile.write(CHAT_OK)

            def log_message(self, format: str, *args: Any) -> None:
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}/v1"

    def __enter__(self) -> Endpoint:
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        return self

    def __exit__(self, *args: Any) -> None:
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def endpoint() -> Iterator[Endpoint]:
    with Endpoint(MAIN["payloads"]["exact"]["payload"]) as server:
        yield server


def _route(url: str, model: str = "my-model"):
    return resolve(RouteRequest(provider="custom", model=model, base_url=url, api_key="sk-x"), {})


def test_the_first_chat_request_is_the_first_request(endpoint: Endpoint, tmp_path: Path) -> None:
    """`main` sends up to 13 metadata requests to a custom endpoint before its first chat request
    (`_refs/tmp/model-wire/captures/repair/*.json`, `all_urls`); the rewrite sends none."""
    complete(_route(endpoint.url), ChatRequest(({"role": "user", "content": "hi"},), ()), {})
    assert [(method, path) for method, path, _ in endpoint.seen] == [("POST", "/v1/chat/completions")]


def test_one_probe_after_the_reply_is_kept_and_read_back(endpoint: Endpoint, tmp_path: Path) -> None:
    route = _route(endpoint.url)
    assert probe_context(route, {}, tmp_path) == MAIN["payloads"]["exact"]["window"]
    assert probe_context(route, {}, tmp_path) == MAIN["payloads"]["exact"]["window"]
    assert endpoint.seen == [("GET", "/v1/models", "Bearer sk-x")], "one request per endpoint and model"
    cache = cached_windows(tmp_path)
    assert context_window("my-model", "custom", base_url=endpoint.url, cache=cache) == 131072
    assert context_window("my-model", "custom", 50_000, base_url=endpoint.url, cache=cache) == 50_000
    assert (tmp_path / CACHE_FILE).read_text(encoding="utf-8").startswith("context_lengths:\n")


@pytest.mark.parametrize("name", sorted(MAIN["payloads"]))
def test_the_window_taken_from_a_catalog_is_mains(name: str, tmp_path: Path) -> None:
    case = MAIN["payloads"][name]
    seen: list[str] = []

    def fetch(url: str, headers: Any, timeout: float) -> Any:
        seen.append(url)
        return case["payload"]

    route = _route("https://llm.example.com/v1", case["model"])
    assert probe_context(route, {}, tmp_path, fetch=fetch) == case["window"]
    assert seen == ["https://llm.example.com/v1/models"]


def test_main_reads_the_windows_this_module_keeps(tmp_path: Path) -> None:
    from hermes.model.context_probe import _save

    for key in MAIN["reads_rewrite_cache"]:
        _save(tmp_path, key, MAIN["reads_rewrite_cache"][key])
    assert cached_windows(tmp_path) == MAIN["reads_rewrite_cache"]


def test_named_providers_are_not_asked(tmp_path: Path) -> None:
    """Their `/models` states a provider cap, not the window (agent/model_metadata.py:2258-2263)."""
    asked: list[str] = []
    for provider, url in (("deepseek", ""), ("custom", "https://api.deepseek.com/v1"), ("anthropic", "")):
        route = resolve(RouteRequest(provider=provider, model="m", base_url=url, api_key="k"), {})
        assert probe_context(route, {}, tmp_path, fetch=lambda u, h, t: asked.append(u)) is None
    assert asked == []
