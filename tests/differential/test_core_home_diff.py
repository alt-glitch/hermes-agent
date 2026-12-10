"""Differential: `hermes_core` against the old home, profile-name and sticky-file functions run in
the frozen baseline (`HERMES_BASELINE` is the command prefix of its interpreter, for example
`/home/dev/workspaces/_refs/b.sh <baseline venv>/bin/python`; skipped when unset).

Every disagreement must be one of the intended differences `_intended` names (the kernel plan,
"Intended differences", lists them); anything else fails with the input that shows it.
"""

from __future__ import annotations

import json
import os
import shlex
import subprocess
import tempfile
from pathlib import Path

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

pytestmark = pytest.mark.skipif(not os.environ.get("HERMES_BASELINE"), reason="HERMES_BASELINE is not set")

_OLD = r'''
import json, os, sys
cases = json.load(sys.stdin)
os.environ["HOME"] = cases["home"]
import hermes_constants as hc
from hermes_cli import profiles
out = {"homes": [], "names": [], "sticky": []}
for spelled in cases["homes"]:
    os.environ["HERMES_HOME"] = spelled
    hc._default_hermes_root_memo = None
    hc._HOME_KEY_CACHE.clear()
    home = hc.get_hermes_home()
    out["homes"].append([str(home), str(hc.get_default_hermes_root()), hc.profile_name_for_home(home),
                         hc.hermes_home_key()])
for raw in cases["names"]:
    try:
        canon = profiles.normalize_profile_name(raw)
        profiles.validate_profile_name(canon)
        out["names"].append(canon)
    except ValueError:
        out["names"].append(None)
for raw in cases["sticky"]:
    path = os.path.join(cases["root"], "active_profile")
    with open(path, "wb") as handle:
        handle.write(raw.encode("latin-1"))
    out["sticky"].append(profiles.get_active_profile(root=__import__("pathlib").Path(cases["root"])))
print(json.dumps(out))
'''


def _run_old(payload: dict) -> dict:
    prefix = shlex.split(os.environ["HERMES_BASELINE"])
    with tempfile.TemporaryDirectory(prefix="hermes-baseline-") as tmp:
        env = dict(os.environ, BENCH_HOME=os.path.join(tmp, "home"), HERMES_RUNTIME_DIR=os.path.join(tmp, "rt"),
                   PYTHONDONTWRITEBYTECODE="1")
        env.pop("PYTHONPATH", None)
        proc = subprocess.run([*prefix, "-c", _OLD], input=json.dumps(payload), capture_output=True, text=True,
                              env=env, timeout=600, check=False)
    assert proc.returncode == 0, proc.stderr[-4000:]
    return json.loads(proc.stdout.strip().splitlines()[-1])


@pytest.fixture(scope="module")
def tree():
    """`<base>/.hermes` with profiles a and w, a non-canonical `Work`, an alias link `lnk -> w`, a
    plain subdir `foo`; `L -> .hermes` and `P -> .hermes/profiles` beside it."""
    base = Path(tempfile.mkdtemp(prefix="core-diff-", dir=os.environ.get("TMPDIR")))
    root = base / ".hermes"
    for name in ("a", "w", "Work"):
        (root / "profiles" / name).mkdir(parents=True)
        (root / "profiles" / name / "config.yaml").write_text("")
    (root / "foo").mkdir()
    (root / "profiles" / "lnk").symlink_to(root / "profiles" / "w")
    (base / "L").symlink_to(root)
    (base / "P").symlink_to(root / "profiles")
    return base


_BASES = ["{b}/.hermes", "{b}/L", "{b}/.hermes/profiles", "{b}/P", "~/.hermes", "$HOME/.hermes"]
_TAILS = ["", "/profiles/a", "/profiles/w", "/a", "/w", "/profiles/lnk", "/lnk", "/profiles/Work", "/Work",
          "/foo", "/profiles/a/../w", "/a/../w", "/profiles/x/../a"]
_PADS = ["", "/", "//", "/."]

spellings = st.tuples(st.sampled_from(_BASES), st.sampled_from(_TAILS), st.sampled_from(_PADS)).map(
    lambda t: t[0] + t[1] + t[2])
names = st.one_of(st.text(max_size=12), st.sampled_from(["Default", " Work ", "hermes", "test", "KK", "a\n",
                                                         "ß", "0", "-x", "a" * 64, "a" * 65, "İ"]))
