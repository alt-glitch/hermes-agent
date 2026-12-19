"""`hermes doctor`'s API Connectivity probes as `main` sends them, against one local stand-in for every provider
host (test_model_auth_vs_main's shim): the requests each build sends and the rows the answers make."""

from pathlib import Path
from typing import Any

import pytest
import test_model_auth_vs_main as base
from main_tree import requires_main
from test_model_auth_logins_vs_main import ok
from test_model_auth_vs_main import StandIn, prepare

pytestmark = requires_main
DIRECT = {"HTTPS_PROXY": "", "HTTP_PROXY": ""}
KEPT = ("authorization", "user-agent")


def connectivity(out: str) -> list[str]:
    section = out.split("◆ API Connectivity", 1)[1].split("\n◆ ", 1)[0]
    return [line.split("\r")[-1] for line in section.splitlines() if "Kimi" in line]


KIMI = {   # .env, the path the stand-in answers on api.kimi.com
    "a Kimi Code key": ("KIMI_API_KEY=sk-kimi-good\n", "/coding/v1/models"),
    "a Kimi Code key, base /coding": ("KIMI_API_KEY=sk-kimi-good\nKIMI_BASE_URL=https://api.kimi.com/coding\n",
                                      "/coding/v1/models"),
    "a Moonshot key on api.kimi.com": ("KIMI_API_KEY=mk-good\nKIMI_BASE_URL=https://api.kimi.com/coding/v1/\n",
                                       "/coding/v1/models"),
    "a China Kimi Code key": ("KIMI_CN_API_KEY=sk-kimi-good\n", "/coding/v1/models"),
}


@pytest.mark.parametrize("answer", [200, 401], ids=["accepted", "refused"])
@pytest.mark.parametrize("name", list(KIMI))
def test_kimi_code_probe(name: str, answer: int, tmp_path: Path) -> None:
    dotenv, path = KIMI[name]
    prepare(tmp_path, {"home/.env": dotenv, "home/config.yaml": "network:\n  force_ipv4: true\n"})
    stand_in = StandIn()
    stand_in.routes[("api.kimi.com", path)] = ok({"data": []}, answer)
    results: dict[str, Any] = {}
    sent: dict[str, list[tuple[str, str, dict[str, str]]]] = {}
    with stand_in.running() as server:
        environ = {**base.network(tmp_path, server), **DIRECT}
        for side in ("main", "new"):
            server.seen.clear()
            results[side] = base.run(side, tmp_path, ["doctor"], environ, "")
            sent[side] = [(host, p, {k: v for k, v in headers.items() if k in KEPT})
                          for _method, host, p, headers, _body in server.seen if "kimi" in host or "moonshot" in host]
    assert connectivity(results["new"][0]) == connectivity(results["main"][0]), results["new"][0]
    assert connectivity(results["main"][0]), results["main"][0]
    assert sent["new"] == sent["main"]
    assert [p for _h, p, _ in sent["main"]] == [path]


ANTHROPIC_HEADERS = ("authorization", "x-api-key", "anthropic-beta", "anthropic-version")
LONG_CONTEXT = {"type": "error", "error": {"type": "invalid_request_error",
                                           "message": "The long context beta is not yet available for this subscription."}}
ANTHROPIC = {
    "a setup token": "CLAUDE_CODE_OAUTH_TOKEN=sk-ant-oat01-token\n",
    "a JWT in ANTHROPIC_TOKEN": "ANTHROPIC_TOKEN=eyJhbGciOiJub25lIn0.e30.sig\n",
    "a Console user key": "ANTHROPIC_API_KEY=sk-ant-usr01-key\n",
    "an API key": "ANTHROPIC_API_KEY=sk-ant-api03-key\n",
}


@pytest.mark.parametrize("answer", [ok({"data": []}), ok({}, 401), ok(LONG_CONTEXT, 400), ok({}, 529)],
                         ids=["accepted", "refused", "long-context", "overloaded"])
@pytest.mark.parametrize("name", list(ANTHROPIC))
def test_anthropic_probe(name: str, answer: Any, tmp_path: Path) -> None:
    """A subscription or setup token is asked as Claude Code asks (Bearer, main's beta list), a Console key with
    x-api-key; main asks a token once more after the long-context 400."""
    prepare(tmp_path, {"home/.env": ANTHROPIC[name], "home/config.yaml": "network:\n  force_ipv4: true\n"})
    stand_in = StandIn()
    stand_in.routes[("api.anthropic.com", "/v1/models")] = answer
    results: dict[str, Any] = {}
    sent: dict[str, list[dict[str, str]]] = {}
    with stand_in.running() as server:
        environ = {**base.network(tmp_path, server), **DIRECT}
        for side in ("main", "new"):
            server.seen.clear()
            results[side] = base.run(side, tmp_path, ["doctor"], environ, "")
            sent[side] = [{k: v for k, v in headers.items() if k in ANTHROPIC_HEADERS}
                          for _method, host, _p, headers, _body in server.seen if host == "api.anthropic.com"]

    def row(out: str) -> list[str]:
        section = out.split("◆ API Connectivity", 1)[1].split("\n◆ ", 1)[0]
        return [line.split("\r")[-1] for line in section.splitlines() if "Anthropic" in line]

    assert row(results["new"][0]) == row(results["main"][0]), results["new"][0]
    assert row(results["main"][0]), results["main"][0]
    assert sent["new"] == sent["main"]
    assert sent["main"]
