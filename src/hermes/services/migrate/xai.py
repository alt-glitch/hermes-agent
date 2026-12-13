"""`hermes migrate xai`: references to the xAI models retired on May 15, 2026, and their rewrite.

The slots scanned: the main model (`model`, or `model.default`), every `auxiliary.<slot>.model`,
`delegation.model`, `tts.xai.model` and `plugins.image_gen.xai.model`. `main` scanned `principal.model` for
the main model, a key no config has (6f3a020e62), so its scan never saw the model most users set: the
rewrite reads the key the main model really lives under (contracts/intended/REASONS.md). A model id
matches with or without an `x-ai/` or `xai/` prefix, in any case. The rewrite edits only the slots it names
(the kernel's `Document` splices each value, so comments, order and quoting elsewhere keep their bytes; the new
value itself is written plain, where `main` kept its quotes: REASONS.md); a
non-reasoning model's replacement also sets `reasoning_effort: none` beside it (`agent.reasoning_effort`
for the main model), as xAI's migration guide says.
"""

import os
import stat
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from hermes.core.config import backups
from hermes.core.config.store import ConfigStore
from hermes.core.config.yaml import MISSING, Document
from hermes.core.layout import HomePath

MIGRATION_GUIDE_URL: Final = "https://docs.x.ai/developers/migration/may-15-retirement"
RETIREMENT_DATE: Final = "May 15, 2026"
BACKUP_REASON: Final = "pre-migrate-xai"


@dataclass(frozen=True, slots=True)
class Replacement:
    model: str
    reasoning_effort: str | None = None


_GROK_43: Final = Replacement("grok-4.3")
_GROK_43_NO_REASONING: Final = Replacement("grok-4.3", "none")
RETIRED: Final[Mapping[str, Replacement]] = {
    "grok-4-0709": _GROK_43,
    "grok-4-fast-reasoning": _GROK_43,
    "grok-4-fast-non-reasoning": _GROK_43_NO_REASONING,
    "grok-4-1-fast-reasoning": _GROK_43,
    "grok-4-1-fast-non-reasoning": _GROK_43_NO_REASONING,
    "grok-code-fast-1": _GROK_43,
    "grok-3": _GROK_43,
    "grok-imagine-image-pro": Replacement("grok-imagine-image-quality"),
}


@dataclass(frozen=True, slots=True)
class Issue:
    """One slot holding a retired model: `slot` is the path of its `model` key."""

    slot: tuple[str, ...]
    current: str
    replacement: Replacement
    effort_slot: tuple[str, ...]

    @property
    def dotted(self) -> str:
        return ".".join(self.slot)

    def describe(self) -> str:
        text = f"{self.dotted}: {self.current!r} → use {self.replacement.model!r}"
        if self.replacement.reasoning_effort:
            text += f' (set reasoning_effort: "{self.replacement.reasoning_effort}")'
        return text


def _normalize(model: str) -> str:
    bare = model.strip().lower()
    for prefix in ("x-ai/", "xai/"):
        if bare.startswith(prefix):
            return bare.removeprefix(prefix)
    return bare


def retired(model: object) -> Replacement | None:
    """The replacement for *model* when it names a retired xAI model."""
    if not isinstance(model, str) or not _normalize(model).startswith("grok-"):
        return None
    return RETIRED.get(_normalize(model))


_MAIN_EFFORT: Final = ("agent", "reasoning_effort")


def _slots(tree: Mapping[str, object]) -> list[tuple[tuple[str, ...], object, tuple[str, ...]]]:
    """(model slot, its value, where its reasoning effort goes) for every model-bearing slot of *tree*."""
    main = tree.get("model")
    out = [(("model", "default"), main.get("default"), _MAIN_EFFORT) if isinstance(main, Mapping)
           else (("model",), main, _MAIN_EFFORT)]
    auxiliary = tree.get("auxiliary")
    sections = [("auxiliary", str(name)) for name in auxiliary] if isinstance(auxiliary, Mapping) else []
    for path in [*sections, ("delegation",), ("tts", "xai"), ("plugins", "image_gen", "xai")]:
        section = _section(tree, path)
        if section is not None:
            out.append(((*path, "model"), section.get("model"), (*path, "reasoning_effort")))
    return out


def _section(tree: Mapping[str, object], path: tuple[str, ...]) -> Mapping[str, object] | None:
    node: object = tree
    for key in path:
        if not isinstance(node, Mapping):
            return None
        node = node.get(key)
    return node if isinstance(node, Mapping) else None


def scan(tree: Mapping[str, object]) -> list[Issue]:
    """Every slot of the effective config *tree* that holds a retired model."""
    issues = []
    for slot, model, effort in _slots(tree):
        found = retired(model)
        if found is not None and isinstance(model, str):
            issues.append(Issue(slot, model, found, effort))
    return issues


@dataclass(frozen=True, slots=True)
class Applied:
    backup: HomePath | None
    resolved: tuple[Issue, ...]


def apply(store: ConfigStore, issues: list[Issue], *, backup: bool) -> Applied:
    """Rewrite each issue's slot in config.yaml (a slot gone from the file since the scan is skipped). The
    file's bytes before the change are kept under `backups/config/` first unless *backup* is false."""
    resolved: list[Issue] = []
    kept: list[HomePath | None] = [None]

    def change(doc: Document) -> None:
        before = doc.text
        for issue in issues:
            if doc.get(issue.slot) is MISSING:
                continue  # set by the environment or a managed layer, or gone since the scan
            doc.set(issue.slot, issue.replacement.model)
            if issue.replacement.reasoning_effort:
                doc.set(issue.effort_slot, issue.replacement.reasoning_effort)
            resolved.append(issue)
        if resolved and backup:
            kept[0] = backups.keep_copy(store.config_path, BACKUP_REASON, before.encode("utf-8"))

    if issues:
        store.update(change)
    if resolved:
        _drop_other_access(store.config_path)
    return Applied(kept[0], tuple(resolved))


def _drop_other_access(path: Path) -> None:
    """`main`'s rewrite leaves config.yaml without world bits (a group-shared home keeps its group bits)."""
    mode = stat.S_IMODE(path.stat().st_mode)
    if mode & 0o007:
        os.chmod(path, mode & ~0o007)

