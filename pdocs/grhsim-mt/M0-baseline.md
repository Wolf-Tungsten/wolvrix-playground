# M0 新版香山全 RTL 基线

日期：2026-12-08（测速主机时间，UTC+08:00）。按迁移规划 D1、D9，本记录以旧 GRH IR 的 P22D 流程在新版香山上生成的全 RTL 模型为正式基线。M2 用其前端检查点对账，M5/M6 用其分区和运行时数据对账。旧版香山加 CModel 测得的 **14.49 kcycles/s 与本基线不可直接比较**，两次构建的 RTL、缓存配置和模型替换方式都不同。[迁移规划](migration-plan.md) · [旧版测速](../../ptmp/xs-grhsim32-p22d-20261208/pdocs/xs_grhsim32_opt/TNO0027_p22d_local_benchmark_20261208.md)

## 1. 固定版本与配置

基线 worktree 位于 `ptmp/grhsim-mt/baseline-newxs`，分支为 `grhsim-mt/baseline-newxs`。

| 组件 | 新版全 RTL 基线 | 旧版测速 |
| --- | --- | --- |
| 外层流程 | `9acaad1`，从 `5c32e0c` 派生 | `5c32e0c` |
| Wolvrix | `e3f7586e` | `e3f7586e` |
| XiangShan | `d2018eb9a` | `a8e7e386d` |
| DiffTest | `6063fcf8` 加移植提交 `c53962d33` | `f399285f` |
| ready-to-run | `912f9212` | `4cf99835` |
| 单核 `DefaultConfig` | `TLConfig` 别名，16 MB TileLink L3、1 MB L2 | 32 MB OpenLLC、2 MB L2 |
| 可替换模型 | BPU、ROB 写回元数据、DiffRat、SSIT valid、Dispatch 均为 `rtl` | 前三项用 CModel，后两项用 RTL |

输入为拆分 SystemVerilog，顶层为 `SimTop`。P22D 设 32 分区、求解种子 0–7、边界 bundle 上限 2,048 位。第一阶段模型以 16,000 拍预热和 84,000 拍采样校准分区代价，以 `lambda=0.05` 重加权后再次求解。最终模型及 DiffTest harness 用 Clang 22.1.2，模型编译选项为 `-O3 -march=native -fno-slp-vectorize`。[实际构建配置](../../ptmp/grhsim-mt/baseline-newxs/build/xs/grhsim32-p22d-rtlmodels/configuration.json)

## 2. 新版依赖适配

- DiffTest 移植在本地分支 `grhsim-mt/m0-a2a-difftest` 的 `c53962d339f16c3dd0515e953c24a7c5236ab54e`，父提交为 `6063fcf8`。恢复 `-pthread`、`GRHSIM_MODEL_LIB` 预编译归档入口及 harness → 模型 → DPI 的链接顺序，waveform 默认关闭，去掉旧模型不支持的新版 perf 和 supernode timing 宏。恢复延迟求值 flush 与 `atClone()` 转发。新版 NEMU 的 flash 接口接收路径，Linux 上通过 `memfd` 把实际 DUT ROM 内容交给参考模型。[M0-A2a](../../ptmp/grhsim-mt/status/M0-A2a.md)
- 基线驱动提交 `40f2878` 将 `config/grhsim32.json` 中两个 SoC 队列 RAM 的路径从 `nocMisc` 改为 `socMisc`，对应 `buffers_1` 下的 `nodeIn_d_q` 与 `nodeOut_a_q`。连同原 L2 队列 RAM，三个目标均通过 `mem-to-reg` 严格选择。该提交增加 `--frontend-only` 和 `--frontend-tool`，可用保留的原生工具生成 `memory.grhb` 后退出。[M0-A2a 检查点清单](../../ptmp/grhsim-mt/logs/M0-A2a-checkpoint-artifacts.log)
- 基线驱动提交 `9acaad1` 增加 `--resume`、`--prebuilt-tools` 和可选的 `--stage-deadline`。续跑校验保存的配置并复用已完成的阶段，Make 在续跑时省略 `--clean`。前端和分区器取自 `build/grhsim32-reuse`，其中独立的 Mt-KaHyPar CLI 固定于 `135b23da`，带旧流程的 fallback 补丁。[M0-A1 依赖清单](../../ptmp/grhsim-mt/M0-A1/reuse.txt) · [M0-A3](../../ptmp/grhsim-mt/status/M0-A3.md)

