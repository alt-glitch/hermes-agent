"""API 1.6 browser members through the real host and a real session: `browser_page` backends, `ToolCall.redact`,
`Plugin.check_url` and side tasks with pictures.

A stand-in plugin `pager` drives a real headless Chromium over CDP with its own connection (as Camofox drives its
server): `page_open` opens the login page and from then on its `browser_page` backend holds the conversation's page.
What each test holds is `main`'s behaviour for a plugin browser (agent/browser_page_backend.py, tools/browser_vault_
tool.py `_page_backend`/`_page_eval`, the camofox plugin's camofox_policy.py and camofox_tools.py): browser_vault fills
the page the plugin holds, ahead of CDP; a secret script's failure on that page reaches the result only in fixed
words; a vault-filled value is masked in the plugin's own tool output; a navigation is refused by the browser tools'
floors with their words; `browser_vision`'s side task sends the screenshot and takes `auxiliary.vision`'s temperature
unless its own block sets one (fd5df5fe8e).
"""

import json
import subprocess
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest
from hermes_plugin import ManifestError, parse_manifest
from tests.e2e.fake_provider import requests
from tests.integration.test_agent_delegation import ONE_SHOT, provider
from tests.integration.test_tools_browser_exec import CHROME
from tests.integration.waiting import until

from hermes.agent import Session
from hermes.tools.browser.cdp import Connection
from hermes.tools.browser.vault.store import VaultStore

PASSWORD = "hunter2-Correct-Horse-Battery"
LOGIN = (b"<title>login</title><form><input type=email name=email placeholder=Email>"
         b"<input type=password name=pw autocomplete=current-password><button>Go</button></form>")

MANIFEST = """\
[plugin]
id = "pager"
name = "Pager"
version = "1.0.0"
api = "1.6"

[settings.fail_secret]
type = "boolean"
default = false

[[tool]]
name = "page_open"
description = "Open the login page."
parameters = { type = "object", properties = {} }
handler = "pager:page_open"

[[tool]]
name = "page_read"
description = "Read the page's fields."
parameters = { type = "object", properties = {} }
handler = "pager:page_read"

[[tool]]
name = "url_check"
description = "Judge URLs."
parameters = { type = "object", properties = { urls = { type = "array" }, private_ok = { type = "boolean" } } }
handler = "pager:url_check"

[[tool]]
name = "look"
description = "Describe a screenshot."
parameters = { type = "object", properties = {} }
handler = "pager:look"

[[tool]]
name = "look_bare"
description = "Describe a screenshot, no system prompt."
parameters = { type = "object", properties = {} }
handler = "pager:look_bare"

[[task]]
name = "pager_vision"
label = "Pager vision"
inherit = "vision"

[[backend]]
family = "browser_page"
name = "pager"
label = "Pager"
factory = "pager:pages"
"""

CODE = """\
import json

from hermes_plugin.browser import PageBackend
from hermes.tools.browser.cdp import Connection

OPEN = {}   # session id -> (connection, CDP page session): what this stand-in browser holds


def _page():
    where = json.loads(open(_where).read())
    connection = Connection(where["ws"], {}, lambda *a: None)
    target = connection.call("Target.createTarget", {"url": "about:blank"})["targetId"]
    session = connection.call("Target.attachToTarget", {"targetId": target, "flatten": True})["sessionId"]
    connection.call("Page.navigate", {"url": where["url"]}, session=session)   # returns once the page commits
    return connection, session, where["url"]


def _eval(held, expression):
    reply = held[0].call("Runtime.evaluate", {"expression": expression, "returnByValue": True}, session=held[1])
    if reply.get("exceptionDetails"):
        raise RuntimeError("page script failed: " + expression[:80])
    return (reply.get("result") or {}).get("value")


def page_open(args, call):
    held = OPEN[call.session_id] = _page()
    ready = f"location.href === {json.dumps(held[2])} && document.readyState === 'complete'"
    while not _eval(held, ready):
        pass
    return {"opened": _eval(held, "location.href")}


def page_read(args, call):
    held = OPEN[call.session_id]
    fields = _eval(held, "JSON.stringify([...document.querySelectorAll('input')].map(e => [e.name, e.value]))")
    return call.redact("fields: " + fields)


def url_check(args, call):
    out = []
    for url in args["urls"]:
        verdict = call.plugin.check_url(url, private_ok=args.get("private_ok", True))
        refusal = verdict.refusal
        out.append([verdict.url, None if refusal is None else
                    [refusal.message, refusal.host, refusal.rule, refusal.source]])
    return out


def look(args, call):
    answer = call.plugin.complete("pager_vision", "You describe screenshots.", "What is on the page?",
                                  images=[("image/png", b"\\x89PNG-bytes")], temperature=0.1, timeout=120)
    return answer.text


def look_bare(args, call):
    return call.plugin.complete("pager_vision", "", "Bare question?", images=[("image/png", b"x")]).text


class Pages(PageBackend):
    def __init__(self, plugin):
        self.plugin = plugin

    def has_page(self, session_id):
        return session_id in OPEN

    def evaluate(self, session_id, expression, *, secret):
        if secret and self.plugin.settings["fail_secret"]:
            raise RuntimeError("the server refused: " + expression)
        return _eval(OPEN[session_id], expression)


def pages(plugin):
    return Pages(plugin)
"""


