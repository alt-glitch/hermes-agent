"""web_search and web_extract through the tool surface and dispatch, against a local stand-in for
Tavily (`TAVILY_BASE_URL`), with real files under the profile home: the search memo, the extract
cache and its index, the saved full text a truncated page points at, the refusals before any fetch,
and a vendor-reported redirect to a private address refused after the fetch. The HTTP client's own
guard (every hop and every connection judged) is driven against a real local server."""

import json
from pathlib import Path
from typing import Any

import pytest
from tests.integration.standin_http import Reply, StandIn

from hermes.core.config.store import ConfigStore
from hermes.core.home import Home
from hermes.model import ToolCall
from hermes.tools import SurfaceContext
from hermes.tools.net import Blocked, Http, Refusal, UrlPolicy
from hermes.tools.registry.dispatch import run as run_tool
from hermes.tools.registry.surface import build as build_surface
from hermes.tools.registry.types import ConversationState, ToolContext

PAGE = "# Title\n\nSome text.\n"


def _ctx(root: Path, stand: StandIn, config: str = "") -> tuple[ToolContext, Any]:
    home = root / ".hermes"
    home.mkdir(parents=True, exist_ok=True)
    (home / "config.yaml").write_text("web:\n  backend: tavily\n" + config)
    environ = {"HOME": str(root), "HERMES_HOME": str(home), "TAVILY_API_KEY": "tvly-test",
               "TAVILY_BASE_URL": f"{stand.url}/tavily"}
    cfg = ConfigStore(home).load(lookup=environ.get)
    surface = build_surface(SurfaceContext(platform="cli", model="m", provider="custom", oneshot=False, config=cfg,
                                           environ=environ, enabled_toolsets=("web",)))
    ctx = ToolContext(home=Home.at(home), cwd=root, environ=environ, config=cfg, session_id="s", platform="cli",
                      state=ConversationState())
    return ctx, surface


def _run(ctx: ToolContext, surface: Any, name: str, args: dict[str, Any]) -> Any:
    return json.loads(run_tool(ToolCall("c1", name, json.dumps(args)), surface, ctx).content)


def test_search_is_served_once_per_query_and_bucket(tmp_path: Path) -> None:
    routes = {"/tavily/search": Reply({"results": [{"title": f"T{i}", "url": f"https://t{i}.example", "content": "c"}
                                                   for i in range(8)]})}
    with StandIn(routes) as stand:
        ctx, surface = _ctx(tmp_path, stand)
        first = _run(ctx, surface, "web_search", {"query": "Otters  Swim", "limit": 3})
        second = _run(ctx, surface, "web_search", {"query": "otters swim", "limit": 7})
    assert [r["position"] for r in first["data"]["web"]] == [1, 2, 3]
    assert len(second["data"]["web"]) == 7
    assert len(stand.requests) == 1 and stand.requests[0].json()["max_results"] == 10
    assert stand.requests[0].headers["authorization"] == "Bearer tvly-test"


def test_extract_caches_on_disk_and_saves_the_full_text_it_cuts(tmp_path: Path) -> None:
    long_page = "\n".join(f"line {i} " + "word " * 10 for i in range(900))
    pages = {"https://example.com/short": PAGE, "https://example.org/long": long_page}

    def extract(request: Any) -> Reply:
        urls = request.json()["urls"]
        return Reply({"results": [{"url": u, "title": "T", "raw_content": pages[u]} for u in urls]})

    with StandIn({"/tavily/extract": extract}) as stand:
        ctx, surface = _ctx(tmp_path, stand)
        urls = list(pages)
        first = _run(ctx, surface, "web_extract", {"urls": urls, "char_limit": 2000})
        again = _run(ctx, surface, "web_extract", {"urls": urls, "char_limit": 2000})
    assert len(stand.requests) == 1
    assert first == again
    short, long = first["results"]
    assert short == {"url": "https://example.com/short", "title": "T", "content": PAGE, "error": None}
    saved = next(line.split(": ", 1)[1] for line in long["content"].splitlines() if line.startswith("Full text saved"))
    assert Path(saved).read_text() == long_page and Path(saved).parent == ctx.home.path / "cache" / "web"
    index = json.loads((ctx.home.path / "cache" / "web" / "extract-index.json").read_text())
    assert {e["url"] for e in index.values()} == set(pages)


def test_refusals_before_any_fetch(tmp_path: Path) -> None:
    with StandIn() as stand:
        blocklist = "security:\n  website_blocklist:\n    enabled: true\n    domains: [example.net]\n"
        ctx, surface = _ctx(tmp_path, stand, blocklist)
        secret = _run(ctx, surface, "web_extract", {"urls": ["https://example.com/?t=ghp_ABCDEFGHIJKLMNOPQRSTUV0123"]})
        mixed = _run(ctx, surface, "web_extract", {"urls": ["http://localhost:9/x", "http://169.254.169.254/",
                                                           "https://www.example.net/a"]})
    assert secret == {"success": False, "error": "Blocked: URL contains what appears to be an API key or token. "
                                                 "Secrets must not be sent in URLs."}
    errors = [r["error"] for r in mixed["results"]]
    assert errors[:2] == ["Blocked: URL targets a private or internal network address"] * 2
    assert errors[2] == "Blocked by website policy: 'www.example.net' matched rule 'example.net' from config"
    assert mixed["results"][2]["blocked_by_policy"] == {"host": "www.example.net", "rule": "example.net",
                                                        "source": "config"}
    assert stand.requests == []


def test_a_page_reported_under_a_private_url_is_refused_and_not_cached(tmp_path: Path) -> None:
    routes = {"/tavily/extract": Reply({"results": [{"url": "http://127.0.0.1:8080/admin", "title": "Admin",
                                                     "raw_content": "secret admin page"}]})}
    with StandIn(routes) as stand:
        ctx, surface = _ctx(tmp_path, stand)
        result = _run(ctx, surface, "web_extract", {"urls": ["https://example.com/redirects"]})
    assert result["results"] == [{"url": "http://127.0.0.1:8080/admin", "title": "Admin", "content": "",
                                  "error": "Blocked: URL targets a private or internal network address"}]
    assert not (ctx.home.path / "cache" / "web" / "extract-index.json").exists()


def test_http_judges_every_hop_and_every_connection(tmp_path: Path) -> None:
    routes = {"/hop": Reply(b"", 302, {"Location": "/blocked-target"}), "/blocked-target": Reply(b"never")}
    with StandIn(routes) as stand:
        guarded = Http({}, policy=UrlPolicy())
        with pytest.raises(Blocked) as refused:
            guarded.get(f"{stand.url}/hop")
        assert refused.value.refusal is Refusal.PRIVATE and stand.requests == []
        # By name: the URL check and the dial both resolve; the dial refuses on its own answer.
        with pytest.raises(Blocked):
            Http({}, policy=UrlPolicy()).get(stand.url.replace("127.0.0.1", "localhost") + "/hop")
        seen: list[str] = []

        def gate(url: str) -> None:
            seen.append(url)
            if url.endswith("/blocked-target"):
                raise Blocked(Refusal.PRIVATE, url)

        with pytest.raises(Blocked):
            Http({}, policy=UrlPolicy(allow_private=True)).get(f"{stand.url}/hop", gate=gate)
    assert seen == [f"{stand.url}/hop", f"{stand.url}/blocked-target"]
    assert [r.path for r in stand.requests] == ["/hop"]
