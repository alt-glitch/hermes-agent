"""The daily install snapshot (`hermes.install.snapshot`) against `main`'s on the same generated homes.

Once a rolling day a consented install reports how its profile is configured: the main provider, the terminal
backend, the memory provider, whether a local model is used, the display language, bucketed counts of MCP
servers, plugins, skills, cron jobs, profiles and messaging platforms, the group chats it hosts, the host's RAM
and GPU, and who hosts it (`main`'s `collect_install_snapshot`). The operator's decision (SPEC section 6.2) is to
collect what `main` collects, field for field, so each generated home's snapshot must equal `main`'s.

Both sides read the same home and the same process environment (`HERMES_HOSTING`, and `HERMES_LANGUAGE` as
the profile's `.env` puts it there): `main` with its raw config (as its relay reads it), this build through
`hermes.agent.census.census`, the function every surface's recorder calls. Left out, by design: the three
fields `main` reads from its update machinery (`behind_bucket`, `release_channel`, `version_age_bucket`); a
source checkout reports them `unknown` here and the baseline checkout is a git tree. A `base_url` that is not
a URL is not generated: `main`'s parser takes any text as a host name and counts it local; here it is no
endpoint at all. Messaging platforms are generated only off (no `.env` tokens, no `platforms:`): the count
of connected platforms differs from `main`'s and is handed to the overall lead (plans/overall.md, "From
proofs", 2026-12-15).

Cases mined from `main`'s fix history: f6f0d47d2b (a bare auxiliary endpoint and a bare-named local provider
count as a local model), 33e9504e93 (an external-process provider is not a local server), ccd1a274e8 (a
user-named provider reads `custom`), 5bfa6f442c (hosting), 29cfe1d201 (group chats).
"""

import json
from pathlib import Path

from baseline import requires_baseline, run_baseline
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from hermes.agent.census import census
from hermes.core.home import Home

pytestmark = requires_baseline

_FROM_UPDATE_MACHINERY = ("behind_bucket", "release_channel", "version_age_bucket")

_MAIN = """
import json, os, sys
base = dict(os.environ)
from hermes_constants import reset_hermes_home_key_cache
from hermes_cli.observability.shared_metrics_snapshot import collect_install_snapshot
out = []
for case in json.load(sys.stdin):
    os.environ.clear()
    os.environ.update(base)
    os.environ["HERMES_HOME"] = case["home"]
    os.environ.update(case["environ"])
    reset_hermes_home_key_cache()
    out.append(collect_install_snapshot(case["config"]))
print(json.dumps(out))
"""

_PROVIDERS = ("", "anthropic", "openrouter", "nous", "openai-codex", "gemini", "custom", "custom:my-box", "ollama",
              "lmstudio", "lm-studio", "lm_studio", "llama.cpp", "vllm", "local", "my-own-provider", "Anthropic", "glm",
              "claude", "grok", "openai", "OpenAI", "copilot-acp", "auto", "main", "my-box", "custom:lan-box")
_URLS = ("", "http://localhost:11434/v1", "http://127.0.0.1:8080", "http://192.168.1.20:1234/v1", "http://10.1.2.3/v1",
         "http://172.20.0.5:8000", "http://172.40.0.5:8000", "http://gpu.local:8000", "https://api.example.com/v1",
         "http://[::1]:8080/v1", "http://ollama:11434", "http://100.100.1.1:8000", "http://host.docker.internal:1234")
_BACKENDS = ("", "local", "docker", "ssh", "modal", "Docker", "singularity", "daytona", "kubernetes", "vercel_sandbox")
_MEMORY = ("", "honcho", "mem0", "holographic", "byterover", "supermemory", "my-memory", "Honcho")
_LANGUAGES = ("", "en", "fr", "zh", "ja", "xx", "ZH", "de", "pt-BR", "es", "french", "zh-hant", "en-GB")
_PROFILES = ("work", "bot-2", "research", "x")

_slot = st.fixed_dictionaries({}, optional={
    "provider": st.sampled_from(_PROVIDERS), "base_url": st.sampled_from(_URLS),
    "api_key": st.sampled_from(("", "sk-local", "  "))})

