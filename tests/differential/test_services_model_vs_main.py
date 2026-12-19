"""`hermes model` against `main`: the same keystrokes in a pseudo-terminal, offline, give the same files
(`config.yaml` and `.env` byte for byte, `auth.json` as data without its timestamp) and the same last lines.

Skipped unless `HERMES_MAIN` names `main`'s checkout; `main` runs through `_refs/b.sh` (its environment), the
rewrite through this worktree's `hermes`. Both run in a network namespace with only loopback, so the model
menus come from the static catalogs.

The first tests run both programs live. `SCENARIOS` are judged against `main`'s records in
`contracts/setup/<scenario>.txt` (screens at each answer, the terminal after exit, the files), written by
`contracts/setup/capture.py` with the driver and judge of `test_services_setup_vs_main.py`.
"""

import json
import os
import shutil
from pathlib import Path

import pytest
from tests.differential.test_services_setup_vs_main import (
    CONTRACTS,
    ELSEWHERE,
    Scenario,
    _auth_data,
    _same_install,
    _sections,
    drive,
    judge,
    render,
)
from tests.e2e.repl_pty import Terminal

REFS = Path("/home/dev/workspaces/_refs")
MAIN_HERMES = (
    REFS / "baseline-home/installs/d556304942465951/environments/7157f3a74a714911bda81c415b8b479c/venv/bin/hermes"
)
REPO = Path(__file__).resolve().parents[2]
# main's records were captured on the work machine, from this install, and show its paths on screen.
pytestmark = pytest.mark.skipif(
    not os.environ.get("HERMES_MAIN") or shutil.which("unshare") is None or not MAIN_HERMES.is_file(),
    reason=f"needs HERMES_MAIN and the work machine's main at {MAIN_HERMES} (the records show its paths)",
)

Step = tuple[str, object]


def _drive(side: str, home: Path, steps: list[Step]) -> str:
    (home / "user").mkdir(parents=True, exist_ok=True)
    env = {
        "PATH": "/usr/bin:/bin",
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "TERM": "xterm-256color",
        "HOME": str(home / "user"),
        "XDG_CONFIG_HOME": str(home / "user/.config"),
        "XDG_CACHE_HOME": str(home / "user/.cache"),
        "BENCH_HOME": str(home),
        "BENCH_CWD": str(home / "user"),
        "HERMES_HOME": str(home),
        # main's records were made offline (unshare -n), so main's default-plugin pass installed nothing;
        # this build ships its defaults and would enable them. main's own opt-out puts both sides in that
        # state (main's tests/conftest.py sets it too); tests/e2e/test_plugins_defaults.py covers the pass.
        "HERMES_DISABLE_LAZY_INSTALLS": "1",
    }
    if side == "main":
        argv = ["unshare", "-rn", str(REFS / "b.sh"), str(MAIN_HERMES), "model"]
    else:
        argv = ["unshare", "-rn", str(REPO / ".venv/bin/hermes"), "model"]
    with Terminal.spawn(argv, env=env, columns=100, lines=30) as term:
        for kind, value in steps:
            if kind == "wait":
                term.wait_text(str(value), timeout=60)
                term.wait_idle(400)
            elif kind == "keys":
                term.press(*value, gap=0.15)  # type: ignore[misc]
            elif kind == "type":
                term.type(str(value), per_key=0.01)
        assert term.wait_exit(60) == 0
        return term.transcript()


def _auth(home: Path) -> dict[str, object]:
    path = home / "auth.json"
    if not path.exists():
        return {}
    data = json.loads(path.read_text())
    data.pop("updated_at", None)
    return data


def _last_lines(transcript: str, count: int = 2) -> list[str]:
    return [line.rstrip() for line in transcript.splitlines() if line.strip()][-count:]


