"""CLI entrypoint for agentic-asic."""

import argparse
import json
import os
import sys
import time
from typing import List, Optional
from pathlib import Path
from agentic_asic import __version__
from agentic_asic.mcp_client import MCPClientSession, MCPServerLocator
from agentic_asic.pipeline import ASICPipeline
from agentic_asic.reporter import SignoffReporter


def print_doctor(as_json: bool = False) -> int:
    """Checks the health of all 8 EDA MCP servers and underlying runtime tools."""
    servers = [
        "review",
        "verilog",
        "cocotb",
        "yosys",
        "openroad",
        "gds",
        "formal",
        "fpga",
    ]
    status: dict = {"version": __version__, "servers": {}}
    all_ok = True

    for s in servers:
        cmd = MCPServerLocator.resolve(s)
        entry = {"resolved": False, "command": cmd}
        status["servers"][s] = entry
        if cmd:
            try:
                session = MCPClientSession(cmd, timeout=10)
                try:
                    tools = session.list_tools()
                    required_tools = dict(
                        review="rtl_review",
                        verilog="verilog_simulate",
                        cocotb="cocotb_run",
                        yosys="yosys_synthesize",
                        openroad="openroad_pnr",
                        gds="lvs_netgen",
                        formal="formal_prove",
                        fpga="fpga_synth",
                    )
                    entry.update(
                        resolved=bool(session.server_info)
                        and any(t["name"] == required_tools[s] for t in tools),
                        server=session.server_info,
                        tools=[t["name"] for t in tools],
                    )
                finally:
                    session.close()
            except Exception as exc:
                entry["error"] = str(exc)
        resolved = entry["resolved"]
        if not resolved:
            all_ok = False

    if as_json:
        print(json.dumps(status, indent=2))
        return 0 if all_ok else 1

    print("\n\033[1;36m=== agentic-asic Doctor: MCP Toolchain Verification ===\033[0m")
    print(f"  agentic-asic version: {__version__}")
    print("  -------------------------------------------------------------")
    for s, info in status["servers"].items():
        if info["resolved"]:
            print(f"  \033[1;32m✓\033[0m \033[1m{s:<10}\033[0m : {info['command'][1]}")
        else:
            print(
                f"  \033[1;31m✗\033[0m \033[1m{s:<10}\033[0m : NOT FOUND (Check sibling repos or MCP_*_PATH)"
            )
    print("  -------------------------------------------------------------")
    if all_ok:
        print(
            "  \033[1;32mAll 8 EDA MCP servers are operational and resolved.\033[0m\n"
        )
        return 0
    else:
        print("  \033[1;31mOne or more MCP servers could not be located.\033[0m\n")
        return 1


def cmd_run(args: argparse.Namespace) -> int:
    sources = args.sources
    top = args.top
    if not top:
        # Default top module to base name of first file
        top = os.path.splitext(os.path.basename(sources[0]))[0]

    pipeline = ASICPipeline(
        work_dir=args.work_dir,
        clock_period_ns=args.period,
        core_utilization=args.util,
        target_pdk=args.target,
    )

    run_start = time.time()

    def show_progress(msg: str) -> None:
        elapsed = time.time() - run_start
        print(f"[asic +{elapsed:7.1f}s] {msg}", flush=True, file=sys.stderr)

    show_progress(f"run start: top={top} target={args.target}")
    out = pipeline.run(
        verilog_sources=sources,
        top_module=top,
        testbench=args.tb,
        sdc_file=args.sdc,
        do_pnr=not args.no_pnr,
        do_formal=not args.no_formal,
        formal_sources=args.formal_sources,
        formal_mode=args.formal_mode,
        formal_depth=args.formal_depth,
        formal_defines=args.formal_defines,
        do_signoff=not args.no_signoff,
        progress=None if args.json else show_progress,
    )

    report = out["report"]
    markdown = SignoffReporter.render(report)
    if args.json:
        print(json.dumps(report, indent=2, allow_nan=False))
    else:
        print(markdown)
    print(f"Evidence in {out['work_dir']}", file=sys.stderr)
    if args.report_out:
        Path(args.report_out).write_text(markdown)
    return 0 if report["success"] else 1


