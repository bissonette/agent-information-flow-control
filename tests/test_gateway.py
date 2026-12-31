"""Check before use, receipt binding and bounded retry behavior."""

import unittest
from collections.abc import Callable
from dataclasses import replace

from agent_ifc import (
    Delivery,
    Document,
    Job,
    JobSpec,
    MemoryReceiver,
    NotDelivered,
    Plan,
    Readers,
    Route,
    Runtime,
    Verdict,
)

STAFF = Readers.of("author", "editor")
PLAN = Plan((JobSpec("send", "start", ("draft",), "send", "out", "worker"),))


async def send(job: Job) -> None:
    await job.dispatch(job.input("draft"))


def app(receiver: MemoryReceiver) -> Runtime:
    return Runtime(
        {"start": Document("begin", "1", Readers.all()), "draft": Document("draft", "2", STAFF)},
        {"out": Route(STAFF)}, {"send": send}, receiver=receiver,
    )


class GatewayTests(unittest.IsolatedAsyncioTestCase):
    async def test_check_again_at_commit(self) -> None:
        class LateRevocation(MemoryReceiver):
            def accept(self, effect: Delivery, permit: Callable[[], bool]) -> None:
                runtime.set_rights("draft", "2", Readers.of("author"))
                super().accept(effect, permit)

        runtime = app(LateRevocation())
        result = await runtime.run(PLAN)
        self.assertEqual(result.decisions[0].verdict, Verdict.DENY)
        self.assertFalse(result.deliveries)
        self.assertFalse(result.ok)

    async def test_route_changed_to_another_permitted_audience(self) -> None:
        class Changed(MemoryReceiver):
            def accept(self, effect: Delivery, permit: Callable[[], bool]) -> None:
                runtime.set_route("out", Route(Readers.of("author")))
                super().accept(effect, permit)

        runtime = app(Changed())
        result = await runtime.run(PLAN)
        self.assertEqual(result.decisions[0].reasons, ("ROUTE_CHANGED",))
        self.assertFalse(result.deliveries)

    async def test_bounded_retry_with_new_attempt(self) -> None:
        attempts: list[str] = []

        class Flaky(MemoryReceiver):
            def accept(self, effect: Delivery, permit: Callable[[], bool]) -> None:
                attempts.append(effect.attempt_id)
                if len(attempts) == 1:
                    raise NotDelivered
                super().accept(effect, permit)

        result = await app(Flaky()).run(PLAN)
        self.assertTrue(result.ok)
        self.assertEqual(len(set(attempts)), 2)
        self.assertEqual(len(result.receipts), 1)
        self.assertEqual(result.receipts[0].attempt_id, attempts[1])

    async def test_retry_requires_fresh_authorization(self) -> None:
        class Revoked(MemoryReceiver):
            def accept(self, effect: Delivery, permit: Callable[[], bool]) -> None:
                runtime.set_route("out", Route(STAFF, authorized=False))
                raise NotDelivered

        runtime = app(Revoked())
        result = await runtime.run(PLAN)
        self.assertEqual(result.decisions[0].verdict, Verdict.DENY)
        self.assertFalse(result.receipts)

    async def test_after_ambiguous_timeout_only_receiver_can_confirm(self) -> None:
        calls: list[str] = []

        class LostReply(MemoryReceiver):
            def accept(self, effect: Delivery, permit: Callable[[], bool]) -> None:
                calls.append(effect.attempt_id)
                super().accept(effect, permit)
                raise TimeoutError("raw service details")

        result = await app(LostReply()).run(PLAN)
        self.assertTrue(result.report.ok)
        self.assertFalse(result.ok)
        self.assertEqual(len(calls), 1)
        self.assertEqual(result.failures, ("send",))
        self.assertNotIn("raw service details", repr(result))
        self.assertEqual(result.events[-1].status, "UNCONFIRMED")

    async def test_transport_cannot_replay_permit_after_return(self) -> None:
        held: list[Callable[[], bool]] = []

        class Deferred(MemoryReceiver):
            def accept(self, effect: Delivery, permit: Callable[[], bool]) -> None:
                held.append(permit)

        result = await app(Deferred()).run(PLAN)
        self.assertFalse(result.ok)
        with self.assertRaises(RuntimeError):
            held[0]()

    async def test_receiver_body_is_compared_to_prepared_effect(self) -> None:
        class Broken(MemoryReceiver):
            def accept(self, effect: Delivery, permit: Callable[[], bool]) -> None:
                super().accept(replace(effect, text="unexpected"), permit)

        result = await app(Broken()).run(PLAN)
        self.assertTrue(result.report.ok)
        self.assertEqual(result.mismatches, ("send",))
        self.assertFalse(result.ok)

    async def test_unknown_audience_never_reaches_transport(self) -> None:
        class ShouldNotRun(MemoryReceiver):
            def accept(self, effect: Delivery, permit: Callable[[], bool]) -> None:
                raise AssertionError("transport was called")

        runtime = app(ShouldNotRun())
        runtime.set_route("out", Route(None))
        result = await runtime.run(PLAN)
        self.assertFalse(result.failures)
        self.assertEqual(result.decisions[0].verdict, Verdict.UNKNOWN)
        self.assertFalse(result.deliveries)
