"""Provider counters share the input's confidentiality boundary."""

from __future__ import annotations

import json
import unittest
from collections.abc import Callable
from typing import cast
from unittest.mock import Mock, patch, sentinel

from agent_ifc import Document, Job, JobSpec, Plan, Readers, Route, Runtime, Verdict
from agent_ifc.adapters import AdapterError, LocalOllama, Usage


class UsageTests(unittest.TestCase):
    def setUp(self) -> None:
        self.http = self.enterContext(patch("agent_ifc.adapters.ollama.HTTPConnection"))
        self.connection = self.http.return_value
        self.response = self.connection.getresponse.return_value
        self.response.status = 200
        self.response.getheader.return_value = "application/json"
        self.result: dict[str, object] = {
            "response": "answer",
            "done": True,
            "done_reason": "stop",
            "prompt_eval_count": 17,
            "eval_count": 3,
            "total_duration": 102_030_405,
        }
        self.job = Mock(spec_set=["infer"])
        self.job.infer.side_effect = self.approve

    def approve(
        self, route: str, fn: Callable[[tuple[str, ...]], str], ref: object
    ) -> object:
        self.assertEqual(route, "provider")
        self.assertIs(ref, sentinel.input)
        self.assertEqual(fn(("private",)), "answer")
        return sentinel.output

    def measure(self, model: LocalOllama) -> Usage:
        self.response.read.return_value = json.dumps(self.result).encode()
        answer, usage = model.infer_measured(self.job, "provider", sentinel.input)
        self.assertIs(answer, sentinel.output)
        return usage

    def test_usage_is_extracted_from_a_single_gated_request(self) -> None:
        usage = self.measure(LocalOllama("local", seed=0, max_tokens=8))
        self.assertEqual(usage, Usage(17, 3, 102_030_405))
        self.assertEqual(repr(usage), "Usage()")
        self.job.infer.assert_called_once()
        self.http.assert_called_once()
        self.connection.request.assert_called_once()
        body = json.loads(self.connection.request.call_args.kwargs["body"])
        self.assertEqual(body["options"], {"seed": 0, "temperature": 0, "num_predict": 8})
        self.assertEqual(body["prompt"], "private")

    def test_generation_controls_are_independent_and_opt_in(self) -> None:
        for model, options in (
            (LocalOllama("local"), None),
            (LocalOllama("local", seed=123), {"seed": 123, "temperature": 0}),
            (LocalOllama("local", max_tokens=3), {"num_predict": 3}),
        ):
            with self.subTest(model=model):
                self.measure(model)
                body = json.loads(self.connection.request.call_args.kwargs["body"])
                self.assertEqual(body.get("options"), options)

    def test_measurement_never_reuses_previous_counters(self) -> None:
        model = LocalOllama("local")
        first = self.measure(model)
        self.result["prompt_eval_count"] = 0
        self.result["eval_count"] = 1
        second = self.measure(model)
        self.assertEqual(first, Usage(17, 3, 102_030_405))
        self.assertEqual(second, Usage(0, 1, 102_030_405))
        del self.result["total_duration"]
        with self.assertRaises(AdapterError):
            self.measure(model)
        # A caller opting out of measurement can still use a legacy response.
        self.assertIs(model.infer(self.job, "provider", sentinel.input), sentinel.output)
        self.assertEqual(self.connection.request.call_count, 4)

    def test_bad_or_missing_counters_fail_without_output_or_data_in_errors(self) -> None:
        model = LocalOllama("local")
        for key in ("prompt_eval_count", "eval_count", "total_duration"):
            for value in (None, False, 2.5, -1, 2**63, "private"):
                with self.subTest(key=key, counter=value):
                    with (
                        patch.dict(self.result, {key: value}),
                        self.assertRaises(AdapterError) as err,
                    ):
                        self.measure(model)
                    self.assertNotIn("private", str(err.exception))
                    self.assertNotIn("answer", str(err.exception))

    def test_truncation_or_an_unconfirmed_stop_at_the_limit_is_rejected(self) -> None:
        model = LocalOllama("local", seed=18, max_tokens=3)
        for change in (
            {"done": False},
            {"done_reason": "length"},
            {"done_reason": None},
            {"eval_count": 4},
        ):
            with self.subTest(change=change):
                with patch.dict(self.result, change), self.assertRaises(AdapterError):
                    self.measure(model)

    def test_invalid_controls_never_reach_the_transport(self) -> None:
        for seed in (-1, 2**31):
            with self.assertRaises(ValueError):
                LocalOllama("local", seed=seed)
        for limit in (0, -1, 1_048_577):
            with self.assertRaises(ValueError):
                LocalOllama("local", max_tokens=limit)
        for item in (True, False, 0.1, "1"):
            with self.assertRaises(TypeError):
                LocalOllama("local", seed=cast(int, item))
            with self.assertRaises(TypeError):
                LocalOllama("local", max_tokens=cast(int, item))
        with self.assertRaises(ValueError):
            LocalOllama("local").infer_measured(self.job, "provider")
        self.job.infer.assert_not_called()
        self.http.assert_not_called()


class RuntimeUsageTests(unittest.IsolatedAsyncioTestCase):
    async def test_real_gate_and_event_privacy(self) -> None:
        model = LocalOllama("local", seed=42, max_tokens=128)
        samples: list[Usage] = []

        async def handler(job: Job) -> None:
            answer, usage = model.infer_measured(job, "provider", job.input("doc"))
            samples.append(usage)
            await job.dispatch(answer)

        plan = Plan((JobSpec("job", "start", ("doc",), "process", "news", "private", 0),))
        runtime = Runtime(
            {
                "start": Document("start", "v1", Readers.all()),
                "doc": Document("private prompt", "v1", Readers.of("model")),
            },
            {"provider": Route(Readers.all(), inference=True), "news": Route(Readers.all())},
            {"process": handler},
        )
        with patch("agent_ifc.adapters.ollama.HTTPConnection") as http:
            denied = await runtime.run(plan)
            self.assertEqual(denied.events[0].decision.verdict, Verdict.DENY)
            self.assertEqual(samples, [])
            http.assert_not_called()
            runtime.set_route("provider", Route(Readers.of("model"), inference=True))
            response = http.return_value.getresponse.return_value
            response.status = 200
            response.getheader.return_value = "application/json"
            response.read.return_value = (
                b'{"done":true,"done_reason":"stop","response":"answer",'
                b'"prompt_eval_count":23,"eval_count":5,"total_duration":429785321901}'
            )
            result = await runtime.run(plan)
            http.assert_called_once()
        self.assertEqual(samples, [Usage(23, 5, 429_785_321_901)])
        self.assertEqual(result.decisions[0].verdict, Verdict.DENY)
        self.assertEqual(result.receipts, ())
        self.assertNotIn("429785321901", repr(result))
        self.assertNotIn("private prompt", repr(result))
