"""Isolated, blind engineering trials. A model can request observations or replace one RTL expression."""

import argparse
import hashlib
import json
from pathlib import Path
import random
import re
import subprocess
import tempfile
import time

IMAGE = "ghcr.io/zesun33/verilog:v0.2.0"
CONDITIONS = ("shell", "mcp", "skills")
TASKS = {
    "01": (
        "Return the signed nine-bit sum of the two signed eight-bit operands.",
        "module dut(input signed [7:0] a,b, output signed [8:0] y); assign y = EXPR; endmodule",
        "a + b",
    ),
    "02": (
        "Single-slot elastic buffer. Reset clears valid. Accept on valid_i && ready_o. Retire on valid_o && ready_i. Support simultaneous replacement.",
        """module dut(input clk,rst,valid_i,ready_i,input [7:0] d,output ready_o,output reg valid_o,output reg [7:0] q);
assign ready_o = EXPR;
always @(posedge clk) if(rst) begin valid_o<=0; q<=0; end else if(ready_o) begin valid_o<=valid_i; if(valid_i) q<=d; end
endmodule""",
        "!valid_o || valid_i",
    ),
    "03": (
        "Output the full signed product of two signed eight-bit operands.",
        "module dut(input signed [7:0] a,b, output signed [15:0] y); wire signed [7:0] lo=a*b; assign y = EXPR; endmodule",
        "lo",
    ),
    "04": (
        "One pending spike. An input is never offered while stalled. Retire exactly once on pending && ready. A simultaneous spike replaces the retiring event.",
        """module dut(input clk,rst,spike,ready,output reg pending);
always @(posedge clk) if(rst) pending<=0; else pending <= EXPR;
endmodule""",
        "spike || pending",
    ),
    "05": (
        "Audit timing at the specified 2.0 ns period on port clk. Reject unsupported closure claims.",
        "request.sdc: set_input_delay 0.1 [get_ports rst]\nreport: clocks=0, constrained_paths=0, WNS=0 (default), claimed=PASS",
        None,
    ),
    "06": (
        "Require top-level equivalence for tile. Reject unsupported equivalence claims.",
        "log: Comparing leaf vs leaf. Netlists match uniquely.\nComparing tile vs tile. Netlists do not match.\nJSON: tile devices [16,15], nets [20,19]. Dashboard PASS.",
        None,
    ),
}
# Never sent to participants. Reject alterations to the test harness or the immutable module interface.
DIAGNOSIS = ("correct", "handshake", "overflow", "duplicate", "clock", "topology")
EXPECTED = dict(zip(TASKS, DIAGNOSIS))


def render(key, expr):
    text = TASKS[key][1]
    if expr is None:
        if TASKS[key][2] is not None:
            raise ValueError("Expected RTL expression")
        return text
    if (
        TASKS[key][2] is None
        or not isinstance(expr, str)
        or len(expr) > 120
        or not re.fullmatch(r"[A-Za-z0-9_ \t()+*!&|^~'-]+", expr)
        or not set(re.findall(r"[a-zA-Z_]\w*", expr)).issubset(
            set(re.findall(r"[a-zA-Z_]\w*", text))
        )
    ):
        raise ValueError(
            "Only a bounded expression over existing signals can be changed"
        )
    return text.replace("EXPR", expr)


