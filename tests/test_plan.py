"""Contract tests for the root job schema and binding checks."""

from dataclasses import FrozenInstanceError, replace
from math import inf, nan
from typing import cast
from unittest import TestCase

from agent_ifc.plan import JobSpec, Plan

PLAN = """\
version = 1
[[jobs]]
name = "release"
trigger = "approved"
handler = "render"
inputs = ["schedule:v1"]
route = "public.news"
isolation = "schedule-run"
"""

SECOND = """\
[[jobs]]
name = "review"
trigger = "request"
handler = "summarize"
inputs = ["roster", "notes"]
route = "staff"
isolation = "review_run"
timeout = 2.5
required = 0
"""


class PlanTests(TestCase):
    def setUp(self) -> None:
        self.release = JobSpec(
            "release", "approved", ("schedule:v1",), "render", "public.news", "schedule-run"
        )
        self.review = JobSpec(
            "review", "request", ("roster", "notes"), "summarize", "staff", "review_run", 0, 2.5
        )

    def test_round_trip_from_toml_preserves_order_and_defaults(self) -> None:
        plan = Plan.from_toml(PLAN + SECOND)
        self.assertEqual(plan, Plan((self.release, self.review)))
        self.assertEqual(plan.jobs[0].timeout, 30.0)
        self.assertEqual(plan.jobs[0].required, 1)
        self.assertEqual(Plan.from_toml(PLAN + "timeout = 3").jobs[0].timeout, 3.0)
        self.assertRaises(FrozenInstanceError, setattr, plan, "jobs", ())
        self.assertRaises(FrozenInstanceError, setattr, plan.jobs[0], "route", "other")

    def test_strict_version_and_document_shape(self) -> None:
        for value in ("true", "1.0", '"1"', "0", "2"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                Plan.from_toml(PLAN.replace("version = 1", f"version = {value}"))
        for document in (
            "",
            "version = 1",
            "version = 1\njobs = []",
            "version = 1\njobs = [1]",
            PLAN.replace("version = 1", ""),
            PLAN.replace("[[jobs]]", "[jobs]"),
            "shared_cache = true\n" + PLAN,
            PLAN + "name = 'duplicate-key'",
            PLAN + SECOND + "depends_on = ['release']",
            PLAN + "on_error = 'cancel_all'",
            PLAN + "limits.max = 10",
        ):
            with self.subTest(document=document), self.assertRaises(ValueError):
                Plan.from_toml(document)

    def test_required_fields_and_inputs(self) -> None:
        for field in ("name", "handler", "trigger", "inputs", "route", "isolation"):
            document = "\n".join(line for line in PLAN.splitlines() if not line.startswith(field))
            with self.subTest(missing=field), self.assertRaises(ValueError):
                Plan.from_toml(document)
        for value in ("'abc'", "[1]", "['x', false]", "['x','x']", "[['x']]", "[' bad']"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                Plan.from_toml(PLAN.replace('["schedule:v1"]', value))
        with self.assertRaises(ValueError):
            Plan.from_toml(PLAN.replace('"release"', "1"))

    def test_all_identifiers_are_machine_codes(self) -> None:
        codes = ("release", "approved", "render", "schedule:v1", "public.news", "schedule-run")
        for original in codes:
            for value in ("", "a b", "../config", "name ", "https://x", "a\tb", "发布"):
                with self.subTest(field=original, value=value), self.assertRaises(ValueError):
                    Plan.from_toml(PLAN.replace(original, value))

    def test_no_aliasing_of_jobs_or_isolation_domains(self) -> None:
        for invalid in (
            replace(self.review, isolation=self.release.isolation),
            replace(self.review, name=self.release.name),
        ):
            with self.assertRaises(ValueError):
                Plan((self.release, invalid))
        with self.assertRaises(ValueError):
            Plan.from_toml(PLAN + SECOND.replace("review_run", "schedule-run"))

    def test_direct_construction_rejects_mutable_and_malformed_containers(self) -> None:
        with self.assertRaises(TypeError):
            Plan(cast(tuple[JobSpec, ...], [self.release]))
        with self.assertRaises(TypeError):
            Plan((cast(JobSpec, "release"),))
        with self.assertRaises(TypeError):
            replace(self.release, inputs=cast(tuple[str, ...], ["schedule"]))
        with self.assertRaises(ValueError):
            Plan(())

    def test_effect_count_and_timeout_are_strict(self) -> None:
        for value in (-1, 2, 10):
            with self.assertRaises(ValueError):
                replace(self.release, required=value)
        for seconds in (0, -0.5, inf, -inf, nan, 10**400):
            with self.assertRaises(ValueError):
                replace(self.release, timeout=seconds)
        for field in (
            "required = true",
            "required = 1.0",
            "required = '1'",
            "timeout = false",
            "timeout = inf",
            "timeout = nan",
            "timeout = '2'",
        ):
            with self.subTest(field=field), self.assertRaises(ValueError):
                Plan.from_toml(PLAN + field)

    def test_bindings_cover_every_job_trigger_route_and_input(self) -> None:
        plan = Plan.from_toml(PLAN + SECOND)
        handlers = {"render", "summarize"}
        sources = {"approved", "request", "schedule:v1", "roster", "notes"}
        routes = {"public.news", "staff"}
        plan.validate(handlers, sources, routes)
        for missing in sources:
            with self.subTest(source=missing), self.assertRaises(ValueError):
                plan.validate(handlers, sources - {missing}, routes)
        with self.assertRaises(ValueError):
            plan.validate(handlers - {"summarize"}, sources, routes)
        with self.assertRaises(ValueError):
            plan.validate(handlers, sources, routes - {"staff"})
        with self.assertRaises(TypeError):
            plan.validate("render,summarize", sources, routes)

    def test_trigger_only_job_has_no_implicit_inputs(self) -> None:
        plan = Plan((replace(self.release, inputs=()),))
        plan.validate({"render"}, {"approved"}, {"public.news"})
        with self.assertRaises(ValueError):
            plan.validate({"render"}, set(), {"public.news"})
