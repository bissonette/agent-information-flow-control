"""Reconciliation exercises independent receiver evidence after a run."""

import unittest
from dataclasses import FrozenInstanceError, replace
from typing import cast

from agent_ifc.audit import Issue, IssueCode, Obligation, Receipt, reconcile


class ReconciliationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.plan = Obligation("publish", "news")
        self.receipt = Receipt("publish", "try-1", "news", "id-1")

    def test_exact_delivery_in_any_order_from_single_pass_iterators(self) -> None:
        plan = (self.plan, Obligation("review", "staff", required=2))
        observations = (
            Receipt("review", "try-2", "staff", "id-2"),
            self.receipt,
            Receipt("review", "try-3", "staff", "id-3"),
        )
        report = reconcile(iter(plan), reversed(observations))
        self.assertTrue(report.ok)
        self.assertEqual(report.issues, ())
        self.assertTrue(reconcile([], []).ok)

    def test_cancelled_before_dispatch_is_detected_without_a_gateway_log(self) -> None:
        report = reconcile([self.plan], [])
        self.assertFalse(report.ok)
        self.assertEqual(report.issues, (Issue(IssueCode.MISSING_DELIVERY, "publish"),))

    def test_missing_and_excess_counts_do_not_cancel_out(self) -> None:
        plan = [replace(self.plan, required=3), Obligation("review", "staff", 0)]
        receipts = [self.receipt, Receipt("review", "try-2", "staff", "id-2")]
        self.assertEqual(
            reconcile(plan, receipts).issues,
            (
                Issue(IssueCode.MISSING_DELIVERY, "publish", count=2),
                Issue(IssueCode.EXTRA_DELIVERY, "review"),
            ),
        )

    def test_second_effect_on_the_same_attempt_counts_as_extra(self) -> None:
        receipts = [self.receipt, replace(self.receipt, receipt_id="id-2")]
        self.assertEqual(
            reconcile([self.plan], receipts).issues,
            (Issue(IssueCode.EXTRA_DELIVERY, "publish"),),
        )

    def test_repeated_confirmation_never_counts_as_an_extra_delivery(self) -> None:
        for attempt in ("try-1", "retry"):
            with self.subTest(attempt=attempt):
                receipts = [self.receipt, replace(self.receipt, attempt_id=attempt)]
                report = reconcile([self.plan], receipts)
                self.assertFalse(report.ok)
                duplicate = Issue(IssueCode.DUPLICATE_RECEIPT, "publish", 1)
                self.assertEqual(report.issues, (duplicate,))
                twice = replace(self.plan, required=2)
                self.assertEqual(
                    reconcile([twice], receipts).issues,
                    (duplicate, Issue(IssueCode.MISSING_DELIVERY, "publish")),
                )

    def test_wrong_recipient_does_not_fulfil_the_obligation(self) -> None:
        receipts = [replace(self.receipt, route="staff")]
        self.assertEqual(
            reconcile([self.plan], receipts).issues,
            (
                Issue(IssueCode.WRONG_ROUTE, "publish", 0),
                Issue(IssueCode.MISSING_DELIVERY, "publish"),
            ),
        )

    def test_receipt_collision_removes_credit_regardless_of_order(self) -> None:
        plan = [self.plan, Obligation("review", "news")]
        other = replace(self.receipt, operation_id="review")
        for pair in ((self.receipt, other), (other, self.receipt)):
            with self.subTest(pair=pair):
                self.assertEqual(
                    reconcile(plan, pair).issues,
                    (
                        Issue(IssueCode.CONFLICTING_RECEIPT, pair[1].operation_id, 1),
                        Issue(IssueCode.MISSING_DELIVERY, "publish"),
                        Issue(IssueCode.MISSING_DELIVERY, "review"),
                    ),
                )

    def test_receipt_collision_on_two_routes(self) -> None:
        receipts = [self.receipt, replace(self.receipt, route="staff")]
        self.assertEqual(
            reconcile([self.plan], receipts).issues,
            (
                Issue(IssueCode.WRONG_ROUTE, "publish", 1),
                Issue(IssueCode.CONFLICTING_RECEIPT, "publish", 1),
                Issue(IssueCode.MISSING_DELIVERY, "publish"),
            ),
        )

    def test_unknown_operation_does_not_echo_untrusted_metadata(self) -> None:
        unknown = Receipt("private-op", "private-try", "private-route", "private-id")
        report = reconcile([self.plan], [self.receipt, unknown])
        self.assertEqual(report.issues, (Issue(IssueCode.UNKNOWN_OPERATION, None, 1),))
        self.assertNotIn("private", repr(report))

    def test_duplicate_plan_entries_are_ambiguous(self) -> None:
        for route in ("news", "staff"):
            with self.subTest(route=route), self.assertRaises(ValueError):
                reconcile([self.plan, replace(self.plan, route=route)], [])

    def test_invalid_identifiers_are_rejected_without_echoing_values(self) -> None:
        for invalid in ("", " ", " padded", "padded ", "a\nb", "a\0b", "a\tb"):
            for index in range(4):
                fields = ["op", "attempt", "route", "receipt"]
                fields[index] = invalid
                with self.subTest(index=index, invalid=invalid), self.assertRaises(ValueError):
                    Receipt(*fields)
            with self.assertRaises(ValueError):
                Obligation(invalid, "route")
            with self.assertRaises(ValueError):
                Obligation("op", invalid)
        with self.assertRaises(TypeError):
            replace(self.receipt, receipt_id=cast(str, None))
        with self.assertRaisesRegex(ValueError, "^route must be nonempty, printable and unpadded$"):
            Obligation("op", "confidential\nroute")

    def test_required_is_a_nonnegative_integer(self) -> None:
        self.assertTrue(reconcile([replace(self.plan, required=0)], []).ok)
        with self.assertRaises(ValueError):
            replace(self.plan, required=-1)
        invalid: tuple[object, ...] = (False, True, 1.0, "1", None)
        for value in invalid:
            with self.subTest(value=value), self.assertRaises(TypeError):
                Obligation("op", "route", cast(int, value))

    def test_invalid_records_are_rejected(self) -> None:
        with self.assertRaises(TypeError):
            reconcile([cast(Obligation, self.receipt)], [])
        with self.assertRaises(TypeError):
            reconcile([], [cast(Receipt, self.plan)])

    def test_immutable_records(self) -> None:
        for record, field in ((self.plan, "route"), (self.receipt, "receipt_id")):
            with self.subTest(field=field), self.assertRaises(FrozenInstanceError):
                setattr(record, field, "changed")
