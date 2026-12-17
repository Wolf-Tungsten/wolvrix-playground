# TNO0066 · wallJ · 构建、开关和验收复现

**只核对数字时直接运行第一段，不需要本地构建目录。** wallJ 现提供专用 Make 入口，使用方式见本文末尾的增量说明。历史手动重建方式仍记录在下方的 P22d 完整参数中。[wallJ 的 54 次正式计时](./TNO0064_wall_j_acceptance_20261217.md) 使用专门的三臂对照，标准构建命令不会自动重做这场实验。

## 1. 从随档 CSV 复算

下面的命令以 `wolvrix-playground-model` 为当前目录，需要 Python 3.8 或更高版本。结果应为 `fixed 1.0832x 18/18` 和 `wallJ 1.0862x 18/18`。

```bash
python3 - <<'PY'
from pathlib import Path
import csv, statistics as stats

root = Path("pdocs/xs_grhsim32_opt/data")
with (root / "TNO0064_wall_j_samples.csv").open() as stream:
    rows = list(csv.DictReader(stream))
assert len(rows) == 54
for arm in ("fixed", "wallJ"):
    speeds, wins = [], 0
    for work in ("coremark", "microbench", "linux"):
        pairs = {}
        for row in rows:
            if row["workload"] == work:
                group = pairs.setdefault(int(row["group"]), {})
                assert row["arm"] not in group
                group[row["arm"]] = float(row["wall_s"])
        assert len(pairs) == 6 and all(len(p) == 3 for p in pairs.values())
        ratios = [p["base"] / p[arm] for p in pairs.values()]
        speeds.append(stats.median(ratios))
        wins += sum(r > 1 for r in ratios)
        khz = 200 / stats.median(p[arm] for p in pairs.values())
        print(arm, work, f"{khz:.2f} kHz", f"{speeds[-1]:.4f}x")
    print(arm, f"{stats.geometric_mean(speeds):.4f}x", f"{wins}/18")
PY
```

[随档样本](./data/TNO0064_wall_j_samples.csv) · [离线交互图](./data/TNO0064_wall_j_profile.html) · [工具链、选项、产物与功能校验](./data/TNO0066_wall_j_manifest.json)

## 2. 确认版本与输入

| 项目 | 本次验收 |
| --- | --- |
| wallE 源码 | 外层 `f15fd8b`，子仓 `cb43851` |
| wallJ 源码 | 外层 `05af729`，子仓 `68d06ef`。两处已含改动，本地旧实验报告中的补丁仅供追溯 |
| 设计 | XiangShan 单核 DefaultConfig，BPU、ROB 写回元数据和 DiffRat 使用 C++，SSIT 与 Dispatch 保持 RTL |
| 工具链 | Clang 23.1.7，LLVM `4d28b0b9`，编译器 SHA-256 以 `55f831f8efb80c9d` 开头。模型 `-std=c++20 -O3 -march=native` |
| 输入 | 两版后端都从 `memory.dce.grhb` 开始，SHA-256 以 `cfd2c4d82fb9837d` 开头。干净 Make 构建还需重新运行前端 |
| 求解 | Mt-KaHyPar `135b23da` 加[本仓补丁和构建说明](../../tools/grhsim32/parallel-solve.md)，32 个分区、4 个 CCX、8 个初划候选、16 个 P2 新候选，另保留 Stage 1 回退 |
| 训练 | CoreMark、Linux 各预热 16k、采样 84k，每负载 16 桶。各运行一次探针和两次无插桩端点计时，合计 6 次。MicroBench 不参与训练 |
| 正式性能 | node030、NUMA 1、CPU 96–127，32 个线程，三个负载各 200k，在线 NEMU DiffTest |

完整哈希见上方清单。冻结版的 `initial/assignment.txt` 与 `pgo/pgo_profile.bin` 都须与 E 相同。重划版独立采样，标签和二进制可以变化，验收目标是配对性能。原始实测来源为 [源码清单](../../build/muxtwo/parsolve/wallJ/source-manifest.json)、[构建参数](../../build/muxtwo/parsolve/wallJ/argv.json)、[解析配置](../../build/muxtwo/parsolve/wallJ/configuration.json)。

## 3. 在 node030 先核对计划

在该节点的仓库根目录使用 Bash。这里按本工作区的同级 LLVM 目录填写，迁移环境时按编译器哈希定位。**只把 GrhSIM 探针和仿真固定到 CPU 96–127**，独立的 Mt-KaHyPar 并行求解和编译可以使用构建核池。不要用 `taskset` 把整个 Make 进程限制到运行核。在低负载时执行训练和验收。

