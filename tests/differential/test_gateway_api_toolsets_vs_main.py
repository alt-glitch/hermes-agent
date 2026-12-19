"""`GET /v1/toolsets` against `main`'s (`api_server._handle_toolsets`), home by home: the `hermes tools` checklist
rows (built-in, then plugin toolsets), each with whether the API server's agent has it on (`platform_toolsets`
for `api_server`), whether it is configured (`main`'s `_toolset_has_keys`) and the tools it expands to; plus the
refusal without the key.

The homes vary what the answer reads: the model route (a custom endpoint, a named provider with and without its
key, none at all), an aggregator key, an explicit auxiliary vision endpoint, and a narrowed
`platform_toolsets.api_server`. Each side runs its real gateway on its own copy (the harness of
`test_gateway_api_sessions_vs_main.py`); no model is asked. Skipped unless `HERMES_MAIN` names `main`'s checkout.

`main` answers before its tool registry is complete: the boot warm-up imports the tool modules on a thread while
the API already serves, so a request in between lists `kanban` without `kanban_schedule` (seen 1 run in 6). Its
side is asked once its log says the warm-up finished ("Turn machinery warmed").
"""

from pathlib import Path

import pytest
from main_tree import requires_main
from test_gateway_api_sessions_vs_main import KEY, Exchange, Step, _call, _free_port, start, stop
from tests.integration.waiting import until

pytestmark = [requires_main, pytest.mark.platforms("posix")]

CUSTOM = "model:\n  provider: custom\n  default: fake-model\n  base_url: http://127.0.0.1:9/v1\n  api_key: sk-fake\n"
NAMED = "model:\n  provider: anthropic\n  default: claude-sonnet-4-6\n"
HOMES: dict[str, tuple[str, str]] = {   # name -> (config.yaml, extra .env lines)
    "custom_endpoint": (CUSTOM, ""),
    "no_model": ("", ""),
    "named_provider_without_key": (NAMED, ""),
    "named_provider_with_key": ("model:\n  provider: xai\n  default: grok-4\n", "XAI_API_KEY=xai-fake\n"),
    "text_only_main_model": ("model:\n  provider: deepseek\n  default: deepseek-chat\n", "DEEPSEEK_API_KEY=sk-fake\n"),
    "aggregator_key_only": (NAMED, "OPENROUTER_API_KEY=sk-or-fake\n"),
    "auxiliary_vision_endpoint": (NAMED + "auxiliary:\n  vision:\n    base_url: http://127.0.0.1:9/v1\n"
                                  "    api_key: sk-fake\n    model: see\n", ""),
    "narrowed_api_server": (CUSTOM + "platform_toolsets:\n  api_server: [web, terminal, vision, todo]\n", ""),
}
STEPS = (Step("toolsets", "GET", "/v1/toolsets"), Step("toolsets_noauth", "GET", "/v1/toolsets", auth=False))


def _run(side: str, root: Path, config: str, env: str) -> dict[str, Exchange]:
    home = root / "home"
    home.mkdir(parents=True)
    api_port = _free_port()
    (home / "config.yaml").write_text(config)
    (home / ".env").write_text(f"API_SERVER_KEY={KEY}\nAPI_SERVER_PORT={api_port}\nAPI_SERVER_HOST=127.0.0.1\n" + env)
    proc = start(side, home, root, api_port)
    try:
        if side == "main":
            _warmed(home / "logs" / "gateway.log")
        return {step.name: _call(api_port, step, str(step.path)) for step in STEPS}
    finally:
        stop(proc)


def _warmed(log: Path) -> None:
    until(lambda: log.exists() and "Turn machinery warmed" in log.read_text(errors="replace"), timeout=120,
          interval=0.1, why="main's gateway never finished its warm-up")


@pytest.mark.parametrize("home", sorted(HOMES))
def test_toolsets_answer_as_main(tmp_path: Path, home: str) -> None:
    config, env = HOMES[home]
    sides = {side: _run(side, tmp_path / side, config, env) for side in ("main", "rewrite")}
    for step in STEPS:
        main, rewrite = sides["main"][step.name], sides["rewrite"][step.name]
        assert rewrite.status == main.status, step.name
        if step.auth:
            ours, theirs = ({row["name"]: row for row in side.body["data"]} for side in (rewrite, main))
            differing = [(ours.get(n), theirs.get(n)) for n in ours.keys() | theirs.keys()
                         if ours.get(n) != theirs.get(n)]
            assert differing == [], home
        assert rewrite.body == main.body, step.name
