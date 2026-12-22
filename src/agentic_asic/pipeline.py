"""Run EDA stages against an immutable request in a fresh work directory."""

import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import tempfile
import time

from .reporter import SignoffReporter, RunResults
from .self_healing import SelfHealingEngine
from .stages import StageResult
from .stages.pnr import run_pnr_stage
from .stages.review import run_review_stage
from .stages.simulate import run_simulate_stage
from .stages.synthesize import run_synthesize_stage
from .stages.formal import run_formal_stage, detect_assertions
from .stages.signoff import run_signoff_stage


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def requested_period(sdc, explicit):
    """Only relax a literal, unambiguous single clock on a separate trial."""
    if sdc is not None:
        commands = re.sub(r"(?m)#.*$", "", sdc.replace("\\\n", " ")).splitlines()
        clocks = [
            line
            for line in commands
            if re.search(r"\bcreate_(?:generated_)?clock\b", line)
        ]
        if (
            len(clocks) != 1
            or not re.match(r"^\s*create_clock\s", clocks[0])
            or ";" in clocks[0]
        ):
            raise ValueError("Expected a single literal create_clock constraint")
        match = re.search(r"(?:^|\s)-period\s+(\d+(?:\.\d+)?)(?:\s|$)", clocks[0])
        if not match:
            raise ValueError("Missing literal clock period")
        value = float(match.group(1))
        if explicit is not None and value != explicit:
            raise ValueError(
                "Conflicting --period and SDC. Supply a separate SDC for a new target."
            )
    else:
        value = 2.0 if explicit is None else explicit
    if not math.isfinite(value) or value <= 0:
        raise ValueError("Clock period must be finite and positive")
    return value


