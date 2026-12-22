"""Negative controls for the boundary between MCP and the run decision."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from agentic_asic.mcp_client import MCPClientSession
from agentic_asic.pipeline import ASICPipeline
from agentic_asic.stages.simulate import run_simulate_stage
from agentic_asic.stages.pnr import run_pnr_stage
from agentic_asic.stages.synthesize import run_synthesize_stage
from agentic_asic.stages.signoff import run_signoff_stage
from tests.test_stages import StubSession


class EvidenceTests(unittest.TestCase):
    def test_compile_is_not_a_behavioral_test(self):
        res = run_simulate_stage(
            ["d.v"], verilog_session=StubSession({"verilog_compile": {"success": True}})
        )
        self.assertTrue(res.passed)
        self.assertEqual(res.tests_run, 0)

    def test_silent_bench(self):
        res = run_simulate_stage(
            ["d.v"],
            "tb.v",
            verilog_session=StubSession(
                {"verilog_simulate": {"success": True, "stdout": ""}}
            ),
        )
        self.assertFalse(res.passed)

    def test_dff_counts(self):
        session = StubSession(
            {
                "cocotb_run": {
                    "success": False,
                    "totalTests": 3,
                    "passedTests": 2,
                    "failedTests": 1,
                    "executedTests": 3,
                    "skippedTests": 0,
                }
            }
        )
        res = run_simulate_stage(
            ["dff.v"], "test_dff.py", "dff", cocotb_session=session
        )
        self.assertFalse(res.passed)
        self.assertEqual((res.tests_run, res.tests_passed, res.tests_failed), (3, 2, 1))

    def test_cocotb_cannot_invent_tests(self):
        for data in (
            {},
            {"totalTests": 0},
            {"totalTests": 1, "skippedTests": 1, "passedTests": 0, "failedTests": 0},
        ):
            res = run_simulate_stage(
                ["a.v"],
                "tb.py",
                "a",
                cocotb_session=StubSession({"cocotb_run": {"success": True, **data}}),
            )
            self.assertFalse(res.passed)
            self.assertEqual(res.tests_run, 0)

    def test_missing_timing_or_def(self):
        for data in (
            {},
            {"defFile": "ghost.def"},
            {"timing": {"wns": 0, "tns": 0, "timingMet": True}},
        ):
            result = run_pnr_stage(
                "a.v",
                "a",
                session=StubSession({"openroad_pnr": {"success": True, **data}}),
            )
            self.assertFalse(result.passed)

    def test_failed_latch_or_export(self):
        for bad in ("yosys_check_latch", "yosys_write_spice"):
            data = {
                "yosys_check_latch": {
                    "success": True,
                    "hasLatches": False,
                    "hasCombinationalLoops": False,
                },
                "yosys_synthesize": {
                    "success": True,
                    "cellCount": 2,
                    "netlistPath": "a.v",
                },
            }
            data[bad] = {"success": False, "errors": ["tool failed"]}
            res = run_synthesize_stage(
                ["d.v"], "d", output_spice="d.spice", session=StubSession(data)
            )
            self.assertFalse(res.passed)

    def test_failed_physical_checks(self):
        for bad in ("drc_klayout", "extract_magic", "lvs_netgen"):
            data = {
                "gds_stream_out": {
                    "success": True,
                    "geometry": "merged",
                    "topCell": "d",
                    "gdsFile": "d.gds",
                },
                "drc_klayout": {"success": True, "totalViolations": 0, "clean": True},
                "extract_magic": {"success": True, "spiceFile": "d.spice"},
                "lvs_netgen": {"success": True, "topVerified": True, "match": True},
            }
            data[bad] = {"success": False, "errors": ["tool failed"]}
            res = run_signoff_stage(
                "d.def",
                "d",
                pdk="sky130A",
                netlist_file="ref.spice",
                session=StubSession(data),
            )
            self.assertFalse(res.passed, bad)

    def test_configuration_error_is_machine_readable(self):
        with tempfile.TemporaryDirectory() as d:
            proc = subprocess.run(
                [
                    "./bin/asic",
                    "run",
                    "fixtures/counter.v",
                    "--work-dir",
                    d,
                    "--target",
                    "generic",
                    "--json",
                ],
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(proc.returncode, 0)
            data = json.loads(proc.stdout)
            self.assertEqual(data["failing_stage"], "config")
            self.assertNotEqual(data["signoff_status"], "PASS")

    def test_conflicting_period(self):
        with (
            tempfile.TemporaryDirectory() as work,
            patch("agentic_asic.pipeline.run_review_stage") as review,
        ):
            out = ASICPipeline(work, clock_period_ns=1).run(
                ["fixtures/counter.v"], "counter", sdc_file="fixtures/counter.sdc"
            )
            review.assert_not_called()
            self.assertFalse(out["success"])
            self.assertEqual(out["failing_stage"], "config")

    def test_rpc_error(self):
        code = """import json,sys
