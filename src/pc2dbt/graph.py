"""Lineage of one target: upstream walk through connectors, topological order, ordering context.

A graph node is (instance, group). Most instances are a single node with group ''. An instance
with several output groups (a Router) is one node per output group, because each group becomes
its own CTE.
"""

from __future__ import annotations

from collections.abc import Mapping as MappingABC
from dataclasses import dataclass, field

from .model import KIND_SOURCE, Instance, Mapping, Port, Transformation

SIDE_MASTER = "master"
SIDE_DETAIL = "detail"


@dataclass(frozen=True)
class NodeId:
    instance: str
    group: str = ""


@dataclass(frozen=True)
class Link:
    """Where an input port gets its value: an output field of an upstream node."""

    node: NodeId
    field: str


@dataclass
class GraphNode:
    id: NodeId
    instance: Instance
    transformation: Transformation | None
    inputs: dict[str, Link] = field(default_factory=dict)  # input port name -> upstream

    @property
    def type(self) -> str:
        return (
            self.transformation.type if self.transformation else self.instance.transformation_type
        )

    def link(self, port_name: str) -> Link | None:
        wanted = port_name.lower()
        return next((link for name, link in self.inputs.items() if name.lower() == wanted), None)

    def side_of(self, port: Port) -> str:
        """Input group of a port: its GROUP, else master/detail for a Joiner, else ''."""
        if port.group:
            return port.group
        ports = self.transformation.ports if self.transformation else []
        if any(p.is_master for p in ports):
            return SIDE_MASTER if port.is_master else SIDE_DETAIL
        return ""

    def upstreams(self) -> dict[str, list[NodeId]]:
        """Distinct upstream nodes keyed by input group/side, in connector order."""
        result: dict[str, list[NodeId]] = {}
        for port_name, link in self.inputs.items():
            port = self.transformation.port(port_name) if self.transformation else None
            side = self.side_of(port) if port else ""
            nodes = result.setdefault(side, [])
            if link.node not in nodes:
                nodes.append(link.node)
        return result

    def all_upstreams(self) -> list[NodeId]:
        seen: list[NodeId] = []
        for link in self.inputs.values():
            if link.node not in seen:
                seen.append(link.node)
        return seen


class MappingGraph:
    def __init__(self, mapping: Mapping) -> None:
        self.mapping = mapping
        self._incoming: dict[str, list] = {}
        for connector in mapping.connectors:
            self._incoming.setdefault(connector.to_instance, []).append(connector)

    def _output_node(self, instance_name: str, field_name: str) -> NodeId:
        """Node that owns an output field: split by group only when there are several."""
        instance = self.mapping.instances.get(instance_name)
        transformation = self.mapping.transformation_of(instance) if instance else None
        if transformation is None:
            return NodeId(instance_name)
        output_groups = [g for g in transformation.groups if g.type.upper().startswith("OUTPUT")]
        port = transformation.port(field_name)
        if len(output_groups) > 1 and port is not None and port.group:
            return NodeId(instance_name, port.group)
        return NodeId(instance_name)

    def links_into(self, instance_name: str) -> dict[str, Link]:
        """Input field -> upstream link. The first connector into a field wins."""
        links: dict[str, Link] = {}
        for connector in self._incoming.get(instance_name, []):
            node = self._output_node(connector.from_instance, connector.from_field)
            links.setdefault(connector.to_field, Link(node, connector.from_field))
        return links

    def _node(self, node_id: NodeId) -> GraphNode | None:
        """Build a node. Source instances are not nodes: a Source Qualifier reads them itself."""
        instance = self.mapping.instances.get(node_id.instance)
        if instance is None or instance.kind == KIND_SOURCE:
            return None
        return GraphNode(
            id=node_id,
            instance=instance,
            transformation=self.mapping.transformation_of(instance),
            inputs=self.links_into(node_id.instance),
        )

    def lineage(self, target_instance: str) -> tuple[dict[str, Link], list[GraphNode]]:
        """Links into the target and every upstream node, dependencies first (deterministic)."""
        target_links = self.links_into(target_instance)
        ordered: list[GraphNode] = []
        visited: set[NodeId] = set()

        def visit(node_id: NodeId) -> None:
            if node_id in visited:
                return
            visited.add(node_id)
            node = self._node(node_id)
            if node is None:
                return
            for upstream in node.all_upstreams():
                visit(upstream)
            ordered.append(node)

        for link in target_links.values():
            visit(link.node)
        return target_links, self._group_siblings_together(ordered)

    def _group_siblings_together(self, nodes: list[GraphNode]) -> list[GraphNode]:
        """Put the output-group nodes of one instance next to each other, in group ORDER.

        They all depend on the same upstreams, so moving them to the first one's place is safe.
        """
        result: list[GraphNode] = []
        placed: set[NodeId] = set()
        for node in nodes:
            if node.id in placed:
                continue
            siblings = [n for n in nodes if n.id.instance == node.id.instance]
            siblings.sort(key=self._group_order)
            result += siblings
            placed.update(n.id for n in siblings)
        return result

    @staticmethod
    def _group_order(node: GraphNode) -> int:
        group = node.transformation.group(node.id.group) if node.transformation else None
        return group.order if group else 0


# --- ordering context -------------------------------------------------------------------------


@dataclass(frozen=True)
class SortKey:
    column: str  # column name in the CTE that carries this ordering
    descending: bool = False
    nulls_low: bool = False


Ordering = tuple[SortKey, ...]


def propagate_ordering(ordering: Ordering | None, renames: MappingABC[str, str]) -> Ordering | None:
    """Carry an upstream ordering through a row-preserving transformation.

    `renames` maps an upstream column to the output column that passes it through unchanged.
    If any sort key is not passed through, the ordering is lost.
    """
    if not ordering:
        return None
    carried: list[SortKey] = []
    for key in ordering:
        if key.column not in renames:
            return None
        carried.append(SortKey(renames[key.column], key.descending, key.nulls_low))
    return tuple(carried)
