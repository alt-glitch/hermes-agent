"""Home identity (PP-01, PP-02, PP-04, PP-05, PP-06): one directory, one answer, whatever the
spelling, the enumerator, or the thread that asks."""

import asyncio
import os
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from hypothesis import HealthCheck, assume, example, given, settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, invariant, precondition, rule

from hermes.core import home as H

FS = settings(max_examples=150, deadline=None,
              suppress_health_check=[HealthCheck.too_slow, HealthCheck.filter_too_much])


# --- PP-01: a spelling never changes the root or the profile ----------------------------------

def _tree(base: Path) -> dict[str, Path]:
    """R with profiles a and w, plus every alias kind: a root link, a `profiles/` link under
    another name, an alias link inside `profiles/`, and a link inside R to a profile."""
    root = base / "R"
    for name in ("a", "w"):
        (root / "profiles" / name / "sub").mkdir(parents=True)
        (root / "profiles" / name / "config.yaml").write_text("")
    (root / "tmp").mkdir()
    (base / "L").symlink_to(root)
    (base / "P").symlink_to(root / "profiles")
    (root / "profiles" / "lnk").symlink_to(root / "profiles" / "w")
    (root / "shortcut").symlink_to(root / "profiles" / "a")
    return {"R": root, "L": base / "L", "P": base / "P"}


# Each target is reachable through several base spellings; the generator then pads them.
_BASES = {
    "root": ["R", "L"],
    "a": ["R/profiles/a", "L/profiles/a", "P/a", "R/shortcut"],
    "w": ["R/profiles/w", "L/profiles/w", "P/w", "R/profiles/lnk", "P/lnk"],
}
_EXPECTED = {"root": "default", "a": "a", "w": "w"}


@st.composite
def spellings(draw: st.DrawFn) -> tuple[str, str]:
    target = draw(st.sampled_from(sorted(_BASES)))
    parts = draw(st.sampled_from(_BASES[target])).split("/")
    for _ in range(draw(st.integers(0, 3))):
        at = draw(st.integers(1, len(parts)))
        pad = draw(st.sampled_from([".", "", "x/..", "tmp/..", "profiles/..", "sub/.."]))
        parts[at:at] = pad.split("/")
    trailing = draw(st.sampled_from(["", "/", "/.", "//"]))
    return target, "/".join(parts) + trailing


@FS
@given(spellings())
@example(("w", "P/w"))            # confirmed on the old code: root=P/w, name=default
@example(("w", "P/a/../w"))       # confirmed: root kept the '..', name=default
@example(("w", "R/profiles/lnk"))  # confirmed: one home, two live names
@example(("w", "R/tmp/../profiles/w"))
def test_every_spelling_of_a_home_names_one_root_and_profile(case: tuple[str, str]) -> None:
    target, spelled = case
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        tree = _tree(base)
        path = str(base / spelled)
        canonical = tree["R"] if target == "root" else tree["R"] / "profiles" / _EXPECTED[target]
        assume(os.path.isdir(path) and os.path.samefile(path, canonical))  # the OS opens the target
        home = H.Home.at(path)
        assert os.path.realpath(home.root) == os.path.realpath(tree["R"])
        assert home.profile.name == _EXPECTED[target]
        assert home.key == os.path.normcase(os.path.realpath(canonical))
        assert os.path.samefile(H.Home.of(home.root, home.profile).path, canonical)
        # -p from that home lands in the same root whatever the spelling.
        env = {"HERMES_HOME": path, "HOME": tmp}
        assert os.path.samefile(H.resolve(env, "default").path, tree["R"])
        assert os.path.samefile(H.resolve(env, "a").path, tree["R"] / "profiles" / "a")
        # The alias link `lnk` is listed under its own name, as the old roster listed it.
        assert H.ProfileStore(home.root).profiles() == [H.ProfileId("a"), H.ProfileId("lnk"), H.ProfileId("w")]


# --- PP-02: a home key is the directory the spelling names now --------------------------------

class HomeKeyMachine(RuleBasedStateMachine):
    """The process home follows cwd, HOME and link targets as they stand at each call."""

    def __init__(self) -> None:
        super().__init__()
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        for d in ("a/rel", "b/rel", "h1/.hermes", "h2/.hermes", "x", "y"):
            (self.base / d).mkdir(parents=True)
        (self.base / "link").symlink_to(self.base / "x")
        self.saved = (os.getcwd(), dict(os.environ))
        os.chdir(self.base / "a")
        os.environ["HOME"] = str(self.base / "h1")

    def teardown(self) -> None:
        cwd, environ = self.saved
        os.chdir(cwd)
        os.environ.clear()
        os.environ.update(environ)
        self._tmp.cleanup()

    @rule(d=st.sampled_from(["a", "b"]))
    def chdir(self, d: str) -> None:
        os.chdir(self.base / d)

    @rule(h=st.sampled_from(["h1", "h2"]))
    def set_home(self, h: str) -> None:
        os.environ["HOME"] = str(self.base / h)

    @rule(t=st.sampled_from(["x", "y"]))
    def retarget(self, t: str) -> None:
        link = self.base / "link"
        link.unlink()
        link.symlink_to(self.base / t)

    @rule(spelling=st.sampled_from(["rel", "~/.hermes", "LINK", "LINK/../x", "~"]))
    def key_matches_the_directory_now(self, spelling: str) -> None:
        os.environ["HERMES_HOME"] = spelling.replace("LINK", str(self.base / "link"))
        model = os.path.normcase(os.path.realpath(os.path.expanduser(os.environ["HERMES_HOME"])))
        assert H.process_home().key == model
        assert H.Home.at(os.path.expanduser(os.environ["HERMES_HOME"])).key == model


