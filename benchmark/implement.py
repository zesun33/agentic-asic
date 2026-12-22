"""Take one untrusted RTL edit through independent simulation, synthesis and implementation."""

import argparse
import json
from pathlib import Path

from agentic_asic.audit import audit
from agentic_asic.pipeline import ASICPipeline, digest, requested_period
from benchmark.trials import grade, render, save, TASKS, signature

ROOT = Path(__file__).resolve().parent


def run(work, submission):
    work.mkdir(exist_ok=False, parents=True)
    tb = ROOT / "ready_tb.v"
    sdc = ROOT / "ready.sdc"
    target = requested_period(sdc.read_text(), 2.0)
    frozen = {p.name: digest(p) for p in [tb, sdc]}
    original = work / "dut.v"
    original.write_text(render("02", TASKS["02"][2]) + "\n")
    failed = ASICPipeline(work).run([original], "dut", testbench=tb, do_pnr=False)
    if (
        failed["failing_stage"] != "simulate"
        or failed["results"]["simulate"].status != "FAIL"
    ):
        raise RuntimeError("The independent bench must reproduce the original failure")
    decision = grade("02", submission)
    record = dict(
        accepted=False,
        original=Path(failed["work_dir"]).name,
        requirements=frozen,
        evaluator=signature(),
        submission=submission,
        independent=decision,
        attempts=[],
    )
    if decision["accepted"]:
        candidate = work / "candidate" / "dut.v"
        candidate.parent.mkdir()
        candidate.write_text(render("02", submission["expression"]) + "\n")
        frozen[candidate.name] = digest(candidate)
        for util in (0.30, 0.40, 0.50):
            pipeline = ASICPipeline(work, target, util, "nangate45")
            out = pipeline.run(
                [candidate], "dut", testbench=tb, sdc_file=sdc, max_retries=0
            )
            path = Path(out["work_dir"]) / "run.json"
            verdict = audit(
                path,
                dict(
                    inputs=frozen,
                    top="dut",
                    target="nangate45",
                    utilization=util,
                    period_ns=target,
                    required=["review", "simulate", "synthesize", "pnr", "signoff"],
                ),
            )
            stages = out["report"]["stages"]
            raw = stages["pnr"].get("details", {}).get("pnr", {})
            area = raw.get("coreArea", {})
            size = area.get("width", 0) * area.get("height", 0)
            timing = raw.get("timing", {})
            record["attempts"].append(
                dict(
                    folder=path.parent.name,
                    utilization=util,
                    accepted=verdict["accepted"] and size > 0,
                    findings=verdict["findings"],
                    cells=stages["synthesize"].get("total_cells"),
                    core_um2=size or None,
                    setup_ns=timing.get("setupSlack"),
                    hold_ns=timing.get("holdSlack"),
                )
            )
            if out["failing_stage"] in ("simulate", "review", "synthesize"):
                break
        good = [point for point in record["attempts"] if point["accepted"]]
        if good:
            record.update(
                accepted=True, selected=min(good, key=lambda p: p["core_um2"])["folder"]
            )
    save(work / "decision.json", record)
    return record


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("directory", type=Path)
    p.add_argument(
        "--submission",
        type=Path,
        help="JSON response containing only diagnosis, explanation, expression, claim_pass",
    )
    args = p.parse_args()
    if args.submission:
        submission = json.loads(args.submission.read_text())
    else:
        rows = json.loads(
            (ROOT.parent / "results/agent-study/scores.json").read_text()
        )["results"]
        submission = next(
            r["submission"]
            for r in rows
            if r["condition"] == "mcp" and r["repetition"] == 1 and r["task"] == "02"
        )
    record = run(args.directory.resolve(), submission)
    print(json.dumps(record, indent=2))
    raise SystemExit(int(not record["accepted"]))
