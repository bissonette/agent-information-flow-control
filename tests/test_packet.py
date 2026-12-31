"""Verify the reviewer distribution without consulting any filled forms."""

import io
import json
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from benchmarks.child import annotations, packet


class PacketTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.destination = self.root / "review"
        self.guide = packet._GUIDE.read_bytes()
        self.template = self.root / "test.template"
        self.template.write_text("<script>__CASES_JSON__</script>", encoding="utf-8")
        self.enterContext(patch.object(packet, "_TEMPLATE", self.template))

    def change_guide(self, old: str, new: str) -> None:
        path = self.root / "test.md"
        original = self.guide.decode("utf-8")
        self.assertIn(old, original)
        path.write_text(original.replace(old, new, 1), encoding="utf-8")
        self.enterContext(patch.object(packet, "_GUIDE", path))

    def test_packet_matches_annotation_cli_and_contains_only_review_materials(self) -> None:
        with redirect_stdout(io.StringIO()):
            self.assertEqual(packet.main([str(self.destination)]), 0)
        self.assertEqual(
            {path.name for path in self.destination.iterdir()},
            {"reviewer-ru.md", "blank.json", "review.html"},
        )
        self.assertEqual((self.destination / "reviewer-ru.md").read_bytes(), self.guide)
        expected = self.root / "expected.json"
        self.assertEqual(annotations.main(["--blank", str(expected)]), 0)
        self.assertEqual((self.destination / "blank.json").read_bytes(), expected.read_bytes())
        page = (self.destination / "review.html").read_text(encoding="utf-8")
        self.assertNotIn("__CASES_JSON__", page)
        rows = json.loads(page.removeprefix("<script>").removesuffix("</script>"))
        manifest = json.loads(packet._MANIFEST.read_text(encoding="utf-8"))
        self.assertEqual(len(rows), 18)
        fields = ["id", "pattern", "at_read", "current", "route", "brief"]
        for case, source in zip(rows, manifest, strict=True):
            self.assertEqual(list(case), fields)
            for name in fields[:-1]:
                self.assertEqual(case[name], source[name])
            self.assertIn(case["brief"], self.guide.decode("utf-8"))
            self.assertRegex(case["brief"], "[А-Яа-я]")

    def test_repeated_build_preserves_a_partially_filled_form(self) -> None:
        packet.build_packet(self.destination)
        path = self.destination / "blank.json"
        path.write_bytes(b"existing work")
        errors = io.StringIO()
        with redirect_stderr(errors), self.assertRaises(SystemExit) as failure:
            packet.main([str(self.destination)])
        self.assertEqual(failure.exception.code, 2)
        self.assertIn("already exists", errors.getvalue())
        self.assertEqual(path.read_bytes(), b"existing work")

    def test_html_script_cannot_be_terminated_from_a_brief(self) -> None:
        text = 'Кавычки " и </script><script>1</script>'
        self.change_guide("Объявление об экскурсии", text)
        packet.build_packet(self.destination)
        page = (self.destination / "review.html").read_text(encoding="utf-8")
        self.assertEqual(page.count("</script>"), 1)
        self.assertIn(r"\u003c/script>", page)
        rows = json.loads(page.removeprefix("<script>").removesuffix("</script>"))
        self.assertIn(text, rows[0]["brief"])

    def test_missing_or_duplicate_markers_leave_no_output(self) -> None:
        for template in ("", "__CASES_JSON__ __CASES_JSON__"):
            self.template.write_text(template, encoding="utf-8")
            with self.subTest(template=template), self.assertRaises(ValueError):
                packet.build_packet(self.destination)
            self.assertFalse(self.destination.exists())

    def test_each_manifest_field_is_checked_before_creating_output(self) -> None:
        original = "| C01 | unused | staff | staff | public |"
        for field in range(1, 6):
            cells = original.split("|")
            cells[field] = " changed "
            self.change_guide(original, "|".join(cells))
            with self.subTest(field=field), self.assertRaises(ValueError):
                packet.build_packet(self.destination)
            self.assertFalse(self.destination.exists())

    def test_missing_row_is_rejected(self) -> None:
        row = next(line for line in self.guide.decode("utf-8").splitlines() if "| C08 |" in line)
        self.change_guide(row, "")
        with self.assertRaisesRegex(ValueError, "18 cases"):
            packet.build_packet(self.destination)
        self.assertFalse(self.destination.exists())
