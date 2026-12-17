# Parallel partitioning for GrhSIM32

Fresh P22d performance builds use parallel Mt-KaHyPar solves by default.
Independent candidates run concurrently, and each candidate can use multiple
physical cores. The planner selects this policy for fused global PGO in
performance mode with at least two activity buckets and bitmask boundaries.
For these builds receiver pull enables bitmask boundaries unless explicitly
disabled. The resolved plan records both `pgo_parallel_solve` and
`WOLVRIX_REPCUT_BITMASK_BOUNDARY`.

* Use `--pgo-stable-solve` for one hardware thread per candidate with the
  same static prior, activity model and timing model.
* Use `--no-pgo-parallel-solve` to restore the original solver policy and
  boundary defaults, including for an older P22d build with `--run-only`.
  An explicit `--repcut-bitmask-boundary` remains in effect.
* Functional runs and builds reusing a profile, a Stage-1 directory or a
  frozen candidate portfolio keep their previous defaults. To select
  parallel solves explicitly, pass `--pgo-parallel-solve` with compatible
  bitmask boundaries and bucketed PGO inputs.

## Running a build

From the repository root, inspect a P22d performance build with the command
below. Set `runtime_cpus` to the 32 logical CPU IDs reserved for the probe and
simulator. Use a new output directory for each independent build.

```bash
runtime_cpus=96-127
flags="--jobs 128 --runtime-cpus $runtime_cpus --codepages auto --whole-graph-dce"
flags+=" --repcut-cut-registered-memory-reads"
flags+=" --no-sparse-commit-dirty --ccx-groups 4 --tzcnt-compute-dispatch"
flags+=" --pgo-cold-split --pgo-stage2-sparse-commit"
flags+=" --model-option WOLVRIX_GRHSIM_SPARSE_COMMIT_EAGER_MAX_WRITES=2"
make grhsim32_p22d_perf_plan XS_P22D_OBJCACHE= XS_P22D_EMIT_JOBS=64 \
    XS_GRHSIM32_P22D_PERF_OUTPUT="$PWD/build/xs/grhsim32-p22d-parallel" \
    XS_P22D_PERF_ARGS="--build-only $flags"
```

To build, replace `grhsim32_p22d_perf_plan` with
`xs_wolf_grhsim_repcut_p22d_build_only` and pass `XS_P22D_PERF_ARGS="$flags"`.
The build target supplies `--build-only` and runs the functional smoke test.
Set `CXX`, `CC` and `BPU_CLANGXX` to the chosen toolchain before invoking make.
The native tools and solver use the host compilers. Setup applies the patches
in this directory to the pinned Mt-KaHyPar revision.

The P22d target supplies fused global PGO, bucketed sampling, 16 P2 seeds,
16,000 warm-up cycles and 84,000 sample cycles. A direct call to
`scripts/grhsim32.py` defaults to the configured solver count for P2 unless
`--pgo-p2-seeds` is explicit. The configuration currently requests eight
initial solves. The initial assignment can also enter P2 as a fallback, so
16 successful new solves can yield 17 refinement tasks. No extra calibration
pass is required.

## Sparse register commits after calibration

The example opts into `--pgo-stage2-sparse-commit`. The initial graph,
Stage 1 and its probe use the ordinary `--sparse-commit-dirty` setting.
With `--no-sparse-commit-dirty` they use dense commits. The Stage 2 replay
then generates dirty and enable masks to skip inactive register groups.
Keeping these masks out of the probe preserves the dense commit counts
and the cost model used for partitioning. This adds no profiling passes.

The Stage 2 override requires `--pgo-calibrate` and defaults to off.
`configuration.json` and the dry-run plan record it in
`pgo_stage2_sparse_commit`. The global option in `config.options` continues
to describe the graph and probe. Use the same flags for `--run-only`.
Omit the override to apply the global setting throughout a build. In
particular, enabling `--sparse-commit-dirty` globally changes the training
graph and probe as well as the final replay.

The optional `WOLVRIX_GRHSIM_SPARSE_COMMIT_EAGER_MAX_WRITES` budget
defaults to zero. In a sparse commit helper, a small scalar register can
store its next value directly once its outer guard has fired. The helper
updates reader and producer masks only for changed values. A budget of
two allows at most two activation and dirty-word writes in total, counting
each merged producer bank once. For scalar registers sharing an enable and
the same readers, the budget covers the entire group. A change to any member
activates the shared readers. Each producer dirty bit still depends on its
own register's comparison. The register stores are outside the budget.
Probe instrumentation, change-site profiling, conditional mux caches and
the fallback that tracks reader activation retain their change guards.
The option has no effect on a dense Stage 1.

## Optional compute optimizations

To try the following options together, append them to `flags` before running
the plan or build above. Each can also be enabled independently.

```bash
flags+=" --model-option WOLVRIX_REPCUT_PROPAGATE_COPIES=1"
flags+=" --model-option WOLVRIX_REPCUT_PRODUCER_ORDER=1"
flags+=" --pgo-stage2-keep-cmov"
flags+=" --model-option WOLVRIX_GRHSIM_FACTOR_REDUCTION_PRODUCTS=1"
flags+=" --model-option WOLVRIX_GRHSIM_PACKED_WORD_SLICES=1"
flags+=" --model-option WOLVRIX_REPCUT_RETAIN_BROADCAST=1"
```

