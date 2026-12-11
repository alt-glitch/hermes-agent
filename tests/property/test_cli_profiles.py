"""PP-03, PP-05: `hermes profile create`, `rename` and `delete` never touch another profile's files.

A root holds named profiles with files of their own, plus entries that are not profiles (a
capitalised folder, a hidden one, a folder with no identity file, a finished delete's record).
Hypothesis drives sequences of the three verbs through the real command entry (argv, a real
filesystem, in process). After each step every directory the step did not name is byte-for-byte
what it was, the entries that are not profiles stay unlisted and untouched (PP-05), and a name
deleted or renamed away has no directory (PP-03).

Reproduced counterexample class: the target home and the process home confused, so a verb on
`work` writes into the profile the command was launched from (`@example` below launches from
`b` and creates `a`).
"""

from __future__ import annotations

import contextlib
import io
import os
import shutil
import tempfile
from pathlib import Path

from hypothesis import HealthCheck, example, given, settings
from hypothesis import strategies as st

from hermes.cli.argv import scan
from hermes.cli.entry import run
from hermes.core.home import ProfileId, ProfileStore

NAMES = ["a", "b", "c", "d"]
OTHERS = ["Upper", ".hidden", "ghost"]  # a capitalised dir, a hidden dir, a dir with no identity file

steps = st.lists(st.tuples(st.sampled_from(["create", "rename", "delete"]), st.sampled_from(NAMES),
                           st.sampled_from(NAMES)), min_size=1, max_size=6)


def tree(folder: Path) -> dict[str, bytes | str]:
    found: dict[str, bytes | str] = {}
    for path in sorted(folder.rglob("*")) if folder.exists() else ():
        key = str(path.relative_to(folder))
        found[key] = path.read_bytes() if path.is_file() and not path.is_symlink() else "dir"
    return found


def prepare(root: Path, live: list[str]) -> None:
    root.mkdir()
    (root / "config.yaml").write_text("model: m\n")
    for name in live:
        home = root / "profiles" / name
        (home / "memories").mkdir(parents=True)
        (home / "config.yaml").write_text(f"model: {name}\n")
        (home / "memories" / "MEMORY.md").write_text(f"{name} remembers\n")
    (root / "profiles" / "Upper").mkdir(parents=True)
    (root / "profiles" / "Upper" / "config.yaml").write_text("model: upper\n")
    (root / "profiles" / ".hidden").mkdir()
    (root / "profiles" / ".hidden" / "SOUL.md").write_text("hidden\n")
    (root / "profiles" / "ghost" / "skills").mkdir(parents=True)
    (root / "profiles" / ".deleted").mkdir(exist_ok=True)
    (root / "profiles" / ".deleted" / "old").write_bytes(b"deleted\n")


def hermes(argv: list[str], environ: dict[str, str]) -> int:
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        return run(scan(argv), environ)


@settings(max_examples=40, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(live=st.lists(st.sampled_from(NAMES), unique=True, max_size=3), launch=st.sampled_from([None, *NAMES]),
       plan=steps)
@example(live=["b"], launch="b", plan=[("create", "a", "a")])
def test_verbs_touch_only_the_profiles_they_name(live: list[str], launch: str | None,
                                                 plan: list[tuple[str, str, str]]) -> None:
    case = Path(tempfile.mkdtemp(prefix="pp03-", dir=os.environ.get("PP03_TMP")))
    try:
        root, account = case / "h", case / "u"
        account.mkdir()
        prepare(root, live)
        environ = {"HOME": str(account), "HERMES_HOME": str(root), "PATH": "/usr/bin:/bin"}
        store = ProfileStore(root)
        for verb, name, other in plan:
            alive = {p.name for p in store.profiles()}
            pinned = ["-p", launch] if launch in alive else []
            touched = {name, other} if verb == "rename" else {name}
            argv = {"create": ["profile", "create", name, "--no-skills", "--no-alias"],
                    "rename": ["profile", "rename", name, other],
                    "delete": ["profile", "delete", name, "-y"]}[verb]
            before = {entry: tree(root / "profiles" / entry) for entry in [*NAMES, *OTHERS] if entry not in touched}
            root_files = {k: v for k, v in tree(root).items() if not k.startswith("profiles")}
            code = hermes([*pinned, *argv], environ)
            assert code in (0, 1), (verb, name, other, code)
            for entry, files in before.items():
                assert tree(root / "profiles" / entry) == files, f"{verb} {name} {other} touched {entry}"
            assert {k: v for k, v in tree(root).items() if not k.startswith("profiles") and k != "active_profile"} \
                == {k: v for k, v in root_files.items() if k != "active_profile"}
            assert {p.name for p in store.profiles()} <= set(NAMES)  # PP-05: no other entry is ever listed
            if code == 0 and (verb == "delete" or (verb == "rename" and name != other)):
                assert not (root / "profiles" / name).exists(), f"{verb} left {name}"
                assert store.state(ProfileId(name)).name in ("RETIRED", "ABSENT")
    finally:
        shutil.rmtree(case, ignore_errors=True)
