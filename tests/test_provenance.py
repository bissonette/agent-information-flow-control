"""Root preservation, graph ownership and audit path regression tests."""

from dataclasses import FrozenInstanceError, replace
from itertools import product
from typing import cast
from unittest import TestCase

from agent_ifc.core.labels import Evidence, Readers, SourceRef
from agent_ifc.core.provenance import Edge, Graph, Kind, Node


class ProvenanceTests(TestCase):
    def setUp(self) -> None:
        self.graph = Graph()
        self.roster = SourceRef("roster", "v1", Readers.of("organizer"))
        self.notice = SourceRef("schedule", "v1", Readers.all())
        self.private = self.graph.source(self.roster)
        self.public = self.graph.source(self.notice)

    def test_control_dependencies_survive_delegation_and_return(self) -> None:
        parent = self.private
        expected = [parent.id]
        for kind in (Kind.STATE, Kind.CONTEXT, Kind.CONTROL, Kind.SPAWN, Kind.RETURN):
            parent = self.graph.derive("step", [Edge(kind, parent)])
            expected.append(parent.id)
        publish = self.graph.derive(
            "publish", [Edge(Kind.DATA, self.public), Edge(Kind.CONTROL, parent)]
        )
        self.assertEqual(publish.evidence, Evidence(frozenset({self.roster, self.notice})))
        self.assertEqual(self.graph.path(publish, self.roster), (*expected, publish.id))
        self.assertEqual(self.graph.path(publish, self.notice), (self.public.id, publish.id))
        self.assertIs(self.graph.get(publish.id), publish)

    def test_union_paths_match_flattened_reference_including_gaps_and_duplicates(self) -> None:
        mixed = self.graph.derive(
            "mixed", (Edge(Kind.DATA, self.private), Edge(Kind.CONTEXT, self.public))
        )
        partial = self.graph.derive(
            "partial", (Edge(Kind.DATA, self.private), Edge(Kind.STATE, self.graph.unknown()))
        )
        nodes = (self.private, self.public, self.graph.unknown(),
                 self.graph.source(replace(self.roster, at_read=Readers.all())), mixed, partial)
        checked = 0
        for size in range(5):
            for parents in product(nodes, repeat=size):
                edges = tuple(Edge(Kind.DATA, node) for node in parents)
                combined = self.graph.derive("combine", edges)
                roots = frozenset(root for node in parents for root in node.evidence.roots)
                expected = Evidence(roots, bool(parents) and all(n.evidence.complete for n in parents))
                self.assertEqual(combined.evidence, expected)
                self.assertEqual(combined.parents, edges)
                for root in roots:
                    paths = [self.graph.path(n, root) for n in parents if root in n.evidence.roots]
                    self.assertEqual(self.graph.path(combined, root),
                                     (*min(paths, key=len), combined.id))
                checked += 1
        self.assertEqual(checked, 1555)

    def test_root_identity_includes_version_and_read_time_rights(self) -> None:
        later = replace(self.roster, version="v2")
        expanded = replace(self.roster, at_read=Readers.all())
        self.assertEqual(self.graph.path(self.private, self.roster), (self.private.id,))
        self.assertEqual(self.graph.path(self.private, later), ())
        self.assertEqual(self.graph.path(self.private, expanded), ())
        refs = {later, expanded, self.roster}
        merged = self.graph.derive("merge", (Edge(Kind.DATA, self.graph.source(r)) for r in refs))
        self.assertEqual(merged.evidence.roots, refs)

    def test_unknown_rights_do_not_erase_a_known_source(self) -> None:
        ref = replace(self.roster, at_read=None)
        root = self.graph.source(ref)
        self.assertEqual(root.evidence, Evidence(frozenset({ref})))
        self.assertEqual(self.graph.path(root, ref), (root.id,))

    def test_missing_context_survives_multiple_joins(self) -> None:
        for gap in (self.graph.unknown(), self.graph.derive("generate", ())):
            with self.subTest(operation=gap.operation):
                self.assertFalse(gap.evidence.complete)
                self.assertEqual(self.graph.path(gap, self.roster), ())
                mixed = self.graph.derive(
                    "mix", [Edge(Kind.DATA, self.public), Edge(Kind.CONTEXT, gap)]
                )
                final = self.graph.derive(
                    "publish", [Edge(Kind.STATE, mixed), Edge(Kind.DATA, self.private)]
                )
                self.assertFalse(final.evidence.complete)
                self.assertEqual(final.evidence.roots, {self.roster, self.notice})

    def test_path_prefers_shorter_witness_then_insertion_order(self) -> None:
        first = self.graph.derive("first", [Edge(Kind.CONTEXT, self.private)])
        second = self.graph.derive("second", [Edge(Kind.DATA, self.private)])
        join = self.graph.derive("join", [Edge(Kind.DATA, second), Edge(Kind.DATA, first)])
        self.assertEqual(self.graph.path(join, self.roster), (self.private.id, second.id, join.id))
        final = self.graph.derive("emit", [Edge(Kind.CONTROL, join), Edge(Kind.DATA, first)])
        self.assertEqual(
            self.graph.path(final, self.roster), (self.private.id, first.id, final.id)
        )

    def test_foreign_nodes_and_copies_cannot_enter_the_graph(self) -> None:
        foreign = Graph().source(self.roster)
        duplicate = replace(self.private)
        forged = replace(self.private, evidence=self.public.evidence)
        with self.assertRaises(KeyError):
            self.graph.get(foreign.id)
        for node in (foreign, duplicate, forged):
            with self.subTest(node=node):
                with self.assertRaises(ValueError):
                    self.graph.derive(
                        "join", [Edge(Kind.DATA, self.public), Edge(Kind.DATA, node)]
                    )
                with self.assertRaises(ValueError):
                    self.graph.path(node, self.roster)
        self.assertIs(self.graph.get(self.private.id), self.private)

    def test_parent_links_are_frozen_snapshots(self) -> None:
        edge = Edge(Kind.DATA, self.private)
        parents = [edge]
        result = self.graph.derive("copy", parents)
        parents.clear()
        self.assertEqual(result.parents, (edge,))
        self.assertRaises(FrozenInstanceError, setattr, edge, "parent", self.public)
        self.assertRaises(FrozenInstanceError, setattr, result, "evidence", self.public.evidence)

    def test_invalid_inputs_are_rejected(self) -> None:
        with self.assertRaises(TypeError):
            self.graph.source(cast(SourceRef, "untrusted"))
        with self.assertRaises(TypeError):
            self.graph.derive("step", [cast(Edge, self.private)])
        with self.assertRaises(TypeError):
            Edge(cast(Kind, "DATA"), self.private)
        with self.assertRaises(TypeError):
            Edge(Kind.DATA, cast(Node, self.private.id))
        for code in ("", "user input", "log\ninjection"):
            with self.assertRaises(ValueError):
                self.graph.derive(code, [])

    def test_deep_chain_has_bounded_repr_and_nonrecursive_traversal(self) -> None:
        current = self.private
        for _ in range(2500):
            current = self.graph.derive("step", [Edge(Kind.CONTROL, current)])
        witness = self.graph.path(current, self.roster)
        self.assertEqual(len(witness), 2501)
        self.assertEqual((witness[0], witness[-1]), (self.private.id, current.id))
        self.assertLess(len(repr(current)), 128)
        self.assertNotIn("organizer", repr(self.private))
        self.assertIn(current, {self.private, current})
        self.assertIsInstance(hash(current.parents[0]), int)