```bash
set -euo pipefail
toolchain=$(realpath -e ../LLVM-23.1.7-fix-Linux-X64/bin)
test -x "$toolchain/clang++"
export CC="$toolchain/clang" CXX="$toolchain/clang++" BPU_CLANGXX="$toolchain/clang++"
out="$PWD/build/xs/grhsim32-wallj-check"
flags="--jobs 128 --runtime-cpus 96-127 --codepages auto --whole-graph-dce"
flags+=" --repcut-cut-registered-memory-reads --ccx-groups 4"
flags+=" --repcut-bitmask-boundary --pgo-parallel-solve"
flags+=" --tzcnt-compute-dispatch --pgo-cold-split"
flags+=" --no-sparse-commit-dirty --pgo-stage2-sparse-commit"
flags+=" --model-option WOLVRIX_GRHSIM_SPARSE_COMMIT_EAGER_MAX_WRITES=2"
flags+=" --model-option WOLVRIX_REPCUT_PROPAGATE_COPIES=1"
flags+=" --model-option WOLVRIX_REPCUT_PRODUCER_ORDER=1"
flags+=" --pgo-stage2-keep-cmov"
flags+=" --model-option WOLVRIX_GRHSIM_FACTOR_REDUCTION_PRODUCTS=1"
flags+=" --model-option WOLVRIX_GRHSIM_PACKED_WORD_SLICES=1"
flags+=" --model-option WOLVRIX_REPCUT_RETAIN_BROADCAST=1"
args=(XS_P22D_OBJCACHE= XS_P22D_EMIT_JOBS=64 XS_GRHSIM32_P22D_PERF_OUTPUT="$out")
make grhsim32_p22d_perf_plan "${args[@]}" XS_P22D_PERF_ARGS="--build-only $flags"
```

核查计划中的 `performance`、`pgo_parallel_solve`、`pgo_stage2_sparse_commit`、`pgo_stage2_keep_cmov` 均为真，`pgo_feedback_refine` 为假，`runtime_cpus` 为 96 至 127，`pgo_buckets=32`，`pgo_p2_seeds=16`。同时检查 `config.options` 的位掩码和五个生成器选项。本次归档时用该命令在 node030 生成计划，与验收配置共有的 31 个顶层字段逐项一致。

### 开关边界

- `make xs_grhsim` 默认执行功能检查，通用入口的五个模型选项都为 RTL。`make xs_grhsim_p22d_build` 使用专门的 P22d 配置，包含性能模式、两阶段训练和功能检查。上面的附加参数给出 wallJ 组合。
- `82aa5c9` 让满足融合屏障、全局 PGO、分桶与位掩码条件的新建 P22d 性能构建默认并行求解。该路径的接收端拉取默认带位掩码。`--pgo-stable-solve` 每候选一个硬件线程。`--no-pgo-parallel-solve` 恢复原求解策略，显式位掩码选项仍有效。复用 profile、Stage 1 或冻结候选的默认值另见[求解说明](../../tools/grhsim32/parallel-solve.md)。裸脚本未设 P2 数量时沿用 `solver_runs`。
- `--no-sparse-commit-dirty` 保持 Stage 1 稠密，`--pgo-stage2-sparse-commit` 只在校准后打开稀疏提交。预算 2 含 G 的同读者合并。最后六项 F、H、J 开关需主动启用，保留条件移动只作用于 Stage 2 的编号调度文件。

### 构建与运行已有产物

沿用上一段 Bash 变量。构建目标会清理指定输出，先选一个空闲的新目录。以下命令只构建一次。它还包括本地环境所需的工具准备、前端等步骤，不能把 Make 总时间直接与 405.49 s 的后端记录比较。

```bash
test ! -e "$out" && make xs_grhsim_p22d_build "${args[@]}" XS_P22D_PERF_ARGS="$flags"
```

构建完成后，使用相同选项运行已建版本。`--run-only` 由下列 Make 目标添加。需要由 Make 连续构建并计时时，可改用 `xs_grhsim_p22d_perf` 并指定新的输出目录。当前 [config/grhsim32.json](../../config/grhsim32.json) 中 `pairs=8`，与三臂的六种排列分开统计。

```bash
make run_xs_grhsim_p22d_perf "${args[@]}" XS_P22D_PERF_ARGS="$flags"
```

## 4. 恢复正式验收的条件