def _compare(tmp_path: Path, steps: list[Step], seed: dict[str, str] | None = None) -> None:
    homes = {side: tmp_path / side for side in ("main", "new")}
    for home in homes.values():
        home.mkdir()
        for name, text in (seed or {}).items():
            (home / name).write_text(text)
            (home / name).chmod(0o600)
    seen = {side: _drive(side, home, steps) for side, home in homes.items()}
    for name in ("config.yaml", ".env"):
        main_file, new_file = homes["main"] / name, homes["new"] / name
        assert new_file.exists() == main_file.exists(), name
        if main_file.exists():
            assert new_file.read_bytes() == main_file.read_bytes(), name
            assert new_file.stat().st_mode & 0o777 == main_file.stat().st_mode & 0o777, name
    assert _auth(homes["new"]) == _auth(homes["main"])
    assert _last_lines(seen["new"]) == _last_lines(seen["main"])


def test_openrouter_on_a_new_home(tmp_path: Path) -> None:
    _compare(
        tmp_path,
        [
            ("wait", "Select provider"),
            ("keys", ["down", "down", "enter"]),
            ("wait", "OPENROUTER_API_KEY"),
            ("type", "sk-or-v1-test"),
            ("keys", ["enter"]),
            ("wait", "Select default model"),
            ("keys", ["down", "enter"]),
            ("wait", "Select reasoning"),
            ("keys", ["down", "enter"]),
        ],
    )


def test_existing_key_kept_and_a_generic_provider_with_its_base_url(tmp_path: Path) -> None:
    seed = {
        "config.yaml": "model:\n  default: some/model\n  provider: openrouter\n# mine\n",
        ".env": "DEEPSEEK_API_KEY=sk-deepseek-test\n",
    }
    deepseek = 15  # DeepSeek's row in main's provider menu (0-based)
    _compare(
        tmp_path,
        [
            ("wait", "Select provider"),
            ("keys", ["down"] * (deepseek - 2) + ["enter"]),
            ("wait", "[K]eep"),
            ("keys", ["enter"]),
            ("wait", "Base URL"),
            ("keys", ["enter"]),
            ("wait", "Select default model"),
            ("keys", ["enter"]),
            ("wait", "Select reasoning"),
            ("keys", ["enter"]),
        ],
        seed,
    )


def test_leaving_it_unchanged(tmp_path: Path) -> None:
    _compare(tmp_path, [("wait", "Select provider"), ("keys", ["esc"])])


# -- recorded scenarios ---------------------------------------------------------------------------------

CAPTURE = REFS / "tmp/services-model/capture"  # the homes main's records were made in (their path is on screen)


def _menu(title: str, *keys: str) -> tuple[Step, ...]:
    return (("wait", title), ("keys", list(keys)))


def _line(prompt: str, text: str) -> tuple[Step, ...]:
    return (("wait", prompt), ("type", text), ("keys", ["enter"])) if text else (("wait", prompt), ("keys", ["enter"]))


def _row(index: int) -> tuple[Step, ...]:
    """The provider menu of a new home (the cursor on its first row), row *index* (0-based)."""
    return _menu("Select provider", *["down"] * index, "enter")


ZAI = 16
_ZAI_KEY = _line("GLM_API_KEY", "zai-test-0123456789")

SCENARIOS: tuple[Scenario, ...] = (
    Scenario(
        "model-zai-china",
        "hermes model: Z.AI, a key, the endpoint menu (Global highlighted), China, the first model, medium",
        ("model",),
        (*_row(ZAI), *_ZAI_KEY, *_menu("Select Z.AI / GLM endpoint", "down", "enter"),
         *_menu("Select default model", "enter"), *_menu("Select reasoning effort", "enter")),
    ),
    Scenario(
        "model-zai-proxy",
        "hermes model: Z.AI, 'Custom proxy URL', a URL, Esc at the model menu (the key and URL stay)",
        ("model",),
        (*_row(ZAI), *_ZAI_KEY, *_menu("Select Z.AI / GLM endpoint", "down", "down", "enter"),
         *_line("Custom base URL", "https://proxy.example.invalid/v4"), *_menu("Select default model", "esc")),
    ),
    Scenario(
        "model-zai-esc",
        "hermes model: Z.AI, a key, Esc at the endpoint menu",
        ("model",),
        (*_row(ZAI), *_ZAI_KEY, *_menu("Select Z.AI / GLM endpoint", "esc")),
    ),
    Scenario(
        "model-zai-existing",
        "hermes model on a Z.AI home on the China Coding Plan: keep the key, the endpoint menu starts on it, "
        "Enter, the current model, low effort",
        ("model",),
        (*_menu("Select provider", "enter"), *_line("[K]eep", ""), *_menu("Select Z.AI / GLM endpoint", "enter"),
         *_menu("Select default model", "enter"), *_menu("Select reasoning effort", "up", "enter")),
        seed={"config.yaml": "model:\n  default: glm-5.1\n  provider: zai\n",
              ".env": "GLM_API_KEY=zai-test-0123456789\nGLM_BASE_URL=https://open.bigmodel.cn/api/coding/paas/v4\n"},
    ),
)

