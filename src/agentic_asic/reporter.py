"""One decision for Python, JSON, Markdown, the dashboard and the CLI exit code."""

from dataclasses import asdict
import re
from agentic_asic.stages import FpgaStageResult

_HASH_RE = re.compile(r"Logfile hash: [0-9a-f]+")
_TIME_RE = re.compile(r"^Time spent:.*$", re.MULTILINE)
_CPU_RE = re.compile(r", CPU: user .* system .* MEM: .* peak")


def sanitize_nondeterminism(value):
    """Strips run-varying tool chatter (hashes, CPU timings) so reports
    and golden transcripts are byte-stable across identical runs."""
    if isinstance(value, str):
        value = _HASH_RE.sub("Logfile hash: <hash>", value)
        value = _TIME_RE.sub("Time spent: <timing>", value)
        return _CPU_RE.sub("", value)
    if isinstance(value, list):
        return [sanitize_nondeterminism(v) for v in value]
    if isinstance(value, dict):
        return {k: sanitize_nondeterminism(v) for k, v in value.items()}
    return value


class RunResults(dict):
    """Retain the stage lookup API while carrying the original run contract."""

    def __init__(self, requirements):
        super().__init__()
        self.requirements = requirements
        self.attempts = []
        self.artifacts = {}


class SignoffReporter:
    @staticmethod
    def generate_json_report(design_name, results, total_duration_s, retries):
        requirements = getattr(results, "requirements", {"required": list(results)})
        required = requirements["required"]
        stages = {k: asdict(v) for k, v in results.items()}
        for name in ("review", "simulate", "formal", "synthesize", "pnr", "signoff"):
            if name not in stages:
                stages[name] = {
                    "status": "SKIPPED",
                    "passed": False,
                    "reason": "Blocked by earlier stage"
                    if name in required
                    else "Not requested or not applicable",
                }
        for name, stage in stages.items():
            stage["required"] = name in required
            stage["execution"] = {"SKIPPED": "SKIPPED", "TOOL_ERROR": "ERROR"}.get(
                stage["status"], "COMPLETED"
            )
        failing = next(
            (
                k
                for k in dict.fromkeys([*results, *required])
                if stages.get(k, {}).get("status") != "PASS"
            ),
            None,
        )
        passed = bool(required) and failing is None
        return dict(
            schema_version="2.0.0",
            tool="agentic-asic",
            design=design_name,
            signoff_status="PASS" if passed else "FAIL",
            success=passed,
            failing_stage=failing,
            requirements=requirements,
            stages=stages,
            attempts=getattr(results, "attempts", []),
            artifacts=getattr(results, "artifacts", {}),
            total_duration_seconds=round(total_duration_s, 3),
            self_healing_retries=retries,
        )

    @staticmethod
    def render(report):
        req = report["requirements"]
        lines = [
            f"# ASIC run · {report['design']}",
            "",
            f"**Requested checks · {report['signoff_status']}**",
            f"Target {req.get('target', 'unspecified')} · {req.get('scope', 'selected stages')}",
            "",
            "| Check | Result | Evidence |",
            "|---|---|---|",
        ]
        for name, stage in report["stages"].items():
            detail = stage.get("error_message") or stage.get("reason") or ""
            if "tests_run" in stage:
                detail += f" {stage['simulator']} · {stage['tests_run']} executed, {stage['tests_passed']} passed, {stage['tests_failed']} failed, {stage['tests_skipped']} skipped"
            if "total_cells" in stage:
                detail += f" {stage['total_cells']} cells"
            if "verdict" in stage:
                detail += f" {stage['verdict']} · {req.get('formal_mode')} depth {req.get('formal_depth')}"
            if "wns_ns" in stage:
                t = stage["details"].get("pnr", {}).get("timing", {})
                detail += f" {stage['clock_period_ns']} ns · setup {t.get('setupSlack')} · hold {t.get('holdSlack')} · {t.get('parasitics', 'unknown')}"
            if "gds_file" in stage:
                detail += f" {stage['details'].get('checks', {})} · {stage['drc_violations']} markers"
            detail = " ".join(detail.split()).replace("|", "/")
            lines.append(f"| {name} | {stage['status']} | {detail} |")
        if report["attempts"]:
            lines += ["", "## Implementation attempts", ""]
            for entry in report["attempts"]:
                lines.append(
                    f"- {entry['kind']} · {entry['period_ns']} ns · utilization {entry['utilization']} · {entry['status']}"
                )
        lines += [
            "",
            "Only the requested checks contribute to the result. Alternative constraints cannot replace the original requirement.",
            "",
        ]
        return "\n".join(lines)

    @classmethod
    def generate_markdown_report(cls, *args, **kwargs):
        return cls.render(cls.generate_json_report(*args, **kwargs))

    @classmethod
    def print_terminal_dashboard(
        cls, design_name, results, total_duration_s, retries, error_message=None
    ):
        print(
            cls.generate_markdown_report(
                design_name, results, total_duration_s, retries
            )
        )
        if error_message:
            print(error_message)

    @staticmethod
    def print_fpga_dashboard(
        design_name: str,
        result: "FpgaStageResult",
        total_duration_s: float,
    ) -> None:
        from agentic_asic.stages import FpgaStageResult as _FpgaRes

        print(
            "\n\033[1;36m=======================================================================\033[0m"
        )
        print(
            "\033[1;36m                      agentic-asic FPGA Flow                        \033[0m"
        )
        print(
            "\033[1;36m=======================================================================\033[0m"
        )
        print(f"  Design Module : \033[1m{design_name}\033[0m")
        print(f"  Board         : {result.board}")
        print(f"  Duration      : {total_duration_s:.2f} seconds")
        print("  ---------------------------------------------------------------------")
        status = (
            "\033[1;32mPASSED\033[0m" if result.passed else "\033[1;31mFAILED\033[0m"
        )
        detail = result.bitstream_file or (result.error_message or "")
        print(f"  {'FPGA flow':<27} {status:<20} {detail}")
        if isinstance(result, _FpgaRes) and result.fmax_mhz is not None:
            print(f"  {'Fmax':<27} {'':<20} {result.fmax_mhz:.2f} MHz")
        for d in result.diagnostics:
            print(f"  - {d}")
        print(
            "\033[1;36m=======================================================================\033[0m\n"
        )
