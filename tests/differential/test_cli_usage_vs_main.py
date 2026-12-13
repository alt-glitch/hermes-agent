"""`hermes usage`, differential: generated homes through `main` and through this build.

Compared: stdout, stderr and the exit code for no provider (`auto`), a provider with no usage endpoint, a usage
provider with no credential, the provider named by `HERMES_INFERENCE_PROVIDER`, and an Anthropic Console API key
(no OAuth windows for it, `--json` too: its `fetched_at` is the moment on each side). OpenRouter's block (balance,
key quota and spend, a failing fetch) is compared from the same answers through each build's fetch and render.
"""

import json
import shutil
import subprocess
from pathlib import Path

import httpx
import pytest
from cli_pair import run
from main_tree import CHECKOUT, environment, requires_main, venv

from hermes.services import account_usage

pytestmark = requires_main

CREDITS = {"data": {"total_credits": 25.5, "total_usage": 3.25}}
KEY = {"data": {"limit": 10, "limit_remaining": 7.5, "limit_reset": "monthly", "usage": 2.5, "usage_daily": 0.5,
                "usage_weekly": 0, "usage_monthly": 2.5}}


def _both(tmp_path: Path, argv: list[str], files: dict[str, str]) -> list[tuple[str, str, int]]:
    results = []
    for side in ("main", "new"):
        root = tmp_path / side
        (root / "bin").mkdir(parents=True)
        (root / "h").mkdir()
        for tool in ("realpath", "dirname"):   # main's launcher script needs them
            (root / "bin" / tool).symlink_to(shutil.which(tool) or tool)
        for name, text in files.items():
            (root / "h" / name).write_text(text)
        ran = run(side, ["usage", *argv], root, {"PATH": str(root / "bin"), "NO_PROXY": "127.0.0.1"}, timeout=120)
        results.append((ran.out, ran.err, ran.code))
    return results


@pytest.mark.parametrize(("argv", "files"), [
    ([], {}),
    (["--provider", "nous"], {}),
    (["--provider", "openrouter"], {}),
    (["--provider", "openai-codex"], {}),
    (["--provider", "anthropic"], {}),
    ([], {".env": "ANTHROPIC_API_KEY=sk-ant-api03-abcdefghijklmnop\n",
          "config.yaml": "model:\n  provider: anthropic\n  default: claude-sonnet-4-5\n"}),
    (["--json"], {".env": "ANTHROPIC_API_KEY=sk-ant-api03-abcdefghijklmnop\n",
                  "config.yaml": "model:\n  provider: anthropic\n  default: claude-sonnet-4-5\n"}),
    ([], {".env": "HERMES_INFERENCE_PROVIDER=deepseek\n"}),
    (["--provider", "opencode-go"], {}),
    (["--provider", "opencode-zen"], {}),
], ids=["auto", "nous", "openrouter-no-key", "codex-no-login", "anthropic-no-key", "anthropic-api-key",
        "anthropic-api-key-json", "provider-from-env", "opencode-go-no-key", "opencode-zen"])
def test_without_a_fetch_matches_main(argv: list[str], files: dict[str, str], tmp_path: Path) -> None:
    theirs, ours = _both(tmp_path, argv, files)
    if "--json" in argv:
        theirs, ours = ((json.loads(out) | {"fetched_at": None}, err, code) for out, err, code in (theirs, ours))
    assert ours == theirs


_MAIN_GO = """
import json, sys
import httpx
answer_code, answer_body = json.loads(sys.argv[1])
real = httpx.Client
httpx.Client = lambda **kw: real(transport=httpx.MockTransport(
    lambda request: httpx.Response(answer_code, json=answer_body)), **kw)
import hermes_cli.runtime_provider as runtime
runtime.resolve_runtime_provider = lambda **kw: {"api_key": "go-key", "base_url": "https://opencode.ai/zen/go/v1"}
from providers import get_provider_profile
import agent.account_usage as usage
profile = get_provider_profile("opencode-go")
try:
    snap = profile.fetch_account_usage(base_url=None, api_key=None)
except Exception as error:
    print(json.dumps({"error": usage.describe_fetch_error(error)}))
else:
    from hermes_cli.subcommands.usage import usage_snapshot_document
    print(json.dumps({"lines": usage.render_account_usage_lines(snap),
                      "document": usage_snapshot_document(snap) | {"fetched_at": None}}))
"""

