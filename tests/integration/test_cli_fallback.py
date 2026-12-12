"""Live fallback verdicts through the model client's HTTP transport, and menu edit isolation."""

import json
from pathlib import Path

import httpx
import pytest

from hermes.cli.argv import scan
from hermes.cli.commands import fallback
from hermes.cli.commands.fallback.check import check
from hermes.cli.context import Context
from hermes.cli.table.fallback import Check
from hermes.core.home import Home
from hermes.services.setup.menu import Choice


def test_live_model_evidence_and_provider_errors(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                 capsys: pytest.CaptureFixture[str]) -> None:
    secret = "opaque-credential-dont-repeat"
    models = ["org/m", "same", "wrong", "upstream", "partial", "claims"]
    (tmp_path / ".env").write_text(f"FALLBACK_KEY={secret}\n")
    (tmp_path / "config.yaml").write_text("fallback_providers:\n" + "".join(
        f"  - provider: custom\n    model: {model}\n    base_url: https://example.invalid/v1\n"
        "    key_env: FALLBACK_KEY\n" for model in models))
    requests = []

    def answer(_transport: httpx.HTTPTransport, request: httpx.Request) -> httpx.Response:
        model = json.loads(request.content)["model"]
        requests.append(model)
        assert request.headers["Authorization"] == f"Bearer {secret}"
        choice = {"delta": {"content": "OK"}, "finish_reason": "stop"}
        if model == "upstream":
            choice["error"] = {"code": "invalid_api_key", "message": f"Invalid API key {secret}"}
        if model == "partial":
            choice["finish_reason"] = "error"
        reported = {"org/m": "m-2025-12-24", "wrong": "another", "claims": secret}.get(model, model)
        chunk = {"model": reported, "error": {"message": ""}, "choices": [choice]}
        data = f"data: {json.dumps(chunk)}\n\ndata: [DONE]\n\n".encode()
        return httpx.Response(200, headers={"Content-Type": "text/event-stream"}, content=data)

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", answer)
    args = Check.defaults()
    args.live = args.json = True
    ctx = Context(scan(["fallback", "check", "--live", "--json"]), Home.at(tmp_path), {}, args)
    assert check(ctx) == 1
    output = capsys.readouterr()
    assert secret not in output.out + output.err
    rows = json.loads(output.out)["results"]
    assert sorted(requests) == sorted(models)
    assert [row["ready"] for row in rows] == [True, True, False, False, False, False]
    assert rows[0]["model_returned"] == "m-2025-12-24"
    assert rows[2]["error_class"] == "model_mismatch" and rows[2]["model_returned"] == "another"
    assert "Invalid API key" in rows[3]["error"]


def test_remove_retains_env_references_and_rejects_stale_menu(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "config.yaml"
    path.write_text("fallback_providers:\n  - provider: deepseek\n    model: m\n"
                    "fallback_model:\n  provider: custom\n  model: other\n  api_key: ${FALLBACK_KEY}\n")
    secret = "example-opaque-key"
    ctx = Context(scan(["fallback", "rm"]), Home.at(tmp_path), {"FALLBACK_KEY": secret}, Check.defaults())
    monkeypatch.setattr(Choice, "pick", lambda _choice: 0)
    assert fallback.remove(ctx) == 0
    assert "${FALLBACK_KEY}" in path.read_text() and secret not in path.read_text()
    replacement = "fallback_providers:\n  - provider: deepseek\n    model: concurrent\n"

    def edit_while_open(_choice: Choice) -> int:
        path.write_text(replacement)
        return 0

    monkeypatch.setattr(Choice, "pick", edit_while_open)
    assert fallback.remove(ctx) == 1
    assert path.read_text() == replacement
