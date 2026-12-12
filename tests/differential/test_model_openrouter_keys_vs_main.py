"""OpenRouter's keys as `main` reads them: `OPENAI_API_KEY` is a legacy home for an OpenRouter key, so a
value shaped like one (`sk-or-`) is OpenRouter's (picked by "auto", sent to openrouter.ai), and a real
OpenAI key never is (`main` b085de8e3c, a87d314e44). Both programs run the route probes the real-home judge
uses, offline; provider, URL, wire, model and the credential's name are compared.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from main_tree import launcher, requires_main, venv

pytestmark = requires_main
PROBES = Path(__file__).resolve().parents[2] / "scripts" / "model"
OR_SHAPED = "sk-or-v1-legacy0000000001"
OPENAI = "sk-proj-real000000000002"
POOL = {"version": 1, "providers": {}, "credential_pool": {"openrouter": [
    {"id": "or1", "label": "pooled", "auth_type": "api_key", "priority": 0, "source": "manual",
     "access_token": "sk-or-v1-pooled000000003"}]}}

CASES = {
    "named-legacy-key": ("openrouter", {"OPENAI_API_KEY": OR_SHAPED}, None),
    "named-openai-key": ("openrouter", {"OPENAI_API_KEY": OPENAI}, None),
    "auto-legacy-key": ("", {"OPENAI_API_KEY": OR_SHAPED}, None),
    "auto-openai-key": ("", {"OPENAI_API_KEY": OPENAI}, None),
    "auto-both": ("", {"OPENAI_API_KEY": OPENAI, "OPENROUTER_API_KEY": "sk-or-v1-own0000000004"}, None),
    "auto-pool-only": ("", {}, POOL),
    "auto-pool-before-other-key": ("", {"OPENAI_API_KEY": OPENAI}, POOL),
    "named-legacy-bound-elsewhere": ("openrouter", {"OPENAI_API_KEY": OR_SHAPED,
                                                    "OPENAI_BASE_URL": "https://proxy.example.com/v1"}, None),
    "named-pool-beside-legacy": ("openrouter", {"OPENAI_API_KEY": OR_SHAPED}, POOL),
}


def probe(side: str, home: Path) -> dict:
    env = {"PATH": os.environ.get("PATH", ""), "HOME": str(home.parent / "account"), "LANG": "C.UTF-8",
           "BENCH_HOME": str(home), "HERMES_HOME": str(home)}
    if side == "main":
        command = [str(launcher()), str(venv() / "bin" / "python"), str(PROBES / "_route_probe_main.py")]
    else:
        command = [sys.executable, str(PROBES / "_route_probe_rewrite.py")]
    done = subprocess.run(["unshare", "-rn", *command], env=env, capture_output=True, text=True, timeout=120)
    line = next((x for x in done.stdout.splitlines() if x.startswith("ROUTE ")), "")
    assert line, done.stderr[-2000:]
    record = json.loads(line[6:])
    record.pop("role")
    record.pop("source", None)
    return record


@pytest.mark.parametrize("case", sorted(CASES))
def test_openrouter_keys_resolve_as_main(case: str, tmp_path: Path) -> None:
    provider, env, auth = CASES[case]
    routes = {}
    for side in ("main", "rewrite"):
        home = tmp_path / side / "home"
        home.mkdir(parents=True)
        (home.parent / "account").mkdir()
        named = f"  provider: {provider}\n" if provider else ""
        (home / "config.yaml").write_text(f"model:\n{named}  default: anthropic/claude-sonnet-4.5\n")
        (home / ".env").write_text("".join(f"{k}={v}\n" for k, v in env.items()))
        if auth:
            (home / "auth.json").write_text(json.dumps(auth, indent=2))
        routes[side] = probe(side, home)
    main, mine = routes["main"], routes["rewrite"]
    if main.get("error"):
        assert mine.get("error"), (main, mine)
        return
    assert {k: mine.get(k) for k in main} == main
