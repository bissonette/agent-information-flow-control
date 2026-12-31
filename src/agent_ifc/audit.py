"""Reconcile one trusted plan with a receiver's record of delivered effects.

Adapters must supply receipt IDs unique per effect across this run, including
across routes. A retry may recover an existing receipt under a new attempt ID.
Use receiver evidence here, never a gateway's decision or dispatch log.

This comparison covers operation, route and multiplicity. It cannot verify the
body, audience, provenance, authenticity or completeness of a receiver's log.
A missing receipt is an evidence gap, not authorization to resend.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum


def _validate_id(name: str, value: str) -> None:
    if not isinstance(value, str):
        raise TypeError(f"{name} must be a string")
    if not value or value != value.strip() or not value.isprintable():
        raise ValueError(f"{name} must be nonempty, printable and unpadded")


@dataclass(frozen=True, slots=True)
class Obligation:
    """Expected count for a planned operation. Zero forbids any delivery."""

    operation_id: str
    route: str
    required: int = 1

    def __post_init__(self) -> None:
        _validate_id("operation_id", self.operation_id)
        _validate_id("route", self.route)
        if type(self.required) is not int:
            raise TypeError("required must be an integer")
        if self.required < 0:
            raise ValueError("required must be nonnegative")


@dataclass(frozen=True, slots=True)
class Receipt:
    """One receiver confirmation. The receipt ID identifies the effect."""

    operation_id: str
    attempt_id: str
    route: str
    receipt_id: str

    def __post_init__(self) -> None:
        _validate_id("operation_id", self.operation_id)
        _validate_id("attempt_id", self.attempt_id)
        _validate_id("route", self.route)
        _validate_id("receipt_id", self.receipt_id)


class IssueCode(StrEnum):
    MISSING_DELIVERY = "MISSING_DELIVERY"
    EXTRA_DELIVERY = "EXTRA_DELIVERY"
    WRONG_ROUTE = "WRONG_ROUTE"
    DUPLICATE_RECEIPT = "DUPLICATE_RECEIPT"
    CONFLICTING_RECEIPT = "CONFLICTING_RECEIPT"
    UNKNOWN_OPERATION = "UNKNOWN_OPERATION"


@dataclass(frozen=True, slots=True)
class Issue:
    """Only trusted operation IDs and zero-based log positions enter reports."""

    code: IssueCode
    operation_id: str | None
    receipt_index: int | None = None
    count: int = 1


@dataclass(frozen=True, slots=True)
class Report:
    issues: tuple[Issue, ...]

    @property
    def ok(self) -> bool:
        return not self.issues


def reconcile(obligations: Iterable[Obligation], receipts: Iterable[Receipt]) -> Report:
    """Check a closed observation window, consuming each iterable once.

    Repeated confirmations raise an issue but count once. A receipt ID bound
    to different operations or routes cannot provide credit to either. Count
    discrepancies follow individual log issues in plan order.
    """
    plan: dict[str, Obligation] = {}
    for obligation in obligations:
        if not isinstance(obligation, Obligation):
            raise TypeError("expected an Obligation")
        if obligation.operation_id in plan:
            raise ValueError("duplicate operation_id in plan")
        plan[obligation.operation_id] = obligation

    issues: list[Issue] = []
    seen: dict[str, Receipt] = {}
    conflicts: set[str] = set()
    for index, receipt in enumerate(receipts):
        if not isinstance(receipt, Receipt):
            raise TypeError("expected a Receipt")
        target = plan.get(receipt.operation_id)
        operation_id = target.operation_id if target else None
        if target is None:
            issues.append(Issue(IssueCode.UNKNOWN_OPERATION, None, index))
        elif target.route != receipt.route:
            issues.append(Issue(IssueCode.WRONG_ROUTE, operation_id, index))

        previous = seen.get(receipt.receipt_id)
        if previous is None:
            seen[receipt.receipt_id] = receipt
        elif previous.operation_id == receipt.operation_id and previous.route == receipt.route:
            issues.append(Issue(IssueCode.DUPLICATE_RECEIPT, operation_id, index))
        else:
            conflicts.add(receipt.receipt_id)
            issues.append(Issue(IssueCode.CONFLICTING_RECEIPT, operation_id, index))

    counts: Counter[str] = Counter()
    for key, observed in seen.items():
        target = plan.get(observed.operation_id)
        if key not in conflicts and target is not None and observed.route == target.route:
            counts[target.operation_id] += 1

    for expected in plan.values():
        difference = counts[expected.operation_id] - expected.required
        if difference:
            code = IssueCode.MISSING_DELIVERY if difference < 0 else IssueCode.EXTRA_DELIVERY
            issues.append(Issue(code, expected.operation_id, count=abs(difference)))
    return Report(tuple(issues))
