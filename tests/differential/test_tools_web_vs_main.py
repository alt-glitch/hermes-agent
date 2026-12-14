"""web_search and web_extract against `main`, vendor by vendor, through one recording stand-in.

Each case runs twice against the same stand-in replies: once through `main`'s own tool functions
(in `main`'s environment, its HTTP clients' requests for the vendors' fixed hosts rewritten to the
stand-in, paths kept) and once through ours (the same hosts moved by `Endpoints`). Both sides read
the same `config.yaml` and environment. Compared: every recorded request (method, vendor host, path,
query, the headers that carry auth or a vendor contract, JSON body) and the tool result text.

Vendor SDKs `main` installs on first use (exa-py, parallel-web, firecrawl-py) are read from
`HERMES_WEB_SDKS` (a `uv pip install --target` directory), appended after `main`'s own packages.
"""

import json
import os
import re
import subprocess
from pathlib import Path
from typing import Any

import pytest
from main_tree import launcher, requires_main, venv
from tests.integration.standin_http import Recorded, Reply, StandIn

from hermes.core.config.store import ConfigStore
from hermes.core.home import Home
from hermes.tools.registry.types import ConversationState, ToolContext
from hermes.tools.web import ORIGINS, Endpoints, extract_with, search_with

pytestmark = [pytest.mark.platforms("linux"), requires_main]

SDKS = os.environ.get("HERMES_WEB_SDKS", "/home/dev/workspaces/_refs/tmp/tools3/media/sdk")
# The cases where `main` calls a vendor SDK from SDKS (without it, `main` makes no request at all).
NEEDS_SDKS = frozenset({"exa-search", "exa-extract", "exa-crawl-404", "parallel-search", "parallel-extract",
                        "firecrawl-search", "firecrawl-extract"})
HOSTS = sorted({o.split("://", 1)[1].split("/", 1)[0] for o in ORIGINS})
# Headers that carry auth or a vendor contract; transport defaults (user agents of HTTP libraries,
# Accept-Encoding, Connection) are each side's own business.
COMPARED = (
    "authorization",
    "x-api-key",
    "content-type",
    "x-exa-integration",
    "parallel-beta",
    "x-client-name",
    "x-tavily-access-mode",
    "x-keenable-title",
    "x-subscription-token",
    "x-pplx-integration",
    "http-referer",
    "x-title",
    "accept",
)

DRIVER = r"""
import asyncio, json, os, sys
from urllib.parse import urlsplit
if os.path.isdir(os.environ["SDKS"]):
    sys.path.append(os.environ["SDKS"])
STAND, HOSTS = os.environ["STANDIN"], set(os.environ["STANDIN_HOSTS"].split(","))

def rewrite(url):
    p = urlsplit(url)
    if p.netloc in HOSTS:
        return f"{STAND}/{p.netloc}{p.path}" + (f"?{p.query}" if p.query else "")
    return url

import httpx, requests.adapters
_sync, _async, _req = httpx.HTTPTransport.handle_request, httpx.AsyncHTTPTransport.handle_async_request, \
    requests.adapters.HTTPAdapter.send
def _fix(request):
    new = rewrite(str(request.url))
    if new != str(request.url):
        request.url = httpx.URL(new)
        request.headers["Host"] = request.url.netloc.decode()
def sync(self, request):
    _fix(request); return _sync(self, request)
async def asyn(self, request):
    _fix(request); return await _async(self, request)
def req(self, request, **kw):
    request.url = rewrite(request.url); return _req(self, request, **kw)
httpx.HTTPTransport.handle_request, httpx.AsyncHTTPTransport.handle_async_request = sync, asyn
requests.adapters.HTTPAdapter.send = req

case = json.load(sys.stdin)
from tools import web_tools
if case["call"] == "search":
    out = web_tools.web_search_tool(case["args"]["query"], limit=case["args"].get("limit", 5))
else:
    out = asyncio.run(web_tools.web_extract_tool(case["args"]["urls"][:5], "markdown",
                                                 char_limit=case["args"].get("char_limit")))
print(json.dumps({"result": out}))
"""

