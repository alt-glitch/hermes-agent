"""SKILL.md as data: the one reader of a skill's frontmatter.

The file opens with a line ``---``, then YAML 1.1 (duplicate keys are an error), then a line
``---``; a UTF-8 BOM and CRLF line ends are accepted. A file that does not open with ``---`` has
no frontmatter and is all body. Everything else that goes wrong is a `ManifestError`, and every
consumer treats a rejected file the same way: it is not a skill.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from hermes.core.fs import read_regular_bytes


@dataclass(frozen=True, slots=True)
class ManifestError:
    reason: str

    def __str__(self) -> str:
        return self.reason


@dataclass(frozen=True, slots=True)
class Manifest:
    """A parsed SKILL.md. ``frontmatter`` is the YAML as read and must not be mutated."""

    frontmatter: Mapping[str, Any]
    body: str
    name: str | None            # declared name; None when absent or blank (callers use the dir name)
    description: str            # "" when absent
    platforms: tuple[str, ...]  # raw ``platforms:`` values; () means every OS
    metadata: Mapping[str, Any]

    @property
    def hermes(self) -> Mapping[str, Any]:
        """``metadata.hermes``, or {} when absent or not a mapping."""
        hermes = self.metadata.get("hermes")
        return hermes if isinstance(hermes, dict) else {}

    def body_summary(self) -> str:
        """First non-heading body line: what list surfaces show for a skill without a description."""
        lines = (ln.strip() for ln in self.body.strip().split("\n"))
        return next((ln for ln in lines if ln and not ln.startswith("#")), "")


def _is_fence(line: str) -> bool:
    return line.rstrip(" \t") == "---"


def _yaml(text: str) -> Any:
    """YAML 1.1 through ruamel: libyaml first, the pure parser when libyaml refuses a document the
    pure parser accepts (the pure parser defines what parses)."""
    from ruamel.yaml import YAML
    from ruamel.yaml.error import YAMLError

    for pure in (False, True):
        yaml = YAML(typ="safe", pure=pure)
        yaml.version = (1, 1)
        try:
            return yaml.load(text)
        except YAMLError:
            if pure:
                raise
    raise AssertionError("unreachable")


def _scalar_text(frontmatter: Mapping[str, Any], key: str) -> str | ManifestError | None:
    """A field that must be text: numbers read as their text, absent or null as None."""
    value = frontmatter.get(key)
    if value is None or isinstance(value, str):
        return value
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return str(value)
    return ManifestError(f"'{key}' must be a string, not {type(value).__name__}")


def parse_manifest(data: bytes | str, *, lenient: bool = False) -> Manifest | ManifestError:
    """A SKILL.md's frontmatter and body. *lenient* (every reader: the catalog, `skill_view`) takes a
    frontmatter that is not valid YAML line by line, `key: value` split at the first colon, as `main`'s
    `parse_frontmatter` does: users' hand-written skills carry unquoted colons (`Complements x: y`) that
    `main` has always loaded. Writers (`skill_manage`, lint) keep refusing it."""
    text = data.decode("utf-8-sig", errors="replace") if isinstance(data, bytes) else data.removeprefix("﻿")
    lines = text.replace("\r\n", "\n").split("\n")
    if not _is_fence(lines[0]):
        return Manifest({}, text, None, "", (), {})
    end = next((i for i in range(1, len(lines)) if _is_fence(lines[i])), None)
    if end is None:
        return ManifestError("frontmatter is not closed: no '---' line after the opening one")
    try:
        frontmatter = _yaml("\n".join(lines[1:end]))
    except Exception as e:  # ruamel raises parser, scanner and constructor errors of several types
        if not lenient:
            return ManifestError(f"invalid YAML frontmatter: {e}")
        frontmatter = {key.strip(): value.strip() for key, _, value in
                       (line.partition(":") for line in lines[1:end] if ":" in line)}
    if frontmatter is None:
        frontmatter = {}
    if not isinstance(frontmatter, dict):
        return ManifestError("frontmatter must be a YAML mapping")
    name, description = _scalar_text(frontmatter, "name"), _scalar_text(frontmatter, "description")
    if isinstance(name, ManifestError):
        return name
    if isinstance(description, ManifestError):
        return description
    platforms = frontmatter.get("platforms") or ()
    metadata = frontmatter.get("metadata")
    return Manifest(
        frontmatter=frontmatter, body="\n".join(lines[end + 1:]),
        name=name if name and name.strip() else None, description=description or "",
        platforms=tuple(map(str, platforms)) if isinstance(platforms, (list, tuple)) else (str(platforms),),
        metadata=metadata if isinstance(metadata, dict) else {})


def read_manifest(path: Path, *, lenient: bool = False) -> Manifest | ManifestError:
    try:
        return parse_manifest(read_regular_bytes(path), lenient=lenient)
    except OSError as e:
        return ManifestError(f"cannot read {path}: {e.strerror or e}")


def skill_name_of(skill_md: Path, fallback: str) -> str:
    """The declared name of a SKILL.md, else *fallback* (unreadable, rejected or nameless)."""
    manifest = read_manifest(skill_md, lenient=True)
    return manifest.name if isinstance(manifest, Manifest) and manifest.name else fallback


def strings(value: Any) -> tuple[str, ...]:
    """A scalar-or-list frontmatter field as its non-blank strings."""
    items = value if isinstance(value, list) else [value] if value else []
    return tuple(s for s in (str(v).strip() for v in items) if s)


def parse_tags(value: Any) -> list[str]:
    """Tags from frontmatter: a parsed list, "[a, b]", or "a, b"."""
    if not value:
        return []
    if isinstance(value, list):
        return [str(t).strip() for t in value if t]
    text = str(value).strip()
    if text.startswith("[") and text.endswith("]"):
        text = text[1:-1]
    return [t.strip().strip("\"'") for t in text.split(",") if t.strip()]
