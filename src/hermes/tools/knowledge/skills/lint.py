"""Advisory authoring findings on a SKILL.md: the conventions a reviewer would point out. They never
block a write (the hard checks live in `edits`); skill_manage attaches them to its result."""
from __future__ import annotations

import re
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from hermes.tools.knowledge.skills.manifest import Manifest, parse_manifest

# Shell utilities that have a native tool: naming them in prose steers the model to a raw shell call.
_NATIVE = {"grep": "search_files", "rg": "search_files", "cat": "read_file", "head": "read_file", "tail": "read_file",
           "sed": "patch", "awk": "patch", "find": "search_files (target='files')",
           "ls": "search_files (target='files')"}
_MARKETING = ("powerful", "comprehensive", "seamless", "advanced", "cutting-edge", "state-of-the-art",
              "revolutionary", "robust")
_POSIX_ONLY = ("fcntl", "termios", "os.setsid", "signal.SIGKILL", "osascript", "/proc/", "apt-get", "systemctl")
_SCAFFOLDING = ("README.md", "CHANGELOG.md", "install.sh", ".env", ".env.example", ".gitignore")
_INCIDENT_MIN, _INCIDENT_PER_KCHAR = 4, 0.5
_MAX_REFERENCES = 60
_BODY_BUDGET = 24_000
_PLATFORMS = {"linux", "macos", "windows", "darwin"}


@dataclass(frozen=True, slots=True)
class Finding:
    severity: str                      # "error" | "warning"
    rule: str
    message: str

    def row(self) -> dict[str, str]:
        return {"severity": self.severity, "rule": self.rule, "message": self.message}


def _warn(rule: str, message: str) -> Finding:
    return Finding("warning", rule, message)


def _frontmatter(fm: Mapping[str, Any], skill_dir: Path | None, limit: int) -> Iterator[Finding]:
    name = str(fm.get("name", "")).strip()
    if name and not re.fullmatch(r"[a-z0-9][a-z0-9_-]*", name):
        yield Finding("error", "name-format", f"name '{name}' must be lowercase letters, digits, hyphens, and "
                      "underscores only.")
    if skill_dir is not None and name and name != skill_dir.name:
        yield Finding("error", "name-dir-mismatch", f"frontmatter name '{name}' does not match directory "
                      f"'{skill_dir.name}'; they must be identical.")
    desc = str(fm.get("description", "")).strip().strip("'\"")
    if len(desc) > limit:
        yield _warn("description-length", f"description is {len(desc)} chars; the skill index shows {limit} and "
                    "clips the rest, losing routing signal. Keep it to one sentence.")
    if hits := [w for w in _MARKETING if re.search(rf"\b{re.escape(w)}\b", desc.lower())]:
        yield _warn("description-marketing",
                    f"description contains marketing words {hits}; state the capability, not adjectives.")
    for key in ("version", "author", "license"):
        if key not in fm:
            yield _warn("missing-metadata", f"frontmatter is missing '{key}'; every peer skill has it.")
    meta = fm.get("metadata")
    hermes = meta.get("hermes") if isinstance(meta, dict) else None
    if not isinstance(hermes, dict):
        yield _warn("missing-metadata", "frontmatter is missing metadata.hermes.{tags, related_skills}.")
    elif "tags" not in hermes:
        yield _warn("missing-metadata", "metadata.hermes.tags is missing.")
    author = str(fm.get("author", ""))
    if author and author.strip().lower() in ("hermes", "agent", "hermes agent") and author != "Hermes Agent":
        yield _warn("author-caps", f"author '{author}' should be 'Hermes Agent' (proper caps) or a real contributor "
                    "name.")
    if platforms := fm.get("platforms"):
        listed = platforms if isinstance(platforms, list) else [platforms]
        bad = [p for p in listed if str(p).lower() not in _PLATFORMS]
        if bad:
            yield _warn("platforms-value", f"platforms contains unrecognized value(s) {bad}; expected a subset of "
                        f"{sorted(_PLATFORMS)}.")


