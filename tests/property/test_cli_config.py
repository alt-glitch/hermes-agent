"""`hermes config show` / `config get` properties.

PP-06 (paths and values leak from the launch profile) and PP-04 (one profile name, every
spelling): whatever profile the process was launched in, and however the target profile is
spelled (`-p`, or the sticky `active_profile` written with a BOM, CRLF, padding or upper case),
every path these commands print is under the target's home and every value they show comes from
the target's files or the launch environment, never from another profile's files.

SECRET-DISPLAY: with redaction on, `config get` of a secret-named key, or of any section above
it, never prints the secret unmasked unless `--raw` is given.
"""

import argparse
import contextlib
import io
import json
import string
import tempfile
from pathlib import Path

from hypothesis import HealthCheck, example, given, settings
from hypothesis import strategies as st

from hermes.cli.commands import config as cmd
from hermes.cli.context import Context
from hermes.cli.table import Root
from hermes.core import home as homes

NAMES = ["work", "ops", "dev-2", "q_1"]
spellings = st.sampled_from(["{}", " {} ", "{}\n", "{}\r\n", "\ufeff{}", "\ufeff{}\r\n", "upper"])


def _run(handler, environ: dict[str, str], profile: str | None, **args) -> tuple[int, str]:
    home = homes.resolve(environ, profile)
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
        code = handler(Context(None, home, environ, argparse.Namespace(**args), Root.of()))
    return code, out.getvalue()


def _profile_files(home: Path, name: str) -> None:
    home.mkdir(parents=True, exist_ok=True)
    (home / "config.yaml").write_text(json.dumps({"model": f"model-of-{name}", "timezone": f"tz-{name}"}))
    (home / ".env").write_text(f"OPENROUTER_API_KEY={_key(name)}\n")


def _key(name: str) -> str:
    """A key whose mask (first and last four characters) differs per profile."""
    return f"{name:_<4}-secret-value-{name:_>4}"


@settings(max_examples=60, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(
    target=st.sampled_from([*NAMES, "default"]),
    launch=st.sampled_from([*NAMES, "default"]),
    via_sticky=st.booleans(),
    spelling=spellings,
)
@example(target="work", launch="ops", via_sticky=True, spelling="\ufeff{}\r\n")
def test_show_reads_only_the_target_profile(target: str, launch: str, via_sticky: bool, spelling: str) -> None:
    """PP-06, PP-04."""
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / "root"
        for name in [*NAMES, "default"]:
            _profile_files(root if name == "default" else root / "profiles" / name, name)
        launch_home = root if launch == "default" else root / "profiles" / launch
        # The old CLI had already loaded the launch profile's .env into the process environment.
        environ = {
            "HOME": tmp,
            "HERMES_HOME": str(root if via_sticky else launch_home),
            "OPENROUTER_API_KEY": _key(launch),
        }
        written = target.upper() if spelling == "upper" else spelling.format(target)
        if via_sticky:
            (root / "active_profile").write_text(written, encoding="utf-8")
        code, out = _run(cmd.show, environ, None if via_sticky else written.lstrip("\ufeff"))
        target_home = root if target == "default" else root / "profiles" / target
        assert code == 0
        assert f"Config:       {target_home / 'config.yaml'}\n" in out
        assert f"Secrets:      {target_home / '.env'}\n" in out
        assert f"Model:        model-of-{target}\n" in out and f"Timezone:     tz-{target}\n" in out
        assert f"OpenRouter     {cmd.mask_secret(_key(target))}\n" in out
        others = [n for n in [*NAMES, "default"] if n != target]
        assert not any(f"model-of-{n}\n" in out or f"tz-{n}\n" in out for n in others)


SECRET_LEAVES = [
    "api_key",
    "token",
    "client_secret",
    "password",
    "private_key",
    "bot_token",
    "X-API-Key",
    "access_token",
    "jwt",
    "openai_api_key",
]
secret_values = st.text(string.ascii_letters + string.digits, min_size=4, max_size=30).map(lambda s: "zzQ" + s)
paths = st.sampled_from(
    [
        ("model",),
        ("providers", "p"),
        ("custom_providers", 0),
        ("platforms", "telegram"),
        ("mcp_servers", "srv", "headers"),
        ("mcp_servers", "srv", "env"),
        ("auxiliary", "vision"),
        ("fallback_model",),
        ("my_plugin", "nested"),
    ]
)


def _place(tree: dict, path: tuple, leaf: str, value) -> dict:
    node: object = tree
    for i, step in enumerate(path):
        nxt = path[i + 1] if i + 1 < len(path) else None
        if isinstance(step, int):
            node.append({} if nxt is None or isinstance(nxt, str) else [])  # type: ignore[union-attr]
            node = node[-1]  # type: ignore[index]
        else:
            node = node.setdefault(step, [] if isinstance(nxt, int) else {})  # type: ignore[union-attr]
    node[leaf] = value  # type: ignore[index]
    return tree


@settings(max_examples=150, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(
    path=paths,
    leaf=st.sampled_from(SECRET_LEAVES),
    secret=secret_values,
    shape=st.sampled_from(["str", "list", "int"]),
    as_json=st.booleans(),
    env_name=st.booleans(),
)
@example(path=("providers", "p"), leaf="api_key", secret="zzQabcdefghijk", shape="list", as_json=False, env_name=False)
def test_get_never_prints_a_secret_unmasked(path, leaf, secret, shape, as_json, env_name) -> None:
    """SECRET-DISPLAY. The `list` example is the old code's hole: a list under a secret-named key
    printed every item in clear."""
    value = {"str": secret, "list": [secret], "int": int("9" * 13)}[shape]
    shown = str(value) if shape == "int" and not env_name else secret
    with tempfile.TemporaryDirectory() as tmp:
        home = Path(tmp) / "home"
        home.mkdir()
        (home / "config.yaml").write_text(json.dumps(_place({}, path, leaf, value)))
        (home / ".env").write_text(f"SOMETHING_API_KEY={secret}\n")
        environ = {"HOME": tmp, "HERMES_HOME": str(home)}
        keys = (
            ["SOMETHING_API_KEY"]
            if env_name
            else [
                ".".join(str(p) for p in path[:n]) + ("." + leaf if n == len(path) else "")
                for n in range(1, len(path) + 1)
            ]
        )
        for key in keys:
            code, out = _run(cmd.get, environ, None, key=key, json=as_json, raw=False)
            assert code == 0 and shown not in out, (key, out)
            code, out = _run(cmd.get, environ, None, key=key, json=as_json, raw=True)
            assert code == 0 and shown in out, (key, out)
