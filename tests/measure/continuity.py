"""Resuming after an interruption: the plan and the count of a trial with people.

    continuity.py plan <people>          who does which task, with and without Continue, in which order
    continuity.py count <trials.jsonl>   the results of a trial, one line per interruption

A line of a trial: {"person", "task", "way": "continue"|"usual", "seconds": to the first correct action or null,
"false_starts", "missing_evidence", "reopened_only", "timeout"}. A window reopened and nothing more is not a success.
"""
import json
import statistics
import sys
from pathlib import Path

WAYS = ("continue", "usual")


def plan(people: int) -> list:
    """Two matched tasks; each person does one each way. Way first and task first turn over four people."""
    return [{"person": person + 1, "order": order + 1, "way": WAYS[(person + order) % 2], "task": "AB"[(person // 2 + order) % 2]}
            for person in range(people) for order in range(2)]


def count(trials: list) -> dict:
    found = {}
    for way in WAYS:
        rows = [row for row in trials if row["way"] == way]
        good = [row for row in rows if row.get("seconds") is not None and not row.get("timeout") and not row.get("reopened_only")]
        found[way] = {"interruptions": len(rows), "resumed": len(good),
                      "median_seconds": statistics.median(row["seconds"] for row in good) if good else None,
                      "false_starts": sum(row.get("false_starts", 0) for row in rows),
                      "missing_evidence": sum(row.get("missing_evidence", 0) for row in rows),
                      "timeouts": sum(bool(row.get("timeout")) for row in rows),
                      "reopened_only": sum(bool(row.get("reopened_only")) for row in rows)}
    return found


if __name__ == "__main__":
    what, given = sys.argv[1:]
    result = plan(int(given)) if what == "plan" else count(
        [json.loads(line) for line in Path(given).read_text(encoding="utf-8").splitlines() if line.strip()])
    print(json.dumps(result, indent=1))