## 3. 构建复现

依次执行 M0-A1 的 RTL 生成、M0-A2a 的前端检查点和 M0-A3 的后续阶段。命令使用上述已检出的基线 worktree、M0-A1 保留的生成缓存和预编译工具。已有最终 `emu` 时可直接按第 5 节测速。

从主检出根目录生成 RTL。命令沿用 M0-A1 的 JDK 17、Mill 0.12.15 和 Coursier 缓存设置。[生成启动脚本](../../ptmp/grhsim-mt/M0-A1/generate-rtl.sh) · [生成日志](../../ptmp/grhsim-mt/logs/M0-A1-rtl-noop-home.log)

```bash
task_dir="$PWD/ptmp/grhsim-mt"
baseline="$task_dir/baseline-newxs"
cache_dir="$task_dir/M0-A1/cache"
java_dir=/usr/lib/jvm/java-17-openjdk-amd64
rtl_tmp="$task_dir/M0-A1/tmp"
mkdir -p "$rtl_tmp" "$baseline/testcase/xiangshan/build"

JAVA_HOME="$java_dir" PATH="$java_dir/bin:$PWD:$PATH" \
NOOP_HOME="$baseline/testcase/xiangshan" MILL_FINAL_DOWNLOAD_FOLDER="$cache_dir/mill" \
COURSIER_CACHE="$cache_dir/coursier" XDG_CACHE_HOME="$cache_dir/cache" \
TMPDIR="$rtl_tmp" JAVA_TOOL_OPTIONS="-Djava.io.tmpdir=$rtl_tmp" \
make -C "$baseline/testcase/xiangshan" sim-verilog \
  BUILD_DIR="$baseline/build/xs/grhsim32-p22d/rtl" \
  CONFIG=DefaultConfig NUM_CORES=1 RTL_SUFFIX=sv CC=clang CXX=clang++
```

在基线 worktree 根目录生成 `memory.grhb`，再续跑初始图、第一阶段、PGO 和最终构建。五个模型选项用 `XS_P22D_*` 传给 P22D 入口。[前端日志](../../ptmp/grhsim-mt/logs/M0-A2a-frontend-d1.log) · [完整构建日志](../../ptmp/grhsim-mt/baseline-newxs/ptmp/M0-A3/build.log)

```bash
mkdir -p "$PWD/../M0-A2a/scratch" "$PWD/ptmp/M0-A3/scratch"

TMPDIR="$PWD/../M0-A2a/scratch" PYTHONDONTWRITEBYTECODE=1 \
make xs_grhsim_p22d CC=clang CXX=clang++ \
  XS_P22D_BPU_MODEL=rtl XS_P22D_ROB_WB_META_MODEL=rtl XS_P22D_DIFF_RAT_MODEL=rtl \
  XS_P22D_SSIT_VALID_MODEL=rtl XS_P22D_DISPATCH_MODEL=rtl XS_TMP_SCRATCH=0 \
  XS_GRHSIM32_P22D_OUTPUT=build/xs/grhsim32-p22d-rtlmodels \
  XS_P22D_ARGS='--frontend-only --frontend-tool build/grhsim32-reuse/native-tools/bin/grhsim32_frontend --rtl build/xs/grhsim32-p22d/rtl/rtl'

TMPDIR="$PWD/ptmp/M0-A3/scratch" PYTHONDONTWRITEBYTECODE=1 \
make xs_grhsim_p22d CC=clang CXX=clang++ XS_EMU_THREADS=32 \
  XS_P22D_BPU_MODEL=rtl XS_P22D_ROB_WB_META_MODEL=rtl XS_P22D_DIFF_RAT_MODEL=rtl \
  XS_P22D_SSIT_VALID_MODEL=rtl XS_P22D_DISPATCH_MODEL=rtl XS_TMP_SCRATCH=0 \
  XS_GRHSIM32_P22D_OUTPUT=build/xs/grhsim32-p22d-rtlmodels \
  XS_P22D_OBJCACHE=ptmp/M0-A3/objcache \
  XS_P22D_ARGS='--resume --prebuilt-tools build/grhsim32-reuse --rtl build/xs/grhsim32-p22d/rtl/rtl'
```

