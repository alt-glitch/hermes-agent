"""External secret sources at start-up (`secrets.bitwarden`, `secrets.onepassword`), differential: the same
profile under `main` (b.sh) and under this build, `hermes chat -q` against `tests/e2e/fake_provider.py`, with a
stand-in `bws` and `op` on PATH (they answer from a JSON file and log every run).

Compared: the API key each side's model request carried (`authorization`, from `model.api_key:
${OPENAI_API_KEY}`), the reply printed, and which helper calls ran. Cases follow `main`'s precedence
(agent/secret_sources/registry.apply_all): a key only in Bitwarden;
a stale `.env` key replaced (override_existing defaults true) or kept (override_existing: false,
preserve_existing); 1Password's mapped name beating Bitwarden's bulk one; a disabled source never running its
binary; a failing source leaving the `.env` key in place; a named profile's `FOO_<PROFILE>` filling `FOO`.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from main_tree import environment, hermes, launcher, requires_main
from tests.e2e import fake_provider

pytestmark = [requires_main, pytest.mark.platforms("posix")]
NEW = Path(sys.executable).parent / "hermes"
PROJECT = "0d5b2bd6-1c2f-4d73-9b1e-3a4c5d6e7f80"
BWS = """#!/usr/bin/env python3
import json, os, sys
root = os.path.dirname(os.path.abspath(__file__))
with open(os.path.join(root, "runs.log"), "a") as log:
    log.write("bws " + " ".join(sys.argv[1:]) + " token=" + os.environ.get("BWS_ACCESS_TOKEN", "") + "\\n")
answer = json.load(open(os.path.join(root, "vault.json")))
if answer.get("bws_fail"):
    sys.stderr.write("Error:\\n   0: Unauthorized\\n")
    sys.exit(1)
print(json.dumps([{"key": k, "value": v} for k, v in answer["bws"].items()]))
"""
OP = """#!/usr/bin/env python3
import json, os, sys
root = os.path.dirname(os.path.abspath(__file__))
with open(os.path.join(root, "runs.log"), "a") as log:
    log.write("op " + " ".join(sys.argv[1:]) + "\\n")
answer = json.load(open(os.path.join(root, "vault.json")))
print(answer["op"][sys.argv[-1]])
"""
# The key reaches the request through config.yaml, so a source must run before the config is read.
CONFIG = ("model:\n  provider: custom\n  default: fake-model\n  base_url: http://127.0.0.1:{port}/v1\n"
          "  api_key: ${{OPENAI_API_KEY}}\n")
BITWARDEN = f"  bitwarden:\n    enabled: true\n    project_id: {PROJECT}\n    cache_ttl_seconds: 0\n"


def _machine(tmp: Path, vault: dict[str, object]) -> Path:
    tools = tmp / "tools"
    tools.mkdir(parents=True)
    for name, text in (("bws", BWS), ("op", OP)):
        (tools / name).write_text(text)
        (tools / name).chmod(0o755)
    (tools / "vault.json").write_text(json.dumps(vault))
    return tools


def _session(main: bool, tmp: Path, tools: Path, config: str, dotenv: str, profile: str = "",
             script: list[dict[str, object]] | None = None) -> tuple[list[dict], subprocess.CompletedProcess[str]]:
    """The model requests one side's `chat -q` sent, in a home of its own, and the finished process."""
    side = tmp / ("main" if main else "new")
    root = side / "home"
    home = root / "profiles" / profile if profile else root
    home.mkdir(parents=True)
    log = side / "requests.jsonl"
    server = fake_provider.serve(script or [{"text": "answered"}], log)
    (tools / "runs.log").write_text("")
    try:
        (home / "config.yaml").write_text(CONFIG.format(port=server.server_address[1]) + config)
        (home / ".env").write_text(dotenv)
        args = [*(["-p", profile] if profile else []), "chat", "-q", "hello", "-Q"]
        if main:
            base = environment()
            argv = [str(launcher()), "/usr/bin/env", f"PATH={tools}:{base['PATH']}", f"HOME={side}", str(hermes()),
                    *args]
            env = {k: v for k, v in os.environ.items() if not k.startswith("HERMES_")} | {"BENCH_HOME": str(root)}
        else:
            argv = [str(NEW), *args]
            env = {k: v for k, v in os.environ.items() if not k.startswith(("HERMES_", "OPENAI_"))} | {
                "HERMES_HOME": str(root), "PATH": f"{tools}:{os.environ['PATH']}", "HOME": str(side)}
        done = subprocess.run(argv, env=env, cwd=side, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                              timeout=180, check=False)
    finally:
        server.shutdown()
        server.server_close()
    sent = [r for r in fake_provider.requests(log) if r["path"].rstrip("/").endswith("/chat/completions")]
    assert sent, (done.stdout, done.stderr)
    return sent, done


