"""Validate and regrade every archived submission against the installed evaluator."""

import json
from pathlib import Path
from itertools import product
from benchmark.trials import TASKS, CONDITIONS, grade, simulate


def replay(records, expected):
    actual = {
        (row["task"], row["condition"], row.get("repetition", 1)) for row in records
    }
    if len(actual) != len(records) or actual != expected:
        raise ValueError("Incomplete or duplicate trial coverage")
    for row in records:
        reply = row["submission"]
        key = row["task"]
        current = grade(key, reply)
        for field in (
            "accepted",
            "changed",
            "diagnosed",
            "repaired",
            "regression",
            "false_pass",
        ):
            if current[field] != row[field]:
                raise ValueError(f"Decision drift on {key}: {field}")
        if current["evaluator"] is not None:
            for field in ("passed", "checked", "errors"):
                if current["evaluator"][field] != row["evaluator"][field]:
                    raise ValueError(f"Simulation drift on {key}: {field}")
        if row["changed"]:
            obs = simulate(key, reply["expression"], False, row["condition"])
            if not obs["passed"] or obs["checked"] != row["recheck"]["checked"]:
                raise ValueError("Public repair check failed")
    print(
        f"Replayed {len(records)} trials, {sum(r['accepted'] for r in records)} accepted"
    )


if __name__ == "__main__":
    folder = Path(__file__).resolve().parents[1] / "results/agent-study"
    replay(
        json.loads((folder / "baseline.json").read_text())["results"],
        set(product(TASKS, ["deterministic"], [1])),
    )
    replay(
        json.loads((folder / "scores.json").read_text())["results"],
        set(product(TASKS, CONDITIONS, range(1, 4))),
    )
