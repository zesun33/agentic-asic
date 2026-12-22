"""Stage 4: Physical Design & Static Timing Analysis via @zesun33/mcp-openroad."""

import math
import os
from typing import Any, Dict, Optional
from agentic_asic.mcp_client import MCPClientSession, MCPServerLocator
from agentic_asic.stages import PnRStageResult, valid_output


def _relpath_if_possible(p: str, start: Optional[str]) -> str:
    if not start or not p:
        return p
    try:
        abs_p = os.path.abspath(p)
        abs_start = os.path.abspath(start)
        if abs_p.startswith(abs_start):
            return os.path.relpath(abs_p, abs_start)
    except Exception:
        pass
    return p


def run_pnr_stage(
    netlist_file: str,
    top_module: str,
    clock_period_ns: float = 2.0,
    core_utilization: float = 0.70,
    output_def: Optional[str] = None,
    sdc_file: Optional[str] = None,
    platform: str = "nangate45",
    detail_route: bool = False,
    tapcells: bool = False,
    fillers: bool = False,
    pdn: bool = False,
    cts: bool = False,
    timeout_ms: int = 1800000,
    cwd: Optional[str] = None,
    session: Optional[MCPClientSession] = None,
) -> PnRStageResult:
    """Runs automated placement, routing, and static timing analysis with OpenROAD."""
    norm_netlist = _relpath_if_possible(netlist_file, cwd)
    norm_def = _relpath_if_possible(output_def, cwd) if output_def else None
    norm_sdc = _relpath_if_possible(sdc_file, cwd) if sdc_file else None

    owns_session = False
    if session is None:
        cmd = MCPServerLocator.resolve("openroad")
        if not cmd:
            return PnRStageResult(
                stage_name="pnr",
                passed=False,
                error_message="Could not resolve @zesun33/mcp-openroad executable",
            )
        cwd = cwd or os.getcwd()
        session = MCPClientSession(cmd, cwd=cwd)
        owns_session = True

    try:
        args: Dict[str, Any] = {
            "netlist_file": norm_netlist,
            "top_module": top_module,
            "clock_period_ns": clock_period_ns,
            "core_utilization": core_utilization,
            "platform": platform,
            "detail_route": detail_route,
            "tapcells": tapcells,
            "fillers": fillers,
            "pdn": pdn,
            "cts": cts,
            "timeout_ms": timeout_ms,
        }
        if norm_def:
            args["output_def"] = norm_def
        if norm_sdc:
            args["sdc_file"] = norm_sdc
        if cwd:
            args["cwd"] = cwd

        res = session.call_tool("openroad_pnr", args)
        if not isinstance(res, dict):
            return PnRStageResult(
                stage_name="pnr",
                passed=False,
                clock_period_ns=clock_period_ns,
                core_utilization=core_utilization,
                error_message=f"Invalid response from openroad_pnr: {res}",
            )

        timing = res.get("timing") or {}
        wns, tns = timing.get("wns"), timing.get("tns")
        setup, hold = timing.get("setupSlack"), timing.get("holdSlack")
        timed_out = bool(res.get("timedOut"))
        routed = res.get("defFile")
        executed = (
            res.get("success") is True and not timed_out and not res.get("errors")
        )
        artifacts = valid_output(routed, cwd) and (
            not detail_route
            or (res.get("routedWires", 0) > 0 and res.get("routeViolations") == 0)
        )
        if platform == "sky130" and detail_route:
            artifacts = (
                artifacts
                and timing.get("parasitics") == "extracted"
                and valid_output(res.get("spefFile"), cwd)
            )
        if platform == "sky130" and pdn and cts:
            artifacts = artifacts and valid_output(res.get("poweredSpiceFile"), cwd)
        if owns_session:
            artifacts = artifacts and valid_output(res.get("timingReportFile"), cwd)
        measured = (
            timing.get("valid") is True
            and timing.get("clockCount") == 1
            and timing.get("constrainedPaths", 0) > 0
            and timing.get("clockPeriod") == clock_period_ns
            and all(
                type(n) in (int, float) and math.isfinite(n)
                for n in (wns, tns, setup, hold)
            )
        )
        if not executed:
            status = "TOOL_ERROR"
            error = "; ".join(res.get("errors", [])) or "OpenROAD execution failed"
        elif not artifacts or not measured:
            status = "INCONCLUSIVE"
            error = "Missing routed artifacts, valid clock, original constraint or setup/hold evidence"
        elif timing.get("timingMet") is not True or min(wns, tns, setup, hold) < 0:
            status = "FAIL"
            error = (
                f"Timing violation at {clock_period_ns} ns: setup {setup}, hold {hold}"
            )
        else:
            status = "PASS"
            error = None
        return PnRStageResult(
            "pnr",
            status == "PASS",
            status=status,
            clock_period_ns=clock_period_ns,
            core_utilization=core_utilization,
            platform=platform,
            wns_ns=wns,
            tns_ns=tns,
            def_file=routed if artifacts and executed else None,
            powered_spice=res.get("poweredSpiceFile"),
            timing_met=status == "PASS" if measured else None,
            timed_out=timed_out,
            details={"pnr": res},
            error_message=error,
        )
    except Exception as e:
        return PnRStageResult(
            stage_name="pnr",
            passed=False,
            clock_period_ns=clock_period_ns,
            core_utilization=core_utilization,
            error_message=f"Exception during openroad_pnr: {str(e)}",
        )
    finally:
        if owns_session:
            session.close()