def _body(body: str, skill_dir: Path | None) -> Iterator[Finding]:
    if len(body) > _BODY_BUDGET:
        yield _warn("oversized-body", f"SKILL.md body is {len(body):,} chars (~{len(body) // 4:,} tokens); skill_view "
                    "loads all of it and it stays in context for every later call of the session. Keep the always-on "
                    "rules here (~200 lines) and move topic depth into references/<topic>.md, linked from the body.")
    prose = re.sub(r"```.*?```", "", body, flags=re.DOTALL)
    for util, tool in _NATIVE.items():
        if f"`{util}`" in prose:
            yield _warn("shell-utility-reference", f"prose references `{util}`; name the native tool `{tool}` instead.")
    if not re.search(r"^#+\s+When to [Uu]se", body, re.MULTILINE):
        yield _warn("missing-section", "no '## When to Use' section found; skills need explicit trigger conditions "
                    "near the top.")
    refs = len(re.findall(r"(?<![\w/])#\d{3,6}\b|\b(?:PR|issue)\s*#?\d{3,6}\b", prose))
    if refs >= _INCIDENT_MIN and refs / max(len(prose), 1) * 1000 >= _INCIDENT_PER_KCHAR:
        yield _warn("incident-log-shape", f"{refs} PR/issue references in prose; write the generalizable rule + why "
                    "and drop the incident numbers — the rule must stand without the story.")
    if skill_dir is None:
        return
    seen: set[str] = set()
    for match in re.finditer(r"(references|templates|assets)/[\w./-]+", body):
        rel = match.group(0)
        if rel in seen or "*" in rel or rel.endswith("/"):
            continue
        seen.add(rel)
        if not (skill_dir / rel).exists():
            yield _warn("dangling-reference",
                        f"body references '{rel}' but that file does not exist in the skill directory.")


def _files(fm: Mapping[str, Any], skill_dir: Path) -> Iterator[Finding]:
    offenders: dict[str, list[str]] = {}
    scripts = skill_dir / "scripts"
    if not fm.get("platforms") and scripts.is_dir():
        for script in scripts.rglob("*"):
            if script.is_file() and script.suffix in (".py", ".sh", ".bash"):
                try:
                    text = script.read_text(encoding="utf-8-sig", errors="ignore")
                except OSError:
                    continue
                if hit := [p for p in _POSIX_ONLY if p in text]:
                    offenders[script.name] = hit
    if offenders:
        detail = "; ".join(f"{k}: {v}" for k, v in offenders.items())
        yield _warn("platforms-gating", f"scripts use POSIX-only primitives ({detail}) but no 'platforms:' "
                    "frontmatter is declared. Fix cross-platform or gate with platforms: [linux, macos].")
    for name in _SCAFFOLDING:
        if (skill_dir / name).exists():
            yield _warn("forbidden-file", f"skill ships '{name}'; skills should not include scaffolding/config files.")
    refs = skill_dir / "references"
    if refs.is_dir():
        count = sum(1 for p in refs.rglob("*.md") if not any(part.startswith("_") for part in p.parts))
        if count > _MAX_REFERENCES:
            yield _warn("references-sprawl", f"{count} files under references/; that is a per-session log, not "
                        "topical depth. Merge same-topic files into one rule set and drop incident narration.")


def lint(content: str, limit: int, skill_dir: Path | None = None) -> list[Finding]:
    """Findings for SKILL.md *content*; *skill_dir* adds the checks that look at the files beside it."""
    manifest = parse_manifest(content)
    fm, body = (manifest.frontmatter, manifest.body) if isinstance(manifest, Manifest) else ({}, content)
    found = [*_frontmatter(fm, skill_dir, limit), *_body(body, skill_dir)]
    return found + list(_files(fm, skill_dir)) if skill_dir is not None else found
