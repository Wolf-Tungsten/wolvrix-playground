# F60 · GSIM 与 GRHSIM 的宿主指令差距

2026-12-13，R00。香山 SimTop CoreMark 50k 的同批对照中，GRHSIM 最新零样本性能配置 `gsim-byte` 的静态指令数是 GSIM 的 **2.35 倍**，动态退休指令数是 **1.83 倍**。静态分支点为 **4.71 倍**，动态退休分支为 **3.04 倍**。动态多退休的 66.229 G 指令中，分支净增 9.002 G，占 13.59%。

## 对照范围

- **GSIM**：F59 R05 仍使用的 [F49 冻结整机基准](../../ptmp/firrtl-ingest/F49/gsim/build-identity.json)，ELF SHA-256 `415468cb…bf258`。
- **GRHSIM**：[F59 R05 `gsim-byte`](F59-zero-sample-scheduling.md#86-r05-gsim-字节派发复测)，同一冻结 R02 分图，`event-two-layer`、`K=15`、无运行时画像，ELF SHA-256 `29195146…6c48`。该配置已有完整 Difftest：72,349 条提交、35 次 UART 观测和参考终点逐项一致。默认仍为 `switch`，另列其静态计数，便于区分派发方式带来的变化。

两份 ELF 均来自 F49 所冻结的 `SimTop.fir`。F60 复用前沿二进制，无需重新生成或编译，核对 F59 登记的二进制 SHA-256、F49 输入清单和各侧参考终点。[批次及完整哈希](../../ptmp/firrtl-ingest/F60/rounds/R00/perf/batch.json)

## 静态数：最终 ELF

沿用 F53 口径，用同一 GNU objdump 2.42 按地址解码所有已分配可执行节，逐条核对长度、地址和 ELF 字节。包含冷代码、静态链接代码以及对齐 NOP。条件跳转含 `jcc`、`jcxz` 家族及 `loop`；分支合计还包括无条件跳转、调用、返回及显式系统控制转移。本次三份 ELF 均没有显式系统控制转移。`cmovcc`、`setcc` 不改变控制流。[逐节结果](../../ptmp/firrtl-ingest/F60/rounds/R00/static.json)

| 静态指标 | GSIM | GRHSIM `gsim-byte` | `gsim-byte` / GSIM | GRHSIM `switch` |
| --- | ---: | ---: | ---: | ---: |
| `.text` 字节 | 48,522,281 | 114,385,600 | 2.36× | 110,110,909 |
| 全部指令 | 9,791,363 | 22,996,245 | 2.35× | 21,763,739 |
| 分支合计 | 452,350 | 2,130,612 | 4.71× | 1,831,630 |
| 条件跳转 | 332,925 | 1,432,121 | 4.30× | 932,667 |
| 无条件直接跳转 | 88,803 | 207,611 | 2.34× | 397,068 |
| 无条件间接跳转 | 248 | 205 | 0.83× | 4,714 |
| 直接调用 | 29,004 | 325,351 | 11.22× | 326,408 |
| 间接调用 | 402 | 431 | 1.07× | 431 |
| 返回 | 968 | 164,893 | 170.34× | 170,342 |
| 分支占全部指令 | 4.62% | 9.27% | 2.01× | 8.42% |

GRHSIM 多 13,204,882 条静态指令，其中分支点多 1,678,262 个。条件跳转占分支差额的 65.50%。两侧均扣掉 NOP 后，静态指令仍相差 2.33 倍。

## 动态数：CoreMark 50k 同批 PMU

Ryzen 9 9950X 固定 CPU 2，关闭 ASLR、提交跟踪和波形；同一 CoreMark 镜像和 NEMU，每侧计时一次。两次均通过各自的冻结终点和 35 字节 UART 校验，五项 PMU 事件运行比例均为 100%。终点分别为 GSIM 73,584 条 guest 指令、49,998 设计拍，GRHSIM 73,580 条、49,996 设计拍。两者均跑满同一主循环限额，统一除以 50,000 请求拍。

计数覆盖模拟器整进程用户态，包括生成模型、仿真框架与 NEMU。指令使用 `instructions:u`，总分支使用 `branches:u`，条件分支使用 `ex_ret_cond:u`，其他分支按两者之差列出。`G = 10^9`。[硬件计数与运行校验](../../ptmp/firrtl-ingest/F60/rounds/R00/perf/summary.json)

| 动态指标 | GSIM | GRHSIM `gsim-byte` | GRHSIM / GSIM |
| --- | ---: | ---: | ---: |
| 总退休指令 | 79.318 G | 145.547 G | 1.835× |
| 退休指令／拍 | 1,586,354 | 2,910,931 | 1.835× |
| 总退休分支 | 4.416 G | 13.419 G | 3.038× |
| 退休分支／拍 | 88,324 | 268,370 | 3.038× |
| 条件分支／拍 | 80,841 | 209,524 | 2.592× |
| 其他分支／拍（差值） | 7,484 | 58,846 | 7.863× |
| 分支占退休指令 | 5.57% | 9.22% | 1.656× |
| 分支失误／拍 | 37,014 | 81,230 | 2.195× |
| 分支失误／退休分支 | 41.91% | 30.27% | 0.722× |
| 宿主周期 | 167.323 G | 701.680 G | 4.194× |
| CPI | 2.110 | 4.821 | 2.285× |
| 墙钟（单次，秒） | 29.38 | 122.98 | 4.186× |

条件分支解释动态分支数差额的 71.47%。按 PMU 口径相减，全部分支净增约 18.00 万条／拍，其余指令净增约 114.45 万条／拍。分支失误量是 GSIM 的 2.19 倍，失误率却低 11.64 个百分点；只凭这些计数无法给出分支对 4.19 倍周期差距的因果贡献。

F59 的同分图配对提供了一项派发消融：`switch → gsim-byte` 后静态间接跳转少 4,509 个，但静态总指令增加 5.66%、分支点增加 16.32%；动态退休指令减少 3.51%，动态分支仍增加 12.37%。这组动态数来自 [F59 的独立配对](../../ptmp/firrtl-ingest/F59/perf/r05-gsim-byte/summary.json)。下一轮优先将 57.227 G 非分支差额按箱内计算、值与状态搬运、活动派发及其他运行时代码归因，同时记录最热条件分支与调用路径。

复测入口为 `make -f ptmp/firrtl-ingest/F60/rounds/R00/work.mk static` 和同文件的 `measure` 目标。动态复测用 `PERF` 指定 F60 内的新目录以保留现有批次。[Make 入口](../../ptmp/firrtl-ingest/F60/rounds/R00/work.mk)

## R01 · 代表模块的静态归因

R00 的 13,204,882 条整机静态指令差额中，**10,634,654 条（80.5%）落在计算和派发函数**。代表模块显示了三类增量：跨箱值要存入槽位、判变并通知读箱；切段后仍活跃的值要通过帧传递；关闭运行日志的构建仍发射了运行计数器更新。仅省略计数器的整机消融实测减少 **1,259,752 条**，占总差额的 **9.54%**。

### 同源模块对照

从 F49 冻结整机抽取 [F56 模块闭包](F56-rule-guided-partition-alignment.md#92-微观模型组怎么选)。每个模块两边使用同一份带独立顶层 `UInt<1>` 复位声明的 FIRRTL，校验 SHA-256。GSIM 用 F49 冻结工具，容量 15，GRHSIM 用 F59 R05 发码器和零样本 `event-two-layer` 配置，`K=15`，`gsim-byte`。独立 GSIM 数组端口按既有脚本修正。两侧用 Clang 22.1.2、`-O3 -march=native -fno-strict-aliasing`，保留源码行表。分别把生成模型对象合并为可重定位 ELF，按可执行节数机器指令，包括模型端口、初始化和诊断代码，不链接测试台。五组 GRHSIM 的 event、local、shape 校验均无违例。独立端口和上游读写关系不同，因此样本用来确认机制，比例不外推整机。

| 模块 | GSIM 指令 | GRHSIM 指令 | 指令比 | GSIM → GRHSIM 分支点 | GRHSIM 省略计数器后净减 |
| --- | ---: | ---: | ---: | ---: | ---: |
| RAT | 63,529 | 117,045 | 1.84× | 3,957 → 11,069 | 2,087 |
| 浮点数据路径 | 70,828 | 123,707 | 1.75× | 8,122 → 11,066 | 2,912 |
| StoreQueue | 857,483 | 841,785 | 0.98× | 26,232 → 76,771 | 43,016 |
| ROB | 989,048 | 1,726,948 | 1.75× | 51,578 → 112,903 | 30,923 |
| LogPerfEndpoint | 1,246,785 | 2,454,466 | 1.97× | 78,109 → 400,102 | 334,036 |

[逐模块对象身份、分图和机器码分类](../../ptmp/firrtl-ingest/F60/rounds/R01/modules.json)

- **RAT：跨箱槽、判变和通知。** 发码报告的箱数只从 489 到 554，计算和派发指令却从 58,656 到 96,413。按 GRHSIM 的源码行表，计算族有 7,155 条指令落到边界发布行、9,263 条落到通知行。`compute_node_15` 的三个值写入槽 99、100、101，分别比较旧值，再把变更掩码并入两个活动字。反汇编能看到 `cmp`、存槽和合并掩码，即使判变未变成条件跳转，仍有指令成本。GSIM 也发射 `activeFlags` 通知；该计数用于定位 GRHSIM 的开销，不能全部当成两侧净差额。[源代码](../../ptmp/firrtl-ingest/F60/rounds/R01/modules/rat/grhsim/model/grhsim_RenameTableWrapper_tu1.cpp#L15) · [机器码](../../ptmp/firrtl-ingest/F60/rounds/R01/rat-node15.asm)
- **ROB：跨段活跃值。** GRHSIM 的 51 个分段箱产生 398 个叶段和 26,940 个帧槽；分段函数本身有 997,113 条静态指令。按行表，约 58.1 万条指令落到访问 `frame.grh_*` 的语句，占 GRHSIM 计算族 37.4%。例如一段多路选择反复从帧里取条件和数据槽，再对选中的值执行按位或。该行归因包含选择等算术，不能把 58.1 万条全部换算成可省的内存指令。[ROB 跨段读](../../ptmp/firrtl-ingest/F60/rounds/R01/modules/rob/grhsim/model/grhsim_Rob_tu224.cpp#L6078)
- **LogPerfEndpoint：写口语义展开和运行统计。** 按同名 `ftq2icache_fireSum` 追踪同一 64 位计数器。GSIM 生成 `$NEXT`、提交和判变；GRHSIM 为清零、累加、复位分别保留带使能的旧值比较和写回。Clang 已把源码的 `_BitInt(65)` 拼接和截断消成低 64 位 `add`，但写回路径仍有判变、置位，且 `++perf_.touched*` 落成了 `vmovdqu`／`vpsubq` 等读、加、写指令。省略计数器减少本模块 334,036 条，占其相对 GSIM 差额的 27.7%。[FIRRTL](../../ptmp/firrtl-ingest/F56/micro/logEndpoint/LogPerfEndpoint_gsim_resolved.fir#L112891) · [GSIM 写回](../../ptmp/firrtl-ingest/F60/rounds/R01/modules/logEndpoint/gsim/model/LogPerfEndpoint5.cpp#L95739) · [GRHSIM 写回](../../ptmp/firrtl-ingest/F60/rounds/R01/modules/logEndpoint/grhsim/model/grhsim_LogPerfEndpoint_tu597.cpp#L633) · [机器码](../../ptmp/firrtl-ingest/F60/rounds/R01/logperf-fireSum-grhsim.asm)
- **两个反例说明箱数和分支不能替代总指令数。** 浮点数据路径的箱数从 989 减到 771，指令仍多 52,879 条；其中计算族多 16,140 条，GRHSIM 另有 13,254 条初始化／转储和 31,189 条端口指令。StoreQueue 的箱数从 1,481 到 4,416、分支为 2.93 倍，但计算族从 829,136 减到 606,459 条，所以即使 GRHSIM 多了端口和转储代码，总量仍少 15,698 条。

### RAT 的选择、判变和旧值读取

- **选择表达式。** 同一个 `x5` 的优先选择及保留旧值路径，GSIM 生成掩码 `&`／`|`，GRHSIM 生成多处 `?:`。先记录 C++ 形态差异，机器码分支需逐处核对。[GSIM 选择](../../ptmp/firrtl-ingest/F60/rounds/R01/modules/rat/gsim/model/RenameTableWrapper0.cpp#L56733) · [GRHSIM 选择](../../ptmp/firrtl-ingest/F60/rounds/R01/modules/rat/grhsim/model/grhsim_RenameTableWrapper_tu7.cpp#L3467)
- **数组类型的判变策略。** GSIM 算完 32 项 `$NEXT` 后直接激活提交箱 64；箱 64 运行时复制整表，并直接置其数组读者的活动位，无逐项或整表的新旧比较。GRHSIM 先在跨箱候选表发布时比较候选数组，之后写状态时又逐项比较候选值与当前表；整条写路径有任一项变化才通知。这是数组处理的差异，不推广到标量。[GSIM 激活提交箱](../../ptmp/firrtl-ingest/F60/rounds/R01/modules/rat/gsim/model/RenameTableWrapper0.cpp#L56846) · [GSIM 提交并唤醒](../../ptmp/firrtl-ingest/F60/rounds/R01/modules/rat/gsim/model/RenameTableWrapper0.cpp#L9926) · [GRHSIM 候选发布](../../ptmp/firrtl-ingest/F60/rounds/R01/modules/rat/grhsim/model/grhsim_RenameTableWrapper_tu7.cpp#L4484) · [GRHSIM 状态写回](../../ptmp/firrtl-ingest/F60/rounds/R01/modules/rat/grhsim/model/grhsim_RenameTableWrapper_tu13.cpp#L4984)
- **旧值来源。** GSIM 无命中时直接取 `spec_table[5]`。GRHSIM 在 357 号箱取真实状态 `grh_state_0[0][5]`，与原槽内容比较、更新 `grh_storage_0[2103]`，再用变更掩码通知读箱。359 号箱的保留旧值分支读取该槽。两侧读的是同一个逻辑旧值，GRHSIM 的发码多出一层跨箱传递。[GRHSIM 发布旧值槽](../../ptmp/firrtl-ingest/F60/rounds/R01/modules/rat/grhsim/model/grhsim_RenameTableWrapper_tu7.cpp#L2146) · [读槽](../../ptmp/firrtl-ingest/F60/rounds/R01/modules/rat/grhsim/model/grhsim_RenameTableWrapper_tu7.cpp#L3484)

冻结分图检查点确认：357 号箱发布的 `x0`–`x14` 旧值共 15 个，每个都由 359 号箱（算下一拍的表）和 387 号箱（保存快照）读取。三箱都是同一时钟上升沿；357、359 分别用满 15 个语义根，387 用 1 个。按当前容量不能直接把 357、359 整箱合并。即使只内化其中一个读者，另一条跨箱读取也会保留旧值槽。这里确认的是分图与状态读取的局部性机会。缩减发布要同时处理两类读者，或在能证明读到同一版本旧状态时，让读者直接读取状态。尚未验证重分箱或本地读取的净收益。[分箱检查点核对](../../ptmp/firrtl-ingest/F60/rounds/R02-rat/old-slot-audit.json) · [快照读槽](../../ptmp/firrtl-ingest/F60/rounds/R01/modules/rat/grhsim/model/grhsim_RenameTableWrapper_tu13.cpp#L4820)

分箱前的差异出在读的表示和共享。GSIM 的 Node 588 中，`spec_table[5]` 是 mux 的 `OP_EMPTY` 引用，带一个 `OP_INDEX_INT(5)` 下标；快照代码也直接从同一状态数组读取。GRHSIM 导入后有两条独立的 8 位 `registerReadArrayPort`，分别源于 FIRRTL 第 693 行的保留旧值分支与第 413 行起的快照拼接。第一轮 `simplify-fold` 后仍各有一条读；紧接着 `simplify-share` 将其合并，留下一个同时供 mux 和快照拼接读取的值。分第一层语义节点时，两个读者的归属不同，共享读不能被吸收进其中任一读者，因而独立成根；当前第二层分箱将三个根放到不同箱，才产生旧值槽。独立的读操作本身不必跨箱；如果同属一个读者，第一层也能吸收状态读。[GSIM 原生表达式树](../../ptmp/firrtl-ingest/F56/diagnostics/semantic-first-layer/gsim-rat/trees/RenameTableWrapper_0RemoveDeadNodes3.json) · [逐 pass 读者追踪](../../ptmp/firrtl-ingest/F60/rounds/R02-rat/read-share/stages.json) · [语义节点规则](../../wolvrix/lib/transform/grhsim-partition/event-semantic-nodes.cpp#L32)

### 整机复核与可分离增量

按冻结 ELF 的函数地址范围归类，仍逐条核对解码和 ELF 字节，复现 R00 总数。GSIM `step`／`subStep` 里合在一起的计算、派发和状态更新共 9,715,237 条，GRHSIM 对应的计算族为 20,349,891 条：计算箱 11,542,007、分段函数 3,292,171、派发函数 5,515,713。GRHSIM 批派发中也内联箱体，因此 5,515,713 条是函数归属，不能全部当成纯派发开销。初始化与状态转储函数为 GSIM 48,211 条、GRHSIM 2,266,864 条，净差 2,218,653 条。计算族归属与下列消融减量有重叠。[整机符号计数](../../ptmp/firrtl-ingest/F60/rounds/R01/whole.json)

固定 R05 分图检查点，仅加 `GRHSIM_EVENT_ELIDE_PERF_COUNTERS=1` 重发码并冷编译。原版虽用 `-DWOLVRIX_GRHSIM_PERF=0` 编译，生成代码仍有 278,261 个箱执行计数自增、313,023 个写次数自增和 225,298 个标量状态变更自增。消融版移除这些更新；分图、箱数和通知计划一致。发码切段随代码缩短从 1,506 到 1,504 个叶段，帧槽少 1 个。以下是该发码开关的 ELF 净效应，包含这点切段和代码布局变化。[分段差异](../../ptmp/firrtl-ingest/F60/rounds/R01/whole-elide/segment-differences.json) · [消融 ELF 计数](../../ptmp/firrtl-ingest/F60/rounds/R01/whole-elide.json)

| 整机 GRHSIM | F59 R05 原版 | 省略运行统计 | 净减 |
| --- | ---: | ---: | ---: |
| 静态指令 | 22,996,245 | 21,736,493 | 1,259,752（5.48%） |
| 静态分支 | 2,130,612 | 2,128,010 | 2,602（0.12%） |
| 静态指令／GSIM | 2.349× | 2.220× | — |

后续先验证无统计构建的整机正确性与动态指令，再把 ROB 帧传递和 RAT 式跨箱发布分别做固定分图消融。静态体积若另有独立目标，可单测状态转储的代码体积；初始化需保留其行为。R01 未用消融版重跑 CoreMark 性能。模块与整机复现目标见 [R01 Make 入口](../../ptmp/firrtl-ingest/F60/rounds/R01/work.mk)。

## R03 错拍定位与修复

R03 的第一版读口实验在提交 14,230 看到 6 拍延迟。逐拍对照把真正的错误定位到了 StoreQueue 的向量部分匹配 CAM，而不是寄存器更新本身：第 20,248 拍，两版查询地址都是 `0x80003ad0`，StoreQueue 第 48 项都是 `0x80003960`。两地址的 cache line 不同，因此 `vaddrModule.forwardMmask[2][48]` 必须为 0；候选机器码却把它算成了 1。错误位进入 `needForward` 后，在第 20,309 拍置位 16 个字节通道的 `needCheck0Reg`，之后让 LoadUnit_2 选错转发项，`ld` 从第 20,315 拍推迟到第 20,321 拍。

根因是 56 个一位比较结果平铺为一个 `concat`。Clang 22.1.2 在 `-O3 -march=native` 下把长位运算序列做 SLP 向量化，生成了错误的比较掩码。单独抽出同一个 StoreQueue 计算箱，以逐项 C++ 比较作参考，10,113 组定向与随机输入中，原机器码有 1,059 组不匹配；关闭 SLP 向量化或使用 `-O0` 时全部匹配。

修复对 33–64 位、实参数均为一位的无形状 `Logic concat` 分组：每最多 16 个比较位先在较窄的无符号暂存值中组装，再按偏移合并。`native-wide-concat` 回归增加了 64 个独立等值比较及 33、48、56、64 位输出；R04 的 47 个完整生成模型对照通过。RAT 三项仍能合用：静态指令从 117,045 降至 114,634（−2.06%），静态分支从 11,069 降至 8,500（−23.21%）。[逐拍探针与 10,113 组回放](../../ptmp/firrtl-ingest/F60/rounds/R04) · [新增拼接回归通过记录](../../ptmp/firrtl-ingest/F60/rounds/R04/emit-reference.log)

修复版 SimTop 完整通过 NEMU Difftest：提交 72,349 条、UART 观测 35 条，终点 `[73580, 49996, 50001, "0x80001312"]`。相对 F59 R05 `gsim-byte`，静态指令从 22,996,245 降至 22,796,792（−0.87%），静态分支从 2,130,612 降至 1,977,529（−7.18%）。同一 CPU 2、ASLR 关闭、无跟踪的单次配对中，候选墙钟 123.02 秒，基线 125.01 秒；退休指令反而增加 4.32%，退休分支减少 0.17%。[整机轨迹](../../ptmp/firrtl-ingest/F60/rounds/R04/simtop/gsim-byte-k15/trace/correctness-comparison.json) · [整机静态计数](../../ptmp/firrtl-ingest/F60/rounds/R04/simtop-static.json) · [动态配对记录](../../ptmp/firrtl-ingest/F60/rounds/R04/perf/summary.json)

状态读优化也保留：全图化简不合并独立 `registerReadArrayPort` 定义；分箱可在下标为合法常量、结果为不超过 64 位单叶等受限条件下复制读口，并重建读旧值先于同状态写的顺序。RAT 的 `spec_table[5]` 因此由更新和快照各自在自己的箱读取，不需要跨箱旧值槽。R04 的 simplify、partition、partition interpreter 三项 CTest 及规则表检查全部通过。[修复版 RAT 读口归属](../../ptmp/firrtl-ingest/F60/rounds/R04/rat/old-slot.json) · [完整测试日志](../../ptmp/firrtl-ingest/F60/rounds/R04/test.log) · [规则检查](../../ptmp/firrtl-ingest/F60/rounds/R04/rules.log)

## R05 · 读口共享修复、窄叶选择提示、默认省略统计与表驱动转储

R04 的 `+4.32%`（`+6.288 G`）动态退休指令回退拆分为两项根因：一是全图 `shareGraph` 跳过所有 `registerReadArrayPort` 后，动态索引读、宽数组读及其下游纯计算失去 CSE（整机多退休约 `3.315 G` 条指令、多 `424 M` 分支）；二是 `scalarSelect` 对全部 `≤64` 位标量 `mux` 无条件发射位掩码并重复展开条件表达式（冻结分图多退休 `2.973 G` 条指令）。本轮同时将 R01 定位的两项冗余转正，完成四项收敛：

1. **恢复数组读全图 CSE + Stage-2 二读定址优先本地化（S-13、P-06）**：`shareGraph` 恢复 `registerReadArrayPort`（常量/动态下标、宽读及下游纯运算）全图共享；`splitEventWriteData` 在同一 `0.01` 预算内优先扫描恰有两处使用的 `≤64` 位界内常量单叶数组读，允许同门控事件的写数据与纯读者各自本地化读口并跳过编译期常量轴的跨箱输入误判。`RAT` 全部 232 处 `spec_table` 定址读仍保持 **0 个跨箱旧值槽**，`ROB` 超节点数从 17,735 降至 11,999（−32.34%）。
2. **窄叶标量 `mux` 单次求值提示（E-12）**：仅当条件、两臂与结果均为 `≤64` 位无形状二态 `Logic` 且使用缓存变量或直接存储槽时发射 `__builtin_unpredictable(test) ? yes : no`，条件只求值一次；投影与复杂表达式恢复普通 `?:`，保留连续无掩码多叶数组写 `memcmp`/`memmove` 与 `BitGroups`。在 F54 ROB 20,050 拍动态回放中，相对全局位掩码减少 `803.45 M`（−5.59%）动态退休指令，且五模块静态指令较纯 `?:` 再少 `59,265` 条、分支少 `34,152` 个。
3. **非统计构建默认省略 `perf_` 计数器（P-25、E-09）**：未开启 `dynamicCounts` 且未显式请求 `elide=0` 或 `WOLVRIX_GRHSIM_PERF=1` 时默认省略运行期 `perf_` 自增，7 组开关矩阵测试全部通过。
4. **表驱动 `dumpState`（P-23、E-21）**：以静态 `DumpField[]` 描述符表和 `DumpPool[]` 类型池回调替代逐声明展开的 `dump`/`dumpArray` 分批函数，`grhsim-state-dump-test` 与新旧实现逐字节比对（SHA-256 `3bd6f01b…fedbe`）完全一致。SimTop 的 `init_dump` 静态指令从 `2,268,045` 降至 `91,962`（**−95.95%**，净减 `2,176,083` 条）。

### 五模块与 ROB 20,050 拍动态对照

| 模块 | GSIM 静态指令 | R01 静态指令 | R05 静态指令 | R05 / GSIM | R05 相对 R01 | R01 → R05 静态分支 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| RAT | 63,529 | 117,045 | 102,520 | 1.61× | −12.41% | 11,069 → 8,303（−24.99%） |
| DataPath_1 | 70,828 | 123,707 | 110,436 | 1.56× | −10.73% | 11,066 → 9,210（−16.77%） |
| StoreQueue | 857,483 | 841,785 | 610,901 | **0.71×** | −27.43% | 76,771 → 58,733（−23.50%） |
| ROB | 989,048 | 1,726,948 | 1,613,433 | 1.63× | −6.57% | 112,903 → 107,717（−4.59%） |
| LogPerfEndpoint | 1,246,785 | 2,454,466 | 1,592,064 | 1.28× | −35.14% | 400,102 → 332,522（−16.89%） |
| **五模块合计** | **3,227,673** | **5,263,951** | **4,029,354** | **1.25×** | **−23.45%** | **611,911 → 516,485（−15.59%）** |

F54 ROB 20,050 拍（比较 20,049 拍零差异，CPU 2 关闭 ASLR 三轮中位数）：R04 `old` → R05 `leaf` 动态退休指令 `14.329 G → 13.557 G`（−5.38%），动态分支 `647.79 M → 599.55 M`（−7.45%），宿主周期 `14.940 G → 13.924 G`（−6.81%），循环墙钟 `2.631 s → 2.452 s`（−6.77%）。

### SimTop 整机静态与 CoreMark 50k 同批配对 PMU

从 `F49/inputs/event-sources.json` 生成 SimTop 耗时 `368.48 s`（峰值 `72.78 GiB`），event/local/shape 八项校验全 0，28 路冷编译 `72.64 s`；NEMU Difftest 完整匹配 72,349 条提交、35 条 UART 观测与终点 `[73580, 49996, 50001, "0x80001312"]`。CPU 2、关闭 ASLR、16 GiB cgroup 单次同批配对（整机共运行 3 次，5 项 PMU 覆盖率均 100%）：

| 整机指标 | GSIM（R00 参照） | F59-R05（同批基线） | F60-R04（上轮） | **F60-R05** | R05 相对 F59-R05 | R05 / GSIM |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 可执行节字节 | 48,524,697 | 114,388,352 | 112,682,531 | **90,716,925** | **−20.69%** | 1.870× |
| 静态全部指令 | 9,791,363 | 22,996,245 | 22,796,792 | **18,943,342** | **−17.62%（−4.053 M）** | **1.935×** |
| — `init_dump` | 48,211 | 2,266,864 | 2,268,045 | **91,962** | **−95.94%（−2.175 M）** | 1.907× |
| — 计算三族合计 | 9,715,237 | 20,349,891 | 20,114,341 | **18,471,188** | **−9.23%（−1.879 M）** | 1.901× |
| 静态分支合计 | 452,350 | 2,130,612 | 1,977,529 | **1,811,200** | **−14.99%（−319.4 k）** | 4.004× |
| 动态退休指令 | 79.318 G | 145.547 G | 151.835 G | **140.560 G** | **−3.43%（较 R04 −7.43%）** | **1.772×** |
| 动态退休分支 | 4.416 G | 13.419 G | 13.395 G | **12.991 G** | **−3.19%** | 2.942× |
| 条件分支／拍 | 80,841 | 209,525 | 206,195 | **200,749** | **−4.19%** | 2.483× |
| 其他分支／拍 | 7,484 | 58,846 | 61,710 | **59,067** | +0.38% | 7.892× |
| 宿主周期 | 167.323 G | 702.007 G | 699.876 G | **617.617 G** | **−12.02%** | 3.691× |
| CPI | 2.110 | 4.823 | 4.609 | **4.394** | **−8.90%** | 2.082× |
| **CoreMark 50k 墙钟（秒）** | **29.38** | **123.24** | 123.02 | **108.38** | **−12.06%（−14.86 s）** | **3.689×** |

复现与审计记录见 [R05 实测报告](../../ptmp/firrtl-ingest/F60/rounds/R05/codex-summary.md) · [R05 Make 入口](../../ptmp/firrtl-ingest/F60/rounds/R05/work.mk) · [整机静态归属](../../ptmp/firrtl-ingest/F60/rounds/R05/whole.json) · [同批 PMU](../../ptmp/firrtl-ingest/F60/rounds/R05/perf/summary.json)。下一轮（R06）主攻 `gsim-byte` 扫描快速跳过与无逃逸派发、超节点受限内联与同单元就近布局（消除每拍 `5.91` 万次非条件分支与跨 90 MB 远跳取指停顿）及同字通知编译期特化。
