"""Closed, versioned plans for independently triggered root jobs.

The schema names trusted registry entries. It has no executable expressions,
cross-job references or cancellation handlers. Actual isolation of mutable
resources belongs to the executor and adapters.
"""

from __future__ import annotations

import math
import re
import tomllib
from collections.abc import Collection
from dataclasses import dataclass

_CODE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.:-]*")
_REQUIRED = {"name", "trigger", "inputs", "handler", "route", "isolation"}
_ALLOWED = _REQUIRED | {"required", "timeout", "max_delegations", "max_inferences"}


def _check_code(field: str, value: str) -> None:
    if not isinstance(value, str):
        raise TypeError(f"{field} must be a string")
    if not _CODE.fullmatch(value):
        raise ValueError(f"{field} must be a machine identifier")


@dataclass(frozen=True, slots=True)
class JobSpec:
    """One trigger, one isolated context and a fixed destination.

    Limits count attempted calls across the entire job tree. Omit a limit
    for unlimited attempts, or set it to zero to disable that operation.
    """

    name: str
    trigger: str
    inputs: tuple[str, ...]
    handler: str
    route: str
    isolation: str
    required: int = 1
    timeout: float = 30.0
    max_delegations: int | None = None
    max_inferences: int | None = None

    def __post_init__(self) -> None:
        _check_code("name", self.name)
        _check_code("trigger", self.trigger)
        _check_code("handler", self.handler)
        _check_code("route", self.route)
        _check_code("isolation", self.isolation)
        if not isinstance(self.inputs, tuple):
            raise TypeError("inputs must be a tuple")
        for source in self.inputs:
            _check_code("input", source)
        if len(set(self.inputs)) != len(self.inputs):
            raise ValueError("duplicate input")
        if type(self.required) is not int:
            raise TypeError("required must be an integer")
        if self.required not in (0, 1):
            raise ValueError("required must be zero or one")
        if type(self.timeout) not in (int, float):
            raise TypeError("timeout must be a number of seconds")
        try:
            seconds = float(self.timeout)
        except OverflowError:
            raise ValueError("timeout exceeds the supported range") from None
        if not math.isfinite(seconds) or seconds <= 0:
            raise ValueError("timeout must be positive and finite")
        object.__setattr__(self, "timeout", seconds)
        for field, limit in (
            ("max_delegations", self.max_delegations),
            ("max_inferences", self.max_inferences),
        ):
            if limit is None:
                continue
            if type(limit) is not int:
                raise TypeError(f"{field} must be an integer or None")
            if limit < 0:
                raise ValueError(f"{field} must be nonnegative")


def _parse_job(item: object) -> JobSpec:
    if not isinstance(item, dict) or not _REQUIRED <= item.keys() <= _ALLOWED:
        raise ValueError("job table has missing or unknown fields")
    if not isinstance(item["inputs"], list):
        raise ValueError("job inputs must be an array")
    try:
        return JobSpec(**{**item, "inputs": tuple(item["inputs"])})
    except TypeError as exc:
        raise ValueError(f"invalid job table: {exc}") from exc


@dataclass(frozen=True, slots=True)
class Plan:
    """Independent root jobs with disjoint isolation domains."""

    jobs: tuple[JobSpec, ...]

    def __post_init__(self) -> None:
        if not isinstance(self.jobs, tuple) or not all(isinstance(j, JobSpec) for j in self.jobs):
            raise TypeError("jobs must be a tuple of JobSpec objects")
        if not self.jobs:
            raise ValueError("plan must contain at least one job")
        if len({job.name for job in self.jobs}) != len(self.jobs):
            raise ValueError("duplicate job name")
        if len({job.isolation for job in self.jobs}) != len(self.jobs):
            raise ValueError("root jobs cannot share an isolation domain")

    @classmethod
    def from_toml(cls, text: str) -> Plan:
        """Parse version 1 without coercing booleans, strings or unknown fields."""
        if not isinstance(text, str):
            raise TypeError("plan text must be a string")
        data = tomllib.loads(text)
        if data.keys() != {"version", "jobs"}:
            raise ValueError("expected only version and jobs at the top level")
        if type(data["version"]) is not int or data["version"] != 1:
            raise ValueError("unsupported plan version")
        if not isinstance(data["jobs"], list):
            raise ValueError("expected an array of job tables")
        return cls(tuple(_parse_job(item) for item in data["jobs"]))

    def validate(
        self, handlers: Collection[str], sources: Collection[str], routes: Collection[str]
    ) -> None:
        """Check all bindings before executing any job, including trigger reads."""
        for registry in (handlers, sources, routes):
            if not isinstance(registry, Collection) or isinstance(registry, (str, bytes)):
                raise TypeError("registries must be collections of identifiers")
        for job in self.jobs:
            if job.handler not in handlers:
                raise ValueError(f"unknown handler for job {job.name}")
            if job.route not in routes:
                raise ValueError(f"unknown route for job {job.name}")
            if job.trigger not in sources:
                raise ValueError(f"unknown trigger for job {job.name}")
            if any(source not in sources for source in job.inputs):
                raise ValueError(f"unknown input for job {job.name}")
