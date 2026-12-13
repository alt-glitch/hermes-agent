"""The Star Map: the learning graph of the call's profile (each profile has its own backend, so the
call is the scope), and the edits and deletes of one node. The journey does the work
(`hermes.tools.knowledge.journey`); a refusal becomes the error kind that says what to do next."""

from typing import TYPE_CHECKING

from hermes.core.config.store import ConfigStore
from hermes.rpc import methods as m
from hermes.rpc import starmap_types as sm
from hermes.rpc.handlers import config_files
from hermes.rpc.handlers.capabilities import skill_catalog
from hermes.rpc.server import Call, Fail, Handlers
from hermes.tools.knowledge.journey import graph, node
from hermes.tools.knowledge.journey.types import (
    BadNode,
    JourneyError,
    LearningCluster,
    LearningGraph,
    LearningNode,
    MemoryNode,
    Missing,
    NodeDetail,
    NodeId,
)

if TYPE_CHECKING:
    from hermes.core.config.store import Config
    from hermes.rpc.assembly import Services


def register(handlers: Handlers[Services]) -> None:
    handlers.add(m.LEARNING_GRAPH)(learning_graph)
    handlers.add(m.LEARNING_NODE)(learning_node)
    handlers.add(m.LEARNING_EDIT)(learning_edit)
    handlers.add(m.LEARNING_DELETE)(learning_delete)


def _cluster(cluster: LearningCluster) -> sm.LearningCluster:
    return sm.LearningCluster(category=cluster.category, count=cluster.count)


def _node(node: LearningNode) -> sm.LearningNode:
    if isinstance(node, MemoryNode):
        return sm.MemoryNode(id=node.id, label=node.label, source=node.source, timestamp=node.timestamp)
    return sm.SkillNode(id=node.id, timestamp=node.timestamp, category=node.category, use_count=node.use_count,
                        state=node.state, created_by=node.created_by, pinned=node.pinned)


def _wire(value: LearningGraph) -> sm.LearningGraph:
    s = value.stats
    return sm.LearningGraph(
        nodes=tuple(map(_node, value.nodes)),
        edges=tuple(sm.LearningEdge(source=e.source, target=e.target) for e in value.edges),
        clusters=tuple(map(_cluster, value.clusters)),
        memory=tuple(sm.MemoryCard(source=c.source, timestamp=c.timestamp, title=c.title, body=c.body,
                                   fingerprint=c.fingerprint) for c in value.memory),
        stats=sm.LearningStats(
            nodes=s.nodes, related_edges=s.related_edges, edges_per_node=s.edges_per_node,
            linked_nodes=s.linked_nodes, isolated_pct=s.isolated_pct, categories=s.categories,
            agent_created=s.agent_created, used=s.used, top_categories=tuple(map(_cluster, s.top_categories)),
            memory_nodes=s.memory_nodes, memory_skill_edges=s.memory_skill_edges,
            learned_skills=s.learned_skills))


def _fail(error: JourneyError) -> Fail:
    kind = ("invalid_params" if isinstance(error, BadNode) else "not_found" if isinstance(error, Missing)
            else "conflict")
    return Fail(kind, str(error))


def _config(call: Call[Services]) -> Config:
    home = call.services.home
    return ConfigStore(home.path).load(lookup=config_files.environ(home).get)


def learning_graph(call: Call[Services], params: m.Empty) -> sm.LearningGraph:
    home = call.services.home
    settings, _ = skill_catalog(home)
    return _wire(graph.learning_graph(home, settings))


def learning_node(call: Call[Services], params: sm.NodeRef) -> sm.NodeDetail:
    home = call.services.home
    settings, _ = skill_catalog(home)
    try:
        found: NodeDetail = node.node_detail(home, settings, NodeId(params.id))
    except JourneyError as error:
        raise _fail(error) from None
    return sm.NodeDetail(id=found.id, kind=found.kind, label=found.label, content=found.content,
                         revision=found.revision)


def learning_edit(call: Call[Services], params: sm.EditNode) -> sm.NodeChange:
    home = call.services.home
    settings, _ = skill_catalog(home)
    try:
        message = node.edit_node(home, settings, _config(call), NodeId(params.id), params.content, params.revision)
    except JourneyError as error:
        raise _fail(error) from None
    if not node.is_memory(NodeId(params.id)):
        config_files.changed(call.services, "skills")
    return sm.NodeChange(message=message)


def learning_delete(call: Call[Services], params: sm.NodeRef) -> sm.NodeChange:
    home = call.services.home
    settings, _ = skill_catalog(home)
    try:
        message = node.delete_node(home, settings, _config(call), NodeId(params.id))
    except JourneyError as error:
        raise _fail(error) from None
    if not node.is_memory(NodeId(params.id)):
        config_files.changed(call.services, "skills")
    return sm.NodeChange(message=message)