PAGE = "# A page\n\nBody text of the page.\n"
EXA_MCP_SEARCH = (
    "event: message\ndata: "
    + json.dumps(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "result": {
                "content": [
                    {
                        "type": "text",
                        "text": "Title: First\nURL: https://one.example/a\nHighlights:\nalpha beta\n---\n"
                        "Title: Second\nURL: https://two.example/b\nHighlights:\ngamma",
                    }
                ]
            },
        }
    )
    + "\n\n"
)


def _routes(stand: StandIn) -> dict[str, Any]:
    def mcp_text(text: str) -> Reply:
        return Reply({"jsonrpc": "2.0", "id": 1, "result": {"content": [{"type": "text", "text": text}]}})

    parallel_mcp = {
        "web_search": json.dumps({"results": [{"url": "https://p.example/1", "title": "P1", "excerpts": ["x", "y"]}]}),
        "web_fetch": json.dumps(
            {"results": [{"url": "https://example.com/page", "title": "Page", "full_content": PAGE}], "errors": []}
        ),
    }
    return {
        "/api.tavily.com/search": Reply({"results": [{"title": "T", "url": "https://t.example", "content": "c"}]}),
        "/api.tavily.com/extract": Reply(
            {
                "results": [{"url": "https://example.com/page", "title": "Page", "raw_content": PAGE}],
                "failed_results": [],
            }
        ),
        "/api.exa.ai/search": Reply(
            {"results": [{"url": "https://e.example", "title": "E", "highlights": ["h1", "h2"]}]}
        ),
        "/api.exa.ai/contents": Reply(
            {
                "results": [
                    {"url": "https://example.com/page", "title": "Page", "text": PAGE, "id": "https://example.com/page"}
                ],
                "statuses": [{"id": "https://example.com/page", "status": "success"}],
            }
        ),
        "/api.parallel.ai/v1beta/search": Reply(
            {"search_id": "s", "results": [{"url": "https://p.example", "title": "P", "excerpts": ["a", "b"]}]}
        ),
        "/api.parallel.ai/v1beta/extract": Reply(
            {
                "extract_id": "x",
                "results": [{"url": "https://example.com/page", "title": "Page", "full_content": PAGE, "excerpts": []}],
                "errors": [],
            }
        ),
        "/api.keenable.ai/v1/search": Reply({"results": [{"url": "https://k.example", "title": "K", "snippet": "s"}]}),
        "/api.keenable.ai/v1/search/public": Reply(
            {"results": [{"url": "https://k.example", "title": "K", "snippet": "s"}]}
        ),
        "/api.keenable.ai/v1/fetch": Reply({"url": "https://example.com/page", "title": "Page", "content": PAGE}),
        "/api.keenable.ai/v1/fetch/public": Reply(
            {"url": "https://example.com/page", "title": "Page", "content": PAGE}
        ),
        "/api.perplexity.ai/search": Reply({"results": [{"title": "X", "url": "https://x.example", "snippet": "s"}]}),
        "/api.perplexity.ai/sdk/content/snippets": Reply(
            {"results": [{"url": "https://example.com/bloom-filter", "text": "snippet text"}]}
        ),
        "/pplx-gw/search": Reply({"results": [{"title": "G", "url": "https://g.example", "snippet": "s"}]}),
        "/api.search.brave.com/res/v1/web/search": Reply(
            {"web": {"results": [{"title": "B", "url": "https://b.example", "description": "d"}]}}
        ),
        "/searx/search": Reply(
            {
                "results": [
                    {"title": "S1", "url": "https://s1.example", "content": "c1", "score": 1},
                    {"title": "S2", "url": "https://s2.example", "content": "c2", "score": 3},
                ]
            }
        ),
        "/v2/search": Reply(
            {
                "success": True,
                "data": {"web": [{"url": "https://f.example", "title": "F", "description": "d", "position": 1}]},
            }
        ),
        "/v2/scrape": Reply(
            {
                "success": True,
                "data": {
                    "markdown": PAGE,
                    "metadata": {
                        "title": "Page",
                        "sourceURL": "https://example.com/page",
                        "url": "https://example.com/page",
                        "statusCode": 200,
                    },
                },
            }
        ),
        "/api.firecrawl.dev/v2/search": Reply(
            {"success": True, "data": {"web": [{"url": "https://f.example", "title": "F", "description": "d"}]}}
        ),
        "/mcp.exa.ai/mcp": lambda r: (
            Reply(EXA_MCP_SEARCH.encode(), headers={"Content-Type": "text/event-stream"})
            if r.json()["params"]["name"] == "web_search_exa"
            else mcp_text("# Exa Page\n\n" + PAGE)
        ),
        "/search.parallel.ai/mcp": lambda r: mcp_text(parallel_mcp[r.json()["params"]["name"]]),
        "/api.x.ai/v1/responses": Reply(
            {
                "output": [
                    {
                        "type": "message",
                        "content": [
                            {
                                "type": "output_text",
                                "text": json.dumps(
                                    {"results": [{"title": "X1", "url": "https://x1.example", "description": "d"}]}
                                ),
                            }
                        ],
                    }
                ]
            }
        ),
    }


