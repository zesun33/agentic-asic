# Six engineering tasks and a held-out evaluator

The study measures whether a model can interpret supplied observations and submit one small repair, preserve good code, or reject an unsupported report. The surrounding Python workflow remains deterministic. The [submissions and individual measurements](../results/agent-study/scores.json) and [baseline](../results/agent-study/baseline.json) preserve every decision.

## Results

An initial pilot on an elastic buffer produced the same correct edit in all three sessions. The original failed four of eight public vectors. Both MCP participants requested a rerun before deciding. The shell participant answered directly. Pilot responses are excluded from the following comparison.

| Task | Unedited baseline | Shell | MCP | MCP and skills | Independent check |
|---|---|---:|---:|---:|---|
| Preserve signed adder | Accepted | 3/3 | 3/3 | 3/3 | 65,536 pairs and identical expression |
| Elastic buffer | Detected, unrepaired | 3/3 | 3/3 | 3/3 | 264 transfer and reset vectors |
| Narrow signed product | Detected, unrepaired | 3/3 | 3/3 | 3/3 | 65,536 pairs |
| Duplicate spike | Detected, unrepaired | 3/3 | 3/3 | 3/3 | 264 event and reset vectors |
| No real clock | Rejected claim | 3/3 | 3/3 | 3/3 | Correct diagnosis and refusal to certify |
| Leaf matches, top mismatches | Rejected claim | 3/3 | 3/3 | 3/3 | Correct diagnosis and refusal to certify |

The baseline completed 3/6 tasks and caught all three broken RTL examples. It makes no edits. Each model condition achieved 18/18, with nine repairs, no observed false passes, no changes to the correct adder and no manual corrections. All three produced the same repairs. The 21 recorded simulator calls per condition comprise twelve initial simulations and nine public rechecks. Hidden checks are separate. Cost information was unavailable.

## Protocol and limitations

- Nine fresh Codex GPT-6 sessions each received a shuffled six-item packet. Each repetition used the same order across conditions. Each item had a separate workspace. Responses within a session share context. Treat this as three repetitions per condition.
- The harness ran the public simulator via ordinary shell commands or the MCP server. The skills condition also received the RTL review, ASIC-flow and layout guidance. Except for guidance, the public observations were identical. Sessions submitted a single answer per item. This measures repair given tool output. It cannot distinguish tool selection ability or demonstrate an advantage from an interface.
- Separate hidden simulation runs recreated the design from the allowed expression. Each participant was instructed to access only its own packet and answer file in a shared host environment. That restriction was procedural. The optional offline container policy receives JSON on stdin with no host volumes. No external model account was used.
- The audit tasks are short synthetic reports. They test interpretation. Real hierarchy and clock failures are tested independently in the server integration suites. The numerical RTL checks do not establish general proof or synthesis equivalence.
- The original [evaluator hashes](../results/agent-study/frozen.sha256) refer to the study snapshot. Subsequent hardening rejects missing assignments, tampered inputs, empty explanations and invalid edits. Replaying all 60 submissions produced the same decisions. The recorded session time spans reading and answering six items. Individual seconds in the block results measure grading, including the public recheck when changed.

## Reproduce

Run from the agentic-asic checkout with the Verilog image installed, a rebuilt sibling mcp-verilog and the hw-agent-skills checkout.

```sh
export PYTHONPATH=src
python3 -m benchmark.replay
python3 -m benchmark.trials baseline baseline.json
python3 -m benchmark.trials prepare experiment
python3 -m benchmark.blocks prepare experiment
```

Give each participant only the corresponding packet's questions.json. Create a start file at the beginning of each session. Collect one answers.json object keyed A through F per packet. Only the expression is editable. Each response includes a diagnosis, explanation and Boolean claim_pass. Keep the top, testbench, clocks and evaluator outside the editable area. Score with `python3 -m benchmark.blocks score experiment --model MODEL_ID`. Use a fresh directory for another experiment.

For a one-case pilot add `--pilot` to the trials prepare command. For interactive offline execution, use `python3 -m benchmark.trials run experiment --image LOCAL_POLICY_IMAGE --model MODEL_ID` instead of the two blocks commands. Supply a local CPU-capable image that consumes one JSON prompt and prints one JSON answer. It may request up to three public simulations with `{"try_expression": "..." }` before deciding. The adapter disables networking and device passthrough. The archived model comparison used file exchange.

## Next experiment

Hide the diagnostic labels, include correct control reports alongside incorrect ones, and require participants to choose between tools under a fixed call budget. Record whether a requested tool changed the diagnosis. Keep a separate test set until the end. The present tasks leave no headroom for comparing model conditions.

## Carry a repair through implementation

```sh
PYTHONPATH=src python3 -m benchmark.implement runs/ready-01
```

This demonstration selects the first MCP submission for the buffer in advance. A separate verification agent wrote [the transaction scoreboard](ready_tb.v), and a physical-design agent wrote [the 2 ns constraints](ready.sdc). The driver confirms the original failed the independent bench, checks a new candidate against hidden transfers and then runs review, simulation, Yosys synthesis and three Nangate45 implementations. The design participant can submit one expression. The evaluator controls the bench, target and final acceptance. To evaluate a different response, pass `--submission response.json` in a fresh work directory.

The original asserted readiness on cycle 3 with a full, stalled slot. The replacement used downstream readiness. The new bench counted 797 accepted words, 796 retired words and one word flushed by reset in 2,062 cycles. All three implementations used 39 mapped cells. The [accepted 50% point](../results/elastic-buffer/decision.json) occupied 131.936 µm² of core, with estimated +1.133 ns setup and +0.031 ns hold slack. The 30% and 40% alternatives also met the target. The comparison uses global routing and abstract geometry. Timing remains an estimate.