构建目录 `build/xs/grhsim32-p22d-rtlmodels/` 内的 `emu` 为启动脚本，`emu.bin` 指向最终 ELF。驱动在构建结束时跑 100 拍冒烟，M0-A3 另用最终 ELF 跑过 16,000 拍，DiffTest 比对通过。[构建结果](../../ptmp/grhsim-mt/baseline-newxs/build/xs/grhsim32-p22d-rtlmodels/result.json) · [16,000 拍日志](../../ptmp/grhsim-mt/baseline-newxs/ptmp/M0-A3/xs_grhsim_repcut_M0-A3-final-post-reset.log)

## 4. 检查点与结构统计

M0-A2a 按旧 GRHB v1 操作枚举解码两份前端检查点，均为一个 `SimTop` 图，8 个输入、5 个输出、0 个双向端口。M0-A3 验证了续跑使用的检查点 SHA-256 与 M0-A2a 一致。[完整普查 TSV](../../ptmp/grhsim-mt/M0-A2a/checkpoint-census.tsv) · [新版检查点](../../ptmp/grhsim-mt/baseline-newxs/build/xs/grhsim32-p22d-rtlmodels/memory.grhb)

| 统计项 | 旧版香山 + 三个 CModel | 新版香山全 RTL |
| --- | ---: | ---: |
| 检查点字节数 | 705,577,742 | 689,848,136 |
| 值 | 5,222,603 | 5,150,400 |
| 操作 | 5,945,971 | 5,795,756 |
| 出现的操作种类 | 43 | 43 |
| 寄存器声明 | 329,501 | 311,342 |
| 寄存器读 | 321,749 | 311,276 |
| 寄存器写 | 329,501 | 311,341 |
| 存储器声明 | 4,345 | 4,806 |
| 存储器读 | 1,683 | 886 |
| 存储器写 | 4,752 | 4,181 |
| 存储器填充 | 0 | 0 |
| 锁存器声明、读、写（各） | 88 | 410 |
| 数组切片 | 6,872 | 11,403 |
| DPI 导入 | 37 | 34 |
| DPI 调用 | 10,091 | 6,527 |
| 查找表 `kDecodeTable`、两种 behavior group（各） | 0 | 0 |

六轴初始超图共有 **302,260 个 ASC 原子、598,792 条超边**。移出 1 个孤立原子后，求解输入剩 302,259 个原子、571,471 条超边。下表的单元和边计数来自 replay emit 日志，翻译单元只计生成模型的 C++ 源文件。[初始图日志](../../ptmp/grhsim-mt/baseline-newxs/build/xs/grhsim32-p22d-rtlmodels/logs/initial-graph.log) · [选种记录](../../ptmp/grhsim-mt/baseline-newxs/build/xs/grhsim32-p22d-rtlmodels/selection.json) · [第一阶段 replay](../../ptmp/grhsim-mt/baseline-newxs/build/xs/grhsim32-p22d-rtlmodels/stage1/replay.log) · [最终 replay](../../ptmp/grhsim-mt/baseline-newxs/build/xs/grhsim32-p22d-rtlmodels/initial/replay.log) · [最终编译统计](../../ptmp/grhsim-mt/baseline-newxs/build/xs/grhsim32-p22d-rtlmodels/initial/objcache-stats.json)

| 统计项 | 第一阶段 | PGO 后最终模型 |
| --- | ---: | ---: |
| 选中种子 | 6 | 4 |
| 分区 | 32 | 32 |
| 单元 `units` | 32 | 32 |
| 单次求值单元 `single_eval_units` | 24 | 20 |
| 下降沿单元间边 `neg_u2u_edges` | 0 | 0 |
| 由 guard 处理的单元间边 `guarded_u2u_edges` | 3 | 4 |
| 模型翻译单元 | 7,985 | 7,976 |

