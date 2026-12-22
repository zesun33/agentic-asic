# Register-file diagnostic at 10 ns

The [front-end report](run.json) stops after synthesis. The testbench reads reset values, an address-specific pattern and its complement on both ports for all 32 words. The structured SPICE exporter checked 4,094 mapped instances. Independent pin-order and net checks accounted for all 1,024 storage bits.

The [global-route result](global.json) is a separate **failed implementation** at 35% target utilization. The [timing log](global.def.timing.log) identifies 1,024 clock sinks and 72 clock buffers. Placement-based hold repair inserted 32 buffers and warned that it could not repair every endpoint.

| Path | Estimated slack, ns |
|---|---:|
| Read address A bit 0 to read data A bit 7 | −0.039618 |
| Reset deassertion to a flip-flop removal check | −0.467194 |

The [earlier detailed route](detail-route-interrupted.log) was interrupted before convergence. Its first two completed iterations had 17,103 and 9,992 violations. These are intermediate routing counts. No final detailed-route timing, KLayout DRC or top-level layout equivalence result exists for this register file.

Next, investigate reset distribution and deassertion timing against the real interface. Preserve the removal check. Inspect mux fanout and wire delay on the read path. Recheck both slacks after implementation changes before another long route. Any interface or period change needs a separate comparison.

From the project root, run `PYTHONPATH=src python3 scripts/regfile_diagnostic.py --work-dir runs/regfile` with the same PDK. A nonzero exit is expected for the current timing failure.
