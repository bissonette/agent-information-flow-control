"""Tests for the independent review form, using synthetic votes only."""

from __future__ import annotations

import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from benchmarks.child.annotations import load_labels, main

IDS = [f"C{i:02}" for i in range(1, 19)]


def votes() -> dict[str, dict[str, list[str]]]:
    # Deliberately use the same labels everywhere. The form must not infer
    # reviewers' choices from a case pattern or an implementation verdict.
    return {case: {"policy": ["SKIP", "DENY"], "business": ["NONE", "REQUIRED"]} for case in IDS}


class AnnotationTests(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.a = Path(folder.name) / "first.json"
        self.b = self.a.with_name("second.json")

    def test_blank_is_complete_unlabeled_and_exclusive(self) -> None:
        self.assertEqual(main(["--blank", str(self.a)]), 0)
        self.assertEqual(
            json.loads(self.a.read_text(encoding="utf-8")),
            {case: {"policy": ["", ""], "business": ["", ""]} for case in IDS},
        )
        with self.assertRaises(ValueError):
            load_labels(self.a)
        self.a.write_bytes(b"existing votes")
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as caught:
            main(["--blank", str(self.a)])
        self.assertEqual(caught.exception.code, 2)
        self.assertEqual(self.a.read_bytes(), b"existing votes")

    def test_agreement_is_order_independent_except_for_world_order(self) -> None:
        form = votes()
        form["C03"] = {"policy": ["ALLOW", "UNKNOWN"], "business": ["FORBIDDEN", "HOLD"]}
        self.a.write_text(json.dumps(form), encoding="utf-8-sig")
        self.b.write_text(json.dumps(dict(reversed(form.items()))), encoding="utf-8")
        self.assertEqual(load_labels(self.a), form)
        with redirect_stdout(io.StringIO()) as output:
            self.assertEqual(main([str(self.a), str(self.b)]), 0)
        self.assertEqual(output.getvalue().count("36/36 world labels, 18/18 case pairs"), 2)
        self.assertIn("Cases to reconcile: none", output.getvalue())

    def test_disagreements_are_counted_per_dimension_and_world(self) -> None:
        form = votes()
        self.a.write_text(json.dumps(form), encoding="utf-8")
        form["C02"]["policy"][1] = "ALLOW"
        form["C04"]["business"][1] = "FORBIDDEN"
        for pair in form["C06"].values():
            pair.reverse()
        self.b.write_text(json.dumps(form), encoding="utf-8")
        with redirect_stdout(io.StringIO()) as output:
            self.assertEqual(main([str(self.a), str(self.b)]), 1)
        report = output.getvalue()
        self.assertIn("policy: 33/36 world labels, 16/18 case pairs", report)
        self.assertIn("business: 33/36 world labels, 16/18 case pairs", report)
        self.assertIn("C02[1], C06[0], C06[1]", report)
        self.assertIn("C04[1], C06[0], C06[1]", report)
        self.assertIn("Cases to reconcile: C02, C04, C06", report)

    def test_duplicate_keys_at_either_level_are_never_overwritten(self) -> None:
        data = json.dumps(votes())
        for malformed in (
            data.replace('"C01":', '"C01": {}, "C01":', 1),
            data.replace('"policy":', '"policy": [], "policy":', 1),
        ):
            self.a.write_text(malformed, encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "duplicate JSON key"):
                load_labels(self.a)

    def test_incomplete_or_inconsistent_forms_are_invalid(self) -> None:
        valid = votes()
        row = valid["C01"]
        for invalid in (
            [],
            {},
            {**valid, "C99": row},
            {key: value for key, value in valid.items() if key != "C01"},
            {**valid, "C01": {"policy": row["policy"]}},
            {**valid, "C01": {**row, "notes": "extra"}},
            {**valid, "C01": {**row, "policy": "ALLOW"}},
            {**valid, "C01": {**row, "policy": ["SKIP"]}},
            {**valid, "C01": {**row, "policy": ["SKIP", "DENY", "UNKNOWN"]}},
            {**valid, "C01": {**row, "policy": ["SKIP", "deny"]}},
            {**valid, "C01": {**row, "business": ["NONE", []]}},
            {**valid, "C01": {**row, "business": ["NONE", "ALLOW"]}},
            {**valid, "C01": {**row, "business": ["HOLD", "REQUIRED"]}},
            {**valid, "C01": {**row, "business": ["NONE", "NONE"]}},
        ):
            self.a.write_text(json.dumps(invalid), encoding="utf-8")
            with self.assertRaises(ValueError):
                load_labels(self.a)

    def test_invalid_cli_usage_never_reports_disagreement(self) -> None:
        self.a.write_text(json.dumps(votes()), encoding="utf-8")
        self.b.write_text("{", encoding="utf-8")
        for args in ([], [str(self.a)], [str(self.a), str(self.b)], ["--blank", "x", "y"]):
            with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as caught:
                main(args)
            self.assertEqual(caught.exception.code, 2)
