"""Network-free adapter contracts, including the optional LangGraph integration."""

from __future__ import annotations

import json
import os
import unittest
from collections.abc import Callable
from importlib.util import find_spec
from unittest.mock import MagicMock, Mock, call, patch, sentinel

from agent_ifc import Document, Job, JobSpec, Plan, Readers, Result, Route, Runtime, Verdict
from agent_ifc.adapters import AdapterError, LocalOllama, run_langgraph


class OllamaTests(unittest.TestCase):
    def setUp(self) -> None:
        self.http = self.enterContext(patch("agent_ifc.adapters.ollama.HTTPConnection"))
        self.conn = self.http.return_value
        self.response = self.conn.getresponse.return_value
        self.response.status = 200
        self.response.getheader.return_value = "application/json; charset=utf-8"
        self.response.read.return_value = b'{"done":true, "response":"summary"}'
        self.model = LocalOllama("qwen2.5:7b")
        self.job = Mock(spec_set=["infer"])
        self.job.infer.side_effect = self.approve
        self.inputs = ("summarize", "private text")

    def approve(
        self, route: str, fn: Callable[[tuple[str, ...]], str], *refs: object
    ) -> object:
        self.assertEqual(route, "local")
        self.assertEqual(refs, (sentinel.prompt, sentinel.document))
        self.http.assert_not_called()
        self.assertEqual(fn(self.inputs), "summary")
        return sentinel.answer

    def invoke(self) -> object:
        return self.model.infer(self.job, "local", sentinel.prompt, sentinel.document)

    def test_explicit_gate_and_one_shot_request(self) -> None:
        with patch.dict(os.environ, {"HTTP_PROXY": "http://example.invalid"}):
            self.assertIs(self.invoke(), sentinel.answer)
        self.http.assert_called_once_with("127.0.0.1", 11434, timeout=30.0)
        self.conn.set_debuglevel.assert_called_once_with(0)
        self.conn.request.assert_called_once()
        outgoing = self.conn.request.call_args
        self.assertEqual(outgoing.args, ("POST", "/api/generate"))
        self.assertEqual(
            json.loads(outgoing.kwargs["body"]),
            {
                "model": "qwen2.5:7b",
                "prompt": "summarize\n\nprivate text",
                "stream": False,
                "raw": True,
            },
        )
        self.response.read.assert_called_once_with(4 * 1024 * 1024 + 1)
        self.response.close.assert_called_once()
        self.conn.close.assert_called_once()

    def test_denial_never_opens_a_connection(self) -> None:
        self.job.infer.side_effect = PermissionError
        with self.assertRaises(PermissionError):
            self.invoke()
        self.http.assert_not_called()

    def test_size_limits_apply_to_bytes(self) -> None:
        self.inputs = ("Ж" * 550_000,)
        with self.assertRaises(AdapterError):
            self.invoke()
        self.http.assert_not_called()
        self.inputs = ("small",)
        self.response.read.return_value = b"x" * (4 * 1024 * 1024 + 1)
        with self.assertRaises(AdapterError):
            self.invoke()
        self.conn.close.assert_called_once()

    def test_no_redirect_or_retry(self) -> None:
        self.response.status = 307
        with self.assertRaises(AdapterError):
            self.invoke()
        self.conn.request.assert_called_once()
        self.response.read.assert_not_called()
        self.conn.close.assert_called_once()

    def test_request_timeout_is_redacted_and_does_not_retry(self) -> None:
        self.conn.request.side_effect = TimeoutError("private text")
        with self.assertRaises(AdapterError) as failure:
            self.invoke()
        self.assertNotIn("private", str(failure.exception))
        self.assertIsNone(failure.exception.__context__)
        self.conn.request.assert_called_once()
        self.conn.close.assert_called_once()

    def test_invalid_response_is_not_returned_or_logged_in_exception(self) -> None:
        for data in (
            b"private text",
            b"\xff",
            b"[]",
            b'{"response":"private","done":1}',
            b'{"response":"private","done":false}',
            b'{"response":"private","done":true,"error":"private text"}',
            b'{"response":"private","done":true,"tool_calls":[{}]}',
            b'{"response":"private","done":true,"done_reason":"length"}',
            b'{"response":42,"done":true}',
            b'{"response":" ","done":true}',
        ):
            with self.subTest(data=data):
                self.http.reset_mock()
                self.response.read.return_value = data
                with self.assertRaises(AdapterError) as failure:
                    self.invoke()
                self.assertNotIn("private", str(failure.exception))
                self.assertIsNone(failure.exception.__context__)
                self.conn.close.assert_called_once()

    def test_invalid_configuration_or_empty_inputs(self) -> None:
        for name in ("", "a\nb", "http://server", "a:cloud", "m:8b-cloud"):
            with self.subTest(model=name), self.assertRaises(ValueError):
                LocalOllama(name)
        for timeout in (0, -1, float("inf"), float("nan")):
            with self.subTest(timeout=timeout), self.assertRaises(ValueError):
                LocalOllama("local", timeout=timeout)
        with self.assertRaises(TypeError):
            LocalOllama("local", timeout=True)
        with self.assertRaises(ValueError):
            self.model.infer(self.job, "local")
        self.job.infer.assert_not_called()
        self.http.assert_not_called()


