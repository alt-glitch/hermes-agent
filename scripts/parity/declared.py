"""The declared maps under `contracts/parity/`, each checked for staleness when loaded.

- `proofs.toml`: `[<surface>]` then `"<row id or glob>" = ["tests/...py::name", ...]` for features whose
  comparison test cannot be found mechanically. Stale: a test id whose file or function is gone, or a key
  that matches no row of `main`.
- `decisions.toml`: `[[rule]]` with `surface`, `match` (globs over row ids), `line` (1-based line of the
  repository's `decisions.tsv`) and `quote` (text that line must contain). Only the operator's decisions.
- `intended.toml`: `[[rule]]` with `surface`, `match`, `reasons` (text a row of
  `contracts/intended/REASONS.md` must contain).
- `renames.toml`: `[<surface>]` then `"<main id or glob with *>" = "<surface>:<id with *>"`: where the rewrite
  holds a feature of `main` under another surface or name (a bundled plugin folded into a core table).
"""

import fnmatch
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from results import _functions

DIR = Path("contracts/parity")


@dataclass(frozen=True)
class Rule:
    surface: str
    match: tuple[str, ...]
    evidence: str  # `decisions.tsv:66 "quote"` or `REASONS.md "phrase"`

    def matches(self, surface: str, row_id: str) -> bool:
        return surface == self.surface and any(fnmatch.fnmatchcase(row_id, m) for m in self.match)


@dataclass
class Declared:
    proofs: dict[str, dict[str, tuple[str, ...]]] = field(default_factory=dict)
    out: list[Rule] = field(default_factory=list)
    intended: list[Rule] = field(default_factory=list)
    renames: dict[str, dict[str, str]] = field(default_factory=dict)
    stale: list[str] = field(default_factory=list)

    @classmethod
    def load(cls, repo: Path) -> Declared:
        out = cls()
        base = repo / DIR
        proofs = _toml(base / "proofs.toml")
        for surface, table in proofs.items():
            out.proofs[surface] = {key: tuple(tests) for key, tests in table.items()}
            for key, tests in table.items():
                for test in tests:
                    file, _, name = test.partition("::")
                    if not (repo / file).is_file() or (name and name.split("[")[0] not in _functions(repo / file)):
                        out.stale.append(f"proofs.toml [{surface}] {key!r}: test {test} does not exist")
        decisions = (repo / "decisions.tsv").read_text(encoding="utf-8").splitlines()
        for rule in _toml(base / "decisions.toml").get("rule", []):
            line = int(rule["line"])
            text = decisions[line - 1] if 0 < line <= len(decisions) else ""
            if rule["quote"] not in text:
                out.stale.append(f"decisions.toml: decisions.tsv:{line} no longer says {rule['quote']!r}")
            out.out.append(Rule(rule["surface"], tuple(rule["match"]), f"decisions.tsv:{line} \"{rule['quote']}\""))
        reasons = (repo / "contracts/intended/REASONS.md").read_text(encoding="utf-8")
        for rule in _toml(base / "intended.toml").get("rule", []):
            if rule["reasons"] not in reasons:
                out.stale.append(f"intended.toml: REASONS.md no longer says {rule['reasons']!r}")
            out.intended.append(Rule(rule["surface"], tuple(rule["match"]), f"REASONS.md \"{rule['reasons']}\""))
        out.renames = {s: dict(t) for s, t in _toml(base / "renames.toml").items()}
        return out

    def tests_for(self, surface: str, row_id: str) -> tuple[str, ...]:
        found: list[str] = []
        for key, tests in self.proofs.get(surface, {}).items():
            if key == row_id or fnmatch.fnmatchcase(row_id, key):
                found.extend(tests)
        return tuple(dict.fromkeys(found))

    def renamed(self, surface: str, row_id: str) -> tuple[str, str] | None:
        """(surface, id) where the rewrite holds `main`'s row, when a rename rule says so."""
        for pattern, target in self.renames.get(surface, {}).items():
            if fnmatch.fnmatchcase(row_id, pattern):
                star = _star(pattern, row_id)
                target_surface, _, target_id = target.partition(":")
                return target_surface, target_id.replace("*", star)
        return None

    def unused_keys(self, surface: str, ids: set[str]) -> list[str]:
        return [key for key in self.proofs.get(surface, {}) if not any(fnmatch.fnmatchcase(i, key) for i in ids)]


def _star(pattern: str, text: str) -> str:
    if "*" not in pattern:
        return ""
    head, _, tail = pattern.partition("*")
    return text[len(head): len(text) - len(tail) if tail else None]


def _toml(path: Path) -> dict:
    return tomllib.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