MOA, VERTEX, BEDROCK, AZURE, AI_GATEWAY = 3, 14, 25, 26, 27
_EFFORT = _menu("Select reasoning effort", "enter")
_TWO_PRESETS = (  # lists indented as main writes them (it re-indents a file it saves; REASONS.md, setup)
    "model:\n  default: anthropic/claude-sonnet-4\n  provider: openrouter\nmoa:\n  default_preset: review\n  presets:\n"
    "    fast:\n      reference_models:\n        - provider: openrouter\n          model: a/one\n"
    "      aggregator:\n        provider: openrouter\n        model: a/two\n"
    "    review:\n      reference_models:\n        - provider: nous\n          model: b/one\n"
    "        - provider: moa\n          model: default\n        - provider: openrouter\n          model: b/two\n"
    "          reasoning_effort: high\n      aggregator:\n        provider: anthropic\n"
)

SCENARIOS += (
    Scenario(
        "model-bedrock-key",
        "hermes model: AWS Bedrock with no AWS credentials, region eu-west-1, a Bedrock API key, the second "
        "curated model, medium",
        ("model",),
        (*_row(BEDROCK), *_line("AWS Region", "eu-west-1"), *_line("Choice [1]", "2"),
         *_line("Bedrock API Key:", "bedrock-key-0123456789abcdef"), *_menu("Select default model", "down", "enter"),
         *_EFFORT),
    ),
    Scenario(
        "model-bedrock-key-blank",
        "hermes model: AWS Bedrock, the API key mode, Enter at the key",
        ("model",),
        (*_row(BEDROCK), *_line("AWS Region", ""), *_line("Choice [1]", "2"), *_line("Bedrock API Key:", "")),
    ),
    Scenario(
        "model-bedrock-key-kept",
        "hermes model: a home with a Bedrock API key and AWS_REGION in .env (Bedrock is the active row): the key "
        "is shown, the region offered, the first model, Skip at the effort",
        ("model",),
        (*_menu("Select provider", "enter"), *_line("AWS Region", ""), *_line("Choice [1]", "2"),
         *_menu("Select default model", "enter"), *_menu("Select reasoning effort", "up", "enter")),
        seed={".env": "AWS_BEARER_TOKEN_BEDROCK=bedrock-key-0123456789abcdef\nAWS_REGION=ap-southeast-2\n"},
    ),
    Scenario(
        "model-bedrock-iam",
        "hermes model: AWS Bedrock, the IAM chain, the first curated model, medium (main first offers to install "
        "its optional 'bedrock' feature: n)",
        ("model",),
        (*_row(BEDROCK), *_line("AWS Region", ""), *_line("Choice [1]", ""), *_line("Install it now?", "n"),
         *_menu("Select default model", "enter"), *_EFFORT),
    ),
    Scenario(
        "model-vertex",
        "hermes model: Google Vertex AI with ADC, a project, the global region, the first model, medium",
        ("model",),
        (*_row(VERTEX), *_line("GCP project ID", "my-proj"), *_line("Vertex region", ""),
         *_menu("Select default model", "enter"), *_EFFORT),
    ),
    Scenario(
        "model-vertex-kept",
        "hermes model: Vertex on a home with a service account path and a project and region: Enter at both, "
        "Esc at the model menu",
        ("model",),
        (*_row(VERTEX), *_line("GCP project ID", ""), *_line("Vertex region", ""),
         *_menu("Select default model", "esc")),
        seed={"config.yaml": "vertex:\n  project_id: kept-proj\n  region: us-central1\n",
              ".env": "VERTEX_CREDENTIALS_PATH=/srv/sa.json\n"},
    ),
    Scenario(
        "model-vertex-region",
        "hermes model: Vertex, no project, region europe-west4, the third model, high",
        ("model",),
        (*_row(VERTEX), *_line("GCP project ID", ""), *_line("Vertex region", "europe-west4"),
         *_menu("Select default model", "down", "down", "enter"), *_menu("Select reasoning effort", "down", "enter")),
    ),
    Scenario(
        "model-azure",
        "hermes model: Azure Foundry, an OpenAI-style URL, a key, the probe fails offline, OpenAI-style, a typed "
        "deployment, medium",
        ("model",),
        (*_row(AZURE), *_line("API endpoint URL", "https://myres.openai.azure.com/openai/v1"),
         *_line("Authentication mode", ""), *_line("API key [", "azure-key-0123456789"), *_line("API format", ""),
         *_line("deployment name", "gpt-5.4"), *_EFFORT),
    ),
    Scenario(
        "model-azure-anthropic",
        "hermes model: Azure Foundry, an /anthropic URL (no probe), a key, a typed Claude deployment, medium",
        ("model",),
        (*_row(AZURE), *_line("API endpoint URL", "https://myres.services.ai.azure.com/anthropic"),
         *_line("Authentication mode", "1"), *_line("API key [", "azure-key-0123456789"),
         *_line("deployment name", "claude-sonnet-4-6"), *_EFFORT),
    ),
    Scenario(
        "model-azure-no-url",
        "hermes model: Azure Foundry, Enter at the endpoint URL",
        ("model",),
        (*_row(AZURE), *_line("API endpoint URL", "")),
    ),
    Scenario(
        "model-azure-kept",
        "hermes model: Azure Foundry on an Azure home: Enter keeps the endpoint and the key, Anthropic-style, "
        "Enter keeps the deployment (the same model: no effort menu), a stale OPENAI_BASE_URL cleared",
        ("model",),
        (*_menu("Select provider", "enter"), *_line("API endpoint URL", ""), *_line("Authentication mode", ""),
         *_line("API key [", ""), *_line("API format", "2"), *_line("deployment name", "")),
        seed={"config.yaml": "model:\n  default: my-deploy\n  provider: azure-foundry\n"
                             "  base_url: https://kept.openai.azure.com/openai/v1\n  api_mode: chat_completions\n"
                             "  auth_mode: api_key\n",
              ".env": "AZURE_FOUNDRY_API_KEY=azure-kept-0123456789\nOPENAI_BASE_URL=http://old.example/v1\n"},
    ),
    Scenario(
        "model-ai-gateway",
        "hermes model: Vercel AI Gateway, a key, the first model, medium",
        ("model",),
        (*_row(AI_GATEWAY), *_line("AI_GATEWAY_API_KEY", "vck-test-0123456789"),
         *_menu("Select default model", "enter"), *_EFFORT),
    ),
    Scenario(
        "model-ai-gateway-blank",
        "hermes model: Vercel AI Gateway, Enter at the key",
        ("model",),
        (*_row(AI_GATEWAY), *_line("AI_GATEWAY_API_KEY", "")),
    ),
    Scenario(
        "model-moa",
        "hermes model: Mixture of Agents on a new home: the shipped preset, medium",
        ("model",),
        (*_row(MOA), *_menu("Mixture of Agents preset", "enter"), *_EFFORT),
    ),
    Scenario(
        "model-moa-esc",
        "hermes model: Mixture of Agents, Esc at the preset menu",
        ("model",),
        (*_row(MOA), *_menu("Mixture of Agents preset", "esc")),
    ),
    Scenario(
        "model-moa-presets",
        "hermes model: Mixture of Agents with two presets of the person's own (the second the default, one slot "
        "MoA itself, the aggregator without a model): the first, low effort",
        ("model",),
        (*_menu("Select provider", "down", "enter"), *_menu("Mixture of Agents preset", "up", "enter"),
         *_menu("Select reasoning effort", "up", "enter")),
        seed={"config.yaml": _TWO_PRESETS, ".env": "OPENROUTER_API_KEY=sk-or-v1-test\n"},
    ),
)

