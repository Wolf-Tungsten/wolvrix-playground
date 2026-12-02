# F43 · 单周期仿真与 GSIM 的性能差距

F43 以 F42 最终单时钟模型和香山 CoreMark 50k 为起点。计数版的 50,101 次 `step()` 各执行一次 Compute，包含 100 次复位步进。正式性能对照固定 CPU 2、CoreMark 镜像和 NEMU，关闭 PGO、波形和提交跟踪。F42 和 GSIM 的分区容量分别为 64 和 15。两端此前已对齐 72,349 条提交记录及 35 个 UART 字节，均运行到模拟器周期 50,001，各自保留 `TrapEvent` 的结束快照。 [单拍计数](../../ptmp/firrtl-ingest/F42/benchmark/coremark50k-reset-activity/activity.json) · [整机正确性](../../ptmp/firrtl-ingest/F42/xiangshan-step-final/logs/coremark50k/comparison.json)

## 量化迭代口径

F43 在香山 CoreMark 50k 上向 GSIM 单周期性能收敛。正式对照使用单周期 GRHSIM 和 GSIM，两侧关闭 PGO。固定机器、CPU、CoreMark 镜像、NEMU、编译参数和模拟器结束周期，记录分区容量、二进制和输入指纹。GRHSIM 前后对照使用同一分图检查点。分图策略作为实验变量时，记录两侧检查点的身份。

每轮用硬件计数、热点地址和生成代码提出可验证的开销假设，再改一个因素。先跑相关定向回归和整机 NEMU 跟踪，核对提交字段、拍号、UART 和已对账的结束快照，再串行交错计时。记录各次墙钟、主机周期、退休指令、分支及预测失败，按该轮假设补采活动或阶段计数。用实测墙钟和主机周期决定取舍，记录失败、退化、复现命令、原始数据和剩余差距。以同批 GSIM 实测核对追平目标。

## 整机差距

F42 三轮交错跑分使用首拍复位条件块整理前的模型。50,101 步包括复位，以下硬件计数按该步数归一化。 [逐次运行](../../ptmp/firrtl-ingest/F42/benchmark/coremark50k-reset/results.json) · [对照配置](../../ptmp/firrtl-ingest/F42/benchmark/coremark50k-reset/registration.json)

| 模型 | 墙钟均值（秒） | 主机周期／步 | 退休指令／步 | 退休分支／步 | 预测失败／步 | IPC |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| GSIM | 20.92 | 2,131,727 | 1,448,762 | 88,310 | 42,992 | 0.680 |
| F42 | 43.78 | 4,513,830 | 2,333,921 | 270,297 | 114,525 | 0.517 |

F42 每步多退休约 88.5 万条主机指令，IPC 同时低约 24%。总预测失败数是 GSIM 的 2.66 倍，失败率为 42.4% 对 48.7%。绝对失败数更高的直接原因是执行了约 3.06 倍的分支。周期和 IPC 的差距还需结合指令来源和前端、内存事件判断。 [整机硬件计数](../../ptmp/firrtl-ingest/F42/benchmark/coremark50k-reset/summary.json)

## 最终版同机采样

F43 将 F42 最终二进制和重新编译的 GSIM 对照在 CPU 2 串行各运行一次，分别复现本模型的 NEMU 终点。记录的模拟器 host time 为 44.376 秒和 21.231 秒。下表按 `perf record` 采样的指令地址所在符号汇总 period，单位为十亿。GSIM 的 `subStep` 同时包含活动派发、计算和状态发布。F42 的库函数样本按库函数自身符号记录。 [采样汇总](../../ptmp/firrtl-ingest/F43/coremark50k/summary.json) · [二进制和输入指纹](../../ptmp/firrtl-ingest/F43/coremark50k/registration.json)

| 模型与符号范围 | 主机周期 | 退休指令 | 退休分支 | 预测失败 |
| --- | ---: | ---: | ---: | ---: |
| GSIM 全部 | 106.38 | 72.35 | 4.38 | 2.15 |
| GSIM `subStep` | 104.87 | 71.56 | 4.24 | 2.13 |
| F42 全部 | 224.78 | 116.42 | 13.44 | 5.72 |
| F42 Compute | 155.34 | 92.67 | 6.79 | 3.14 |
| F42 Commit | 58.25 | 11.35 | 4.18 | 2.50 |

F42 的 Compute 自身已比 GSIM 整机多约 49.0 G 用户态主机周期和 20.3 G 指令。独立的 F42 与 F41 采样也显示 Compute 约增加 60.4 G 周期，Commit 约节省 19.6 G 周期。 [F43 同机采样](../../ptmp/firrtl-ingest/F43/coremark50k/summary.json) · [F42 与 F41 分阶段采样](../../ptmp/firrtl-ingest/F42/benchmark/coremark50k-final-phases/summary.json)

### 主机取指计数

同一对最终二进制另跑一次 CoreMark 50k，五个用户态硬件事件同时计数，运行比例均为 100%。F42 的指令缓存从 L2 之外填充总量为 18.10 G，GSIM 为 11.34 G，按每千条退休指令归一后分别为 155.5 和 156.7。前端供给不足导致的空派发槽按每主机周期归一后分别为 4.21 和 4.44。这组计数支持优先定位单拍内多执行的工作。`.text` 大小与前端等待时间的因果关系仍待同一分图的布局对照。 [取指计数和 NEMU 终点](../../ptmp/firrtl-ingest/F43/coremark50k-frontend/summary.json)

### Compute 的生成形态

