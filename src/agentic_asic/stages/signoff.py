"""Stage 6. Generic geometry smoke or full SKY130 layout checks."""

import os
from typing import Any, Dict, Optional
from agentic_asic.mcp_client import MCPClientSession, MCPServerLocator
from agentic_asic.stages import SignoffStageResult, valid_output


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


def run_signoff_stage(
    def_file: str,
    top_module: str,
    gds_file: Optional[str] = None,
    netlist_file: Optional[str] = None,
    pdk: Optional[str] = None,
    timeout_ms: int = 1800000,
    cwd: Optional[str] = None,
    session: Optional[MCPClientSession] = None,
) -> SignoffStageResult:
    """Streams DEF to GDSII, runs DRC, and optionally extract+LVS."""
    norm_def = _relpath_if_possible(def_file, cwd)
    norm_netlist = _relpath_if_possible(netlist_file, cwd) if netlist_file else None

    owns_session = False
    if session is None:
        cmd = MCPServerLocator.resolve("gds")
        if not cmd:
            return SignoffStageResult(
                stage_name="signoff",
                passed=False,
                error_message="Could not resolve @zesun33/mcp-gds executable",
            )
        cwd = cwd or os.getcwd()
        session = MCPClientSession(cmd, cwd=cwd)
        owns_session = True

    try:
        stream_args: Dict[str, Any] = {"def_file": norm_def, "timeout_ms": timeout_ms}
        if gds_file:
            stream_args["gds_file"] = gds_file
        if pdk:
            # PDK LEFs resolve foreign-technology macros (Sky130 DEFs fail
            # against the default Nangate45 LEFs with "Macro not found").
            stream_args["pdk"] = pdk
        if cwd:
            stream_args["cwd"] = cwd
        stream = session.call_tool("gds_stream_out", stream_args)
        if not isinstance(stream, dict) or not stream.get("success"):
            errs = (
                stream.get("errors", ["stream-out failed"])
                if isinstance(stream, dict)
                else [f"Invalid response: {stream}"]
            )
            return SignoffStageResult(
                stage_name="signoff",
                passed=False,
                error_message=f"GDS stream-out failed: {errs}",
            )

        out_gds = stream.get("gdsFile")
        details = {"stream": stream}
        if not valid_output(out_gds, cwd) or (
            pdk
            and (
                stream.get("geometry") != "merged"
                or stream.get("topCell") != top_module
            )
        ):
            return SignoffStageResult(
                "signoff",
                False,
                status="INCONCLUSIVE",
                error_message="Missing GDS, top cell or merged geometry",
                details=details,
            )

        def call(tool, **kwargs):
            if cwd:
                kwargs["cwd"] = cwd
            response = session.call_tool(tool, dict(kwargs, timeout_ms=timeout_ms))
            if not isinstance(response, dict):
                raise ValueError(f"{tool} returned invalid output")
            return response

        drc = call("drc_klayout", gds_file=out_gds, **({"pdk": pdk} if pdk else {}))
        details["drc"] = drc
        total = drc.get("totalViolations")
        info = drc.get("informationalCount", 0)
        markers = (drc.get("violations") or []) + (drc.get("informational") or [])
        diagnostics = [
            f"{m.get('rule', '?')}: {m.get('count', '?')} finding(s)" for m in markers
        ]
        if info:
            diagnostics.append(f"{info} informational markers require review")
        clean = (
            drc.get("success") is True
            and drc.get("clean") is True
            and total == 0
            and not markers
            and not info
            and not drc.get("errors")
        )
        if drc.get("success") is not True or drc.get("errors"):
            status = "TOOL_ERROR"
        elif owns_session and not valid_output(drc.get("reportFile"), cwd):
            status = "INCONCLUSIVE"
            clean = False
        elif clean:
            status = "PASS"
        elif markers or total or info or drc.get("clean") is False:
            status = "FAIL"
        else:
            status = "INCONCLUSIVE"
        checks = {"drc": status, "extract": "SKIPPED", "lvs": "SKIPPED"}
        layout = None
        match = None
        if pdk:
            checks["extract"] = "INCONCLUSIVE"
            if valid_output(norm_netlist, cwd):
                ext = call(
                    "extract_magic",
                    source=out_gds,
                    cell=top_module,
                    output_spice=f"{top_module}_layout.spice",
                )
                details["extract"] = ext
                layout = ext.get("spiceFile")
                if (
                    ext.get("success") is True
                    and not ext.get("errors")
                    and valid_output(layout, cwd)
                ):
                    checks["extract"] = "PASS"
                    lvs = call(
                        "lvs_netgen",
                        schematic_netlist=norm_netlist,
                        schematic_cell=top_module,
                        layout_netlist=layout,
                        layout_cell=top_module,
                        pdk=pdk,
                    )
                    details["lvs"] = lvs
                    verified = (
                        lvs.get("topVerified") is True
                        and all(
                            type(lvs.get(k)) is int and lvs[k] > 0
                            for k in (
                                "deviceCount1",
                                "deviceCount2",
                                "netCount1",
                                "netCount2",
                            )
                        )
                        and all(
                            valid_output(lvs.get(k), cwd)
                            for k in ("logFile", "jsonFile", "stdoutFile")
                        )
                    )
                    if lvs.get("success") is not True or lvs.get("errors"):
                        checks["lvs"] = "TOOL_ERROR"
                    elif not verified or not isinstance(lvs.get("match"), bool):
                        checks["lvs"] = "INCONCLUSIVE"
                    else:
                        match = (
                            lvs["match"]
                            and lvs["deviceCount1"] == lvs["deviceCount2"]
                            and lvs["netCount1"] == lvs["netCount2"]
                        )
                        checks["lvs"] = "PASS" if match else "FAIL"
                    diagnostics.append(
                        "LVS: "
                        + (
                            "MATCH"
                            if match
                            else "MISMATCH"
                            if match is False
                            else checks["lvs"]
                        )
                    )
                else:
                    checks["extract"] = "TOOL_ERROR"
            else:
                diagnostics.append("Powered implementation reference missing")
        else:
            diagnostics.append("LVS skipped. Abstract geometry smoke check only.")
        details["checks"] = checks
        status = next(
            (v for v in ("TOOL_ERROR", "FAIL", "INCONCLUSIVE") if v in checks.values()),
            "PASS",
        )
        return SignoffStageResult(
            "signoff",
            status == "PASS",
            status=status,
            gds_file=out_gds,
            drc_violations=total,
            drc_clean=clean,
            drc_informational=info,
            lvs_match=match,
            layout_spice=layout,
            details=details,
            diagnostics=diagnostics,
            error_message=None if status == "PASS" else f"Layout checks: {checks}",
        )
    except Exception as e:
        return SignoffStageResult(
            stage_name="signoff",
            passed=False,
            error_message=f"Exception during signoff: {str(e)}",
        )
    finally:
        if owns_session:
            session.close()
