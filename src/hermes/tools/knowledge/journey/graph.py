"""The learning graph: the home's learned skills and its memory entries, and the links between them."""

import hashlib
import json
import os
import re
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from hermes.core.home import Home
from hermes.core.scalars import parse_int
from hermes.tools.knowledge.journey.types import (
    LearningCluster,
    LearningEdge,
    LearningGraph,
    LearningNode,
    LearningStats,
    MemoryCard,
    MemoryNode,
    MemorySource,
    NodeId,
    SkillNode,
)
from hermes.tools.knowledge.memory import store_file
from hermes.tools.knowledge.skills import SkillSettings
from hermes.tools.knowledge.skills.catalog import iter_skill_files
from hermes.tools.knowledge.skills.manifest import Manifest, read_manifest
from hermes.tools.knowledge.skills.sync import bundled_by_name, bundled_skills_dir

# journey source -> (file, the memory tool's target)
MEMORY_FILES: Mapping[MemorySource, tuple[str, str]] = {"memory": ("MEMORY.md", "memory"),
                                                         "profile": ("USER.md", "user")}
_ACTIVITY_KEYS = ("last_activity_at", "last_used_at", "last_viewed_at", "last_patched_at", "created_at")
_LEARNED_BY = frozenset({"agent", "learn"})


@dataclass(frozen=True, slots=True)
class _Skill:
    name: str
    category: str
    timestamp: int | None
    use_count: int
    state: str
    created_by: str | None
    pinned: bool
    related: tuple[str, ...]


def _epoch(value: object) -> int | None:
    """Epoch seconds from a number, numeric text or an ISO stamp (naive reads as UTC)."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return int(value)
    text = str(value).strip()
    if not text:
        return None
    try:
        return int(float(text))
    except ValueError:
        pass
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    return int((parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)).timestamp())


def _field(manifest: Manifest, key: str) -> object:
    """A frontmatter field at the top level, else under `metadata.hermes`."""
    return manifest.frontmatter.get(key) or manifest.hermes.get(key)


def _related(manifest: Manifest | None) -> tuple[str, ...]:
    raw = _field(manifest, "related_skills") if manifest is not None else None
    if isinstance(raw, str):  # `[a, b]` left as text by a frontmatter that is not YAML
        raw = raw.strip("[]").split(",")
    return tuple(s for s in (str(r).strip() for r in raw) if s) if isinstance(raw, list) else ()


def _usage(local: Path) -> dict[str, dict[str, object]]:
    """`.usage.json` by skill name; a missing or damaged file is no records (the graph only reads)."""
    try:
        data = json.loads((local / ".usage.json").read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {}
    return {k: v for k, v in data.items() if isinstance(v, dict)} if isinstance(data, dict) else {}


def _within(path: Path, roots: tuple[Path, ...]) -> bool:
    real = Path(os.path.realpath(path))
    return any(real.is_relative_to(os.path.realpath(root)) for root in roots)


def _skills(settings: SkillSettings) -> list[_Skill]:
    """The home's skills with a learning signal, in path order. A name that is also a bundled skill is
    bundled; a skill reached through a link into an external or project skills dir is configured, not
    learned, even when used."""
    bundled = set(bundled_by_name(bundled_skills_dir(settings.environ)))
    mounted = (*settings.external_dirs, *settings.project_dirs)
    usage = _usage(settings.local)
    seen: set[str] = set()
    found: list[_Skill] = []
    for skill_md in iter_skill_files(settings.local) if settings.local.is_dir() else ():
        read = read_manifest(skill_md, lenient=True)
        manifest = read if isinstance(read, Manifest) else None
        name = ((manifest.name if manifest else None) or skill_md.parent.name).strip()
        if not name or name in seen:
            continue
        seen.add(name)
        if name in bundled or _within(skill_md, mounted):
            continue
        record: Mapping[str, object] = usage.get(name, {})
        uses = parse_int(record.get("use_count"), 0)
        created_by = record.get("created_by")
        if created_by not in _LEARNED_BY and uses <= 0:
            continue
        category = _field(manifest, "category") if manifest else None
        stamp = next((t for t in map(_epoch, map(record.get, _ACTIVITY_KEYS)) if t is not None), None)
        if not stamp:
            try:
                stamp = int(skill_md.stat().st_mtime)
            except OSError:
                stamp = None
        found.append(_Skill(
            name=name, category=str(category) if category else skill_md.parts[-3],
            timestamp=stamp, use_count=uses, state=str(record.get("state") or "active"),
            created_by=None if created_by is None else str(created_by), pinned=bool(record.get("pinned")),
            related=_related(manifest)))
    return found


def fingerprint(entry: str) -> str:
    """The digest of an entry's text carried in its node id."""
    return hashlib.sha256(entry.strip().encode("utf-8")).hexdigest()[:12]