S = "https://example.com/page"
CASES: list[dict[str, Any]] = [
    {
        "name": "tavily-search",
        "env": {"TAVILY_API_KEY": "tvly-k"},
        "call": "search",
        "args": {"query": "q", "limit": 3},
    },
    {"name": "tavily-extract", "env": {"TAVILY_API_KEY": "tvly-k"}, "call": "extract", "args": {"urls": [S]}},
    {"name": "exa-search", "env": {"EXA_API_KEY": "exa-k"}, "call": "search", "args": {"query": "q"}},
    {"name": "exa-extract", "env": {"EXA_API_KEY": "exa-k"}, "call": "extract", "args": {"urls": [S]}},
    {"name": "parallel-search", "env": {"PARALLEL_API_KEY": "par-k"}, "call": "search", "args": {"query": "q"}},
    {"name": "parallel-extract", "env": {"PARALLEL_API_KEY": "par-k"}, "call": "extract", "args": {"urls": [S]}},
    {"name": "keenable-search", "env": {"KEENABLE_API_KEY": "kee-k"}, "call": "search", "args": {"query": "q"}},
    {"name": "keenable-extract", "env": {"KEENABLE_API_KEY": "kee-k"}, "call": "extract", "args": {"urls": [S]}},
    {"name": "perplexity-search", "env": {"PERPLEXITY_API_KEY": "pplx-k"}, "call": "search", "args": {"query": "q"}},
    {
        "name": "perplexity-extract",
        "env": {"PERPLEXITY_API_KEY": "pplx-k"},
        "call": "extract",
        "args": {"urls": ["https://example.com/bloom-filter"]},
    },
    {"name": "brave-search", "env": {"BRAVE_SEARCH_API_KEY": "brv-k"}, "call": "search", "args": {"query": "q"}},
    {"name": "searxng-search", "env": {"SEARXNG_URL": "{stand}/searx"}, "call": "search", "args": {"query": "q"}},
    {
        "name": "firecrawl-search",
        "env": {"FIRECRAWL_API_KEY": "fc-k", "FIRECRAWL_API_URL": "{stand}/fc"},
        "call": "search",
        "args": {"query": "q"},
    },
    {
        "name": "firecrawl-extract",
        "env": {"FIRECRAWL_API_KEY": "fc-k", "FIRECRAWL_API_URL": "{stand}/fc"},
        "call": "extract",
        "args": {"urls": [S]},
    },
    {
        "name": "firecrawl-keyless",
        "env": {},
        "config": "web:\n  backend: firecrawl\n  provider_tier:\n    firecrawl: paid\n",
        "call": "search",
        "args": {"query": "q"},
    },
    {"name": "ring-exa", "env": {}, "config": "web:\n  backend: exa\n", "call": "search", "args": {"query": "q"}},
    {
        "name": "ring-parallel",
        "env": {},
        "config": "web:\n  backend: parallel\n",
        "call": "search",
        "args": {"query": "q"},
    },
    {
        "name": "ring-parallel-extract",
        "env": {},
        "config": "web:\n  backend: parallel\n",
        "call": "extract",
        "args": {"urls": [S]},
    },
    {
        "name": "ring-keenable",
        "env": {},
        "config": "web:\n  backend: keenable\n",
        "call": "search",
        "args": {"query": "q"},
    },
    {
        "name": "xai-search",
        "env": {"XAI_API_KEY": "xai-k", "XAI_BASE_URL": "{stand}/xai"},
        "config": "web:\n  backend: xai\n",
        "call": "search",
        "args": {"query": "q", "limit": 2},
    },
    {
        "name": "managed-perplexity",
        "env": {"TOOL_GATEWAY_USER_TOKEN": "nous-tok", "PERPLEXITY_GATEWAY_URL": "{stand}/pplx-gw"},
        "config": "web:\n  search_backend: nous\n",
        "call": "search",
        "args": {"query": "q"},
    },
    {
        "name": "unknown-backend",
        "env": {},
        "config": "web:\n  backend: nosuch\n",
        "call": "search",
        "args": {"query": "q"},
    },
    {
        "name": "search-only-extract",
        "env": {"BRAVE_SEARCH_API_KEY": "brv-k"},
        "config": "web:\n  extract_backend: brave-free\n",
        "call": "extract",
        "args": {"urls": [S]},
    },
    {
        "name": "private-url",
        "env": {"TAVILY_API_KEY": "tvly-k"},
        "call": "extract",
        "args": {"urls": ["http://127.0.0.1:9/x", "http://169.254.169.254/latest", S]},
    },
    {
        "name": "secret-url",
        "env": {"TAVILY_API_KEY": "tvly-k"},
        "call": "extract",
        "args": {"urls": ["https://example.com/?k=ghp_ABCDEFGHIJKLMNOPQRSTUV123"]},
    },
    {
        "name": "blocklist",
        "env": {"TAVILY_API_KEY": "tvly-k"},
        "config": "security:\n  website_blocklist:\n    enabled: true\n    domains: [example.com]\n",
        "call": "extract",
        "args": {"urls": [S, "https://example.org/x"]},
    },
    {
        "name": "invalid-items",
        "env": {"TAVILY_API_KEY": "tvly-k"},
        "call": "extract",
        "args": {"urls": [3, {"href": S}]},
    },
    {
        "name": "rescue-search",
        "env": {"TAVILY_API_KEY": "tvly-k"},
        "config": "web:\n  backend: tavily\n",
        "fail": ["/api.tavily.com/search"],
        "call": "search",
        "args": {"query": "q"},
    },
    {
        "name": "rescue-extract",
        "env": {"TAVILY_API_KEY": "tvly-k"},
        "config": "web:\n  backend: tavily\n",
        "fail": ["/api.tavily.com/extract"],
        "call": "extract",
        "args": {"urls": [S]},
    },
    {
        "name": "no-rescue",
        "env": {"TAVILY_API_KEY": "tvly-k"},
        "config": "web:\n  backend: tavily\n  keyless_rescue: false\n",
        "fail": ["/api.tavily.com/search"],
        "call": "search",
        "args": {"query": "q"},
    },
    {
        "name": "truncated",
        "env": {"TAVILY_API_KEY": "tvly-k"},
        "long": True,
        "call": "extract",
        "args": {"urls": [S], "char_limit": 2000},
    },
    {
        "name": "exa-crawl-404",
        "env": {"EXA_API_KEY": "exa-k"},
        "crawl404": True,
        "call": "extract",
        "args": {"urls": [S]},
    },
    {"name": "empty-query", "env": {"TAVILY_API_KEY": "tvly-k"}, "call": "search", "args": {"query": "  "}},
]