- F42 启用超节点发射内联和 1,024 行函数预算。最终二进制有 4,262 个 Compute 批次入口和 28,182 个 Compute 分块函数。典型字节在 `p_compute_chunk*` 先检查 pending，批次入口再检查同一字节，随后把 frame 传给辅助函数，由辅助函数检查活动位并执行逻辑。GSIM 的 `step()` 调用 329 个 `subStep`，在其中装载、清零并测试活动字节，临时值可留在活动位分支的局部作用域。F42 的 ELF `.text` 为 84.37 MB，GSIM 为 46.31 MB。 [F42 派发](../../ptmp/firrtl-ingest/F42/xiangshan-step-final/model/grhsim_SimTop_tu272.cpp#L3894) · [F42 批次与 frame](../../ptmp/firrtl-ingest/F42/xiangshan-step-final/model/grhsim_SimTop_tu271.cpp#L2176) · [GSIM 活动组](../../ptmp/firrtl-ingest/F42/benchmark/gsim-matched/gsim-compile/model/SimTop100.cpp#L2)
- F42 的 `p_compute` 及其派发分块约占 4.41 G 周期，批次入口约占 10.66 G，Compute 辅助函数约占 140.27 G。辅助函数样本覆盖实际逻辑、活动位守卫、边界值发布和 NEXT 写入。F42 的每拍 8,068 个活跃 Compute 分区和 GSIM 的每拍 15,323 个活跃组衡量的工作粒度不同。GSIM 的口径含每拍约 1,595 个纯提交组和 916 个同时写 NEXT 与发布状态的组。 [F42 原始符号采样](../../ptmp/firrtl-ingest/F43/coremark50k/f42/samples.txt) · [F42 活动计数](../../ptmp/firrtl-ingest/F42/benchmark/coremark50k-reset-activity/activity.json) · [GSIM 组分类](../../ptmp/firrtl-ingest/F41/r14/gsim-census/summary.tsv)

### NEXT 写入和发布

- 同一个 `LoadQueueRAW.paddrModule.data` 有 32 行。GSIM 对固定 `$NEXT` 数组直接索引，在活动组内用固定长度循环发布。F42 对常量行下标也调用 `unordered_map::operator[]`，Commit 按全局脏位找到该数组，再遍历和清空哈希表。最终模型共有 3,918 个数组 NEXT 哈希表，3,247 个对应至多 64 行的数组。 [GSIM 写入](../../ptmp/firrtl-ingest/F42/benchmark/gsim-matched/gsim-compile/model/SimTop33.cpp#L20437) · [GSIM 发布](../../ptmp/firrtl-ingest/F42/benchmark/gsim-matched/gsim-compile/model/SimTop33.cpp#L19385) · [F42 写入发射](../../wolvrix/lib/emit/grhsim/cpu-st-cpp.cpp#L2631) · [F42 发布发射](../../wolvrix/lib/emit/grhsim/cpu-st-cpp.cpp#L3140)
- 调用链采样把约 1.46 G 分配器分支归到 Compute 插入和 Commit 清空，另有约 0.29 G 分支落在 Compute 调用的哈希表函数内。这个量级约占两端全机分支差额的五分之一，周期收益由 A/B 测定。F42 还为 146,301 个 NEXT 状态每拍扫描 2,286 个全局脏字，对命中的字逐状态测试，再在状态发生变化时唤醒读者。 [调用链统计](../../ptmp/firrtl-ingest/F42/benchmark/coremark50k-final-callers/allocator-callers.tsv) · [Commit 统计](../../ptmp/firrtl-ingest/F42/xiangshan-step-final/model/commit-stats.json)

## 实验切入点

1. **Compute 发射布局。** 固定 F42 的容量 64 分图检查点和 NEXT 布局，用现有 `inline-supernodes` 开关对照独立超节点函数版。记录周期、指令、分支、预测失败和 `.text` 大小。沿 `compute_active_batch_*_chunk*` 的高权重指令地址核对 frame 存取、边界发布、运算和写口守卫。F41 的 8 MiB 分段内联实验曾显著退化，F43 在单拍路径上独立测量。 [发射选项](../../wolvrix/docs/emit/grhsim-cpu-st-cpp.md#L79) · [F41 分段对照](F41-branch-optimization-plan.md#第-11-轮--按-gsim-的源码体积切分-compute)
2. **小数组 NEXT。** 单独测试至多 64 行的固定 NEXT 槽和行脏位，从 `LoadQueueRAW` 实例验证同址掩码合并、写入优先级和拍前读值，再用整机测分配器及哈希表路径的变化。将全局脏字扫描作为另一个对照，以便区分数组存储收益与调度收益。

候选按相同的双作业、无 PGO 构建在 CPU 2 串行交错运行。正确性使用 NEMU、提交和 UART 对账，并检查各自端点与 F42 的每拍 Compute 次数。整机墙钟和主机周期决定性能取舍。

从仓库根目录复现采样，`OUTPUT` 指向新的 `ptmp/` 输出目录。

```sh
make --no-print-directory -f ptmp/firrtl-ingest/F43/Makefile profile \
    OUTPUT="$PWD/ptmp/firrtl-ingest/F43/coremark50k-recheck"
make --no-print-directory -f ptmp/firrtl-ingest/F43/Makefile frontend \
    FRONTEND_OUTPUT="$PWD/ptmp/firrtl-ingest/F43/coremark50k-frontend-recheck"
```

## 迭代记录

### 第 1 轮 · 独立超节点函数

假设是独立函数能减少内联分块形成的调用链和跨函数临时值。候选从 F42 容量 64 的分图检查点生成，唯一发射参数差异为 `--no-inline-supernodes`。对照为 F42 最终单周期二进制。2026-11-30 启动重发射、双作业无 PGO 编译和 CoreMark 跟踪。 [启动日志](../../ptmp/firrtl-ingest/F43/r01-no-inline-launch.log)

```sh
WOLF_ENV_SOURCED=1 make --no-print-directory -f ptmp/firrtl-ingest/F42/Makefile \
    reemit compile trace compare \
    BUILD="$PWD/ptmp/firrtl-ingest/F43/r01-no-inline" \
    GRHSIM_CPP_DISABLE=inline-supernodes
```

候选重发射用时 194.68 秒，双作业无 PGO 编译用时 630.49 秒。两版的 34,445 个 Compute 分区成员和顺序一致，Commit 统计逐字节一致。基线生成 4,262 个 Compute 批次入口和 28,182 个批次分块，候选生成 180 个 Compute 批次入口、34,445 个独立超节点函数和 5,911 个超节点分块。ELF `.text` 从 84,372,570 字节降至 83,031,343 字节。 [发射布局](../../ptmp/firrtl-ingest/F43/r01-no-inline/layout.json) · [重发射资源](../../ptmp/firrtl-ingest/F43/r01-no-inline/resource-reemit_grhsim.json) · [编译资源](../../ptmp/firrtl-ingest/F43/r01-no-inline/resource-xs_firrtl_grhsim_build_emu.json)

候选与 GSIM 对账时，72,349 条跟踪记录和 35 个 UART 字节一致，首次提交为第 568 拍，结束快照与 F42 基线相同。CPU 2 上按基线、候选、候选、基线串行运行，四次均通过 NEMU 并在模拟器周期 50,001 结束。基线两次耗时 43.70、43.97 秒，候选为 41.42、41.46 秒。候选墙钟均值为 **41.44 秒**，较基线下降 **5.46%**，主机周期下降 5.35%，退休指令下降 2.77%，分支下降 2.44%，预测失败下降 3.53%。这轮测量使用无计数构建，候选逐拍活动数待实测。 [跟踪对账](../../ptmp/firrtl-ingest/F43/r01-no-inline/logs/coremark50k/comparison.json) · [配对结果](../../ptmp/firrtl-ingest/F43/r01-no-inline-paired/summary.json) · [配对输入与检查点](../../ptmp/firrtl-ingest/F43/r01-no-inline-paired/registration.json)

### 第 2 轮 · 小数组 NEXT 固定槽

以第 1 轮独立超节点版为控制，增加 `dense-next-arrays`。单时钟模型中，至多 64 个扁平行的逻辑数组用固定 NEXT 槽和一个行脏字。首次掩码写从 CUR 取旧值，同拍后续写按原写序合并到同一 NEXT 槽。Commit 遍历被写行、发布变化并清除行脏字。小数组已有分配和哈希调用链样本，整机可实测消除这些调用后的收益。整机重发射确认 3,247 个数组使用固定槽，NEXT 状态总数为 146,301。五个本地原生回归和三个生成仿真用例已通过，覆盖单周期 NEXT 与复位分频。 [测试日志](../../ptmp/firrtl-ingest/F43/r02-native-launch.log) · [Commit 统计](../../ptmp/firrtl-ingest/F43/r02-dense-next/model/commit-stats.json)

```sh
WOLF_ENV_SOURCED=1 make --no-print-directory -f ptmp/firrtl-ingest/F42/Makefile \
    reemit compile trace compare \
    BUILD="$PWD/ptmp/firrtl-ingest/F43/r02-dense-next" \
    GRHSIM_CPP_DISABLE=inline-supernodes GRHSIM_CPP_ENABLE=dense-next-arrays
```

重发射与双作业编译分别用时 187.52 和 630.24 秒。与第 1 轮相比，静态活动清单逐字节一致。整机 NEMU 跟踪与 GSIM 对齐 72,349 条完整提交及其拍号、35 个 UART 字节及其观测位置。候选和 GSIM 均在模拟器周期 50,001 结束，`TrapEvent` 快照分别为 `(73583, 49997, 0x8000131c)` 和 `(73584, 49998, 0x8000131e)`，与第 1 轮对账一致。 [跟踪对账](../../ptmp/firrtl-ingest/F43/r02-dense-next/logs/coremark50k/comparison.json) · [发射资源](../../ptmp/firrtl-ingest/F43/r02-dense-next/resource-reemit_grhsim.json) · [编译资源](../../ptmp/firrtl-ingest/F43/r02-dense-next/resource-xs_firrtl_grhsim_build_emu.json)

```sh
f43="$PWD/ptmp/firrtl-ingest/F43"
make --no-print-directory -f ptmp/firrtl-ingest/F42/benchmark/Makefile paired \
    F42_BUILD="$f43/r02-dense-next" F42_BASELINE_BUILD="$f43/r01-no-inline" \
    F42_CORRECTNESS_LOG="$f43/r02-dense-next/logs/coremark50k/xs_grhsim_f42-compare-single-clock.log" \
    F42_REQUIRE_SAME_CHECKPOINT=1 OUTPUT="$f43/r02-dense-next-paired"
```

CPU 2 配对中，控制两次耗时 41.41 和 41.63 秒，固定槽候选耗时 39.57 和 38.33 秒。候选均值 **38.95 秒**，较当批控制下降 **6.19%**。主机周期下降 6.01%，退休指令下降 7.02%，分支下降 12.12%，预测失败下降 2.08%。两次候选的墙钟和主机周期均优于两次控制，保留固定槽作为下一轮基线。分支失败率从 41.89% 升至 46.67%，因为退休分支的下降幅度明显大于失败次数。 [逐次运行](../../ptmp/firrtl-ingest/F43/r02-dense-next-paired/results.json) · [配对结果](../../ptmp/firrtl-ingest/F43/r02-dense-next-paired/summary.json) · [检查点与输入指纹](../../ptmp/firrtl-ingest/F43/r02-dense-next-paired/registration.json)

候选的独立用户态采样显示 Compute 约消耗 141.04 G 主机周期，Commit 约 56.28 G。Commit 入口和外层脏字扫描约占 2.90 G，进入 `commit_next_word_*` 后约消耗 53.37 G。这组数据将 Commit 的后续排查范围收窄到字内的状态测试、发布和读者唤醒。 [第 2 轮采样](../../ptmp/firrtl-ingest/F43/r02-profile/summary.json) · [指令地址样本](../../ptmp/firrtl-ingest/F43/r02-profile/f42/samples.txt)

随后直接按 GSIM、候选、候选、GSIM 运行同一无 PGO 对照。GSIM 两次耗时 20.86 和 20.98 秒，候选为 39.67 和 39.68 秒。均值为 **20.92 和 39.68 秒**，候选为 GSIM 的 **1.90 倍**。主机周期相差 98.03 G，候选退休指令为 GSIM 的 1.46 倍，分支为 2.62 倍，预测失败为 2.52 倍。这组对照使用的候选与上面的 38.95 秒配对均值为同一二进制。 [直接配对结果](../../ptmp/firrtl-ingest/F43/r02-vs-gsim/summary.json) · [输入和二进制指纹](../../ptmp/firrtl-ingest/F43/r02-vs-gsim/registration.json)

```sh
make --no-print-directory -f ptmp/firrtl-ingest/F43/Makefile paired-gsim \
    GRHSIM_BUILD="$PWD/ptmp/firrtl-ingest/F43/r02-dense-next" \
    OUTPUT="$PWD/ptmp/firrtl-ingest/F43/r02-vs-gsim"
```

### 第 3 轮 · 逐拍任务的分区

F42 的 DCache BloomFilter 中，一个 `$fatal` 和 38,283 个 GRH 操作共享 Compute 分区。`p_input` 每拍为该分区置位。分区中的一个拼接辅助函数占约 0.513 G 采样加权退休指令。GSIM 对应拼接分布在八个由数据变化唤醒的组，每组在 50,101 步中执行 1,095 次。下一轮用同一份分图前输入，测试逐拍任务独占分区，保留任务执行顺序，让纯数据分区按输入变化执行。记录分区成员、任务和数据分区唤醒次数及整机指标。 [F42 逐拍置位](../../ptmp/firrtl-ingest/F42/xiangshan-step-final/model/grhsim_SimTop_tu0.cpp#L64895) · [F42 断言](../../ptmp/firrtl-ingest/F42/xiangshan-step-final/model/grhsim_SimTop_tu268.cpp#L37329) · [GSIM 活动计数](../../ptmp/firrtl-ingest/F41/r14/gsim-census/fires.tsv)

第 2 轮仍能观测到同一热区。该分区及其辅助函数约占 1.57 G 退休指令和 0.89 G 主机周期。第三轮新增可选的 `--isolate-rising-calls`，让逐拍系统任务进入分图器已有的独立节点路径，数据依赖和副作用顺序继续通过分图边传递。定向回归把两个逐拍任务和数据生产者标在同一个语义节点，并检查两项任务各自独占分区。五项原生回归均通过。整机重分图从 F42 的优化后 flat GRH 恢复，使用容量 64 和第 2 轮发射配置。 [定向回归](../../ptmp/firrtl-ingest/F43/r03-native/native-test.log) · [重分图日志](../../ptmp/firrtl-ingest/F43/r03-reemit-launch.log)

```sh
fira="$PWD/ptmp/firrtl-ingest"
WOLF_ENV_SOURCED=1 make --no-print-directory -f ptmp/firrtl-ingest/F42/Makefile \
    reemit compile trace compare BUILD="$fira/F43/r03-isolate-rising" \
    MODEL_CHECKPOINT="$fira/F42/xiangshan-step-checkpoint/xiangshan_flat_grh.json" \
    GRHSIM_CPP_DISABLE=inline-supernodes GRHSIM_CPP_ENABLE=dense-next-arrays \
    GRHSIM_REEMIT_ISOLATE_RISING_CALLS=1
```

重分图和发射用时 229.75 秒。生成的 BloomFilter `$fatal` 只占一个分区成员，整机 Compute 分区从 34,445 增至 41,163，NEXT 状态、固定槽数组数和写口数保持一致。分区变化对活动和运行时的影响用整机对照测量。 [候选生成代码](../../ptmp/firrtl-ingest/F43/r03-isolate-rising/model/grhsim_SimTop_tu180.cpp#L113652) · [分区统计](../../ptmp/firrtl-ingest/F43/r03-isolate-rising/model/activation-stats.json) · [重发射资源](../../ptmp/firrtl-ingest/F43/r03-isolate-rising/resource-reemit_grhsim.json)

双作业无 PGO 编译用时 628.49 秒。整机 NEMU 跟踪与 GSIM 的 72,349 条完整提交及拍号、35 个 UART 字节及观测位置继续一致，候选复现原结束快照。配对运行的两次控制为 39.60 和 39.59 秒，候选为 37.15 和 37.19 秒。逐拍任务独立分区使均值从 **39.60 降至 37.17 秒**，下降 **6.12%**。主机周期下降 6.15%，退休指令下降 3.76%，分支下降 2.81%，分支预测失败下降 6.76%。保留这项改动用于后续组合验证。 [整机对账](../../ptmp/firrtl-ingest/F43/r03-isolate-rising/logs/coremark50k/comparison.json) · [配对结果](../../ptmp/firrtl-ingest/F43/r03-paired/summary.json) · [检查点和二进制指纹](../../ptmp/firrtl-ingest/F43/r03-paired/registration.json)

同批直接对照中，第三轮 GRHSIM 均值为 **37.21 秒**，GSIM 为 **20.72 秒**，比值为 **1.80 倍**。GRHSIM 多执行约 86.64 G 主机周期、29.17 G 退休指令和 6.86 G 分支。额外采样中，Compute 约占 136.10 G 主机周期，Commit 约占 49.60 G。两者之和约占采样用户态周期的 97%。 [直接配对结果](../../ptmp/firrtl-ingest/F43/r03-vs-gsim/summary.json) · [阶段采样](../../ptmp/firrtl-ingest/F43/r03-profile/summary.json)

#### GSIM 的 NEXT → CUR 复制占比

同一 CPU 上以 CoreMark 50k 串行采样，双方关闭 PGO，并复现各自的 NEMU 终点。GSIM 使用同一份生成代码和优化参数，增加 `-gline-tables-only` 后重编并重新采样。该构建的 `subStep` 符号范围与基准一致，`.text` 字节有差异，以下归因使用带行号二进制自身的样本。 [构建日志](../../ptmp/firrtl-ingest/F43/commit-share/build.log) · [采样记录](../../ptmp/firrtl-ingest/F43/commit-share/line-build-profile/summary.json)

| 测量范围 | 用户态主机周期采样权重 | 整次运行占比 |
| --- | ---: | ---: |
| GSIM，直接从 `$NEXT` 向 CUR 赋值的源码行，含数组复制循环 | 3.73 G / 105.95 G | **3.52%** |
| GRHSIM 第 3 轮，`p_commit()` 及其子函数 | 48.34 G / 184.43 G | **26.21%** |

GSIM 的 743 个样本按直接复制语句的源码位置归因。编译器可以合并或移动指令，周期采样也可能偏离实际触发指令，因此 3.52% 是复制开销的估计。GRHSIM 的函数范围包含脏位检查、状态比较、复制和读者唤醒。 [GSIM 复制归因](../../ptmp/firrtl-ingest/F43/commit-share/summary.json) · [复现入口](../../ptmp/firrtl-ingest/F43/commit-share/Makefile)

### 第 4 轮 · 按置位状态发布 NEXT

第 2 轮的 Commit 字内处理有 53.37 G 主机周期采样权重，其中 44.74 G 落在逐状态脏位测试及其分支，另有 4.92 G 落在值比较及其分支。采样地址可能因硬件采样偏移而邻近实际触发指令，实际收益由整机配对测量。候选只替换字内遍历，按位号升序处理置位状态，沿用原发布逻辑。第 4 轮和第 2 轮复用同一个分图检查点及 NEXT 布局。五项原生回归通过，生成用例检查了置位分派路径。 [归因明细](../../ptmp/firrtl-ingest/F43/r02-commit-pcs/summary.json) · [原生回归](../../ptmp/firrtl-ingest/F43/r04-native/native-test.log)

```sh
WOLF_ENV_SOURCED=1 make --no-print-directory -f ptmp/firrtl-ingest/F42/Makefile \
    reemit compile trace compare BUILD="$PWD/ptmp/firrtl-ingest/F43/r04-sparse-next-commit" \
    GRHSIM_CPP_DISABLE=inline-supernodes \
    GRHSIM_CPP_ENABLE='dense-next-arrays sparse-next-commit'
```

重发射用时 200.94 秒，2,286 个 NEXT 脏字均使用置位分派。 [发射资源](../../ptmp/firrtl-ingest/F43/r04-sparse-next-commit/resource-reemit_grhsim.json) · [Commit 统计](../../ptmp/firrtl-ingest/F43/r04-sparse-next-commit/model/commit-stats.json)

双作业编译用时 626.46 秒，生成用例编译运行通过，整机复现全部提交记录、UART 和结束快照。控制两次耗时 38.31、39.64 秒，置位分派候选耗时 39.30、39.35 秒，均值分别为 **38.98 和 39.33 秒**。候选墙钟增加 0.90%，主机周期增加 1.29%，退休指令增加 0.78%。分支减少 5.98%，分支预测失败减少 16.24%。独立采样中，Commit 的预测失败周期权重对应的退休分支预测失败估计从 2.49 G 降至 1.61 G，Commit 退休指令从 10.00 G 增至 10.52 G。置位分派保留为默认关闭的对照，第三轮继续作为基线。 [生成用例](../../ptmp/firrtl-ingest/F43/r04-generated-launch.log) · [整机对账](../../ptmp/firrtl-ingest/F43/r04-sparse-next-commit/logs/coremark50k/comparison.json) · [配对结果](../../ptmp/firrtl-ingest/F43/r04-paired/summary.json) · [阶段采样](../../ptmp/firrtl-ingest/F43/r04-profile/summary.json)

### 第 5 轮方案 · 单周期 NEXT 写入与活动位交接

第三轮单周期 GRHSIM 的 `p_commit()` 逐状态判断脏位，在提交时比较值，并为变化的状态唤醒读者。第五轮在 `p_compute()` 写 `NEXT` 时确定复制对象和下拍读者，把 `p_commit()` 收敛为数据复制和活动位的批量覆盖。 [第 3 轮生成代码](../../ptmp/firrtl-ingest/F43/r03-isolate-rising/model/grhsim_SimTop_tu273.cpp#L65017)

1. **数组按整个状态检测、提交和激活。** 每个数组保留完整的 `NEXT`，去掉行脏位、逐行变动记录和按行筛选读者。数组整体判等只产生一个变化结果，数组发生变化时整块复制，并激活该数组的全部读者。写口继续按原有使能、下标、掩码和优先级写入。同拍同址的掩码写依序合并到 `NEXT`，未写元素保留已有值。 [第 3 轮行脏位和逐行提交](../../ptmp/firrtl-ingest/F43/r03-isolate-rising/model/grhsim_SimTop_tu273.cpp#L65061) · [GSIM 整数组复制](../../ptmp/firrtl-ingest/F42/benchmark/gsim-matched/gsim-compile/model/SimTop33.cpp#L19385)
2. **`p_compute()` 比较新旧 `NEXT` 并生成 `next_active_bits`。** 旧值取本拍第一次有效写入前的 `NEXT`，新值取同拍全部有效写入合并后的 `NEXT`。比较覆盖完整逻辑值，标量按值比较，数组按整体比较。等值写和同拍写回旧值都无需安排复制或唤醒。发生变化时，登记该状态供 Commit 复制，并把生成时确定的读者掩码按位 OR 到 `next_active_bits`。没有读者的状态仍须登记复制。两套活动位使用同一分区编号。每拍 Compute 开始时清零 `next_active_bits`，本拍的输入变化、逐拍任务和前向组合传播继续写入 `active_bits`。 [当前 NEXT 写入发射](../../wolvrix/lib/emit/grhsim/cpu-st-cpp.cpp#L2647) · [当前活动位发射](../../wolvrix/lib/emit/grhsim/cpu-st-cpp.cpp#L1649)
3. **`p_commit()` 复制并覆盖。** 直接处理 Compute 登记的复制对象，标量直接赋值，数组整块从 `NEXT` 复制到 `CUR`。复制完成后按连续位图批量执行 `active_bits = next_active_bits`，零位一并覆盖。Commit 去掉值比较、脏位扫描和逐状态读者激活。本拍活动由 Compute 的拓扑派发消费完毕，下一次 `p_input()` 在交接后的 `active_bits` 上叠加新输入和逐拍任务。 [现有单周期调用顺序](../../wolvrix/lib/emit/grhsim/cpu-st-cpp.cpp#L3115)

初始化和首拍复位对 `CUR` 与持久 `NEXT` 建立一致的初值，首拍仍执行初始全分区遍历。每拍 Compute 的状态读口从 `CUR` 取值，写口在 `NEXT` 中合并。以 `q <= d`、`r <= f(q)` 为例，第 `k` 次 Compute 读拍前 `q.CUR`，算好 `r.NEXT`。本次 Commit 发布 `q.CUR` 和 `r.CUR`，再交接活动位。新 `q.CUR` 在第 `k+1` 次 Compute 影响 `r.NEXT`，并由第 `k+1` 次 Commit 发布到 `r.CUR`。

数组的新旧值判等以整个逻辑数组为单位。发射时如何利用写口消除额外扫描或快照，以及 Compute 如何登记待复制对象，留到实现时用生成代码和实测选定。

定向验证覆盖首拍初始化与复位、等值写、同拍写回旧值、同拍同址掩码合并及写入优先级、未写数组元素保留、零活动位覆盖、本拍组合传播和两级寄存器的一拍延迟。随后以第 3 轮为 GRHSIM 控制，沿用同一分图和单周期、双边无 PGO 的 CoreMark 50k 对照，按 F43 口径对账并记录各轮结果。分别记录 Compute 和 Commit 的主机周期、数组比较与复制开销和读者分区执行次数，用整机墙钟和主机周期判断移出 Commit 的工作是否带来净收益。

### 第 5 轮 · 单周期 NEXT 写入与活动位交接

单写口在更新目标时归并为一个状态变化结果。多写口在所属分区完成有序写入后，以拍前 `CUR` 作为旧 `NEXT` 的等值参照，兼顾重叠写和同拍写回旧值。每个变化状态登记一次复制操作，并将读者位并入 `next_active_bits`。Commit 顺序执行已登记的复制，再整批覆盖活动位。若 Compute 被回调异常中断，恢复执行后、进入 Commit 前重新核对已暂存的状态和读者活动。 [写入和登记发射](../../wolvrix/lib/emit/grhsim/cpu-st-cpp.cpp#L2564) · [复制与恢复发射](../../wolvrix/lib/emit/grhsim/cpu-st-cpp.cpp#L3184)

从第 3 轮容量 64 的已分图检查点重发射，耗时 191.9 秒。两轮的活动统计逐字节一致，均有 41,163 个 Compute 分区、440,550 条状态变化激活边。第 5 轮使用 5,146 字节的下拍活动位图和 146,301 个持久 NEXT 状态。资源封装因当前环境无法访问用户 systemd 而退出，重发射和双作业编译改走仓库直接目标，编译关闭 PGO。 [发射日志](../../ptmp/firrtl-ingest/F43/r05-next-activity/logs/reemit-direct.log) · [活动统计](../../ptmp/firrtl-ingest/F43/r05-next-activity/model/activation-stats.json) · [提交统计](../../ptmp/firrtl-ingest/F43/r05-next-activity/model/commit-stats.json)

无 PGO 双作业编译耗时 654.29 秒。五项原生回归和五个生成模型用例通过，覆盖同拍标量和数组写回旧值、掩码优先级、未写行初值、活动位交接、跨拍采样与 DPI 异常恢复。香山 CoreMark 50k 的 72,349 条完整提交及其拍号、35 个 UART 字节及其观测位置均与 GSIM 一致，两侧均在模拟器周期 50,001 结束。 [原生测试](../../ptmp/firrtl-ingest/F43/r05-native-final/native-test.log) · [生成模型测试](../../ptmp/firrtl-ingest/F43/r05-generated-final.log) · [整机对账](../../ptmp/firrtl-ingest/F43/r05-next-activity/logs/coremark50k/comparison.json)

CPU 2 上串行交错配对，双方关闭 PGO。第 3 轮的墙钟均值为 37.08 秒，第 5 轮为 **32.76 秒**，下降 **11.66%**。主机周期下降 11.78%，退休指令下降 4.02%，退休分支下降 16.12%，分支预测失败下降 24.17%。单独与 GSIM 同批配对时，第 5 轮平均 **32.23 秒**，GSIM 平均 **20.69 秒**。第 5 轮的墙钟为 GSIM 的 **1.56 倍**，主机周期为 1.57 倍。 [与第 3 轮配对](../../ptmp/firrtl-ingest/F43/r05-paired/summary.json) · [与 GSIM 配对](../../ptmp/firrtl-ingest/F43/r05-vs-gsim/summary.json) · [检查点和输入指纹](../../ptmp/firrtl-ingest/F43/r05-paired/registration.json)

独立的用户态周期采样中，Commit 从 **49.60 G 降至 8.72 G**，占整次采样的比重从 **25.95% 降至 5.37%**。第 5 轮的复制辅助函数占 5.34 G，入口与派发占 3.37 G。Compute 从 136.10 G 增至 151.42 G。符号归因将落在 libc 内的复制和比较样本计入库函数。配对运行的整机周期和墙钟均下降，第 5 轮保留为单周期默认路径。 [第 3 轮采样](../../ptmp/firrtl-ingest/F43/r03-profile/summary.json) · [第 5 轮采样](../../ptmp/firrtl-ingest/F43/r05-profile/summary.json) · [Commit 派发指令](../../ptmp/firrtl-ingest/F43/r05-profile/commit-disassembly.txt)

独立计数构建中，两轮均执行 50,101 次单周期步进、774,748,778 次 Compute 分区、846,767,934 次有效写口操作和 192,999,650 次标量状态更新。复制辅助函数内部的周期采样权重中，标量占 5.16 G，数组占 0.18 G。全进程的 libc 比较函数另占约 0.24 G，数组判等也可能内联在 Compute 中，完整的数组判等开销尚未单独归因。 [第 3 轮计数](../../ptmp/firrtl-ingest/F43/r03-count/activity.json) · [第 5 轮计数](../../ptmp/firrtl-ingest/F43/r05-count/activity.json) · [复制归因](../../ptmp/firrtl-ingest/F43/r05-profile/copy-helper-cost.json) · [采样明细](../../ptmp/firrtl-ingest/F43/r05-profile/f42/samples.txt)

ELF `.text` 从 79.20 MB 增至 89.12 MB。Compute 在发现状态变化时登记该状态的复制函数，Commit 按登记顺序间接调用，最后一次性复制 5,146 字节的活动位图。 [生成的 Commit](../../ptmp/firrtl-ingest/F43/r05-next-activity/model/grhsim_SimTop_tu288.cpp#L226143) · [Commit 反汇编](../../ptmp/firrtl-ingest/F43/r05-profile/commit-disassembly.txt)

### 第 6 轮方案 · 写口分组与系统任务调度

#### 写口保留在 `$NEXT` Compute Node

单时钟分图前，`NodeBuilder` 在所有写口有同一个明确的 `$NEXT` 归属、且分组后仍可拓扑调度时，将同一状态的普通写口、复位写口和 `$NEXT` 中能归入该节点的局部计算放到一个 Compute Node，分区容量按一个成员计。共享 op 按 `NodeBuilder` 的执行归属规则选定节点。写口分组无法采用原有 `$NEXT` 边界时，用单独的 Compute Node 容纳该状态的全部写口。节点内依照数据依赖调度计算，并按 `writerOrder` 执行写口。 [FIRRTL 写口归属](../../wolvrix/lib/ingest/firrtl/lower.cpp#L620) · [分图构图](../../wolvrix/lib/transform/grhsim/activity-partition.cpp#L336)

F44 在容量 21 的入口查到 62,798 个独立写节点同时有按状态名配对的 `$NEXT` 计算节点，其中 7,896 个在分图后仍至少有一个计算片段落在不同超节点。第 5 轮将 `timer` 的写入与局部计算拆成两个 Compute Node。第 6 轮组合组的入口 trace 中，普通写、同步复位写和两条局部计算均由 Compute Node 2540866 承载，归属 `timer$NEXT`。分区通过拓扑及结构校验。 [F44 入口对账](F44-single-clock-graph-structure-plan.md#grh-从-semanticnode-到分区入口的计数) · [分图后配对统计](../../ptmp/firrtl-ingest/F44/node-builder-audit/writer-next-supernodes.txt) · [组合组入口 trace 摘录](../../ptmp/firrtl-ingest/F43/r06-combined/logs/partition-counts.txt)

以第 5 轮为控制，从同一份 F42 post-opt flat 检查点以容量 15 重分图。对照入口 Compute Node 数、最终 Compute 超节点数和跨区数据边，量化写口分组的影响。用 CoreMark 50k 对账提交和 UART，再按 F43 的无 PGO 配对口径测墙钟和主机周期。容量 15 下与 GSIM 的超节点差距能缩小多少，以对照结果为准。

#### 系统任务随超节点活动执行

GRH 单周期模式取消对 `$fatal`、`$printf` 等系统任务的剥离和逐拍强制激活。任务与组合逻辑一起参与普通分图，可以同属一个 Compute 超节点。初始化后，超节点由输入值变化置位，任务随该超节点执行，再按自身的使能和条件决定是否产生副作用。同组其他成员的输入变化也可以唤醒该超节点。持续使能且输入稳定时，`$printf` 的输出次数取决于超节点实际进入的次数。 [F44 系统任务对照](F44-single-clock-graph-structure-plan.md#系统任务的分图与激活)

用 DCache BloomFilter 的 `$fatal` 核对任务和组合逻辑的超节点归属及活动位守卫。定向检查条件从通过变为失败时能触发断言，以及持续使能的 `$printf` 随组活动输出。以第 5 轮为控制测超节点执行次数和 CoreMark 50k 性能，先单独测量任务调度改动，再测量与写口分组的组合效果。

#### 容量 15 实测

三组 GRH 使用同一份 F42 post-opt flat 检查点和分区容量 15。第 5 轮作为对照，任务组只改系统任务调度，组合组同时开启写口分组。生成模型以 10 个编译作业构建，正式跑分在 CPU 2 上串行交错，双方关闭 PGO。 [复验 Makefile](../../ptmp/firrtl-ingest/F43/r06-bench/Makefile) · [配置和指纹](../../ptmp/firrtl-ingest/F43/r06-combined-paired/registration.json)

| GRH 构建 | 入口 Compute Node | Compute 超节点 | 跨超节点数据边 | 每步进入 Compute 超节点次数 |
| --- | ---: | ---: | ---: | ---: |
| 第 5 轮对照 | 2,618,778 | 102,768 | 827,398 | 22,428.03 |
| 第 6 轮，仅系统任务 | 2,610,945 | 97,309 | 826,742 | 14,111.53 |
| 第 6 轮，系统任务和写口 | 2,540,867 | 89,913 | 778,858 | 13,527.67 |

仅改任务调度，入口少 7,833 个 Compute Node。加入写口分组后，入口再少 70,078 个 Compute Node。组合组相对第 5 轮少 12,855 个 Compute 超节点（12.51%）和 48,540 条跨超节点数据边（5.87%）。 [第 5 轮活动统计](../../ptmp/firrtl-ingest/F43/r06-control/model/activation-stats.json) · [任务组计数](../../ptmp/firrtl-ingest/F43/r06-tasks/logs/partition-counts.txt) · [组合组计数](../../ptmp/firrtl-ingest/F43/r06-combined/logs/partition-counts.txt)

独立计数构建均运行 50,101 步，含 100 次复位步进。仅改任务调度使每步超节点进入次数下降 37.08%，组合组较第 5 轮下降 39.68%。三组均记录到 192,999,650 次标量状态更新。 [第 5 轮运行计数](../../ptmp/firrtl-ingest/F43/r06-control-count/activity.json) · [任务组运行计数](../../ptmp/firrtl-ingest/F43/r06-tasks-count/activity.json) · [组合组运行计数](../../ptmp/firrtl-ingest/F43/r06-combined-count/activity.json)

组合组的 330,332 个写口覆盖 146,301 个状态。145,675 个状态保留原有写侧 SemanticID，其中 93,201 个状态在承载写口的 Compute Node 中也有计算 op。在这 145,675 个状态中，145,656 个保留了全部独占 Compute 成员，计入共享成员后有 10,228 个保留了全部成员。另有 17 个状态的写口缺少共同的唯一 SemanticID，609 个状态的入口写节点使用了其他归属或无归属。同一状态的写口始终在同一个 Compute Node。 [写口归属和成员统计](../../ptmp/firrtl-ingest/F43/r06-bench/plumbing/combined-next-state-members.tsv)

| 同批配对 | 候选／对照墙钟（秒） | 候选／对照主机周期（十亿） | 墙钟变化 |
| --- | ---: | ---: | ---: |
| 第 6 轮仅系统任务／第 5 轮 | 32.830／33.155 | 169.478／170.898 | −0.98% |
| 第 6 轮组合／第 5 轮 | 32.550／33.695 | 168.087／173.830 | −3.40% |
| 第 6 轮组合／GSIM | 32.550／20.715 | 167.600／105.508 | 1.571 倍 |

第 6 轮与第 5 轮的配对各含两次候选和两次对照运行。组合组相对第 5 轮的主机周期下降 3.30%。任务组与组合组各用自己的同批第 5 轮均值，写口分组的独立耗时未单测。 [任务组配对](../../ptmp/firrtl-ingest/F43/r06-tasks-paired/summary.json) · [组合组配对](../../ptmp/firrtl-ingest/F43/r06-combined-paired/summary.json) · [GSIM 配对](../../ptmp/firrtl-ingest/F43/r06-combined-vs-gsim/summary.json)

三组均与 GSIM 对齐 72,349 条提交及拍号、35 个 UART 字节及观测位置，并停在模拟器周期 50,001。GRH 的 `TrapEvent` 结束快照仍比 GSIM 少一条退休指令和一个 cycle，PC 分别为 `0x8000131c` 和 `0x8000131e`。定向生成模型验证了稳定输入时抑制任务、值变化后重新激活、`$printf` 输出和 `$fatal` 触发。整机生成代码中，BloomFilter 的 `$fatal` 随所在的 Compute 超节点活动位执行。 [第 5 轮对账](../../ptmp/firrtl-ingest/F43/r06-control/logs/coremark50k/comparison.json) · [任务组对账](../../ptmp/firrtl-ingest/F43/r06-tasks/logs/coremark50k/comparison.json) · [组合组对账](../../ptmp/firrtl-ingest/F43/r06-combined/logs/coremark50k/comparison.json) · [定向运行测试](../../ptmp/firrtl-ingest/F43/r06-bench/native/generated-task.log) · [生成的 BloomFilter 调用](../../ptmp/firrtl-ingest/F43/r06-combined/model/grhsim_SimTop_tu247.cpp#L17943)
