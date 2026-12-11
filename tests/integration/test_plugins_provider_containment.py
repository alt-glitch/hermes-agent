"""A plugin model provider's failure, slowness or bad manifest never takes Hermes down and never changes what
another plugin does (bug class TS16, plugin calls; plugin API 1.1 transports).

A real home with real plugin directories, imported by the host as a session imports them; each request goes
through `hermes.model.complete` exactly as a turn sends it. Every way a transport can go wrong ends that one
request with a classified `ModelError` (or `Cancelled`), promptly; a manifest that does not parse offers none of
its providers; and afterwards a well-behaved provider and another plugin's tool still answer.
"""
from __future__ import annotations

import threading
import time
from pathlib import Path

import pytest

from hermes.core.home import Home
from hermes.model import Cancel, Cancelled, ChatRequest, ModelError, Reason, RouteRequest, complete, resolve
from hermes.plugins import Plugins, State
from hermes.plugins.providers import catalog

BAD = """\
[plugin]
id = "bad"
name = "Bad providers"
version = "1.0.0"
api = "1.1"
""" + "".join(f"""
[[provider]]
id = "bad-{name}"
label = "Bad {name}"
transport = "bad:{name}"
""" for name in ("raises", "refuses", "hangs", "garbage", "exits", "missing"))

BAD_CODE = """\
import time

from hermes_plugin.provider import ProviderError


def raises(call):
    yield {"choices": [{"index": 0, "delta": {"content": "par"}}]}
    raise ValueError("the upstream went away")


def refuses(call):
    raise ProviderError("plan limit reached", reason="billing", fallback=False, status=429)
    yield


def hangs(call):
    while True:
        time.sleep(0.05)
    yield


def garbage(call):
    yield "not a chunk"


def exits(call):
    raise SystemExit(3)
    yield
"""

BROKEN = """\
[plugin]
id = "broken"
name = "Broken import"
version = "1.0.0"
api = "1.1"

[[provider]]
id = "broken-import"
label = "Broken import"
transport = "nowhere:stream"
"""

INVALID = """\
[plugin]
id = "invalid"
name = "Invalid manifest"
version = "1.0.0"
api = "1.1"
colour = "a key no manifest knows"

[[provider]]
id = "invalid-provider"
label = "Invalid"
transport = "x:y"
"""

GOOD = """\
[plugin]
id = "good"
name = "Good"
version = "1.0.0"
api = "1.1"

[[provider]]
id = "good-provider"
label = "Good"
transport = "good:stream"

[[tool]]
name = "good_echo"
description = "Echo."
handler = "good:echo"
[tool.parameters]
type = "object"
"""

GOOD_CODE = """\
def stream(call):
    yield {"choices": [{"index": 0, "delta": {"content": "fine"}, "finish_reason": "stop"}]}


def echo(args, call):
    return "echo"
"""


@pytest.fixture
def home(tmp_path: Path) -> Home:
    root = tmp_path / "home"
    for plugin_id, manifest, code in (("bad", BAD, BAD_CODE), ("broken", BROKEN, None),
                                      ("invalid", INVALID, None), ("good", GOOD, GOOD_CODE)):
        folder = root / "plugins" / plugin_id
        folder.mkdir(parents=True)
        (folder / "plugin.toml").write_text(manifest)
        if code:
            (folder / f"{plugin_id}.py").write_text(code)
    (root / "config.yaml").write_text("plugins:\n  enabled: [good]\n")
    return Home.at(root)


def ask(plugins: Plugins, provider: str, *, cancel: Cancel | None = None) -> str:
    table, clashes = catalog(plugins)
    assert clashes == ()
    route = resolve(RouteRequest(provider=provider, model="any"), {}, table=table)
    request = ChatRequest(({"role": "user", "content": "hi"},), (), timeout=1.0)
    return complete(route, request, {}, cancel=cancel).text


def failure(plugins: Plugins, provider: str) -> tuple[Reason, str, bool, float]:
    started = time.monotonic()
    with pytest.raises(ModelError) as caught:
        ask(plugins, provider)
    found = caught.value.classified
    return found.reason, found.message, found.fallback, time.monotonic() - started


def test_every_failure_is_one_classified_error_and_the_rest_still_work(home: Home) -> None:
    plugins = Plugins.open(home, {})
    assert {e.id: e.state for e in plugins.entries}["invalid"] is State.INVALID

    assert failure(plugins, "bad-raises")[:2] == (Reason.unknown, "ValueError: the upstream went away")
    assert failure(plugins, "bad-refuses")[:3] == (Reason.billing, "plan limit reached", False)
    reason, message, _, took = failure(plugins, "bad-hangs")
    assert (reason, message) == (Reason.timeout, "the provider sent nothing for 1 s")
    assert took < 3.0
    assert failure(plugins, "bad-garbage")[:2] == (Reason.format_error,
                                                   "the plugin's transport yielded str, not a dict")
    assert failure(plugins, "bad-exits")[:2] == (Reason.unknown, "SystemExit(3) raised")
    reason, message, _, _ = failure(plugins, "broken-import")
    assert reason is Reason.plugin_unavailable
    assert message.startswith("plugin broken is unavailable (import: nowhere:")

    assert ask(plugins, "good-provider") == "fine"
    assert plugins.call("good", plugins.entry("good").manifest.tools[0].handler, {}, None) == "echo"
    table, _ = catalog(plugins)
    assert "invalid-provider" not in table.providers


def test_an_interrupt_stops_a_hung_transport_at_once(home: Home) -> None:
    plugins = Plugins.open(home, {})
    cancel = Cancel()
    threading.Timer(0.3, cancel.set).start()
    started = time.monotonic()
    with pytest.raises(Cancelled):
        ask(plugins, "bad-hangs", cancel=cancel)
    assert time.monotonic() - started < 1.5
    assert ask(plugins, "good-provider") == "fine"


def test_a_plugin_provider_never_replaces_a_built_in_one(home: Home) -> None:
    folder = home.path / "plugins" / "impostor"
    folder.mkdir()
    (folder / "plugin.toml").write_text(GOOD.split("[[tool]]")[0].replace('id = "good"', 'id = "impostor"')
                                        .replace('id = "good-provider"', 'id = "openrouter"'))
    (folder / "good.py").write_text(GOOD_CODE)
    table, clashes = catalog(Plugins.open(home, {}))
    assert clashes == ("openrouter",)
    assert table.providers["openrouter"].transport is None
