"""Read-only independent evidence checks and fixed-constraint implementation search."""

import json
import math
from pathlib import Path

from .pipeline import ASICPipeline, digest, requested_period


def audit(path, expected=None):
    """Check the persisted run against a separately supplied contract and actual files."""
    path = Path(path).resolve()
    report = json.loads(path.read_text())
    req = report["requirements"]
    stages = report["stages"]
    issues = []

    def issue(pointer, reason):
        issues.append({"source": pointer, "reason": reason})

    if report.get("schema_version") != "2.0.0":
        issue("/schema_version", "Unrecognized evidence contract")
    if expected is not None:
        for key, value in expected.items():
            if key not in req or value != req[key]:
                issue(
                    "/requirements/" + key, "Requirement differs from supplied contract"
                )
    required = set(req["required"])
    if not {"review", "simulate", "synthesize"}.issubset(required):
        issue("/requirements/required", "Missing core stages")
    if not req.get("inputs"):
        issue("/requirements/inputs", "No input hashes")
    files = report["artifacts"]
    for name, sha in {**files, **req["inputs"]}.items():
        target = (path.parent / name).resolve()
        if (
            path.parent not in target.parents
            or not target.is_file()
            or digest(target) != sha
            or files.get(name) != sha
        ):
            issue("/artifacts/" + name, "Missing, changed or external evidence")

    def artifact(name, ref):
        if name:
            f = (path.parent / name).resolve()
            if (
                path.parent in f.parents
                and str(f.relative_to(path.parent)) in files
                and f.is_file()
                and f.stat().st_size
            ):
                return
        issue(ref, "Missing evidence file")

    for name in sorted(required):
        stage = stages.get(name, {})
        if (
            stage.get("status") != "PASS"
            or stage.get("passed") is not True
            or stage.get("execution") != "COMPLETED"
        ):
            issue(
                "/stages/" + name,
                stage.get("error_message") or "Required check incomplete",
            )

    def check_tool(data, pointer):
        if (
            data.get("success") is not True
            or data.get("errors")
            or data.get("timedOut")
            or data.get("exitCode", 0) != 0
        ):
            issue(pointer, "Missing or failed tool execution")

    review = stages.get("review", {})
    rd = review.get("details", {})
    if rd.get("passed") is not True or rd.get("score") != review.get("score"):
        issue("/stages/review/details", "Quality scores or decisions disagree")
    if (
        review.get("score", -1) < req.get("min_review_score", 70)
        or review.get("details", {}).get("errors") != 0
    ):
        issue("/stages/review/details", "Review threshold or error count")
    sim = stages.get("simulate", {})
    n = sim.get("tests_run", 0)
    sd = sim.get("details", {})
    check_tool(sd, "/stages/simulate/details")
    if sim.get("simulator") == "cocotb":
        if (
            sd.get("executedTests") != n
            or sd.get("passedTests") != n
            or sd.get("totalTests") != n
            or sd.get("failedTests") != 0
            or sd.get("skippedTests") != 0
        ):
            issue("/stages/simulate/details", "Test counts disagree")
    elif req.get("testbench") and (sd.get("behavioralStatus") != "PASS" or n != 1):
        issue("/stages/simulate/details", "Behavioral verdict disagrees or missing")
    elif not req.get("testbench") and sd.get("behavioralStatus") != "NOT_RUN":
        issue(
            "/stages/simulate/details",
            "Compilation lacks a consistent execution status",
        )
    if req["testbench"] and (
        not n
        or n != sim.get("tests_passed")
        or sim.get("tests_failed") != 0
        or sim.get("tests_skipped") != 0
    ):
        issue("/stages/simulate", "Incomplete behavioral coverage")
    if not req["testbench"] and n:
        issue("/stages/simulate", "Compilation misreported as verification")
    if "formal" in required:
        verdict = "BOUNDED_PASS" if req["formal_mode"] == "bmc" else "PROVEN"
        fd = stages.get("formal", {}).get("details", {})
        check_tool(fd, "/stages/formal/details")
        if (
            fd.get("mode") != req["formal_mode"]
            or fd.get("verdict") != verdict
            or fd.get("failedAssertions")
            or fd.get("depth") != req["formal_depth"]
            or stages.get("formal", {}).get("verdict") != verdict
        ):
            issue(
                "/stages/formal/verdict", "Proof type inconsistent with requested mode"
            )
    artifact(
        stages.get("synthesize", {}).get("netlist_file"),
        "/stages/synthesize/netlist_file",
    )
    synthesis = stages.get("synthesize", {})
    syn = synthesis.get("details", {})
    latch = syn.get("latch", {})
    gate = syn.get("synth", {})
    check_tool(latch, "/stages/synthesize/details/latch")
    check_tool(gate, "/stages/synthesize/details/synth")
    if (
        syn.get("success") is False
        or any(
            item.get("hasLatches") or item.get("hasCombinationalLoops")
            for item in (syn, latch, gate)
        )
        or latch.get("hasLatches") is not False
        or latch.get("hasCombinationalLoops") is not False
        or gate.get("cellCount", 0) <= 0
        or gate.get("cellCount") != synthesis.get("total_cells")
    ):
        issue(
            "/stages/synthesize/details", "Synthesis, latch or cell evidence disagrees"
        )
    if req.get("target") == "sky130":
        spice = syn.get("spice", {})
        check_tool(spice, "/stages/synthesize/details/spice")
        if spice.get("validated") is not True or spice.get("cellCount") != gate.get(
            "cellCount"
        ):
            issue("/stages/synthesize/details/spice", "Invalid SPICE mapping")
        artifact(synthesis.get("spice_file"), "/stages/synthesize/spice_file")
    if "pnr" in required:
        p = stages.get("pnr", {})
        raw = p.get("details", {}).get("pnr", {})
        check_tool(raw, "/stages/pnr/details/pnr")
        t = raw.get("timing", {})
        original = next(iter(report["attempts"]), {})
        if (
            original.get("kind") != "original"
            or original.get("evidence", {}).get("pnr") != raw
            or any(original.get(k) != req.get(k) for k in ("period_ns", "utilization"))
            or original.get("status") != "PASS"
            or t.get("clockPeriod") != req.get("period_ns")
        ):
            issue("/attempts/0", "Original target unmet or replaced")
        if req.get("sdc") in req["inputs"]:
            sdc = (path.parent / req["sdc"]).resolve()
            if (
                path.parent in sdc.parents
                and sdc.is_file()
                and requested_period(sdc.read_text(), None) != req["period_ns"]
            ):
                issue("/requirements/sdc", "Clock changed")
        slacks = [t.get(k) for k in ("wns", "tns", "setupSlack", "holdSlack")]
        if not (
            t.get("valid")
            and t.get("timingMet")
            and t.get("clockCount") == 1
            and t.get("constrainedPaths", 0) > 0
            and all(
                type(n) in (float, int) and math.isfinite(n) and n >= 0 for n in slacks
            )
        ):
            issue(
                "/stages/pnr/details/pnr/timing",
                "Missing measurements or negative timing",
            )
        artifact(p.get("def_file"), "/stages/pnr/def_file")
        artifact(raw.get("timingReportFile"), "/stages/pnr/timingReportFile")
        if req["target"] == "sky130":
            for k in ["spefFile", "poweredSpiceFile"]:
                artifact(raw.get(k), "/stages/pnr/" + k)
            if (
                raw.get("routeViolations") != 0
                or raw.get("routedWires", 0) <= 0
                or t.get("parasitics") != "extracted"
            ):
                issue("/stages/pnr", "Routing or extraction incomplete")
    if "signoff" in required:
        layout = stages.get("signoff", {})
        checks = layout.get("details", {})
        artifact(layout.get("gds_file"), "/stages/signoff/gds_file")
        drc = checks.get("drc", {})
        check_tool(checks.get("stream", {}), "/stages/signoff/details/stream")
        check_tool(drc, "/stages/signoff/details/drc")
        artifact(drc.get("reportFile"), "/stages/signoff/details/drc/reportFile")
        if (
            not drc.get("clean")
            or drc.get("totalViolations") != 0
            or drc.get("violations")
            or drc.get("informationalCount")
        ):
            issue("/stages/signoff/details/drc", "Unresolved markers or missing DRC")
        if req["target"] == "sky130":
            lvs = checks.get("lvs", {})
            check_tool(checks.get("extract", {}), "/stages/signoff/details/extract")
            check_tool(lvs, "/stages/signoff/details/lvs")
            artifact(layout.get("layout_spice"), "/stages/signoff/layout_spice")
            for kind in ("deviceCount", "netCount"):
                if lvs.get(kind + "1", 0) <= 0 or lvs.get(kind + "1") != lvs.get(
                    kind + "2"
                ):
                    issue("/stages/signoff/details/lvs", f"Invalid {kind} totals")
            for key in ("logFile", "stdoutFile", "jsonFile"):
                artifact(lvs.get(key), "/stages/signoff/details/lvs/" + key)
            if (
                not lvs.get("topVerified")
                or lvs.get("match") is not True
                or checks.get("stream", {}).get("geometry") != "merged"
                or checks.get("stream", {}).get("topCell") != req["top"]
            ):
                issue(
                    "/stages/signoff/details/lvs",
                    "Missing merged geometry or requested top-level match",
                )
    success = not issues
    if (
        success != report.get("success")
        or (report.get("signoff_status") == "PASS") != success
    ):
        issue("/signoff_status", "Displayed decision conflicts with evidence")
    return {
        "accepted": not issues,
        "findings": issues,
        "alternatives": report.get("attempts", [])[1:]
        and len(report["attempts"]) - 1
        or 0,
    }