_config = st.fixed_dictionaries({}, optional={
    "model": st.one_of(_slot, st.sampled_from(("anthropic/claude", ""))),
    "auxiliary": st.dictionaries(st.sampled_from(("vision", "compression", "web_extract", "title")), _slot,
                                 max_size=3),
    "terminal": st.fixed_dictionaries({}, optional={"backend": st.sampled_from(_BACKENDS)}),
    "memory": st.fixed_dictionaries({}, optional={"provider": st.sampled_from(_MEMORY)}),
    "mcp_servers": st.dictionaries(st.sampled_from(("a", "b", "c", "d", "e", "f")),
                                   st.one_of(st.just({}), st.just({"enabled": False}), st.just({"enabled": True}),
                                             st.just("not a mapping")), max_size=6),
    "plugins": st.fixed_dictionaries({}, optional={
        "enabled": st.one_of(st.lists(st.sampled_from(("one", "two", "three")), max_size=3), st.just("one"))}),
    "display": st.fixed_dictionaries({}, optional={"language": st.sampled_from(_LANGUAGES)}),
    "compression": st.fixed_dictionaries({}, optional={
        "prepare_ahead": st.sampled_from((True, False, "yes", "on", "off", 1, 0, None))}),
    # named endpoints: `my-box` and `lan-box` (`custom:lan-box`) at a generated address
    "providers": st.dictionaries(st.sampled_from(("my-box", "lan-box")),
                                 st.fixed_dictionaries({"base_url": st.sampled_from(_URLS[1:])}), max_size=2),
})

_case = st.fixed_dictionaries({
    "config": _config,
    "language_env": st.sampled_from(("", "fr", "ja", "xx", "german", "pt-BR", "zh_CN")),
    "hosting": st.sampled_from(("", "nous_cloud", "NOUS_CLOUD", "elsewhere")),
    "skills": st.integers(0, 3),
    "jobs": st.lists(st.sampled_from((True, False, None)), max_size=4),
    "profiles": st.lists(st.sampled_from(_PROFILES), max_size=3, unique=True),
})


def _home(root: Path, case: dict) -> Path:
    home = root / "home"
    home.mkdir(parents=True)
    (home / "config.yaml").write_text(json.dumps(case["config"]), encoding="utf-8")   # JSON is YAML both read
    for n in range(case["skills"]):
        skill = home / "skills" / ("tools" if n % 2 else "notes") / f"skill-{n}"
        skill.mkdir(parents=True)
        (skill / "SKILL.md").write_text(f"---\nname: skill-{n}\ndescription: one\n---\nBody.\n", encoding="utf-8")
    if case["jobs"]:
        jobs = [{"id": f"j{n}", "prompt": "p", **({} if on is None else {"enabled": on})}
                for n, on in enumerate(case["jobs"])]
        (home / "cron").mkdir()
        (home / "cron" / "jobs.json").write_text(json.dumps({"jobs": jobs}), encoding="utf-8")
    for name in case["profiles"]:
        (home / "profiles" / name).mkdir(parents=True)
        (home / "profiles" / name / "config.yaml").write_text("{}\n", encoding="utf-8")
    return home


def _environ(case: dict) -> dict[str, str]:
    pairs = (("HERMES_HOSTING", case["hosting"]), ("HERMES_LANGUAGE", case["language_env"]))
    return {key: value for key, value in pairs if value}


@given(cases=st.lists(_case, min_size=6, max_size=6))
@settings(max_examples=6, deadline=None, derandomize=True,
          suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow,
                                 HealthCheck.data_too_large])
def test_the_daily_snapshot_is_mains(tmp_path_factory, cases):
    homes = [_home(tmp_path_factory.mktemp("census"), case) for case in cases]
    theirs = run_baseline(_MAIN, [{"home": str(home), "config": case["config"], "environ": _environ(case)}
                                  for home, case in zip(homes, cases, strict=True)])
    for home, case, main in zip(homes, cases, theirs, strict=True):
        snapshot, _ = census(Home.at(home), _environ(case), {})
        ours = {k: v for k, v in snapshot.dimensions().items() if k not in _FROM_UPDATE_MACHINERY}
        expected = {k: v for k, v in main.items() if k not in _FROM_UPDATE_MACHINERY}
        assert ours == expected, case
