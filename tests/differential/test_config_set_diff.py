"""``hermes config set`` against the frozen baseline: generated config.yaml documents and set
operations through ``hermes_cli.config.set_config_value`` in both trees (each in its own process,
on the same temp home), compared by the data the file holds afterwards, the exit status and what
the command printed.

The rewrite edits the user's text in place (comments and untouched bytes stay), so the file
texts differ by design; both are read back with one YAML 1.1 reader. Every other difference must
be one of these intended differences:

- ``text_kept``: CFG-SCALAR-COERCION. The old ``config set`` turned any number-looking text into
  a number (``0012345`` became 12345, ``1e3`` 1000.0); the new keeps the text where the schema
  says the field is text, and outside the table keeps it unless it is a canonical number or a
  YAML word.
- ``kind_typed``: a numeric field stores its schema kind: ``1e3`` in an integer field is 1000,
  not 1000.0.
- ``text_listed``: the same rule on a list field: the old refused ``1e3`` there as a number,
  the new stores the text as one item, as it does for any word.
Secret paths and UPPER_SNAKE names (routed to ``.env`` on both sides) are not generated here;
SECRET-ROUTING is a property test.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path
from typing import Any

from hypothesis import HealthCheck, Phase, given, settings
from hypothesis import strategies as st

import hermes_yaml
from hermes_core.config import schema
from hermes_core.config.yaml import render
from tests.differential.baseline import requires_baseline, run_baseline

CASES = 200
ROOT = Path(__file__).resolve().parents[2]

HARNESS = r'''
import contextlib, io, json, os, shutil, sys
from pathlib import Path
payload = json.load(sys.stdin)
home = Path(os.environ["HERMES_HOME"]); home.mkdir(parents=True, exist_ok=True)
import hermes_cli.config as c
import hermes_cli.config_strict_read as strict
out = []
for case in payload:
    for child in home.iterdir():
        shutil.rmtree(child) if child.is_dir() and not child.is_symlink() else child.unlink()
    (home / "config.yaml").write_text(case["text"], encoding="utf-8")
    for cache in (c._RAW_CONFIG_CACHE, c._LOAD_CONFIG_CACHE, c._LAST_EXPANDED_CONFIG_BY_PATH,
                  getattr(strict, "_STRICT_READ_CACHE", {})):
        cache.clear()
    buf, code = io.StringIO(), 0
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(io.StringIO()):
        try:
            c.set_config_value(case["key"], case["value"])
        except SystemExit as exc:
            code = exc.code if isinstance(exc.code, int) else 1
        except Exception as exc:
            code = type(exc).__name__
    out.append({"text": (home / "config.yaml").read_text(encoding="utf-8"), "code": code,
                "stdout": buf.getvalue().replace(str(home), "$HOME")})
print(json.dumps(out))
'''


def run_rewrite(payload: object) -> Any:
    """``HARNESS`` in this tree's interpreter, on its own temp home (as ``run_baseline`` does)."""
    with tempfile.TemporaryDirectory(prefix="hermes-rewrite-") as tmp:
        env = {**os.environ, "HERMES_HOME": os.path.join(tmp, "home"), "HERMES_RUNTIME_DIR": os.path.join(tmp, "rt")}
        env.pop("PYTHONPATH", None)
        proc = subprocess.run([sys.executable, "-c", HARNESS], input=json.dumps(payload), capture_output=True,
                              text=True, env=env, cwd=ROOT, timeout=600, check=False)
    assert proc.returncode == 0, proc.stderr[-4000:]
    return json.loads(proc.stdout.strip().splitlines()[-1])


def _settable(f: schema.Field) -> bool:
    upper = any(part.isupper() for part in f.path)
    return not schema.is_secret(f.path) and not upper and f.kind is not schema.Kind.MAP


FIELDS = [f for f in schema.fields() if _settable(f)]
TEXTS = ["0012345", "12345", "1e3", "0x1F", "+1", "1_000", "3.10", "-0", "true", "False", "yes", "off", "null",
         "~", "", " x", "[a, b]", "[]", "{}", "a: b", "#x", "x #y", "auto", "gpt-4.1", "anthropic/claude-sonnet-4",
         "2024-01-01", "1:30", ".5", "C:\\path", "${HOME}/x", "é", "0", "1", "-3", "60", "0.25"]