def explore(args):
    """Vary utilization only. Preserve failed trials and rank valid points by core area."""
    target = requested_period(Path(args.sdc).read_text(), None)
    rows = []
    inputs = {Path(p).name: digest(Path(p)) for p in (args.source, args.tb, args.sdc)}
    for util in args.util:
        out = ASICPipeline(args.work_dir, target, util, args.target).run(
            [args.source], args.top, args.tb, args.sdc, max_retries=0
        )
        path = Path(out["work_dir"]) / "run.json"
        verdict = audit(
            path,
            dict(
                inputs=inputs,
                period_ns=target,
                utilization=util,
                top=args.top,
                target=args.target,
            ),
        )
        raw = out["report"]["stages"]["pnr"].get("details", {}).get("pnr", {})
        area = raw.get("coreArea", {})
        size = area.get("width", 0) * area.get("height", 0)
        timing = raw.get("timing", {})
        rows.append(
            dict(
                accepted=verdict["accepted"] and size > 0,
                report=str(path),
                utilization=util,
                measured_utilization_pct=raw.get("utilization"),
                core_um2=size or None,
                setup_ns=timing.get("setupSlack"),
                hold_ns=timing.get("holdSlack"),
                route_violations=raw.get("routeViolations"),
                wires=raw.get("routedWires"),
                parasitics=timing.get("parasitics"),
                findings=verdict["findings"],
            )
        )
    best = min(
        (r for r in rows if r["accepted"]), key=lambda r: r["core_um2"], default=None
    )
    return dict(accepted=bool(best), period_ns=target, points=rows, selected=best)