def file_entries(path: Path) -> list[str]:
    """A memory file's entries as the memory tool parses them, repeats kept; an unreadable file has none."""
    try:
        return store_file.parse(store_file.read_raw(path))
    except store_file.Unreadable:
        return []


def memory_cards(home: Path) -> list[MemoryCard]:
    """Every memory entry as a card: MEMORY.md's, then USER.md's."""
    found = []
    for source, (filename, _) in MEMORY_FILES.items():
        path = home / "memories" / filename
        try:
            stamp = int(path.stat().st_mtime)
        except OSError:
            continue
        for index, entry in enumerate(file_entries(path)):
            first = entry.splitlines()[0].strip().lstrip("# ").strip()
            found.append(MemoryCard(source=source, timestamp=stamp + index,
                                    title=first[:80] + "…" if len(first) > 80 else first,
                                    body=entry[:1200], fingerprint=fingerprint(entry)))
    return found


def node_id(card: MemoryCard, index: int) -> NodeId:
    """Its position among the cards for the occurrence, the digest of its text for identity."""
    return NodeId(f"memory:{card.source}:{index}:{card.fingerprint}")


def _tokens(text: str) -> set[str]:
    return {t for t in re.split(r"[^a-z0-9]+", text.lower()) if len(t) >= 3}


def _memory_edges(cards: list[MemoryCard], skills: list[_Skill]) -> list[tuple[NodeId, NodeId]]:
    """Each card to its 4 closest skills: 6 when the card names the skill, plus one per shared word."""
    named = [(s.name, _tokens(s.name), s.name.lower()) for s in skills]
    edges = []
    for index, card in enumerate(cards):
        text = f"{card.title}\n{card.body}".lower()
        words = _tokens(text)
        scored = [((6 if lower in text else 0) + len(tokens & words), NodeId(name)) for name, tokens, lower in named]
        best = sorted((pair for pair in scored if pair[0] > 0), key=lambda pair: (-pair[0], pair[1]))
        edges.extend((node_id(card, index), name) for _, name in best[:4])
    return edges


def _stats(skills: list[_Skill], edges: list[tuple[NodeId, NodeId]], cards: int, memory_edges: int) -> LearningStats:
    linked, count, n = {x for edge in edges for x in edge}, Counter(s.category for s in skills), len(skills) or 1
    return LearningStats(
        nodes=len(skills), related_edges=len(edges), edges_per_node=round(len(edges) / n, 3),
        linked_nodes=len(linked), isolated_pct=round(100 * (n - len(linked)) / n, 1), categories=len(count),
        agent_created=sum(s.created_by == "agent" for s in skills), used=sum(s.use_count > 0 for s in skills),
        top_categories=tuple(LearningCluster(category=c, count=k)
                             for c, k in sorted(count.items(), key=lambda kv: -kv[1])[:8]),
        memory_nodes=cards, memory_skill_edges=memory_edges, learned_skills=len(skills))


def learning_graph(home: Home, settings: SkillSettings) -> LearningGraph:
    skills = _skills(settings)
    names = {s.name for s in skills}
    related = list(dict.fromkeys((NodeId(min(s.name, t)), NodeId(max(s.name, t))) for s in skills for t in s.related
                                 if t in names and t != s.name))
    cards = memory_cards(home.path)
    memory_edges = _memory_edges(cards, skills)
    count = Counter(s.category for s in skills)
    if cards:
        count["memory"] = len(cards)
    clusters = sorted(count.items(), key=lambda kv: -kv[1])
    nodes: list[LearningNode] = [
        SkillNode(id=NodeId(s.name), timestamp=s.timestamp, category=s.category, use_count=s.use_count, state=s.state,
                  created_by=s.created_by, pinned=s.pinned) for s in skills]
    nodes += [MemoryNode(id=node_id(c, i), label=c.title, source=c.source, timestamp=c.timestamp)
              for i, c in enumerate(cards)]
    return LearningGraph(
        nodes=tuple(nodes), edges=tuple(LearningEdge(source=a, target=b) for a, b in related + memory_edges),
        clusters=tuple(LearningCluster(category=c, count=k) for c, k in clusters),
        memory=tuple(cards), stats=_stats(skills, related, len(cards), len(memory_edges)))
