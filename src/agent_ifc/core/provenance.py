"""Append-only provenance for one run. Payloads stay in the executor."""

from __future__ import annotations

import re
from collections import deque
from collections.abc import Iterable
from dataclasses import dataclass, field
from enum import StrEnum
from uuid import uuid4

from .labels import Evidence, SourceRef


class Kind(StrEnum):
    DATA = "DATA"
    CONTEXT = "CONTEXT"
    CONTROL = "CONTROL"
    SPAWN = "SPAWN"
    RETURN = "RETURN"
    STATE = "STATE"


@dataclass(frozen=True, slots=True, eq=False)
class Node:
    """A graph-local handle. Equality and hashing use object identity."""

    id: str
    operation: str
    parents: tuple[Edge, ...] = field(repr=False)
    evidence: Evidence = field(repr=False)


@dataclass(frozen=True, slots=True)
class Edge:
    """How a prior event influenced the new event."""

    kind: Kind
    parent: Node

    def __post_init__(self) -> None:
        if not isinstance(self.kind, Kind) or not isinstance(self.parent, Node):
            raise TypeError("an edge requires a Kind and a Node")


class Graph:
    """Record metadata and cache roots, without caching current access rights.

    New nodes can only point to earlier nodes registered in this graph. IDs
    are opaque audit references. They do not confer permission to read data.
    """

    def __init__(self) -> None:
        self._nodes: dict[str, Node] = {}

    def get(self, node_id: str) -> Node:
        """Resolve an audit reference in this run or raise KeyError."""
        try:
            return self._nodes[node_id]
        except KeyError:
            raise KeyError("unknown provenance node") from None

    def _require_member(self, node: Node) -> None:
        if not isinstance(node, Node) or self._nodes.get(node.id) is not node:
            raise ValueError("unregistered or foreign provenance node")

    def _append(self, operation: str, parents: tuple[Edge, ...], evidence: Evidence) -> Node:
        node = Node(f"n-{uuid4().hex}", operation, parents, evidence)
        self._nodes[node.id] = node
        return node

    def source(self, ref: SourceRef) -> Node:
        """Keep known source identity even when its original ACL is missing."""
        if not isinstance(ref, SourceRef):
            raise TypeError("a source requires a SourceRef")
        evidence = Evidence(frozenset({ref}))
        return self._append("source", (), evidence)

    def unknown(self) -> Node:
        """Record a missing dependency explicitly so it survives later joins."""
        return self._append("unknown", (), Evidence(frozenset(), complete=False))

    def derive(self, operation: str, parents: Iterable[Edge]) -> Node:
        """Record a trusted operation code and all data and control inputs."""
        if not isinstance(operation, str) or not re.fullmatch(r"[a-zA-Z0-9._:/-]+", operation):
            raise ValueError("expected an operation code")
        edges = tuple(parents)
        for edge in edges:
            if not isinstance(edge, Edge):
                raise TypeError("parents must be edges")
            self._require_member(edge.parent)

        if len(edges) == 1:
            evidence = edges[0].parent.evidence
        elif len(edges) == 2:
            # The common context + input pair can reuse both sets' cached hashes.
            evidence = edges[0].parent.evidence.join(edges[1].parent.evidence)
        else:
            # Union the sets directly. Flattening first would rehash every
            # versioned source in the entire accumulated job context.
            empty: frozenset[SourceRef] = frozenset()
            roots = empty.union(*(edge.parent.evidence.roots for edge in edges))
            complete = bool(edges) and all(edge.parent.evidence.complete for edge in edges)
            evidence = Evidence(roots, complete=complete)
        return self._append(operation, edges, evidence)

    def path(self, node: Node, source: SourceRef) -> tuple[str, ...]:
        """Return one shortest source-to-node path, breaking ties by edge order."""
        self._require_member(node)
        if source not in node.evidence.roots:
            return ()

        queue = deque([node])
        toward_effect: dict[Node, Node] = {}
        while queue:
            current = queue.popleft()
            if not current.parents:
                path = [current.id]
                while current is not node:
                    current = toward_effect[current]
                    path.append(current.id)
                return tuple(path)
            for edge in current.parents:
                parent = edge.parent
                if parent not in toward_effect and source in parent.evidence.roots:
                    toward_effect[parent] = current
                    queue.append(parent)
        raise RuntimeError("cached roots disagree with provenance edges")
