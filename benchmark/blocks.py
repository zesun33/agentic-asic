"""Offline file exchange for replicated, blinded sessions. Only send the packet to each participant."""

import argparse
import hashlib
import json
from pathlib import Path
import random
import time

from benchmark.trials import evaluate, save, signature, simulate, TASKS, assignments


def read(path):
    return json.loads(path.read_text())


def blocks(root):
    manifest = assignments(root)
    groups = {}
    for job in manifest["jobs"]:
        groups.setdefault((job["condition"], job["repetition"]), []).append(job)
    for idx, ((condition, rep), jobs) in enumerate(groups.items(), 1):
        random.Random(381 + rep).shuffle(jobs)
        yield root / f"packet-{idx}", condition, rep, dict(zip("ABCDEF", jobs))


def packet_for(root, mapping):
    packet = {}
    for label, job in mapping.items():
        prompt = root / job["workspace"] / "input.json"
        if hashlib.sha256(prompt.read_bytes()).hexdigest() != job["input_hash"]:
            raise ValueError("Modified job")
        data = read(prompt)
        if "guidance" in data:
            packet["guidance"] = data.pop("guidance")
        data["diagnoses"] = sorted(data["diagnoses"])
        packet[label] = data
        data["instructions"] = (
            data["instructions"].split("You may first request")[0]
            + "Return JSON containing diagnosis"
            + data["instructions"].split("Return JSON containing diagnosis")[1]
        )
    return packet


def prepare(root):
    for path, condition, rep, mapping in blocks(root):
        path.mkdir()
        save(path / "questions.json", packet_for(root, mapping))


def score(root, model):
    rows = []
    for path, condition, rep, mapping in blocks(root):
        if read(path / "questions.json") != packet_for(root, mapping):
            raise ValueError("Participant packet was changed")
        response = read(path / "answers.json")
        if set(response) != set(mapping):
            raise ValueError("Incomplete response: " + path.name)
        elapsed = (path / "answers.json").stat().st_mtime - (
            path / "start"
        ).stat().st_mtime
        if elapsed <= 0:
            raise ValueError("Missing start time")
        for label, job in mapping.items():
            key = job["task"]
            reply = response[label]
            expr = reply.get("expression") if isinstance(reply, dict) else None
            started = time.monotonic()
            changed = expr != TASKS[key][2]
            try:
                obs = (
                    simulate(key, expr, False, condition)
                    if changed and TASKS[key][2] is not None
                    else None
                )
            except ValueError as exc:
                obs = {"passed": False, "rejected": str(exc)}
            row = evaluate(
                key,
                condition,
                reply,
                started,
                int(expr is not None) + int(changed),
                model,
            )
            if obs and not obs.get("passed"):
                row["accepted"] = False
            row.update(
                repetition=rep,
                block=path.name,
                session_seconds=round(elapsed, 3),
                recheck=obs,
                initial_seconds=round(job["initial_seconds"], 3),
            )
            rows.append(row)
    if len(rows) != len({(r["task"], r["condition"], r["repetition"]) for r in rows}):
        raise ValueError("Duplicate assignments")
    save(root / "scores.json", dict(evaluator=signature(), results=rows))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("mode", choices=["prepare", "score"])
    p.add_argument("root", type=Path)
    p.add_argument("--model")
    args = p.parse_args()
    if args.mode == "prepare":
        prepare(args.root)
    else:
        if not args.model:
            p.error("Identify the model")
        score(args.root, args.model)