@pytest.fixture
def site() -> Iterator[str]:
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.send_header("Content-Length", str(len(LOGIN)))
            self.end_headers()
            self.wfile.write(LOGIN)

        def log_message(self, format: str, *args: Any) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    server.server_close()


@pytest.fixture
def chromium(tmp_path: Path) -> Iterator[str]:
    """A headless Chromium's browser-level CDP endpoint."""
    profile = tmp_path / "chromium"
    argv = [str(CHROME), "--headless=new", "--remote-debugging-port=0", f"--user-data-dir={profile}", "--no-sandbox",
            "--no-zygote", "--single-process", "--disable-gpu", "about:blank"]
    process = subprocess.Popen(argv, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        port_file = profile / "DevToolsActivePort"
        until(lambda: port_file.is_file() and len(port_file.read_text().splitlines()) == 2, timeout=30)
        port, path = port_file.read_text().splitlines()
        yield f"ws://127.0.0.1:{port}{path}"
    finally:
        process.kill()
        process.wait()


def install(home: Path, where: Path, settings: str = "") -> None:
    folder = home / "plugins" / "pager"
    folder.mkdir(parents=True)
    (folder / "plugin.toml").write_text(MANIFEST)
    (folder / "pager.py").write_text(f"_where = {str(where)!r}\n" + CODE)
    with (home / "config.yaml").open("a") as config:
        config.write("plugins:\n  enabled: [pager]\n"
                     + (f"  entries:\n    pager:\n      settings:\n{settings}" if settings else ""))


def tool_results(session: Session) -> list[Any]:
    """Each tool result as the tool returned it: JSON parsed, a browser tool's data boundary taken off."""
    out: list[Any] = []
    for row in session.transcript.messages:
        if row.get("role") != "tool":
            continue
        text = str(row["content"])
        if text.startswith("<untrusted_tool_result"):
            text = text.removesuffix("</untrusted_tool_result>").partition(">")[2].strip().partition("\n\n")[2]
        try:
            out.append(json.loads(text))
        except ValueError:
            out.append(text)
    return out


def call(name: str, **arguments: Any) -> dict:
    return {"tool_calls": [{"name": name, "arguments": arguments}]}


def _fill_through_the_plugin_page(tmp_path: Path, site: str, ws: str, settings: str = "") -> tuple[list, list]:
    where = tmp_path / "where.json"
    where.write_text(json.dumps({"ws": ws, "url": f"{site}/login"}))
    queue: list[dict] = []
    with provider(tmp_path, {"": queue}) as (home, environ, work, _log):
        install(home.path, where, settings)
        item = VaultStore(home.path).add("login", "Test site", {"identifier_type": "email",
                                                                "identifier": "me@example.com",
                                                                "password": PASSWORD}, site)
        queue += [call("page_open"), call("browser_vault", action="fill", handle=item.id), call("page_read"),
                  {"text": "done"}]
        with Session.open(home, environ=environ, cwd=work, options=ONE_SHOT) as session:
            session.run_turn("Sign in.")
            results = tool_results(session)
    connection = Connection(ws, {}, lambda *a: None)
    try:
        pages = [t for t in connection.call("Target.getTargets")["targetInfos"] if t["url"].startswith(site)]
        attached = connection.call("Target.attachToTarget", {"targetId": pages[0]["targetId"], "flatten": True})
        reply = connection.call("Runtime.evaluate", {"expression": "document.querySelector('[name=pw]').value",
                                                     "returnByValue": True}, session=attached["sessionId"])
    finally:
        connection.close()
    return results, [reply["result"].get("value")]


@pytest.mark.platforms("linux")
@pytest.mark.skipif(not CHROME.is_file(), reason="no Chromium here")
def test_the_vault_fills_the_page_a_plugin_browser_holds_and_the_plugin_masks_what_it_filled(
        tmp_path: Path, site: str, chromium: str) -> None:
    results, (on_page,) = _fill_through_the_plugin_page(tmp_path, site, chromium)
    opened, filled, read = results
    assert opened["opened"] == f"{site}/login"
    assert filled["success"] is True and filled["filled_fields"] == 2 and filled["origin"] == site, filled
    assert on_page == PASSWORD   # the page itself holds the password ...
    assert PASSWORD not in json.dumps(read) and "me@example.com" in json.dumps(read)  # ... the model never sees it


@pytest.mark.platforms("linux")
@pytest.mark.skipif(not CHROME.is_file(), reason="no Chromium here")
def test_a_secret_script_failing_on_the_plugin_page_is_told_in_fixed_words(
        tmp_path: Path, site: str, chromium: str) -> None:
    results, (on_page,) = _fill_through_the_plugin_page(tmp_path, site, chromium, "        fail_secret: true\n")
    filled = results[1]
    assert filled == {"success": False, "error_type": "eval_failed",
                      "error": "The Pager browser could not run the vault script"}, filled
    assert PASSWORD not in json.dumps(results) and on_page == ""


def test_check_url_refuses_with_the_browser_tools_words(tmp_path: Path) -> None:
    secret = "https://example.com/cb?key=sk-ant-api03-" + "A" * 40
    urls = ["http://169.254.169.254/latest/meta-data", secret, "https://ads.blocked.example/x",
            "http://127.0.0.1:8080/admin", "HTTP://bücher.example/p"]
    config = ("security:\n  website_blocklist:\n    enabled: true\n    domains: ['*.blocked.example']\n")
    queue = [call("url_check", urls=urls), call("url_check", urls=["http://127.0.0.1:8080/admin"], private_ok=False),
             {"text": "done"}]
    with provider(tmp_path, {"": queue}, config) as (home, environ, work, _log):
        install(home.path, tmp_path / "unused.json")
        with Session.open(home, environ=environ, cwd=work, options=ONE_SHOT) as session:
            session.run_turn("Check.")
            local, remote = tool_results(session)
    metadata, leaked, blocked, private, fine = local
    assert metadata[1] == ["Blocked: URL targets a cloud metadata endpoint", "", "", ""]
    assert leaked[1] == ["Blocked: URL contains what appears to be an API key or token. Secrets must not be sent in "
                         "URLs.", "", "", ""]
    assert blocked[1][0].startswith("Blocked by website policy") and blocked[1][1:] == [
        "ads.blocked.example", "*.blocked.example", "config"], blocked
    assert private[1] is None and fine == ["http://xn--bcher-kva.example/p", None]  # as the browser requests it
    assert remote == [["http://127.0.0.1:8080/admin", ["Blocked: URL targets a private or internal address", "", "",
                                                       ""]]]


@pytest.mark.parametrize(("aux", "temperature"), [
    ("  vision:\n    temperature: 0.7\n    timeout: 45\n", 0.7),
    ("  vision:\n    temperature: 0.7\n  pager_vision:\n    temperature: 0.3\n", 0.3),
    ("", 0.1),
])
def test_a_side_task_sends_the_picture_and_takes_the_inherited_temperature(
        tmp_path: Path, aux: str, temperature: float) -> None:
    config = f"auxiliary:\n{aux}" if aux else ""
    with provider(tmp_path, {"": [call("look"), call("look_bare"), {"text": "done"}]}, config) as (
            home, environ, work, log):
        install(home.path, tmp_path / "unused.json")
        with Session.open(home, environ=environ, cwd=work, options=ONE_SHOT) as session:
            session.run_turn("Look.")
            answer, _bare = tool_results(session)
        bodies = [entry["body"] for entry in requests(log)]
    side = [b for b in bodies if not b.get("tools") and "You describe screenshots." in json.dumps(b)]
    assert len(side) == 1, answer
    content = side[0]["messages"][-1]["content"]
    assert content[0] == {"type": "text", "text": "What is on the page?"}
    assert content[1] == {"type": "image_url", "image_url": {"url": "data:image/png;base64,iVBORy1ieXRlcw=="}}
    assert side[0]["temperature"] == temperature
    (bare,) = [b for b in bodies if not b.get("tools") and "Bare question?" in json.dumps(b)]
    assert [m["role"] for m in bare["messages"]] == ["user"]   # an empty system prompt sends none (main's vision call)


@pytest.mark.parametrize(("api", "inherit", "problem"), [
    ("1.6", "vision", None),
    ("1.6", "browsing", "task[0].inherit"),
    ("1.5", "vision", "task[0].inherit"),
])
def test_a_task_inherits_only_one_of_hermes_side_tasks_from_api_1_6(api: str, inherit: str,
                                                                    problem: str | None) -> None:
    text = (f'[plugin]\nid = "p"\nname = "P"\nversion = "1"\napi = "{api}"\n\n'
            f'[[task]]\nname = "p_vision"\nlabel = "P"\ninherit = "{inherit}"\n')
    if problem is None:
        assert parse_manifest(text).tasks[0].inherit == "vision"
        return
    with pytest.raises(ManifestError) as raised:
        parse_manifest(text)
    assert problem in str(raised.value)
