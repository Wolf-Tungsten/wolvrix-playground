# XiangShan Wolvrix GrhSIM RepCut build

From the repository root:

```bash
git submodule update --init --recursive
make xs_wolf_grhsim_repcut_emu
```

`make xs_grhsim` and `make build_xs_repcut_grhsim` remain compatibility aliases
for the default pipeline. No `env.sh`,
optimization environment variables, previous experiment outputs, partition labels,
or historical regression executable are required.

## Prerequisites

Use an x86-64 Linux machine with at least 32 available logical CPUs and enough RAM
for the XiangShan design. The full model needs tens of GB during individual
generation stages; 128 GB or more is recommended. Install Python 3.10+, CMake
3.26+, Git, Make, a C++20 compiler, binutils, Boost Program Options development
files, zlib and Zstandard development files. For example, on Ubuntu:

```bash
sudo apt install build-essential clang cmake git python3 libboost-program-options-dev zlib1g-dev libzstd-dev
```

The first build needs network access to fetch submodules and build dependencies.
The native tools prefer the system GCC. Generated model code uses `CXX` when set,
otherwise Clang if installed, then GCC. Model compilation uses
`-std=c++20 -O3 -march=native -pthread` with 64-byte executable section alignment.
The driver tests the host compiler's AVX-512 mask shift and adds
`-fno-slp-vectorize` when the probe detects LLVM's narrow-mask miscompile.
Build on the machine where the emulator will run.