HomeKeyMachine.TestCase.settings = settings(max_examples=60, stateful_step_count=15, deadline=None)
test_home_key_tracks_the_directory_named_now = HomeKeyMachine.TestCase


@settings(max_examples=30, deadline=None)
@given(st.lists(st.sampled_from(["x", "y"]), min_size=1, max_size=6))
def test_a_retargeted_link_is_keyed_by_its_new_target(targets: list[str]) -> None:
    """The machine's rarest step, every time: a home reached through a link is keyed by the
    directory the link names at the call, however often it was keyed before (PP-02)."""
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        for d in ("x", "y"):
            (base / d).mkdir()
        link = base / "link"
        link.symlink_to(base / "x")
        assert H.Home.at(link).key == H.home_key(str(link)) == os.path.normcase(os.path.realpath(base / "x"))
        for target in targets:
            link.unlink()
            link.symlink_to(base / target)
            want = os.path.normcase(os.path.realpath(base / target))
            assert H.Home.at(link).key == want
            assert H.home_key(str(link)) == want


# --- PP-04: one grammar at every gate ----------------------------------------------------------

_pieces = st.sampled_from(["\n", "﻿", "..", "/", "\\", " ", "\t", "Default", "default", "WORK", "w",
                           "a" * 64, "a" * 65, "ß", "K", "-x", "_x", "x-", "0", "İ", "\x00"])
names = st.one_of(st.text(max_size=8), st.lists(_pieces, max_size=4).map("".join))


def _parse(raw: object) -> H.ProfileId | None:
    try:
        return H.ProfileId.parse(raw)
    except H.InvalidProfileName:
        return None


@settings(max_examples=300, deadline=None)
@given(names)
@example("bad\n")
@example("Ꮪ")
def test_profile_name_grammar_is_one_function(raw: str) -> None:
    profile = _parse(raw)
    text = raw.strip()
    expected_ok = text.isascii() and H.PROFILE_ID_RE.fullmatch(text.lower()) is not None
    assert (profile is not None) == expected_ok
    if profile is not None:
        assert profile.name == text.lower()
        assert H.ProfileId.parse(profile.name) == profile  # idempotent
    # A directory is a profile only under its exact canonical name.
    entry = H.ProfileId.entry(raw)
    assert (entry is not None) == (profile is not None and profile.name == raw)


@FS
@given(raw=names, bom=st.booleans(), crlf=st.booleans())
@example(raw="default", bom=True, crlf=False)  # Notepad's BOM read as a profile named '﻿default'
@example(raw="bad\n", bom=False, crlf=False)
def test_sticky_file_and_flag_make_the_same_decision(raw: str, bom: bool, crlf: bool) -> None:
    assume("\x00" not in raw)
    assume(bom or not raw.startswith("\ufeff"))  # a leading U+FEFF in a file is its BOM
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp, "root")
        (root / "profiles" / "work").mkdir(parents=True)
        (root / "profiles" / "work" / ".env").write_text("K=v\n")
        env = {"HERMES_HOME": str(root), "HOME": tmp}
        body = raw + ("\r\n" if crlf else "\n")
        (root / "active_profile").write_bytes((b"\xef\xbb\xbf" if bom else b"") + body.encode("utf-8", "surrogatepass"))

        def outcome(fn):
            try:
                return ("home", fn().path)
            except H.InvalidProfileName:
                return ("invalid", None)
            except H.ProfileMissing as missing:
                return ("missing", missing.profile)

        sticky = outcome(lambda: H.resolve(env))
        if not raw.strip():
            assert sticky == ("home", root)  # an empty sticky file is the default
            return
        flag = outcome(lambda: H.resolve(env, raw))
        assert sticky == flag


# --- PP-05: one roster predicate ---------------------------------------------------------------

_entry_names = st.sampled_from(["work", "w2", "Upper", ".hidden", "default", "bad\n", ".staging-w", "x" * 65])
_markers = st.sampled_from(["none", "empty-env", "config", "dangling"])
_tombs = st.sampled_from(list(H.Tomb))
_entries = st.dictionaries(_entry_names, st.tuples(_markers, _tombs, st.booleans()), max_size=6)


