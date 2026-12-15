"""TS12: no credential Hermes reads reaches a child it starts, unless the user grants that name.

Names come from what Hermes reads credentials by (the secret rows of the settings table the CLI
ships, the provider key names `hermes.model` resolves, the backends' own tokens), in exact, lower,
mixed case and `_N` variants, mixed with names a user's tools rely on. The child environment must
hold no credential name that was not granted, and keep the benign ones. Baseline counterexample
(`main`, `env.py`/`env2.py`): `ANTHROPIC_AUTH_TOKEN`, which the Anthropic SDK reads from Hermes's own
environment, passed main's name blocklist into terminal children; it is the first `@example`.
"""

import json
import os
import tempfile
from pathlib import Path

import pytest
from hypothesis import example, given, settings
from hypothesis import strategies as st

from hermes.core.config.store import ConfigStore
from hermes.core.home import Home
from hermes.tools.exec import child_environ
from hermes.tools.exec.terminal import terminal
from hermes.tools.registry.types import ConversationState, ToolContext

_SETTINGS = Path(__file__).resolve().parents[2] / "src" / "hermes" / "core" / "config" / "env_settings.json"
_KNOWN = (
    "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_API_KEY", "ANTHROPIC_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN", "OPENAI_API_KEY",
    "OPENROUTER_API_KEY", "DEEPSEEK_API_KEY", "GITHUB_TOKEN", "GH_TOKEN", "TELEGRAM_BOT_TOKEN", "MODAL_TOKEN_ID",
    "MODAL_TOKEN_SECRET", "DAYTONA_API_KEY", "VERCEL_TOKEN", "VERCEL_OIDC_TOKEN", "HF_TOKEN",
    "AWS_BEARER_TOKEN_BEDROCK", "TOOL_GATEWAY_USER_TOKEN", "SUDO_PASSWORD", "HERMES_MODEL_API_KEY",
    "BWS_ACCESS_TOKEN", "OP_SERVICE_ACCOUNT_TOKEN", "AUXILIARY_VISION_API_KEY", "GATEWAY_RELAY_X_SECRET",
)
MACHINE_TOKENS = frozenset(("BWS_ACCESS_TOKEN", "OP_SERVICE_ACCOUNT_TOKEN"))
BENIGN = ("PATH", "HOME", "LANG", "LC_ALL", "TERM", "SSH_AUTH_SOCK", "XDG_CONFIG_HOME", "GOPATH", "HTTPS_PROXY",
          "no_proxy", "EDITOR", "DISPLAY", "TZ", "KUBECONFIG", "AWS_PROFILE")


def _credentials() -> tuple[str, ...]:
    rows = json.loads(_SETTINGS.read_text(encoding="utf-8"))["optional"]
    return tuple(sorted({row[0] for row in rows if row[2]} | set(_KNOWN)))


CREDENTIALS = _credentials()
_VARIANTS = (str, str.lower, lambda n: n[:1] + n[1:].lower(), lambda n: f"{n}_2", lambda n: f"{n}_10")
credential_names = st.builds(lambda name, variant: variant(name), st.sampled_from(CREDENTIALS),
                             st.sampled_from(_VARIANTS))


def _is_credential(name: str) -> bool:
    base = name.rstrip("0123456789").rstrip("_") if name[-1:].isdigit() else name
    return base.upper() in CREDENTIALS


@settings(max_examples=300, deadline=None)
@given(st.dictionaries(st.one_of(credential_names, st.sampled_from(BENIGN)), st.text("abcxyz0129", min_size=1,
                                                                                     max_size=12), max_size=25),
       st.lists(credential_names, max_size=3))
@example({"ANTHROPIC_AUTH_TOKEN": "sk-ant-oat01-x", "PATH": "/usr/bin"}, [])
@example({"OPENROUTER_API_KEY_2": "x", "github_token": "y", "LANG": "C.UTF-8"}, ["github_token"])
@example({"BWS_ACCESS_TOKEN": "0.machine", "op_service_account_token": "ops_x"},
         ["BWS_ACCESS_TOKEN", "op_service_account_token"])
def test_no_ungranted_credential_reaches_a_child(environ: dict[str, str], grants: list[str]) -> None:
    """A grant passes its name, except a secret source's machine token: that one never reaches a child (main's
    Tier 1, local_env_policy._secret_source_bootstrap_env)."""
    child = child_environ(environ, grants)
    leaked = {n for n in child if _is_credential(n) and n not in grants}
    assert leaked == set()
    assert {n for n in environ if n in BENIGN} <= set(child)
    assert {n for n in child if n.upper() in MACHINE_TOKENS} == set()
    assert {n for n in grants if n in environ and n.upper() not in MACHINE_TOKENS} <= set(child)


@pytest.mark.platforms("posix")
def test_a_real_terminal_child_sees_no_credential() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "home").mkdir()
        environ = {"PATH": os.environ["PATH"], "HOME": tmp, "TMPDIR": tmp, **{n: "secret-value" for n in CREDENTIALS}}
        home = Home.at(root / "home")
        ctx = ToolContext(home=home, cwd=root, environ=environ, session_id="ts12", platform="cli",
                          config=ConfigStore(Path(os.fspath(home))).load(lookup=environ.get), state=ConversationState())
        names = set(json.loads(terminal({"command": "env | cut -d= -f1"}, ctx))["output"].split())
        ctx.state.close()
    assert names & set(CREDENTIALS) == set()


def test_managed_names_are_never_terminal_grants() -> None:
    from hermes.core.config.store import Config
    from hermes.model import providers
    from hermes.tools.exec import policy

    managed = set(CREDENTIALS)
    for provider in providers():
        managed.update(provider.keys)
    grants = [variant(name) for name in managed for variant in _VARIANTS]
    grants += ["MY_TOOL_TOKEN", "DEMO_STAGE"]
    config = Config({"terminal": {"env_passthrough": grants, "docker_forward_env": grants}})
    result = policy(config, {})
    assert result.env_passthrough == result.docker_forward_env == ("MY_TOOL_TOKEN", "DEMO_STAGE")
