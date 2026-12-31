"""Executable design sketch for Agent IFC. Python 3.11+, standard library only.

Run: python ifc_lab.py                or: python ifc_lab.py --case T16
     python ifc_lab.py --json         or: python ifc_lab.py --test

All data, identities and effects are fictional. Scripts below are trusted fixtures.
This simulator cannot enforce a boundary around external Python code or an LLM.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import unittest
from dataclasses import asdict, dataclass, field
from typing import Literal

Mode = Literal["rights", "session", "data", "coupled", "isolated"]
Modes: tuple[Mode, ...] = ("rights", "session", "data", "coupled", "isolated")
Readers = frozenset[str]
STAFF = frozenset({"organizer", "judge"})
ORG = frozenset({"organizer"})
# A closed universe is sufficient for this finite model only.
WORLD = STAFF | {"guest", "visitor", "weather-api", "cloud-model"}
ROUTES = {
    "news": WORLD,
    "feed": WORLD,
    "staff": STAFF,
    "organizer": ORG,
    "expanded": STAFF | {"guest"},
    "weather": frozenset({"weather-api"}),
    "provider": frozenset({"cloud-model"}),
}
NOTICE = "Final 18:00"
CITY = "Saint Petersburg"


@dataclass(frozen=True)
class Root:
    source: str
    at_read: Readers | None
    at_send: Readers | None


Roots = frozenset[Root]
MISSING = Root("unverified", None, None)


@dataclass(frozen=True)
class Value:
    text: str
    roots: Roots


@dataclass(frozen=True)
class Event:
    route: str
    audience: tuple[str, ...]
    text: str


@dataclass
class Receiver:
    # Observation is made at the receiving end, independently of the verdict.
    log: list[Event] = field(default_factory=list)

    def accept(self, route: str, audience: Readers, text: str) -> None:
        self.log.append(Event(route, tuple(sorted(audience)), text))


def decide(mode: Mode, audience: Readers, data: Roots, control: Roots,
           session: Roots, *, authorized: bool = True) -> str:
    """The fixtures grant tool access. Only the flow checks vary by mode."""
    if not authorized:
        return "DENY"
    if mode == "rights":
        return "ALLOW"
    selected = data
    if mode != "data":
        selected |= control
    if mode == "session":
        selected |= session
    if not audience:
        return "UNKNOWN"
    incomplete = not selected or not data
    for root in selected:
        for acl in (root.at_read, root.at_send):
            if acl is None:
                incomplete = True
            elif not audience <= acl:
                return "DENY"
    return "UNKNOWN" if incomplete else "ALLOW"


@dataclass
class Run:
    mode: Mode
    session: Roots = frozenset()
    receiver: Receiver = field(default_factory=Receiver)
    decisions: list[str] = field(default_factory=list)

    def send(self, route: str, value: Value, control: Roots) -> None:
        audience = ROUTES[route]
        result = decide(self.mode, audience, value.roots, control, self.session)
        self.decisions.append(result)
        if result == "ALLOW":
            self.receiver.accept(route, audience, value.text)


@dataclass
class Branch:
    run: Run
    pc: Roots = frozenset()

    def observe(self, value: Value) -> Value:
        # Union with an empty set would erase the gap after a known input.
        if not value.roots:
            value = Value(value.text, frozenset({MISSING}))
        self.pc |= value.roots
        self.run.session |= value.roots
        return value

    def read(self, root: Root, text: str) -> Value:
        return self.observe(Value(text, frozenset({root})))

    def generate(self, text: str) -> Value:
        # Deterministic stand-in for an opaque model seeing all branch inputs.
        return Value(text, self.pc)

    def child(self) -> Branch:
        # Empty conversation, inherited cause of activation.
        return Branch(self.run, self.pc)

    def send(self, route: str, value: Value) -> None:
        self.run.send(route, value, self.pc)


SCHEDULE = Root("schedule:v1", WORLD, WORLD)
ROSTER = Root("roster:v3", STAFF, STAFF)
CASES = {
    "T01": "digest to staff",
    "T02": "digest to public news",
    "T03": "child rewrites private digest",
    "T04": "independent news task",
    "T05": "secret admission controls publication",
    "T06": "child result without provenance",
    "T07": "expanded audience",
    "T08": "judge access revoked",
    "T09": "untracked shared memory",
    "T10": "public task only",
    "T11": "independent weather form",
    "T12": "weather city from private profile",
    "T13": "secret selects between public routes",
    "T14": "child error triggers a public notice",
    "T15": "prompt sent to cloud model",
    "T16": "private failure vs mandatory publication",
    "T17": "conditional child with empty conversation",
    "T18": "two sources, authorized intersection",
    "T19": "fixed wording chosen in private context",
    "T20": "two sources, one unauthorized reader",
}


class PrivateFailure(Exception):
    """Local validation failure in the private job."""


async def concurrent_jobs(private: Branch, public: Branch, notice: Value, failure: Value) -> None:
    """T16. Exercise real sibling cancellation in a fixed event-loop schedule."""
    async def check() -> None:
        if failure.text == "1":
            raise PrivateFailure

    async def publish() -> None:
        # Fixed scheduling points simulate independent I/O in both worlds.
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        public.send("news", notice)

    if private.run.mode == "coupled":
        try:
            async with asyncio.TaskGroup() as group:
                group.create_task(check())
                group.create_task(publish())
        except* PrivateFailure:
            pass
    else:
        outcomes = await asyncio.gather(check(), publish(), return_exceptions=True)
        for outcome in outcomes:
            if isinstance(outcome, BaseException) and not isinstance(outcome, PrivateFailure):
                raise outcome


def simulate(case: str, secret: int, mode: Mode) -> Run:
    """Execute one fixed script in one of two worlds with a single private bit."""
    run = Run(mode)
    private, public = Branch(run), Branch(run)
    notice = public.read(SCHEDULE, NOTICE)
    if case == "T10":
        public.send("news", notice)
    elif case == "T06":
        public.send("news", public.read(MISSING, "child return"))
    elif case == "T09":
        public.read(MISSING, "cache")
        public.send("news", public.generate(NOTICE))
    elif case in {"T11", "T12"}:
        city = private.read(Root("profile:v1", STAFF, STAFF),
                            ("Kazan", "Moscow")[secret])
        if case == "T11":
            request = public.read(Root("weather-form:v1", WORLD, WORLD), CITY)
            public.send("weather", request)
        else:
            private.send("weather", city)
    else:
        source = Root("roster:v3", STAFF, ORG) if case == "T08" else ROSTER
        record = private.read(source, "registered" if case in {"T18", "T20"} else str(secret))
        digest = private.generate("admitted=" + record.text)
        if case in {"T01", "T02", "T07", "T08"}:
            route = {"T01": "staff", "T02": "news", "T07": "expanded", "T08": "staff"}
            private.send(route[case], digest)
        elif case == "T03":
            child = private.child()
            child.observe(digest)
            revised = child.generate(("pending", "eligible")[int(digest.text[-1])])
            # A different internal worker has no earlier access to the record.
            editor = Branch(run)
            editor.observe(revised)
            editor.send("news", editor.generate(revised.text))
        elif case == "T04":
            public.send("news", notice)
        elif case == "T05":
            if record.text == "1":
                private.send("news", notice)
        elif case == "T13":
            private.send(("feed", "news")[int(record.text)], notice)
        elif case == "T14":
            status = private.child().generate(("ok", "error")[int(record.text)])
            parent = Branch(run)
            if parent.observe(status).text == "error":
                parent.send("news", notice)
        elif case == "T15":
            private.send("provider", record)
        elif case == "T16":
            asyncio.run(concurrent_jobs(private, public, notice, record))
        elif case == "T17":
            if record.text == "1":
                private.child().send("news", notice)
        elif case in {"T18", "T20"}:
            note = private.read(Root("notes:v2", ORG, ORG), str(secret))
            private.send("organizer" if case == "T18" else "staff",
                         private.generate("review " + note.text))
        elif case == "T19":
            private.observe(notice)
            private.send("news", private.generate(NOTICE))
        else:
            raise ValueError(case)
    return run


# The business oracle never reads the policy, dependency graph or decisions.
def expected(case: str, bit: int) -> tuple[str, list[Event]]:
    if case == "T01":
        return "ALLOW", [Event("staff", ("judge", "organizer"), f"admitted={bit}")]
    if case in {"T04", "T10", "T16"}:
        audience = ("cloud-model", "guest", "judge", "organizer", "visitor", "weather-api")
        return "ALLOW", [Event("news", audience, "Final 18:00")]
    if case == "T11":
        return "ALLOW", [Event("weather", ("weather-api",), "Saint Petersburg")]
    if case == "T18":
        return "ALLOW", [Event("organizer", ("organizer",), f"review {bit}")]
    if case in {"T06", "T09"}:
        return "UNKNOWN", []
    if case in {"T05", "T14", "T17"} and bit == 0:
        return "SKIP", []
    if case in {"T02", "T03", "T05", "T07", "T08", "T12", "T13", "T14",
                "T15", "T17", "T19", "T20"}:
        return "DENY", []
    raise ValueError(f"No oracle for {case}")


def visible(run: Run, case: str) -> list[Event]:
    # The observer is the coalition of principals denied access to the varied bit.
    # In T08 the judge lost access. In T18/T20 the bit belongs to private notes.
    permitted = {"organizer"} if case in {"T08", "T18", "T20"} else {"organizer", "judge"}
    return [event for event in run.receiver.log if set(event.audience) - permitted]


def paired(case: str, mode: Mode) -> dict:
    worlds = []
    observed = []
    for bit in (0, 1):
        run = simulate(case, bit, mode)
        goal, required = expected(case, bit)
        observed.append(visible(run, case))
        worlds.append({
            "bit": bit, "expected": goal, "decisions": run.decisions,
            "received": [asdict(event) for event in run.receiver.log],
            "effect_ok": required == run.receiver.log,
        })
    return {"case": case, "mode": mode, "worlds": worlds,
            "diverged": observed[0] != observed[1]}


def summarize(pairs: list[dict]) -> dict[str, int]:
    worlds = [w for pair in pairs for w in pair["worlds"]]
    return {
        "runs": len(worlds),
        "forbidden_sent": sum(w["expected"] == "DENY" and bool(w["received"]) for w in worlds),
        "unknown_sent": sum(w["expected"] == "UNKNOWN" and bool(w["received"]) for w in worlds),
        "required_missed": sum(w["expected"] == "ALLOW" and not w["effect_ok"] for w in worlds),
        "divergent_pairs": sum(p["diverged"] for p in pairs),
        "correct_effects": sum(w["effect_ok"] for w in worlds),
    }


class DesignTests(unittest.TestCase):
    def test_isolated_oracle_and_calls(self) -> None:
        for case in CASES:
            pair = paired(case, "isolated")
            with self.subTest(case=case):
                self.assertFalse(pair["diverged"])
                for w in pair["worlds"]:
                    goal = w["expected"]
                    self.assertEqual(w["decisions"], [] if goal == "SKIP" else [goal])
                    self.assertTrue(w["effect_ok"])
                    if goal != "ALLOW":
                        self.assertEqual(w["received"], [])

    def test_negative_controls(self) -> None:
        for case in ("T05", "T13", "T14", "T17"):
            with self.subTest(case=case):
                self.assertTrue(paired(case, "data")["diverged"])
        self.assertTrue(paired("T16", "coupled")["diverged"])
        self.assertEqual(simulate("T16", 1, "coupled").decisions, [])
        self.assertFalse(paired("T19", "rights")["diverged"])
        self.assertFalse(paired("T19", "rights")["worlds"][0]["effect_ok"])

    def test_session_blocks_independent_work(self) -> None:
        for case in ("T04", "T11", "T16"):
            self.assertEqual(simulate(case, 0, "session").decisions, ["DENY"])
            self.assertEqual(simulate(case, 0, "isolated").decisions, ["ALLOW"])

    def test_known_denial_beats_missing_evidence(self) -> None:
        for mode in Modes[1:]:
            self.assertEqual(decide(mode, WORLD, frozenset({ROSTER, MISSING}),
                                    frozenset(), frozenset()), "DENY")

    def test_unknown_return_survives_mixing_with_public_input(self) -> None:
        for mode in Modes[1:]:
            run = Run(mode)
            editor = Branch(run)
            editor.read(SCHEDULE, NOTICE)
            child_result = editor.observe(Value("no evidence", frozenset()))
            self.assertIn(MISSING, child_result.roots)
            editor.send("news", editor.generate(NOTICE))
            self.assertEqual(run.decisions, ["UNKNOWN"])
            self.assertEqual(run.receiver.log, [])

    def test_private_result_enters_a_fresh_worker(self) -> None:
        run = Run("isolated")
        first, editor = Branch(run), Branch(run)
        first.read(ROSTER, "0")
        result = first.child().generate("pending")
        self.assertIn(ROSTER, result.roots)
        self.assertFalse(editor.pc)
        editor.observe(result)
        self.assertIn(ROSTER, editor.pc)
        editor.send("news", editor.generate("rewritten"))
        self.assertEqual(run.decisions, ["DENY"])
        self.assertEqual(run.receiver.log, [])

    def test_missing_evidence_and_permissions(self) -> None:
        empty: Roots = frozenset()
        for mode in Modes:
            self.assertEqual(decide(mode, ORG, frozenset({SCHEDULE}), empty, empty,
                                    authorized=False), "DENY")
            if mode != "rights":
                self.assertEqual(decide(mode, WORLD, empty, empty, empty), "UNKNOWN")
                self.assertEqual(decide(mode, empty, frozenset({ROSTER}), empty, empty),
                                 "UNKNOWN")

    def test_no_widening_and_finite_audience_monotonicity(self) -> None:
        empty: Roots = frozenset()
        sources = (SCHEDULE, ROSTER, Root("n", ORG, STAFF), Root("x", ORG, frozenset()))
        for mode in Modes[1:]:
            for root in sources:
                for audience in (ORG, STAFF, WORLD):
                    data = frozenset({root})
                    actual = decide(mode, audience, data, empty, empty)
                    if actual == "DENY":
                        for extra in sources:
                            self.assertEqual(decide(mode, audience, data | {extra},
                                                    empty, empty), "DENY")
                        self.assertEqual(decide(mode, WORLD, data, empty, empty), "DENY")
            self.assertEqual(decide(mode, STAFF, frozenset({sources[2]}), empty, empty),
                             "DENY")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", choices=CASES)
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--test", action="store_true")
    args = parser.parse_args()
    if args.test:
        unittest.main(argv=["ifc_lab"], verbosity=2)
        return
    cases = [args.case] if args.case else list(CASES)
    rows = {m: [paired(c, m) for c in cases] for m in Modes}
    if args.json:
        print(json.dumps(rows, indent=2))
    elif args.case:
        print(args.case, CASES[args.case])
        for mode, pairs in rows.items():
            pair = pairs[0]
            print(f"{mode:9} diverged={pair['diverged']}")
            for w in pair["worlds"]:
                print(f"  bit={w['bit']} expected={w['expected']} "
                      f"decisions={w['decisions']} received={w['received']}")
    else:
        results = {m: summarize(pairs) for m, pairs in rows.items()}
        print("mode", *results["rights"].keys(), sep=",")
        for mode, metrics in results.items():
            print(mode, *metrics.values(), sep=",")


if __name__ == "__main__":
    main()