_AUX = _menu("Select provider", "up", "up", "enter")  # "Configure auxiliary models..." from the first row
_AUX_FROM_OPENROUTER = _menu("Select provider", "up", "up", "up", "up", "enter")
_TASKS = "Reset all to auto"
_BACK = _menu(_TASKS, "up", "enter")
_OPENROUTER_HOME = {".env": "OPENROUTER_API_KEY=sk-or-v1-test\n"}
_PINNED = {
    "config.yaml": "model:\n  default: anthropic/claude-sonnet-4\n  provider: openrouter\nauxiliary:\n  vision:\n"
                   "    provider: custom\n    model: llava\n    base_url: http://127.0.0.1:8080/v1\n"
                   "    api_key: ${AUXILIARY_VISION_API_KEY}\n    timeout: 90\n  compression:\n"
                   "    provider: openrouter\n    model: google/gemini-3-flash\n    reasoning_effort: low\n"
                   "delegation:\n  provider: openrouter\n  model: x/sub\n  max_iterations: 30\n",
    ".env": "OPENROUTER_API_KEY=sk-or-v1-test\nAUXILIARY_VISION_API_KEY=sk-aux-0123456789\n",
}

SCENARIOS += (
    Scenario("model-aux-esc", "hermes model: auxiliary models on a new home, Esc at the task menu", ("model",),
             (*_AUX, *_menu(_TASKS, "esc"))),
    Scenario("model-aux-back", "hermes model: auxiliary models on a new home, Back", ("model",), (*_AUX, *_BACK)),
    Scenario(
        "model-aux-vision-direct",
        "hermes model: auxiliary models, Vision, a direct URL with a model and a key, the provider's default "
        "effort, then Back",
        ("model",),
        (*_AUX, *_menu(_TASKS, "enter"), *_menu("auto (recommended)", "down", "enter"),
         *_line("Base URL", "http://127.0.0.1:8080/v1"), *_line("Model slug", "llava"),
         *_line("API key (optional", "sk-aux-0123456789"), *_menu("Select reasoning effort", "enter"), *_BACK),
    ),
    Scenario(
        "model-aux-compression-openrouter",
        "hermes model: auxiliary models on an OpenRouter home, Compression, OpenRouter, its first model, xhigh, "
        "then Back",
        ("model",),
        (*_AUX_FROM_OPENROUTER, *_menu(_TASKS, "down", "enter"), *_menu("auto (recommended)", "down", "enter"),
         *_menu("Select default model", "enter"), *_menu("Select reasoning effort", "up", "up", "up", "up", "enter"),
         *_BACK),
        seed=_OPENROUTER_HOME,
    ),
    Scenario(
        "model-aux-reset",
        "hermes model: auxiliary models with Vision on a direct URL (its key in .env), Compression and Delegation "
        "pinned: Reset all to auto, then Back",
        ("model",),
        (*_AUX_FROM_OPENROUTER, *_menu(_TASKS, "up", "up", "enter"), *_BACK),
        seed=_PINNED,
    ),
    Scenario(
        "model-aux-delegation-auto",
        "hermes model: auxiliary models, Delegation pinned to OpenRouter: back to auto (inherit), then Back",
        ("model",),
        (*_AUX_FROM_OPENROUTER, *_menu(_TASKS, *["down"] * 14, "enter"), *_menu("auto (inherit main agent)", "enter"),
         *_BACK),
        seed=_PINNED,
    ),
    Scenario(
        "model-aux-vision-to-openrouter",
        "hermes model: auxiliary models, Vision moves from its direct URL to OpenRouter (the key pointer goes), "
        "the second model, reasoning disabled, then Back",
        ("model",),
        (*_AUX_FROM_OPENROUTER, *_menu(_TASKS, "enter"), *_menu("auto (recommended)", "down", "down", "enter"),
         *_menu("Select default model", "down", "enter"), *_menu("Select reasoning effort", "up", "enter"), *_BACK),
        seed=_PINNED,
    ),
)

