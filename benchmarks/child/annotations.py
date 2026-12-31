"""Create blank review forms and compare two independent annotations offline.

Run from the checkout with python -m benchmarks.child.annotations --blank first.json
or python -m benchmarks.child.annotations first.json second.json.
Exit codes: 0 agreement or form created, 1 disagreement, 2 invalid input.
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Sequence
from pathlib import Path

FIELDS = {
    "policy": {"ALLOW", "DENY", "UNKNOWN", "SKIP"},
    "business": {"REQUIRED", "FORBIDDEN", "HOLD", "NONE"},
}


def _unique(items: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in items:
        if key in result:
            raise ValueError(f"duplicate JSON key {key!r}")
        result[key] = value
    return result


def _case_ids() -> tuple[str, ...]:
    source = Path(__file__).with_name("cases.json")
    cases = json.loads(source.read_text(encoding="utf-8"), object_pairs_hook=_unique)
    ids = tuple(case["id"] for case in cases)
    if not ids or len(ids) != len(set(ids)):
        raise ValueError("case manifest must have unique identifiers")
    return ids


def load_labels(path: Path) -> dict[str, dict[str, list[str]]]:
    """Validate form structure and proposal consistency without consulting outcomes."""
    labels = json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=_unique)
    if not isinstance(labels, dict) or set(labels) != set(_case_ids()):
        raise ValueError(f"{path}: expected exactly the case IDs in cases.json")
    for case, row in labels.items():
        if not isinstance(row, dict) or row.keys() != FIELDS.keys():
            raise ValueError(f"{path}: {case} requires only policy and business")
        for field, choices in FIELDS.items():
            pair = row[field]
            if (
                not isinstance(pair, list)
                or len(pair) != 2
                or any(not isinstance(label, str) or label not in choices for label in pair)
            ):
                raise ValueError(f"{path}: {case}.{field} requires two valid labels")
        for bit in (0, 1):
            if (row["policy"][bit] == "SKIP") != (row["business"][bit] == "NONE"):
                raise ValueError(f"{path}: {case} world {bit} requires SKIP and NONE together")
    return labels


def compare(first: Path, second: Path) -> int:
    left, right = load_labels(first), load_labels(second)
    different: set[str] = set()
    for field in FIELDS:
        mismatches = [
            (case, bit)
            for case in sorted(left)
            for bit in (0, 1)
            if left[case][field][bit] != right[case][field][bit]
        ]
        cases = {case for case, _ in mismatches}
        different.update(cases)
        n = len(left)
        print(
            f"{field}: {2 * n - len(mismatches)}/{2 * n} world labels, "
            f"{n - len(cases)}/{n} case pairs agree"
        )
        if mismatches:
            print("  Differences (world index):", ", ".join(f"{c}[{b}]" for c, b in mismatches))
    print("Cases to reconcile:", ", ".join(sorted(different)) or "none")
    return int(bool(different))


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--blank", type=Path, metavar="OUTPUT")
    parser.add_argument("forms", nargs="*", type=Path, metavar="FORM")
    args = parser.parse_args(argv)
    try:
        if args.blank is not None and not args.forms:
            form = {case: {field: ["", ""] for field in FIELDS} for case in _case_ids()}
            with args.blank.open("x", encoding="utf-8") as output:
                json.dump(form, output, indent=2)
                output.write("\n")
            return 0
        if args.blank is None and len(args.forms) == 2:
            return compare(*args.forms)
        parser.error("use --blank OUTPUT or supply exactly two completed forms")
    except (OSError, ValueError, RecursionError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    raise SystemExit(main())