def _run(main: bool, tmp: Path, tools: Path, config: str, dotenv: str, profile: str = "") -> tuple[str, str, str]:
    """(authorization sent, reply printed, helper runs) for one side in a home of its own."""
    sent, done = _session(main, tmp, tools, config, dotenv, profile)
    # Which helper calls ran, not how often: main applies the sources once per process it starts.
    runs = sorted({line.split(" token=")[0] for line in (tools / "runs.log").read_text().splitlines()})
    return sent[0]["headers"].get("authorization", ""), done.stdout.strip(), "\n".join(runs)


CASES = {
    "only-in-bitwarden": ({"bws": {"OPENAI_API_KEY": "sk-from-bitwarden"}}, "secrets:\n" + BITWARDEN,
                          "BWS_ACCESS_TOKEN=0.machine-token\n", "Bearer sk-from-bitwarden"),
    "replaces-a-stale-dotenv-key": ({"bws": {"OPENAI_API_KEY": "sk-rotated"}}, "secrets:\n" + BITWARDEN,
                                    "BWS_ACCESS_TOKEN=0.machine-token\nOPENAI_API_KEY=sk-stale\n", "Bearer sk-rotated"),
    "override-existing-off": ({"bws": {"OPENAI_API_KEY": "sk-rotated"}},
                              "secrets:\n" + BITWARDEN + "    override_existing: false\n",
                              "BWS_ACCESS_TOKEN=0.machine-token\nOPENAI_API_KEY=sk-dotenv\n", "Bearer sk-dotenv"),
    "preserve-existing": ({"bws": {"OPENAI_API_KEY": "sk-rotated"}},
                          "secrets:\n  preserve_existing: [OPENAI_API_KEY]\n" + BITWARDEN,
                          "BWS_ACCESS_TOKEN=0.machine-token\nOPENAI_API_KEY=sk-dotenv\n", "Bearer sk-dotenv"),
    "mapped-beats-bulk": ({"bws": {"OPENAI_API_KEY": "sk-bulk"}, "op": {"op://ai/openai/key": "sk-mapped"}},
                          "secrets:\n" + BITWARDEN + "  onepassword:\n    enabled: true\n    cache_ttl_seconds: 0\n"
                          "    env:\n      OPENAI_API_KEY: op://ai/openai/key\n",
                          "BWS_ACCESS_TOKEN=0.machine-token\n", "Bearer sk-mapped"),
    "disabled-never-runs": ({"bws": {"OPENAI_API_KEY": "sk-from-bitwarden"}},
                            f"secrets:\n  bitwarden:\n    enabled: false\n    project_id: {PROJECT}\n",
                            "BWS_ACCESS_TOKEN=0.machine-token\nOPENAI_API_KEY=sk-dotenv\n", "Bearer sk-dotenv"),
    "a-failing-source-keeps-dotenv": ({"bws": {}, "bws_fail": True}, "secrets:\n" + BITWARDEN,
                                      "BWS_ACCESS_TOKEN=0.machine-token\nOPENAI_API_KEY=sk-dotenv\n",
                                      "Bearer sk-dotenv"),
}


@pytest.mark.parametrize("case", list(CASES))
def test_secret_sources_as_main(tmp_path: Path, case: str) -> None:
    vault, config, dotenv, expected = CASES[case]
    theirs = _run(True, tmp_path, _machine(tmp_path / "m", vault), config, dotenv)
    ours = _run(False, tmp_path, _machine(tmp_path / "n", vault), config, dotenv)
    assert ours == theirs, (theirs, ours)
    assert ours[0] == expected and ours[1] == "answered"


def test_a_named_profiles_suffixed_key_fills_the_plain_name_as_main(tmp_path: Path) -> None:
    vault = {"bws": {"OPENAI_API_KEY_WORK": "sk-for-work"}}
    config, dotenv = "secrets:\n" + BITWARDEN, "BWS_ACCESS_TOKEN=0.machine-token\n"
    theirs = _run(True, tmp_path, _machine(tmp_path / "m", vault), config, dotenv, profile="work")
    ours = _run(False, tmp_path, _machine(tmp_path / "n", vault), config, dotenv, profile="work")
    assert ours == theirs and ours[0] == "Bearer sk-for-work", (theirs, ours)