# Raw bytes of the sticky file (sent to the baseline as latin-1 text, one char per byte).
sticky = st.one_of(st.sampled_from([b"w\n", b"W\r\n", b"\xef\xbb\xbfw\n", b"  a  ", b"", b"default\n", b"nope\n",
                                    b"\xff\xfew\x00\n\x00"]),
                   st.binary(max_size=8))


def _new_home(spelled: str) -> list:
    import hermes_constants as hc

    os.environ["HERMES_HOME"] = spelled
    home = hc.get_hermes_home()
    return [str(home), str(hc.get_default_hermes_root()), hc.profile_name_for_home(home), hc.hermes_home_key()]


def _intended(spelled: str, base: str, old: list, new: list) -> str | None:
    """The intended difference that explains *old* != *new* for a HERMES_HOME spelling, or None."""
    from hermes_core import paths

    expanded = os.path.expandvars(os.path.expanduser(spelled))
    reasons = []
    if new[0] != old[0] and new[0] == paths.apply_pardir(old[0]):
        reasons.append("the home path comes back with `.`, `..` and `//` applied")
    old_shape, new_shape = old[1:3], new[1:3]
    if old_shape != new_shape:
        real = os.path.realpath(expanded)
        native = os.path.realpath(os.path.join(base, ".hermes"))
        if os.path.realpath(old[1]) == os.path.realpath(new[1]) and old[2] == new[2]:
            reasons.append("the root keeps the spelling HERMES_HOME gives it, native root or custom (one rule)")
        elif f"{base}/P" in expanded or os.path.normpath(expanded).endswith("lnk"):
            reasons.append("a profile reached through a link is named by the directory it opens (PP-01)")
        elif os.path.basename(real) == "Work":
            reasons.append("a leaf that is not a canonical id is its own root (decision 3)")
        elif "/../" in expanded or expanded.endswith("/.."):
            reasons.append("`..` applied before classifying (PP-01)")
        elif os.path.realpath(old[1]) == native != os.path.realpath(new[1]) and real.startswith(native + os.sep):
            reasons.append("a dir under the default root that is not profiles/<id> is its own root (decision 4)")
        else:
            return None
    if new[3] != old[3]:
        return None  # the key is the real path in both: never an intended difference
    return "; ".join(reasons) or None


@settings(max_examples=100, deadline=None, suppress_health_check=[HealthCheck.too_slow, HealthCheck.function_scoped_fixture])
@given(st.lists(spellings, min_size=5, max_size=25), st.lists(names, max_size=25), st.lists(sticky, max_size=10))
def test_home_names_and_sticky_match_the_baseline_or_differ_as_intended(tree, homes, raw_names, raw_sticky):
    from hermes_core.home import RESERVED_NAMES, InvalidProfileName, ProfileId, ProfileStore

    base = str(tree)
    homes = [h.format(b=base) for h in homes]
    root = str(tree / ".hermes")
    saved = {k: os.environ.get(k) for k in ("HOME", "HERMES_HOME")}
    os.environ["HOME"] = base
    try:
        old = _run_old({"home": base, "root": root, "homes": homes, "names": raw_names,
                        "sticky": [raw.decode("latin-1") for raw in raw_sticky]})
        unexplained = []
        for spelled, old_answer in zip(homes, old["homes"], strict=True):
            new_answer = _new_home(spelled)
            if new_answer != old_answer and _intended(spelled, base, old_answer, new_answer) is None:
                unexplained.append(("home", spelled, old_answer, new_answer))
        for raw, old_name in zip(raw_names, old["names"], strict=True):
            try:
                parsed = ProfileId.parse(raw)
                new_name = None if parsed.name in RESERVED_NAMES - {"default"} else parsed.name
            except InvalidProfileName:
                new_name = None
            if new_name != old_name and not (old_name is not None and not raw.strip().isascii()):
                unexplained.append(("name", raw, old_name, new_name))  # non-ASCII folding is intended (decision 1)
        store = ProfileStore(Path(root))
        for raw, old_sticky in zip(raw_sticky, old["sticky"], strict=True):
            (Path(root) / "active_profile").write_bytes(raw)
            new_sticky = store.read_sticky() or "default"
            if new_sticky != old_sticky and not raw.startswith((b"\xff\xfe", b"\xfe\xff")):
                unexplained.append(("sticky", raw, old_sticky, new_sticky))  # UTF-16 BOM read as text: intended
    finally:
        for key, value in saved.items():
            os.environ.pop(key, None) if value is None else os.environ.__setitem__(key, value)
        (Path(root) / "active_profile").unlink(missing_ok=True)
    assert not unexplained, unexplained