for line in sys.stdin:
    req=json.loads(line)
    if 'id' in req:
        bad={'isError':True,'content':[{'type':'text','text':'{}'}]}
        print(json.dumps({'jsonrpc':'2.0','id':req['id'],'result':bad if req['method']=='tools/call' else {'serverInfo':{'name':'stub'}}}),flush=True)
"""
        session = MCPClientSession([sys.executable, "-c", code])
        try:
            with self.assertRaises(RuntimeError):
                session.call_tool("bogus")
        finally:
            session.close()

    def test_timeout(self):
        with self.assertRaises(TimeoutError):
            MCPClientSession(
                [sys.executable, "-c", "import time;time.sleep(5)"], timeout=0.15
            )

    def test_relaxation_does_not_pass_original(self):
        from agentic_asic.stages import StageResult, PnRStageResult, SynthStageResult

        def synth(*args, cwd, **kwargs):
            netlist = Path(cwd) / "design.v"
            netlist.write_text("module design; endmodule")
            return SynthStageResult("synthesize", True, netlist_file=str(netlist))

        def implement(*args, clock_period_ns, cwd, **kwargs):
            self.assertIn(
                f"-period {clock_period_ns:.3f}",
                (Path(cwd) / "original.sdc").read_text(),
            )
            return PnRStageResult(
                "pnr",
                clock_period_ns == 0.61,
                clock_period_ns=clock_period_ns,
                wns_ns=-0.408 if clock_period_ns == 0.10 else 0,
                details={"pnr": {"timing": {"holdSlack": 0.01}}},
            )

        with (
            tempfile.TemporaryDirectory() as work,
            patch(
                "agentic_asic.pipeline.run_review_stage",
                return_value=StageResult("review", True),
            ),
            patch(
                "agentic_asic.pipeline.run_simulate_stage",
                return_value=StageResult("simulate", True),
            ),
            patch("agentic_asic.pipeline.run_synthesize_stage", synth),
            patch("agentic_asic.pipeline.run_pnr_stage", implement),
        ):
            sdc = Path(work) / "original.sdc"
            sdc.write_text("create_clock -period 0.100 [get_ports clk]\n")
            out = ASICPipeline(work).run(
                ["fixtures/counter.v"], "counter", sdc_file=sdc, do_signoff=False
            )
            report = out["report"]
            self.assertEqual(
                [(a["period_ns"], a["status"]) for a in report["attempts"]],
                [(0.10, "FAIL"), (0.61, "PASS")],
            )
            self.assertFalse(out["success"])
            self.assertEqual(report["failing_stage"], "pnr")
            self.assertEqual(report["requirements"]["period_ns"], 0.10)

    def test_packaged_inputs_match_demo(self):
        for name in ("counter.v", "counter_tb.v", "counter.sdc"):
            self.assertEqual(
                (Path("src/agentic_asic/examples") / name).read_bytes(),
                (Path("fixtures") / name).read_bytes(),
            )

    def test_archived_scope_and_artifacts(self):
        from agentic_asic.audit import audit

        self.assertTrue(
            audit(
                "results/sky130-counter/run.json", dict(period_ns=2.0, target="sky130")
            )["accepted"]
        )
        root = Path("results/elastic-buffer")
        record = json.loads((root / "decision.json").read_text())
        self.assertFalse(audit(root / record["original"] / "run.json")["accepted"])
        for point in record["attempts"]:
            self.assertTrue(
                audit(
                    root / point["folder"] / "run.json",
                    dict(inputs=record["requirements"]),
                )["accepted"]
            )
        self.assertTrue(
            audit(
                "results/register-file/run.json",
                dict(required=["review", "simulate", "synthesize"]),
            )["accepted"]
        )
        self.assertEqual(
            json.loads(Path("results/register-file/global.json").read_text())["status"],
            "FAIL",
        )