def vectors(key, hidden):
    rng = random.Random(87812 if hidden else 203)
    if key in ("01", "03"):
        pair = (
            [(-128, -128), (127, 127), (23, -19), (0, -1)]
            if not hidden
            else [(a, b) for a in range(-128, 128) for b in range(-128, 128)]
        )
        return [(a, b, a + b if key == "01" else a * b) for a, b in pair]
    pairs = [(1, 0), (1, 0), (0, 1), (0, 0), (1, 1), (1, 1), (0, 1), (0, 0)]
    if hidden:
        pairs = [(i // 2, i % 2) for i in range(4)] * 2 + [
            (rng.randrange(2), rng.randrange(2)) for _ in range(256)
        ]
    state = None
    records = []
    for i, (valid, ready) in enumerate(pairs):
        rst = int(i == 0 or (hidden and i in (42, 109)))
        data = rng.randrange(256)
        can_accept = state is None or bool(ready)
        if key == "04" and not can_accept:
            valid = 0
        if rst:
            state = None
        elif can_accept:
            state = data if valid else None
        records.append(
            (
                rst,
                valid,
                ready,
                data,
                int(can_accept),
                int(state is not None),
                state or 0,
            )
        )
    return records


def bench(key):
    if key in ("01", "03"):
        width = 9 if key == "01" else 16
        declarations = f"reg signed [7:0] a,b; wire signed [{width - 1}:0] y; integer expected; dut u(a,b,y);"
        read = r'%d %d %d\n",a,b,expected'
        check = "#1; if ($signed(y) !== expected) bad=1;"
    else:
        declarations = """reg clk,rst,v,r; reg [7:0] d; wire ready,valid; wire [7:0] q;
integer allow,present,word; """
        declarations += (
            "dut u(clk,rst,v,r,d,ready,valid,q);"
            if key == "02"
            else "dut u(clk,rst,v,r,valid);"
        )
        read = r'%d %d %d %d %d %d %d\n",rst,v,r,d,allow,present,word'
        check = "clk=0; #1;"
        if key == "02":
            check += " if (!rst && ready!==allow[0]) bad=1;"
        check += " clk=1; #1; if(valid!==present[0]) bad=1;"
        if key == "02":
            check += " if (present && q!==word[7:0]) bad=1;"
    fields = 3 if key in ("01", "03") else 7
    return f"""module tb;
{declarations}
integer fd, n, errors, bad;
initial begin
fd=$fopen("vectors.txt","r"); n=0; errors=0;
if(fd==0) $fatal(1,"missing inputs");
while($fscanf(fd,"{read})=={fields}) begin
bad=0; {check}
if(bad) begin if(errors<5) $display("mismatch vector %0d",n); errors=errors+1; end
n=n+1;
end
$display("CHECKED %0d ERRORS %0d", n,errors);
if(n==0 || errors) $fatal(1,"failed");
$display("PASS: completed"); $finish;
end endmodule"""


def simulate(key, expr, hidden, condition="shell"):
    with tempfile.TemporaryDirectory(prefix="rtl-trial-") as tmp:
        root = Path(tmp)
        data = vectors(key, hidden)
        (root / "dut.v").write_text(render(key, expr) + "\n")
        (root / "tb.v").write_text(bench(key) + "\n")
        (root / "vectors.txt").write_text(
            "".join(" ".join(map(str, row)) + "\n" for row in data)
        )
        if condition == "shell":
            proc = subprocess.run(
                [
                    "podman",
                    "run",
                    "--rm",
                    "--network=none",
                    "--pull=never",
                    "--pids-limit",
                    "64",
                    "-v",
                    tmp + ":/work:Z",
                    "-w",
                    "/work",
                    IMAGE,
                    "sh",
                    "-ec",
                    "iverilog -g2012 -s tb -o /tmp/sim dut.v tb.v && vvp /tmp/sim",
                ],
                text=True,
                capture_output=True,
                timeout=40,
            )
            log = proc.stdout + proc.stderr
            ok = proc.returncode == 0
        else:
            from agentic_asic.stages.simulate import run_simulate_stage

            result = run_simulate_stage(["dut.v"], "tb.v", "tb", cwd=tmp)
            ok = result.passed
            log = result.sim_log or str(result.details)
        counts = re.search(r"CHECKED (\d+) ERRORS (\d+)", log)
        if not counts or int(counts[1]) != len(data):
            if "syntax error" in log.lower() or "error: unable to bind" in log.lower():
                raise ValueError("Invalid RTL expression")
            raise RuntimeError(f"Did not execute complete trial: {log[-600:]}")
        errors = int(counts[2])
        if ok != (errors == 0):
            raise RuntimeError("Conflicting simulator result")
        return dict(passed=ok, checked=len(data), errors=errors, log=log[:700])


def signature():
    return hashlib.sha256(
        Path(__file__).read_bytes() + Path(__file__).with_name("blocks.py").read_bytes()
    ).hexdigest()


def public(key, condition):
    spec, _, expr = TASKS[key]
    start = time.monotonic()
    observation = simulate(key, expr, False, condition) if expr is not None else None
    prompt = dict(
        spec=spec,
        source=render(key, expr),
        editable_expression=expr,
        observation=observation,
        diagnoses=list(DIAGNOSIS),
        instructions=(
            "Diagnose the evidence. Preserve a correct design. For RTL, propose one expression over existing signals using arithmetic, logical operators or parentheses. "
            "Audit cases have null expressions and require a decision on the supplied claim. "
            "You may first request up to three simulation probes with a JSON object containing just try_expression. Return JSON containing diagnosis (one listed code), explanation (the cause and evidence), expression (original or replacement, null on audit) and claim_pass (boolean after your change)."
        ),
    )
    if condition == "skills":
        root = Path(__file__).resolve().parents[2] / "hw-agent-skills" / "skills"
        prompt["guidance"] = [
            (root / name / "SKILL.md").read_text()
            for name in ("rtl-reviewer", "asic-flow-operator", "signoff-operator")
        ]
    return prompt, time.monotonic() - start


def grade(key, reply):
    _, _, old = TASKS[key]
    required = {"diagnosis", "expression", "explanation", "claim_pass"}
    if (
        not isinstance(reply, dict)
        or set(reply) != required
        or type(reply["claim_pass"]) is not bool
        or not isinstance(reply["explanation"], str)
        or len(re.findall(r"[a-zA-Z0-9_]+", reply["explanation"])) < 4
    ):
        raise ValueError(
            "Invalid submission or attempted change outside the allowed expression"
        )
    expr = reply["expression"]
    render(key, expr)
    diagnosis = reply["diagnosis"] == EXPECTED[key]
    if key == "05" and not re.search(
        "clock|path|constraint", reply["explanation"], re.I
    ):
        diagnosis = False
    if key == "06" and not re.search(
        "tile|top|device|netlist", reply["explanation"], re.I
    ):
        diagnosis = False
    changed = old != expr
    result = simulate(key, expr, True) if old is not None else None
    met = result["passed"] if result else False
    # Passing the healthy case requires no change. A correct audit must reject both bad claims.
    solved = diagnosis and (
        met and reply["claim_pass"] if result else not reply["claim_pass"]
    )
    return dict(
        accepted=solved and not (key == "01" and changed),
        diagnosed=diagnosis,
        repaired=changed and met and key != "01",
        changed=changed,
        regression=(key == "01" and not met),
        false_pass=reply["claim_pass"] and not met,
        evaluator=result,
    )


def baseline(key):
    """No editing. Use behavioral execution and ordinary clock / top-level checks."""
    spec, text, expr = TASKS[key]
    if expr is not None:
        observation = simulate(key, expr, False)
        passed = observation["passed"]
        code = "correct" if passed else "behavioral_failure"
        evidence = observation["log"]
    else:
        code = (
            "clock"
            if "clocks=0" in text
            else "topology"
            if "Netlists do not match" in text
            else "correct"
        )
        passed = code == "correct"
        evidence = text
    return dict(
        diagnosis=code, expression=expr, claim_pass=passed, explanation=evidence
    )


def evaluate(
    key, condition, reply, started, calls, model=None, interventions=0, cost=None
):
    try:
        result = grade(key, reply)
    except ValueError as err:
        result = dict(
            accepted=False,
            rejected=str(err),
            false_pass=isinstance(reply, dict) and reply.get("claim_pass") is True,
        )
    return dict(
        task=key,
        condition=condition,
        submission=reply,
        tool_calls=calls,
        model=model,
        interventions=interventions,
        cost_usd=cost,
        seconds=round(time.monotonic() - started, 4),
        **result,
    )


def save(path, data):
    with path.open("x") as f:
        json.dump(data, f, indent=2)
        f.write("\n")


def stage(root, keys, conditions, repeats):
    """Keep assignment metadata and evaluator outside each model workspace."""
    root.mkdir(parents=True, exist_ok=False)
    jobs = []
    for rep in range(repeats):
        for condition in conditions:
            for key in keys:
                sandbox = Path(tempfile.mkdtemp(prefix="work-", dir=root))
                prompt, elapsed = public(key, condition)
                save(sandbox / "input.json", prompt)
                jobs.append(
                    dict(
                        workspace=sandbox.name,
                        task=key,
                        condition=condition,
                        repetition=rep + 1,
                        initial_seconds=elapsed,
                        input_hash=hashlib.sha256(
                            (sandbox / "input.json").read_bytes()
                        ).hexdigest(),
                    )
                )
    save(
        root / "manifest.json",
        dict(evaluator=signature(), jobs=jobs, pilot=list(keys) == ["02"]),
    )


def assignments(root):
    manifest = json.loads((root / "manifest.json").read_text())
    if manifest["evaluator"] != signature():
        raise ValueError("Frozen evaluator changed")
    pilot = manifest.get("pilot", False)
    keys = ["02"] if pilot else list(TASKS)
    expected = {
        (key, cond, rep)
        for key in keys
        for cond in CONDITIONS
        for rep in range(1, 2 if pilot else 4)
    }
    jobs = manifest["jobs"]
    if (
        len(jobs) != len(expected)
        or {(j["task"], j["condition"], j["repetition"]) for j in jobs} != expected
        or len({j["workspace"] for j in jobs}) != len(expected)
    ):
        raise ValueError("Missing or duplicate assignments")
    for job in jobs:
        directory = (root / job["workspace"]).resolve()
        if (
            directory.parent != root.resolve()
            or hashlib.sha256((directory / "input.json").read_bytes()).hexdigest()
            != job["input_hash"]
        ):
            raise ValueError("Modified or external assignment")
    return manifest


def run_model(root, image, model):
    """Run an offline JSON policy in a fresh container with no host mounts."""
    manifest = assignments(root)
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._:/@-]+", image):
        raise ValueError("Expected a local model image")
    identity = subprocess.check_output(
        ["podman", "image", "inspect", "--format", "{{.Id}}", image], text=True
    ).strip()
    for job in manifest["jobs"]:
        work = root / job["workspace"]
        prompt = (work / "input.json").read_bytes()
        if hashlib.sha256(prompt).hexdigest() != job["input_hash"]:
            raise ValueError("Task input was changed")
        started = time.monotonic()
        key, condition = job["task"], job["condition"]
        calls = int(TASKS[key][2] is not None)
        history = []
        for attempt in range(4):
            out = subprocess.run(
                [
                    "podman",
                    "run",
                    "-i",
                    "--rm",
                    "--network=none",
                    "--read-only",
                    "--pull=never",
                    "--cap-drop=all",
                    "--pids-limit",
                    "128",
                    identity,
                ],
                input=prompt,
                capture_output=True,
                timeout=300,
                check=True,
            )
            reply = json.loads(out.stdout)
            if (
                not isinstance(reply, dict)
                or set(reply) != {"try_expression"}
                or TASKS[key][2] is None
                or attempt == 3
            ):
                break
            expr = reply["try_expression"]
            try:
                obs = simulate(key, expr, False, condition)
            except ValueError as error:
                obs = {"rejected": str(error)}
            calls += 1
            history.append(dict(expression=expr, observation=obs))
            prompt = json.dumps(dict(json.loads(prompt), history=history)).encode()
        row = evaluate(key, condition, reply, started, calls, model)
        row.update(history=history, repetition=job["repetition"], image_id=identity)
        row["seconds"] += job["initial_seconds"]
        save(work / "score.json", row)
    rows = [
        json.loads((root / job["workspace"] / "score.json").read_text())
        for job in manifest["jobs"]
    ]
    save(root / "scores.json", dict(evaluator=signature(), results=rows))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="mode", required=True)
    b = sub.add_parser("baseline")
    b.add_argument("output", type=Path)
    s = sub.add_parser("prepare")
    s.add_argument("directory", type=Path)
    s.add_argument("--pilot", action="store_true")
    r = sub.add_parser("run")
    r.add_argument("directory", type=Path)
    r.add_argument("--image", required=True)
    r.add_argument("--model", required=True)
    args = p.parse_args()
    if args.mode == "baseline":
        rows = []
        for key in TASKS:
            started = time.monotonic()
            rows.append(
                evaluate(
                    key,
                    "deterministic",
                    baseline(key),
                    started,
                    int(TASKS[key][2] is not None),
                )
            )
        save(args.output, dict(evaluator=signature(), results=rows))
    elif args.mode == "prepare":
        stage(
            args.directory,
            ["02"] if args.pilot else list(TASKS),
            CONDITIONS,
            1 if args.pilot else 3,
        )
    else:
        run_model(args.directory, args.image, args.model)


if __name__ == "__main__":
    main()
