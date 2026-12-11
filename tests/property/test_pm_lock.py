"""PM-08 and PM-07 at the lock boundary.

PM-08: for every package and target exactly one holds: the target has no lock row (pm says it is
not available), or the row pins well-formed artifacts the package can unpack, its binary path is
defined there, and any URL template `pm update` would use names that target's OS and CPU.
PM-07: a malformed sha256 or URL never gets past `Lock.parse`, so nothing off-shape becomes a
store path.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from hypothesis import example, given, settings
from hypothesis import strategies as st

from pm import Target
from pm.layout import PACKAGE_DIR
from pm.artifacts.lockfile import Lock, LockError
from pm.artifacts.packages import PACKAGES, Unpack, lookup
from pm.disk.store import unpackable

LOCK = Lock.load(PACKAGE_DIR / "lock.json")
_OS_TOKENS = {"win32": ("win", "windows", "msvc"), "linux": ("linux", "android", "musl", "gnu"),
              "darwin": ("darwin", "apple", "mac")}
_ARCH_TOKENS = {"x64": ("x86_64", "amd64", "x64", "64-bit", "universal"), "arm64": ("aarch64", "arm64", "universal")}


def _matches(url: str, target: Target) -> bool:
    name = url.lower().rsplit("/", 1)[-1]
    return any(t in name for t in _OS_TOKENS[target.os]) and any(t in name for t in _ARCH_TOKENS[target.arch])


@settings(max_examples=300)
@given(st.sampled_from(sorted(PACKAGES)), st.sampled_from(list(Target)),
       st.from_regex(r"[0-9]{1,2}\.[0-9]{1,2}\.[0-9]{1,2}", fullmatch=True))
@example("gh", Target.LINUX_ARM64_BIONIC, "2.98.0")  # main: gh's bump crashed splitting this target
@example("git", Target.LINUX_ARM64_BIONIC, "2.56.1")  # main: git pinned a Windows SFX for Termux
def test_every_target_is_either_absent_or_fully_supported(name: str, target: Target, version: str) -> None:
    package, pin = PACKAGES[name], LOCK.get(name)
    assert pin is not None, f"{name} is in the package table but not the lock"
    artifacts = pin.for_target(target)
    source = package.source
    template = lookup(source.urls, target) if source is not None else None
    if artifacts is None:
        assert template is None or name in ("npm",), f"{name} templates {target} but pins nothing there"
        return
    steps = [package.step(a.url, i).unpack for i, a in enumerate(artifacts)]
    if Unpack.EXTERNAL in steps:
        assert not unpackable(package, pin, target)
        return
    assert unpackable(package, pin, target)
    assert package.binary_path(target) is not None, f"{name} has no binary path on {target}"
    if source is not None and template is not None and name not in ("npm", "pnpm"):
        for url in template:
            filled = url.format(version=version, tag=source.tag.format(version=version), repo=source.repo)
            if not filled.endswith((".txt", ".asc")):
                assert _matches(filled, target), f"{name} on {target}: {filled}"


@pytest.mark.parametrize("name", sorted(PACKAGES))
def test_lock_and_table_list_the_same_packages(name: str) -> None:
    assert name in LOCK.pins


rows = st.fixed_dictionaries({
    "url": st.one_of(st.just("https://example.com/a.tar.gz"), st.text(max_size=30),
                     st.sampled_from(["https://e.com/../x", "file:///etc/passwd x", "https://e.com/a\\b"])),
    "sha256": st.one_of(st.from_regex(r"[0-9a-f]{64}", fullmatch=True), st.text(max_size=70),
                        st.just("../" * 20 + "a" * 4)),
})


@given(st.dictionaries(st.sampled_from([t.value for t in Target] + ["any", "plan9-x64"]), rows, min_size=1))
@example({"linux-x64": {"url": "https://example.com/x.tar.gz", "sha256": "../../../../etc/passwd"}})
def test_a_malformed_row_never_parses(artifacts: dict[str, dict[str, str]]) -> None:
    document = {"schema": 1, "packages": {"tool": {"version": "1.0", "artifacts": artifacts}}}
    try:
        lock = Lock.parse(json.loads(json.dumps(document)))
    except LockError:
        return
    for row in lock["tool"].artifacts.values():
        for artifact in row:
            assert artifact.sha256 is not None and re.fullmatch(r"[0-9a-f]{64}", artifact.sha256)
            assert "/../" not in artifact.url and "\\" not in artifact.url


def test_the_shipped_lock_round_trips_byte_for_byte() -> None:
    assert LOCK.to_bytes() == Path(PACKAGE_DIR / "lock.json").read_bytes()