SCENARIOS += (
    Scenario("moa-bare", "hermes moa on a new home: the shipped preset", ("moa",), ()),
    Scenario("moa-list", "hermes moa list with two presets of the person's own and an OpenRouter main model",
             ("moa", "list"), (), seed={"config.yaml": _TWO_PRESETS}),
    Scenario("moa-delete", "hermes moa delete review (the default): the other becomes the default",
             ("moa", "delete", "review"), (), seed={"config.yaml": _TWO_PRESETS}),
    Scenario("moa-delete-unknown", "hermes moa delete nope", ("moa", "delete", "nope"), (),
             seed={"config.yaml": _TWO_PRESETS}),
    Scenario("moa-delete-only", "hermes moa delete default on a new home: the only preset",
             ("moa", "delete", "default"), ()),
)

SCENARIOS += (
    Scenario(
        "moa-configure",
        "hermes moa configure fast on an OpenRouter home: one reference model (OpenRouter's second), Done, the "
        "aggregator (OpenRouter's first)",
        ("moa", "configure", "fast"),
        (*_menu("Select provider", "enter"), *_menu("Select model for openrouter", "down", "enter"),
         *_menu("Add another reference model?", "enter"), ("idle", 1500), ("keys", ["enter"]),
         *_menu("Select model for openrouter", "enter")),
        seed=_OPENROUTER_HOME,
    ),
    Scenario(
        "moa-configure-two",
        "hermes moa configure (the default preset) on an OpenRouter home: two reference models, the aggregator",
        ("moa", "configure"),
        (*_menu("Select provider", "enter"), *_menu("Select model for openrouter", "enter"),
         *_menu("Add another reference model?", "up", "enter"), ("idle", 1500), ("keys", ["enter"]),
         *_menu("Select model for openrouter", "down", "down", "enter"),
         *_menu("Add another reference model?", "enter"), ("idle", 1500), ("keys", ["enter"]),
         *_menu("Select model for openrouter", "enter")),
        seed=_OPENROUTER_HOME,
    ),
    Scenario("moa-configure-none", "hermes moa configure on a new home: no provider is set up", ("moa", "configure"),
             ()),
)

