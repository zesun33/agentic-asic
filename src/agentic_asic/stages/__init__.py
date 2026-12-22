"""Stages for the agentic-asic multi-stage EDA pipeline."""

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


@dataclass
class StageResult:
    stage_name: str
    passed: bool
    details: Dict[str, Any] = field(default_factory=dict)
    error_message: Optional[str] = None
    diagnostics: List[str] = field(default_factory=list)
    status: str = ""

    def __post_init__(self):
        if not self.status:
            if self.passed:
                self.status = "PASS"
            elif (self.error_message or "").startswith(
                ("Exception", "Could not resolve", "Invalid response")
            ):
                self.status = "TOOL_ERROR"
            else:
                self.status = "FAIL"
        if self.status not in {"PASS", "FAIL", "INCONCLUSIVE", "TOOL_ERROR", "SKIPPED"}:
            raise ValueError("Invalid check status")
        if self.passed != (self.status == "PASS"):
            raise ValueError("Inconsistent check decision")


@dataclass
class ReviewStageResult(StageResult):
    score: int = 100
    violations: List[Dict[str, Any]] = field(default_factory=list)


@dataclass
class SimStageResult(StageResult):
    simulator: str = "icarus"
    tests_run: int = 0
    tests_passed: int = 0
    tests_failed: int = 0
    tests_skipped: int = 0
    sim_log: str = ""


@dataclass
class SynthStageResult(StageResult):
    target: str = "generic"
    total_cells: int = 0
    cell_counts: Dict[str, int] = field(default_factory=dict)
    inferred_latches: List[str] = field(default_factory=list)
    netlist_file: Optional[str] = None
    spice_file: Optional[str] = None


@dataclass
class PnRStageResult(StageResult):
    wns_ns: Optional[float] = None
    tns_ns: Optional[float] = None
    clock_period_ns: float = 2.0
    core_utilization: float = 0.35
    platform: str = "nangate45"
    def_file: Optional[str] = None
    timing_met: Optional[bool] = None
    powered_spice: Optional[str] = None
    timed_out: bool = False


@dataclass
class FormalStageResult(StageResult):
    verdict: str = "UNKNOWN"
    failed_assertions: List[Dict[str, Any]] = field(default_factory=list)


@dataclass
class SignoffStageResult(StageResult):
    gds_file: Optional[str] = None
    drc_violations: Optional[int] = None
    drc_clean: bool = False
    drc_informational: int = 0
    layout_spice: Optional[str] = None
    lvs_match: Optional[bool] = None


@dataclass
class FpgaStageResult(StageResult):
    board: str = ""
    bitstream_file: Optional[str] = None
    utilization: Dict[str, Any] = field(default_factory=dict)
    fmax_mhz: Optional[float] = None


def valid_output(name, cwd):
    """Live calls use a new workspace. Reject escaped, missing or empty outputs."""
    from pathlib import Path

    if not isinstance(name, str) or not name.strip():
        return False
    if cwd is None:
        return True  # injected sessions without a working directory
    directory = Path(cwd).resolve()
    path = (directory / name).resolve()
    return directory in path.parents and path.is_file() and path.stat().st_size > 0
