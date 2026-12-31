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
from dataclasses import dataclass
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
class LocalOllama:
    """Blocking inference with a per-socket timeout in seconds."""

    model: str
    timeout: float = 30.0

    def __post_init__(self) -> None:
        if not isinstance(self.model, str) or type(self.timeout) not in (int, float):
            raise TypeError("expected a model name and a numeric timeout")
        if len(self.model) > 256 or not _MODEL.fullmatch(self.model):
            raise ValueError("invalid local model name")
        if self.model.lower().endswith((":cloud", "-cloud")):
            raise ValueError("cloud models are not allowed")
        if not 0 < self.timeout <= 3600 or not math.isfinite(self.timeout):
            raise ValueError("timeout must be positive and at most one hour")

    def infer(self, job: Job, route: str, *values: Value) -> Value:
        """Check disclosure to the model before sending any bytes."""
        if not values:
            raise ValueError("inference requires at least one input reference")
        return job.infer(route, self._request, *values)

    def _request(self, inputs: tuple[str, ...]) -> str:
        # Bound the allocation before serialization and enforce a byte cap after it.
        if sum(map(len, inputs)) + 2 * len(inputs) > _MAX_REQUEST:
            raise AdapterError("Ollama request exceeds the size limit")
        payload = {
            "model": self.model,
            "prompt": "\n\n".join(inputs),
            "stream": False,
            "raw": True,
        }
        try:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            if len(body) > _MAX_REQUEST:
                raise AdapterError("Ollama request exceeds the size limit")
            return self._exchange(body)
        except (HTTPException, OSError, ValueError, RecursionError):
            # Even a chained exception can contain model output or prompt fragments.
            pass
        raise AdapterError("Ollama request or response failed")

    def _exchange(self, body: bytes) -> str:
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
        return answer
