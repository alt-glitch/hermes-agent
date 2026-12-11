"""The page a browser sign-in lands on, byte for byte against `main`'s renderer
(`hermes_cli/oauth_callback_page.py`), and the headers it is sent with, through the real loopback."""
from __future__ import annotations

import importlib.util
import threading
import urllib.request

import pytest
from main_tree import CHECKOUT, requires_main

from hermes.model.credentials.login._flow import Loopback, callback_page


def _main_page():
    assert CHECKOUT is not None
    path = CHECKOUT / "hermes_cli" / "oauth_callback_page.py"
    spec = importlib.util.spec_from_file_location("main_callback_page", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@requires_main
@pytest.mark.parametrize("error", [None, "access_denied", "server_error"])
@pytest.mark.parametrize("provider", ["OpenAI Codex", "OpenRouter"])
def test_callback_page_matches_main(provider: str, error: str | None) -> None:
    main = _main_page()
    server = Loopback("127.0.0.1", 0, "/cb", callback_page(provider))
    waiter = threading.Thread(target=server.wait, args=(10.0,))
    waiter.start()
    query = f"error={error}" if error else "code=c&state=s"
    with urllib.request.urlopen(f"http://127.0.0.1:{server.port}/cb?{query}", timeout=10) as reply:
        body, headers = reply.read(), reply.headers
    waiter.join()
    assert body.decode() == main.render_provider_callback_page(provider, error=error)
    assert {k: headers[k] for k in main.CALLBACK_SECURITY_HEADERS} == main.CALLBACK_SECURITY_HEADERS