# scenario name -> why the rewrite's record differs from main's (a REASONS.md row when a user can notice it)
KNOWN: dict[str, str] = {
    # main saves its whole normalized read view (each slot's `enabled`, the policies, a flattened copy of the
    # default preset under `moa:`); the rewrite removes the preset and moves the default (REASONS.md)
    "moa-delete": "the preset and the default change; nothing else is rewritten",
    "moa-configure-none": "no provider set up: one line and exit 1 where main shows a RuntimeError traceback",
}
# scenario name -> the step another package builds that this build does not have yet
ELSEWHERE_STEPS: dict[str, str] = {}


# scenario name -> (the rewrite's answers, the lines of main's record that ask what this build never asks):
# main's lazy install of its optional 'bedrock' feature (boto3); this build signs Bedrock requests itself
# (`hermes.model`), so there is nothing to install (REASONS.md, "bedrock: no install offer")
_INSTALL_OFFER = ("\n\nThis needs Hermes' optional 'bedrock' feature, which isn't installed yet.\n"
                  "Install it now? [Y/n] n")
VARIANT: dict[str, tuple[tuple[Step, ...], str]] = {
    "model-bedrock-iam": (
        (*_row(BEDROCK), *_line("AWS Region", ""), *_line("Choice [1]", ""), *_menu("Select default model", "enter"),
         *_EFFORT),
        _INSTALL_OFFER,
    ),
}


