"""One node of the learning graph: its content for the editor, an edit, a delete."""

from dataclasses import dataclass
from pathlib import Path

from hermes.core import fs
from hermes.core.config.store import Config
from hermes.core.config.views import CuratorSection, SkillsSection
from hermes.core.home import Home
from hermes.tools.knowledge.journey.graph import MEMORY_FILES, file_entries, fingerprint, memory_cards
from hermes.tools.knowledge.journey.types import BadNode, MemorySource, Missing, NodeDetail, NodeId, Refused, Stale
from hermes.tools.knowledge.memory import handler as memory_tool
from hermes.tools.knowledge.memory import store_file
from hermes.tools.knowledge.memory.edits import Change, Refusal, size
from hermes.tools.knowledge.skills import (
    Ambiguous,
    SkillEntry,
    SkillSettings,
    curator_library,
    load_catalog,
    manage,
    records,
)

_STALE = "memory node id is stale — refresh the graph"


@dataclass(frozen=True, slots=True)
class _MemoryRef:
    source: MemorySource
    index: int
    fingerprint: str  # "" for an id from before ids carried one

    @classmethod
    def parse(cls, node: NodeId) -> _MemoryRef:
        parts = node.split(":")
        source = parts[1] if len(parts) in (3, 4) and parts[0] == "memory" else None
        if source == "memory" or source == "profile":
            try:
                return cls(source, int(parts[2]), parts[3] if len(parts) == 4 else "")
            except ValueError:
                pass
        raise BadNode(f"bad memory node id: {node!r}")

    def path(self, home: Path) -> Path:
        return home / "memories" / MEMORY_FILES[self.source][0]

    def locate(self, home: Path, entries: list[str]) -> str:
        """The entry this id names among *entries* (the file as read now)."""
        if self.fingerprint:
            found = next((e for e in entries if fingerprint(e) == self.fingerprint), None)
            if found is None:
                raise Stale(_STALE)
            return found
        cards = memory_cards(home)
        if not 0 <= self.index < len(cards):
            raise Missing(f"memory index {self.index} out of range")
        before = sum(c.source == "memory" for c in cards) if self.source == "profile" else 0
        local = self.index - before
        if cards[self.index].source != self.source or not 0 <= local < len(entries):
            raise Stale(_STALE)
        return entries[local]


def is_memory(node: NodeId) -> bool:
    return node.startswith("memory:")


def _skill_entry(settings: SkillSettings, name: NodeId) -> SkillEntry:
    found = load_catalog(settings).lookup(name)
    if found is None:
        raise Missing(f"skill '{name}' not found")
    if isinstance(found, Ambiguous):
        raise Refused(f"several skills are named '{name}'; use one of {', '.join(found.load_names)}")
    return found


def node_detail(home: Home, settings: SkillSettings, node: NodeId) -> NodeDetail:
    """The node's current content, for the editor."""
    if is_memory(node):
        ref = _MemoryRef.parse(node)
        path = ref.path(home.path)
        if not path.exists():
            raise Missing(f"{path.name} not found")
        body = ref.locate(home.path, file_entries(path))
        return NodeDetail(id=node, kind="memory", label=body.splitlines()[0][:80], content=body, revision="")
    entry = _skill_entry(settings, node)
    try:
        content, revision = manage.document(entry.path)
    except (OSError, UnicodeDecodeError):
        raise Missing(f"SKILL.md missing for '{node}'") from None
    return NodeDetail(id=node, kind="skill", label=node, content=content, revision=revision)


def _change_memory(home: Home, config: Config, node: NodeId, replacement: str | None) -> str:
    """Replace (None: remove) the entry *node* names, under the memory tool's lock: the file is
    re-read and the id resolved inside it, so whatever the agent stored meanwhile is kept and an entry
    gone under the lock is refused, never swapped for its neighbour."""
    ref = _MemoryRef.parse(node)
    filename, target = MEMORY_FILES[ref.source]
    path = ref.path(home.path)
    if not path.exists():
        raise Missing(f"{filename} not found")
    done = f"deleted memory from {filename}" if replacement is None else f"updated memory in {filename}"
    limit = memory_tool.char_limit(config, target)
    with fs.FileLock.beside(path):
        try:
            raw = store_file.read_raw(path)
        except store_file.Unreadable:
            raise Refused(f"Refusing to write {filename}: the file exists on disk but could not be read right now. "
                          "Nothing was changed — retry in a moment.") from None
        text = ref.locate(home.path, store_file.parse(raw))
        entries = store_file.entries(raw)
        at = entries.index(text)
        updated = entries[:at] + ([] if replacement is None else [replacement]) + entries[at + 1:]
        # The tool's cap on a replace, never on a remove: deleting is how an over-full file gets back under.
        if replacement is not None and (total := size(updated)) > limit:
            result: Change | Refusal = Refusal(
                f"Replacement would put memory at {total:,}/{limit:,} chars. Shorten the new content.",
                over_budget=True)
        else:
            result = Change(updated, done)
        result = memory_tool.guard(path, raw, entries, result, limit)
        if isinstance(result, Refusal):
            raise Refused(result.error)
        store_file.save(path, result.entries)
    return done


def delete_node(home: Home, settings: SkillSettings, config: Config, node: NodeId) -> str:
    """Remove a memory entry, or archive a skill; the message says what happened."""
    if is_memory(node):
        return _change_memory(home, config, node, None)
    try:
        pinned = records.flag(settings.local, node, "pinned")
    except (OSError, ValueError):
        raise Refused("Cannot read skill pins. Check skills/.usage.json.") from None
    if pinned:
        raise Refused(f"'{node}' is pinned — unpin it first (hermes curator unpin {node})")
    try:
        curator_library.change(home, settings, node, "archive", ledger=config.view(SkillsSection).ledger,
                               prune_builtins=config.view(CuratorSection).prune_builtins)
    except ValueError as error:
        raise Refused(str(error)) from None
    return f"archived '{node}' — restore with: hermes curator restore {node}"


def edit_node(home: Home, settings: SkillSettings, config: Config, node: NodeId, content: str,
              revision: str) -> str:
    """Rewrite a memory entry, or a skill's SKILL.md (*revision* from `node_detail`)."""
    if is_memory(node):
        _MemoryRef.parse(node)  # a bad id is reported before an empty body
        body = content.strip()
        if not body:
            raise BadNode("empty memory — use delete to remove it")
        return _change_memory(home, config, node, body)
    entry = _skill_entry(settings, node)
    if entry.root.plugin:
        raise Refused("Plugin skills are read-only.")
    try:
        manage.edit_document(home, settings, entry, revision, content)
    except manage.Changed:
        raise Stale("The skill changed while you were editing. Reopen the latest version.") from None
    except ValueError as error:
        raise BadNode(str(error)) from None
    return f"updated '{node}'"