def _fill(value: str, stand: StandIn) -> str:
    return value.replace("{stand}", stand.url)


def _main(case: dict[str, Any], stand: StandIn, root: Path) -> str:
    home = root / "main-home"
    home.mkdir(parents=True)
    (home / "config.yaml").write_text(case.get("config", ""))
    env = {
        "PATH": "/usr/bin:/bin",
        "HOME": str(root),
        "BENCH_HOME": str(home),
        "BENCH_CWD": str(root),
        "STANDIN": stand.url,
        "STANDIN_HOSTS": ",".join(HOSTS),
        "SDKS": SDKS,
        **{k: _fill(v, stand) for k, v in case["env"].items()},
    }
    proc = subprocess.run(
        [str(launcher()), str(venv() / "bin" / "python"), "-c", DRIVER],
        input=json.dumps(case),
        capture_output=True,
        text=True,
        env=env,
        timeout=300,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr[-3000:]
    return json.loads(proc.stdout.strip().splitlines()[-1])["result"]


def _ours(case: dict[str, Any], stand: StandIn, root: Path) -> str:
    path = root / "our-home"
    path.mkdir(parents=True)
    (path / "config.yaml").write_text(case.get("config", ""))
    environ = {"HOME": str(root), "HERMES_HOME": str(path), **{k: _fill(v, stand) for k, v in case["env"].items()}}
    home = Home.at(path)
    ctx = ToolContext(
        home=home,
        cwd=root,
        environ=environ,
        config=ConfigStore(path).load(lookup=environ.get),
        session_id="s",
        platform="cli",
        state=ConversationState(),
    )
    run = search_with if case["call"] == "search" else extract_with
    return run(case["args"], ctx, Endpoints(stand.rebase(ORIGINS)))


def _request(r: Recorded) -> dict[str, Any]:
    try:
        body: Any = r.json()
    except ValueError:
        body = r.body.decode("utf-8", "replace")
    arguments = body.get("params", {}).get("arguments") if isinstance(body, dict) else None
    if isinstance(arguments, dict) and "session_id" in arguments:  # random per process (main) / conversation
        arguments["session_id"] = "<random>"
    return {
        "method": r.method,
        "path": r.path,
        "query": r.query,
        "body": body,
        "headers": {k: v for k, v in sorted(r.headers.items()) if k in COMPARED and (k, v) != ("accept", "*/*")},
    }


def _scrub(text: str, root: Path) -> str:
    return re.sub(r"[^\s\"]*/(main|our)-home", "<HOME>", text.replace(str(root), "<ROOT>"))


def _adjust(case: dict[str, Any], stand: StandIn) -> None:
    for path in case.get("fail", ()):
        stand.routes[path] = Reply({"error": "vendor outage"}, 500)
    if case.get("long"):
        lines = "\n".join(f"line {i}: " + "word " * 12 for i in range(800))
        stand.routes["/api.tavily.com/extract"] = Reply(
            {"results": [{"url": S, "title": "Long", "raw_content": lines}]}
        )
    if case.get("crawl404"):
        stand.routes["/api.exa.ai/contents"] = Reply(
            {
                "results": [],
                "statuses": [{"id": S, "status": "error", "error": {"tag": "CRAWL_NOT_FOUND", "httpStatusCode": 404}}],
            }
        )


@pytest.mark.parametrize("case", CASES, ids=[c["name"] for c in CASES])
def test_web_matches_main(case: dict[str, Any], tmp_path: Path) -> None:
    if case["name"] in NEEDS_SDKS and not os.path.isdir(SDKS):
        pytest.skip(f"main's vendor SDKs are not installed: set HERMES_WEB_SDKS (no {SDKS})")
    with StandIn() as stand:
        stand.routes.update(_routes(stand))
        _adjust(case, stand)
        theirs = _main(case, stand, tmp_path / "m")
        their_requests = [_request(r) for r in stand.requests]
        stand.requests.clear()
        mine = _ours(case, stand, tmp_path / "o")
        my_requests = [_request(r) for r in stand.requests]
    assert my_requests == their_requests
    assert _scrub(mine, tmp_path) == _scrub(theirs, tmp_path)