# scenario name -> (main's words, the rewrite's): offline, main names OpenRouter's side-task row by its bare
# catalog id; the rewrite by the provider's name, as main does online (REASONS.md, "auxiliary models")
_OPENROUTER_ROW = (("openrouter — 46 models", "OpenRouter — 46 models"),)
RENAMED: dict[str, tuple[tuple[str, str], ...]] = {
    "model-aux-compression-openrouter": _OPENROUTER_ROW,
    "model-aux-vision-to-openrouter": _OPENROUTER_ROW,
    "model-aux-delegation-auto": (("openrouter — 47 models", "OpenRouter — 47 models"),),
}


_SLOT_ROW = (("openrouter  (openrouter)", "OpenRouter  (openrouter)"),)
RENAMED |= {"moa-configure": _SLOT_ROW, "moa-configure-two": _SLOT_ROW}
# scenario name: main saves its whole normalized MoA view; the rewrite the preset's slots (REASONS.md,
# `hermes moa delete`), so config.yaml is compared as the presets it means, everything else as written
AS_PRESETS = frozenset({"moa-configure", "moa-configure-two"})


@pytest.mark.parametrize("scenario", SCENARIOS, ids=lambda s: s.name)
def test_recorded(scenario: Scenario) -> None:
    """The rewrite's record of the scenario equals `main`'s (`contracts/setup/<scenario>.txt`)."""
    if scenario.name in VARIANT:
        _judge_variant(scenario, *VARIANT[scenario.name])
        return
    if scenario.name in AS_PRESETS:
        _judge_presets(scenario)
        return
    judge(scenario, KNOWN, ELSEWHERE_STEPS, CAPTURE / "main", RENAMED.get(scenario.name, ()))


def _judge_variant(scenario: Scenario, steps: tuple[Step, ...], set_aside: str) -> None:
    """The rewrite answers its own steps; the terminal after exit and the files must equal main's record
    once *set_aside* (main's question this build does not ask) is cut from it."""
    home = CAPTURE / "main" / scenario.name
    shutil.rmtree(home, ignore_errors=True)
    mine = Scenario(scenario.name, scenario.what, scenario.args, steps, scenario.seed, scenario.env)
    got = _sections(_same_install(render(mine, drive("new", home, mine), home)))
    record = _same_install((CONTRACTS / f"{scenario.name}.txt").read_text())
    assert set_aside in record
    want = _sections(record.replace(set_aside, ""))
    for title in ELSEWHERE:
        want.pop(title, None)
        got.pop(title, None)
    for title in want:
        if title == "=== file auth.json ===":
            assert _auth_data(got[title]) == _auth_data(want[title])
        elif title == "=== terminal after exit ===" or title.startswith("=== file "):
            assert got.get(title) == want[title], title


def _judge_presets(scenario: Scenario) -> None:
    from hermes.core.config.yaml import parse
    from hermes.services.setup.moa import presets

    home = CAPTURE / "main" / scenario.name
    shutil.rmtree(home, ignore_errors=True)
    got = _sections(_same_install(render(scenario, drive("new", home, scenario), home)))
    record = _same_install((CONTRACTS / f"{scenario.name}.txt").read_text())
    for theirs, ours in RENAMED.get(scenario.name, ()):
        record = record.replace(theirs, ours)
    want = _sections(record)
    for title in (*ELSEWHERE, "=== file auth.json ==="):  # auth.json: main's pool seeding only
        want.pop(title, None)
        got.pop(title, None)
    config = "=== file config.yaml ==="
    ours, theirs = presets(parse(got.pop(config))), presets(parse(want.pop(config)))
    # the aggregator is judged by the summary on the terminal: main's file can lose it (REASONS.md)
    assert [(p.name, p.references) for p in ours.presets] == [(p.name, p.references) for p in theirs.presets]
    assert (ours.default, ours.active) == (theirs.default, theirs.active)
    assert got == want