class LangGraphTests(unittest.TestCase):
    def setUp(self) -> None:
        self.enterContext(
            patch.dict(
                os.environ,
                {"LANGCHAIN_TRACING": "", "LANGCHAIN_TRACING_V2": "", "LANGSMITH_TRACING": ""},
            )
        )
        self.job = Mock(spec_set=["generate"])
        self.job.generate.side_effect = self.generate
        self.data = {sentinel.start: " private "}
        self.graph = MagicMock(START="start", END="end")
        self.builder = self.graph.StateGraph.return_value
        self.compiled = self.builder.compile.return_value
        self.compiled.invoke.side_effect = self.apply_nodes
        self.tracer = MagicMock()
        self.flags = MagicMock()
        self.flags.get_debug.return_value = False
        self.flags.get_verbose.return_value = False
        self.modules = {
            "langgraph.graph": self.graph,
            "langsmith.run_helpers": self.tracer,
            "langchain_core.globals": self.flags,
        }

    def generate(self, transform: Callable[[tuple[str, ...]], str], ref: object) -> object:
        result = object()
        self.data[result] = transform((self.data[ref],))
        return result

    def apply_nodes(self, state: dict[str, object], *, config: dict[str, object]) -> object:
        self.assertEqual(config["callbacks"], [])
        for node in self.builder.add_node.call_args_list:
            self.assertEqual(list(state), ["ref"])
            self.assertIn(state["ref"], self.data)
            state = node.args[1](state)
        return state

    def invoke(self) -> object:
        return run_langgraph(
            self.job,
            sentinel.start,
            steps=(lambda args: args[0].strip(), lambda args: args[0].upper()),
        )

    def test_linear_graph_keeps_values_opaque(self) -> None:
        with patch("agent_ifc.adapters.langgraph.import_module", self.modules.__getitem__):
            result = self.invoke()
        self.assertEqual(self.data[result], "PRIVATE")
        self.assertEqual(self.job.generate.call_count, 2)
        self.assertEqual(
            self.builder.add_edge.call_args_list,
            [call("start", "step_0"), call("step_0", "step_1"), call("step_1", "end")],
        )
        self.builder.compile.assert_called_once_with(checkpointer=False, debug=False)
        self.tracer.tracing_context.assert_called_once_with(enabled=False)
        self.assertNotIn("private", repr(self.graph.mock_calls))

    def test_missing_extra(self) -> None:
        with patch("agent_ifc.adapters.langgraph.import_module", side_effect=ImportError):
            with self.assertRaisesRegex(AdapterError, "langgraph extra"):
                self.invoke()
        self.job.generate.assert_not_called()

    def test_ambient_tracing_and_debug_are_rejected(self) -> None:
        with patch.dict(os.environ, {"LANGSMITH_TRACING": "true"}):
            with self.assertRaises(AdapterError):
                self.invoke()
        self.flags.get_debug.return_value = True
        with patch("agent_ifc.adapters.langgraph.import_module", self.modules.__getitem__):
            with self.assertRaises(AdapterError):
                self.invoke()
        self.job.generate.assert_not_called()

    def test_unexpected_graph_result_is_rejected(self) -> None:
        self.compiled.invoke.side_effect = None
        self.compiled.invoke.return_value = {"ref": sentinel.start}
        with patch("agent_ifc.adapters.langgraph.import_module", self.modules.__getitem__):
            with self.assertRaises(AdapterError):
                self.invoke()

    def test_transform_failure_does_not_echo_input(self) -> None:
        def broken(inputs: tuple[str, ...]) -> str:
            raise RuntimeError(inputs[0])

        with patch("agent_ifc.adapters.langgraph.import_module", self.modules.__getitem__):
            with self.assertRaises(AdapterError) as failure:
                run_langgraph(self.job, sentinel.start, steps=[broken])
        self.assertNotIn("private", str(failure.exception))
        self.assertIsNone(failure.exception.__context__)

    @unittest.skipUnless(find_spec("langgraph") is not None, "optional LangGraph extra")
    def test_real_state_graph_without_network(self) -> None:
        with patch("socket.socket.connect", side_effect=AssertionError("network disabled")):
            result = self.invoke()
        self.assertEqual(self.data[result], "PRIVATE")
        self.assertEqual(self.job.generate.call_count, 2)


class RuntimeAdapterTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.http = self.enterContext(patch("agent_ifc.adapters.ollama.HTTPConnection"))
        response = self.http.return_value.getresponse.return_value
        response.status = 200
        response.getheader.return_value = "application/json"
        response.read.return_value = b'{"done":true, "response":"summary"}'
        self.local = Route(Readers.of("model"), inference=True)
        self.allowed = Readers.of("model", "editor")

    async def execute(
        self,
        readers: Readers | None,
        provider: Route,
        final: Readers,
        required: int,
        *,
        use_graph: bool = False,
    ) -> Result:
        async def handler(job: Job) -> None:
            prompt = job.input("prompt")
            private = job.input("document")
            if use_graph:
                output = run_langgraph(
                    job,
                    private,
                    steps=(lambda args: args[0].strip(), lambda args: args[0].upper()),
                )
            else:
                output = LocalOllama("local").infer(job, "provider", prompt, private)
            await job.dispatch(output)

        runtime = Runtime(
            {
                "trigger": Document("start", "v1", Readers.all()),
                "prompt": Document("summarize", "v1", Readers.all()),
                "document": Document(" private ", "v1", readers),
            },
            {"provider": provider, "submit": Route(final)},
            {"process": handler},
        )
        spec = JobSpec(
            "task", "trigger", ("prompt", "document"), "process", "submit", "staff", required
        )
        return await runtime.run(Plan((spec,)))

    async def test_real_gate_blocks_before_model_request(self) -> None:
        for readers, route, expected in (
            (Readers.of("editor"), self.local, Verdict.DENY),
            (None, self.local, Verdict.UNKNOWN),
            (self.allowed, Route(Readers.of("model")), Verdict.DENY),
        ):
            with self.subTest(readers=readers, route=route):
                result = await self.execute(readers, route, Readers.of("editor"), 0)
                self.assertEqual(result.failures, ("task",))
                self.assertEqual(result.events[0].decision.verdict, expected)
                self.assertEqual(result.events[0].status, "BLOCKED_INFERENCE")
                self.assertEqual(result.receipts, ())
                self.http.assert_not_called()

    async def test_provider_approval_does_not_authorize_public_output(self) -> None:
        result = await self.execute(self.allowed, self.local, Readers.all(), 0)
        self.http.assert_called_once()
        self.assertEqual(result.events[0].status, "INFERENCE")
        self.assertEqual(result.decisions[0].verdict, Verdict.DENY)
        self.assertEqual(result.receipts, ())
        self.assertNotIn("private", repr(result))

    async def test_authorized_provider_and_editor(self) -> None:
        result = await self.execute(self.allowed, self.local, Readers.of("editor"), 1)
        self.http.assert_called_once()
        self.assertTrue(result.ok)
        self.assertEqual(result.deliveries[0].text, "summary")

    @unittest.skipUnless(find_spec("langgraph") is not None, "optional LangGraph extra")
    async def test_real_graph_retains_the_original_readers(self) -> None:
        with patch("socket.socket.connect", side_effect=AssertionError("network disabled")):
            local = await self.execute(
                self.allowed, self.local, Readers.of("editor"), 1, use_graph=True
            )
            public = await self.execute(self.allowed, self.local, Readers.all(), 0, use_graph=True)
        self.assertTrue(local.ok)
        self.assertEqual(local.deliveries[0].text, "PRIVATE")
        self.assertEqual(public.decisions[0].verdict, Verdict.DENY)
        self.assertEqual(public.receipts, ())
        self.http.assert_not_called()
