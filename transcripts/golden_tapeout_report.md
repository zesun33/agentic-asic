# ASIC run · counter

**Requested checks · PASS**
Target nangate45 · behavioral test and synthesis with implementation and abstract geometry smoke check

| Check | Result | Evidence |
|---|---|---|
| review | PASS |  |
| simulate | PASS | iverilog · 1 executed, 1 passed, 0 failed, 0 skipped |
| synthesize | PASS | 11 cells |
| pnr | PASS | 2.0 ns · setup 1.483819 · hold 0.094346 · global-routing |
| signoff | PASS | {'drc': 'PASS', 'extract': 'SKIPPED', 'lvs': 'SKIPPED'} · 0 markers |
| formal | SKIPPED | Not requested or not applicable |

## Implementation attempts

- original · 2.0 ns · utilization 0.35 · PASS

Only the requested checks contribute to the result. Alternative constraints cannot replace the original requirement.
