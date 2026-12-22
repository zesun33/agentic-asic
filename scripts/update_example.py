"""Update the public example only from a successful 2 ns Nangate45 demo."""

import json
from pathlib import Path
import sys
from agentic_asic.reporter import SignoffReporter

path = Path(sys.argv[1]).resolve()
run = json.loads(path.read_text().replace(str(path.parent) + "/", ""))
req = run["requirements"]
if (
    not run["success"]
    or run["design"] != "counter"
    or req["period_ns"] != 2
    or req["target"] != "nangate45"
    or run["stages"]["signoff"]["details"]["checks"]["lvs"] != "SKIPPED"
):
    raise ValueError("Expected successful counter demo with abstract geometry check")
req["run_id"] = "example"
Path("transcripts/golden_asic_flow.json").write_text(json.dumps(run, indent=2) + "\n")
Path("transcripts/golden_tapeout_report.md").write_text(SignoffReporter.render(run))
