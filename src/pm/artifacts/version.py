"""`Version`: one total order for every version string a pinned tool uses (PM-09).

PEP 440 strings order as PEP 440 orders them (`1.0rc1 < 1.0 < 1.0.post1`), semver prereleases
(`1.0.0-rc1`, `0.53.0-beta.2`, `1.0.0-x.7`) sort below their release, and build or local parts
(`3.14.9+20261021`) order a rebuild above its base, as PEP 440 orders local versions. A leading
tag prefix (`v1.2`, `b5130`) is not part of the version. Strings are parsed where they enter;
nothing compares version text.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Final

_PATTERN: Final = re.compile(
    r"""
    ^\s*[a-z]*?                                   # tag prefix: v1.2, b5130
    (?:(?P<epoch>\d+)!)?
    (?P<release>\d+(?:\.\d+)*)
    (?:
      -(?P<semver_ids>[0-9a-z-]+(?:\.[0-9a-z-]+)*)   # semver prerelease: 1.0.0-rc.1, 0.53.0-beta.2
    | (?P<pre>[_.]?(?P<pre_l>alpha|a|beta|b|preview|pre|c|rc)[-_.]?(?P<pre_n>\d+)?)?
      (?P<post>[-_.]?(?P<post_l>post|rev|r)[-_.]?(?P<post_n>\d+)?)?
      (?P<dev>[-_.]?dev[-_.]?(?P<dev_n>\d+)?)?
    )
    (?:\+(?P<local>[a-z0-9]+(?:[-_.][a-z0-9]+)*))?
    \s*$""",
    re.VERBOSE | re.IGNORECASE,
)
_PRE_RANK: Final = {"a": 0, "alpha": 0, "b": 1, "beta": 1, "c": 2, "rc": 2, "pre": 2, "preview": 2}

type _Part = tuple[int, int, str]
type _Pre = tuple[int, int, tuple[_Part, ...]]
# (epoch, release, prerelease, post, dev, local): compared as a tuple
type VersionKey = tuple[int, tuple[int, ...], _Pre, tuple[int], tuple[int, int], tuple[int, tuple[_Part, ...]]]


def _semver_identifier(text: str) -> _Part:
    # semver: numeric identifiers by value, and below alphanumeric ones
    return (0, int(text), "") if text.isdigit() else (1, 0, text)


def _local_segment(text: str) -> _Part:
    # PEP 440 local segments: alphanumeric ones below numeric ones
    return (1, int(text), "") if text.isdigit() else (0, 0, text.lower())


@dataclass(frozen=True, slots=True)
class Version:
    text: str = field(compare=False)
    key: VersionKey = field(repr=False)

    @classmethod
    def parse(cls, text: str) -> Version:
        match = _PATTERN.match(text)
        if match is None:
            raise ValueError(f"not a version: {text!r}")
        return cls(text, _key(match))

    @property
    def release(self) -> tuple[int, ...]:
        return self.key[1]

    @property
    def is_prerelease(self) -> bool:
        return self.key[2][0] < 9 or self.key[4][0] == 0

    def __lt__(self, other: Version) -> bool:
        return self.key < other.key

    def __le__(self, other: Version) -> bool:
        return self.key <= other.key

    def __gt__(self, other: Version) -> bool:
        return self.key > other.key

    def __ge__(self, other: Version) -> bool:
        return self.key >= other.key

    def __str__(self) -> str:
        return self.text


def _key(match: re.Match[str]) -> VersionKey:
    release = tuple(int(part) for part in match["release"].split("."))
    while len(release) > 1 and release[-1] == 0:
        release = release[:-1]
    pre: _Pre
    if match["semver_ids"]:
        # semver order among its own prereleases; all of them below the release
        pre = (5, 0, tuple(_semver_identifier(part) for part in match["semver_ids"].split(".")))
    elif match["pre_l"]:
        pre = (_PRE_RANK[match["pre_l"].lower()], int(match["pre_n"] or 0), ())
    elif not match["post"] and match["dev"]:
        pre = (-1, 0, ())  # 1.0.dev0 sorts before 1.0a0
    else:
        pre = (9, 0, ())
    post: tuple[int] = (int(match["post_n"] or 0),) if match["post"] else (-1,)
    dev: tuple[int, int] = (0, int(match["dev_n"] or 0)) if match["dev"] else (1, 0)
    local_text = match["local"]
    local: tuple[int, tuple[_Part, ...]] = (0, ())
    if local_text:
        local = (1, tuple(_local_segment(p) for p in re.split(r"[-_.]", local_text)))
    return (int(match["epoch"] or 0), release, pre, post, dev, local)


def newest(texts: list[str], *, prereleases: bool = False) -> str | None:
    """The highest version among *texts* (unparseable ones skipped), prereleases only if asked."""
    parsed = []
    for text in texts:
        try:
            version = Version.parse(text)
        except ValueError:
            continue
        if prereleases or not version.is_prerelease:
            parsed.append(version)
    return max(parsed).text if parsed else None
