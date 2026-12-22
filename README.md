# agentic-asic

<!-- BEGIN GENERATED PROJECT GUIDE -->

## Purpose and first steps

Audit RTL-to-layout checks and evaluate bounded agent repairs.

**Who it is for:** Hardware engineers combining several EDA stages into one repeatable workflow.

**First task:** Run the live server doctor and counter demo, then audit the stored SKY130 example.

**What to expect:** A check-by-check report, independent evidence audit and recorded blinded repair experiment.

**Current scope:** Local schema 2.0 checks preserve original constraints. The SKY130 counter passed extracted timing and top-level LVS at 2 ns. The register file remains open.

**Start here:** [Run and audit the counter](README.md#quick-start).

**Related projects:** [hw-agent-scaffold](https://github.com/zesun33/hw-agent-scaffold), [mcp-openroad](https://github.com/zesun33/mcp-openroad), [mcp-gds](https://github.com/zesun33/mcp-gds).

[Choose another project](https://github.com/zesun33/personal-projects/blob/main/GETTING_STARTED.md).
<!-- END GENERATED PROJECT GUIDE -->

## Quick start

Use Python 3.12 and Node.js 22 for development. The Python CLI supports 3.9+ and the MCP servers require Node.js 20+. For live runs, use Podman and sibling checkouts of the eight digital EDA MCP servers. Run `npm ci && npm run build` in each checkout. The current workflow uses source revisions that differ from the npm releases. The SPICE server supports separate analog experiments. For a saved run you can use the auditor with Python alone.

```sh
./bin/asic audit results/sky130-counter/run.json
./bin/asic doctor --json
./bin/asic demo --work-dir runs/demo --json --report-out counter.md
./bin/asic run fixtures/counter_assert.sv --tb fixtures/counter_assert_tb.v --no-pnr --json
./bin/asic fpga fixtures/blink.v --board icebreaker --json
```

Doctor performs initialization and checks the named tool for each server. Set `ASIC_EXPLICIT_SERVERS=1` to disable sibling lookup and supply paths to JavaScript entry points with `MCP_REVIEW_PATH`, `MCP_VERILOG_PATH`, `MCP_COCOTB_PATH`, `MCP_YOSYS_PATH`, `MCP_FORMAL_PATH`, `MCP_OPENROAD_PATH`, `MCP_GDS_PATH` and `MCP_FPGA_PATH`. A successful handshake alone does not verify a container or a PDK.

## How the decision is made

```text
Sources + testbench + SDC  →  fresh run directory and input hashes
     ↓
review → simulation → formal if assertions are enabled → latch check and synthesis
     ↓
implementation at requested period → DEF → stream-out → DRC
     │                                       ↓ SKY130
     ├─ alternatives in separate folders     Magic extraction ↔ powered reference
     ↓                                       ↓
run.json ← stage outcomes and evidence ← top-level Netgen comparison
     ↓
audit against original requirements and files
```

The Python interface is `ASICPipeline(...).run(...)` in `agentic_asic.pipeline`. The returned `report`, stored `run.json`, Markdown, CLI exit status and JSON use the same schema 2.0 decision. Progress and the run directory go to stderr. A successful process alone is insufficient.

| Field | What to inspect |
|---|---|
| `requirements` | Top, target, required stages, original period, utilization, formal settings and input hashes |
| `stages` | Each check records execution and a decision of PASS, FAIL, INCONCLUSIVE, SKIPPED or TOOL_ERROR. Only PASS satisfies a required check. |
| `attempts` | The first entry decides whether the requested physical target passed. Exploratory changes retain their own settings, reasons and results. |
| `artifacts` | Run-relative filenames and SHA-256 digests. Keep the whole directory for auditing. |

Supply `--requirements original.json` to `asic audit` to compare against a separately saved requirements object. Without it, the auditor checks internal consistency and stored files. Keep trusted copies independently. The auditor does not rerun all EDA tools or authenticate a rewritten manifest.

Compiling without a testbench counts zero behavioral tests. An Icarus bench must complete with an explicit PASS or SUCCESS marker. A marker is only as good as the assertions before it. A Python bench must have consistent counts and no failures or skips. The intentionally failing DFF example runs three tests, two of which pass. A depth-10 BMC success is BOUNDED_PASS. The example checks a counter width invariant. It does not prove the entire increment protocol.

## Physical experiments

Set `PDK_ROOT` to an isolated Volare directory containing `sky130A/`. Use one copy per simultaneous Podman job on hosts using private SELinux volume labels. The [counter layout](results/sky130-counter/counter_routed.gds) includes [SkyWater standard cells](NOTICE). The example uses open_pdks `c6d73a35f524070e85faff4a6a9eef49553ebc2b`, the HD library at TT 100 °C and 1.80 V, and nominal parasitics.

```sh
./bin/asic run fixtures/counter.v --tb fixtures/counter_tb.v --sdc fixtures/counter.sdc --util 0.35 --target sky130 --work-dir runs/counter --json
./bin/asic explore fixtures/counter.v --top counter --tb fixtures/counter_tb.v --sdc fixtures/counter.sdc --util 0.25 0.35 0.45 --work-dir runs/search
PYTHONPATH=src python3 scripts/regfile_diagnostic.py --work-dir runs/diagnostic
```

The [2 ns counter](results/sky130-counter/run.json) used a powered post-CTS reference, detailed routes, merged standard-cell layout and extracted SPEF. A hold buffer moved the estimated pre-repair hold slack from −0.124 ns to +0.271 ns after routing. Final setup slack was +0.958 ns. The [timing report](results/sky130-counter/counter_routed.def.timing.log) and [Netgen comparison](results/sky130-counter/lvs-bd125b8d-8fae-40d8-b427-3f1f3a83e82f.log) show the checks. Netgen matched 16 devices and 20 nets. KLayout reported zero markers with the installed deck. This is one small design at one corner. Fabrication and multi-corner signoff remain outside this result.

The [Nangate45 search](results/utilization.json) ranks passing points by core area under the original 2 ns requirement. Its timing is estimated from global routes and the geometry check is abstract. A separate 0.10 ns run failed setup and hold. Increasing the period cannot repair a hold path.

The [32×32 register file](results/register-file/README.md) passed both-port readback and SPICE validation. Its 10 ns implementation failed estimated timing. Expect a nonzero diagnostic exit. Do not infer timing closure from the passing front end.

## Verification and agent study

```sh
./scripts/verify.sh --quick
./scripts/verify.sh
PYTHONPATH=src python3 -m benchmark.trials baseline baseline.json
```

The quick command runs unit tests, the live protocol doctor and the checked example contract. The full command adds container-backed workflows. Update the portable Nangate45 example only from a reviewed passing demo with `PYTHONPATH=src python3 scripts/update_example.py runs/demo/run-ID/run.json`. The historical Markdown filename is retained for compatibility.

The [agent study](benchmark/README.md) separates model submissions from the grader. The deterministic pipeline and the bounded repair experiment use different entry points. No model service, package publication, hardware programming or production deployment is part of the default flow.

## Author & Research Background

Developed by **Md Zesun Ahmed Mia** ([@zesun33](https://github.com/zesun33) | [zesun33.github.io](https://zesun33.github.io)):
- **PhD Candidate in Electrical Engineering**, Penn State University ([NeuroAI Lab](https://sites.psu.edu/sengupta/)).
- **Ex-Micron Technology ML Intern**, Pathfinding and Strategy Group (Compute-in-Memory NVM architectures, LLM inference acceleration, PD disaggregation).
- **Ex-Intel Corporation Graduate Intern**, Thin films, material characterization, AI predictive modeling of process variation.

## License

Licensed under the [Apache License, Version 2.0](LICENSE).
