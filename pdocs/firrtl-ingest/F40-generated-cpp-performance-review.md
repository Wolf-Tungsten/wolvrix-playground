# F40 生成 C++ 的性能差距复盘

F39 把 Compute 分图结构对齐到接近 GSIM（容量 15 时 87,300 对 84,548 个 SuperNode），但香山 CoreMark 50k 仍是 70.1 秒对 21.3 秒。第 1 到第 6 节用生成的 C++ 和硬件计数器复盘 F39 基线。第 7 节记录影子分区 Commit 设计、实现和复测。 [F39 容量 15 对照](F39-compute-partition-alignment-plan.md#容量-15-性能对照)

**结论先行。** 差距主要不在组合逻辑本身。GRHSIM 的 SuperNode 函数体执行的指令数（约 79.4G）与 GSIM 整个模型（79.6G）相当，耗时约为 GSIM 全部耗时的 1.19 倍。剩下约 61% 的时间花在 GSIM 没有独立开销的两处：Commit 阶段（37%）和 Compute 调度分发（24%）。这两处指令少、分支预测失败多，IPC 只有 0.19 和 0.21。

## 1. 对象和方法

- **对象。** F39 容量 15 对照留下的两套非 PGO 可执行文件及其生成物，未重新生成或编译。GRHSIM 为可读版（具名变量、源码注释、可读 frame），379 个 `.cpp`；GSIM 为同源 `SimTop.fir` 的容量 15 版本，331 个 `.cpp`。 [GRHSIM 模型](../../ptmp/firrtl-ingest/F39/capacity15/grhsim15/model/manifest.json) · [GSIM 模型](../../ptmp/firrtl-ingest/F39/capacity15/gsim15/gsim-compile/model/SimTop_supernode_stats.json)
- **测量。** 沿用 F39 的运行参数（CoreMark、NEMU difftest、50k 周期、CPU 2），经现有 `run_xs_firrtl_grhsim_emu` / `run_xs_gsim_emu` 目标运行，用 `XS_EMU_PREFIX` 包一层 `perf stat` 或 `perf record`。共三遍：整体计数、`cycles:u` 采样、六个事件按固定周期采样。 [计数脚本](../../ptmp/firrtl-ingest/F40/run-perf.sh) · [分事件脚本](../../ptmp/firrtl-ingest/F40/run-perf-events.sh)
- **阶段归属。** 按采样符号名归类：`sn_*` 为 SuperNode 函数体，`compute_active_batch_*` 与 `p_compute` 为 Compute 分发，`commit_block_*` 与 `p_commit*` 为 Commit。GSIM 的函数体内联在 `subStep*` 里，无法再拆。 [归类脚本](../../ptmp/firrtl-ingest/F40/phase.py)
- **限制。** 只有一个负载、一次运行。`perf stat` 十个事件复用计数器，覆盖率约 55%，数值是按比例放大的估计。采样有 skid，分支预测失败的代价可能记到相邻指令上，阶段占比按粗粒度使用。未打开 `WOLVRIX_GRHSIM_PERF`，所以每次 `eval` 的轮数、每周期执行的 SuperNode 数和实际写入数都没有实测值，文中相关数字是从指令数反推的估计，已逐处标注。

## 2. 整体计数

两端 NEMU 与 harness 合计不到 1.5% 的采样，下表可视为模型本身的开销。 [GSIM 计数](../../ptmp/firrtl-ingest/F40/gsim15.stat.txt) · [GRHSIM 计数](../../ptmp/firrtl-ingest/F40/grhsim15.stat.txt)

| 50k 周期合计 | GSIM 15 | GRHSIM 15 | GRHSIM / GSIM |
| --- | ---: | ---: | ---: |
| 宿主耗时（秒） | 21.84 | 71.40 | 3.27 |
| CPU 周期 | 108.8G | 364.6G | 3.35 |
| 指令 | 79.6G | 128.3G | 1.61 |
| IPC | 0.73 | 0.35 | 0.48 |
| 分支 | 4.47G | 20.20G | 4.52 |
| 分支预测失败 | 2.16G | 8.33G | 3.85 |
| L1 数据缓存读缺失 | 2.01G | 4.70G | 2.34 |
| L1 指令缓存缺失 | 0.33G | 1.30G | 3.96 |
| iTLB 缺失 | 0.28G | 0.63G | 2.28 |
| 代码段大小 | 55.7 MB | 110.4 MB | 1.98 |
| 峰值 RSS | 60 MB | 109 MB | 1.80 |

指令只多 61%，周期多 235%。每个模拟周期 GRHSIM 多出约 12.3 万次分支预测失败（16.7 万对 4.3 万）。分支多 4.5 倍是最突出的结构差异。

## 3. GRHSIM 各阶段占比

[周期占比](../../ptmp/firrtl-ingest/F40/grhsim15.phase-cycles.txt) · [分事件占比](../../ptmp/firrtl-ingest/F40/grhsim15.phase-events.tsv)

| 阶段 | 周期 | 指令 | 分支 | 分支预测失败 | L1d 缺失 | L1i 缺失 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| SuperNode 函数体（`sn_*`，含拆出的 chunk） | 35.6% | 61.9% | 32.7% | 26.6% | 47.3% | 29.3% |
| Commit（`commit_block_*` + `p_commit*`） | 37.1% | 19.5% | 45.8% | 46.1% | 36.9% | 23.2% |
| Compute 分发（`compute_active_batch_*` + `p_compute`） | 24.4% | 14.7% | 17.6% | 25.5% | 8.4% | 45.2% |
| 其余（`p_event`、`p_input`、`p_output`、其他模型函数、harness、NEMU） | 2.9% | 3.9% | 3.9% | 1.8% | 7.4% | 2.3% |

用整体计数换算成绝对量：

| 阶段 | 周期 | 指令 | IPC | 相对 GSIM 全部周期 |
| --- | ---: | ---: | ---: | ---: |
| SuperNode 函数体 | 129.8G | 79.4G | 0.61 | 1.19 |
| Commit | 135.1G | 25.0G | 0.19 | 1.24 |
| Compute 分发 | 88.8G | 18.9G | 0.21 | 0.82 |

GSIM 的 108.8G 周期已经包含它自己的寄存器更新、激活标记和调度。GRHSIM 只算函数体就已略多于此，Commit 和分发是净增。两者合计 223.9G 周期，占差距（255.8G）的 88%。

## 4. 可能的问题

按估计影响排序。每条先写生成代码的现状，再写 GSIM 的对应做法和证据。影响上限取该阶段的周期占比，实际收益会更小。

### 4.1 Commit 按使能电平执行写口，不按变化驱动（上限 37%）

- **动态测量。** PERF=1 的 50k 运行有 100,103 次 `eval`、200,657 轮（2.0045 轮/eval，4.013 轮/设计周期），53 次 eval 只跑一轮、99,547 次跑两轮、503 次超过两轮。clock 高/低各有 50,051 / 50,052 次 eval、100,604 / 100,053 轮。执行 755,087,322 个 SuperNode（15,103 次/周期），共调用 234,223,871 个 commit block，执行 3,352,877,041 个 writer body，其中 202,858,751 次改变标量状态；`touchedScalarStateCount / touchedWriteCount` 为 6.05%，变化标量约占静态 331,546 个 writer 的 1.22%/周期。使能掩码段跳过 468,207,986 次。每周期分别为 4,685 次 block 调用、67,063 次 writer body、4,057 次标量变化和 9,365 次掩码段跳过。运行终点匹配 F39：73,580 条指令、设计周期 49,996、PC `0x80001312`。 [基础计数](../../ptmp/firrtl-ingest/F40/commit-perf/logs/xs_grhsim_f40-commit-perf.log#L18) · [终点 PC](../../ptmp/firrtl-ingest/F40/commit-perf/logs/xs_grhsim_f40-commit-perf.log#L17) · [完整归一化结果](../../ptmp/firrtl-ingest/F40/commit-dynamic-census.tsv#L1) · [扩展 clock/round 计数](../../ptmp/firrtl-ingest/F40/commit-perf-detail/run.log#L25) · [SuperNode 计数点](../../wolvrix/lib/emit/grhsim/cpu-st-cpp.cpp#L2180) · [运行参数](../../ptmp/firrtl-ingest/F40/run-perf.sh)
- **解读（推断）。** 实测修正了复盘初稿“每个沿扫过全部写口”的说法。每周期执行约 6.7 万个 writer body，占静态写口的 20%。其中约 3.5 万个来自每周期都被调用的 block 里的无使能写口（34,716 个标量、532 个数组），它们不测使能位，也无法被使能掩码段跳过；约 3.1 万个是使能位为真的写口；latch 约 800 次，数组约 700 次。真正改变标量状态的只有 4,057 个。Commit 每周期约 7.7 万次分支预测失败（占全部 8.33G 的 46.1%），与 writer body 数同量级，所以代价更可能来自稀疏使能位的逐位测试分支和依赖数据的新旧值比较，而不是访存量。按此推断，无使能写口和“使能为真但值不变”的写口各占可省工作量的大约一半，两类都要被 dirty 方案覆盖。 [逐 block 写口类型与调用率](../../ptmp/firrtl-ingest/F40/commit-dynamic-census.tsv#L34) · [分事件占比](../../ptmp/firrtl-ingest/F40/grhsim15.phase-events.tsv)
- **静态 census。** 331,546 个 writer 中，259,113 个是标量寄存器写口，72,031 个是数组写口，402 个是 latch 写口；295,889 个有使能位，35,657 个无需使能测试。Compute 中 99,992 个变化检测边界值用于本地 writer enable，主要由 `grh.bitAnd`（58,678）和 `grh.assign`（40,431）产生。共有 147,099 个具名目标，其中 74,860 个目标有多个 writer（259,307 个 writer 落在这些目标上；数组目标按数组名聚合）。主时钟 block 0 有 102,821 个 writer（66,695 个使能标量、33,765 个无使能标量、2,337 个使能数组、24 个无使能数组）。 [writer 类型](../../ptmp/firrtl-ingest/F40/commit-writer-census.tsv#L11344) · [多 writer 目标数](../../ptmp/firrtl-ingest/F40/commit-writer-census.tsv#L11351) · [按 block 分类](../../ptmp/firrtl-ingest/F40/commit-writer-census.tsv#L2) · [使能边界值 producer census](../../ptmp/firrtl-ingest/F40/boundary-store-census.tsv#L6)
- **热 block 与事件。** 按周期采样，block 0、3、453、1 分别占总样本周期 10.80967%、6.90131%、4.69762%、1.92871%。block 1 有 6,811 个 writer（6,765 标量和 46 数组，均带 enable），block 3 有 27,117 个（26,104 标量和 1,013 数组，均带 enable），block 453 有 38,085 个（37,673 使能标量、340 使能数组、72 无使能数组）。block 0 由主 `clock` 触发；block 1 还响应 `intBuffer_REG_NEXT` 事件，block 3 还响应 `backendStall_last_REG_NEXT` 事件，所以与 block 0 分组不同。block 453 的发射条件也显示为主 `clock`，生成 chunk 注释显示它是同状态的 writerOrder=1，而 block 0 有 writerOrder=0；它与 block 0 分开是为保留 writer 优先级。 [hot block 周期样本](../../ptmp/firrtl-ingest/F40/commit-hot-block-periods.tsv#L1) · [block 1 静态类型与 event](../../ptmp/firrtl-ingest/F40/commit-writer-census.tsv#L3) · [block 3 静态类型与 event](../../ptmp/firrtl-ingest/F40/commit-writer-census.tsv#L5) · [block 1/3 的发射事件](../../ptmp/firrtl-ingest/F40/commit-writer-census.tsv#L5675) · [block 3 的附加 event](../../ptmp/firrtl-ingest/F40/commit-writer-census.tsv#L5677) · [block 453 静态类型](../../ptmp/firrtl-ingest/F40/commit-writer-census.tsv#L455) · [block 453 的 timer writerOrder=1](../../ptmp/firrtl-ingest/F39/capacity15/grhsim15/model/grhsim_SimTop_tu331.cpp#L85662) · [block 0 的 timer writerOrder=0](../../ptmp/firrtl-ingest/F39/capacity15/grhsim15/model/grhsim_SimTop_tu316.cpp#L38)
- **实现路径。** `partition-commit` 按目标写优先级、level-sensitive 标志和 edge pulse 分组；`analyzeBoundaries` 为动态使能分配 writer ordinal；`publishWriterEnables` 在使能值变化时更新电平位图；`writer` 发射使能检查、数组索引界限和标量新旧值比较；`buildCommit` 发射 block 的 edge 条件、64-bit 掩码段检查和 `needs_next_round`。标量只在值改变时置消费者 pending，数组 writer 当前无相等比较，写后总会置 pending。 [`partition-commit`](../../wolvrix/lib/transform/grhsim/partition-commit.cpp#L66) · [使能 ordinal](../../wolvrix/lib/emit/grhsim/cpu-st-cpp.cpp#L860) · [使能位更新](../../wolvrix/lib/emit/grhsim/cpu-st-cpp.cpp#L1250) · [writer 比较和通知](../../wolvrix/lib/emit/grhsim/cpu-st-cpp.cpp#L1920) · [block 发射与掩码段](../../wolvrix/lib/emit/grhsim/cpu-st-cpp.cpp#L2239)
- **GSIM 路径。** `AST2Graph` 为寄存器建立 `$NEXT` 节点；`addUpdateTree` 将该值接回当前寄存器，`updateActivate` 令 NEXT 的下游包含寄存器更新 SuperNode。发射器对普通节点比较新旧值后置 pending，寄存器 reset 节点走专用 reset 激活路径。多条赋值合并进 next 图；数组及 memory writer 通过 writer/readwriter 激活读者，不能简单按标量 NEXT 比较推断。 [寄存器与 `$NEXT`](../../reference/gsim/src/AST2Graph.cpp#L662) · [更新树与 reset](../../reference/gsim/src/Node.cpp#L208) · [寄存器更新及 memory reader 激活](../../reference/gsim/src/Node.cpp#L236) · [NEXT 改变检测](../../reference/gsim/src/cppEmitter.cpp#L777) · [reset 激活](../../reference/gsim/src/cppEmitter.cpp#L1037) · [depth-1 memory 转寄存器](../../reference/gsim/src/AST2Graph.cpp#L2020)
- **跳过条件。** 只有在当前 event domain 和优先级顺序下能证明 writer 不改变任何状态或后续固定点结果时才可跳过。dirty 状态至少要覆盖 next data、enable 电平、数组 index、mask 和 latch 条件变化；事件未触发时保留 dirty 到该事件触发；同目标的其他 writer 改变当前值时重新考虑后续 writer；同步/异步 reset 覆盖路径必须触发；同一 eval 后续 round 新变为真的 enable 或新变化的 index/data 必须在该 round 提交。level-sensitive latch block 当前每个 fixed-point round 都调用，dirty 不能把仍为真的电平条件丢掉。外部 clock/reset 仍驱动事件，派生时钟和多事件域仍按现有边沿判定。 [优先级与 event 分组](../../wolvrix/lib/transform/grhsim/partition-commit.cpp#L78) · [index/mask/enable 发射](../../wolvrix/lib/emit/grhsim/cpu-st-cpp.cpp#L1920) · [轮次与提交返回条件](../../wolvrix/lib/emit/grhsim/cpu-st-cpp.cpp#L2224) · [每轮执行的 latch block 452](../../ptmp/firrtl-ingest/F40/commit-dynamic-census.tsv#L485)
- **方案比较与建议。** writer 级 dirty 位最精确；扩展计数显示 3,318,161,973 次非数组 writer body（含 latch）中，有 3,115,303,222 次没有改变标量状态（62,311 次/周期），这是可避免标量 body 工作的 workload 上限，不是预期加速。数组另有 34,715,068 次 writer body 调用，latch 40,221,306 次已包含在非数组总数中；Commit 总收益仍不超过 37.1%。GSIM 式每状态 update-node 的激活规模至多由当前 4,057 次标量变化 writer 调用/周期约束，另需覆盖数组和 latch；实际不同状态数和更新节点数没有单独计数。64-writer word dirty summary 可复用当前掩码分组，当前已测得全零段跳过 9,365 次/周期；dirty 分布下还可多跳过多少段未测。建议先评估 writer 级 dirty 位并保留复杂目标的保守执行路径，再与 word summary 做 A/B；验收须覆盖多 writer 优先级、同步/异步 reset、动态数组地址/mask、门控/派生 clock 和同 eval 多轮，并核对 difftest、block 调用数、array/scalar 写数及终点。 [标量与数组/latch 动态计数](../../ptmp/firrtl-ingest/F40/commit-dynamic-census.tsv#L9) · [Commit block 与 p_commit 样本周期](../../ptmp/firrtl-ingest/F40/grhsim15.phase-cycles.txt#L1) · [p_commit 样本周期](../../ptmp/firrtl-ingest/F40/grhsim15.phase-cycles.txt#L4) · [布尔 latch writer 样例](../../ptmp/firrtl-ingest/F39/capacity15/grhsim15/model/grhsim_SimTop_tu331.cpp#L81555)
- **测量边界。** 原生 `touchedWriteCount` 包含带使能位与无使能 writer，且数组只在 index 合法时计数；扩展运行补充了 clock 高低轮数和数组/latch writer body 调用。按 block 入口插桩得到的 per-block call 总和为 234,173,819，比原生 `commitBatchExecCount` 少 50,052，因此不据此报告各 block 的动态调用数，需后续查明插桩路径遗漏。`commitEnableWordSkips` 只计掩码段全零的跳过次数，没有总的动态探测数作分母。writer 注释没有保存 next-value operand 身份，所以共享 next 源的精确 writer 对数无法从此生成物恢复。数组写口共 72,031 个，但当前注释将 lowered memory 和普通数组写口都标为 array writer，无法可靠拆分 memory 数；数组目标的重复 writer 数也按数组名聚合。 [逐 block 计数和差额](../../ptmp/firrtl-ingest/F40/commit-dynamic-census.tsv#L21) · [扩展仪表化代码](../../ptmp/firrtl-ingest/F40/instrument-commit-model.py#L1) · [修正插桩位置](../../ptmp/firrtl-ingest/F40/correct-commit-block-counters.py#L1) · [writer 类型明细](../../ptmp/firrtl-ingest/F40/commit-writer-census.tsv#L11344) · [GRH 数组 writer 映射](../../wolvrix/lib/transform/grhsim/grh-to-grhsim.cpp#L300) · [生成 writer 注释样例](../../ptmp/firrtl-ingest/F39/capacity15/grhsim15/model/grhsim_SimTop_tu331.cpp#L42)

### 4.2 每周期约四轮调度，GSIM 一遍（影响分散在 4.1 和 4.3 中）

- **现状。** `eval()` 是 `do { p_event(); p_compute(); } while (p_commit());`。任何状态写入都置 `needs_next_round`，所以上升沿那次 `eval` 至少两轮。harness 每周期调两次 `step()`（`clock=1` 和 `clock=0`），下降沿再走至少一轮。每一轮都要：`p_commit` 判 5,670 个 block 的沿条件，`p_compute` 经 455 个 batch 函数走完 10,913 个 pending 字节，`p_event` 采样全部事件源。 [`eval`](../../ptmp/firrtl-ingest/F39/capacity15/grhsim15/model/grhsim_SimTop_tu355.cpp#L2991) · [`p_commit` 的沿条件](../../ptmp/firrtl-ingest/F39/capacity15/grhsim15/model/grhsim_SimTop_tu354.cpp#L37127) · [harness 单周期](../../testcase/xiangshan/difftest/src/test/csrc/emu/emu.cpp#L418)
- **GSIM 做法。** 每周期一次 `step()`，顺序走一遍 `subStep*`。
- **证据（实测）。** `p_commit*` 的 2 到 3 遍/周期估计偏低；PERF=1 得到 200,657 轮 / 49,996 设计周期 = 4.013 轮/周期，100,103 eval 平均 2.0045 轮。扩展计数能按外部 `clock` 高低拆分 eval 和轮数，不能将所有内部派生 event 单独拆分。 [基础计数](../../ptmp/firrtl-ingest/F40/commit-perf/logs/xs_grhsim_f40-commit-perf.log#L22) · [clock 高低拆分](../../ptmp/firrtl-ingest/F40/commit-perf-detail/run.log#L25)
- **改动时的约束。** 时钟和复位仍由外部驱动，多事件域和派生时钟的定点语义不收窄。可做的是让无事可做的轮次和判定更便宜，例如本轮没有任何沿触发时跳过整段 block 条件判定。

### 4.3 Compute 分发：函数体不内联，逐位分支（上限 24%）

- **现状。** `compute_active_batch_N` 只做分发：读 pending 字节，逐位 `test/jne`，清位写回，`call sn_K`，返回后重新读字节再测下一位。87,300 个 `sn_*` 都是独立函数，代码中位数 242 字节，54% 不超过 256 字节，3,858 个不超过 64 字节。分发代码 3.5 MB，函数体 50 MB，两者相距几十 MB（`compute_active_batch_453` 在 `0x5a70e0`，它调用的 `sn_86976` 在 `0x3c9e380`）。每执行一个 SuperNode 都在两个代码区之间往返一次。函数体本身按调度序连续排布，这一点没有问题。 [分发源码](../../ptmp/firrtl-ingest/F39/capacity15/grhsim15/model/grhsim_SimTop_tu315.cpp#L351424) · [反汇编](../../ptmp/firrtl-ingest/F40/batch453.dis) · [发射位置](../../wolvrix/lib/emit/grhsim/cpu-st-cpp.cpp#L2191)
- **GSIM 做法。** 函数体直接内联在 `subStep` 的 `if(unlikely(oldFlag & bit)) { ... }` 里，标志字节读一次存入 `oldFlag` 并一次清零，判定与函数体在同一段连续代码中。 [`subStep` 开头](../../ptmp/firrtl-ingest/F39/capacity15/gsim15/gsim-compile/model/SimTop100.cpp#L2)
- **证据。** 分发占 24.4% 周期，只占 14.7% 指令，IPC 0.21。它拿走 45.2% 的 L1 指令缓存缺失（约 0.59G，超过 GSIM 全部的 0.33G）和 25.5% 的分支预测失败（约 2.1G，接近 GSIM 全部的 2.16G）。
- **待确认。** 每周期实际执行的 SuperNode 数（`computeBatchExecCount`）与 GSIM 的对应值。若 GRHSIM 的激活次数本身明显更多，问题就不只在分发形式。

### 4.4 变化检测走分支，GSIM 无分支（影响在函数体 35.6% 之内）

- **现状。** 262,396 个边界值用 `if (old != new) { old = new; pending[i] |= mask; }` 发布，每处是一个依赖数据的分支。其中约 14.8 万个是跨 SuperNode 的值，约 10 万个是写口使能（分支内再做读改写）。另有 156,562 处已经用了发布聚合（31,846 组），组内无分支累积、组末判一次，形式上接近 GSIM。 [逐值分支的例子](../../ptmp/firrtl-ingest/F39/capacity15/grhsim15/model/grhsim_SimTop_tu100.cpp#L30732) · [边界值普查](../../ptmp/firrtl-ingest/F40/boundary-store-census.tsv)
- **GSIM 做法。** 约 46.8 万处 `activeFlags[i] |= cond`，另有 33,599 处 `|= -(uint8_t)cond` 和 36,340 处一次或 8 个字节的 `*(uint64_t*)&activeFlags[i] |= -(uint64_t)cond`。只有 24,742 处 `if (a != b)`。
- **证据。** 函数体内的分支预测失败约 2.2G，与 GSIM 整个模型的 2.16G 相当，而 GSIM 的数字还包含它的调度判定。

### 4.5 mux 全部急切求值，没有条件区域（影响在函数体 35.6% 之内）

- **现状。** 生成代码有 752,912 处 `numeric_select`（`__builtin_unpredictable` 强制成条件传送），没有一处 `else`。两臂的逻辑锥总是都算。私有 mux 融合的统计全为零（`nonempty_regions: 0`、`folded_muxes: 0`），需要查清是这条路径在当前流程中没有触发，还是可读版把它关掉了。 [融合统计](../../ptmp/firrtl-ingest/F39/capacity15/grhsim15/model/private-mux-stats.json) · [`numeric_select` 发射](../../wolvrix/lib/emit/grhsim/cpu-st-cpp.cpp#L1549) · [`privateMuxRegion`](../../wolvrix/lib/emit/grhsim/cpu-st-cpp.cpp#L1682)
- **GSIM 做法。** 按 `when` 树发射条件区域，约 11.5 万处 `if (cond) { ... }`（含嵌套），整个模型只有 1,939 处 `?:`。未选中一侧的逻辑和数组 NEXT 写入直接跳过。 [带条件的数组写](../../ptmp/firrtl-ingest/F39/capacity15/gsim15/gsim-compile/model/SimTop127.cpp#L9075)
- **证据。** 函数体指令数（79.4G）约等于 GSIM 全模型（79.6G），而后者还含寄存器更新和激活。函数体多做的工作里，急切 mux 是最可能的一项，但本轮没有单独量出它的份额。

### 4.6 边界状态冗余，数据布局稀疏（影响在 L1d 缺失 2.3 倍之内）

- **现状。** `compute_boundary_value` 有 859,755 个字段，另有 147,102 个 `committed_state_value` 字段。普查结果： [普查脚本](../../ptmp/firrtl-ingest/F40/census-boundary-stores.py) · [普查结果](../../ptmp/firrtl-ingest/F40/boundary-store-census.tsv)
  - **301,949 个是常量，写了没人读。** 由 `grh.constant` 产生，在 SuperNode 里无条件写入结构体，运行期没有任何阶段读取（只有 `init` 的 `memset`）。例如 `val_timer_NEXT_v29`。另有 3,293 个常量带变化检测但同样无读者。占边界字段的 35%，与活跃字段交错排布。
  - **约 8.2 万个是寄存器读口的副本。** `grh.registerReadPort` 把 `committed_state_value` 的值再拷到 `compute_boundary_value`，消费者读副本。寄存器只在 Commit 中变化，Compute 期间直接读原值即可。
  - **约 13.1 万个只被 Commit 读取。** 它们是寄存器的下一值，与寄存器本体不在同一结构体里，Commit 每个写口要碰两处内存。GSIM 的 `reg` 与 `reg$NEXT` 是同一类里的成员。
- **证据。** L1d 缺失是 GSIM 的 2.34 倍，函数体占其中 47.3%，Commit 占 36.9%。峰值 RSS 109 MB 对 60 MB。

### 4.7 代码体积（上述各项的后果，单独收益有限）

- 代码段 110.4 MB 对 55.7 MB：`sn_*` 50.5 MB、`commit_block_*` 18.3 MB、`init`/`dump` 11.8 MB、分发 3.5 MB。L1i 缺失 4 倍、iTLB 缺失 2.3 倍。
- 热的 commit block 被 1,024 行上限切成大量 chunk 函数（`commit_block_0`、`_3`、`_453`、`_456`、`_567` 合计 6,288 个），经 `chunkFrame` 传参。
- 4.1、4.3、4.5 落地后体积会随之下降，不建议先单独处理。

## 5. 没有发现问题的地方

- **逐 op 一条语句、重复的 `assign` 临时量、冗余的 `static_cast` 和掩码。** `-O3` 下会被消掉，影响编译时间，不影响运行。
- **NEMU 和 harness。** 两端都不到 1.5%。
- **`p_event`、`p_input`、`p_output`。** 合计不到 1% 周期。
- **SuperNode 函数体的排布顺序。** 地址随调度序单调（87,298 / 87,299），相邻间隙中位数 7 字节。

## 6. 建议的下一步

1. **先补动态计数。** GRHSIM 侧已在 4.1 完成（每周期 4.01 轮、15,103 个 SuperNode、67,063 个 writer body、4,057 次标量变化），GSIM 侧每周期激活的 SuperNode 数仍待取。原计划：用 `WOLVRIX_GRHSIM_PERF=1` 重编一份，取每次 `eval` 的轮数、每周期执行的 SuperNode 数、测位写口数与实际改写数、使能字跳过数。GSIM 侧取每周期激活的 SuperNode 数。这一步把 4.1 到 4.3 的“待确认”全部变成实测，并判断激活次数本身是否对齐。
2. **再按上限从大到小做单项实验。** 顺序建议为 4.1（Commit 变化驱动）、4.3（分发内联）、4.2（空轮次变便宜）、4.4（无分支激活）、4.5（条件区域）、4.6（去掉常量和读口副本）。每项单独生成、单独计时，并复用本文的 `perf` 脚本复核阶段占比是否按预期移动。
3. **验收口径。** 仍用 CoreMark 50k、difftest 开启、CPU 2 串行三轮取中位数，提交指令数与终点 PC 保持 F39 记录的值。

若 Commit 和分发的独立开销都降到可忽略，按本轮数据 GRHSIM 约为 GSIM 的 1.2 倍；再往下要靠 4.4 到 4.6 缩小函数体自身的差距。这是由阶段占比推出的上限估计，不是预测。

## 7. 影子分区 Commit 调度

第 7.1 到 7.11 节记录评审确认的调度行为。第 7.9 节的实测指 4.1 的基线 PERF=1 计数。代码落地和整机复测见第 7.12 节。 [基线动态计数](../../ptmp/firrtl-ingest/F40/commit-dynamic-census.tsv#L1)

### 7.1 要同时满足的两个约束

- **Commit 不能并入 Compute。** 时钟由外部驱动，每周期两次 `eval`。如果寄存器更新是对时钟敏感的 Compute 节点，每个沿都会激活全部更新节点。
- **独立的 Commit 做脏检测，不能把检测开销摊到 Compute 的每个值上。** 现在约 13.1 万个只被 Commit 读取的下一值是无条件存储，逐值加比较会增加 Compute 的工作量。

方案的出发点：写口的输入只有在生产它的 Compute 分区执行时才可能变化，而实测每周期只有 15,103 个分区在执行（共 87,300 个）。把“分区执行过”当作脏信号，检测开销只落在已执行的分区上。时钟沿只决定是否消费脏位，不激活任何东西。

### 7.2 流程变化

现有流程在分图前剥离写口，并由独立的 `partition-commit` 生成 commit 块。 [当前流程](F38-grhsim-scheduling-plan.md#L118)

新流程为 `grh-to-grhsim → split-event-output → activity-partition → split-compute-commit`。Commit 分组并入 `split-compute-commit`，新流程移除独立的 `partition-commit` pass。

1. **`grh-to-grhsim`** 将 GRH 降低为 GRHSIM。
2. **`split-event-output`** 沿用现有的 Event 和 Output 拆分。
3. **`activity-partition` 带着写口分图。** 现有的 `partition-compute` 改名为 `activity-partition`，因为分图同时考虑 Compute 逻辑和状态写口。同一状态的全部写口归入同一个节点，该节点权重为 1。写口没有 Compute 消费者，是汇点，不引入环。
4. **`split-compute-commit` 剥离写口并生成 commit 块。** 从每个 Compute 分区剥离写口，形成影子分区。剥离时把写口用到的常量一并克隆过去，不再为它们保留边界字段。依赖状态读的逻辑留在 Compute。影子分区按（事件集合，优先级）聚成 commit 块，块按优先级排序。
   - **剥离不改变已有的 SuperNode 子图结构。** 分区的划分、分区间的依赖边和激活订阅都在 `activity-partition` 带着写口分图时确定，此后冻结。剥离只把写口的执行位置从分区本体移到影子分区，不重新推导任何边。写口操作数带来的 Q 到 P 的边因此原样保留，即使 P 剩下的逻辑不再读这个值。这条边在运行时置哪一位由第 7.4 节决定，不影响图结构和调度顺序。

### 7.3 定义

- **状态节点。** 一个状态（标量寄存器，或整个数组）的全部写口组成的节点。例如 `tage.tables_0.usefulCtrs.value` 的 4,096 个清零写口和 8 个动态下标写口是一个节点，权重 1。
- **影子分区。** 键为（Compute 分区 P，事件集合 E，优先级 k）。成员是 P 中事件集合为 E、写优先级为 k 的全部写口。一个 Compute 分区可以有多个影子分区。
- **脏位。** 每个影子分区一位。含义是“自上次执行以来，它的某个写口的结果可能不同”。脏位是超集：多标只多一次空执行，漏标是错误。
- **commit 块。** 同一（E，k）的全部影子分区，内联发射在一个块函数里，不为每个影子分区生成独立函数。

### 7.4 运行时行为

**Compute 阶段**

- 分区 P 执行结束时，用常量掩码把 P 的全部影子分区标脏。不比较，不额外读内存。
- 写口的使能、数据或索引来自其他分区 Q 时，Q 发布该值的变化检测直接置读它的写口所在影子分区的脏位，不经过 P。目标是静态已知的。同一个值如果还被 P 的逻辑读取，照常置 P 的 pending 位，P 执行后按上一条标脏。
- 输入端口和状态读同理：只被写口读取时，其变化直接置对应影子分区的脏位；被 P 的逻辑读取时激活 P。
- 只标读这个值的写口所在的影子分区，不标同节点的其他影子分区。其他写口不依赖这个值；它们只在状态真的被改写时才需要重新执行，由 Commit 阶段第 5 步覆盖。

**Commit 阶段**，对每个 commit 块按优先级顺序：

1. **事件守卫。** E 中没有事件在本轮触发，整块跳过，脏位原样保留。
2. **查脏。** 块内脏字全零则跳过。
3. **对每个脏的影子分区：先清自己的脏位，再执行写口体。**
4. **写口体保留现有语义。** 先判使能，再比较新旧值，不同才写入。共用同一个使能的写口放在同一个条件下，使能为假时一次判断跳过整组。
5. **写入确实改变了状态 S 时：** 置 S 的 Compute 读者的 pending 位，置 `needs_next_round`，并把 S 所在节点的其余影子分区标脏（不含当前影子分区自己）。

第 5 步标脏的生效时机由块顺序决定：同事件、优先级靠后的影子分区在本次 commit 的后续块里执行；优先级靠前的和其他事件的影子分区，留到各自下一次事件触发。

### 7.5 标脏来源汇总

| 来源 | 标脏对象 | 时机 | 开销 |
| --- | --- | --- | --- |
| 分区 P 执行 | P 的全部影子分区 | P 末尾 | 每次执行一到几次常量 OR |
| 其他分区、输入端口或状态读提供的写口操作数变化 | 读该值的写口所在影子分区；P 的逻辑也读时另置 P 的 pending | 发布时 | 并入现有变化检测，P 不为此多执行 |
| 写口改变了状态 S | S 所在节点的其余影子分区 | 写入时 | 仅多写口状态，仅值变化时 |
| 初始化、`readmem`、快照恢复 | 全部 | 一次性 | 无运行期开销 |

### 7.6 正确性依据

写口的结果由四项决定：使能、数据、索引（含掩码）、状态的当前值。四项都没变时重新执行是空操作，所以可以跳过。

- 前三项只在 Compute 中变化，由表中前两行覆盖。
- 状态的当前值只在 Commit 中变化，由第三行覆盖。这一行不能省：其他写口改写状态时，本写口的输入没有变化，Compute 一侧没有任何信号。
- 事件未触发时不清脏位，所以长时间不触发的门控或派生时钟域不会丢更新。
- 外部时钟和复位、多事件域、派生时钟的沿判定和定点轮次都不改变。

### 7.7 例子：带异步复位的寄存器

寄存器 `r` 有两个写口，在同一个状态节点里，分属两个影子分区：

- `A`：事件为 `clock` 上升沿，数据为 `D`，无使能。
- `R`：事件为 `reset` 上升沿，数据为常量 `0`，无使能。

`D` 全程不变，所属 Compute 分区在下列时刻之间没有执行。

| 步骤 | 事件 | 执行前脏位 (A, R) | 动作 | `r` | 执行后脏位 (A, R) |
| --- | --- | --- | --- | --- | --- |
| 0 | 初始化 | — | 全部置脏 | 未定 | 1, 1 |
| 1 | `reset` 沿 | 1, 1 | `R` 写 0，值改变，标脏 `A`（已脏） | 0 | 1, 0 |
| 2 | `clock` 沿 | 1, 0 | `A` 写 `D`，值改变，标脏 `R` | `D` | 0, 1 |
| 3 | `clock` 沿 | 0, 1 | `A` 干净，跳过；`R` 事件未触发，脏位保留 | `D` | 0, 1 |
| 4 | `reset` 沿 | 0, 1 | `R` 写 0，值改变，标脏 `A` | 0 | 1, 0 |
| 5 | `clock` 沿 | 1, 0 | `A` 写 `D`，值改变，标脏 `R` | `D` | 0, 1 |

去掉“写入时标脏其余影子分区”这条规则后，第 2 步 `R` 不会变脏，第 4 步的复位被跳过；即使第 4 步执行了，第 5 步 `A` 也是干净的，`r` 会停在 0。

### 7.8 第一版不纳入的部分

- **latch 写口（402 个）。** 电平敏感，继续每轮执行，不走脏位。
- **数组写口的新旧值比较。** 现在数组写口写了就算变，照搬会让数组每次写都标脏同节点的其他影子分区。这是安全的，先保持保守。
- **整表清零的整体化。** TAGE 这类 4,096 个常量下标写口先按共用使能分组；是否改成一个带条件的填充操作另行评估。
- **同事件多写口的合并。** GSIM 把多条赋值合进同一个 `$NEXT`。在更早的 pass 里合并可以让大部分状态退化为单写口，属于独立的一项。

### 7.9 预期和动手前要测的数

- **现状（实测）。** 每周期约 67,063 个写口体，其中 4,057 次改变标量状态；每周期 4.01 轮，每轮判 5,670 个块条件。
- **方案的写口体数** 等于“本周期执行过的分区名下的写口数”加上被第 7.5 节第三行连带标脏的部分。这个数没有测过，粗估每周期 3 万到 6 万。主要收益来自去掉逐位使能测试和空块判定，以及 Compute 中约 10 万处带分支的使能位读改写。
- **如果写口体数仍然偏高**，在影子分区内对下一值做无分支的 `old ^ new` 累积，把脏位细化到写口组。写口体数会接近实际变化数。
- **动手前先测：** 每周期已执行分区名下的写口总数，以及其中下一值真正变化的个数。可以沿用对生成模型打桩的方式，不改 `wolvrix/`。 [打桩脚本](../../ptmp/firrtl-ingest/F40/instrument-commit-model.py#L1)
- **收益上限** 仍是 Commit 的 37.1% 周期占比。

### 7.10 评审结论

1. **状态节点权重固定为 1，与 GSIM 对齐。** 即使节点含几千个写口也不单独设上限。
2. **写口操作数来自其他分区时，由发布方直接置影子脏位。** 不为此激活 P。已写入第 7.4 节和第 7.5 节。
3. **F39 的分图对照基线暂不重新采集。** 带着写口分图会改变入口节点数，这一点先记录，不作为本项工作的前置条件。
4. **验收用例按需增减。** 起点是 difftest 终点，加上多写口优先级、同步和异步复位、门控和派生时钟、同一 `eval` 多轮、数组动态下标和掩码写；实现中发现多余或缺失的再调整。

### 7.11 一并纳入本次重构的 4.3 到 4.6

第 4.3 到 4.6 节的四项与影子分区改造动的是同一批发射代码，按评审意见并入同一次重构。下面记录重构后的行为和与影子分区的衔接，问题和基线证据见原节。

| 来源 | 重构后的行为 | 与影子分区的衔接 | 复核指标 |
| --- | --- | --- | --- |
| [4.3](#43-compute-分发函数体不内联逐位分支上限-24) 分发 | SuperNode 函数体内联进 batch 函数，判定和函数体在同一段连续代码里，不再逐个 `call` | commit 块同样内联影子分区（第 7.3 节） | 分发的周期占比、L1i 缺失 |
| [4.4](#44-变化检测走分支gsim-无分支影响在函数体-356-之内) 变化检测 | 边界值无条件存储，`changed = old ^ new`，再以 `pending[i] \|= -(changed != 0) & mask` 置位；同一 SuperNode 内目标相同的累积后一次 OR | 发布方直接置影子脏位（第 7.4 节）用同一形式；`writer_enable_words` 及其约 10 万处带分支的读改写取消，写口体直接读使能值 | 函数体内的分支预测失败数 |
| [4.5](#45-mux-全部急切求值没有条件区域影响在函数体-356-之内) 条件区域 | 两臂逻辑锥为该 mux 私有时发射成 `if / else`，未选中的一臂不求值；阈值与 GSIM 的 `when` 阈值一致 | 影子分区内按共用使能分组（第 7.4 节第 4 步）是 Commit 侧的同一做法 | `numeric_select` 数量、函数体指令数 |
| [4.6](#46-边界状态冗余数据布局稀疏影响在-l1d-缺失-23-倍之内) 边界状态 | 常量不再占边界字段，在使用处内联；寄存器读口不再拷贝到边界结构，消费者直接读 `committed_state_value`；只被 Commit 读取的下一值按所属分区连续排布 | `split-compute-commit` 剥离写口时克隆常量（第 7.2 节）；下一值连续排布后，影子分区一次执行读的是相邻内存 | 边界字段数、L1d 缺失、峰值 RSS |

实现时要守住的几条：

- **4.3 的内联不能改变 pending 位的读取语义。** 一个 SuperNode 可以置同一字节里靠后的位，靠后的 SuperNode 必须在同一遍里看到。内联后仍在每个函数体执行完再判下一位，或者证明快照读取是安全的再改。
- **4.5 的条件区域只收纳臂内私有的值。** 被其他 SuperNode、影子分区或同一 SuperNode 内区域之外读取的值不能放进区域，否则未选中时会留下旧值。还要先查清 `privateMuxRegion` 现在为什么一个区域都没有产生。 [融合统计](../../ptmp/firrtl-ingest/F39/capacity15/grhsim15/model/private-mux-stats.json)
- **4.6 直接读状态的前提是状态只在 Commit 中变化。** 这在保留独立 Commit 的前提下成立。latch 写口每轮执行，同样只在 Commit 阶段写。状态变化时由 Commit 直接置全部读者分区的 pending 位，不再经过发布副本的那个 SuperNode。
- **各项保留独立的发射开关。** 一起实现，但要能逐项打开，用第 1 节的 `perf` 脚本分别复核上表的指标，否则无法判断每项的实际贡献，也难以定位回归。

范围之外的仍是第 7.8 节所列各项，以及 4.2（轮次）和 4.7（代码体积）。4.7 预期随 4.3、4.5、4.6 自然改善，不单独处理。

### 7.12 实现与 CoreMark 50k 复测

- **Pass 和发射。** 四步流水线由 `activity-partition` 分图并冻结分区依赖，`split-compute-commit` 生成按事件集合和优先级排序的 Commit 块。生成器默认打开五项发射开关。使用 `GRHSIM_CPP_DISABLE` 关闭指定项，可取 `shadow-commit`、`inline-supernodes`、`branchless-publications`、`private-mux-regions`、`compact-boundaries`。标量状态读取由 Compute 直接取已提交值，Commit 在处理事件块前只刷新上轮有写入变化的状态快照。快照变化直接标记读取它的影子分区，同轮各写口使用同一份快照。
- **条件区域。** 旧版的 `privateMuxRegion` 没有接入发射入口。现版按 SuperNode 检查可下沉的私有臂逻辑。对带 `firrtl.when` 的 mux，阈值按同一条件下的语义节点数计算，与 GSIM 的 `when` 分组采用同一比较方向和默认值 5。普通 mux 按臂内可下沉的操作数判断。
- **复测参数。** 使用 F39 同一第四次 DCE 检查点、容量 15、`when` 阈值 5、Clang `-O3 -march=native`、CPU 2、Seed 0 和 NEMU difftest。GRHSIM 的核对终点为 50,001 个模拟器周期、49,996 个设计周期、73,580 条提交指令、PC `0x80001312`。 [输入和参数](../../ptmp/firrtl-ingest/F40/section7/final/wolvrix-input.json) · [测量命令](../../ptmp/firrtl-ingest/F40/section7/measure.sh)
- **首版结果。** F39 容量 15 在本机复跑为 69.721 秒。首个可编译的全开版为 133.044 秒，终点与基线一致。该版采样中 Compute 批次和分发合计占 63.89%，Commit 符号合计占 35.04%。 [基线复跑](../../ptmp/firrtl-ingest/F40/section7/f39-control.log) · [首版运行](../../ptmp/firrtl-ingest/F40/section7/full-r2-50k.log) · [阶段采样](../../ptmp/firrtl-ingest/F40/section7/full-r2-perf.phase)
- **过渡版复跑。** 随后生成的全开版本耗时 139.098 秒，NEMU difftest 通过，同样提交 73,580 条指令并在 PC `0x80001312` 达到 50k 周期上限。F39 再次复跑为 68.154 秒。过渡版有 97,964 个 Compute SuperNode、3,592 个 Commit 块、122,459 个影子分区，供后续同输入对照。 [过渡版运行](../../ptmp/firrtl-ingest/F40/section7/final-50k.log) · [F39 再次复跑](../../ptmp/firrtl-ingest/F40/section7/rerun/f39-quiet-repeat.log) · [分图](../../ptmp/firrtl-ingest/F40/section7/final/model/activation-stats.json) · [Commit 统计](../../ptmp/firrtl-ingest/F40/section7/final/model/commit-stats.json)

- **当前实现的全开复测。** 同一 F39 检查点在容量 15、`when` 阈值 5 下重新分图，生成的 330 个 C++ 翻译单元编译、链接用时 287.57 秒。CoreMark 50k 主机耗时 **128.856 秒**，是 F39 同机复跑 68.154 秒的 **1.89 倍**。NEMU difftest 通过，50,001 个模拟器周期、49,996 个设计周期、73,580 条提交指令和终点 PC `0x80001312` 均匹配。静态分图与过渡版一致，直接采样使状态到 Compute 的激活边从 460,450 减到 446,402，私有 mux 产生 52,821 个条件区域。 [当前输入](../../ptmp/firrtl-ingest/F40/section7/candidate/all-on/wolvrix-input.json) · [编译日志](../../ptmp/firrtl-ingest/F40/section7/candidate/compile-all-on.log) · [核心复测](../../ptmp/firrtl-ingest/F40/section7/candidate/all-on-quiet.log) · [运行命令](../../ptmp/firrtl-ingest/F40/section7/candidate/run-all-on.sh) · [分图和激活数据](../../ptmp/firrtl-ingest/F40/section7/candidate/all-on/model/activation-stats.json) · [条件区域数据](../../ptmp/firrtl-ingest/F40/section7/candidate/all-on/model/private-mux-stats.json)

- **定向验收。** 17 个生成模型执行用例覆盖多写口、同步与异步复位、派生边沿、同轮读旧值、静默轮次、动态数组下标和掩码、私有 mux 阈值以及开关回退路径。另通过原生 CPU 生成模型全套执行、变换与原生 JSON 测试、历史 checkpoint 续跑和 FIRRTL state、memory、effects 的生成模型执行。这里的 checkpoint 是 GRH JSON。XiangShan GRHSIM harness 的运行时快照接口沿用现有的 unsupported 行为，模型初始化及 readmem 会置满影子脏位。 [定向验收](../../ptmp/firrtl-ingest/F40/section7/verification/native-targeted.log) · [原生模型全套](../../ptmp/firrtl-ingest/F40/section7/verification/native-runtime-all.log) · [快照续跑](../../ptmp/firrtl-ingest/F40/section7/verification/flow-replay.log) · [FIRRTL 生成模型](../../ptmp/firrtl-ingest/F40/section7/verification/firrtl-emitted.log)

- **全开硬件计数。** 单独的 `perf stat` 运行耗时 125.790 秒，采得 637.617G cycles 和 194.675G instructions。独立 `cycles:u` 采样按周期权重归属，Compute 批次占 58.55%，分发占 9.18%，Commit 块占 27.64%，Commit 分发及轮前状态采样占 3.41%。该采样运行与编译重叠，阶段比例用于定位热点。 [硬件计数](../../ptmp/firrtl-ingest/F40/section7/candidate/all-on.stat) · [阶段分布](../../ptmp/firrtl-ingest/F40/section7/candidate/all-on.phases.tsv) · [采样运行](../../ptmp/firrtl-ingest/F40/section7/candidate/all-on-record.log)

- **全开动态计数。** 独立的 `WOLVRIX_GRHSIM_PERF=1` 构建通过相同的 50k NEMU difftest。与第 4.1 节的 F39 计数相比，Commit 块执行从 234,223,871 次降为 80,364,778 次，writer body 从 3,352,877,041 次降为 737,213,458 次。每设计周期约执行 14,745 个 writer body，下降 78.0%。标量实际改变仍为 202,858,751 次，总轮数仍为 200,657。Compute SuperNode 执行从 755,087,322 次增至 825,188,681 次，增幅 9.3%。 [计数日志](../../ptmp/firrtl-ingest/F40/section7/candidate/all-on-counts.log) · [构建和运行命令](../../ptmp/firrtl-ingest/F40/section7/candidate/run-counts.sh)

#### 逐项关闭开关

全开对照和五个单开关版本从同一个完成 Commit 分区的 JSON 重载发射。所有版本的 Compute 分区顺序与操作成员哈希一致，五个开关各自单独关闭，每条运行通过相同的 50k difftest 终点校验。先保留与编译重叠的首轮数据，再在编译结束后串行复测。 [开关命令](../../ptmp/firrtl-ingest/F40/section7/candidate/run-ablation.sh) · [成员哈希](../../ptmp/firrtl-ingest/F40/section7/candidate/compute-membership.sha256) · [首轮数据](../../ptmp/firrtl-ingest/F40/section7/candidate/first-pass.tsv)

| 配置 | 主机秒 | cycles (G) | instructions (G) | 分支预测失败 (G) | L1D 缺失 (G) | L1I 缺失 (G) | RSS 峰值 (MiB) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 重载全开 | 124.019 | 630.771 | 194.591 | 10.832 | 7.099 | 3.176 | 102.96 |
| 关闭影子调度 | 121.294 | 617.184 | 148.299 | 10.890 | 7.177 | 2.898 | 93.98 |
| 关闭 SuperNode 内联 | 81.010 | 412.816 | 171.380 | 8.773 | 4.582 | 2.141 | 112.05 |
| 关闭无分支发布 | 155.101 | 791.164 | 184.120 | 13.265 | 8.018 | 3.909 | 107.36 |
| 关闭私有 mux 区域 | 122.453 | 622.922 | 197.758 | 10.605 | 7.096 | 2.996 | 103.10 |
| 关闭紧凑边界布局 | 137.111 | 697.791 | 214.158 | 11.216 | 8.843 | 3.455 | 105.11 |

[复核后的数据表](../../ptmp/firrtl-ingest/F40/section7/candidate/single-switch-50k.tsv)

- 关闭 SuperNode 内联的耗时下降 34.7%，L1I 缺失下降 32.6%。独立周期采样也跑到相同终点，耗时 80.893 秒。分开的 SuperNode 函数体占 18.15%，Compute 批次和分发占 38.56%。全开版将函数体放入批次，采样中批次同时包含分发和计算。 [无内联采样](../../ptmp/firrtl-ingest/F40/section7/candidate/no-inline-supernodes.phases.tsv) · [无内联运行](../../ptmp/firrtl-ingest/F40/section7/candidate/no-inline-supernodes-repeat-stat.log)
- 关闭无分支发布的耗时增加 25.1%，分支预测失败增加 22.5%。关闭紧凑布局的耗时增加 10.6%，边界字段由 482,558 增至 552,164，L1D 缺失增加 24.6%，峰值 RSS 增加 2.15 MiB。 [无分支发布对照](../../ptmp/firrtl-ingest/F40/section7/candidate/no-branchless-publications-repeat-stat.log) · [紧凑布局对照](../../ptmp/firrtl-ingest/F40/section7/candidate/no-compact-boundaries-repeat-stat.log)
- 私有 mux 区域将生成源码中的 `numeric_select` 从 752,912 处减到 701,579 处，整机退休指令减少 1.6%。关闭该项或影子调度的耗时差在 2.2% 以内，单次对照难以判出稳定的耗时收益。 [私有 mux 对照](../../ptmp/firrtl-ingest/F40/section7/candidate/no-private-mux-regions-repeat-stat.log) · [影子调度对照](../../ptmp/firrtl-ingest/F40/section7/candidate/no-shadow-commit-repeat-stat.log)

### 7.13 Compute 分发回归修复

发射器内联省掉了 SuperNode 函数调用，同时受函数行数预算影响，Compute 批次入口从 511 个增到 13,928 个。原来的 `p_compute` 每轮调用所有批次，到批次内部才检查 pending。每次空批次的调用、返回和取指都成了固定成本。 [全开模型](../../ptmp/firrtl-ingest/F40/section7/candidate/replay-all-on/model/manifest.json) · [关闭内联的模型](../../ptmp/firrtl-ingest/F40/section7/candidate/no-inline-supernodes/model/manifest.json)

1. **内联开启时在调用前检查批次自己的 pending 位。** 行数预算可以在字节中间切批，首尾字节按批次掩码检查。每个批次轮到时才读取 pending，批次内仍逐节点读取，前驱可以在同一轮唤醒后继。
2. **内联关闭时在批次内每次预检 64 位。** 用 `memcpy` 读取连续八个 pending 字节，为零就略过这组。有待执行节点时继续逐字节、逐节点读取实时位。尾部不足八字节时直接逐字节检查。
3. **试验去掉已通过入口预检的单字节或单节点批次内部的重复守卫。** 辅助函数从 6,622 个减到 5,276 个，串行耗时只缩短 0.172 秒（0.27%）。最终保留前两项和批次内统一的守卫生成路径。

| 配置 | 主机秒 | cycles (G) | instructions (G) | 分支预测失败 (G) | L1D 缺失 (G) | L1I 缺失 (G) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| F39 本轮对照 | 68.873 | 351.973 | 128.265 | 8.322 | 4.706 | 1.361 |
| F40 全开基线 | 124.019 | 630.771 | 194.591 | 10.832 | 7.099 | 3.176 |
| F40 关闭内联基线 | 81.010 | 412.816 | 171.380 | 8.773 | 4.582 | 2.141 |
| 第一轮，内联开启 | 64.203 | 328.265 | 173.443 | 8.694 | 4.407 | 1.446 |
| 第二轮，内联关闭 | 62.439 | 317.898 | 165.752 | 6.751 | 4.348 | 1.581 |
| 第三轮，内联开启 | 64.031 | 327.186 | 173.205 | 8.697 | 4.404 | 1.408 |

本轮按 F39、第一轮、第三轮、第二轮的次序在 CPU 2 上串行测量，使用第 7.12 节的 `perf stat` 事件及同一 CoreMark 50k 输入。生成模型测试的编译从其他核并行执行；第二轮与较重编译重叠时曾测得 97.305 秒，串行表以本轮复测为准。所有运行均通过 NEMU difftest，提交 73,580 条指令，终点为 49,996 个设计周期、50,001 个模拟器周期、PC `0x80001312`，退出码 0。 [F39 日志](../../ptmp/firrtl-ingest/F40/section7/rerun/f39-dispatch-serial.log) · [全开基线](../../ptmp/firrtl-ingest/F40/section7/candidate/replay-all-on-stat.log) · [关闭内联基线](../../ptmp/firrtl-ingest/F40/section7/candidate/no-inline-supernodes-repeat-stat.log) · [第一轮](../../ptmp/firrtl-ingest/F40/dispatch-v1/dispatch-v1-serial.stat) · [第二轮](../../ptmp/firrtl-ingest/F40/dispatch-v2/dispatch-v2-serial.stat) · [第三轮](../../ptmp/firrtl-ingest/F40/dispatch-v3/dispatch-v3-serial.stat)

最终代码从同一检查点重新发射。开启内联时，330 个 C++ 翻译单元及头文件、模型 Makefile、清单和统计文件与第一轮逐文件 SHA-256 一致。关闭内联时，326 个翻译单元及相应文件与第二轮一致。最终代码通过生成测试和 8 个定向执行用例，覆盖同字节内跨批次唤醒、跨 64 位组传播、尾字节和静默轮次。第三轮还通过了完整的生成模型执行套件。 [开内联哈希](../../ptmp/firrtl-ingest/F40/dispatch-final/on/final.sha256) · [关内联哈希](../../ptmp/firrtl-ingest/F40/dispatch-final/off/final.sha256) · [最终定向测试](../../ptmp/firrtl-ingest/F40/dispatch-final/runtime-targeted.log) · [第三轮全套测试](../../ptmp/firrtl-ingest/F40/dispatch-v3/runtime-suite.log)

本轮生成与编译结束后，按关闭内联、开启内联的逆序再次串行运行已核对的二进制，分别为 **62.384 秒**和 **63.854 秒**，NEMU difftest 终点一致。相对于各自的 F40 基线，耗时分别下降 23.0% 和 48.5%。默认的开启内联配置比本轮 F39 对照快 7.3%。 [关闭内联复跑](../../ptmp/firrtl-ingest/F40/dispatch-v2/dispatch-v2-final-repeat-stat.log) · [开启内联复跑](../../ptmp/firrtl-ingest/F40/dispatch-v1/dispatch-v1-final-repeat-stat.log)

### 7.14 按 GSIM 方式消费 pending 字节

Compute 访问一个非零 pending 字节时，把八位读进局部变量，再清零全局字节。字节内的前向唤醒直接 OR 到局部标志，跨字节唤醒仍写全局位图。GRHSIM 保留 `Event → Compute → Commit` 定点循环。含外部调用或字符串操作的字节继续逐位消费实时位图，回调抛出异常时尚未执行的节点仍保留 pending。开启内联时按整字节分批，每次调用前保留批次预检。关闭内联时保留 64 位预检，只给实际发出同字节唤醒的独立节点传局部字节指针。 [GSIM 发射逻辑](../../reference/gsim/src/cppEmitter.cpp#L997) · [GRHSIM 发射逻辑](../../wolvrix/lib/emit/grhsim/cpu-st-cpp.cpp#L2528)

原生发射测试和 12 个定向执行用例通过，覆盖两种内联配置的同字节连续唤醒、跨 64 位组和尾字节传播、DPI 异常后的恢复，以及静默轮次和 Commit 触发的追加轮次。香山两种配置的激活、Commit 和私有 mux 统计与修改前逐文件一致，抽取的 `eval`、Input、Event、Commit 和 Output 函数源码哈希也一致。生成模型中，12,246 个 pending 字节有 11,641 个采用局部标志，605 个继续逐位消费实时位图。开启内联的批次入口从 13,928 个减为 11,423 个，关闭内联均为 511 个。 [发射测试](../../ptmp/firrtl-ingest/F40/gsim-byte-dispatch/runtime-dpi-retry.log) · [定向执行](../../ptmp/firrtl-ingest/F40/gsim-byte-dispatch/runtime-verified.log) · [阶段源码哈希](../../ptmp/firrtl-ingest/F40/gsim-byte-dispatch/phase-source.sha256)

从第 7.13 节的同一分区检查点发射，四个 GRHSIM 模型均启用影子 Commit，用 Clang `-O3 -march=native` 编译。编译结束后在 CPU 2 上串行跑 CoreMark 50k，再按相反顺序复跑。表中的周期与指令为两次 `perf stat` 的均值，GSIM 为单次对照。 [首轮命令](../../ptmp/firrtl-ingest/F40/gsim-byte-dispatch/compare.sh) · [逆序命令](../../ptmp/firrtl-ingest/F40/gsim-byte-dispatch/reverse.sh)

| 配置 | 首轮主机秒 | 逆序主机秒 | 平均主机秒 | CPU 周期 (G) | 退休指令 (G) |
| --- | ---: | ---: | ---: | ---: | ---: |
| 开内联，实时位图 | 65.093 | 64.790 | 64.942 | 333.770 | 173.445 |
| 开内联，局部字节 | 62.841 | 62.815 | 62.828 | 322.497 | 166.223 |
| 关内联，实时位图 | 62.547 | 62.510 | 62.529 | 318.862 | 165.614 |
| 关内联，局部字节 | 59.446 | 59.311 | 59.379 | 301.668 | 165.623 |
| GSIM 容量 15 | 20.982 | — | 20.982 | 105.875 | 79.583 |

开启内联的平均耗时下降 3.3%，其中同时包含局部标志和整字节分批的影响。关闭内联时平均耗时下降 5.0%，CPU 周期下降 5.4%，退休指令基本持平。GRHSIM 八趟运行均通过 NEMU difftest，提交 73,580 条指令，终点为 49,996 个设计周期、50,001 个模拟器周期和 PC `0x80001312`。GSIM 也通过 NEMU difftest，50,001 个模拟器周期时提交 73,584 条指令，PC `0x8000131e`。 [开内联旧版](../../ptmp/firrtl-ingest/F40/dispatch-v1/gsim-byte-control-on-repeat-stat.log) · [开内联新版](../../ptmp/firrtl-ingest/F40/gsim-byte-dispatch/on/gsim-byte-on-repeat-stat.log) · [关内联旧版](../../ptmp/firrtl-ingest/F40/dispatch-v2/gsim-byte-control-off-repeat-stat.log) · [关内联新版](../../ptmp/firrtl-ingest/F40/gsim-byte-dispatch/off/gsim-byte-off-repeat-stat.log) · [GSIM 日志](../../ptmp/firrtl-ingest/F40/gsim-byte-dispatch/gsim-reference.log)

### 7.15 静态数组写入的读口唤醒

**结论：数组读口误唤醒不是本次 CoreMark 50k 中 Commit 高成本的主要根因。** 过滤后，实际执行的 Compute 超节点少了 4.52%，但写口体只少了 0.47%，整机平均耗时从 61.637 秒到 61.720 秒。此前根据少数数组的单次写入扇出把读口过滤列为首要方向，缺少运行频率和同轮重复激活的数据支撑。此实验的结果用于排除该优先方向。

对索引全部可静态确定的数组写口，发射时逐维比较写入索引和读口的已知索引。任一共同维不相交即可排除该读口。一个 SuperNode 上任一读口可能重叠就保留该节点。整数组写、动态写以及含外部调用的 Compute owner 保守保留原唤醒范围。写口执行、sibling 影子标脏、轮前采样和请求追加轮次的规则沿用原实现。 [发射逻辑](../../wolvrix/lib/emit/grhsim/cpu-st-cpp.cpp#L1509) · [生成和执行测试](../../ptmp/firrtl-ingest/F40/indexed-reader-wake/per-axis-tests.log)

三个单点写样例的静态 pending 目标分别为 ROB `uopNum[0]` 473 → 122、LSQ `blocking[0]` 24 → 3、ABTB `takenCounter[2][5][4]` 477 → 2。ROB 保留了含外部调用的 owner。即时置位有重叠，超节点是否实际少执行由运行计数反映。 [ROB 生成代码](../../ptmp/firrtl-ingest/F40/indexed-reader-wake/axis-filter/model/grhsim_SimTop_tu279.cpp#L9566) · [LSQ 生成代码](../../ptmp/firrtl-ingest/F40/indexed-reader-wake/axis-filter/model/grhsim_SimTop_tu292.cpp#L51435) · [ABTB 生成代码](../../ptmp/firrtl-ingest/F40/indexed-reader-wake/axis-filter/model/grhsim_SimTop_tu305.cpp#L51630)

同一检查点的 CoreMark 50k 对照均关闭发射器内联并开启影子 Commit，计数版单独构建。按基线、过滤、过滤、基线顺序在 CPU 2 上测量，基线为 60.635 和 62.638 秒，过滤版为 61.724 和 61.716 秒。平均退休指令从 165.463G 降到 162.727G，平均 CPU 周期从 313.547G 增到 314.468G。这组对照未观察到稳定的耗时收益。 [测量命令](../../ptmp/firrtl-ingest/F40/indexed-reader-wake/compare.sh) · [基线硬件计数](../../ptmp/firrtl-ingest/F40/gsim-byte-dispatch/off/indexed-reader-baseline-1.stat) · [过滤版硬件计数](../../ptmp/firrtl-ingest/F40/indexed-reader-wake/axis-filter/indexed-reader-filtered-1.stat)

| 计数 | 基线 | 过滤后 | 降幅 |
| --- | ---: | ---: | ---: |
| Compute 超节点执行 | 825,188,681 | 787,924,094 | 4.52% |
| Commit 块执行 | 80,364,778 | 72,986,166 | 9.18% |
| 写口体执行 | 737,213,458 | 733,784,638 | 0.47% |
| 实际标量变化 | 202,858,751 | 202,858,751 | 0% |
| 定点轮次 | 200,657 | 200,657 | 0% |

六趟均通过 NEMU difftest，提交 73,580 条指令，在 49,996 个设计周期、50,001 个模拟器周期和 PC `0x80001312` 到达同一终点。 [基线计数](../../ptmp/firrtl-ingest/F40/indexed-reader-wake/baseline-counts/run.log) · [过滤版计数](../../ptmp/firrtl-ingest/F40/indexed-reader-wake/filtered-counts/run.log)

### 7.16 下一项验证：Commit 块内逐位检查影子脏位

读口过滤后的独立周期采样仍有 **42.44%** 落在 Commit 块，0 号块单独占 **13.65%**。相比之下，顶层 Commit 分发占 5.26%，独立的 sibling 标脏辅助函数占 3.64%。过滤前的采样按反汇编对照，五个最热 Commit 块中，落在影子位图寄存器 `test`、`bt` 等指令上的样本合计约占整机周期的 **16.06%**，其中 0 号块贡献 **6.49%**。采样归属会受 skid 影响，不能用这些比例直接预测加速。 [过滤后阶段采样](../../ptmp/firrtl-ingest/F40/indexed-reader-wake/next-commit-hotspot/filtered.phases.tsv) · [过滤后块采样](../../ptmp/firrtl-ingest/F40/indexed-reader-wake/next-commit-hotspot/filtered.commit-symbols.tsv) · [过滤前指令采样](../../ptmp/firrtl-ingest/F40/gsim-byte-dispatch/gap-analysis/grhsim.commit-instruction-categories.tsv)

当前一个 64 位脏字只要非零，就进入该字的展开代码，按顺序测试最多 64 个影子位。即使只有一位为 1，其余位也逐一检查。先计数 0 号块每次进入非零字时的 `popcount` 分布，区分只置少数位和密集置位的字。若多数访问稀疏，就在同一检查点只替换 0 号块的字内分发，按位序用 `std::countr_zero` 枚举置位。将置位枚举的派发成本纳入 A/B，核对影子执行数、写口执行数、总轮次和 NEMU difftest。 [当前逐位检查](../../wolvrix/lib/emit/grhsim/cpu-st-cpp.cpp#L2756) · [生成代码样例](../../ptmp/firrtl-ingest/F40/indexed-reader-wake/axis-filter/model/grhsim_SimTop_tu265.cpp#L38)

若使用字快照，发射时先确认块内写口不会给同一块的其他影子重新置位。目前验证要求同一状态的写口属于同一个 Activity owner，块内按 owner 只有一个影子，写后标脏又排除当前影子。跨块标脏仍需写入实时位图，使后续优先级块看到它，已扫过的块在以后消费。该实验尚未实现和复测。 [Activity owner 校验](../../wolvrix/lib/transform/grhsim/validation.cpp#L260) · [影子分组](../../wolvrix/lib/transform/grhsim/split-compute-commit.cpp#L147) · [sibling 标脏](../../wolvrix/lib/emit/grhsim/cpu-st-cpp.cpp#L1471)

读口过滤版的两个 CoreMark 50k 计数运行平均退休 22.81G 条分支，预测失败 6.66G 次。GSIM 对照分别为 4.47G 和 2.16G，相差约 5.10 倍和 3.08 倍。独立分支采样复跑通过 NEMU difftest，按符号归属，Commit 块占 36.24% 的退休分支和 62.46% 的预测失败，0 号块单独占 20.22% 的预测失败。顶层 Commit 分发占 7.88% 的预测失败。sibling 标脏辅助函数占 34.75% 的退休分支和 0.87% 的预测失败。 [GRHSIM 硬件计数](../../ptmp/firrtl-ingest/F40/indexed-reader-wake/axis-filter/indexed-reader-filtered-2.stat) · [GSIM 硬件计数](../../ptmp/firrtl-ingest/F40/gsim-byte-dispatch/gsim-reference.stat) · [分支采样日志](../../ptmp/firrtl-ingest/F40/indexed-reader-wake/next-commit-hotspot/filtered-branches.log) · [分支阶段归属](../../ptmp/firrtl-ingest/F40/indexed-reader-wake/next-commit-hotspot/filtered-branches.phases.tsv) · [各块分支归属](../../ptmp/firrtl-ingest/F40/indexed-reader-wake/next-commit-hotspot/filtered-branches.blocks.tsv)

0 号块的 `chunk2496` 反汇编保留了影子位检查的 `test/je`、写口 enable 的 `cmp/jne` 和新旧状态比较的 `cmp/je`。单个置位的影子进入两个共享使能的写口，两个写口各自检查新旧状态。 [写口生成源码](../../ptmp/firrtl-ingest/F40/indexed-reader-wake/axis-filter/model/grhsim_SimTop_tu273.cpp#L2273)

另一次 CoreMark 50k 运行用 AMD IBS Op 记录执行地址、退休分支和预测失败标志。全机 338,650 个操作样本中，13,375 个带有效的分支预测失败标志，其中 8,707 个位于 Commit 块。对照反汇编追踪条件操作数的来源，按置位检查后的清位写回确认编译器移走位图装载的分支，并用采样的已取分支目标校对指令归属。运行通过 NEMU difftest，到达 50,001 个模拟器周期。 [采样运行](../../ptmp/firrtl-ingest/F40/indexed-reader-wake/next-commit-hotspot/filtered-ibs.log) · [条件分类](../../ptmp/firrtl-ingest/F40/indexed-reader-wake/next-commit-hotspot/filtered-ibs.commit-branches.tsv) · [分支指令明细](../../ptmp/firrtl-ingest/F40/indexed-reader-wake/next-commit-hotspot/filtered-ibs.commit-branch-sites.tsv)

| 跳转条件 | 全部 Commit 块 | 占块内样本 | 0 号块 | 占 0 号块样本 |
| --- | ---: | ---: | ---: | ---: |
| 影子脏位图检查 | 4,802 | 55.15% | 1,568 | 53.28% |
| Compute 操作数检查 | 1,997 | 22.94% | 431 | 14.64% |
| 提交状态值比较 | 1,391 | 15.98% | 905 | 30.75% |
| 其他条件 | 517 | 5.94% | 39 | 1.33% |

影子脏位图检查占全机误判样本的 35.90%。Compute 操作数检查包含使能及部分索引或掩码判断。IBS 的分支样本按操作采集，按置位派发的整机收益仍由 A/B 耗时和周期验证。

### 7.17 减少影子 Commit 分支的方案

先在 0 号块试验按置位派发，再独立试验 ROB `uopNum` 和 LSQ `blocking` 的写后标脏。按 7.16 的采样比例折算，块体约执行 8.27G 条分支，写后标脏约 7.93G 条。两个标脏函数合计占整机分支样本权重的约 32.2%，而所有标脏函数合计占周期样本的 3.64%。两项改动分别看块体预测失败和标脏循环分支数，最终用整机周期和耗时决定是否扩大。 [分支采样](../../ptmp/firrtl-ingest/F40/indexed-reader-wake/next-commit-hotspot/filtered-branches.phases.tsv#L8) · [分支符号采样](../../ptmp/firrtl-ingest/F40/indexed-reader-wake/next-commit-hotspot/filtered-branches.data) · [周期采样](../../ptmp/firrtl-ingest/F40/indexed-reader-wake/next-commit-hotspot/filtered.phases.tsv)

**块内按置位派发。** 在单独的计数版里记录 0 号块各脏字被访问时的位数分布，包括零字、非零字的 `popcount` 和该字实际拥有的影子数。按访问次数加权选出经常只置少量位的字。对选中字用 `std::countr_zero` 找出最低置位，用字内 `switch` 派发原写口体。每次派发前清掉实时位图中的当前位，快照里用 `pending &= pending - 1` 移去这一位。这样一次非零字访问从最多 64 次独立位测试变为每个置位一次循环和派发。经常密集置位的字沿用展开路径。发射时保留 `case` 标签和循环控制在派发函数内，超出函数行数预算的写口体按现有规则拆函数。反汇编确认局部 `switch` 的降级形式，把间接跳转、比较链和拆块调用的实际成本都计入 A/B。 [块内发射位置](../../wolvrix/lib/emit/grhsim/cpu-st-cpp.cpp#L2756) · [0 号块生成源码](../../ptmp/firrtl-ingest/F40/indexed-reader-wake/axis-filter/model/grhsim_SimTop_tu265.cpp#L38)

快照路径的发射条件是该字中任一写口的发布路径都不会给该字置位，按实际目标集合验证，无法证明的字沿用实时按位消费。块内每个 Activity owner 只有一个影子，同一状态的所有写口又归属于同一个 owner，因此现有 sibling 标脏在排除当前影子后指向其他块。进入每个字时才取快照，跨块发布继续立即更新实时位图。靠后的触发块在本次 Commit 看见标脏，已经扫过或事件未触发的块保留脏位，等下一次满足事件守卫再消费。块顺序、块内位序、轮前采样和 `needs_next_round` 规则全部沿用现有语义。 [同状态 owner 校验](../../wolvrix/lib/transform/grhsim/validation.cpp#L260) · [影子分组](../../wolvrix/lib/transform/grhsim/split-compute-commit.cpp#L147) · [写后发布](../../wolvrix/lib/emit/grhsim/cpu-st-cpp.cpp#L2271)

**把 sibling 的排除判断移出循环。** 大扇出状态继续共用一份按位图字索引排序的 `{word, mask}` 表。调用点的当前影子编号在发射时已知，发射器查出它在表中的项索引和要排除的位，作为参数传给状态专用 helper。同表最多有一项需要剔除当前位。对该项之前和之后的表段直接循环 `dirty[word] |= mask`，单独执行该项的 `dirty[word] |= mask & ~consumed_mask`。当前影子不在表中（例如无影子调用点）时，走整表 OR 路径。这样逐项比较跳转变为调用级判断和循环控制，原本已置的任何脏位都由 OR 保留。ROB 的 706 项和 LSQ 的 447 项先用同一实现验证，反汇编确认热循环只剩循环控制分支。若循环回跳仍多，再比较小倍数展开的周期和代码大小。 [调用点和静态表发射](../../wolvrix/lib/emit/grhsim/cpu-st-cpp.cpp#L1471) · [现有运行时循环](../../wolvrix/lib/emit/grhsim/cpu-st-cpp.cpp#L3724) · [ROB 表](../../ptmp/firrtl-ingest/F40/indexed-reader-wake/axis-filter/model/grhsim_SimTop_tu264.cpp#L82130) · [LSQ 表](../../ptmp/firrtl-ingest/F40/indexed-reader-wake/axis-filter/model/grhsim_SimTop_tu264.cpp#L82298)

若标脏函数调用次数仍高，再计数同一影子内对同一状态的多次有效写入。只有当该影子内存在多个会发出相同标脏的写口，且能证明期间没有对这些脏位的消费，才把该状态的 sibling 发布合并为影子退出前的一次 OR。同一位图和排除位由原调用点决定，发布仍发生在下一影子派发之前。每个写口各自执行原有状态写入、读口唤醒和追加轮次逻辑。数组写入沿用当前通知条件，有效同值写入也会通知。 [写口通知路径](../../wolvrix/lib/emit/grhsim/cpu-st-cpp.cpp#L2261) · [同值写入和追加轮次用例](../../wolvrix/tests/emit/test_grhsim_cpu_st_cpp.cpp#L1869)

**再处理写口体。** 测量配置的使能位图探测为 0，块内已经按同一 enable 合并判断。完成前两项后，按位图派发、enable、索引边界、新旧值比较对照反汇编和分支采样。可静态证明在范围内的索引由发射器省掉边界检查，动态且可能越界的索引保留访问守卫。仅当新旧值判断仍是热点时，针对低扇出的两态标量比较无条件存储和掩码置位方案：写入选出的新值，按 `changed` 生成掩码，驱动 Compute pending、状态采样脏位、sibling 脏位和 `needs_next_round`。按原条件计数。大数组、宽值和高扇出路径先保留条件跳过，避免把未变化时的分支成本换成大批读改写。 [使能生成统计](../../ptmp/firrtl-ingest/F40/indexed-reader-wake/axis-filter/model/commit-stats.json#L4) · [写口体发射](../../wolvrix/lib/emit/grhsim/cpu-st-cpp.cpp#L2233)

**验证与保留条件。** 先分别跑只改派发和只改标脏的版本，再测合并版。用 `make test_grhsim_cpu_st_cpp` 核对小模型，覆盖稀疏字、尾字、优先级靠前和靠后的 sibling、未触发事件上的脏位保留、轮前状态采样、异步复位和有效同值数组写入。香山使用 7.15 的检查点、读口过滤设置、影子 Commit 和关闭发射器内联的配置，固定 CPU 2，在编译结束后交错串行运行基线和候选。计数版比较定点轮次、影子执行数、写口体执行数和实际标量变化数，CoreMark 50k 要求 NEMU difftest 和终点一致。普通构建对照 `branches`、`branch-misses`、`instructions`、`cycles`、主机耗时和生成代码体积。派发版看 Commit 块的预测失败和周期，标脏版看 helper 的退休分支和周期。整机周期或耗时稳定下降后再扩大覆盖范围。 [现有定向用例](../../wolvrix/tests/emit/test_grhsim_cpu_st_cpp.cpp#L1838) · [基线运行配置](../../ptmp/firrtl-ingest/F40/indexed-reader-wake/compare.sh)

### 7.18 块内派发和写后标脏的实现与复测

0 号块有 580 个影子脏字。对读口过滤基线逐字记录 CoreMark 50k 的访问和 `popcount`。本轮在宽度、访问和置位数分别满足至少 32 位、至少 10,000 次非零访问、非零时平均不超过 8 位的字中选出 146 个。初次扫描生成源码时漏掉跨翻译单元的 5 个字的宽度，补查后发现其中 543、577、578 也满足筛选条件。本轮 A/B 使用原先选出的 146 个字。在它们的 5,473,392 次非零访问中，累计置位 22,658,590 次，平均 4.14 位。按生成代码的字宽估算，旧路径会做约 3.69 亿次位测试。发射器对每个选中字核对 sibling 标脏目标，并按生成函数预算保留派发表、拆出个别写口体。全部 146 个字成功采用稀疏派发，0 号字的反汇编包含 `tzcnt`、`blsr` 和间接跳转。 [密度直方图](../../ptmp/firrtl-ingest/F40/commit-branches/census/word-popcount.tsv) · [补全的字宽及密度](../../ptmp/firrtl-ingest/F40/commit-branches/census/word-summary-full.tsv) · [A/B 所用的字](../../ptmp/firrtl-ingest/F40/commit-branches/census/selected-words.txt) · [发射统计](../../ptmp/firrtl-ingest/F40/commit-branches/sparse/model/commit-stats.json) · [0 号字反汇编](../../ptmp/firrtl-ingest/F40/commit-branches/sparse/word0.asm)

写后标脏候选覆盖至少 400 项且函数预算足够的表。香山有 4 张表采用新路径，表大小为 2,050、706、706 和 447 项。调用点传生成时已知的表项位置及影子位，helper 对该项单独做掩码 OR，其前后表段直接 OR。ROB 热函数的反汇编中，逐项比较已经消失，Clang 对普通 OR 循环做了展开。两项修改可通过 Make 分别启用，分别使用 `GRHSIM_CPP_SPARSE_COMMIT_WORDS` 和 `GRHSIM_CPP_ENABLE=split-sibling-marking`。默认发射仍使用现有路径。 [标脏发射统计](../../ptmp/firrtl-ingest/F40/commit-branches/sibling/model/commit-stats.json) · [ROB 基线反汇编](../../ptmp/firrtl-ingest/F40/commit-branches/sibling/rob-baseline.asm) · [ROB 候选反汇编](../../ptmp/firrtl-ingest/F40/commit-branches/sibling/rob-split.asm)

同一检查点，保留静态读口过滤和影子 Commit，关闭发射器 SuperNode 内联。Clang 使用 `-O3 -march=native -fno-strict-aliasing`，普通跑分关闭软件计数。编译完成后固定 CPU 2，按基线、稀疏派发、标脏循环、合并、合并、标脏循环、稀疏派发、基线的顺序串行执行。8 趟均通过 NEMU difftest，提交 73,580 条指令，终点为 49,996 个设计周期、50,001 个模拟器周期和 PC `0x80001312`。 [运行顺序](../../ptmp/firrtl-ingest/F40/commit-branches/compare.sh) · [每趟硬件计数](../../ptmp/firrtl-ingest/F40/commit-branches/results.tsv) · [运行日志](../../ptmp/firrtl-ingest/F40/commit-branches/compare.log)

| 配置 | 两次耗时（秒） | 平均耗时（秒） | CPU 周期 (G) | 退休指令 (G) | 退休分支 (G) | 预测失败 (G) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 读口过滤基线 | 61.780 / 61.680 | 61.730 | 314.770 | 162.689 | 22.805 | 6.663 |
| 只改稀疏派发 | 58.033 / 57.720 | 57.877 | 293.621 | 161.809 | 22.461 | 6.366 |
| 只改标脏循环 | 62.165 / 57.879 | 60.022 | 303.770 | 138.721 | 14.755 | 6.649 |
| 合并 | 59.241 / 59.360 | 59.301 | 302.462 | 137.779 | 14.411 | 6.355 |

只改稀疏派发两次都更快，平均耗时下降 6.24%，预测失败下降 4.45%。标脏循环的退休分支两次都下降约 35.3%，预测失败仅下降约 0.2%，两次耗时跨过基线。合并版的退休分支下降 36.8%，耗时下降 3.94%，本次仍以只开稀疏派发最快。可执行文件的 `size` 文本统计由基线的 119,333,389 字节增至稀疏派发版的 119,682,117 字节、标脏循环版的 119,335,037 字节和合并版的 119,683,765 字节。 [每趟硬件计数](../../ptmp/firrtl-ingest/F40/commit-branches/results.tsv)

单独构建的基线和合并计数版通过相同的 difftest。两版均执行 200,657 个定点轮次、1,209,602,932 个影子分区、733,784,638 次写口体和 202,858,751 次实际标量变化。Commit 块执行数也一致，为 72,986,166。生成测试和定向运行覆盖多位稀疏字、尾字、跨事件和优先级标脏、异步复位，以及有效同值数组写入。 [基线计数](../../ptmp/firrtl-ingest/F40/commit-branches/baseline-counts/counts.txt) · [合并计数](../../ptmp/firrtl-ingest/F40/commit-branches/combined-counts/counts.txt) · [生成测试](../../ptmp/firrtl-ingest/F40/commit-branches/generate-tests-tail.log) · [稀疏和标脏定向运行](../../ptmp/firrtl-ingest/F40/commit-branches/runtime-tests-tail.log) · [优先级和采样用例](../../ptmp/firrtl-ingest/F40/commit-branches/runtime-tests-final.log)

独立的 `perf record` 复跑按符号累计采样权重，稀疏 helper 计入 0 号块。只改派发后，0 号块的预测失败权重从 1.351G 降到 1.084G，周期权重从 42.194G 降到 36.118G。只改标脏后，sibling helper 的退休分支权重从 7.756G 降到 0.938G，周期权重从 11.390G 降到 7.562G，预测失败权重约为 0.06G。合并后两处的权重都下降。采样结果用于定位降幅，整机性能以串行 `perf stat` 为准。 [基线采样](../../ptmp/firrtl-ingest/F40/commit-branches/baseline-sample.tsv) · [稀疏派发采样](../../ptmp/firrtl-ingest/F40/commit-branches/sparse-sample.tsv) · [标脏循环采样](../../ptmp/firrtl-ingest/F40/commit-branches/sibling-sample.tsv) · [合并采样](../../ptmp/firrtl-ingest/F40/commit-branches/combined-sample.tsv)
