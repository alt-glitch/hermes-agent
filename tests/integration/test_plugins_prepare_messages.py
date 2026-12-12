"""An installed provider's optional chat wire preparation, using a disposable plugin and HTTP peer."""

import json
import threading
import time
from collections.abc import Generator
from contextlib import closing, contextmanager
from dataclasses import replace
from pathlib import Path

import pytest
from tests.e2e.fake_provider import requests, serve

from hermes.core import units
from hermes.core.endpoint import Endpoint
from hermes.core.home import Home
from hermes.model import (
    Caller,
    Cancel,
    Cancelled,
    ChatRequest,
    ModelError,
    Reason,
    RouteError,
    RouteRequest,
    build_request,
    complete,
    resolve,
)
from hermes.plugins import Plugins, State
from hermes.plugins.providers import catalog

PLUGIN = '''[plugin]
id = "adjust"
name = "Adjust messages"
api = "1.2"
version = "1.0"

[[provider]]
id = "adjusted"
label = "Adjusted"
wire = "chat"
base_url = "{url}"
key_env = "ADJUSTED_KEY"
prepare_messages = "adjust:prepare"
'''

CODE = '''
from pathlib import Path
import time

record = Path(__file__).with_name("received.json")
def prepare(messages):
    import json
    record.write_text(json.dumps(messages))
    messages[0]["content"][0]["text"] = "adjusted"
    return [{"role":"system","content":"prepared"}, *messages]
'''


@contextmanager
def plugin(root: Path, code: str = CODE, manifest: str = PLUGIN) -> Generator[tuple[Plugins, Path]]:
    log = root / "requests.jsonl"
    peer = serve([{"text": "done"}, {"text": "done"}], log)
    folder = root / "plugins/adjust"
    folder.mkdir(parents=True)
    (folder / "plugin.toml").write_text(manifest.format(url=f"http://127.0.0.1:{peer.server_port}/v1"))
    (folder / "adjust.py").write_text(code)
    plugins = Plugins.open(Home.at(root), {})
    try:
        yield plugins, log
    finally:
        plugins.close()
        peer.shutdown()
        peer.server_close()


ROUTE = RouteRequest(provider="adjusted", model="gpt-5-test")
KEY = {"ADJUSTED_KEY": "synthetic-session-token"}


def message(timeout: float = 2) -> ChatRequest:
    user = {"role": "user", "content": [{"type": "text", "text": "original"}], "message_id": "private-id"}
    return ChatRequest((user,), (), timeout=units.seconds(timeout))


def test_preparation_is_lazy_and_applies_to_each_real_send_only(tmp_path: Path) -> None:
    with plugin(tmp_path) as (plugins, log):
        table, _ = catalog(plugins)
        route = resolve(ROUTE, KEY, table=table)
        request = message()
        before = json.dumps(request.messages)
        received = tmp_path / "plugins/adjust/received.json"
        build_request(route, request)
        assert not received.exists()
        for _ in range(2):
            complete(route, request, KEY)
            assert json.dumps(request.messages) == before
            assert json.loads(received.read_text()) == [{"role": "user", "content": [{"type": "text",
                                                                                      "text": "original"}]}]
            received.unlink()
        rows = requests(log)
        assert len(rows) == 2
        for row in rows:
            assert row["body"]["messages"] == [
                {"role": "developer", "content": "prepared"},
                {"role": "user", "content": [{"type": "text", "text": "adjusted"}]}]
            assert row["headers"]["authorization"] == "Bearer synthetic-session-token"
            assert row["body"]["model"] == "gpt-5-test"
        with pytest.raises(RouteError):
            resolve(RouteRequest(provider="auto", model="other"), KEY, table=table)
        with pytest.raises(RouteError):
            resolve(RouteRequest(provider="adjusted", model="other", base_url="http://127.0.0.1:1/v1"),
                    KEY, table=table)
        assert not received.exists()


@pytest.mark.parametrize("api", ["1.0", "1.1"])
def test_earlier_chat_declarations_remain_data_only(tmp_path: Path, api: str) -> None:
    source = PLUGIN.replace('api = "1.2"', f'api = "{api}"').replace('prepare_messages = "adjust:prepare"\n', "")
    with plugin(tmp_path, CODE, source) as (plugins, log):
        route = resolve(ROUTE, KEY, table=catalog(plugins)[0])
        complete(route, message(), KEY)
        assert requests(log)[0]["body"]["messages"] == [
            {"role": "user", "content": [{"type": "text", "text": "original"}]}]
        assert not (tmp_path / "plugins/adjust/received.json").exists()


@pytest.mark.parametrize("invalid", ["version", "responses", "transport", "lookalike", "userinfo"])
def test_hook_must_declare_chat_and_the_corresponding_api(tmp_path: Path, invalid: str) -> None:
    source = {"version": PLUGIN.replace("1.2", "1.1"), "responses": PLUGIN.replace('"chat"', '"responses"'),
              "lookalike": PLUGIN.replace("{url}", "http://localhost.invalid/v1"),
              "userinfo": PLUGIN.replace("{url}", "https://localhost@other.invalid/v1"),
              "transport": PLUGIN.replace('wire = "chat"', 'transport = "adjust:stream"')}[invalid]
    with plugin(tmp_path, manifest=source) as (plugins, _):
        entry = plugins.entry("adjust")
        assert entry and entry.state is State.INVALID
        assert any("prepare_messages" in reason for reason in entry.problems)