def cmd_demo(args):
    """Run the counter without modifying versioned examples."""
    fixtures = Path(__file__).resolve().parent / "examples"
    args = argparse.Namespace(
        sources=[str(fixtures / "counter.v")],
        top="counter",
        target="nangate45",
        tb=str(fixtures / "counter_tb.v"),
        sdc=str(fixtures / "counter.sdc"),
        period=2.0,
        util=0.35,
        work_dir=args.work_dir,
        no_pnr=False,
        no_formal=False,
        no_signoff=False,
        formal_sources=None,
        formal_defines=None,
        formal_mode="bmc",
        formal_depth=10,
        json=args.json,
        report_out=args.report_out,
    )
    return cmd_run(args)


def cmd_fpga(args: argparse.Namespace) -> int:
    """Standalone FPGA track: synth -> place-and-route -> bitstream (dry-run program)."""
    import time
    from agentic_asic.stages.fpga import run_fpga_flow

    sources = args.sources
    top = args.top
    if not top:
        top = os.path.splitext(os.path.basename(sources[0]))[0]

    import tempfile

    folder = Path(args.work_dir or "runs")
    folder.mkdir(parents=True, exist_ok=True)
    work_dir = tempfile.mkdtemp(prefix="fpga-", dir=str(folder.resolve()))
    print(f"Evidence in {work_dir}", file=sys.stderr)
    staged = []
    for src in sources:
        dest = os.path.join(work_dir, os.path.basename(src))
        if os.path.abspath(src) != os.path.abspath(dest):
            import shutil

            os.makedirs(work_dir, exist_ok=True)
            shutil.copy2(src, dest)
        staged.append(os.path.basename(dest))

    start = time.time()
    res = run_fpga_flow(
        verilog_sources=staged,
        top_module=top,
        board=args.board,
        cwd=work_dir,
    )
    duration = time.time() - start

    if args.json:
        print(
            json.dumps(
                {
                    "tool": "agentic-asic",
                    "track": "fpga",
                    "design": top,
                    "success": res.passed,
                    "board": res.board,
                    "bitstream_file": res.bitstream_file,
                    "program": res.details.get("program"),
                    "hardware_verified": False,
                    "utilization": res.utilization,
                    "fmax_mhz": res.fmax_mhz,
                    "diagnostics": res.diagnostics,
                    "error_message": res.error_message,
                    "duration_seconds": round(duration, 2),
                },
                indent=2,
            )
        )
    else:
        SignoffReporter.print_fpga_dashboard(top, res, duration)

    return 0 if res.passed else 1


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="asic",
        description="agentic-asic: Autonomous Silicon Compilation & Verification Orchestrator",
    )
    parser.add_argument(
        "--version", action="version", version=f"%(prog)s {__version__}"
    )
    subparsers = parser.add_subparsers(dest="subcommand", help="Subcommand to execute")

    check = subparsers.add_parser(
        "audit", help="Recheck report, input hashes and required evidence"
    )
    check.add_argument("run", type=Path)
    check.add_argument(
        "--requirements", type=Path, help="separately saved original requirements JSON"
    )
    search = subparsers.add_parser(
        "explore", help="Compare utilization points under a fixed period"
    )
    search.add_argument("source")
    search.add_argument("--top", required=True)
    search.add_argument("--tb", required=True)
    search.add_argument("--sdc", required=True)
    search.add_argument("--util", nargs="+", type=float, required=True)
    search.add_argument(
        "--target", choices=["nangate45", "sky130"], default="nangate45"
    )
    search.add_argument("--work-dir", required=True)

    # doctor
    p_doc = subparsers.add_parser("doctor", help="Check EDA MCP server connections")
    p_doc.add_argument("--json", action="store_true", help="Emit JSON output")

    # demo
    p_demo = subparsers.add_parser(
        "demo", help="Run golden end-to-end demo on fixtures/counter.v"
    )
    p_demo.add_argument("--json", action="store_true")
    p_demo.add_argument("--report-out")
    p_demo.add_argument(
        "--work-dir", type=str, help="Output directory for generated netlists and defs"
    )

    # fpga
    p_fpga = subparsers.add_parser(
        "fpga", help="Run standalone FPGA flow (synth -> P&R -> bitstream)"
    )
    p_fpga.add_argument("sources", nargs="+", help="Verilog source files")
    p_fpga.add_argument(
        "--top", type=str, help="Top module name (defaults to file basename)"
    )
    p_fpga.add_argument(
        "--board",
        type=str,
        default="icebreaker",
        help="Board preset (default: icebreaker)",
    )
    p_fpga.add_argument(
        "--json", action="store_true", help="Emit JSON report to stdout"
    )
    p_fpga.add_argument("--work-dir", type=str, help="Working directory for artifacts")

    # run
    p_run = subparsers.add_parser(
        "run", help="Run full closed-loop ASIC flow on RTL design"
    )
    p_run.add_argument("sources", nargs="+", help="Verilog source files")
    p_run.add_argument(
        "--top", type=str, help="Top module name (defaults to file basename)"
    )
    p_run.add_argument("--tb", type=str, help="Testbench file (.v or .py for cocotb)")
    p_run.add_argument("--sdc", type=str, help="SDC timing constraints file")
    p_run.add_argument(
        "--period",
        type=float,
        default=None,
        help="Target period in ns (SDC or 2 ns when omitted)",
    )
    p_run.add_argument(
        "--util",
        type=float,
        default=0.70,
        help="Core placement utilization (default: 0.70)",
    )
    p_run.add_argument(
        "--target",
        type=str,
        default="nangate45",
        choices=["generic", "ice40", "sky130", "nangate45"],
        help="PDK target (default: nangate45)",
    )
    p_run.add_argument(
        "--no-pnr", action="store_true", help="Skip physical design stage"
    )
    p_run.add_argument(
        "--no-formal",
        action="store_true",
        help="Skip formal stage even if asserts are detected",
    )
    p_run.add_argument(
        "--formal-mode",
        type=str,
        default="bmc",
        choices=["bmc", "prove"],
        help="Formal engine mode (default: bmc)",
    )
    p_run.add_argument(
        "--formal-depth",
        type=int,
        default=10,
        help="Formal bound depth in [1, 100] (default: 10)",
    )
    p_run.add_argument(
        "--formal-defines",
        nargs="*",
        default=None,
        help="Preprocessor defines for formal read (default: FORMAL)",
    )
    p_run.add_argument(
        "--formal-sources",
        nargs="*",
        default=None,
        help="Explicit RTL files for the formal stage (default: auto-detect asserts)",
    )
    p_run.add_argument(
        "--no-signoff",
        action="store_true",
        help="Skip GDS stream-out and DRC smoke stage",
    )
    p_run.add_argument(
        "--json", action="store_true", help="Emit JSON signoff report to stdout"
    )
    p_run.add_argument(
        "--report-out", type=str, help="Export markdown signoff report to file"
    )
    p_run.add_argument("--work-dir", type=str, help="Working directory for artifacts")

    args = parser.parse_args(argv)

    if args.subcommand in ("audit", "explore"):
        from .audit import audit, explore

        try:
            if args.subcommand == "audit":
                expected = (
                    json.loads(args.requirements.read_text())
                    if args.requirements
                    else None
                )
                result = audit(args.run, expected)
            else:
                result = explore(args)
            print(json.dumps(result, indent=2, allow_nan=False))
            return int(not result["accepted"])
        except (OSError, ValueError, TypeError, KeyError, AttributeError) as error:
            print(json.dumps(dict(accepted=False, error=str(error))))
            return 1
    if args.subcommand == "doctor":
        return print_doctor(as_json=args.json)
    elif args.subcommand == "fpga":
        return cmd_fpga(args)
    elif args.subcommand == "demo":
        return cmd_demo(args)
    elif args.subcommand == "run":
        return cmd_run(args)
    else:
        parser.print_help()
        return 0


if __name__ == "__main__":
    sys.exit(main())
