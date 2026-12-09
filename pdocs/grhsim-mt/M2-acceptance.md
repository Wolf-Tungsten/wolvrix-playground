# M2 acceptance: SV frontend and checkpoint parity

Date: 2026-12-09. Exit criteria are from section 6 of migration-plan.md.

## Frontend and tests

The new Wolvrix SV frontend completed the P22D frontend chain on the same frozen 2,100-file XiangShan RTL input used for M0. All eleven passes and grh.verify passed. The final graph was stored as GRHB v2, reloaded in a separate process, verified again, and serialized to JSON. The resulting JSON is byte-identical to both direct JSON serialization and JSON load/store. The frozen input list SHA-256 is f5e6eb4c5768759e884cecacf7ce80295576abf7b6184f82b70cb1a216dd6acb.

make test_wolvrix SKIP_WOLF_ENV_CHECK=1 CC=clang CXX=clang++ passed 105/105, including the M2-5 ingest probes, M2-6b concat/slice regression, and GRHB malformed/truncated, legacy rejection, unsupported semantic ownership, and round-trip tests. Log: ptmp/grhsim-mt/M2-7/test-wolvrix-final.log.

## Final checkpoint comparison

M2 final contains 5,798,363 ops and 5,153,003 values. Per-kind comparison is in ptmp/grhsim-mt/M2-8/counts.tsv.

| Operation | M0 old frontend | M2-5 | M2 final | M2 - M0 | M2 - M2-5 |
| --- | ---: | ---: | ---: | ---: | ---: |
| arrayCreate | 0 | 5,008 | 4,960 | +4,960 | -48 |
| assign | 296,093 | 296,630 | 296,624 | +531 | -6 |
| bitAnd | 846,648 | 847,196 | 847,196 | +548 | 0 |
| bitNot | 103,318 | 103,592 | 103,592 | +274 | 0 |
| bitOr | 667,565 | 667,840 | 667,840 | +275 | 0 |
| concat | 260,654 | 256,010 | 255,989 | -4,665 | -21 |
| constant | 73,276 | 73,185 | 73,185 | -91 | 0 |
| mux | 963,246 | 963,053 | 963,053 | -193 | 0 |
| replicate | 50,075 | 50,540 | 50,540 | +465 | 0 |
| sliceStatic | 190,898 | 191,709 | 191,400 | +502 | -309 |
| systemTask | 7,236 | 7,237 | 7,237 | +1 | 0 |
| Total ops | 5,795,756 | 5,798,747 | 5,798,363 | +2,607 | -384 |

M2-6b removes 309 adjacent sliceStatic ops, 48 arrayCreate, 21 concat, and six assign ops from the M2-5 graph. This accounts for the entire 384-op reduction. Its regression covers full and partial merges, shaped arrays, two-state/four-state values, and simplify convergence.

The remaining census deltas relative to M0 reflect the different SV frontend and IR lowering. The arrayCreate/concat difference is the explicit shaped-array representation documented in M2-1 section 4, including 5,008 array constructions before M2-6b. M2-5 multiplication sizing changed mul +22, concat -26, constants -21, and static slices -93 relative to M2-4a, as audited in M2-sv-ingest-parity.md. Its DPI repair restores a 32-bit signed-to-unsigned assign for the SD card sd_read output. The extra fwrite system task is the Commit ID print in PrintCommitIDModule.v:10, preserved by initial-block statement lowering.

The lane-pack comparison in M2-4a explains the changes to mux, replicate, bitwise operations, and packed result slices. The new pass packs 26,313 roots in 2,338 groups. M0 packs 25,811 roots in 2,254 groups. The pass implements packed mux selection using replicated predicates and bitwise AND, NOT, and OR. The new graph also differs in assign roots and cone boundaries. The reported counts reflect the net result after simplify.

M2 final and M2-5 have identical state/effect inventories: 311,342 scalar and 4,806 shaped register declarations; 311,276 scalar reads; 886 array reads; 311,341 scalar writes; 4,181 array writes, including 3,448 masked; 410 latch declarations and each latch read/write count; 6,527 DPI calls; 34 DPI imports; and 7,237 system tasks. The 7,237 tasks comprise 7,236 fwrite and one finish. Writer-order keys are unique. Full census: ptmp/grhsim-mt/M2-8/final.census.json.

The operation census is structural. Runtime equivalence awaits the migrated emitter and execution gates in M3-M6.

## Checkpoint size and timing

| Action | Bytes | Wall time | Peak RSS | Result |
| --- | ---: | ---: | ---: | --- |
| GRHB v2 frontend store | 921,155,015 | 1.785 s | included in frontend | passed |
| Separate-process GRHB load | - | 4.932 s | 4.50 GiB | grh.verify passed |
| JSON store after GRHB load | 1,665,047,860 | 3.042 s | included above | byte-identical |
| Separate-process JSON load | - | 34.569 s | 3.99 GiB | grh.verify passed |
| JSON store after JSON load | 1,665,047,860 | 3.110 s | included above | byte-identical |

GRHB was 55.3% of the JSON byte size. The load times are single measurements on the same host.

## Evidence and completion

- Behavioral probes: M2-sv-ingest-parity.md.
- Binary gate: ptmp/grhsim-mt/status/M2-7.md.
- Per-op deltas and final census: ptmp/grhsim-mt/M2-8/counts.tsv and ptmp/grhsim-mt/M2-8/final.census.json.
- Checkpoint and input hashes: ptmp/grhsim-mt/M2-7/checksums.log.
- Wolvrix commits: M2-5 1ed183f6, M2-6b 7598ae3d, M2-7 3dba3b65.

M2-1 through M2-8 are complete. The SV frontend emits a verified new-IR checkpoint, state/effect counts align with M0, remaining combinational counts are inventoried, and binary/JSON round trips are byte-identical. M3-M7 remain active migration work.
