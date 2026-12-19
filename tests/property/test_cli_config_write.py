"""`hermes config set` / `unset` properties.

CONFIG-ROUNDTRIP: for every scalar field of the schema and any value of its kind, `config set KEY
TEXT` then `config get KEY --raw` prints TEXT back (a credential included: it lands in `.env` and
config.yaml holds its reference).

CONFIG-PRESERVE (bug class "a save drops what it did not mean to touch", config-auth-providers
CA-03): a set or unset changes only the key it names; every comment line and every key the schema
does not know survives byte for byte.
"""

import argparse
import contextlib
import io
import math
import string
import tempfile
from pathlib import Path

from hypothesis import HealthCheck, assume, example, given, settings
from hypothesis import strategies as st

from hermes.cli.commands import config as read_cmd
from hermes.cli.commands.config import write as write_cmd
from hermes.cli.context import Context
from hermes.core import home as homes
from hermes.core.config import schema

SCALARS = sorted(
    (
        f
        for f in schema.fields()
        if f.seed
        and f.kind in (schema.Kind.TEXT, schema.Kind.STR, schema.Kind.INT, schema.Kind.FLOAT, schema.Kind.BOOL)
        and all(p.isidentifier() for p in f.path)
        and f.path[0] != "model"
        and f.path != ("display", "language")
    ),
    key=lambda f: f.path,
)  # language: not in this build yet
WORDS = st.text(string.ascii_letters + string.digits + "-_/:@", min_size=1, max_size=24)


def run(handler, home: Path, **args) -> tuple[int, str]:
    environ = {"HOME": str(home.parent), "HERMES_HOME": str(home)}
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
        code = handler(Context(None, homes.resolve(environ), environ, argparse.Namespace(**args)))
    return code, out.getvalue()


@st.composite
def field_and_text(draw: st.DrawFn) -> tuple[schema.Field, str]:
    field = draw(st.sampled_from(SCALARS))
    if field.kind is schema.Kind.BOOL:
        return field, draw(st.sampled_from(["true", "false"]))
    if field.kind is schema.Kind.INT:
        return field, str(draw(st.integers(-(10**6), 10**9)))
    if field.kind is schema.Kind.FLOAT:
        value = draw(st.floats(-1e6, 1e6, allow_nan=False).filter(lambda f: math.isfinite(f) and f != int(f)))
        return field, repr(value)
    text = draw(WORDS)
    assume(text.lower() not in ("true", "false", "yes", "no", "on", "off", "null", "none", "~"))
    return field, text


@settings(max_examples=150, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(field_and_text())
@example((schema.field(("terminal", "timeout")), "180"))
def test_set_then_get_round_trips(case: tuple[schema.Field, str]) -> None:
    """CONFIG-ROUNDTRIP."""
    field, text = case
    key = ".".join(field.path)
    with tempfile.TemporaryDirectory() as tmp:
        home = Path(tmp) / "home"
        home.mkdir()
        code, out = run(write_cmd.set_value, home, key=key, value=text, force=False)
        assert code == 0, out
        code, out = run(read_cmd.get, home, key=key, json=False, raw=True)
        assert (code, out) == (0, text + "\n")


COMMENTED = """# Hermes settings, by hand
model:
  default: gpt-4o   # the usual one
my_plugin:          # not a Hermes key
  colour: teal
  list: [1, 2]      # stays inline

# display tweaks
display:
  skin: ares
"""


@settings(max_examples=80, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(field_and_text(), st.booleans())
@example((schema.field(("display", "skin")), "mono"), True)
def test_a_write_keeps_comments_and_unknown_keys(case: tuple[schema.Field, str], unset: bool) -> None:
    """CONFIG-PRESERVE."""
    field, text = case
    key = ".".join(field.path)
    with tempfile.TemporaryDirectory() as tmp:
        home = Path(tmp) / "home"
        home.mkdir()
        (home / "config.yaml").write_text(COMMENTED)
        run(write_cmd.set_value, home, key=key, value=text, force=False)
        if unset:
            run(write_cmd.unset_value, home, key=key)
        after = (home / "config.yaml").read_text()
    for line in COMMENTED.splitlines():
        if ("#" in line and not line.lstrip().startswith(("default:", "skin:"))) or line.startswith("my_plugin"):
            assert line in after, (key, line, after)
    assert "  colour: teal\n  list: [1, 2]      # stays inline\n" in after


def test_every_key_the_table_declares_is_one_config_set_knows() -> None:
    """A key the table declares, seeded or read without a seeded default (`UNSEEDED`: `model_aliases`,
    `terminal.background_on_timeout`), is set without "not a recognized config key — Hermes may not read it"."""
    from hermes.cli.commands.config.keys import validate

    dotted = [".".join(f.path) for f in schema.fields() if not any("." in part for part in f.path)]
    unknown = [key for key in dotted if not validate(key)[0]]
    assert unknown == []