class ASICPipeline:
    def __init__(
        self,
        work_dir=None,
        clock_period_ns=None,
        core_utilization=0.70,
        target_pdk="nangate45",
        min_review_score=70,
    ):
        self.work_dir = os.path.abspath(work_dir or "runs")
        self.clock_period_ns = clock_period_ns
        self.core_utilization = core_utilization
        self.target_pdk = target_pdk
        self.min_review_score = min_review_score

    def run(
        self,
        verilog_sources,
        top_module,
        testbench=None,
        sdc_file=None,
        do_pnr=True,
        max_retries=2,
        do_formal=True,
        formal_sources=None,
        formal_mode="bmc",
        formal_depth=10,
        formal_defines=None,
        do_signoff=True,
        progress=None,
    ):
        start = time.monotonic()
        directory = Path(self.work_dir)
        directory.mkdir(parents=True, exist_ok=True)
        work = Path(tempfile.mkdtemp(prefix="run-", dir=directory))
        sky = self.target_pdk == "sky130"
        physical = do_signoff and do_pnr
        required = ["review", "simulate", "synthesize"]
        if do_pnr:
            required.append("pnr")
        if physical:
            required.append("signoff")
        scope = (
            "behavioral test" if testbench else "compilation only"
        ) + " and synthesis"
        if do_pnr:
            scope += " with implementation"
        if physical:
            scope += (
                " and SKY130 layout checks"
                if sky
                else " and abstract geometry smoke check"
            )
        req = dict(
            target=self.target_pdk,
            scope=scope,
            required=required,
            top=top_module,
            inputs={},
            testbench=Path(testbench).name if testbench else None,
            formal_mode=formal_mode,
            formal_depth=formal_depth,
            formal_enabled=do_formal,
            formal_defines=formal_defines,
            utilization=self.core_utilization
            if math.isfinite(self.core_utilization)
            else None,
            min_review_score=self.min_review_score,
            run_id=work.name,
        )
        results = RunResults(req)
        current = "config"

        def emit(text):
            if progress:
                progress(text)

        def stage(name, fn, *args, **kwargs):
            nonlocal current
            current = name
            emit(f"stage:{name}")
            results[name] = fn(*args, cwd=str(work), **kwargs)
            return results[name].passed

        def finish():
            for file in sorted(work.rglob("*")):
                if file.is_file() and not file.is_symlink() and file.name != "run.json":
                    results.artifacts[str(file.relative_to(work))] = digest(file)
            duration = time.monotonic() - start
            retries = max(0, len(results.attempts) - 1)
            for file, original in req["inputs"].items():
                if results.artifacts.get(file) != original:
                    results["integrity"] = StageResult(
                        "integrity", False, error_message=f"Input modified: {file}"
                    )
            report = SignoffReporter.generate_json_report(
                top_module, results, duration, retries
            )
            (work / "run.json").write_text(
                json.dumps(report, indent=2, allow_nan=False) + "\n"
            )
            failed = report["failing_stage"]
            return dict(
                success=report["success"],
                results=results,
                report=report,
                work_dir=str(work),
                failing_stage=failed,
                duration_seconds=duration,
                retries=retries,
                error_message=report["stages"].get(failed, {}).get("error_message"),
            )

        def copy_input(filename):
            source = Path(filename).resolve(strict=True)
            if not re.fullmatch(r"[a-zA-Z0-9_.+-]+", source.name):
                raise ValueError(f"Use a simple input filename: {source.name}")
            dest = work / source.name
            sha = digest(source)
            if dest.exists() and req["inputs"].get(source.name) != sha:
                raise ValueError(f"Conflicting input names: {source.name}")
            shutil.copyfile(source, dest)
            req["inputs"][source.name] = sha
            return source.name

        try:
            if not verilog_sources or not re.fullmatch(
                r"[a-zA-Z_][a-zA-Z0-9_]*", top_module
            ):
                raise ValueError("Provide sources and a valid top module")
            if do_pnr and self.target_pdk not in ("sky130", "nangate45"):
                raise ValueError("P&R requires a liberty-mapped target")
            if (
                not 0 < self.core_utilization < 1
                or not 1 <= formal_depth <= 100
                or max_retries < 0
            ):
                raise ValueError("Invalid utilization, formal depth or retry budget")
            sources = [copy_input(s) for s in verilog_sources]
            tb = copy_input(testbench) if testbench else None
            sdc = copy_input(sdc_file) if sdc_file else None
            sdc_text = (work / sdc).read_text() if sdc else None
            req["sdc"] = sdc
            period = (
                requested_period(sdc_text, self.clock_period_ns) if do_pnr else None
            )
            req["period_ns"] = period
            candidates = (
                [copy_input(p) for p in formal_sources]
                if formal_sources is not None
                else sources
            )
            assertions = do_formal and detect_assertions(candidates, str(work))
            if formal_sources is not None and not assertions:
                raise ValueError(
                    "Explicit formal inputs require enabled, detectable assertions"
                )
            if assertions:
                required.insert(2, "formal")
            if not stage(
                "review",
                run_review_stage,
                sources,
                top_module,
                min_score=self.min_review_score,
            ):
                return finish()
            sim_top = top_module if not tb or tb.endswith(".py") else f"{top_module}_tb"
            if not stage("simulate", run_simulate_stage, sources, tb, sim_top):
                return finish()
            if assertions and not stage(
                "formal",
                run_formal_stage,
                candidates,
                top_module,
                mode=formal_mode,
                depth=formal_depth,
                defines=formal_defines,
            ):
                return finish()
            if not stage(
                "synthesize",
                run_synthesize_stage,
                sources,
                top_module,
                target=self.target_pdk,
                output_netlist=f"{top_module}_synth.v",
                output_spice=f"{top_module}_synth.spice" if sky else None,
            ):
                return finish()
            if not do_pnr:
                return finish()
            current = "pnr"
            netlist = os.path.relpath(results["synthesize"].netlist_file, work)
            util = self.core_utilization
            timeout = 5400000 if sky else 1800000
            why = None
            for attempt in range(max_retries + 1):
                adir = work if not attempt else work / f"alternative-{attempt}"
                constraint = sdc
                if attempt:
                    adir.mkdir()
                    shutil.copyfile(work / netlist, adir / netlist)
                    if sdc:
                        (adir / sdc).write_text(
                            SelfHealingEngine.apply_clock_period_to_sdc(
                                sdc_text, period
                            )
                        )
                emit(
                    f"stage:pnr attempt {attempt + 1} · {period} ns · utilization {util}"
                )
                res = run_pnr_stage(
                    netlist,
                    top_module,
                    clock_period_ns=period,
                    core_utilization=util,
                    output_def=f"{top_module}_routed.def",
                    sdc_file=constraint,
                    platform=self.target_pdk,
                    detail_route=sky,
                    tapcells=sky,
                    fillers=sky,
                    pdn=sky,
                    cts=sky,
                    timeout_ms=timeout,
                    cwd=str(adir),
                )
                if not attempt:
                    results["pnr"] = res
                results.attempts.append(
                    dict(
                        kind="alternative" if attempt else "original",
                        period_ns=period,
                        utilization=util,
                        status=res.status,
                        folder=str(adir.relative_to(work)),
                        evidence=res.details,
                        action=why,
                        reason=res.error_message,
                    )
                )
                if attempt == max_retries or res.passed or res.timed_out:
                    break
                t = res.details.get("pnr", {}).get("timing", {})
                if (
                    res.status == "FAIL"
                    and t.get("holdSlack", -1) >= 0
                    and res.wns_ns is not None
                    and res.wns_ns < 0
                ):
                    reason = "timing"
                elif "congestion" in (res.error_message or "").lower():
                    reason = "placement"
                else:
                    break
                util, period, why = SelfHealingEngine.recommend_pnr_relaxation(
                    util, period, res.wns_ns or 0, reason
                )
                emit(f"Exploratory only: {why}")
            original = results["pnr"]
            if physical and original.def_file:
                stage(
                    "signoff",
                    run_signoff_stage,
                    original.def_file,
                    top_module,
                    netlist_file=original.powered_spice if sky else netlist,
                    pdk="sky130A" if sky else None,
                    timeout_ms=timeout,
                )
        except Exception as exc:
            results[current] = StageResult(
                current,
                False,
                status="FAIL" if current == "config" else "TOOL_ERROR",
                error_message=f"{type(exc).__name__}: {exc}",
            )
        return finish()
