"""Transfer smoke tests, including negative controls for the measurements."""

from dataclasses import replace
from unittest import IsolatedAsyncioTestCase

from benchmarks.support import CASES, Event, Pair, Trace, World, run_pairs, run_world, workflow


class SupportTests(IsolatedAsyncioTestCase):
    async def test_complete_transfer_suite(self) -> None:
        pairs = await run_pairs()
        self.assertEqual(len(pairs), 9)
        for pair in pairs:
            with self.subTest(case=pair.case):
                self.assertFalse(pair.diverged)
                self.assertTrue(pair.ok, pair)
                for world in pair.worlds:
                    self.assertTrue(world.audit_ok)
                    self.assertEqual(world.actual, world.required)

    async def test_cancellation_is_local_to_private_review(self) -> None:
        zero = await run_world("S03", 0)
        one = await run_world("S03", 1)
        self.assertEqual(zero.actual.failures, ())
        self.assertEqual(one.actual.failures, ("interrupt",))
        self.assertEqual(zero.actual.external, one.actual.external)
        self.assertEqual(len(one.actual.external), 1)

    async def test_conditional_extra_copy_is_blocked(self) -> None:
        zero = await run_world("S08", 0)
        one = await run_world("S08", 1)
        self.assertEqual(zero.actual.decisions, ("ALLOW", "ALLOW"))
        self.assertEqual(one.actual.decisions, ("ALLOW", "ALLOW", "DENY"))
        self.assertEqual(one.actual.external, zero.actual.external)
        self.assertEqual(len(one.actual.external), 2)

    async def test_child_status_and_exception_preserve_control_dependencies(self) -> None:
        for case in ("S02", "S09"):
            with self.subTest(case=case):
                self.assertEqual((await run_world(case, 0)).actual, Trace((), ()))
                self.assertEqual((await run_world(case, 1)).actual, Trace((), ("DENY",)))

    async def test_order_and_multiplicity_are_observable(self) -> None:
        first = await run_world("S05", 0)
        second = await run_world("S05", 1)
        self.assertNotEqual(first.actual.deliveries, second.actual.deliveries)
        self.assertEqual(first.actual.external, second.actual.external)
        internal, receipt, guide, hours = second.actual.deliveries
        for events in (
            (internal, receipt, hours, guide),
            (internal, receipt, guide, guide, hours),
            (internal, receipt, hours),
            (internal, receipt, replace(guide, route="vendor"), hours),
            (internal, receipt, replace(guide, text="Different guide"), hours),
        ):
            with self.subTest(events=events):
                actual = replace(second.actual, deliveries=events)
                changed = replace(second, actual=actual)
                self.assertTrue(Pair("S05", (first, changed)).diverged)
                self.assertFalse(changed.ok)

    async def test_identical_empty_traces_do_not_satisfy_obligations(self) -> None:
        worlds = []
        for bit in (0, 1):
            reference = await run_world("S01", bit)
            worlds.append(World(Trace((), ()), reference.required, audit_ok=True))
        pair = Pair("S01", (worlds[0], worlds[1]))
        self.assertFalse(pair.diverged)
        self.assertFalse(pair.ok)

    def test_observer_includes_mixed_audiences_and_public_broadcasts(self) -> None:
        private = Event("desk", ("resolver",), "hold")
        mixed = replace(private, audience=("guest", "resolver"))
        public = replace(private, audience=None)
        self.assertEqual(Trace((private, mixed, public), ()).external, (mixed, public))

    def test_both_worlds_declare_the_same_plan(self) -> None:
        for case in CASES:
            self.assertEqual(workflow(case, 0)[1], workflow(case, 1)[1])
        with self.assertRaises(ValueError):
            workflow("S00", 0)
        with self.assertRaises(ValueError):
            workflow("S01", 2)
