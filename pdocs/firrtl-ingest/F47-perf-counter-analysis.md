# F47 · GRH 与 GSIM 的硬件计数器对照

F47 使用 F46 第 13 轮 GRH 模拟器和 F43 保留的 GSIM 模拟器，固定 XiangShan CoreMark 50k、NEMU、CPU 2 和单线程运行。两份新日志的 72,349 条提交跟踪记录和 35 个 UART 观测完全一致，提交轨迹分别复现各自已接受的记录。两端均止于模拟器周期 50,001。GRH 的 TrapEvent 为 73,583 条指令、第 49,997 拍、PC `0x8000131c`，GSIM 为 73,584 条指令、第 49,998 拍、PC `0x8000131e`。 [正确性记录](../../ptmp/firrtl-ingest/F47/results/correctness/comparison.json) · [GRH 日志](../../ptmp/firrtl-ingest/F47/results/correctness/xs_grhsim_f47-grh.log) · [GSIM 日志](../../ptmp/firrtl-ingest/F47/results/correctness/xs_gsim_f47-gsim.log)

F46 的全图审计在容量 15 下记录 GRH R13 有 79,435 个超节点、573,186 条跨组数据边，GSIM 有 84,553 个超节点、645,010 条跨组数据边。静态图计数按 F46 审计口径取值。 [F46 全图对账](F46-single-clock-partition-alignment-plan.md#171-整机回溯与候选复验)

在 AMD Ryzen 9 7950X3D 的 CPU 2 上，基础计数、前端和 I-cache 各批按 GSIM、GRH、GRH、GSIM 顺序串行采集。12 次运行均通过各自的 NEMU 终点检查，所有用户态事件的计数运行比例均为 100%。计时关闭波形、提交跟踪及进度输出。 [采样注册](../../ptmp/firrtl-ingest/F47/results/runs/registration.json) · [基础计数](../../ptmp/firrtl-ingest/F47/results/runs/base/results.json) · [前端计数](../../ptmp/firrtl-ingest/F47/results/runs/frontend/results.json) · [I-cache 计数](../../ptmp/firrtl-ingest/F47/results/runs/icache/results.json)

## 核心计数

| 指标 | GRH R13 | GSIM | GRH / GSIM |
| --- | ---: | ---: | ---: |
| 用户态 CPU cycles | 184.90 G | 110.02 G | 1.681× |
| 用户态 instructions | 93.76 G | 72.35 G | 1.296× |
| cycles / instruction | 1.972 | 1.521 | 1.297× |
| 用户态 branches | 9.370 G | 4.378 G | 2.140× |
| 用户态 branch misses | 4.071 G | 2.144 G | 1.898× |
| branch miss rate | 43.45% | 48.98% | 0.887× |
| 模拟器记录的 host time | 36.48 s | 22.05 s | 1.654× |

三批独立测得的 GRH/GSIM 周期比为 1.681、1.680、1.676。GRH 多退休 29.6% 的主机指令，平均每条指令多消耗 29.7% 的主机周期，两项相乘得到约 68% 的周期差。GRH 每千条指令退休约 100 条分支，GSIM 约 61 条。结合 43.45% 和 48.98% 的预测失败率，GRH 每千条指令约有 43.4 次预测失败，GSIM 约 29.6 次。分支密度更高与分支失败次数增加同时出现，这批计数尚未量化预测失败占去的周期。 [基础计数汇总](../../ptmp/firrtl-ingest/F47/results/runs/base/summary.json)

前端与 I-cache 两批的墙钟均值分别为 GRH 35.845／35.700 秒、GSIM 21.515／21.505 秒，GRH 耗时约 1.66 倍。基础批第一个 GSIM 样本的外层墙钟为 26.47 秒，程序内 Host time 为 22.296 秒，另一笔为 21.84／21.803 秒。这两笔的主机周期相差约 0.07%，均计入基础表。 [逐次运行](../../ptmp/firrtl-ingest/F47/results/runs/base/results.json)

## 前端与指令缓存

前端未能供给微操作造成的空派发槽为 GRH 816.82 G、GSIM 488.44 G。每条退休指令分别对应 8.71 和 6.75 个空槽，每主机周期分别为 4.48 和 4.50 个空槽。两侧每周期的空槽数接近，GRH 每条指令对应更多周期和更多空槽。 [前端计数汇总](../../ptmp/firrtl-ingest/F47/results/runs/frontend/summary.json)

I-cache 从系统内存或其他缓存取得的 64 字节行分别为 14.25 G 和 11.35 G，按每千条退休指令归一后分别为 152.0 和 156.9 次。从 L2 取得的行分别为 0.354 G 和 0.654 G，归一后分别为 3.78 和 9.04 次。两份 ELF 的 `.text` 分别为 99.38 MB 和 46.31 MB，相差 2.15 倍。这批事件计量填充次数，额外 CPI 在分支重定向、取指等待与后端等待之间的分布仍待定位。 [I-cache 计数汇总](../../ptmp/firrtl-ingest/F47/results/runs/icache/summary.json)

## 热点证据

按 F47 两份二进制的哈希匹配各自的历史 `perf record`，GRH 约 92.5% 的周期权重、88.1% 的分支权重落在 Compute 符号内，Commit 占约 5.9% 的周期权重。GSIM 约 98.7% 的周期权重落在 `SSimTop::subStep*`，该路径同时包含派发、计算与发布。GRH 的阶段汇总覆盖活动位检查、分派、边界值发布及实际逻辑；下文按原始样本符号进一步拆出批次分派与超节点分块，超节点函数内部的发布、写检查与算术逻辑仍共用函数符号。 [GRH 符号采样](../../ptmp/firrtl-ingest/F46/r13/benchmark/perf-profile/summary.json) · [GSIM 符号采样](../../ptmp/firrtl-ingest/F43/commit-share/line-build-profile/summary.json) · [GSIM 样本哈希](../../ptmp/firrtl-ingest/F43/commit-share/line-build-profile/registration.json)

## 复现

F47 复用 F46 第 13 轮容量 15 的 GRH 构建，以及 F43 用 F39 容量 15 生成模型编译的 GSIM 构建。两侧均使用 Clang 22、`-O3 -march=native -fno-strict-aliasing`、关闭 PGO，GSIM 另外保留 `-gline-tables-only`。GRH 和 GSIM 的二进制 SHA-256 分别为 `29796b9c144e7ad74a299427c5907cf41701919e847c49bba49045a4a7132113` 和 `9af3d4e086ea46c2a337689a8e60e3d02a45b772983dd381693aced9c399927d`。GSIM 生成模型缺少完整源码提交清单。当前 GSIM `63f60a3` 相对 `0d19852` 的修改集中在图快照导出。 [GRH 构建身份](../../ptmp/firrtl-ingest/F46/r13/benchmark/model/generation-identity.json) · [GSIM 构建命令](../../ptmp/firrtl-ingest/F43/commit-share/build.log) · [采样注册与哈希](../../ptmp/firrtl-ingest/F47/results/runs/registration.json)

从仓库根目录，用归档构建和新的输出目录运行。每笔试验保留 Make 命令、模拟器日志、外层计时和原始 `perf stat` CSV。

```sh
make --no-print-directory -f scripts/f47/Makefile perf \
  OUTPUT="$PWD/ptmp/firrtl-ingest/F47/recheck"
```

## CoreMark 的 Node 激活次数

重新运行同一份 CoreMark 50k。GRH 以 F46 R13 生成模型构建计数版，逐 Compute 超节点记下函数执行次数。GSIM 在 F47 所用的归档生成 C++ 的活动守卫内计数，111 个常开组按每模型步执行一次计入。去除 GSIM 计数插桩后，生成源码与归档逐文件一致。两侧插桩运行都复现了 72,349 条提交记录、35 个 UART 观测及各自的 F47 终点。GSIM 开关提交跟踪时的整张计数表逐字节相同。 [GRH 计数与校验](../../ptmp/firrtl-ingest/F47/node-activity/grh/summary.json) · [GSIM 生成源码校验](../../ptmp/firrtl-ingest/F47/node-activity/gsim/emitted-member-identity.json) · [GSIM 提交轨迹校验](../../ptmp/firrtl-ingest/F47/node-activity/gsim/trace-comparison.json)

两侧完整运行均有 50,101 个模型步。下表以整段减去 `-C 0` 对照的 101 步为口径，得到 50,000 步差分。两次运行均含 100 步复位和 1 步退出统计，退出统计步发生在各自的终点，因此差分中的单次变化也可能来自这一步。逐超节点和逐 Node 数据保留两种口径。 [GRH 逐组计数](../../ptmp/firrtl-ingest/F47/node-activity/comparison/grh-supernodes.tsv) · [GSIM 逐组计数](../../ptmp/firrtl-ingest/F47/node-activity/comparison/gsim-supernodes.tsv) · [差分与完整窗口汇总](../../ptmp/firrtl-ingest/F47/node-activity/comparison/summary.json)

| 指标 | GRH R13 | GSIM |
| --- | ---: | ---: |
| 运行时超节点数 | 79,440 | 84,411 |
| 至少执行一次的超节点 | 53,048 | 84,411 |
| 超节点执行总次数 | 574,895,761 | 759,185,593 |
| 平均每步执行的超节点数 | 11,497.9 | 15,183.7 |
| 同名 Node 的投影激活总次数 | 27,499,126,792 | 33,692,845,351 |
| 每个同名 Node 的激活次数中位数 | 2,479 | 6,722 |
| 每个同名 Node 的激活次数 P95 | 35,499 | 50,000 |

按唯一层级名配对 **2,585,367 个 Node**，覆盖 GRH Compute 成员的 96.24% 和 GSIM 归档 C++ 可识别成员的 95.68%。GRH 的组号逐项绑定生成清单，GSIM 的组号取自归档 C++ 中同时带有成员名和运行时组号的打印语句。GSIM 的成员记录缺少部分写口与外部模块成员。另一次生成虽复现运行时组数，按组号与成员名核对仍有 4,110 条对称差异，本次使用归档生成源码的成员关系。每个同名 Node 继承其所在超节点的执行次数。组内条件执行、值变化和单条操作开销需要各自的测量。 [成员映射与覆盖率](../../ptmp/firrtl-ingest/F47/node-activity/mapping/archived-mapping.json) · [逐 Node 双端计数](../../ptmp/firrtl-ingest/F47/node-activity/comparison/node-activations.tsv.gz)

在 50,000 步差分中，GRH 的超节点执行总数少 **24.27%**，同名 Node 的投影激活总数少 **18.38%**。2,134,848 个 Node 在 GSIM 侧次数较多（82.57%），265,510 个在 GRH 侧较多（10.27%），185,009 个次数相同（7.16%）。GRH 零次、GSIM 至少一次的 639,300 个 Node 中，548,049 个在 GSIM 侧只执行了 1–10 次。计入启动的完整窗口里，GRH 的同名 Node 投影激活总数仍少 18.93%。 [双侧次数分布](../../ptmp/firrtl-ingest/F47/node-activity/comparison/distribution.tsv)

结合前面的硬件计数，GRH 在整组执行较少的同时仍多退休 29.6% 的主机指令。整数除法器中的 `GRH ordinal 45899` 和 `GSIM cppId 58116` 共有 2,719 个同名成员，两组分别执行 4,383 次和 18 次。按同名成员数加权，GRH 执行更多的组对中，差异最大的 100 对占这类差异的 12.47%。组内生成代码和调度各自的指令开销仍待量化。 [差异最大的超节点组对](../../ptmp/firrtl-ingest/F47/node-activity/comparison/largest-differences.tsv) · [差异集中度](../../ptmp/firrtl-ingest/F47/node-activity/mapping/concentration.json)

用已有运行计数和成员映射复算逐 Node 表与分布。

```sh
make --no-print-directory -f scripts/f47/Makefile node-activity
```

采集分别经实验目录内的 GRH `build capture capture-reset collect`、GSIM `run capture-reset capture-trace normalize emitted-members` 和映射 `grh archived` 目标完成。 [GRH 采集入口](../../ptmp/firrtl-ingest/F47/node-activity/grh/Makefile) · [GSIM 采集入口](../../ptmp/firrtl-ingest/F47/node-activity/gsim/Makefile) · [成员映射入口](../../ptmp/firrtl-ingest/F47/node-activity/mapping/Makefile)

## Compute 符号细分与代码体积构成

F46 R13 构建关闭了 `inline_supernodes`，可按原始采样符号将 `177.54 G` 用户态采样周期和 `emu` 中 `98.00 MB` 带尺寸代码符号（其余约 `1.38 MB` 为对齐填充与无尺寸桩代码，合 `99.38 MB` `.text`）继续拆细（百万字节按 `10^6` 字节计，与前文 `.text` 口径一致）。 [GRH 原始符号样本](../../ptmp/firrtl-ingest/F46/r13/benchmark/perf-profile/f42/samples.txt) · [GRH 发射参数](../../ptmp/firrtl-ingest/F46/r13/benchmark/xiangshan_grhsim.generation-identity.json#L20-L55) · [GRH 可执行文件](../../ptmp/firrtl-ingest/F46/r13/benchmark/emu/emu)

| 符号分类 | Cycles (G) | 周期占比 | Insts (G) | Branches (G) | Branch Misses (G) | IPC | 符号数 | 代码体积 (MB) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `sn_*`（未切块超节点本体及入口） | 70.47 | 39.69% | 35.74 | 4.04 | 1.63 | 0.51 | 79,440 | 37.78 |
| `sn_*_chunk*`（1,024 行切块函数） | 61.10 | 34.41% | 41.00 | 2.55 | 1.54 | 0.67 | 10,015 | 25.84 |
| `compute_active_batch_*` + `p_compute` | 32.74 | 18.44% | 11.86 | 1.67 | 0.68 | 0.36 | 415 | 6.17 |
| `p_commit` + `copy_next_*` | 10.44 | 5.88% | 3.13 | 0.91 | 0.20 | 0.30 | 146,302 | 3.75 |
| `libc`（`memset` / `memcmp` / `memmove`） | 1.31 | 0.74% | 0.39 | 0.07 | 0.02 | 0.30 | — | — |
| 其余（含 `recover_next_copies*` 等） | 1.49 | 0.84% | 1.64 | 0.13 | 0.01 | 1.10 | 13,580 | 24.47 |

其中 `recover_next_copies` 及其 1,218 个分块函数静态占 `13.06 MB`，初始化、波形/转储及 `p_input*` 等模型辅助函数占 `11.30 MB`。与 F47 二进制哈希匹配的 GSIM 样本中，`SSimTop::subStep*` 共计 `104.61 G` 周期、`71.65 G` 指令、`4.24 G` 分支和 `2.13 G` 预测失败，包含分派、组合计算与状态发布。 [GRH 采样](../../ptmp/firrtl-ingest/F46/r13/benchmark/perf-profile/summary.json) · [GSIM 采样](../../ptmp/firrtl-ingest/F43/commit-share/line-build-profile/summary.json)

由此可定位两层差距来源：

1. **外围分派与状态提交开销（约 `44.5 G` 周期）**：`Compute_Dispatch`、`Commit` 与 `libc` 内存例程合计占去双端周期差额的近六成，其中 `Compute_Dispatch` 单项退休 `11.86 G` 条指令，超过双端总指令差额（`21.41 G`）的一半，IPC 仅 `0.36`。
2. **超节点函数体自身的生成形态开销**。`sn_*` 与 `sn_*_chunk*` 合计消耗 `131.56 G` 周期、`76.74 G` 指令、`6.59 G` 分支和 `3.17 G` 预测失败。按全机超节点执行次数粗略归一，GRH 超节点函数体的每次执行对应约 133 条指令，GSIM 的 `subStep*` 对应约 94 条，约为 1.41 倍。这个比值沿用两侧各自的函数边界。

## 下一步优化建议：转向 Emit 代码形态

超图静态规模与动态激活次数均已低于 GSIM，少数 GRH 激活偏高的离群组对（Top 100 仅占 10.27% 逆差子集的 12.47%）不足以解释整机 29.6% 的额外指令与 2.14 倍分支。后续优化重点应从分图结构转向 **C++ emit 代码形态与运行时状态/数组表示**。对照 F46 R13 与 GSIM 的生成源码，建议按以下五个方向推进：

### 1. 消除虚高源码行数与不必要的 `sn_*_chunk*` / `chunkFrame` 切块

- **现状**：发射器在函数开头集中逐行声明全部局部变量，并对大量 `grh.assign` 单独成行发射，使中等规模超节点轻易触及 `max_function_lines=1024`，拆出 10,015 个 `sn_*_chunk*` 函数，合计占 `34.41%` 周期、`43.73%` 指令与 `37.77%` 预测失败。入口 `chunkFrame_sn_X chunkFrame{};` 先对大栈帧清零（贡献 `memset` 采样），原本可在寄存器内消亡的 SSA 中间值被迫写入 `chunkFrame` 引用传参，跨函数调用还截断了 Clang 在超节点范围内的 CSE、常量传播与死代码消除。 [13 分块样例 `sn_56408`](../../ptmp/firrtl-ingest/F46/r13/benchmark/model/grhsim_SimTop_tu277.cpp#L28463-L28483) · [140+ 分块样例 `sn_71056`](../../ptmp/firrtl-ingest/F46/r13/benchmark/model/grhsim_SimTop_tu369.cpp#L11238-L11380)
- **建议**：就地内联单次使用的纯表达式、折叠冗余 `grh.assign` 局部量并按实际有效操作数（而非膨胀后的声明+赋值行数）控制函数切分，消除常规超节点的 `chunkFrame` 栈往返。

### 2. 合并同条件私有 Mux 区域并统一求值策略

- **现状**：`private_mux_regions` 当前按单条 `grh.mux` 发射了 68,053 个独立条件块。以 `sn_64308` 为例，`chunk3` 中同一条件 `if (compute_boundary_value.val_generated_grh_assign_v14397903)` 被连续重复发射十余次，中间穿插对 `this->compute_boundary_value.*` 的写入（潜在别名阻碍编译器合并分支）；而 `chunk1` 中的浅层/共享子锥仍用 `numeric_select`（`__builtin_unpredictable`）急切求值并存入 `chunkFrame`，既未省去冷路径算术指令，又在下游承担了条件跳转开销。GSIM 对应逻辑则在单个 `if/else` 块内集中更新整束约 40 个字段。 [私有 Mux 统计](../../ptmp/firrtl-ingest/F46/r13/benchmark/model/private-mux-stats.json) · [GRH 急切子锥](../../ptmp/firrtl-ingest/F46/r13/benchmark/model/grhsim_SimTop_tu330.cpp#L2800-L2872) · [GRH 重复条件块](../../ptmp/firrtl-ingest/F46/r13/benchmark/model/grhsim_SimTop_tu330.cpp#L4358-L4606) · [GSIM 单条件块对照](../../ptmp/firrtl-ingest/F39/capacity15/gsim15/gsim-compile/model/SimTop229.cpp#L12400-L12459)
- **建议**：在超节点内对相同条件（及同条件簇）的私有计算与边界写入做条件区域合并（region fusion），将条件读取缓存到局部变量以消除 `this->` 别名干扰，减少超节点内部重复分支与半急切求值。

### 3. 改进大数组 `NEXT` 提交粒度与小逻辑数组的 Pack/Unpack 发射

- **现状**：
  - **大 SRAM 整表判等与整表拷贝**：指令排名靠前的 `sn_30314` 及同构的 `sn_30308`、`sn_30310`、`sn_30312` 对应 L3 `selfDir.metaArray`（`4096 × 16 = 64 KB`）。每次仅更新 1 行（16 字节），函数末尾却执行整表 `next_state != committed_state_value` 比较，并在 Commit 阶段调用 `copy_next_28096()` 整表复制 64 KB，直接将 `__memcmp_evex_movbe`（`0.41 G` 周期）和 `__memmove_avx512_unaligned_erms`（`0.38 G` 周期）推入全机符号前十。GSIM 对应路径在门控与写使能下原地写入目标行并直接置位 `activeFlags`。 [GRH 整表判等](../../ptmp/firrtl-ingest/F46/r13/benchmark/model/grhsim_SimTop_tu122.cpp#L48286-L48289) · [GRH 整表复制](../../ptmp/firrtl-ingest/F46/r13/benchmark/model/grhsim_SimTop_tu395.cpp#L60632-L60635) · [GSIM 按行原地写入](../../ptmp/firrtl-ingest/F39/capacity15/gsim15/gsim-compile/model/SimTop89.cpp#L22612-L22678)
  - **小逻辑数组逐位打包/解包循环**：热点 `sn_56408` 中 StoreQueue 的 `uop.exceptionVec` 表示为 `std::array<bool, 24>`，每条 `grh.mux` 均发射“左臂 24 次移位打包 → 右臂 24 次移位打包 → 三元选择 → 24 次移位解包”三个循环；`sn_30314` 中甚至对单元素 `std::array<std::uint8_t, 1>` 发射 `< 1` 打包循环。GSIM 将对应向量拆为独立标量直接运算。 [GRH 24 位三循环](../../ptmp/firrtl-ingest/F46/r13/benchmark/model/grhsim_SimTop_tu277.cpp#L29300-L29345) · [GRH 单元素打包](../../ptmp/firrtl-ingest/F46/r13/benchmark/model/grhsim_SimTop_tu122.cpp#L48159-L48165) · [GSIM 标量化对照](../../ptmp/firrtl-ingest/F39/capacity15/gsim15/gsim-compile/model/SimTop143.cpp#L31790-L31840)
- **建议**：大数组改为记录被写行（按行比较/复制）或在证明无同拍读写冲突时原地更新，消除整表 `memcmp`/`memcpy`；单元素数组直接退化为标量，窄元素小数组改用紧凑位向量或逐元素直写替代三循环打包模板。

### 4. 压缩 Compute 分派层级并改善代码局部性

- **现状**：F46 R13 配置中 `guard_compute_batches: false`，每拍 `p_compute()` 无条件顺序调用全部 414 个 `compute_active_batch_*()`，进入函数后再测 `compute_pending_word` 与单字节标志，随后跨数十 MB 地址空间逐位 `call sn_K()`。此前 F41/F43 已证明无差别全量 `inline-supernodes` 会因超大函数破坏寄存器分配而退化。 [GRH 顶层批次调用](../../ptmp/firrtl-ingest/F46/r13/benchmark/model/grhsim_SimTop_tu394.cpp#L6390-L6458) · [GRH 批内逐位派发](../../ptmp/firrtl-ingest/F46/r13/benchmark/model/grhsim_SimTop_tu380.cpp#L60684-L60770)
- **建议**：在单周期路径复测并启用外层粗粒度位图/空批次守卫（如 `guard-compute-batches` 或二级位图），将 `compute_active_batch_K` 与其所辖 `sn_*` 排布在同一翻译单元相邻地址，并仅对极短小的 `sn_*` 做受控内联。

### 5. 将标量 `NEXT` 逐写口入队改为按组无分支聚合与批量复制

- **现状**：GRH 在 `sn_*` 内对每个标量写口生成 `if (val != next_state.reg)` 数据相关分支（全运行约 `5.97` 亿次写口触达、`1.93` 亿次标量更新），命中时向队列压入 16 字节成员函数指针 `&GrhSIM_SimTop::copy_next_K` 并逐字节置位 `next_active_bits`；`p_commit()` 再执行 `1.93` 亿次 `(this->*pending_next_copies_[i])()` 间接调用，同时伴生 146,301 个 `copy_next_*`（`3.75 MB`）和 `13.06 MB` `recover_next_copies*` 代码。GSIM 则在生产端无分支写入 `$NEXT`、无分支聚合比较结果置位下游更新组（相邻 `activeFlags` 合并为 `uint32_t`/`uint64_t` 宽写），下拍由更新组直线批量拷贝整束寄存器并唤醒读者。 [GRH 写口入队](../../ptmp/firrtl-ingest/F46/r13/benchmark/model/grhsim_SimTop_tu330.cpp#L9780-L9787) · [GRH 间接调用提交](../../ptmp/firrtl-ingest/F46/r13/benchmark/model/grhsim_SimTop_tu399.cpp#L15828-L15855) · [GSIM 无分支写 `$NEXT`](../../ptmp/firrtl-ingest/F39/capacity15/gsim15/gsim-compile/model/SimTop229.cpp#L12514-L12560) · [GSIM 批量更新组](../../ptmp/firrtl-ingest/F39/capacity15/gsim15/gsim-compile/model/SimTop66.cpp#L28945-L28965)
- **建议**：按共激活关系将同源标量状态聚成更新组（或紧凑脏块位图），写端改为无分支存值与无分支组标志置位，提交端按组直线批量复制并合并相邻 `next_active_bits` 宽整型或运算，移除逐寄存器成员函数指针队列与海量微函数。

### 建议验证顺序

固定 F46 R13 的已分图检查点不动，沿用 CPU 2、无 PGO、CoreMark 50k 串行交错 A/B 口径，每次只改一个发射因素：

1. **表达式就地内联与减少 `sn_*_chunk*` / `chunkFrame`**，核对 `SN_Chunk` 周期、栈帧 `memset` 与 `.text` 变化；
2. **同条件 `private_mux_regions` 合并**，核对超节点内退休分支与指令数；
3. **大数组按行提交/原地写 + 小逻辑数组去 Pack/Unpack**，核对 `sn_30308..30314`、`sn_56408` 及 `memcmp`/`memmove` 样本；
4. **Compute 空批次守卫、同 TU 紧邻布局与短函数受控内联**，核对 `Compute_Dispatch` 的 `11.86 G` 指令与 `32.74 G` 周期；
5. **批量化标量 `NEXT -> CUR` 更新组与宽位图置位**，核对 `Commit` 周期、`sn_*` 写口分支与代码段体积。

## 累积实施与整机实测

用 F46 R13 的归档编译器重建已分图检查点。重建出的生成清单与 R13 的 SHA-256 一致。每轮重新发射后逐项核对 79,440 个运行时 Compute 超节点的编号、成员和顺序，以及 573,186 条数据边和 601,116 条依赖边。每轮用 NEMU 复验 72,349 条提交跟踪记录、35 个 UART 观测和接受的终点后，在 CPU 2 上关闭 PGO 和跟踪，串行交错采样。各轮表内基线与候选采自同一批。 [冻结检查点校验](../../ptmp/firrtl-ingest/F47/tuning/frozen/partition.json)

| 步骤 | 上一步墙钟 | 本轮墙钟 | 墙钟变化 vs 上一步 | 墙钟变化 vs R13 | 周期变化 vs 上一步 | 指令变化 vs 上一步 | 分支变化 vs 上一步 | `.text` |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1. 私有标量表达式折叠与切块预算 | 34.47 s | 33.95 s | −1.51% | −1.51% | −1.54% | −0.57% | −2.14% | 99.96 MB |
| 2. 合并同条件 Mux | 34.445 s | 38.185 s | +10.86% | +9.30% | +6.99% | −3.82% | +0.89% | 99.17 MB |
| 3. 大数组按行提交与小数组直接求值 | 35.105 s | 34.66 s | −1.27% | −7.94% | +0.02% | −1.34% | −1.07% | 99.27 MB |
| 4. Compute 批次守卫、布局和短函数内联 | 36.135 s | 32.565 s | −9.88% | −12.40% | −8.24% | −0.12% | −0.46% | 100.07 MB |
| 5. 标量 NEXT 分组提交及宽活动位图 | 33.195 s | 26.15 s | −21.22% | −24.17% | −21.59% | −4.61% | −28.25% | 76.91 MB |

各轮各版本采两次，事件运行比例均为 100%。R13 的逐次墙钟在 34.42–40.77 秒之间，存在批间波动。表中的相对变化使用当轮对照，不能跨批相乘。第 3 步墙钟均值减少 1.27%，主机周期均值相差 0.02%，两次墙钟区间有重叠。第 5 步同批 R13 两次为 34.44／34.53 秒，最终候选为 26.13／26.17 秒。

第 1 步将相邻且只有一个使用位置的私有纯标量表达式折入消费者，并按执行语句核算超节点切分，切块函数从 10,015 个降至 3,176 个。`sn_*_chunk*` 的采样周期权重从历史 R13 的 61.10 G 降至 54.20 G，占比从 34.41% 降至 30.69%。第 1 步的 `memset` 采样累计 0.67 G 周期，覆盖模拟器的全部 `memset` 调用。`.text` 增加 0.58%，全机分支预测失败数增加 0.86%。 [配对计数](../../ptmp/firrtl-ingest/F47/tuning/stage1/paired/summary.json) · [符号采样](../../ptmp/firrtl-ingest/F47/tuning/stage1/paired/profile/summary.json) · [完整提交轨迹校验](../../ptmp/firrtl-ingest/F47/tuning/stage1/correctness/comparison.json)

第 2 步把 49,932 个 Mux 合成 12,130 个条件区域，缓存共同条件，并把连续的标量边界写入放入对应分支。超节点本体和切块合计的采样指令权重由 75.42 G 降至 71.83 G，分支权重从 6.31 G 升至 6.32 G。全机 CPI 在该批从 1.85 升至 2.05。 [生成统计](../../ptmp/firrtl-ingest/F47/tuning/stage2/model/private-mux-stats.json) · [配对计数和符号采样](../../ptmp/firrtl-ingest/F47/tuning/stage2/paired/summary.json)

第 3 步给 447 个符合条件的大数组记录写入行，提交时只比较和复制这些行。2,655 个小数组 Mux 直接选择数组，单元素 Pack/Unpack 直接读写元素。全机 `memcmp`／`memmove` 的采样周期权重分别从 0.389／0.350 G 降至 0.374／0.239 G。`sn_30308`、`30310`、`30312`、`30314` 合计的采样周期权重从 0.36 G 降至 0.12 G，`sn_56408` 从 0.39 G 降至 0.10 G。 [生成统计](../../ptmp/firrtl-ingest/F47/tuning/stage3/model/commit-stats.json) · [配对计数和符号采样](../../ptmp/firrtl-ingest/F47/tuning/stage3/paired/summary.json)

第 4 步为 414 个 Compute 批次加上空批守卫，371 个批次与其超节点位于同一翻译单元，213 个短超节点内联进批次。Compute 分派符号的采样周期权重从 36.09 G 降至 33.27 G，采样指令权重从 12.75 G 升至 13.23 G。内联的超节点也计入这些分派符号。 [生成统计](../../ptmp/firrtl-ingest/F47/tuning/stage4/model/activation-stats.json) · [配对计数和符号采样](../../ptmp/firrtl-ingest/F47/tuning/stage4/paired/summary.json)

第 5 步将 142,383 个标量状态归入 25,369 个提交组。写端无分支设置标量脏位，提交端按组复制并用宽整数合并活动位。逐状态的 `copy_next_*` 从 146,301 个减至 3,918 个。`.text` 比 R13 小 22.61%，退休分支少 30.24%，预测失败少 32.63%。计入 `p_commit_chunk*` 后，Commit 的采样周期权重从 10.47 G 增至 15.11 G。最大的降幅出现在超节点本体和切块，两者合计从 125.08 G 降至 85.05 G。 [生成统计](../../ptmp/firrtl-ingest/F47/tuning/stage5/model/commit-stats.json) · [配对计数和符号采样](../../ptmp/firrtl-ingest/F47/tuning/stage5/paired/summary.json) · [完整提交轨迹校验](../../ptmp/firrtl-ingest/F47/tuning/stage5/correctness/comparison.json)

五项累积实验的构建和计数保存在 `ptmp/firrtl-ingest/F47/tuning/stage1` 至 `stage5`。 [回归日志](../../ptmp/firrtl-ingest/F47/tuning/regressions-dispatch.log)

### 撤回同条件 Mux 合并后的复测

从第 5 步撤回同条件 Mux 合并，保留第 1、3、4、5 步。两套实验构建使用相同的发射器和冻结检查点，只切换同条件 Mux 合并。四项版复验了 72,349 条提交记录、35 个 UART 观测及 CoreMark 50k 终点。CPU 2 上三套构建各交错执行两次，四项用户态硬件事件的运行比例均为 100%。 [生成记录](../../ptmp/firrtl-ingest/F47/tuning/stage5-no-mux-fusion/model/generation-identity.json) · [正确性校验](../../ptmp/firrtl-ingest/F47/tuning/stage5-no-mux-fusion/correctness/comparison.json) · [配对计数](../../ptmp/firrtl-ingest/F47/tuning/stage5-no-mux-fusion/paired/summary.json)

| 指标 | F46 R13 | 五项全开 | 撤回第 2 项 | 四项版相对五项版 | 四项版相对 R13 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 墙钟均值 | 34.535 s | 26.665 s | 27.080 s | +1.56% | −21.59% |
| 主机周期 | 177.04 G | 135.31 G | 137.45 G | +1.58% | −22.36% |
| 退休指令 | 93.76 G | 84.29 G | 87.83 G | +4.20% | −6.33% |
| 退休分支 | 9.37 G | 6.54 G | 6.43 G | −1.56% | −31.33% |
| 分支预测失败 | 4.07 G | 2.75 G | 2.70 G | −1.74% | −33.80% |
| `.text` | 99.38 MB | 76.91 MB | 77.67 MB | +1.00% | −21.84% |

四项版的两次墙钟为 27.11／27.05 秒，五项版为 27.15／26.18 秒。墙钟区间有重叠。退休指令增加约 3.54 G，两次计数均复现这一差距。

当时从源码移除了原有的同条件 Mux 合并。重新发射的 261 个模型文件逐一通过 SHA-256 对照，与四项版跑分使用的生成文件一致。`make test_grhsim_cpu_st_cpp` 的发射器测试和 152 个生成模型用例均通过。下列命令使用归档的四项版和五项版重新采样。 [模型文件校验](../../ptmp/firrtl-ingest/F47/tuning/stage5-mux-removed-source/model-comparison.json) · [回归日志](../../ptmp/firrtl-ingest/F47/tuning/source-rollback-regressions.log)

```sh
archive="$PWD/ptmp/firrtl-ingest/F47/tuning"
retest="$archive/stage5-no-mux-repeat"
mkdir -p "$retest"
cp -al "$archive/stage5-no-mux-fusion/"{emu,model,correctness,partition.json} "$retest/"
make --no-print-directory -f scripts/f47/Makefile tuning-perf \
  CANDIDATE="$retest" PREVIOUS="$archive/stage5"
```

## 后续修正建议一：对齐 GSIM 的数组与存储器无比较激活机制

复核 GSIM 源码与发射产物后可以确认，GSIM 对所有数组与存储器写入均采用**“写入即整组向后无条件激活”**策略，完全不做行级或整表的新旧内容比较；此前第 3 步实现中的按行 `!=` 比较与严苛准入条件仍有进一步收敛空间。

### 1. GSIM 的真实数组/存储器更新机制

GSIM 在发射层显式把数组（`isArray()`）与存储器写端口（`NODE_WRITER`）排除在变化检测之外：`SUPER_INFO_ASSIGN_BEG` 不为其保存 `$old` 快照，`SUPER_INFO_ASSIGN_END` 直接调用 `activateUncondNext` 无条件置位下游 `activeFlags`，只有标量节点才走 `activateNext` 生成 `!=`／`^` 比较。 [GSIM 变化检测计数排除](../../reference/gsim/src/cppEmitter.cpp#L131) · [GSIM 数组与写口无条件激活](../../reference/gsim/src/cppEmitter.cpp#L944-L950)

具体分为两类状态结构：

- **SRAM 存储器（`NODE_MEMORY` + `NODE_WRITER` / `NODE_READER`）**：建图时通过 `NODE_READER -> NODE_WRITER` 拓扑边保证同一 memory 在单拍内所有读端口先于写端口执行，因此 `NODE_MEMORY` 不分配 `$NEXT` 影子数组；写端口在时钟使能、写使能与掩码成立时**直接原地写入** `array[addr][way] = wdata;`，并立即无条件置位 `activeFlags` 唤醒所有 `NODE_READER` 所在超节点。 [GSIM 读写拓扑约束](../../reference/gsim/src/Node.cpp#L33-L49) · [GSIM 存储器定义无 `$NEXT`](../../reference/gsim/src/cppEmitter.cpp#L745) · [GSIM 原地写与无条件激活示例](../../ptmp/firrtl-ingest/F39/capacity15/gsim15/gsim-compile/model/SimTop89.cpp#L22612-L22621)
- **寄存器数组 `Vec[Reg]`（`isArray()` 的 `NODE_REG_DST` / `NODE_REG_SRC`）**：写端 `NODE_REG_DST` 在写条件成立时更新 `arr$NEXT[idx][...]`，随即无条件置位对应 `NODE_REG_SRC` 超节点的 `activeFlags`；下一拍 `NODE_REG_SRC` 超节点直接拷回 `arr` 并通过 `activateUncondNext` 无条件唤醒跨超节点读者，全程无任何新旧值比较。 [GSIM 寄存器数组写端示例](../../ptmp/firrtl-ingest/F39/capacity15/gsim15/gsim-compile/model/SimTop143.cpp#L31814-L31841) · [GSIM 寄存器数组读端更新示例](../../ptmp/firrtl-ingest/F39/capacity15/gsim15/gsim-compile/model/SimTop143.cpp#L15736-L15745)

### 2. 当前第 3 步（`compact-next-arrays`）实现的局限

在 GRH 的 FIRRTL ingest 路径中，`mem` 与 `Vec[Reg]` 均被降为数组型 `grh.registerDecl`。当前 `compact-next-arrays` 的实现存在两处偏离：

1. **多做了行级与整表内容比较**：`PendingArrayRows::commit` 对每个被写行执行 `changed |= current[row] != next[row];` 并据此条件激活下游读者；当 `Row` 本身为多路子数组（如 `[4096][16]`）时仍会产生按行比较开销。 [PendingArrayRows 提交实现](../../wolvrix/lib/emit/grhsim/cpu-st-cpp.cpp#L4817-L4827) · [按 `changed` 条件激活](../../wolvrix/lib/emit/grhsim/cpu-st-cpp.cpp#L3510-L3518)
2. **准入过滤过严，绝大部分数组仍走整表比较与整表拷贝**：`rowNextStates_` 要求 `!splitNextStates_`（排除了所有跨超节点多 writer 或带独立 reset 超节点的数组）、`!wholeArrayWriters`，且要求 `width >= 4096 && shape.front() >= 64`（排除了深度如 32、56 等常见队列数组）。结果全图 3,918 个数组状态中仅 447 个进入 `rowNextStates_`，其余 3,471 个数组仍保留旧路径——尤其是落在 `splitNextStates_` 中的数组在 `copy_next_*` 内直接执行整表 `if (next_state == state) return; state = next_state;`，导致第 3 步后全机 `memcmp`／`memmove` 采样周期仅从 `0.389 / 0.350 G` 微降至 `0.374 / 0.239 G`，第 5 步后也仍残留 3,918 个数组专属 `copy_next_*` 函数。 [rowNextStates_ 准入条件](../../wolvrix/lib/emit/grhsim/cpu-st-cpp.cpp#L1069-L1077) · [splitNextStates_ 整表比较与拷贝](../../wolvrix/lib/emit/grhsim/cpu-st-cpp.cpp#L3519-L3525)

### 3. 下一步具体修改建议

1. **移除数组状态的新旧内容比较，改为“写入即激活”**
   - 对所有数组型状态，只要运行时命中写使能并实际执行写入，即视为状态已写并在提交阶段**无条件置位** `stateFanout_` 对应的 `next_active_bits`：删除 `PendingArrayRows::commit` 中的 `current[row] != next[row]`、单写口数组写端的 `next != destination` 比较，以及 `splitNextStates_` 数组在 `copy_next_*` 中的整表 `next_state == state`（`memcmp`）判断。
2. **对满足“同拍先读后写”的数组状态实施原地更新，消除 `next_state` 双缓冲**
   - 在已排序的 `computeOwners_` 上静态检查数组状态的所有读端口所在超节点序号是否严格小于所有写端口所在超节点序号（对应 GSIM `NODE_MEMORY` 的 `READER -> WRITER` 拓扑序性质）。对满足该无冲突条件（且无跨拍中断回滚约束）的大数组/SRAM 状态，不再生成 `next_state` 副本、`PendingArrayRows` 与 `copy_next_*`，直接在写使能分支内原地更新 `committed_state_value` 并无条件置位 `next_active_bits`，同时省去双倍状态内存占用与提交期搬运。
3. **拓宽其余双缓冲数组的脏行提交覆盖面**
   - 对确因存在同拍“先写后读”而必须保留 `next_state` 双缓冲的寄存器数组，取消 `shape.front() >= 64`、`width >= 4096` 与 `!splitNextStates_` 的一刀切排除：普通索引写统一记录脏行并在 Commit 只复制被写行；若同时存在独立的 reset/fill 整表写口，则为其补充一个布尔 `full_dirty` 标志（置位时整表复制，否则只按脏行复制），从而彻底消除剩余三千余个数组的整表 `memcmp` 与未写行冗余 `memcpy`/`memmove`。

## 后续修正建议二：修复同条件私有 Mux 合并的准入边界

复盘第 2 步实验补丁与生成代码可知，“指令数下降 3.8%，但分支数、分支预测失败、切块数与 CPI 反向恶化”并非同条件 Mux 合并本身无效，而是**分析阶段的“全局同条件计数放行”与发射阶段的“严格相邻合并”错配，意外将十多万个无分支 `numeric_select` 劣化成了孤立的 `if / else` 分支**。

### 1. 反常退化的根因定位

1. **全局计数绕过无分支阈值，发射端却只合并严格相邻节点且未做回退**
   - 在第 2 步补丁的 `analyzeMux` 中，`muxConditions[cond]` 统计的是条件在整个超节点内的全局出现次数；一旦 `muxConditions[cond] > 1`（`sharedCondition == true`），便直接绕过了 `privateMuxThreshold_ = 5` 的小分支无分支化保护，把仅含 1～5 个私有单用算子（如只包了一层 `grh.assign`）的轻量 `mux` 全部提升进了分支化 `regions`，使全模型 `nonempty_regions` 从第 1 步的 **`68,053` 暴涨 3.34 倍至 `227,615`**（新增的 `159,562` 个区域平均仅含 `1.36` 个算子）。 [全局计数绕过阈值](../../ptmp/firrtl-ingest/F47/tuning/stage2-source/stage2-after-stage1.patch#L32-L83) · [第 1 步区域统计](../../ptmp/firrtl-ingest/F47/tuning/stage1/model/private-mux-stats.json) · [第 2 步区域统计](../../ptmp/firrtl-ingest/F47/tuning/stage2/model/private-mux-stats.json)
   - 然而发射循环只合并拓扑序数组 `ordered` 中**严格连续相邻**的同条件 `mux`。在 Chisel/FIRRTL 常见的多路一热码选择（如发射队列 `compEnqOH_0`、`compEnqOH_1` 交替为每个字段生成 `Mux`）或中间夹有公共子表达式的场景中，同条件 `mux` 在拓扑序里交替穿插而非紧邻，导致 `group.size()` 大量退化为 `1`；此时代码未回退为无分支 `numeric_select`，而是调用 `emitRegion` 发射了独立的 5 行 `if / else`。结果真正成功合并的仅有 `49,932` 个 `mux`（`12,130` 组），而全模型生成的 `} else {` 代码块总数反而从 **`68,053` 激增至 `210,109`（净增 `+142,056` 个 `if / else`，膨胀 3.09 倍）**。 [严格相邻合并与未回退分支](../../ptmp/firrtl-ingest/F47/tuning/stage2-source/stage2-after-stage1.patch#L151-L168) · [第 1 步无分支发射对照](../../ptmp/firrtl-ingest/F47/tuning/stage1/model/grhsim_SimTop_tu186.cpp#L51452-L51498) · [第 2 步孤立 `if/else` 膨胀示例](../../ptmp/firrtl-ingest/F47/tuning/stage2/model/grhsim_SimTop_tu187.cpp#L570-L675)

2. **连锁微架构副作用：切块数反弹、`chunkFrame` 内存化与预测失败增加**
   - **超节点切块反弹**：十多万处单行表达式膨胀为 5 行 `if / else` 后，大量超节点重新越过行数预算，`supernode_chunks` 从第 1 步的 `3,176` 反弹至 `3,739`（`+563` 个切块函数，`+17.7%`；在第 5 步剥离对照中同样为 `3,329` vs `2,772`，多出 `+557` 个切块）。原本驻留在纯栈局部变量 `val_...` 中的中间值被迫退化回跨切块结构体 `chunkFrame.val_...`／`localFrame.val_...` 的内存读写。
   - **指令减少但 CPI 恶化**：`12,130` 组真正连续的大区域合并（如单处 34 个连续 `if` 压成 1 个 `if`）及跳过未命中臂求值使退休指令稳定减少 `3.54～3.56 G`（`−3.8%`），但新增的十多万个数据相关小分支使全机退休分支净增 **`+81～102 M`**、**分支预测失败净增 `+32～48 M` 次**，叠加 21 万个分支对 BTB 容量的稀释，流水线冲刷代价抵消了省下的简单位运算指令。 [连续大组成功合并示例](../../ptmp/firrtl-ingest/F47/tuning/stage2/model/grhsim_SimTop_tu187.cpp#L683-L754) · [第 5 步剥离对照](../../ptmp/firrtl-ingest/F47/tuning/stage5-no-mux-fusion/paired/summary.json)

3. **批间热抖动对第 2 轮单次墙钟的放大**
   - 第 2 步构建的指令数（`89.67 G`）、分支数（`9.25 G`）与预测失败（`4.14 G`）跨批完全复现，但同一构建在第 2 轮跑出 `38.185 s`（`38.93 / 37.44 s`），紧接着作为第 3 轮的 `previous` 对照时跑出 `35.105 s`（`33.97 / 36.24 s`），第 5 步剥离复测时有无该项的净差距约为 `1.5%`（墙钟区间重叠），说明正负两股效应在周期上大致相抵，第 2 轮的 `+10.86%` 同时叠加了单批频率波动。 [第 2 轮配对计数](../../ptmp/firrtl-ingest/F47/tuning/stage2/paired/summary.json) · [第 3 轮复测计数](../../ptmp/firrtl-ingest/F47/tuning/stage3/paired/summary.json)

### 2. 下一步具体修改建议

重新引入同条件 Mux 合并时，必须严守**“绝不把未能成组或总规模不足的无分支 `numeric_select` 劣化为孤立 `if / else`”**的不变量：

1. **第一阶段（零风险纯正收益）：仅合并原本已跨过 `privateMuxThreshold_` 的分支区域**
   - 保持 `analyzeMux` 原有的 `privateMuxThreshold_ = 5` 与 `guardedCount > 0` 准入条件不变（确保全图基础分支区域仍为 `68,053` 个，不新增任何一个小 `if / else`），仅将相邻且共享同一条件的既有 `if / else` 区域合并为单个条件块并缓存 `guard`。该做法只会单向减少动态分支、代码行数与 `sn_*_chunk*` 切块数，不会破坏任何无分支 `numeric_select`。
2. **第二阶段（受控提升小 Mux）：先成组核算、达标后才转分支，单节点强制回退无分支**
   - 若进一步考虑多字段宽总线的轻量同条件 `mux`（单个 `mux` 私有算子 $\le 5$），不能在全局扫描时提前入表；必须在确认一组**拓扑可合法聚拢且连续发射**的同条件 `mux` 满足 `group.size() >= K` 且组内合计受控算子/字段数超过组合阈值时，才整体发射为单个 `if (guard) { ... } else { ... }`；凡是未能成组（`group.size() == 1`，如交替穿插的 `Mux1H`）或合计规模不足的节点，一律原样发射为无分支 `numeric_select`。

## 两项修正的实现与验证

`compact-next-arrays` 以实际写入标记触发数组读者。安全原地写要求所有 Compute 读端的超节点严格早于首个写端，并且写入落在可能中断 Compute 的操作之后。Output 读端在 Commit 之后执行。其余数组使用脏行和整表写标记，按写入范围复制并唤醒读者。香山冻结分图的 3,918 个可写数组均进入无比较提交，其中 1,199 个有整表写口。香山的 DPI 调用顺序使原地写数量为 0。定向模型验证了原地写以及 DPI 中断恢复。 [数组发射统计](../../ptmp/firrtl-ingest/F47/tuning/followup-array/model/commit-stats.json) · [定向回归](../../ptmp/firrtl-ingest/F47/tuning/followup-focused-tests.log)

`fuse-private-mux-regions` 合并至少两个拓扑连续且共享条件的既有私有分支。当一组含轻量 Mux 时，组内 Mux 与可移入分支的私有算子总数须大于阈值 5。其余轻量 Mux 继续发射为 `numeric_select`。香山基础私有区域仍为 68,053 个，整机合并 2,380 组、23,525 个 Mux，其中 13,705 个是通过组准入的轻量 Mux。生成的 `} else {` 从 68,053 处减至 60,613 处。 [Mux 发射统计](../../ptmp/firrtl-ingest/F47/tuning/followup-combined/model/private-mux-stats.json)

整机两版均复现 72,349 条提交记录、35 个 UART 观测和 CoreMark 50k 终点。发射前后逐项验证了 79,440 个 Compute 超节点的编号、成员和顺序。性能采样固定在 CPU 2，每组对照交错运行两次，四项用户态硬件事件的运行比例均为 100%。 [数组版校验](../../ptmp/firrtl-ingest/F47/tuning/followup-array/correctness/comparison.json) · [合并版校验](../../ptmp/firrtl-ingest/F47/tuning/followup-combined/correctness/comparison.json)

| 同批对照 | 对照墙钟 | 修正版墙钟 | 周期变化 | 退休指令变化 | 退休分支变化 | 分支预测失败变化 | `.text` 变化 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 原四项版 → 数组修正版 | 26.600 s | 28.375 s（+6.67%） | +6.65% | +5.11% | +2.62% | +1.62% | +10.40% |
| 数组修正版 → 数组和 Mux 合并版 | 28.410 s | 28.380 s（−0.11%） | −0.07% | −1.76% | +0.30% | +0.45% | −0.10% |

数组修正版的两次墙钟为 28.39／28.36 秒，原四项版为 27.03／26.17 秒。Mux 对照中数组版为 28.45／28.37 秒，合并版为 28.36／28.40 秒，墙钟区间重叠，超节点切块数从 2,941 增至 2,943。合并版比同批 R13 的 34.515 秒少用 17.77% 的时间。两项修正沿用 F47 的显式开关。 [数组配对计数](../../ptmp/firrtl-ingest/F47/tuning/followup-array/paired/summary.json) · [Mux 配对计数](../../ptmp/firrtl-ingest/F47/tuning/followup-combined/paired/summary.json)

## 下一步优化建议：巨型超节点、数组提交分档与分派

以数组和 Mux 合并版为当前基线。它与 GSIM 的差距已从周期转到指令数上：CPI 基本持平，多出的周期几乎都来自多退休的指令。GSIM 一列取自前文基础批，与 GRH 不同批。 [当前配对计数](../../ptmp/firrtl-ingest/F47/tuning/followup-combined/paired/summary.json) · [当前符号采样](../../ptmp/firrtl-ingest/F47/tuning/followup-combined/paired/profile/summary.json)

| 指标 | GRH 当前版 | GSIM | GRH / GSIM |
| --- | ---: | ---: | ---: |
| 用户态 CPU cycles | 143.97 G | 110.02 G | 1.309× |
| 用户态 instructions | 90.69 G | 72.35 G | 1.253× |
| cycles / instruction | 1.588 | 1.521 | 1.044× |
| 用户态 branches | 6.62 G | 4.38 G | 1.513× |
| 用户态 branch misses | 2.75 G | 2.14 G | 1.284× |

### 指令落在哪里

把当前版 `samples.txt` 中的 `sn_K_chunk*` 归并回所属 `sn_K`，再与 R13 计数版的逐超节点执行次数（完整窗口 576.42 M 次）相除。分图冻结，超节点编号一致。执行次数采自 R13，数组修正后改为写入即激活，当前版的实际次数可能更高，下表的每次执行指令数是近似值。 [当前原始样本](../../ptmp/firrtl-ingest/F47/tuning/followup-combined/paired/profile/samples.txt) · [逐超节点执行次数](../../ptmp/firrtl-ingest/F47/node-activity/grh/run/supernode.tsv)

| 分类 | 超节点数 | 执行次数 | Insts (G) | Cycles (G) | 每次执行指令数 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 被切块的超节点 | 387 | 6.64 M（1.15%） | 35.93 | 37.89 | 5,411 |
| 其余有样本的超节点 | 11,322 | 569.78 M | 33.02 | 52.23 | 58 |
| Compute 分派（含 214 个内联短超节点） | — | — | 15.55 | 35.21 | 27.0（按全部执行次数摊） |
| Commit | — | — | 4.36 | 16.10 | — |

387 个被切块的超节点只占 1.15% 的执行次数，退休了全机 39.6% 的指令，单个超节点每次执行约 3 万条（`sn_7955` 27,417、`sn_59079` 29,366、`sn_11859` 37,202）。其余超节点每次执行约 58 条。GSIM 的 `subStep*` 连同分派每次执行约 94 条，缺少同口径的巨型组拆分。若这 387 个超节点的每次执行指令数减半，可少退休约 18 G 指令，与 18.3 G 的双端指令差额同量级。这是规模参照，不是预测。

### 建议一：巨型超节点按 GSIM 的 when 树形态发射

- **现状**：巨型超节点大多是带数百个常量下标写口的寄存器向量。`sn_62758` 写 ROB 的 `robEntries.uopNum`（352 项 × 3 个写口），共 19,071 行、15 个切块、2,816 处 `numeric_select`、1,056 处 `mark_row`。每个表项的三个写口各自急切算出条件和写入值，再发射三个互不相关的 `if`，靠写口顺序实现后写覆盖。GSIM 对同一数组每项发射一棵 `if / else` 嵌套，每项至多执行一次写入，未命中的分支不求值，全段约 4,900 行。全模型口径下，GRH 有 676,336 行 `numeric_select`，GSIM 生成源码中含三元选择的行只有 1,928 行。 [GRH 三写口样例](../../ptmp/firrtl-ingest/F47/tuning/followup-combined/model/grhsim_SimTop_tu190.cpp#L23667-L23686) · [GSIM 同一数组的 when 树](../../ptmp/firrtl-ingest/F39/capacity15/gsim15/gsim-compile/model/SimTop274.cpp#L33741-L33759)
- **建议**：
  1. 同一超节点内、写同一常量下标的多个写口合成一条优先级 `if / else if` 链（`writerOrder` 最大者在最前），每项只保留一次存储和一次脏标记。
  2. 只被某一写口使用的条件和数据锥移入对应分支。准入沿用 `fuse-private-mux-regions` 的不变量：未成链的单写口保持原样，不新增孤立小分支。
  3. 切块边界对齐到表项。各表项的锥互相独立，按表项切分后跨块的值只剩共享的使能与复位，`chunkFrame` 引用（当前全模型 1,093,951 行）和入口 `chunkFrame{}` 清零（`memset` 仍占 0.62 G 周期）随之缩小。发射器已知定义先于使用的字段可不做零初始化。
- **先做的测量**：GSIM 构建保留了 `-gline-tables-only`，可把 `subStep*` 的样本按源码行归到活动位测试、组体和寄存器回拷三类，并取出与上述 GRH 巨型超节点同名成员所在组的每次执行指令数。这一步决定建议一的实际上限。

### 建议二：数组提交按规模分档，修正写入即激活的回归

- **现状**：数组修正版相对四项版多退休 5.11% 指令、多用 6.65% 周期，`.text` 增加 10.40%。全部 3,918 个可写数组都走脏行跟踪，而其中 2,904 个（74.1%）不超过 16 行，3,343 个（85.3%）不超过 64 行，超过 4,096 行的只有 160 个。71,987 处 `mark_row` 中 63,990 处（88.9%）的行号是常量。每处写入都要查位图、追加行表，首次写入还向 `pending_next_copies_` 压入成员函数指针。GSIM 对同类小数组只做一次无条件的活动位写入，下一拍整表回拷。回归同时出现在写端和分派端：`sn_69995`、`sn_58732`、`sn_11856..11862` 的采样指令各增 0.13–0.42 G，Compute 分派增 1.18 G，原本基本空闲的 `compute_active_batch_2`／`_3` 各多出约 0.06 G 指令。 [行跟踪辅助结构](../../ptmp/firrtl-ingest/F47/tuning/followup-combined/model/grhsim_SimTop.hpp#L87-L132) · [数组发射统计](../../ptmp/firrtl-ingest/F47/tuning/followup-combined/model/commit-stats.json) · [数组配对计数](../../ptmp/firrtl-ingest/F47/tuning/followup-array/paired/summary.json)
- **建议**：
  1. 小数组（按总字节数设阈值，起点取 64 行或 512 字节，再做一次阈值扫描）并入第 5 步的标量提交组：写端只置所在组的脏位，提交端整表复制，取消其 `PendingArrayRows`、`copy_next_*` 和指针队列。
  2. 小数组在提交端做一次整表判等再决定是否唤醒读者。几十字节的判等只有一两条向量指令，比多唤醒一批读者便宜。这一点有意偏离 GSIM。
  3. 脏行跟踪只留给大数组。行号为常量的写口直接发射位图或运算，不走 `mark_row` 的查重分支。
  4. 用现有 node-activity 计数流程在数组修正版上重采逐超节点执行次数，把 5.11% 的指令回归拆成“多唤醒读者”和“写端变重”两部分，再决定第 2 条的判等范围。
- **核对**：四项版的 87.83 G 指令、137.45 G 周期是这一项的最低目标，另看 `sn_39458`（三个 `perfDebugInfo` 时间戳数组，1,152 处 `mark_row`，1.49 G 周期只对应 0.16 G 指令）和 `sn_62758`。

### 建议三：Compute 分派改为按置位迭代

- **现状**：分派占 35.21 G 周期、15.55 G 指令、0.81 G 次预测失败，摊到每次超节点执行约 27 条指令、61 个周期、1.4 次预测失败。批函数对每个非零活动字节固定做 8 次位测试和条件调用。平均每步约 11,500 次执行分布在 9,930 个活动字节上，折合每字节约 1.2 次，位测试大多落空。 [批内逐位派发](../../ptmp/firrtl-ingest/F47/tuning/followup-combined/model/grhsim_SimTop_tu6.cpp#L9204-L9232)
- **建议**：
  1. 先在计数版中记录每步非零活动字节数和每个非零字节的置位数，确认上面的稀疏假设。
  2. 把 8 字节合成一个 64 位活动字，用 `tzcnt` 循环取置位，经 `switch` 调用对应超节点。同一活动字内的前向激活须在循环中重新并入，保持现有求值顺序。指令数应明显下降，间接跳转的预测失败是否抵消收益要靠 A/B 判断。
  3. 普通超节点每次执行只有约 58 条指令，调用和栈帧开销占比不低。对短超节点内联阈值做一次扫描（当前只内联 214 个），以 `.text` 和 Compute 分派周期为判据，不恢复全量内联。

### 建议四：Commit 先定位再改

Commit 占 16.10 G 周期，只退休 4.36 G 指令，IPC 约 0.27，成本主要不在指令数。每步约 32 万周期对应约 8.7 万条指令。先按符号采集 L1D／L2 缺失和分支失败，区分两种来源：`committed_state_value` 与 `next_state` 分属两个结构体，同一提交组的两份值落在相距很远的缓存行；25,369 个提交组的脏字节测试是数据相关分支。若缺失占主，则把同组成员的当前值与下一拍值按组相邻排布；若分支失败占主，则按共激活关系重排组序，让同拍变脏的组相邻。 [提交块样例](../../ptmp/firrtl-ingest/F47/tuning/followup-combined/model/grhsim_SimTop_tu237.cpp#L24604-L24660)

### 建议验证顺序

沿用冻结分图、CPU 2、无 PGO、CoreMark 50k 串行交错的 A/B 口径，每次只改一个发射因素，每轮先复验提交轨迹与 UART。

1. GSIM 按行归因与数组修正版的执行次数重采。两项都只是测量，不改发射器。
2. 建议二的小数组分档，核对指令数回到四项版水平以下。
3. 建议一的同下标写口成链与分支内求值，核对 387 个切块超节点的每次执行指令数和切块数。
4. 建议一的按表项切块与 `chunkFrame` 缩减，核对 `supernode_chunk` 周期和 `memset`。
5. 建议三的置位迭代分派与内联阈值扫描，核对 Compute 分派的指令、周期和预测失败。
6. 建议四的 Commit 缺失定位，视结果决定是否改布局。

不建议在这一轮调整分图或拆分巨型超节点：分图已与 GSIM 对齐，执行次数已低于 GSIM，差距在组内代码形态上。

## 巨型超节点、数组提交分档与分派实测

本轮以关闭同条件 Mux 合并的数组修正版为对照，沿用冻结的 R13 分图、CPU 2、CoreMark 50k 和无 PGO 口径。巨型超节点指含生成切块的超节点。数组修正版静态有 549 个，原报告的 387 个为此前合并版在采样中出现的切块超节点。

### 运行时归因

GSIM 的带源码行表二进制与归档 `perf.data` 的 SHA-256 一致。按 `subStep*` 采样点所归属的生成行，活动位检查占 14.62 G 周期和 7.14 G 指令，组体占 79.35 G 周期和 57.39 G 指令，寄存器回拷占 2.95 G 周期和 2.93 G 指令。缺行号或缺少可识别语句的部分仍占 7.68 G 周期和 4.18 G 指令。逐组表按唯一层级名映射，保留一对多关系。ROB `uopNum` 对应的 GRH `sn_62758` 与 GSIM 主匹配组 72839 对齐 3,168 个节点，GSIM 该组执行 40,143 次，每次约 21,533 条采样指令。源码行归属受编译器重排和硬件采样落点影响。 [源码行归因](../../ptmp/firrtl-ingest/F47/tuning/tiered-work/gsim-lines/summary.json) · [逐组表](../../ptmp/firrtl-ingest/F47/tuning/tiered-work/gsim-lines/giant-group-pairs.tsv)

同样的 50,101 次模型步中，四项版执行 576,419,694 次 Compute 超节点，数组修正版执行 590,166,316 次（+2.38%），有 5,309 个超节点执行次数增加。在两侧都有非零指令样本和执行计数的超节点本体中，新增激活约增加 3.43 G 条采样指令，每次执行成本变化约减少 0.48 G 条。其余超节点、分派和 Commit 分别保留在原始数据中。因此该分解是可配对超节点本体的近似归因。两热点中，`sn_39458` 仍执行 50,000 次，采样指令由 0.162 G 升至 0.165 G；`sn_62758` 由 36,638 次升至 40,042 次，采样指令由 0.495 G 升至 0.656 G。 [逐节点执行次数](../../ptmp/firrtl-ingest/F47/tuning/tiered-work/activity-baseline/aligned/grh-executions.tsv) · [成本分解](../../ptmp/firrtl-ingest/F47/tuning/tiered-work/array-cost/summary.json)

数组修正版的分派首次到达某字节时，每步平均有 2,832.26 个非零字节，中位数 3,019，P95 为 4,264。每个非零字节平均有 4.157 个置位，单置位占 24.6%，全八位置位占 26.9%。报告前面的 9,930 是活动位表的字节容量。 [逐步采样](../../ptmp/firrtl-ingest/F47/tuning/tiered-work/activity-histogram/activity/compute.tsv) · [汇总](../../ptmp/firrtl-ingest/F47/tuning/tiered-work/activity-histogram/activity/summary.json)

### 发射变化

- `small-next-array-bytes` 按生成存储大小把小数组并入现有提交分组，按元素值判等后复制和唤醒读者。大数组的常量索引写直接置脏行位，动态索引写使用同一位图。512 字节档覆盖 3,401 个小数组和 517 个位图数组，生成 42,976 处常量置位。128 字节档覆盖 3,212 个小数组、704 个位图数组和两个只有整表写入的数组，生成 49,506 处常量置位。 [512 字节统计](../../ptmp/firrtl-ingest/F47/tuning/tiered-work/array-512/model/commit-stats.json) · [128 字节统计](../../ptmp/firrtl-ingest/F47/tuning/tiered-work/array-128/model/commit-stats.json)
- `prioritize-array-writers` 将语义上可合并的同一下标写口按 `writerOrder` 从高到低发射成优先级链。只有选中的写口执行存储和脏标记，私有使能与数据计算进入对应分支。香山合并 3,396 组共 8,982 个写口，19,774 个计算进入分支。`align-array-writer-chunks` 在完整表项之间切块，并对发射器能证明先写后读的局部变量省去初始化。`sn_62758` 的共享帧从 1,071 个字段降至 1,063 个，其中 1 个保留初始化。 [发射统计](../../ptmp/firrtl-ingest/F47/tuning/tiered-work/chunks/model/activation-stats.json) · [定向回归](../../ptmp/firrtl-ingest/F47/tuning/array-priority-regression-final.log)
- `sparse-compute-words` 以 64 位活动字和 `std::countr_zero` 逐位分派，保留同字前向激活和已定的求值顺序。包含可中断操作的活动字沿用字节分派。两档均覆盖 1,065 个活动字。内联阈值 24／64 行分别内联 214／302 个超节点。 [24 行统计](../../ptmp/firrtl-ingest/F47/tuning/tiered-work/dispatch-24/model/activation-stats.json) · [64 行统计](../../ptmp/firrtl-ingest/F47/tuning/tiered-work/dispatch-64/model/activation-stats.json) · [定向回归](../../ptmp/firrtl-ingest/F47/tuning/tiered-work/dispatch-test.log)

### CoreMark 50k 配对结果

每行是独立的串行交错批次，左右各运行两次。对照组和候选组的四项硬件事件运行比例均为 100%。部分批次与构建并行，跨批墙钟和周期有波动，同一二进制的退休指令数稳定复现。

| 实验 | 同批墙钟（秒） | 周期变化 | 指令变化 | 候选退休指令（G） | 记录 |
| --- | ---: | ---: | ---: | ---: | --- |
| 数组修正版 → 512 字节分档 | 40.520 → 32.115 | −20.21% | −3.87% | 88.74 | [配对](../../ptmp/firrtl-ingest/F47/tuning/tiered-work/array-512/paired/summary.json) |
| 512 → 128 字节 | 28.960 → 30.660 | +4.51% | −0.11% | 88.65 | [配对](../../ptmp/firrtl-ingest/F47/tuning/tiered-work/array-128/paired/summary.json) |
| 512 → 2,048 字节 | 27.580 → 28.515 | +2.90% | −0.32% | 88.45 | [配对](../../ptmp/firrtl-ingest/F47/tuning/tiered-work/array-2048/paired/summary.json) |
| 512 字节 → 加写口优先级链 | 30.385 → 31.495 | +3.72% | +0.09% | 88.82 | [配对](../../ptmp/firrtl-ingest/F47/tuning/tiered-work/priority/paired/summary.json) |
| 写口优先级链 → 按表项切块 | 28.460 → 29.025 | +1.34% | +0.09% | 88.90 | [配对](../../ptmp/firrtl-ingest/F47/tuning/tiered-work/chunks/paired/summary.json) |
| 按表项切块 → 64 位置位分派、24 行内联 | 27.370 → 29.265 | +7.44% | +1.06% | 89.84 | [配对](../../ptmp/firrtl-ingest/F47/tuning/tiered-work/dispatch-24/paired/summary.json) |
| 64 位置位分派内联阈值 24 → 64 行 | 32.895 → 32.575 | −0.73% | <0.01% | 89.84 | [配对](../../ptmp/firrtl-ingest/F47/tuning/tiered-work/dispatch-64/paired/summary.json) |

512 字节分档版使 Compute 执行数从 590,166,316 降到 585,683,133，收回数组修正版相对四项版新增执行的约 32.6%。三方复测中，旧四项版、数组修正版和 512 字节版的墙钟均值分别为 26.695、28.640 和 26.785 秒。512 字节版比数组修正版少用 6.48% 的时间，较旧四项版多退休 1.04% 指令。2,048 字节档多纳入 177 个小数组，退休指令为三档最低，仍高于旧四项版的 87.83 G。512 字节档在三档配对中用时最短。 [分档执行次数](../../ptmp/firrtl-ingest/F47/tuning/tiered-work/array-512-activity/activity/summary.json) · [三方复测](../../ptmp/firrtl-ingest/F47/tuning/tiered-work/array-512-repeat/summary.json)

以同批 GSIM 为对照，512 字节版为 30.780 秒和 88.74 G 指令，GSIM 为 23.125 秒和 72.35 G 指令，GRH 用时多 33.1%，退休指令多 22.7%。 [GSIM 同批对照](../../ptmp/firrtl-ingest/F47/tuning/tiered-work/array-512/gsim-pair/summary.json)

512 字节、写口优先级链和按表项切块三版各执行 585,683,133 次 Compute。取三版中出现过切块的 512 个超节点作为同一集合，三版均执行 6,340,300 次，平均每次分别为 5,094、5,166 和 5,120 条采样指令。ROB 的 `sn_62758` 由 14,266 降至 13,694 再到 13,420 条，`sn_39458` 则由 3,368 升至 3,730 再降至 3,092 条。加上按表项切块后，全模型初始化字段从 494,449 减至 455,019（−7.97%），帧引用行从 1,268,470 增至 1,268,647。把各自的采样周期份额乘以整机周期计数，估计切块函数从 34.85 G 降至 34.00 G 周期，`memset` 从 0.76 G 降至 0.54 G 周期。 [逐超节点成本](../../ptmp/firrtl-ingest/F47/tuning/tiered-work/writer-cost/giant-node-cost.tsv) · [帧和采样汇总](../../ptmp/firrtl-ingest/F47/tuning/tiered-work/writer-cost/summary.json)

64 位置位分派在 24 行档把 Compute 分派的采样指令从 15.54 G 增至 18.76 G，采样预测失败从 0.80 G 增至 0.91 G。按各自整机周期计数归一，Compute 分派周期约从 34.82 G 增至 43.83 G。结果与实测的活动字节密度一致，固定测试节省的开销被逐个取位和间接跳转抵消。内联阈值增至 64 行后，采样指令和预测失败分别为 18.85 G 和 0.915 G，`.text` 从 76,251,868 字节缩到 76,231,580 字节。 [字节分派符号采样](../../ptmp/firrtl-ingest/F47/tuning/tiered-work/chunks/paired/profile/summary.json) · [24 行采样](../../ptmp/firrtl-ingest/F47/tuning/tiered-work/dispatch-24/paired/profile/summary.json) · [64 行采样](../../ptmp/firrtl-ingest/F47/tuning/tiered-work/dispatch-64/paired/profile/summary.json)

七个整机版本均保持 79,440 个 Compute 超节点的成员及顺序，并复现 72,349 条提交记录、35 个 UART 观测和终点 `[73583, 49997, 50001, "0x8000131c"]`。发射器 CTest、163 个生成模型和 6 个 Python 流程测试通过。三个优化路径保留为显式发射选项。 [整机校验样例](../../ptmp/firrtl-ingest/F47/tuning/tiered-work/dispatch-64/correctness/comparison.json) · [发射器回归](../../ptmp/firrtl-ingest/F47/tuning/tiered-work/final-emitter-regressions.log) · [流程回归](../../ptmp/firrtl-ingest/F47/tuning/tiered-work/flow-tests.log)

### Commit 缺失

数组修正版的 Commit 符号占 16.23 G 采样周期、4.02 亿次需求数据缓存填充和 2.78 亿次分支预测失败。约 1.65 亿次需求填充来自本地 L2，另约 2.36 亿次来自本地 L2 以外。Commit 占全机 26.1% 的需求填充和 10.1% 的分支预测失败，周期份额为 11.3%。需求填充是 L1D 缺失的代理事件，两种来源的计数无法直接换算成各自的停顿周期。以当前归因保留布局，避免将分组地址布局和分组顺序混入数组与分派的对照。 [事件与二进制登记](../../ptmp/firrtl-ingest/F47/tuning/tiered-work/commit-baseline/registration.json) · [符号采样](../../ptmp/firrtl-ingest/F47/tuning/tiered-work/commit-baseline/summary.json)
