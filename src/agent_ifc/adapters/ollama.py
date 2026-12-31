"""One-shot inference via an explicitly authorized loopback Ollama service.

The host must restrict the daemon to local models and disable its own egress
and logging of prompts. A loopback connection alone cannot establish this.
Bind the route to that service in trusted code. Include all instructions in
the input references, including any formatting the selected model requires.
"""

from __future__ import annotations

import json
import math
import re
from contextlib import closing
from dataclasses import dataclass, field
from http.client import HTTPConnection, HTTPException
from typing import TYPE_CHECKING

from ._errors import AdapterError

if TYPE_CHECKING:
    from agent_ifc import Job, Value

_NAME = r"[a-zA-Z0-9][a-zA-Z0-9_.-]*"
_MODEL = re.compile(rf"(?:{_NAME}/)*{_NAME}(?::{_NAME})?")
_MAX_REQUEST = 1024 * 1024
_MAX_RESPONSE = 4 * 1024 * 1024


@dataclass(frozen=True, slots=True)
class Usage:
    """Private, provider-reported counters for the trusted host only.

    Counts and latency may reveal input or output details. Keep them within
    the same confidentiality boundary as the complete inference context.
    """

    prompt_tokens: int = field(repr=False)
    completion_tokens: int = field(repr=False)
    duration_ns: int = field(repr=False)


def _counter(raw: object) -> int:
    if type(raw) is not int or not 0 <= raw < 2**63:
        raise AdapterError("missing or invalid Ollama usage")
    return raw


@dataclass(frozen=True, slots=True)
class LocalOllama:
    """Blocking inference with a per-socket timeout in seconds."""

    model: str
    timeout: float = 30.0
    seed: int | None = field(default=None, kw_only=True)
    max_tokens: int | None = field(default=None, kw_only=True)

    def __post_init__(self) -> None:
        if not isinstance(self.model, str) or type(self.timeout) not in (int, float):
            raise TypeError("expected a model name and a numeric timeout")
        if len(self.model) > 256 or not _MODEL.fullmatch(self.model):
            raise ValueError("invalid local model name")
        if self.model.lower().endswith((":cloud", "-cloud")):
            raise ValueError("cloud models are not allowed")
        if not 0 < self.timeout <= 3600 or not math.isfinite(self.timeout):
            raise ValueError("timeout must be positive and at most one hour")
        if self.seed is not None:
            if type(self.seed) is not int:
                raise TypeError("seed must be an integer")
            if not 0 <= self.seed < 2**31:
                raise ValueError("seed must be a nonnegative signed 32-bit integer")
        if self.max_tokens is not None:
            if type(self.max_tokens) is not int:
                raise TypeError("max_tokens must be an integer")
            if not 1 <= self.max_tokens <= 1_048_576:
                raise ValueError("max_tokens must be between 1 and 1048576")

    def infer(self, job: Job, route: str, *values: Value) -> Value:
        """Check disclosure to the model before sending any bytes."""
        output, _ = self._infer(job, route, values, measured=False)
        return output

    def infer_measured(self, job: Job, route: str, *values: Value) -> tuple[Value, Usage]:
        """Return private counters from the same authorized request as the result."""
        output, usage = self._infer(job, route, values, measured=True)
        if usage is None:
            raise AdapterError("missing Ollama usage")
        return output, usage

    def _infer(
        self, job: Job, route: str, values: tuple[Value, ...], *, measured: bool
    ) -> tuple[Value, Usage | None]:
        if not values:
            raise ValueError("inference requires at least one input reference")
        usage: Usage | None = None

        def generate(inputs: tuple[str, ...]) -> str:
            # Request-local state prevents mixing counters across jobs or retries.
            nonlocal usage
            text, usage = self._request(inputs, measured=measured)
            return text

        output = job.infer(route, generate, *values)
        return output, usage

    def _request(
        self, inputs: tuple[str, ...], *, measured: bool
    ) -> tuple[str, Usage | None]:
        # Bound the allocation before serialization and enforce a byte cap after it.
        if sum(map(len, inputs)) + 2 * len(inputs) > _MAX_REQUEST:
            raise AdapterError("Ollama request exceeds the size limit")
        payload: dict[str, object] = {
            "model": self.model,
            "prompt": "\n\n".join(inputs),
            "stream": False,
            "raw": True,
        }
        options: dict[str, int] = {}
        if self.seed is not None:
            options.update(seed=self.seed, temperature=0)
        if self.max_tokens is not None:
            options["num_predict"] = self.max_tokens
        if options:
            payload["options"] = options
        try:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            if len(body) > _MAX_REQUEST:
                raise AdapterError("Ollama request exceeds the size limit")
            return self._exchange(body, measured=measured)
        except (HTTPException, OSError, ValueError, RecursionError):
            # Even a chained exception can contain model output or prompt fragments.
            pass
        raise AdapterError("Ollama request or response failed")

    def _exchange(self, body: bytes, *, measured: bool) -> tuple[str, Usage | None]:
        # HTTPConnection does not follow redirects or read proxy environment settings.
        with closing(HTTPConnection("127.0.0.1", 11434, timeout=self.timeout)) as conn:
            conn.set_debuglevel(0)
            conn.request(
                "POST",
                "/api/generate",
                body=body,
                headers={"Content-Type": "application/json", "Connection": "close"},
            )
            with closing(conn.getresponse()) as response:
                media = (response.getheader("Content-Type") or "").split(";")[0]
                if response.status != 200 or media.strip().lower() != "application/json":
                    raise AdapterError("unexpected Ollama response")
                data = response.read(_MAX_RESPONSE + 1)

        if len(data) > _MAX_RESPONSE:
            raise AdapterError("Ollama response exceeds the size limit")
        result = json.loads(data.decode("utf-8"))
        if (
            not isinstance(result, dict)
            or result.get("done") is not True
            or result.get("done_reason") not in (None, "stop")
            or "error" in result
            or "tool_calls" in result
        ):
            raise AdapterError("invalid or incomplete Ollama generation")
        answer = result.get("response")
        if not isinstance(answer, str) or not answer.strip():
            raise AdapterError("invalid Ollama text")
        if self.max_tokens is not None:
            # A legacy server may omit done_reason. At the limit we then
            # cannot establish whether the response was truncated.
            if "eval_count" in result or result.get("done_reason") is None:
                count = _counter(result.get("eval_count"))
                if count > self.max_tokens or (
                    count == self.max_tokens and result.get("done_reason") is None
                ):
                    raise AdapterError("unconfirmed or exceeded Ollama token limit")
        usage = None
        if measured:
            usage = Usage(
                prompt_tokens=_counter(result.get("prompt_eval_count")),
                completion_tokens=_counter(result.get("eval_count")),
                duration_ns=_counter(result.get("total_duration")),
            )
        return answer, usage