The first two model options apply to RepCut units emitted without PGO probe hooks.
They leave the training graph, operation identifiers and probe layout intact.
Copy propagation removes internal, unannotated logic assignments with matching
width and signedness on the private unit clone. It preserves output bindings
and storage-intent producers. Producer ordering places materialized compute
results in schedule order within each storage type. This can reduce the number
of cache lines touched by stores. The two options also work on ordinary
non-PGO packages when explicitly selected.

`--pgo-stage2-keep-cmov` requires calibration and an x86-64 Clang toolchain
that passes the backend checks. It disables LLVM's x86 conditional-move
conversion for numbered schedule files in Stage 2. This includes compute
and commit batches. Separate commit helpers, precompiled headers, the
harness and Stage 1 retain their usual flags. The object cache accounts
for the extra flags on affected files. Use the same options for `--run-only`.

`WOLVRIX_GRHSIM_FACTOR_REDUCTION_PRODUCTS=1` optimizes OR reductions of
four or more single-bit terms. When the AND terms already inline at the
same evaluation point, `(a & b) | (a & c) | d | e` can become
`(a & (b | c)) | d | e`. The emitter groups prefixes in descending order of input frequency, with ties
resolved by storage slot. It can also test several independent single-bit
terms with one masked load from a complete eight-byte word. The final
partial word keeps individual reads. This requires scalar concat reduction
and preserves separate snapshots, inverted terms and PGO probe code.

`WOLVRIX_GRHSIM_PACKED_WORD_SLICES=1` extends scalar slice packing to
eight adjacent one-bit results from a single 64-bit word of a wider
value or a slice with a constant index. For example, bits 64 through 71
of a 128-bit value can use bits 0 through 7 of its second word. The
emitter checks the source, destination slots, aliases and change observers.
For ordered positions on x86-64 with BMI2, the helper gathers bits with
a shift or PEXT and distributes them to bool bytes with PDEP. Other
orders and targets retain the portable calculation. Disabling
`WOLVRIX_GRHSIM_PACKED_SCALAR_SLICES` also disables this option.

`WOLVRIX_REPCUT_RETAIN_BROADCAST=1` applies to fused epoch dispatch
with the bitmask boundary enabled. If the number of step functions
matches the worker count, worker i calls function i directly.
In the all-spin path, the host overwrites the task pointer before
publishing the next epoch and skips clearing it on ordinary completion.
The error and shutdown paths still clear it. Worker collection order,
error priority and condition-variable signaling stay the same.

All six options default to off in P22d. The [wallJ Make targets](../../docs/grhsim32.md#wallj-make-targets)
enable them together. The two new model options leave PGO probe packages
unchanged and add no profiling pass.

## CPU and model policy

* In performance mode the solver uses the available build pool. CPU groups
  follow package, shared L3 and SMT topology from sysfs. A 192-core dual
  socket pool gives 8 groups of 24 physical cores and then 16 groups of 12.
  If there are at least as many candidates as physical cores, each gets
  one logical CPU, spreading across cores before using siblings.
* `--runtime-cpus` sets probe and emulator affinity in performance mode.
  `--pgo-runtime-cpus` can set a separate 32-CPU mask for instrumented PGO
  probes and clean calibration runs. With this option, compilation, solver
  candidates and functional smoke inherit the build process CPU pool. The
  final performance runs still use `--runtime-cpus`. The two compilers
  share `--jobs` when building a fresh Stage 1. The probe overlay can compile
  independently of the clean objects. Both finish before the probe archive
  is linked and sampling begins.
* Parallel mode disables mimalloc's large-page requests for graph extraction,
  replay, calibration and post-cut refinement to limit stalls on fragmented
  hosts. An explicit `MIMALLOC_ALLOW_LARGE_OS_PAGES` or
  `MIMALLOC_LARGE_OS_PAGES` setting takes priority. The probe and simulator
  keep the requested code-page policy.
* On a multithreaded solve, deterministic coarsening and recursive partitioning
  precede single-threaded multiconstraint refinement within each solver
  process. Initial fixed vertices come from pairwise capacity conflicts.
  If all parallel initial cuts fail the six-axis test, the pipeline retains
  the attempts and retries the seeds with one thread each. Frozen candidate
  portfolios never trigger a retry.
* Measured activity determines the P2 hypergraph and the local moves. Timing
  data enters the final ranking and CCX placement. Similar scores may lead to
  different placements on repeated builds. Compare paired simulation times
  across independent builds.

## Auditing and reuse

Check `configuration.json` for the effective mode, `selection.json` for the
initial capacity checks and P2 attempts, and `pgo/p2-seed-selection.json`
for the final ranking. In parallel mode the initial and P2 solve directories
each contain `solver-timing.json`. The `solver_span_s` field spans the first
solver launch through the last exit. The `batch_s` field also covers setup,
cache access and label restoration. The per-seed `intervals_s` use the batch
start as their origin. A cache hit has a null interval. Each solver log
reports its internal partitioning time separately. Local refinement follows
the solve batch and has its own log.

For repeated builds, `--pgo-solver-cache DIR` stores only raw reduced-graph
labels. Its key includes the solver and preset, graph, isolation, options,
parallel thread counts and any fixed vertices. Each entry is checked and
published independently. Hit information is in `solves/solver-cache.json`
and `pgo/p2_solves/solver-cache.json`. Cache hits still go through label
restoration, scoring and the usual PGO stages. For first-build timing omit
this option and leave `XS_P22D_OBJCACHE` empty.
