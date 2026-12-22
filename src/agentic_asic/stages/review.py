"""Stage 1: AST Code Review & Quality Audit via @zesun33/mcp-rtl-review."""

from typing import Any, Dict, List, Optional
from agentic_asic.mcp_client import MCPClientSession, MCPServerLocator
from agentic_asic.stages import ReviewStageResult


def run_review_stage(
    verilog_sources: List[str],
    top_module: Optional[str] = None,
    cwd: Optional[str] = None,
    min_score: int = 70,
    ruleset: str = "standard",
    session: Optional[MCPClientSession] = None,
) -> ReviewStageResult:
    """Runs static AST audit on Verilog source files."""
    owns_session = False
    if session is None:
        cmd = MCPServerLocator.resolve("review")
        if not cmd:
            return ReviewStageResult(
                stage_name="review",
                passed=False,
                error_message="Could not resolve @zesun33/mcp-rtl-review executable",
            )
        session = MCPClientSession(cmd, cwd=cwd)
        owns_session = True

    try:
        args: Dict[str, Any] = {
            "verilog_sources": verilog_sources,
            "ruleset": ruleset,
        }
        if top_module:
            args["top_module"] = top_module
        if cwd:
            args["cwd"] = cwd

        res = session.call_tool("rtl_review", args)
        if not isinstance(res, dict):
            return ReviewStageResult(
                stage_name="review",
                passed=False,
                error_message=f"Invalid response from rtl_review: {res}",
            )

        score = res.get("score", 0)
        violations = res.get("violations", [])
        errors_count = res.get("errors")

        passed = (
            (score >= min_score) and (errors_count == 0) and res.get("passed") is True
        )
        diagnostics = []
        for v in violations:
            rule = v.get("ruleId", v.get("rule", "UNKNOWN"))
            msg = v.get("message", "")
            line = v.get("line", "?")
            diagnostics.append(f"[Line {line}] {rule}: {msg}")

        return ReviewStageResult(
            stage_name="review",
            passed=passed,
            score=score,
            violations=violations,
            diagnostics=diagnostics,
            details=res,
            error_message=None
            if passed
            else f"Review rejected by {ruleset} policy (score {score}/100, minimum {min_score}, errors {errors_count}, warnings {res.get('warnings', 0)})",
        )
    except Exception as e:
        return ReviewStageResult(
            stage_name="review",
            passed=False,
            error_message=f"Exception during rtl_review: {str(e)}",
        )
    finally:
        if owns_session:
            session.close()
