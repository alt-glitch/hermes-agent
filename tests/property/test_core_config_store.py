"""The config store on a real temp home: CFG-LOST-UPDATE, CFG-BLANK-READ-CLOBBER, SECRET-ROUTING,
and a no-op update that writes nothing.
"""

import os
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest
from hypothesis import HealthCheck, example, given, settings
from hypothesis import strategies as st

from hermes.core.config.env import UNWRITABLE
from hermes.core.config.store import ConfigStore, Unreadable
from hermes.core.config.yaml import parse, render

WRITER = """
import sys
from pathlib import Path
from hermes.core.config.store import ConfigStore
root, me, count = Path(sys.argv[1]), sys.argv[2], int(sys.argv[3])
store = ConfigStore(root)
for i in range(count):
    store.set(("writers", me, f"k{i}"), i)
    store.set_secret(f"HX_{me}_{i}", f"v{i}")
"""


@given(st.integers(2, 6), st.integers(3, 12))
@settings(max_examples=3, deadline=None)
def test_concurrent_writers_lose_nothing(writers, count):
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "config.yaml").write_text("# mine\nkeep: 1\n", encoding="utf-8")
        procs = [subprocess.Popen([sys.executable, "-c", WRITER, tmp, f"w{n}", str(count)])
                 for n in range(writers)]
        assert all(p.wait(timeout=300) == 0 for p in procs)
        store = ConfigStore(root)
        data = store.document().data
        assert data["keep"] == 1
        assert data["writers"] == {f"w{n}": {f"k{i}": i for i in range(count)} for n in range(writers)}
        env = store.env()
        assert all(env.get(f"HX_w{n}_{i}") == f"v{i}" for n in range(writers) for i in range(count))
        assert (root / "config.yaml").read_text(encoding="utf-8").startswith("# mine\n")


faults = st.sampled_from(["invalid-utf8", "malformed-yaml", "not-a-mapping", "unreadable"])


