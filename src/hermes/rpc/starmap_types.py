"""The Star Map's wire: the learning graph read and the edits and deletes of one node. The shapes
mirror the journey's (`hermes.tools.knowledge.journey.types`); the handler copies one into the other,
so this table stays cheap to import."""

from dataclasses import dataclass
from typing import Literal

type MemorySource = Literal["memory", "profile"]


@dataclass(frozen=True, slots=True, kw_only=True)
class SkillNode:
    kind: Literal["skill"] = "skill"
    id: str
    """The skill's name, also its label."""
    timestamp: int | None
    """Epoch seconds of its latest activity, else its SKILL.md's mtime."""
    category: str
    use_count: int
    state: str
    created_by: str | None
    pinned: bool


@dataclass(frozen=True, slots=True, kw_only=True)
class MemoryNode:
    kind: Literal["memory"] = "memory"
    id: str
    """`memory:<source>:<index>:<fingerprint>`: send it back as it is to edit or delete the entry."""
    label: str
    """The entry's first line."""
    source: MemorySource
    """`memory` for MEMORY.md, `profile` for USER.md."""
    timestamp: int
    """The file's mtime plus the entry's index."""


type LearningNode = SkillNode | MemoryNode


@dataclass(frozen=True, slots=True, kw_only=True)
class LearningEdge:
    source: str
    target: str


@dataclass(frozen=True, slots=True, kw_only=True)
class LearningCluster:
    category: str
    count: int


@dataclass(frozen=True, slots=True, kw_only=True)
class MemoryCard:
    source: MemorySource
    timestamp: int
    title: str
    body: str
    """The entry's first 1200 characters."""
    fingerprint: str
    """A digest of the whole entry's text; the last part of its node id."""


@dataclass(frozen=True, slots=True, kw_only=True)
class LearningStats:
    nodes: int
    related_edges: int
    edges_per_node: float
    linked_nodes: int
    isolated_pct: float
    categories: int
    agent_created: int
    used: int
    top_categories: tuple[LearningCluster, ...]
    memory_nodes: int
    memory_skill_edges: int
    learned_skills: int


@dataclass(frozen=True, slots=True, kw_only=True)
class LearningGraph:
    nodes: tuple[LearningNode, ...]
    edges: tuple[LearningEdge, ...]
    """Both ends of every edge are nodes."""
    clusters: tuple[LearningCluster, ...]
    memory: tuple[MemoryCard, ...]
    """The memory entries, in node order (MEMORY.md first)."""
    stats: LearningStats


@dataclass(frozen=True, slots=True, kw_only=True)
class NodeDetail:
    id: str
    kind: Literal["skill", "memory"]
    label: str
    content: str
    """The whole SKILL.md, or the memory entry."""
    revision: str
    """For a skill, the reviewed file; send it back with the edit. Empty for a memory."""


@dataclass(frozen=True, slots=True, kw_only=True)
class NodeRef:
    id: str
    """A skill's name, or a memory node's id exactly as the graph gave it."""


@dataclass(frozen=True, slots=True, kw_only=True)
class EditNode:
    id: str
    content: str
    revision: str = ""
    """A skill's revision from `learning.node`; ignored for a memory (its id names the text)."""


@dataclass(frozen=True, slots=True, kw_only=True)
class NodeChange:
    message: str