@FS
@given(_entries)
@example({"bad\n": ("config", H.Tomb.NONE, False), "Upper": ("config", H.Tomb.NONE, False),
          "ghost": ("none", H.Tomb.NONE, False)})
def test_every_listed_profile_opens_and_every_live_one_is_listed(entries: dict) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp, "root")
        profiles = root / "profiles"
        (profiles / ".deleted").mkdir(parents=True)
        elsewhere = Path(tmp, "elsewhere")
        elsewhere.mkdir()
        for name, (marker, tomb, as_link) in entries.items():
            target = elsewhere / f"t{len(os.listdir(elsewhere))}" if as_link else profiles / name
            target.mkdir()
            if as_link:
                (profiles / name).symlink_to(target)
            if marker == "empty-env":
                (target / ".env").write_text("")
            elif marker == "config":
                (target / "config.yaml").write_text("x: 1\n")
            elif marker == "dangling":
                (target / "auth.json").symlink_to(Path(tmp, "nowhere"))
            if tomb is not H.Tomb.NONE:
                (profiles / ".deleted" / name).write_bytes(
                    H.TOMBSTONE_DELETED if tomb is H.Tomb.DELETED else H.TOMBSTONE_INCOMPLETE)
        reference = sorted(
            name for name, (marker, tomb, _) in entries.items()
            if H.PROFILE_ID_RE.fullmatch(name) and name != "default" and marker != "none" and tomb is H.Tomb.NONE)
        listed = [p.name for p in H.ProfileStore(root).profiles()]
        assert listed == reference
        env = {"HERMES_HOME": str(root), "HOME": tmp}
        for name in entries:
            profile = _parse(name)
            if profile is None or profile.is_default:
                continue
            if profile.name in listed:
                assert H.resolve(env, name).profile == profile
            else:
                with pytest.raises(H.ProfileMissing):
                    H.resolve(env, name)


# --- PP-06: a bound home survives thread and executor hops -------------------------------------

@settings(max_examples=20, deadline=None)
@given(st.sampled_from(["a", "b", "c"]), st.sampled_from(["l", "m"]))
def test_bound_home_is_seen_across_thread_hops(bound_name: str, launch_name: str) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        launch = H.Home.at(Path(tmp, launch_name))
        served = H.Home.of(Path(tmp, launch_name), H.ProfileId(bound_name))
        H.set_process_home(launch)
        try:
            assert H.current() == launch
            with H.bind(served):
                seen: list[H.Home] = []
                thread = threading.Thread(target=H.carry(lambda: seen.append(H.current())))
                thread.start()
                thread.join()
                with ThreadPoolExecutor(1) as pool:
                    seen.append(pool.submit(H.carry(H.current)).result())
                seen.append(asyncio.run(asyncio.to_thread(H.current)))
                assert seen == [served] * 3
            assert H.current() == launch
        finally:
            H.set_process_home(None)


@pytest.mark.skipif(os.name == "nt", reason="POSIX applies `..` through the filesystem")
def test_a_pardir_climbs_only_a_symlink_it_follows(tmp_path):
    """main 770108ef16: `HERMES_HOME=<root>/profiles/x/../w` where `<root>/profiles` is a link to
    another disk. The `..` follows `x`, which is no link, so it drops `x` and the home is profile
    `w` under `<root>`; resolving the whole prefix would land on the other disk as a root of its
    own (profile `default`), past the retired-home guard. A `..` right after a link does climb the
    link's target, as the OS does."""
    root, disk = tmp_path / "root", tmp_path / "disk"
    (disk / "profs" / "x").mkdir(parents=True)
    (disk / "profs" / "w").mkdir()
    (disk / "deep" / "inner").mkdir(parents=True)
    root.mkdir()
    (root / "profiles").symlink_to(disk / "profs")
    home = H.env_home({"HERMES_HOME": f"{root}/profiles/x/../w"})
    assert (home.path, home.root, home.profile.name) == (root / "profiles" / "w", root, "w")
    (root / "profiles" / "hop").symlink_to(disk / "deep" / "inner")
    assert H.env_home_path({"HERMES_HOME": f"{root}/profiles/hop/../w"}) == disk / "deep" / "w"


@pytest.mark.skipif(os.name == "nt", reason="POSIX names the account home by HOME and the password database")
@given(st.one_of(st.none(), st.just(""), st.text(st.characters(exclude_categories=("Cs", "Cc")), min_size=1,
                                                  max_size=12).map(lambda t: "/" + t.replace("\0", ""))))
def test_the_account_home_comes_from_the_environment_it_is_handed(home: str | None) -> None:
    """One answer for `~` above the kernel (20 copies of `environ.get("HOME") or Path.home()` before):
    the HOME of the mapping given, never the process's own; unset or empty, the password database."""
    import pwd

    environ = {"PATH": "/bin"} if home is None else {"HOME": home}
    expected = Path(home) if home else Path(pwd.getpwuid(os.getuid()).pw_dir)
    assert H.account_home(environ) == expected