# What a bulk source applies: two credentials no shape pass recognises bare, one with a credential shape, a key
# spanning lines, and settings that must stay readable (a region, a host under a secret-looking name, an id).
VAULT_VALUES = {
    "SERVICE_TOKEN": "q7Rz2vLx9TmPw4Ks",
    "DB_PASSWORD": "correcthorse",
    "DATABASE_URL": "postgres://app:Zq8wLm3pR7xy@db.internal:5432/prod",
    "DEPLOY_KEY": "line-one-AAAAB3NzaC1yc2E\nline-two-QQQQB3NzaC1yc2E",
    "AWS_REGION": "eu-central-1",
    "AUTH_PROVIDER": "login.example.com",
    "BUILD_ID": "build-20261214-0042",
}


def test_a_value_a_source_applied_is_masked_in_a_tool_result_as_main(tmp_path: Path) -> None:
    """main's agent/redact_secret_sources.py: each value a source applied is scrubbed by exact substring from every
    tool result (the shape passes cannot tell an opaque vault value), but only one that is secret-named and not a
    plain word or host, credential-shaped, or multi-line; settings a bulk source also carries stay readable."""
    printed = " ; ".join(f'printf "%s=%s\\n" {name} "${name}"' for name in VAULT_VALUES)
    script = [{"tool_calls": [{"name": "terminal", "arguments": {"command": printed}}]}, {"text": "answered"}]
    vault = {"bws": dict(VAULT_VALUES)}
    # Granted by name: the rewrite's commands get only allowlisted variables otherwise (TS12); main passes them.
    granted = f"terminal:\n  env_passthrough: [{', '.join(VAULT_VALUES)}]\n"
    config, dotenv = granted + "secrets:\n" + BITWARDEN, "BWS_ACCESS_TOKEN=0.machine-token\nOPENAI_API_KEY=sk-dotenv\n"

    def shown(main: bool) -> dict[str, object]:
        sent, done = _session(main, tmp_path, _machine(tmp_path / ("m" if main else "n"), vault), config, dotenv,
                              script=script)
        results = [m for r in sent for m in r["body"]["messages"] if m.get("role") == "tool"]
        assert results, (done.stdout, done.stderr)
        content = results[-1]["content"]
        text = content if isinstance(content, str) else json.dumps(content, ensure_ascii=False)
        return {name: value.splitlines()[0] in text for name, value in VAULT_VALUES.items()} | {
            "marked": text.count("«redacted:secret-source»")}

    theirs, ours = shown(True), shown(False)
    assert ours == theirs, (theirs, ours)
    assert not ours["SERVICE_TOKEN"] and not ours["DB_PASSWORD"] and ours["AWS_REGION"] and ours["BUILD_ID"]


@pytest.mark.parametrize("granted", [False, True])
def test_a_sources_bootstrap_token_never_reaches_a_command_as_main(tmp_path: Path, granted: bool) -> None:
    """main's Tier-1 scrub (terminal_backends/local_env_policy._secret_source_bootstrap_env): the token that unlocks
    every other secret never reaches a spawned command, a renamed one included; the source hands it to its own CLI."""
    names = ["BWS_ACCESS_TOKEN", "VAULT_MACHINE_TOKEN"]
    printed = " ; ".join(f'printf "%s=%s\\n" {name} "${{{name}:-unset}}"' for name in names)
    script = [{"tool_calls": [{"name": "terminal", "arguments": {"command": printed}}]}, {"text": "answered"}]
    grant = f"terminal:\n  env_passthrough: [{', '.join(names)}]\n" if granted else ""
    config = grant + "secrets:\n" + BITWARDEN + "  onepassword:\n    enabled: true\n    cache_ttl_seconds: 0\n" \
        "    service_account_token_env: VAULT_MACHINE_TOKEN\n    env:\n      OPENAI_API_KEY: op://ai/openai/key\n"
    dotenv = "BWS_ACCESS_TOKEN=0.machine-token\nVAULT_MACHINE_TOKEN=ops_machine-token\n"
    vault = {"bws": {}, "op": {"op://ai/openai/key": "sk-mapped"}}

    def shown(main: bool) -> str:
        sent, done = _session(main, tmp_path, _machine(tmp_path / ("m" if main else "n"), vault), config, dotenv,
                              script=script)
        results = [m for r in sent for m in r["body"]["messages"] if m.get("role") == "tool"]
        assert results, (done.stdout, done.stderr)
        return json.loads(results[-1]["content"])["output"]

    theirs, ours = shown(True), shown(False)
    assert ours == theirs, (theirs, ours)
    assert "machine-token" not in ours