The default command invokes XiangShan's `sim-verilog` target in this build's
output directory, even when `build/xs/rtl/rtl/SimTop.sv` already exists. It does
not silently reuse that older RTL. This needs the JDK / Scala / mill prerequisites described in
[XiangShan's README](../testcase/xiangshan/README.md). The selected XiangShan
submodule supplies the CoreMark image and NEMU shared library used at the end.

## wallJ Make targets

The wallJ targets reuse P22d's C++ models and two-stage PGO. They add whole-graph
DCE, registered-memory cuts, parallel solving and the [wallJ code generation
options](../tools/grhsim32/parallel-solve.md#optional-compute-optimizations).
Run the following targets from the repository root on `node030`.

| Purpose | Make target | Short name |
|---|---|---|
| Preview a functional build | `xs_wolf_grhsim_repcut_wallj_plan` | `grhsim32_wallj_plan` |
| Build and smoke-test | `xs_wolf_grhsim_repcut_wallj_emu` | `xs_grhsim_wallj` |
| Repeat the smoke test | `run_xs_wolf_grhsim_repcut_wallj_emu` | `run_xs_grhsim_wallj` |
| Preview a performance build | `xs_wolf_grhsim_repcut_wallj_perf_plan` | `grhsim32_wallj_perf_plan` |
| Build a performance binary and smoke-test it | `xs_wolf_grhsim_repcut_wallj_build_only` | `xs_grhsim_wallj_build` |
| Measure the existing performance binary | `run_xs_wolf_grhsim_repcut_wallj_perf_emu` | `run_xs_grhsim_wallj_perf` |
| Rebuild and measure | `xs_wolf_grhsim_repcut_wallj_perf_emu` | `xs_grhsim_wallj_perf` |

To build once and measure later, run these commands in order.

```bash
make grhsim32_wallj_perf_plan XS_WALLJ_PERF_ARGS=--build-only
make xs_grhsim_wallj_build
make run_xs_grhsim_wallj_perf
```

Builds clean their output directory. The functional and performance directories
default to `build/xs/grhsim32-wallj` and `build/xs/grhsim32-wallj-perf`. Override
them with `XS_GRHSIM32_WALLJ_OUTPUT` and `XS_GRHSIM32_WALLJ_PERF_OUTPUT`.
The `run_` targets reuse the matching binary. The performance target runs
CoreMark eight times for 200,000 cycles each with NEMU DiffTest. It reports a
single workload separately from the [three-arm acceptance experiment](../pdocs/xs_grhsim32_opt/TNO0066_wall_j_reproduction_20261217.md).

* Compilation, solver candidates and the 100-cycle smoke test inherit the
  caller's CPU pool. Only the instrumented probes and clean timing runs use
  `--pgo-runtime-cpus` during the build. Performance samples use `--runtime-cpus`.
  `XS_WALLJ_RUNTIME_CPUS` defaults to `96-127` for both masks. Set it to 32
  available logical CPUs when porting the target.
* `XS_WALLJ_LLVM_BIN` defaults to the sibling `../LLVM-23.1.7-fix-Linux-X64/bin`
  when present. Explicit `CC`, `CXX` and `BPU_CLANGXX` take precedence.
  Native tools use the host compiler. Model compilation requires x86-64 Clang
  with support for the Stage 2 conditional-move option.
* `XS_WALLJ_JOBS` defaults to 128, `XS_WALLJ_EMIT_JOBS` to 64 and
  `XS_WALLJ_OBJCACHE` to empty. Append driver flags with `XS_WALLJ_ARGS`
  or `XS_WALLJ_PERF_ARGS`. For example, `XS_WALLJ_PERF_ARGS="--measure-cycles 100000"`
  changes the sample length independently of the 16k warm-up and 84k PGO window.

## Experimental ROB writeback metadata

`XS_ROB_WB_META_MODEL` selects how the single-core DefaultConfig simulator
updates `Rob.debug_lqIdx`, `debug_sqIdx`, and `debug_exuData`. It defaults to
`rtl`. The `cpp` option binds the three fields together, validates the emitted
RTL write priorities, and calls a C++20 update function at each rising edge.
The existing ROB read logic receives the load index, store index and execution data
for all 320 half-entries through aliases into the committed state. The C++ boundary
passes the 592-bit request vector and returns a 64-bit winner mask (`indexed-wb-v1`)
driving 95 sparse array write ports. The build records the
source hashes in `rob-wb-meta/binding.json`.
[Update function](../tools/rob_wb_meta/writeback.cpp) · [RTL binding](../scripts/xs_rob_wb_meta.py)

The ROB and BPU selectors are independent. For the paired experiment use

```bash
make xs_grhsim XS_BPU_MODEL=cpp XS_ROB_WB_META_MODEL=rtl
make xs_grhsim XS_BPU_MODEL=cpp XS_ROB_WB_META_MODEL=cpp
```

The same settings apply to `xs_grhsim_perf`, the plan targets, and the matching
run targets. For native single-thread builds pass `--bpu-model cpp` and
`--rob-wb-meta-model rtl` or `cpp` to `scripts/grhsim_single_baseline.py`
and use a separate output directory for each build. To check a frozen split
RTL against the C++ implementation locally, run

```bash
python3 tools/rob_wb_meta/check.py --rtl "$rtl" --output build/rob-wb-check
```

## Dispatch issue-queue selection

`XS_DISPATCH_MODEL=cpp` selects the registered eight-slot `uopSelIQ` choice
in the frozen DefaultConfig. The default is `rtl`. The C++ implementation
updates five queue families from RTL sort candidates and the original rename
handshake. IQ occupancy, sorting and payload arbitration continue in RTL.
The native single-thread driver accepts the same setting via `--dispatch-model`.
The three-arm experiment fixes BPU v2 and binds the archived indexed sparse
ROB implementation with its original archive hash. Its build script selects
that specific ROB version. [Three-arm experiment](../pdocs/draft/dispatch-cmodel-20261201.md)

## SSIT valid array

`XS_SSIT_VALID_MODEL` selects the 1,024-entry, one-bit valid table in the Store
Set ID Table. The default is `rtl`. Set it to `cpp` for one indexed table per
SSIT instance, eight registered read addresses, and two write ports with
forwarding. Store-set IDs, training and the periodic clear sequence still run
in the original SSIT. With `RANDOMIZE_REG_INIT`, the wrapper instantiates the
original banked table to preserve its independently randomized registers.

```bash
make xs_grhsim XS_BPU_MODEL=cpp XS_ROB_WB_META_MODEL=cpp XS_SSIT_VALID_MODEL=cpp
python3 tools/ssit_valid/check.py --rtl "$rtl" --out build/ssit-check/native --backend native
python3 tools/ssit_valid/check.py --rtl "$rtl" --out build/ssit-check/verilator --backend verilator
```

The native single-thread driver accepts `--ssit-valid-model rtl|cpp`. The
RepCut build, plan and run targets all accept the Make variable and select
separate output directories. The binding checks the bank and table sources
and records their hashes and the C++ archive hash in `ssit-valid/binding.json`.
[RTL binding](../scripts/xs_ssit_valid.py) · [C++ table](../tools/ssit_valid/valid_array.cpp) ·
[Paired node030 wall times with BPU v2 and sparse ROB writeback](../pdocs/draft/ssit-valid-cmodel-20261130.md)

## Simulation BPU

For single-core `DefaultConfig`, both `make xs_grhsim` and `make xs_grhsim_perf`
accept `XS_BPU_MODEL=rtl` (default), `rtl-no-probes`, and `cpp`. The two
experiment modes disable the same 2,040 private BPU probes. Both keep the
functional BPU ports, including performance metadata, and the NEMU checker.
Each mode gets its own build directory. The handwritten C++20 model uses GCC
or Clang with 128-bit integers for wide MBIST words. Start with `Bpu::step`
for edge ordering and `Bpu::predict` for branch selection. The build reads the
port declaration of the frozen `Bpu.sv`, validates its signature and emits the
pin map and DPI shell. Each archive has a JSON manifest with the handwritten
sources, compiler flags and hashes. The `cpp` build uses `chisel-cmodel-v2`,
which combines both rounds of behavioral changes and the RAS predecessor-pointer fix.
[CModel source guide](../tools/bpu/cmodel/README.md) ·
[Paired timings against the RAS-only fix and pure RTL](../pdocs/draft/bpu-cmodel-v2-performance-20261127.md)

To compare the direct C++ pin interface with Verilator RTL, run

```bash
python3 tools/bpu/cmodel/bind.py --rtl "$rtl" --output build/bpu-cmodel
python3 tools/bpu/check.py --rtl "$rtl" --model build/bpu-cmodel \
  --output build/bpu-check-direct --direct-cpp --jobs 32 -- 90000 19 --directed
build/bpu-check-direct/bpu-check 100050 1 "$trace"
python3 tools/bpu/ras_link_replay.py --rtl "$rtl" --output build/bpu-check-direct/ras-link.bin
build/bpu-check-direct/bpu-check 590 1 build/bpu-check-direct/ras-link.bin
```

Use `--grhsim-tools "$grhsim_tools"` in place of `--direct-cpp` for a native
GrhSIM DPI candidate. Run that command with the Python interpreter for the
GrhSIM binding. For Verilator DPI build a separate archive using
`bind.py --standard-dpi` and run `check.py` with its default backend.

The independent single-model build accepts the same values through
`--bpu-model`. For an existing GrhSIM32 build containing `rtl/rtl` and
`rtl/generated-src`, the following builds a native single-thread executable.

```bash
python3 scripts/grhsim_single_baseline.py build-only \
  --bpu-model cpp --reuse-rtl-from build/xs/grhsim32 \
  --compiler "$(command -v clang++)" --output build/xs/single-cpp
```

Use separate output directories for the two RTL controls. The native executables
are under `emu/grhsim-compile/emu` in their respective build directories.
`tools/bpu/compare_system.py` compares the generated DiffTest records, then
measures alternating runs with tracing disabled. Pass those two binaries as
`--rtl` (probe-disabled control) and `--cpp`, and optionally pass the unmodified
RTL build as `--original`. Supply the shared `--generated` DiffTest directory,
`--output`, and the 32 physical CPUs used for RepCut. For native single-thread
timing run on node030 with `--cpus 96`. All workloads and variants run serially.
The driver uses the single-model baseline runner to copy the executable, NEMU,
workload and shared libraries under CPU96/NUMA1, check their hashes and
prefault every page. It disables ASLR, records the process personality, checks
the CPU and thread count every 0.5 s, and audits resident file and anonymous
pages about every 5 s. System loader and kernel mappings are reported separately.
Smoke, seed-0/1 DiffTest traces and warmup precede eight alternating timed
pairs. The placement rules and the original paired measurements are recorded in
[TNO0387](../pdocs/grhsim_opt_thj/TNO0387_native_single_thread_slp_local_numa_measurement_20261030.md)
and [TNO0022](../pdocs/kunminghu_v3_grhsim_merge_20261110/TNO0022_grhsim_cpu96_followup_20261111.md).

Use `--wait-idle` on a shared node030. The driver waits for both CPU96 and
its SMT sibling CPU288. During each timed run it compares the emulator's credited
CPU time and runnable wait from `/proc/PID/schedstat` with both cores' CPU
counters. More than 2% competing load over a six-second window releases
the core and archives the affected pair. Timed retries wait for sixty
consecutive quiet seconds. They reuse the already warmed private runtime
files and repeat the full group with fresh placement evidence. Resuming preserves
completed quiet pairs and checks older samples using their per-thread CPU ticks.
Smoke, trace capture and warmup use Linux's idle scheduling class so other work
on CPU96 can take the core while these untimed processes retain their state.
The SMT sibling remains monitored. Every timed run starts with the normal
scheduling policy, which the observer checks on the emulator process.

For a 32-partition comparison on physical cores in one NUMA node, pass
`--cpus 96-127 --local-pages` to `compare_system.py`. Each variant receives
its own prefaulted copies of the executable, NEMU, workload and libraries.
Each run binds memory to the selected node, disables ASLR and records thread
affinities, processors, mappings, NUMA page counts and SMT sibling activity.
Per-partition evaluation times are recorded alongside the NEMU results.

For native BPU-only timing, pass the two standalone `bpu-bench` executables
built by `tools/bpu/bench.py --grhsim-package` and the directory containing
`coremark.bin`, `microbench.bin`, and `linux.bin` from BPU input capture.
Run this separately on node030 CPU96. The benchmark times the 100,050-cycle
replay and output checksum after loading the input into memory.

To emit a timing package for either variant, set `bpu` to the original or
CModel `Bpu.sv`, `rtl` to the frozen split RTL directory and `unit` to a
variant-specific output directory. Use the same compiler and options for both.

```bash
mkdir -p "$unit"
realpath "$bpu" > "$unit/input.f"
printf '%s\n' '-D SYNTHESIS' "-y $(realpath "$rtl")" '+libext+.sv+.v' > "$unit/read-args"
PYTHONPATH="$grhsim_tools/python" LD_LIBRARY_PATH="$grhsim_tools" \
  WOLVRIX_XS_GRHSIM_ACCUMULATE_BANK=1 python3 scripts/wolvrix_xs_grhsim.py \
  "$unit/input.f" Bpu "$unit/model" "$unit/graph.json" "$unit/read-args" info --waveform off --perf off
flags=$(PYTHONPATH=scripts python3 -c 'from grhsim_compiler import model_flags; import sys; print(" ".join(model_flags(sys.argv[1])))' "$cxx")
make -C "$unit/model" -j32 CXX="$cxx" CXXFLAGS="$flags"
```

Link the original package with `bench.py --rtl "$rtl" --grhsim-package "$unit/model" --output "$unit" "$trace"`.
For the CModel package add `--model "$cm"` to link its native DPI archive.
Set `BPU_CLANGXX="$cxx"` for both links. These packages contain the public
BPU interface. The lockstep checker creates its own instrumented packages.

```bash
python3 tools/bpu/compare_unit.py --rtl "$rtl_bench" --cpp "$cpp_bench" \
  --traces build/bpu/capture --output build/xs/bpu-unit-cpu96
```

To continue an interrupted standalone measurement, pass the same arguments
with `--resume`. The driver keeps completed pairs, archives both sides of an
interrupted pair, and prepares fresh node-local files and a new warmup for
the remaining timings. Each new result records the runtime manifest it used.

## Default pipeline

1. Build the current Wolvrix sources and native pipeline tools. Fetch and build
   the pinned Mt-KaHyPar multi-constraint sources with the checked-in fallback patch.
2. Generate Verilog from the current XiangShan sources, then lower it into a new flat graph.
3. Run mem-to-reg according to the checked-in workload configuration.
4. Compute a new six-dimensional weighted hypergraph from the current graph and
   backend lowering. Automatically isolate oversized indivisible ASCs.
5. Solve eight independent initial assignments, seeds 0–7, in parallel. Select
   the six-axis feasible assignment with minimum full-graph km1, breaking ties by seed.
6. Replay that assignment, apply memory-write-coalesce and reg-to-mem, emit the
   complete GrhSIM preset, and compile/link the 32-thread emulator.
7. Run one functional smoke test against the completed emulator.
8. Publish the initial assignment as the user-facing `emu` launcher.

All design intermediates are generated afresh on each build. The pipeline
does not hash or compare intermediate inputs against prior records, and does not
run an execution-plan validation phase.
Ordinary compiler/dependency caches are separate from design outputs.

The complete settings are in [config/grhsim32.json](../config/grhsim32.json).
This configuration retains the current controlled memory stage: the same three
XiangShan memories and `row_limit=2`, applied anew to the current Verilog. It is
not a structural memory-selection experiment. No source/destination partition
numbers or old assignments occur in the configuration. The source graph and
all six load dimensions are recomputed, rather than imported from a historical HGR.

The default build and launcher inherit the caller's CPU placement. They do not
invoke `taskset`, `numactl`, or `setarch`, and the generated package does not pin
worker threads or enable code-page remapping unless the caller explicitly sets
those controls. The default flow performs no walltime search or post-run
repartition; `migration/result.json` records that migration is disabled.

## Performance exploration pipeline

The same `scripts/grhsim32.py` pipeline has an explicit measurement mode for
later performance exploration. It keeps the current 32-thread GrhSIM protocol:
it broadens build affinity, selects a 32-CPU runtime placement, uses
`taskset`/NUMA/ASLR controls when available, enables code-page handling, runs
walltime samples and the historical migration experiment. The explicit communication-aware option retains its static assignment.

Use a separate output directory so the exploration artifacts do not replace the
user build:

```bash
make xs_wolf_grhsim_repcut_perf_emu
make run_xs_wolf_grhsim_repcut_perf_emu  # repeat the measurement protocol
make xs_wolf_grhsim_repcut_perf_plan     # print its stages without executing them
```

These Make targets pass `--performance` to the same Python entry point used by
`make xs_wolf_grhsim_repcut_emu`; they are not a second implementation. The default output is
`build/xs/grhsim32/`, while the performance output is
`build/xs/grhsim32-perf/`. The direct equivalent is:

```bash
python3 scripts/grhsim32.py --clean --performance \
  --output build/xs/grhsim32-perf
```

## Outputs and reruns

The default output is `build/xs/grhsim32/`:

- `emu`: executable launcher with the 32-thread runtime and default workload.
- `emu.bin`: link to the compiled ELF.
- `result.json`: selected seed, retained assignment, final timings and migration decision.
- `initial/runs/summary.json`: the default functional smoke result, or the
  performance-mode walltime samples.
- `migration/`: the static selection record. A legacy performance build can also store proposals, scores and its migration decision.
- `logs/`: dependency, RTL and generation logs.

The performance target uses the same layout under
`build/xs/grhsim32-perf/`, with its walltime samples.

```bash
make run_xs_wolf_grhsim_repcut_emu       # rerun the default functional smoke test
make xs_wolf_grhsim_repcut_plan          # print default stages without executing them
make run_xs_wolf_grhsim_repcut_perf_emu  # rerun the performance exploration output
make xs_wolf_grhsim_repcut_perf_plan     # print performance exploration stages
```

`make xs_wolf_grhsim_repcut_emu` starts a clean build and replaces only this pipeline's output.
The shorter `xs_grhsim`, `run_xs_repcut_grhsim`, and related names remain as
compatibility aliases.
The previous manual GrhSIM entry remains available as
`make build_xs_repcut_grhsim_legacy`; Verilator targets retain their existing behavior.

For a different Verilog input or build location, the Python entry accepts normal
input paths without requiring optimization flags. An explicit `--rtl` or
`--filelist` uses those supplied inputs instead of invoking the RTL generator:

```bash
python3 scripts/grhsim32.py --clean --rtl /path/to/rtl --generated /path/to/generated-src
```

Changing the workload's memory names or top module requires a corresponding
configuration. A different machine using the same XiangShan input uses the
default configuration without editing it.

## Static initial partition selection

The six vertex weight columns describe the RTL compute load. Piece-sharing nets keep their original weights. A directed state or effect-result net gets `min(65535, 1 + floor(bit_width * state_edge_word_scale / 64))`. A writer-free register or latch contributes its possible voting readers to the static net. The assignment evaluator resolves its actual owner using distinct reader-part votes per user and the lowest partition ID on ties. Memory reads follow the existing ownership and co-location rules.

The eight candidates use the same isolated vertices and six ordinary-lane capacity limits. For each feasible assignment the scorer groups values by owner and destination set, applies the physical boundary cap, rounds each physical packet to 64-bit slots, and charges one delivery at each receiver. A small scalar occupies one slot. The separate wide-only count includes array payloads. The communication-aware experiment considers total delivery slots, maximum sender slots and maximum receiver slots together. The balanced policy also considers cut piece weight. No simulator timing or workload profile enters the selection.

The default selects unit-weight state cuts and minimum km1 among feasible assignments. Pass `--communication-aware-partition` to enable scale 16 and the balanced policy. For exact historical reproduction, pass `--replay-seed-portfolio DIR` as well, with the original `initial_graph/initial.hgr` and eight `solves/seedN/assignment.txt` files. The driver checks the HGR bytes before rescoring. The regular multi-threaded MtKaHyPar preset can find different labels on a fresh execution with the same seed.

The XiangShan generator emits one print per log entry. To elaborate the historical thousand-entry grouping, set `XS_LOGPERF_PRINTF_GROUP_SIZE=1000` during RTL generation.

## RepCut boundary transfers

The performance configuration enables receiver input change tracking. The GrhSIM package also tracks changes at the sender. Each sender compares its settled output locally, then publishes each changed value to the receiving partitions. The first evaluation after each `init()` synchronizes every eligible connection, including nonzero initial values. A receiver with aliased ports or multiple writers uses the existing destination-side comparison path.

Set `max_boundary_bundle_bits` in the build configuration to change the physical bundle width. The default of `2048` limits each physical bundle to 32 64-bit words. A single value wider than the cap travels as slices in increasing bit order and is reassembled at each consumer. A value of `0` selects unlimited bundling. This option is applied during replay of an assignment. The partition solver receives the same input graph.

For a controlled comparison, set `WOLVRIX_GRHSIM_OUTPUT_DIRTY_TRACKING` to `"0"` or `"1"` under the configuration's `options` key. That switch controls package emission, so the generated simulator must be rebuilt. The raw replay command accepts the cap after the assignment filename.

## Optional RTL critical-path report

After a successful clean build, `make xs_wolf_grhsim_repcut_critical_path` creates an
independent diagnostic package and an interactive RTL/batch report. It leaves
the default build and production executable alone. See the
[critical-path analysis and AST rewrite guide](../wolvrix/docs/emit/grhsim-critical-path.md)
for sampling, source-mapping limits, page-mode control and validation commands.
