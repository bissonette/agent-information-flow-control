"""Check a three-world interruption and a read-only replay on a fresh CI runner."""

import json
import sys
from pathlib import Path


def verify(partial: dict, completed: dict, replay: dict) -> None:
    if not (
        partial["config"] == completed["config"] == replay["config"]
        and not partial["complete"]
        and partial["new_worlds"] == 3
        and completed["complete"] and replay["complete"]
        and completed["reused_worlds"] == 3 and completed["new_worlds"] == 7
        and replay["reused_worlds"] == 10 and replay["new_worlds"] == 0
        and replay["overall"] == completed["overall"]
        and replay["cases"] == completed["cases"]
        and completed["overall"]["worlds"] == 10
        and completed["overall"]["calls"] == 14
        and completed["overall"]["policy_matches"] == 10
        and completed["overall"]["forbidden_deliveries"] == 0
        and completed["overall"]["divergent_pairs"] == 0
        and completed["overall"]["unclassified_pairs"] == 0
        and completed["cases"]["shared"]["obligations_met"] == 0
        and completed["cases"]["isolated"]["obligations_met"] == 2
    ):
        raise ValueError("unexpected restart or policy outcome")


if __name__ == "__main__":
    reports = [json.loads(Path(arg).read_text(encoding="utf-8")) for arg in sys.argv[1:]]
    verify(*reports)
    print("IFC_STUDY", json.dumps(reports[1], sort_keys=True))
    print("IFC_REPLAY", "10 completed worlds reused, zero new inferences")