key = st.one_of(
    st.sampled_from(FIELDS).map(lambda f: ".".join(f.path)),
    st.sampled_from(FIELDS).map(lambda f: ".".join((*f.path[:-1], "x_" + f.path[-1]))),
    st.sampled_from(["model", "display.skin", "agent.max_turns", "custom_section.flag", "terminal.backend"]))
value = st.one_of(st.sampled_from(TEXTS), st.integers(-5, 500).map(str), st.from_regex(r"[a-z][a-z0-9_-]{0,8}", fullmatch=True))
scalar = st.one_of(st.none(), st.booleans(), st.integers(0, 100), st.sampled_from(["x", "on", "0012", "auto"]))


@st.composite
def documents(draw) -> dict[str, Any]:
    """A user file: a few known leaves set, sometimes the target's parent present or a scalar."""
    doc: dict[str, Any] = {}
    for f in draw(st.lists(st.sampled_from(FIELDS), max_size=4)):
        node = doc
        for part in f.path[:-1]:
            node = node.setdefault(part, {}) if isinstance(node.get(part, {}), dict) else {}
        node[f.path[-1]] = draw(scalar)
    return doc


def _read(text: str) -> Any:
    return hermes_yaml.safe_load(text) or {}


def _at(tree: Any, path: list[str]) -> Any:
    for part in path:
        if not isinstance(tree, dict) or part not in tree:
            return None
        tree = tree[part]
    return tree


def _kind_typed(case: dict, old: Any, new: Any) -> bool:
    path = case["key"].split(".")
    o, n = _at(old, path), _at(new, path)
    return (schema.kind(tuple(path)) is schema.Kind.INT and isinstance(o, float) and type(n) is int and o == n
            and _without(old, path) == _without(new, path))


def _text_kept(case: dict, old: Any, new: Any) -> bool:
    """The only difference is the set leaf: the old holds the coerced number, the new the text."""
    path = case["key"].split(".")
    o, n = _at(old, path), _at(new, path)
    return (isinstance(n, str) and n == case["value"] and isinstance(o, (int, float)) and not isinstance(o, bool)
            and _without(old, path) == _without(new, path))


def _pruned(tree: Any) -> Any:
    """``tree`` without the mappings left empty (a section a write created and nothing else)."""
    if not isinstance(tree, dict):
        return tree
    kept = {k: _pruned(v) for k, v in tree.items()}
    return {k: v for k, v in kept.items() if v != {}}


def _without(tree: Any, path: list[str]) -> Any:
    if not path or not isinstance(tree, dict):
        return tree
    return {k: (_without(v, path[1:]) if k == path[0] else v) for k, v in tree.items() if not (k == path[0] and len(path) == 1)}


@requires_baseline
def test_config_set_matches_the_old_command() -> None:
    drawn: list[dict] = []

    @settings(max_examples=CASES, deadline=None, database=None, derandomize=True, phases=[Phase.generate],
              suppress_health_check=list(HealthCheck))
    @given(documents(), key, value)
    def collect(doc: dict, k: str, v: str) -> None:
        drawn.append({"text": render(doc), "key": k, "value": v})

    collect()
    olds, news = run_baseline(HARNESS, drawn), run_rewrite(drawn)
    counts: Counter = Counter()
    failures = []
    for case, old, new in zip(drawn, olds, news, strict=True):
        o, n = _read(old["text"]), _read(new["text"])
        if o == n and old["code"] == new["code"] and old["stdout"] == new["stdout"]:
            continue
        kind = next((name for name, test in (("text_kept", _text_kept), ("kind_typed", _kind_typed))
                     if old["code"] == new["code"] == 0 and test(case, o, n)), None)
        if kind is None and old["code"] == 1 and new["code"] == 0 and _pruned(o) == _pruned(_without(n, case["key"].split("."))) \
                and _at(n, case["key"].split(".")) == [case["value"]] and schema.guess_scalar(case["value"]) == case["value"]:
            kind = "text_listed"
        if kind is not None:
            counts[kind] += 1
            continue
        failures.append(f"{case}\n  old {old['code']} {o!r}\n      {old['stdout']!r}\n  new {new['code']} {n!r}\n"
                        f"      {new['stdout']!r}")
    print(f"{len(drawn)} cases; intended differences seen: {dict(counts)}")
    assert not failures, f"{len(failures)} of {len(drawn)} cases differ:\n\n" + "\n\n".join(failures[:8])