_MAIN_RENDER = """
import json, sys
import httpx
answers = json.loads(sys.argv[1])
real = httpx.Client
def answer(request):
    code, body = answers.get(request.url.path, [404, {}])
    return httpx.Response(code, json=body)
httpx.Client = lambda **kw: real(transport=httpx.MockTransport(answer), **kw)
import agent.account_usage as usage
usage.resolve_runtime_provider = lambda **kw: {"api_key": "sk-or-x", "base_url": "https://openrouter.ai/api/v1"}
try:
    snap = usage._fetch_openrouter_account_usage(None, None)
except Exception as error:
    print(json.dumps({"error": usage.describe_fetch_error(error)}))
else:
    from hermes_cli.subcommands.usage import usage_snapshot_document
    print(json.dumps({"lines": usage.render_account_usage_lines(snap),
                      "document": usage_snapshot_document(snap) | {"fetched_at": None}}))
"""


def _main_render(answers: object, script: str = _MAIN_RENDER) -> dict[str, object]:
    base = environment()
    env = {"HOME": "/nonexistent", "PATH": "/usr/bin:/bin", "TZ": "UTC",
           **{k: base[k] for k in ("PYTHONPATH", "__HERMES_ACTIVATED", "HERMES_RUNTIME_DIR")}}
    done = subprocess.run([str(venv() / "bin" / "python"), "-c", script, json.dumps(answers)], env=env,
                          cwd=CHECKOUT, capture_output=True, text=True, timeout=120, check=True)
    return json.loads(done.stdout.strip().splitlines()[-1])


def _our_render(answers: dict[str, list[object]]) -> dict[str, object]:
    seen = []

    def answer(request: httpx.Request) -> httpx.Response:
        seen.append(request.headers.get("Authorization"))
        code, body = answers.get(request.url.path, [404, {}])
        return httpx.Response(int(code), json=body)

    try:
        snap = account_usage._openrouter("sk-or-x", "https://openrouter.ai/api/v1", {}, httpx.MockTransport(answer))
    except httpx.HTTPError as error:
        return {"error": account_usage.describe(error)}
    assert set(seen) == {"Bearer sk-or-x"}
    return {"lines": account_usage.lines(snap), "document": account_usage.document(snap) | {"fetched_at": None}}


@pytest.mark.parametrize("answers", [
    {"/api/v1/credits": [200, CREDITS]},
    {"/api/v1/credits": [200, CREDITS], "/api/v1/key": [200, KEY]},
    {"/api/v1/credits": [200, CREDITS], "/api/v1/key": [500, {}]},
    {"/api/v1/credits": [200, {"data": {"total_credits": 1, "total_usage": 4}}],
     "/api/v1/key": [200, {"data": {"limit": 0, "limit_remaining": 0, "usage": 0}}]},
    {"/api/v1/credits": [500, {}]},
], ids=["balance", "quota-and-spend", "key-fails", "overspent-no-limit", "http-500"])
def test_openrouter_block_matches_main(answers: dict[str, list[object]]) -> None:
    """The OpenRouter block from the same answers: `main`'s fetch and render against this build's. (Through the CLI
    both builds call openrouter.ai itself, which a test may not reach.)"""
    assert _our_render(answers) == _main_render(answers)


@pytest.mark.parametrize("answer", [
    [200, {"usage": {"rolling": {"percent": 42.5, "resetsAt": "2026-01-01T00:00:00Z"},
                     "weekly": {"percent": 10}, "monthly": {"resetsAt": "2026-02-01T00:00:00Z"}}}],
    [200, {"usage": {}}],
    [401, {}],
], ids=["windows", "none", "http-401"])
def test_opencode_go_block_matches_main(answer: list[object]) -> None:
    """main's OpenCode Go provider hook and this build's fetch, from the same answer (resets in the past read
    "now (...)", so the block does not depend on the clock)."""
    seen = []

    def respond(request: httpx.Request) -> httpx.Response:
        seen.append((str(request.url), request.headers.get("Authorization")))
        return httpx.Response(int(answer[0]), json=answer[1])

    try:
        snap = account_usage._opencode_go("go-key", {}, httpx.MockTransport(respond))
    except httpx.HTTPError as error:
        ours: dict[str, object] = {"error": account_usage.describe(error)}
    else:
        ours = {"lines": account_usage.lines(snap), "document": account_usage.document(snap) | {"fetched_at": None}}
    assert seen == [("https://opencode.ai/zen/go/v1/usage", "Bearer go-key")]
    assert ours == _main_render(answer, _MAIN_GO)