@pytest.mark.parametrize("broken", [
    'raise SystemExit("private message")',
    'return {"messages": messages}',
    'return [{"role":"system", "content":object()}]',
    'return [{"role":"system", "content":float("nan")}]',
    'return [{"role":"system", "content":"ok", 1:"secret", "1":"ambiguous"}]',
    'return [{"role":"user", "content":[{"type":"text", "nested": {2:"ambiguous"}}]}]',
    'return [1]',
    'time.sleep(2)',
])
def test_invalid_or_timed_out_preparation_fails_before_http_and_never_echoes_input(
        tmp_path: Path, broken: str) -> None:
    code = CODE.replace('return [{"role":"system","content":"prepared"}, *messages]', broken)
    with plugin(tmp_path, code) as (plugins, log):
        route = resolve(ROUTE, KEY, table=catalog(plugins)[0])
        request = message(0.25)
        before = json.dumps(request.messages)
        then = time.monotonic()
        with pytest.raises(ModelError) as failed:
            complete(route, request, KEY)
        assert time.monotonic() - then < 1.5
        assert failed.value.classified.reason is Reason.plugin_unavailable
        assert not failed.value.classified.fallback
        assert "private" not in str(failed.value)
        assert not requests(log)
        assert json.dumps(request.messages) == before


@pytest.mark.parametrize("budget", [0, -1])
def test_no_time_left_never_activates_the_hook(tmp_path: Path, budget: int) -> None:
    with plugin(tmp_path) as (plugins, log):
        route = resolve(ROUTE, KEY, table=catalog(plugins)[0])
        with pytest.raises(ModelError) as failed:
            complete(route, message(budget), KEY)
        assert failed.value.classified.reason is Reason.plugin_unavailable
        assert not (tmp_path / "plugins/adjust/received.json").exists()
        assert not requests(log)


@pytest.mark.parametrize("change", ["profile", "plugin", "disabled"])
def test_a_stale_choice_cannot_disclose_messages(tmp_path: Path, change: str) -> None:
    with plugin(tmp_path) as (plugins, log):
        route = resolve(ROUTE, KEY, table=catalog(plugins)[0])
        marker = tmp_path / "profiles_run_elsewhere/default.json"
        folder = tmp_path / "plugins/adjust"
        if change == "plugin":
            folder.rename(tmp_path / "previous")
            folder.mkdir()
        elif change == "disabled":
            (tmp_path / "config.yaml").write_text("plugins:\n  disabled: [adjust]\n")
        else:
            marker.parent.mkdir()
            marker.write_text('{"plugin":"elsewhere"}')
        with pytest.raises(ModelError):
            complete(route, message(), KEY)
        assert not (folder / "received.json").exists()
        assert not requests(log)


@pytest.mark.parametrize("changed", ["provider", "endpoint"])
def test_modified_route_cannot_invoke_the_original_hook(tmp_path: Path, changed: str) -> None:
    with plugin(tmp_path) as (plugins, log):
        route = resolve(ROUTE, KEY, table=catalog(plugins)[0])
        route = (replace(route, provider="other") if changed == "provider" else
                 replace(route, endpoint=Endpoint.parse(route.endpoint.url + "/other")))
        with pytest.raises(ModelError):
            complete(route, message(), KEY)
        assert not (tmp_path / "plugins/adjust/received.json").exists()
        assert not requests(log)


def test_disabled_during_preparation_stops_the_request_and_its_fallback(tmp_path: Path) -> None:
    code = CODE.replace('    import json', '    import json\n'
                        '    (record.parents[2]/"config.yaml").write_text("plugins: {disabled: [adjust]}")')
    with plugin(tmp_path, code) as (plugins, log):
        table, _ = catalog(plugins)
        route = resolve(ROUTE, KEY, table=table)
        backup = RouteRequest(provider="custom", model="backup", base_url=route.endpoint.url, api_key="fake")
        with closing(Caller(route, KEY, table=table, chain=(backup,))) as caller, pytest.raises(ModelError):
            caller.complete(message())
        assert (tmp_path / "plugins/adjust/received.json").exists()
        assert not requests(log)


def test_cancel_does_not_wait_for_the_hook_to_return(tmp_path: Path) -> None:
    code = "import time\ndef prepare(messages):\n    time.sleep(3)\n    return messages\n"
    with plugin(tmp_path, code) as (plugins, log):
        route = resolve(ROUTE, KEY, table=catalog(plugins)[0])
        signal = Cancel()
        timer = threading.Timer(0.2, signal.set)
        then = time.monotonic()
        timer.start()
        try:
            with pytest.raises(Cancelled):
                complete(route, message(10), KEY, cancel=signal)
        finally:
            timer.cancel()
        assert time.monotonic() - then < 1.5
        assert not requests(log)
