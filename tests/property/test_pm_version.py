"""PM-09: every newer/older decision pm makes agrees with the ecosystem's version order.

`pm.Version` is checked against `packaging.Version` for PEP 440 strings and against the semver
2.0 precedence rules (written out here, independently of pm) for semver strings. A prerelease
never sorts above its release; `2.56.10 > 2.56.9`.
"""

from __future__ import annotations

import random

from hypothesis import example, given, settings
from hypothesis import strategies as st
from packaging.version import Version as Pep440

from pm import Version
from pm.artifacts.version import newest

numbers = st.integers(min_value=0, max_value=30)
releases = st.lists(numbers, min_size=1, max_size=4).map(lambda parts: ".".join(map(str, parts)))


@st.composite
def pep440(draw: st.DrawFn) -> str:
    text = draw(releases)
    if draw(st.booleans()):
        text += draw(st.sampled_from(["a", "b", "rc"])) + str(draw(numbers))
    if draw(st.booleans()):
        text += f".post{draw(numbers)}"
    if draw(st.booleans()):
        text += f".dev{draw(numbers)}"
    if draw(st.booleans()):
        text += "+" + ".".join(draw(st.lists(st.from_regex(r"[a-z0-9]{1,4}", fullmatch=True), min_size=1, max_size=3)))
    return text


identifiers = st.one_of(numbers.map(str), st.from_regex(r"[a-z][a-z0-9-]{0,5}", fullmatch=True))


@st.composite
def semver(draw: st.DrawFn) -> str:
    core = ".".join(str(draw(numbers)) for _ in range(3))
    if draw(st.booleans()):
        core += "-" + ".".join(draw(st.lists(identifiers, min_size=1, max_size=3)))
    return core


def semver_cmp(a: str, b: str) -> int:
    """semver.org section 11, written from the spec."""
    def split(text: str) -> tuple[list[int], list[str] | None]:
        core, _, pre = text.partition("-")
        return [int(p) for p in core.split(".")], pre.split(".") if pre else None

    (core_a, pre_a), (core_b, pre_b) = split(a), split(b)
    if core_a != core_b:
        return (core_a > core_b) - (core_a < core_b)
    if pre_a is None or pre_b is None:
        return (pre_a is None) - (pre_b is None)
    for x, y in zip(pre_a, pre_b, strict=False):
        if x == y:
            continue
        if x.isdigit() and y.isdigit():
            return (int(x) > int(y)) - (int(x) < int(y))
        if x.isdigit() != y.isdigit():
            return -1 if x.isdigit() else 1
        return (x > y) - (x < y)
    return (len(pre_a) > len(pre_b)) - (len(pre_a) < len(pre_b))


def sign(a: Version, b: Version) -> int:
    return (a > b) - (a < b)


@settings(max_examples=400)
@given(pep440(), pep440())
@example("1.0.0rc1", "1.0.0")  # main's version_key ranked the rc above its release
@example("2.56.10", "2.56.9")
@example("3.14.9+20261021", "3.14.9+20261101")
def test_pep440_order_matches_packaging(a: str, b: str) -> None:
    expected = (Pep440(a) > Pep440(b)) - (Pep440(a) < Pep440(b))
    assert sign(Version.parse(a), Version.parse(b)) == expected


@settings(max_examples=400)
@given(semver(), semver())
@example("1.0.0-rc1", "1.0.0")  # main: Resolved(locked='1.0.0-rc1', version='1.0.0').changed was False
@example("0.53.0-beta.2", "0.53.0")
@example("1.0.0-alpha.beta", "1.0.0-beta")
def test_semver_order_matches_the_spec(a: str, b: str) -> None:
    assert sign(Version.parse(a), Version.parse(b)) == semver_cmp(a, b)


@given(st.lists(semver(), min_size=1, max_size=8), st.randoms())
@example(["1.2.0", "1.2.0-rc1"], random.Random(0))  # main's best_in_minor picked the rc
def test_newest_is_order_independent_and_never_a_prerelease_of_a_present_release(
        versions: list[str], rng: random.Random) -> None:
    shuffled = versions[:]
    rng.shuffle(shuffled)
    assert newest(versions, prereleases=True) is not None
    assert Version.parse(newest(versions, prereleases=True) or "").key == Version.parse(
        newest(shuffled, prereleases=True) or "").key
    stable = newest(versions)
    assert stable is None or not Version.parse(stable).is_prerelease