@given(st.dictionaries(st.sampled_from(["model", "agent", "x"]), st.integers(), min_size=1), faults)
@settings(max_examples=40, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
def test_a_file_that_does_not_read_is_never_replaced(tmp_path, data, fault):
    root = Path(tempfile.mkdtemp(dir=tmp_path))
    path = root / "config.yaml"
    raw = render(data).encode()
    if fault == "invalid-utf8":
        raw += b"x: \xff\xfe\n"
    elif fault == "malformed-yaml":
        raw += b"broken: [unclosed\n"
    elif fault == "not-a-mapping":
        raw = b"- a\n- b\n"
    path.write_bytes(raw)
    if fault == "unreadable":
        if os.geteuid() == 0:
            return
        path.chmod(0)
    store = ConfigStore(root)
    try:
        for attempt in (lambda: store.set(("model", "default"), "x"),
                        lambda: store.update(lambda doc: None),
                        lambda: store.load(lookup=os.environ.get)):
            with pytest.raises(Unreadable):
                attempt()
    finally:
        path.chmod(0o600)
    assert path.read_bytes() == raw


secret_paths = st.one_of(
    st.just(("model", "api_key")),
    st.builds(lambda n: ("providers", n, "api_key"), st.from_regex(r"[a-z][a-z0-9.-]{0,8}", fullmatch=True)),
    st.builds(lambda n: ("platforms", n, "token"), st.sampled_from(["telegram", "discord", "slack"])),
    st.builds(lambda n: ("platforms", "matrix", "extra", n), st.sampled_from(["password", "access_token"])),
    st.just(("auxiliary", "vision", "api_key")),
)
secret_values = st.text(min_size=1, max_size=24).filter(
    lambda v: v.strip() and not UNWRITABLE.search(v) and not v.strip().startswith("${"))


@given(secret_paths, secret_values)
@example(("model", "api_key"), "sk-0012345")
@example(("platforms", "matrix", "extra", "password"), "0012345")
@example(("model", "api_key"), "pa$$${HOME}word")
@settings(max_examples=150, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
def test_a_literal_secret_lands_in_env_not_yaml(tmp_path, path, value):
    root = Path(tempfile.mkdtemp(dir=tmp_path))
    store = ConfigStore(root)
    store.set(path, value)
    stored = store.document().get(path)
    assert isinstance(stored, str) and stored.startswith("${") and stored.endswith("}")
    name = stored[2:-1]
    assert store.env().get(name) == value
    env = store.env().resolve({})
    assert store.load(lookup=env.get).get(path) == value
    assert all(value != leaf for leaf in leaves(parse((root / "config.yaml").read_text(encoding="utf-8"))))


def leaves(tree):
    if isinstance(tree, dict):
        for v in tree.values():
            yield from leaves(v)
    elif isinstance(tree, list):
        for v in tree:
            yield from leaves(v)
    else:
        yield tree


@given(st.dictionaries(st.sampled_from(["model", "agent", "x", "display"]),
                       st.one_of(st.integers(), st.text(max_size=5)), max_size=4))
@settings(max_examples=30, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
def test_an_update_that_changes_nothing_writes_nothing(tmp_path, data):
    root = Path(tempfile.mkdtemp(dir=tmp_path))
    path = root / "config.yaml"
    path.write_text("# hand written\n" + render(data), encoding="utf-8")
    before = path.stat()
    store = ConfigStore(root)
    store.update(lambda doc: [doc.set((k,), v) for k, v in data.items()])
    after = path.stat()
    assert (after.st_ino, after.st_mtime_ns) == (before.st_ino, before.st_mtime_ns)


@given(st.dictionaries(st.sampled_from(["model", "agent", "x"]), st.integers(), max_size=3))
@settings(max_examples=30, deadline=None)
def test_only_active_settings_keep_the_exact_unexpanded_file(data):
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        path = root / "config.yaml"
        original = (render(data) if data else "") + 'custom: "${VALUE}"\n'
        path.write_text(original, encoding="utf-8")
        store = ConfigStore(root)
        env = {"VALUE": "expanded"}
        store.user()
        assert store.load(lookup=env.get).get("custom") == "expanded"
        assert list(root.iterdir()) == [path]

        # An active load after a cached inspection still needs its recovery copy.
        store.load(lookup=env.get, keep_good=True)
        store.user(keep_good=True)
        copies = list(root.glob("backups/config/config.yaml.good.*"))
        assert [p.read_bytes() for p in copies] == [original.encode()]

        path.write_text("model: [unclosed\n", encoding="utf-8")
        with pytest.raises(Unreadable):
            store.load(lookup=env.get, keep_good=True)
        assert list(root.glob("backups/config/config.yaml.good.*")) == copies
        assert copies[0].read_bytes() == original.encode()


SAVES = [
    # (file when A read it, A's edited tree, what B saved since, the file after A's save)
    ({"model": {"default": "a"}, "agent": {"max_turns": 9}}, {"model": {"default": "b"}, "agent": {"max_turns": 9}},
     ("agent", "max_turns", 20), {"model": {"default": "b"}, "agent": {"max_turns": 20}}),
    ({"display": {"skin": "x"}}, {"display": {"skin": "x"}, "tts": {"provider": "edge"}},
     ("display", "compact", True), {"display": {"skin": "x", "compact": True}, "tts": {"provider": "edge"}}),
    # The audit's counterexample, on disk: A dropped `model.0`; B's later key elsewhere stays.
    ({"model": {"model": None, "0": {"model": None}}}, {"model": {"model": None}},
     ("agent", "x", 1), {"model": {"model": None}, "agent": {"x": 1}}),
]


@pytest.mark.parametrize(("read", "edited", "theirs", "after"), SAVES)
def test_a_whole_tree_save_keeps_what_another_writer_saved_since(tmp_path, read, edited, theirs, after):
    """`config migrate` and other whole-tree writers read, work outside the lock, then save: the
    save lands only A's changes on the file as it is now (CFG-LOST-UPDATE)."""
    (tmp_path / "config.yaml").write_text(render(read), encoding="utf-8")
    store = ConfigStore(tmp_path)
    mine = store.document().data
    assert mine == read
    *path, value = theirs
    ConfigStore(tmp_path).set(tuple(path), value)  # B, another process in real life
    store.save(mine, edited)
    assert parse((tmp_path / "config.yaml").read_text(encoding="utf-8")) == after


@given(st.sampled_from(["null", "~", "quick", "full", "off", "on", "yes", "no", "True", " false "]))
@example("on")
def test_only_true_and_false_become_booleans_on_a_legacy_boolean_mode(token: str) -> None:
    """main dc1881825d: `updates.pre_update_backup` is a mode string whose documented values still include the
    YAML booleans; `config set` writes literal `true`/`false` as booleans and every other word, `on`, `yes`,
    `off` and `null` included, as the string it is."""
    from hermes.core.config.schema import parse_value

    word = token.strip().lower()
    expected = {"true": True, "false": False}.get(word, token)
    assert parse_value(("updates", "pre_update_backup"), token) == expected


WRITE_MODES = """
import os, sys
from pathlib import Path
from hermes.core.config.store import ConfigStore
os.umask(0o022)
root = Path(sys.argv[1])
ConfigStore(root / "fresh").set(("model", "default"), "x")
(root / "kept").mkdir()
(root / "kept" / "config.yaml").write_text("a: 1\\n")
os.chmod(root / "kept" / "config.yaml", 0o640)
ConfigStore(root / "kept").set(("model", "default"), "x")
"""


@pytest.mark.skipif(os.name == "nt", reason="POSIX modes")
def test_a_config_the_store_creates_is_owner_only_and_an_existing_one_keeps_its_mode(tmp_path):
    """main 757006b903: the first write of config.yaml (which may hold a literal key before routing moves it) is
    created 0600 whatever the umask; a file that exists keeps its mode (a shared-group home stays shared)."""
    subprocess.run([sys.executable, "-c", WRITE_MODES, str(tmp_path)], check=True, timeout=60)
    modes = {name: (tmp_path / name / "config.yaml").stat().st_mode & 0o777 for name in ("fresh", "kept")}
    assert modes == {"fresh": 0o600, "kept": 0o640}


@pytest.mark.parametrize("broken", ["broken: &a [*a]", "broken: &a {nested: *a}"])
def test_a_recursive_alias_never_replaces_the_recovery_copy(tmp_path: Path, broken: str) -> None:
    store = ConfigStore(tmp_path)
    original = b"rules: &rules [one, two]\ncopy: *rules\n"
    store.config_path.write_bytes(original)
    assert store.load(lookup={}.get, keep_good=True).get("copy") == ["one", "two"]
    store.config_path.write_text(broken)
    with pytest.raises(Unreadable):
        store.load(lookup={}.get, keep_good=True)
    with pytest.raises(Unreadable):
        store.set(("other",), True)
    assert store.config_path.read_text() == broken
    assert [p.read_bytes() for p in tmp_path.glob("backups/config/config.yaml.good.*")] == [original]


def test_expansion_and_cache_use_one_snapshot_per_source(tmp_path: Path) -> None:
    store = ConfigStore(tmp_path)
    store.config_path.write_text('first: "${COLOR}"\nsecond: "${env:COLOR}"\n')
    managed = {"third": "${COLOR}"}
    user_colors = iter(("red", "blue", "green"))
    managed_colors = iter(("white", "black"))
    loaded = store.load(lookup=lambda _: next(user_colors), managed=managed,
                        managed_lookup=lambda _: next(managed_colors))
    assert (loaded.get("first"), loaded.get("second"), loaded.get("third")) == ("red", "red", "white")
    again = store.load(lookup={"COLOR": "red"}.get, managed=managed, managed_lookup={"COLOR": "white"}.get)
    assert again.get("second") == "red" and again.get("third") == "white"
