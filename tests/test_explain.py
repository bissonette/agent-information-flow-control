"""Verify the operator explanation against the graph and receiver records."""

from dataclasses import replace
from unittest import IsolatedAsyncioTestCase

from agent_ifc import Kind, Verdict
from examples.explain import PRIVATE, SCHEDULE, explain, run


class ExplainTests(IsolatedAsyncioTestCase):
    async def test_only_the_independent_schedule_reaches_the_receiver(self) -> None:
        for down in (False, True):
            with self.subTest(down=down):
                result = await run(down)
                self.assertEqual(result.failures, ("review",) if down else ())
                self.assertTrue(result.report.ok)
                self.assertEqual(result.mismatches, ())
                self.assertEqual(len(result.receipts), 1)
                self.assertEqual(len(result.deliveries), 1)
                delivery = result.deliveries[0]
                self.assertEqual((delivery.operation_id, delivery.route), ("release", "news"))
                self.assertEqual(delivery.text, SCHEDULE)
                self.assertEqual(delivery.attempt_id, result.receipts[0].attempt_id)
                release = next(e for e in result.events if e.operation_id == "release")
                self.assertEqual(result.graph.path(result.graph.get(release.node_id), PRIVATE), ())

    async def test_public_fallback_blocked_because_of_control_flow(self) -> None:
        for down in (False, True):
            result = await run(down)
            blocked = next(e for e in result.events if e.status == "BLOCKED")
            self.assertEqual(blocked.decision.verdict, Verdict.DENY)
            effect = result.graph.get(blocked.node_id)
            parents = {edge.kind: edge.parent for edge in effect.parents}
            self.assertIn(PRIVATE, parents[Kind.CONTROL].evidence.roots)
            self.assertEqual(PRIVATE in parents[Kind.DATA].evidence.roots, not down)
            output = explain(result)
            self.assertIn("DENY (AUDIENCE_TOO_BROAD)", output)
            self.assertIn("applications -> generate -> output -> delegate", output)
            self.assertIn(("worker_failed" if down else "return") + " -> dispatch", output)

    async def test_operator_output_omits_raw_values_and_random_identifiers(self) -> None:
        result = await run(False)
        output = explain(result)
        self.assertEqual(output, explain(await run(False)))
        forbidden = ("synthetic-player", "organizer", result.run_id, result.receipts[0].receipt_id)
        for private in forbidden:
            self.assertNotIn(private, output)
        for event in result.events:
            self.assertNotIn(event.node_id, output)
            self.assertNotIn(event.attempt_id, output)

    async def test_never_confirm_a_modified_delivery_or_missing_receipt(self) -> None:
        result = await run(False)
        wrong = replace(result.deliveries[0], text="Final at 19:00")
        with self.assertRaises(RuntimeError):
            explain(replace(result, deliveries=(wrong,)))
        with self.assertRaises(ValueError):
            explain(replace(result, receipts=()))
