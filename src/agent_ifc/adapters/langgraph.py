"""A linear, in-memory LangGraph pipeline inside a single trusted Job.

Steps must be local, synchronous, side-effect-free transformations. Use the
job's inference gate separately for providers. No user-defined graph, graph
configuration, checkpoint store or route is accepted by this adapter.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Iterable
from contextvars import Context
from importlib import import_module
from typing import TYPE_CHECKING, TypedDict

from ._errors import AdapterError

if TYPE_CHECKING:
    from agent_ifc import Job, Value

_Transform = Callable[[tuple[str, ...]], str]
_TRACE_FLAGS = ("LANGCHAIN_TRACING", "LANGCHAIN_TRACING_V2", "LANGSMITH_TRACING")


class _State(TypedDict):
    # Keep framework schema introspection away from the runtime's Value internals.
    ref: object


def run_langgraph(job: Job, value: Value, *, steps: Iterable[_Transform]) -> Value:
    """Run each trusted step once with a single input, preserving job evidence."""
    pipeline = tuple(steps)
    if not pipeline or not all(callable(step) for step in pipeline):
        raise ValueError("expected at least one callable graph step")
    if any(
        os.environ.get(flag, "").strip().lower() not in {"", "0", "false", "off", "no"}
        for flag in _TRACE_FLAGS
    ):
        raise AdapterError("disable tracing before invoking the local graph")
    # Do not inherit a parent graph's callbacks, checkpoint context or tracer.
    return Context().run(_invoke, job, value, pipeline)


def _invoke(job: Job, value: Value, steps: tuple[_Transform, ...]) -> Value:
    try:
        graph = import_module("langgraph.graph")
        tracing = import_module("langsmith.run_helpers")
        flags = import_module("langchain_core.globals")
    except ImportError:
        raise AdapterError("install the langgraph extra to use this adapter") from None
    if flags.get_debug() or flags.get_verbose():
        raise AdapterError("disable framework debug and verbose output")

    current = value
    position = 0

    def make_node(index: int, step: _Transform) -> Callable[[_State], _State]:
        def transform(inputs: tuple[str, ...]) -> str:
            try:
                text = step(inputs)
                if isinstance(text, str):
                    return text
            except Exception:
                # Never relay an exception containing input text to the framework.
                pass
            raise AdapterError("local graph transform failed")

        def apply(state: _State) -> _State:
            nonlocal current, position
            if position != index or state.get("ref") is not current:
                raise AdapterError("unexpected graph input or execution order")
            current = job.generate(transform, current)
            position += 1
            return {"ref": current}

        return apply

    with tracing.tracing_context(enabled=False):
        builder = graph.StateGraph(_State)
        previous = graph.START
        for index, step in enumerate(steps):
            name = f"step_{index}"
            builder.add_node(name, make_node(index, step))
            builder.add_edge(previous, name)
            previous = name
        builder.add_edge(previous, graph.END)
        compiled = builder.compile(checkpointer=False, debug=False)
        output = compiled.invoke(
            {"ref": value},
            config={"callbacks": [], "recursion_limit": len(steps) + 2},
        )
    returned: object = output.get("ref") if isinstance(output, dict) else None
    if position != len(steps) or returned is not current:
        raise AdapterError("unexpected graph output")
    return current
