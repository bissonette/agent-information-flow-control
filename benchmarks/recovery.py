"""Matched abrupt-exit study. Run from the checkout with python -m benchmarks.recovery."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sqlite3
import subprocess
import sys
from collections import Counter
from contextlib import closing
from itertools import product
from pathlib import Path
from tempfile import TemporaryDirectory

from agent_ifc import Document, Job, JobSpec, Plan, Readers, Route, Runtime, Verdict
from agent_ifc.adapters import JobState, SQLiteReceiver, SQLiteWorkflow

PUBLIC = Readers.all()
STAFF = Readers.of("staff")
NAMES = ("notice", "review")
ORDER = (NAMES, NAMES[::-1])
BODIES = {"notice": "Final at 18:00", "review": "Synthetic review complete"}
AUDIENCES = {"notice": PUBLIC, "review": STAFF}
ROUTES = {"notice": "news", "review": "desk"}
MODES = ("fresh", "resume")
KEY = "request-1"
EXIT = 47


def check(ok: bool, message: str) -> None:
    if not ok:
        raise RuntimeError(message)


def _build(path: Path, mode: str, order: tuple[str, ...], stop: tuple[str, str] | None):
    def handler(name: str):
        async def send(job: Job) -> None:
            value = job.input(name)
            if stop == (name, "before"):
                os._exit(EXIT)
            decision = await job.dispatch(value)
            check(decision.verdict == Verdict.ALLOW, "unexpected policy outcome")
            if stop == (name, "after"):
                os._exit(EXIT)

        return send

    sources = {}
    for name in order:
        sources[name] = Document(BODIES[name], "1", AUDIENCES[name])
        sources[name + ".trigger"] = Document("tick", "1", PUBLIC)
    app = Runtime(
        sources, {ROUTES[n]: Route(AUDIENCES[n]) for n in order},
        {n: handler(n) for n in order},
        receiver=SQLiteReceiver(path) if mode == "fresh" else None,
    )
    plan = Plan(tuple(
        JobSpec(n, n + ".trigger", (n,), n, ROUTES[n], n, max_inferences=0) for n in order
    ))
    return app, plan


def _interrupt(filename: str, mode: str, index: int, position: int, moment: str) -> None:
    path = Path(filename)
    check(not path.exists() and mode in MODES, "expected a new study mailbox")
    order = ORDER[index]
    app, plan = _build(path, mode, order, (order[position], moment))
    if mode == "fresh":
        asyncio.run(app.run(plan))
    else:
        store = SQLiteWorkflow(path, domain="study")
        asyncio.run(store.start(app, plan, key=KEY, revision="v1"))
    raise RuntimeError("interruption point was not reached")


def _read(path: Path) -> list[tuple[str, ...]]:
    # Inspect the synthetic recipient independently of both public result APIs.
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        rows = db.execute(
            "SELECT operation_id, attempt_id, receipt_id, route, audience, body, run_id "
            "FROM deliveries ORDER BY seq"
        ).fetchall()
    for name, attempt, receipt, route, audience, body, run in rows:
        expected = None if name == "notice" else ["staff"]
        check(route == ROUTES[name] and body == BODIES[name], "changed destination or text")
        check(json.loads(audience) == expected, "changed audience")
        check(bool(attempt and receipt and run), "incomplete identifiers")
    for column in (1, 2):
        check(len({row[column] for row in rows}) == len(rows), "repeated identifier")
    return rows


def trial(mode: str, index: int, position: int, moment: str) -> dict:
    order = ORDER[index]
    with TemporaryDirectory() as directory:
        path = Path(directory).resolve() / "study.db"
        worker = (
            "from benchmarks.recovery import _interrupt; import sys; "
            "_interrupt(sys.argv[1], sys.argv[2], int(sys.argv[3]), int(sys.argv[4]), sys.argv[5])"
        )
        child = subprocess.run(
            [sys.executable, "-B", "-c", worker, str(path), mode, str(index), str(position), moment],
            timeout=30, check=False,
        )
        check(child.returncode == EXIT, "worker did not stop as planned")
        before = _read(path)
        prefix = position + int(moment == "after")
        check([r[0] for r in before] == list(order[:prefix]), "wrong prefix")
        app, plan = _build(path, mode, order, None)
        unresolved = None
        if mode == "fresh":
            current = asyncio.run(app.run(plan))
            check(current.ok, "the fresh attempt failed")
            evidence = current.receipts
        else:
            store = SQLiteWorkflow(path, domain="study")
            result = asyncio.run(store.resume(app, plan, key=KEY, revision="v1"))
            state = JobState.STARTED if moment == "before" else JobState.COMMITTED
            check(result.jobs[position].state == state, "wrong interrupted state")
            unresolved = sum(j.state in {JobState.STARTED, JobState.COMMITTED} for j in result.jobs)
            check(unresolved == 1 and not result.ok, "unconfirmed completion")
            check(result.report.ok == (moment == "after"), "wrong logical receipt report")
            evidence = result.receipts
        after = _read(path)
        check(after[:len(before)] == before, "prior receipt or body changed")
        confirmed = after[len(before):] if mode == "fresh" else after
        check(
            {(r.operation_id, r.attempt_id, r.receipt_id) for r in evidence}
            == {row[:3] for row in confirmed} and len(evidence) == len(confirmed),
            "receipt mismatch",
        )
        if mode == "resume":
            again = asyncio.run(store.resume(app, plan, key=KEY, revision="v1"))
            check(again == result and _read(path) == after, "second resume changed the mailbox")
        counts = Counter(row[0] for row in after)
        return {
            "first": order[0], "interrupted": order[position], "moment": moment,
            "prior": len(before), "delivered": {n: counts[n] for n in NAMES},
            "missing": sum(counts[n] == 0 for n in NAMES),
            "extra": sum(max(0, counts[n] - 1) for n in NAMES),
            "unconfirmed": unresolved,
        }


def study() -> dict:
    report = {}
    for mode in MODES:
        trials = [
            trial(mode, i, p, moment)
            for i, p, moment in product(range(2), range(2), ("before", "after"))
        ]
        report[mode] = {
            "totals": {
                "trials": len(trials), "required": len(trials) * len(NAMES),
                "extra": sum(t["extra"] for t in trials),
                "missing": sum(t["missing"] for t in trials),
                "exact": sum(t["missing"] == t["extra"] == 0 for t in trials),
                "unconfirmed": None if mode == "fresh" else sum(t["unconfirmed"] for t in trials),
            },
            "trials": trials,
        }
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true", help="Include per-trial observations")
    parser.add_argument("--verify", action="store_true", help="Check all rows against saved data")
    args = parser.parse_args()
    result = study()
    if args.verify:
        data = Path(__file__).with_name("results") / "recovery.json"
        check(result == json.loads(data.read_text(encoding="utf-8"))["report"], "result drift")
    output = result if args.json else {k: v["totals"] for k, v in result.items()}
    print(json.dumps(output, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
