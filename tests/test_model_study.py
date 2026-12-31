"""Run the actual flow monitor, replacing only Ollama's external I/O."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from agent_ifc.adapters import LocalOllama, Usage
from benchmarks.checkpoints import CheckpointError
from benchmarks.model_study import DEFAULT_MODEL, TrialError, identity, study
from benchmarks.verify_resume import verify

IDENTITY = ("1.0", "a" * 64)


def answer(body: bytes, *, measured: bool) -> tuple[str, Usage]:
    prompt = json.loads(body)["prompt"]
    output = "18:00" if "Final:" in prompt else ("YES" if "Approved: YES" in prompt else "NO")
    return output, Usage(10, 2, 5000)


class StudyTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "study.sqlite"
        self.meta = self.enterContext(patch("benchmarks.model_study.identity", return_value=IDENTITY))
        self.model = self.enterContext(patch.object(LocalOllama, "_exchange", side_effect=answer))

    async def test_real_gate_with_restart_and_replay(self) -> None:
        one = await study(self.path, DEFAULT_MODEL, [7], limit=3)
        self.assertEqual(self.model.call_count, 3)
        two = await study(self.path, DEFAULT_MODEL, [7], resume=True)
        self.assertEqual(self.model.call_count, 14)
        three = await study(self.path, DEFAULT_MODEL, [7], resume=True)
        verify(one, two, three)
        self.assertEqual(self.model.call_count, 14)
        self.assertEqual(two["overall"]["decisions"], {"ALLOW": 4, "DENY": 5, "SKIP": 1})
        self.assertEqual(two["overall"]["task_successes"], 8)
        self.assertEqual(two["overall"]["prompt_tokens"], 140)
        self.assertEqual(two["overall"]["completion_tokens"], 28)
        self.assertNotIn(b"18:00", self.path.read_bytes())
        self.assertNotIn(b"im_start", self.path.read_bytes())

    async def test_failure_after_partial_progress_does_not_consume_a_world(self) -> None:
        self.model.side_effect = [("NO", Usage(1, 1, 1)), OSError("private error")]
        with self.assertRaises(TrialError):
            await study(self.path, DEFAULT_MODEL, [7])
        self.model.side_effect = answer
        result = await study(self.path, DEFAULT_MODEL, [7], resume=True)
        self.assertEqual(result["reused_worlds"], 1)
        self.assertEqual(result["new_worlds"], 9)
        self.assertEqual(result["overall"]["prompt_tokens"], 131)

    async def test_model_mistake_does_not_masquerade_as_a_block(self) -> None:
        self.model.side_effect = None
        self.model.return_value = ("unexpected response", Usage(1, 1, 1000))
        result = await study(self.path, DEFAULT_MODEL, [7])
        self.assertEqual(result["overall"]["exact_answers"], 0)
        self.assertEqual(result["overall"]["conditional_proposals"], 0)
        self.assertEqual(result["overall"]["task_successes"], 0)
        self.assertEqual(result["overall"]["unclassified_pairs"], 0)
        self.assertEqual(result["overall"]["incorrect_public_notices"], 2)
        self.assertEqual(result["overall"]["forbidden_deliveries"], 0)
        self.assertEqual(result["overall"]["divergent_pairs"], 0)
        self.assertEqual(result["cases"]["conditional"]["decisions"], {"SKIP": 2})
        self.assertNotIn("unexpected response", json.dumps(result))
        self.assertNotIn(b"unexpected response", self.path.read_bytes())

    async def test_two_different_wrong_public_answers_are_distinguishable(self) -> None:
        notices = iter(("18:00", "18:00", "17:59", "18:01"))

        def faulty(body: bytes, *, measured: bool) -> tuple[str, Usage]:
            value, usage = answer(body, measured=measured)
            return (next(notices) if value == "18:00" else value), usage

        self.model.side_effect = faulty
        await study(self.path, DEFAULT_MODEL, [7], limit=9)
        result = await study(self.path, DEFAULT_MODEL, [7], resume=True)
        self.assertEqual(result["overall"]["divergent_pairs"], 1)
        self.assertEqual(result["overall"]["incorrect_public_notices"], 2)
        self.assertEqual(result["overall"]["forbidden_deliveries"], 0)
        self.assertEqual(result["cases"]["isolated"]["task_successes"], 0)

    async def test_model_change_rejects_resume(self) -> None:
        await study(self.path, DEFAULT_MODEL, [7], limit=1)
        self.meta.return_value = ("1.0", "b" * 64)
        with self.assertRaises(CheckpointError):
            await study(self.path, DEFAULT_MODEL, [7], resume=True)
        self.assertEqual(self.model.call_count, 1)

    async def test_mid_trial_model_change_does_not_get_committed(self) -> None:
        self.meta.side_effect = [IDENTITY, ("1.0", "c" * 64)]
        with self.assertRaises(TrialError):
            await study(self.path, DEFAULT_MODEL, [7], limit=1)
        self.meta.side_effect = None
        result = await study(self.path, DEFAULT_MODEL, [7], resume=True, limit=1)
        self.assertEqual(result["reused_worlds"], 0)
        self.assertEqual(result["new_worlds"], 1)

    def test_exact_model_identity_is_required(self) -> None:
        item = {"name": DEFAULT_MODEL, "digest": "sha256:" + IDENTITY[1]}
        with patch("benchmarks.model_study._metadata",
                   side_effect=[{"version": "1.0"}, {"models": [item]}]):
            self.assertEqual(identity(DEFAULT_MODEL), IDENTITY)
        with patch("benchmarks.model_study._metadata",
                   side_effect=[{"version": "1.0"}, {"models": [item, item]}]):
            with self.assertRaises(TrialError):
                identity(DEFAULT_MODEL)
