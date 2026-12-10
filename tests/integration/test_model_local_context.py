"""A local server's context window, as each kind of server reports it, over real HTTP.

Each shape is what a real server answers (vLLM, llama.cpp with and without ``/props``, Ollama with and
without ``num_ctx``, LM Studio's native list, generic ``/models`` rows, one that fails), served on a local
port. ``get_model_context_length`` must return the window the server will actually allocate. A
differential against the original code on the same shapes agrees everywhere except llama.cpp with
``/props``: the original read the listing's ``n_ctx_train`` (100,000) before the runtime ``n_ctx`` its own
llama.cpp probe meant to prefer (8,192).
"""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from providers.metadata import get_model_context_length

SHAPES = {
    "vllm": {"GET /version": (200, {"version": "0.8.0"}), "GET /v1/models": (200, {"object": "list", "data": [{"id": "zeta-8b", "object": "model", "owned_by": "vllm", "max_model_len": 32768}]})},
    "llamacpp": {
        "GET /v1/models": (200, {"object": "list", "data": [{"id": "/models/zeta-8b-q4.gguf", "object": "model", "owned_by": "llamacpp", "meta": {"n_ctx_train": 100000, "n_ctx": 8192}}]}),
        "GET /props": (200, {"default_generation_settings": {"n_ctx": 8192}, "n_ctx": 8192}),
        "GET /v1/props": (200, {"default_generation_settings": {"n_ctx": 8192}, "n_ctx": 8192}),
    },
    "llamacpp-no-props": {
        "GET /v1/models": (200, {"object": "list", "data": [{"id": "/models/zeta-8b-q4.gguf", "object": "model", "owned_by": "llamacpp", "meta": {"n_ctx_train": 100000, "n_ctx": 16384}}]}),
    },
    "ollama": {
        "GET /api/tags": (200, {"models": [{"name": "zeta:8b"}]}), "GET /api/version": (200, {"version": "0.6.0"}),
        "GET /v1/models": (200, {"object": "list", "data": [{"id": "zeta:8b", "object": "model", "owned_by": "library"}]}),
        "POST /api/show": (200, {"parameters": "num_ctx 4096\ntemperature 0.7", "model_info": {"general.architecture": "zeta", "zeta.context_length": 40960}}),
    },
    "ollama-no-numctx": {
        "GET /api/tags": (200, {"models": [{"name": "zeta:8b"}]}),
        "GET /v1/models": (200, {"object": "list", "data": [{"id": "zeta:8b", "object": "model", "owned_by": "library"}]}),
        "POST /api/show": (200, {"parameters": "temperature 0.7", "model_info": {"general.architecture": "zeta", "zeta.context_length": 40960}}),
    },
    "lmstudio": {
        "GET /v1/models": (200, {"object": "list", "data": [{"id": "acme/zeta-8b", "object": "model", "owned_by": "organization_owner"}]}),
        "GET /api/v1/models": (200, {"models": [{"key": "acme/zeta-8b", "type": "llm", "max_context_length": 100000, "loaded_instances": [{"id": "acme/zeta-8b", "config": {"context_length": 24000}}]}]}),
        "GET /api/v0/models": (200, {"data": [{"id": "acme/zeta-8b", "type": "llm", "max_context_length": 100000, "loaded_context_length": 24000, "state": "loaded"}]}),
    },
    "generic-context-length": {"GET /v1/models": (200, {"object": "list", "data": [{"id": "zeta-8b", "object": "model", "context_length": 65536}]})},
    "generic-context-window-nested": {"GET /v1/models": (200, {"object": "list", "data": [{"id": "zeta-8b", "object": "model", "top_provider": {"context_length": 49152}}]})},
    "generic-two-models": {"GET /v1/models": (200, {"object": "list", "data": [{"id": "other", "context_length": 8192}, {"id": "zeta-8b", "context_length": 98304}]})},
    "generic-no-window": {"GET /v1/models": (200, {"object": "list", "data": [{"id": "zeta-8b", "object": "model"}]})},
    "anthropic-compat-detail": {
        "GET /v1/models": (200, {"object": "list", "data": [{"id": "zeta-8b", "object": "model", "owned_by": "vllm"}]}),
        "GET /v1/models/zeta-8b": (200, {"id": "zeta-8b", "max_input_tokens": 200000, "max_tokens": 64000}),
    },
    "failing": {},
}

# Model asked of each shape (default ``zeta-8b``), and the window it must resolve to.
MODELS = {"llamacpp": "zeta-8b-q4", "llamacpp-no-props": "zeta-8b-q4", "ollama": "zeta:8b", "ollama-no-numctx": "zeta:8b",
          "lmstudio": "acme/zeta-8b"}
WINDOWS = {"vllm": 32768, "llamacpp": 8192, "llamacpp-no-props": 100000, "ollama": 4096, "ollama-no-numctx": 40960,
           "lmstudio": 24000, "generic-context-length": 65536, "generic-context-window-nested": 49152,
           "generic-two-models": 98304, "generic-no-window": 256000, "anthropic-compat-detail": 256000, "failing": 256000}


def _serve(routes: dict) -> ThreadingHTTPServer:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def _answer(self, method: str) -> None:
            if length := int(self.headers.get("Content-Length") or 0):
                self.rfile.read(length)
            status, body = routes.get(f"{method} {self.path.split('?')[0].rstrip('/')}", (404, {"error": "not found"}))
            data = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            self._answer("GET")

        def do_POST(self):
            self._answer("POST")

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


@pytest.mark.parametrize("provider", ["custom", ""])
@pytest.mark.parametrize("shape", sorted(SHAPES))
def test_a_local_server_resolves_the_window_it_allocates(shape, provider):
    server = _serve(SHAPES[shape])
    try:
        url = f"http://127.0.0.1:{server.server_address[1]}/v1"
        assert get_model_context_length(MODELS.get(shape, "zeta-8b"), base_url=url, provider=provider) == WINDOWS[shape]
    finally:
        server.shutdown()
        server.server_close()
