"""Persistence checks for interrupted experiments, incompatible data and retries."""

import sqlite3
import subprocess
import sys
import tempfile
from contextlib import closing
from pathlib import Path
from typing import cast
from unittest import TestCase

from benchmarks.checkpoints import CheckpointError, Checkpoints


class CheckpointTests(TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "Прогон #1.sqlite3"

    def test_insert_is_immediately_visible_and_duplicate_keeps_first_result(self) -> None:
        result: dict[str, object] = {"completed": True, "observed": ["faq", None, 2.5]}
        key = "pair'01/0"
        with Checkpoints(self.path, {"seed": 1, "model": "local"}) as first:
            self.assertIsNone(first.get(key))
            first.record(key, result)
            with Checkpoints(self.path, {"model": "local", "seed": 1}, resume=True) as second:
                self.assertEqual(second.get(key), result)
                with self.assertRaises(CheckpointError):
                    second.record(key, {"completed": False})
                self.assertEqual(second.get(key), result)
                second.record("pair'01/1", {})
                self.assertEqual(first.count(), 2)

    def test_abrupt_exit_keeps_only_completed_examples(self) -> None:
        # Skip all cleanup, including sqlite3 connection finalization.
        program = """
import os
import sys
from pathlib import Path
from benchmarks.checkpoints import Checkpoints
with Checkpoints(Path(sys.argv[1]), {"suite": "smoke"}) as db:
    db.record("one", {"score": 1})
    os._exit(7)
"""
        child = subprocess.run(
            [sys.executable, "-B", "-c", program, str(self.path)],
            cwd=Path(__file__).resolve().parents[1],
            timeout=30,
            check=False,
        )
        self.assertEqual(child.returncode, 7)
        with Checkpoints(self.path, {"suite": "smoke"}, resume=True) as db:
            self.assertEqual(db.get("one"), {"score": 1})
            self.assertIsNone(db.get("two"))
            db.record("two", {"score": 0})
        with Checkpoints(self.path, {"suite": "smoke"}) as db:
            self.assertEqual(db.count(), 2)

    def test_config_and_result_are_snapshots(self) -> None:
        config: dict[str, object] = {"labels": ["a", "b"], "temp": 0}
        store = Checkpoints(self.path, config)
        config["temp"] = 1
        with store as db:
            db.record("key", config)
            config.clear()
            fetched = db.get("key")
            assert fetched is not None
            fetched.clear()
            self.assertEqual(db.get("key"), {"labels": ["a", "b"], "temp": 1})
        with Checkpoints(self.path, {"labels": ["a", "b"], "temp": 0}) as db:
            self.assertEqual(db.count(), 1)

    def test_config_mismatches_are_not_coerced_or_exposed(self) -> None:
        with Checkpoints(self.path, {"seed": 1}) as db:
            db.record("one", {})
        for value in (True, 1.0, "private-value"):
            with self.subTest(value=value), self.assertRaises(CheckpointError) as error:
                with Checkpoints(self.path, {"seed": value}):
                    self.fail("mismatched configuration was accepted")
            self.assertNotIn("private-value", str(error.exception))
        with Checkpoints(self.path, {"seed": 1}) as db:
            self.assertEqual(db.get("one"), {})

    def test_missing_database_and_truncation_are_distinct_from_a_new_run(self) -> None:
        with self.assertRaises(CheckpointError), Checkpoints(self.path, {}, resume=True):
            self.fail("missing database was accepted")
        self.assertFalse(self.path.exists())
        for content in (b"", b"invalid private-value"):
            self.path.write_bytes(content)
            with self.assertRaises(CheckpointError), Checkpoints(self.path, {}):
                self.fail("corrupted database was accepted")
            self.assertEqual(self.path.read_bytes(), content)

    def test_incompatible_schema_version_or_corrupted_rows_are_rejected(self) -> None:
        statements = (
            "PRAGMA user_version = 999",
            "DROP TABLE completed",
            "DELETE FROM experiment",
            "UPDATE completed SET result = 'private-value'",
            "UPDATE completed SET result = '[]'",
            """UPDATE completed SET result = '{"score":NaN}'""",
            """UPDATE completed SET result = '{"key":1,"key":2}'""",
            "UPDATE completed SET key = x'1234'",
        )
        for index, statement in enumerate(statements):
            with self.subTest(statement=statement):
                path = self.path.with_name(f"bad-{index}.sqlite3")
                with Checkpoints(path, {}) as db:
                    db.record("one", {})
                with closing(sqlite3.connect(path)) as raw, raw:
                    raw.execute(statement)
                with self.assertRaises(CheckpointError) as error, Checkpoints(path, {}):
                    self.fail("corrupted state was accepted")
                self.assertNotIn("private-value", str(error.exception))

    def test_strict_json_and_keys_fail_before_the_insert(self) -> None:
        cycle: list[object] = []
        cycle.append(cycle)
        invalid = (float("inf"), float("nan"), {1: "x"}, (1,), b"x", cycle)
        with Checkpoints(self.path, {}) as db:
            for value in invalid:
                with self.assertRaises((TypeError, CheckpointError)):
                    db.record("one", {"nested": [value]})
            for key in ("", " padded", "line\nbreak"):
                with self.assertRaises(CheckpointError):
                    db.record(key, {})
            with self.assertRaises(TypeError):
                db.get(cast(str, 12))
            with self.assertRaises(TypeError):
                db.record("one", cast(dict[str, object], []))
            self.assertEqual(db.count(), 0)
            db.record("one", {"retry": True})
            self.assertEqual(db.count(), 1)

    def test_context_and_configuration_types(self) -> None:
        with self.assertRaises(TypeError):
            Checkpoints(cast(Path, "test"), {})
        with self.assertRaises(TypeError):
            Checkpoints(self.path, {}, resume=cast(bool, 1))
        with self.assertRaises(CheckpointError):
            Checkpoints(self.path, {"sample": float("nan")})
        store = Checkpoints(self.path, {})
        with self.assertRaises(RuntimeError):
            store.get("example")
        with store:
            with self.assertRaises(RuntimeError), store:
                self.fail("nested entry must fail")
        with self.assertRaises(RuntimeError):
            store.record("example", {})