1. **产物身份**。分别保存 E、复用 E 标签和 profile 的固定 J、独立训练的重划 J。核对编译器、输入、标签、profile、归档、最终 `emu.bin` 和依赖哈希。重建时使用实际的新清单。[固定版重放](../../build/wall-next/production_j.py) 和 [实验脚本说明](../../build/wall-next/REPRODUCE.md) 依赖本地历史目录与快照。
2. **正确性**。逐版本检查三负载各 199,999 条轨迹的分块哈希与最终状态。1T 和 32T 的 PERF 多重集分别与黄金表核对，各 35,064 条，`missing = extra = 0`。前者检查 200k 逐拍一致性，后者是独立计数器验收。
3. **成组计时**。三臂交错，六组覆盖全部排列，每个负载 18 次，三负载共 54 次。保留在线 DiffTest，关闭轨迹写入、ASLR 和采样。检查实际 CPU 亲和性、NUMA 本地性、2 MiB 代码大页覆盖和 SMT 兄弟核 288–319 的空闲率。原协议运行前检查工作核和同胞核平均空闲率至少 99.3%、每核至少 90%，计时期间同胞核平均至少 99.5%、每核至少 93%。不合格时整组重做并保存尝试记录。
4. **判读**。速度取 `200 / median(wall_s)` kHz。每负载先取逐组 `base / candidate` 的中位数，再对三项取几何平均 `S`。吞吐提升为 `S − 1`，等量墙钟节省比例为 `1 − 1/S`。一次重建有 18 个配对，独立重建次数另计。硬件采样、插桩和 4 KiB 页诊断不并入正式场次。

## 5. 历史数据如何追溯

[场次清单](./data/TNO0066_sources.csv) 覆盖本次增补的 85 场、4,668 条有效计时。100k 共 31 场 1,794 条，200k 共 54 场 2,874 条。清单的 `source` 相对仓库根目录，`sha256` 对应原始文件。自 TNO0056 起有 31 场同时保留原始运行表与审计表的字段，`secondary_source` 和 `secondary_sha256` 指向互补的另一份记录。随档 CSV 统一了列名与时间单位，文件哈希与原始文件不同。[其他核集](./data/TNO0066_other_cpu_groups.csv) 只列出不满足 node030 CPU 96–127 的早期历史组，含 node031 的 Route H。

- 以 `table + trial + workload + group` 定位同场同组，`arm` 是主来源中的版本名，`position` 是该组内实际执行位置。同场有 `runs.csv` 和 `audit.csv` 时按负载、组号及外部墙钟一一对应，互补表的臂名列为 `runs_arm` 或 `audit_arm`。文件名带 `diagnostic` 的表与独立筛选不计入上述 85 场。
- `wall_s` 是外部墙钟，`host_s` 是主程序内部计时，`part_eval_s` 含并行等待。`max_worker_eval_s`、`sum_eval_s` 和 `slowest_eval` 只计求值。自 TNO0056 起，另存包含输入与更新的 `max_worker_total_s`、`sum_total_s` 和 `slowest_total`，对应的 `residual_s = part_eval_s − max_worker_total_s`。两种口径下最慢核可能不同，缺失字段留空。
- 每个 100k 场次核对各版本同一负载的 99,999 条记录及哈希，每个 200k 场次核对 199,999 条记录与逐位一致标志。各阶段的 PERF、构建和特殊重试以对应记录为准。诊断日志与大文件留在 `build/`，干净检出可直接读取随档表格。

[Makefile](../../Makefile) · [流程驱动](../../scripts/grhsim32.py) · [原生采样](../../scripts/grhsim32_pgo_probe.py) · [并行求解](../../tools/grhsim32/parallel-solve.md) · [原始验收目录](../../build/muxtwo/parsolve/trial_wallJ/bench_node030_200k/)

## 增量补充（2026-12-17）

[wallJ 专用目标](../../docs/grhsim32.md#wallj-make-targets) 在 P22d 两阶段 PGO 上叠加第 3 节的优化参数。以下三条命令可在 node030 上依次执行。构建会清理 `build/xs/grhsim32-wallj-perf`，运行已有产物时只需最后一条。

```bash
make grhsim32_wallj_perf_plan XS_WALLJ_PERF_ARGS=--build-only
make xs_grhsim_wallj_build
make run_xs_grhsim_wallj_perf
```

- **功能构建**可直接用 `make xs_grhsim_wallj`，独立输出到 `build/xs/grhsim32-wallj`。两种构建都保留 8 个初划、16 个重划候选和 Stage 1 回退。只在 PGO 探针及配套无插桩计时时绑核。编译、并行求解、精调和 100 周期冒烟继承调用方的核池。
- **重复计时**默认运行 8 次 CoreMark，每次 200k 周期。使用 `XS_WALLJ_RUNTIME_CPUS=96-127` 同时设置 PGO 和性能仿真的核集。第 3 节手动 P22d 入口的重复计时仍默认 100k 周期。核对结果时检查各次日志的 `anon_huge` 和 `setup_s`，再与第 4 节的验收条件对照。
- **工具链**默认优先使用工作区同级的 `LLVM-23.1.7-fix-Linux-X64/bin`。本次验证时该目录已更新为 LLVM `4e407c1e`，编译器 SHA-256 以 `733cec60fa2b60da` 开头。第 2 节的历史计时对应 `4d28b0b9`，同一路径下的文件已经变化。

---

[上一条 · TNO0065](./TNO0065_wall_j_critical_path_20261217.md) · [总索引](./README.md)
