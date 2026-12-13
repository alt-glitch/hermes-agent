"""The journey's values: the graph the Star Map draws, one node's content, and why an operation was
refused."""

from dataclasses import dataclass
from typing import Literal, NewType

type MemorySource = Literal["memory", "profile"]

NodeId = NewType("NodeId", str)
"""A skill's name, or `memory:<source>:<index>:<fingerprint>` (an older graph's has no fingerprint)."""


@dataclass(frozen=True, slots=True, kw_only=True)
class SkillNode:
    kind: Literal["skill"] = "skill"
    id: NodeId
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
    id: NodeId
    label: str
    """The entry's first line."""
    source: MemorySource
    """`memory` for MEMORY.md, `profile` for USER.md."""
    timestamp: int
    """The file's mtime plus the entry's index, so a file's entries keep their order in time."""


type LearningNode = SkillNode | MemoryNode


@dataclass(frozen=True, slots=True, kw_only=True)
class LearningEdge:
    source: NodeId
    target: NodeId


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
    id: NodeId
    kind: Literal["skill", "memory"]
    label: str
    content: str
    """The whole SKILL.md, or the memory entry."""
    revision: str
    """For a skill, the reviewed file; send it back with the edit. Empty for a memory."""


class JourneyError(Exception):
    """A refused journey operation; the message is the user's."""


class BadNode(JourneyError):
    """The id or the new content cannot name or make a node."""


class Missing(JourneyError):
    """The node is gone."""


class Stale(JourneyError):
    """The graph the id came from no longer matches the files: refresh it."""


class Refused(JourneyError):
    """The change would break a guard (a pin, the memory limit, drift, an unreadable file)."""
