"""Diagnose a large design before spending time on detailed routing."""

import json
from pathlib import Path
import argparse
from agentic_asic.pipeline import ASICPipeline
from agentic_asic.stages.pnr import run_pnr_stage
from dataclasses import asdict


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work-dir", required=True)
    parser.add_argument("--util", type=float, default=0.35)
    args = parser.parse_args()
    pipeline = ASICPipeline(
        work_dir=args.work_dir, core_utilization=args.util, target_pdk="sky130"
    )
    top = "regfile32x32"
    first = pipeline.run(
        [f"fixtures/{top}.v"],
        top,
        testbench=f"fixtures/{top}_tb.v",
        sdc_file="fixtures/regfile.sdc",
        do_pnr=False,
    )
    work = Path(first["work_dir"])
    print(work, flush=True)
    if not first["success"]:
        raise SystemExit("Front end failed")
    pnr = run_pnr_stage(
        f"{top}_synth.v",
        top,
        clock_period_ns=10.0,
        core_utilization=args.util,
        output_def="global.def",
        sdc_file="regfile.sdc",
        platform="sky130",
        detail_route=False,
        tapcells=True,
        fillers=True,
        pdn=True,
        cts=True,
        timeout_ms=300000,
        cwd=str(work),
    )
    (work / "global.json").write_text(
        json.dumps(dict(scope="global routing only", **asdict(pnr)), indent=2) + "\n"
    )
    print(pnr.status, pnr.error_message, pnr.details.get("pnr", {}).get("timing", {}))
    return int(not pnr.passed)


if __name__ == "__main__":
    raise SystemExit(main())