最终模型样本 01 的 TSC 记录为 **200,103 个半步、100,108 次分派、99,995 个融合对**，对应 JSONL 的 `steps`、`barrier_dispatches` 和 `fused_pairs`。[样本 01 计时 JSONL](../../ptmp/grhsim-mt/M0-A5/measure-cNahyda6/xs_grhsim_repcut_run01.timing.jsonl)

## 5. 测速复现与结果

主机为 AMD Ryzen 9 7950X3D（16 核、32 逻辑 CPU）。预检负载为 0.07 / 1.73 / 5.63（1、5、15 分钟），短时采样的 CPU 空闲率为 99.67%，未见重载进程。首轮启动时负载为 0.04 / 1.54 / 5.42。[预检日志](../../ptmp/grhsim-mt/M0-A5/preflight.log) · [启动记录](../../ptmp/grhsim-mt/M0-A5/measure-cNahyda6/start.log)

在基线 worktree 根目录连续运行 8 次同一个最终 ELF。Makefile 取 `ready-to-run` 的 CoreMark-2-iteration 镜像和 NEMU 解释器，传入 `-C 100000 -b 0 -e 0`。模型运行时使用 31 个后台线程及参与求值的主线程，绑核关闭。`XS_REPCUT_STEP_TIMING=0` 与旧版测速相同，P22D 生成的 TSC 计时仍写入 JSONL。

```bash
set -euo pipefail
export LC_ALL=C WOLVI_REPCUT_PIN_THREADS=0
bench_dir="$PWD/../M0-A5"
mkdir -p "$bench_dir/scratch"
bench_dir="$(realpath "$bench_dir")"
export TMPDIR="$bench_dir/scratch"
run_dir="$(mktemp -d "$bench_dir/measure-XXXXXXXX")"
binary="$(realpath build/xs/grhsim32-p22d-rtlmodels/emu.bin)"

for sample in 01 02 03 04 05 06 07 08; do
    make --no-print-directory run_xs_repcut_grhsim_legacy SKIP_WOLF_ENV_CHECK=1 \
        XS_REPCUT_GRHSIM_EMU_BUILD_ABS="${binary%/*}" XS_REPCUT_LOG_DIR="$run_dir" \
        RUN_ID="run$sample" XS_EMU_THREADS=32 XS_SIM_MAX_CYCLE=100000 \
        XS_REPCUT_STEP_TIMING=0 \
        XS_EMU_PREFIX="/usr/bin/time -f %e -o $run_dir/wall-$sample.txt" \
        > "$run_dir/make-$sample.log" 2>&1
done
printf '%s\n' "$run_dir"
```

墙钟时间取 `/usr/bin/time` 的 `%e`，仿真器内部时间取日志中的 `Host time spent`。8 次均在第一条指令退休后启用 DiffTest，在设定上限退出，未见失配或断言。日志的 `Guest cycle spent` 均为 100,001，吞吐统一按设定的 100,000 拍除以对应的耗时中位数。[完整运行日志](../../ptmp/grhsim-mt/M0-A5/measure-cNahyda6/) · [样本 TSV](../../ptmp/grhsim-mt/M0-A5/measure-cNahyda6/results.tsv) · [统计 JSON](../../ptmp/grhsim-mt/M0-A5/measure-cNahyda6/summary.json)

| 样本 | 墙钟时间（秒） | 仿真器内部时间（秒） | 退休指令 | 达到上限且 DiffTest 通过 |
| --- | ---: | ---: | ---: | --- |
| 01 | 12.43 | 12.414 | 238,535 | 是 |
| 02 | 12.82 | 12.803 | 238,535 | 是 |
| 03 | 13.02 | 13.000 | 238,535 | 是 |
| 04 | 12.73 | 12.713 | 238,535 | 是 |
| 05 | 14.61 | 14.590 | 238,535 | 是 |
| 06 | 12.95 | 12.927 | 238,535 | 是 |
| 07 | 13.17 | 13.153 | 238,535 | 是 |
| 08 | 13.12 | 13.097 | 238,535 | 是 |
| 最小值 | 12.43 | 12.414 | 238,535 | |
| **中位数** | **12.985** | **12.9635** | 238,535 | **8/8** |
| 最大值 | 14.61 | 14.590 | 238,535 | |
| **吞吐（kcycles/s）** | **7.70** | **7.71** | | |
