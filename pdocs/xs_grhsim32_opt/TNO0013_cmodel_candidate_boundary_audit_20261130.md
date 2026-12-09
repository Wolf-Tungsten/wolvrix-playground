# TNO0013：ROB 实验后的 CModel 选型分析

## 判断

继续分析 P25 和跨分区组合逻辑收敛是合理的。自由分区 ROB C++ 版在三条负载的八组计时中都由 P25 收尾。全图操作展开与跨值变化现已按 1,982 个 RTL 源文件扫描，P25 动态样本仍分散在多个模块。按文件重建的图差值包含 residual。RTL 与 C++ 使用自由分区，因此模块归属适合用于候选排序，因果分摊仍需固定控制实验。

本轮使用已有 node030 perf 样本和图统计，没有重新计时。样本 ELF 的 SHA-256 为 92cb8171e2b32306173371e52091a595a78320221a4f00bf0472490dce8f8241，与固定分区复测中的自由分区 ROB C++ arm 完全一致。

## P25 的关键路径

| 负载 | P25 累计分区时间 | eval 占 profile 阶段时间 | update_push 占比 |
|---|---:|---:|---:|
| CoreMark | 8.812 s | 91.0% | 8.8% |
| MicroBench | 7.924 s | 90.8% | 8.9% |
| Linux | 9.992 s | 91.7% | 8.1% |

P25 在每条负载的八组中均为最慢分区。主要时间在分区求值阶段，优先级应放在减少 eval 中的计算或关键分区工作量。

源文件归因显示，P25 上 Dispatch 约占样本的 4.5%–5.1%，LogPerfEndpoint 约占 4.8%–5.0%，ROB 约占 1.5%–1.9%，SSIT valid 读旁路约占 1.4%–2.4%，FTQ 约占 0.7%–1.0%。将写口代码块的比较和条件更新行计入对应写口后，Dispatch 与 LogPerfEndpoint 仍各约 5%。没有单一已识别模块占据 P25 大头。

按当时的写口行为分类，P25 样本仍有 27.3%–29.4% 落入 unknown，另有 34%–41% 的 worker samples 来自未映射函数或等待路径。other RTL 拆到源文件后分散在许多模块中。剖析覆盖还不够完整，单凭模块名的采样占比不宜直接换算为 walltime 收益。

P20 的 VectorDecodeChannel 样本占比约 8.1%–8.7%，高于 P25 上任一具名 RTL 模块。P20 每步总时间仍比 P25 低约 16%–21%，所以单独缩短它会先改善次关键分区。收益还取决于后续的分区负载变化。

## P25 profiler 样本二次归因

对已有的 perf 样本离线解析后，原先的“未映射函数或等待”大部分可定位到 RepCut worker 自旋等待和跨分区状态更新。抽样 ELF 哈希与 ROB 自由分区 C++ 计时版相同。定位用的 355 个生成模型翻译单元和两个 worker/update 源文件，其优化后可执行段均与实测构建逐字节相同。本次没有重新运行仿真或采集性能样本。[归因汇总](../../build/rob-route-audit-20261130/wrapper-lines/summary.json) · [函数与行级结果](../../build/rob-route-audit-20261130/wrapper-lines/resolved-profile.json) · [目标函数映射构建核验](../../build/rob-route-audit-20261130/wrapper-lines/build.json)

| 负载 | P25 样本 | worker 自旋轮询第 978 行 | P25 跨分区更新函数 | libc | libc 中 memmove 与 memcmp |
|---|---:|---:|---:|---:|---:|
| CoreMark | 25,504 | 5,922（23.2%） | 1,276（5.0%） | 1,075（4.2%） | 990（3.9%） |
| MicroBench | 24,515 | 6,575（26.8%） | 1,222（5.0%） | 1,102（4.5%） | 1,008（4.1%） |
| Linux | 28,907 | 6,181（21.4%） | 1,369（4.7%） | 1,156（4.0%） | 1,054（3.6%） |

worker loop 函数中约 96% 的样本都落在第 978 行的 stopFast 与 workFast 轮询循环。运行配置有 32 个 RepCut worker，对应 32 个分区，默认启用无限自旋等待。这部分样本消耗了主机 CPU 周期，属于仿真器等待策略，不属于 P25 的 RTL 组合逻辑。run_update_final_part_25_ 约占 4.7%–5.0%。libc 样本主要落在 __memmove_avx512_unaligned_erms 与 __memcmp_evex_movbe。现有 perf 记录没有 callchain，因此可以确认库函数本身，尚未把每次调用关联到唯一调用点。[worker 自旋策略与函数](../../build/rob-sparse-perf-20261129/parts32/cpp/initial/package/wolvi_repcut_grhsim_sim_common.cpp) · [P25 更新函数](../../build/rob-sparse-perf-20261129/parts32/cpp/initial/package/wolvi_repcut_grhsim_sim_update_0.cpp) · [状态复制帮助函数](../../build/rob-sparse-perf-20261129/parts32/cpp/initial/package/wolvi_repcut_grhsim_sim.h)

还需更正前文的归因口径。unmapped_functions_or_wait 之外，原 profile JSON 还有独立的 unknown RTL 源分类，两者合计占 P25 样本约 65%–70%。前一类现已约 92% 拆到 worker loop、跨分区更新、libc、vdso、libstdc++ 和少量未落入 ELF 符号范围的地址。原 profile JSON 中 unknown 占 P25 样本 29.2%–31.2%，最大的单个生成函数是 eval_commit_batch_355。原规则没有保留 addr2line 的内联调用栈，也没有沿生成值回溯其 IR 定义。[原始源分类](../../build/ssit-valid-array-20261130/profile/parts32-25-attribution.json) · [P25 源文件级归因](../../build/rob-route-audit-20261130/parts32-25-byfile.json)

## P25 unknown 到 IR 和 RTL 的映射

这轮复用了同一份 node030 perf 样本，没有重跑仿真或采样。P25 的 355 个生成翻译单元和两个运行时文件仍与测量 ELF 的可执行段逐字节一致。对 addr2line 启用内联栈后，运行时宽字操作可以回到生成的 C++ 调用行。再用调用行里的值编号查分区图，可以读出值的定义操作、操作输入和 RTL loc。44,982 个 C++ 值锚点全部与图内序号一致。

内联调用和图值关联后，约 7.2%–7.7% 的全部 P25 样本离开原 profile JSON 的 unknown 桶。剩余项中，约六成可以归到一个 RTL 源文件，约一成由多个 RTL 源文件共同构成，另有约三成在 P25 图中没有直接 RTL 位置。

| 负载 | P25 样本 | 初始 unknown | 内联与 IR 关联后的 unknown | 单一 RTL 文件 | 多个 RTL 文件 | 无直接 RTL loc |
|---|---:|---:|---:|---:|---:|---:|
| CoreMark | 25,504 | 7,842（30.7%） | 5,974（23.4%） | 3,719（62.3%） | 597（10.0%） | 1,658（27.8%） |
| MicroBench | 24,515 | 7,158（29.2%） | 5,404（22.0%） | 3,340（61.8%） | 609（11.3%） | 1,455（26.9%） |
| Linux | 28,907 | 9,020（31.2%） | 6,800（23.5%） | 4,168（61.3%） | 681（10.0%） | 1,951（28.7%） |

表中单一 RTL 文件、多文件和无 RTL 源文件位置的比例以 IR 关联后的 unknown 样本为分母，三个类别互斥并覆盖该桶。复核映射器时发现，在新的 `// op` 注释后，上一条注释的 `value_id` 没有清空。修复前，ICache 读口样例因此继承了前一条寄存器读的 `Region.sv:64754`，而该行实际是无关的 `perfDebugInfo_selectTime` 连线。修正后无直接 RTL loc 的比例从先前报告的 21%–22% 更正为表中 26.9%–28.7%。

唯一 RTL 文件的映射中，LogPerfEndpoint、ROB、Dispatch 和 Ifu 出现较多。CoreMark 分别有 841、666、339、140 个样本。MicroBench 分别有 742、518、311、133 个样本。Linux 分别有 828、797、397、162 个样本。这是源映射结果，不代表相同数量的指令都在执行该 RTL 的组合逻辑。

剩余项的生成代码形态进一步说明了 unknown 不是一个 RTL 模块热点。

| 生成代码形态 | CoreMark | MicroBench | Linux |
|---|---:|---:|---:|
| supernode_active、grhsim_changed 等活动调度标记 | 2,249 | 2,076 | 2,551 |
| 其他翻译后的 RTL 表达式 | 1,480 | 1,440 | 1,645 |
| 打包 RTL 数组和切片 | 862 | 658 | 1,077 |
| C++ 行号为 0 | 605 | 544 | 788 |
| 内联宽字运行时操作 | 570 | 516 | 560 |
| RepCut 输出打包 | 208 | 170 | 179 |

活动标记更新会设置 supernode_active_curr_，让状态变化后依赖该值的组合节点在下一轮重新求值。它消耗仿真器 CPU，却是事件调度工作，不应直接算成对应 RTL 模块的组合逻辑工作。数组重打包和 RepCut 打包则处理压缩状态和跨分区边界。将这两类代码关联到一个源操作，可以找到触发它的状态或信号，但不能据此断言这部分执行时间由该模块本身的逻辑计算造成。

已经有逐级可复核的映射例子。

- sched_117.cpp:425 的 grhsim_and_words_full<16> 采样先映射到内联的 runtime.hpp:1795，再回到 C++ 的 kAnd 结果 _val_14612972。沿变换后的拼接输入追踪，落到同一个 LogPerfEndpoint.sv 文件中的 16 个值来源。
- sched_39.cpp:4656 的 value_words_287_slots_[0][199] 是 repcut_out_bundle_25_to_p21 的打包。按 kConcat 输入宽度从低位累计，输出第 199 个 64 位字来自 _val_13910384，其 RTL 位置是 LogPerfEndpoint.sv 第 129506 行。
- sched_33.cpp:761 的 C++ 行紧跟 kMemoryReadPort 注释，mem 字段给出 cpu$l_soc$core_with_l2$core$frontend$inner_icache$metaArray$banks_0$tagArray$array_0_1_0$array$array_ext$Memory。该读口能落到 ICache metaArray 的具体 bank 和 tagArray 实例。最终 P25 图省略了此读口的源 loc，所以本例可以还原层级，不能声称已还原原始 RTL 行号。注释中的 kRegisterReadPort 和寄存器全路径同样能直接恢复状态读口层级。按这种注释统计，CoreMark、MicroBench、Linux 分别有 1,301、1,176、1,514 个 unknown 样本带有具体操作和状态路径。另有 70、61、89 个样本有写口操作类型和 op ID，但没有寄存器路径。三个负载最常见的具体路径都是 FTQ commitPtr 读口，各有 245、167、312 个样本。

仍有约 27%–29% 的剩余 unknown 没有直接 RTL loc。其中较大部分是 eval wrapper 的行号 0、活动标记更新，以及 RepCut 边界产生的值。trace_ir_origins.py 对 IR 变换最多向输入追溯 12 层，未把跨图边界强行归到一个模块。已有结果足以区分 RTL 计算、调度器工作、数组打包和跨分区传递，未映射部分仍保留为未知。逐行关联记录在 [unknown IR/RTL 映射](../../build/rob-route-audit-20261130/parts32-25-unknown-ir-origins.json)，原始调用行和内联栈在 [unknown 源行映射](../../build/rob-route-audit-20261130/parts32-25-unknown-operation-trace.json)。

## 全图模块级展开、通信与容量审计

对纯 RTL 与自由分区 ROB C++ 的现有 RepCut 图做了全量离线扫描，覆盖 1,982 个 RTL 源文件和一个无 RTL 源位置桶。图有 289,013 个原子、529,433 条 HGR 超边、32 个分区和六维静态工作权重。全图操作与跨值权威数直接取自 RepCut replay 日志，模块分解则按源操作行和物化分区输入重建。

| 全图指标 | 纯 RTL | ROB C++ | 变化 |
|---|---:|---:|---:|
| 原始操作 | 6,050,998 | 6,006,892 | −44,106 |
| 分区操作和 | 7,112,037 | 6,938,938 | −173,099 |
| RepCut 额外分区操作 | 1,061,039 | 932,046 | −128,993 |
| 跨分区值 | 1,323,549 | 1,240,396 | −83,153 |
| 跨分区链接 | 507 | 454 | −53 |
| 初始图超边 | 539,907 | 529,433 | −10,474 |

这里的总分区操作减少可分成原始图少 44,106 个操作和额外分区展开少 128,993 个操作。分区图 JSON 中可按源位置归属的操作净少 172,968。RepCut 权威分区操作净少 173,099，两者相差 131。分区 JSON 未逐条物化的 RepCut closure 操作分别有 74,896 个 RTL 操作和 74,765 个 C++ 操作。跨值使用扫描重建出 79,553 个净减少值，权威减少数为 83,153，尚有 3,600 个差值没有源文件归属。原始操作扫描每臂也有 48 行无法解析。脚本将这些差值留在 residual，没有摊派给具体模块。

### ROB 收敛与全图减负的来源

ROB 源文件的原始操作从 750,254 降到 712,228，分区图中带 `Rob.sv` 位置的操作从 741,757 降到 668,033。按源文件计算的分区操作增量从 −8,497 变为 −44,195，净少 35,698 个相对源图增量。原始源操作本身也少 38,026，因此 `Rob.sv` 分区图中的源操作总差为 73,724。这里的负增量表示带源位置的分区操作数低于原始图操作数，反映了模型替换后的源操作减少。

ROB 关联的重建跨值消费者边从 106,321 降至 59,942，少 46,379，约占全部重建净减少 79,553 的 58.3%。按 source-file 边计数，CtrlBlock 另少 16,107 条，Rob 和 CtrlBlock 合计占重建减少的 78.5%。这些比例是自由分区图之间的模块归属对比。C++ 替换改变全图后，RepCut 重新安排了其他模块。模块变化与图收敛相关，具体因果份额仍受分区变化影响而未被独立控制。

| RTL 源文件 | 原始操作 | RTL 分区操作 | C++ 分区操作 | 源文件增量变化 | 重建跨值边净减少 |
|---|---:|---:|---:|---:|---:|
| Rob.sv | 750,254 → 712,228 | 741,757 | 668,033 | 35,698 | 46,379 |
| BloomFilter.sv | 65,140 | 101,655 | 83,568 | 18,087 | 0 |
| Dispatch.sv | 62,690 | 85,671 | 73,572 | 12,099 | 780 |
| LoadQueueReplay.sv | 132,400 | 177,312 | 166,964 | 10,348 | 4,186 |
| IssueQueueFaluFmulFdiv_1.sv | 28,476 | 44,630 | 37,912 | 6,718 | 2,401 |
| EntriesAluMul.sv | 28,512 | 38,378 | 28,438 | 9,940 | −216 |

源文件可归属的 128,862 个增量减少中，47,366 个落在无 RTL 源位置桶，另有 131 个属于物化与权威分区计数的残差。表中前四个 RTL 源文件共 76,232 个。减负分布在 ROB、Dispatch、LoadQueueReplay、BloomFilter 及若干 issue queue 区域，模块级因果比例仍受自由重分区影响。

直接 ROB 边界证据来自旧 sink 到新 CModel 原子的投射。新原子 45417 收敛了旧分区标签 31、21、18、17 上的 984 个原子，另有 97 个模型 sink。自由分区 HGR 把它放在 P30。它的 sink-ASC 六轴权重是 `[3028, 3028, 13580, 13573, 5663, 16652]`，对应单分区容量上限比例为 3.13%、3.13%、11.80%、11.87%、3.83%、7.86%。最大占比是守护 phase1 轴上的 11.87%，7.86% 是总计算轴占比。旧固定投射把这一边界钉到 P31，并保留该分区其他原子的旧归属，出现 59 个静态轴超限。合并块自身 sink 权重不大，过载来自固定布局对周边工作重新分配的限制。

### 全模块展开与扇出扫描

模块操作统计比较原始图和 32 份物化分区图。`source_parts` 表示带该 RTL loc 的源操作在哪些分区出现。`sink_parts` 表示直接源定位状态写口的 sink ASC 所属分区。`consumer_parts` 是从源值读者重建的分区集合。六维容量按 HGR 权重计算，并排除保留的分区 0、1。sink 容量百分比是当前 sink-ASC 权重包络，尚未计入新 CModel 输出和合并输入闭包。

| 候选 | C++ 图源操作展开 | 当前分区散布 | P25 / P20 动态样本占比 | 直接 sink-ASC 容量包络 |
|---|---|---|---|---|
| Dispatch | 62,690 原始，73,572 分区，增量 10,882，1.17× | 源操作 16 区，写口 9 区，重建读者 13 区 | P25 5.56%–6.23%，P20 0.80%–0.97% | 333 个 sink ASC，最大轴 23.23% |
| VectorDecodeChannel | 132,848 原始，190,082 分区，增量 57,234，1.43× | 源操作和已知 sink 均 9 区，包含 P20 | P20 8.12%–8.70%，P25 未采到 | 当前 sink 包络覆盖 128 个已定位 root，其中 64 个是 `kSystemTask`、64 个是 `kDpicCall`，64 个目标为 `xs_assert_v2`，最大轴 36.37%。八个功能 `out_uop` 的 sink 权重仍待归属 |
| LogPerfEndpoint | 260,552 原始，269,167 分区，增量 8,615，1.03× | 源操作 30 区，写口 24 个有计算权重的区，重建读者 13 区 | P25 6.16%–6.65%，P20 1.60%–1.68% | 31,762 个 sink ASC，最大轴 378.16% |
| Rob | 712,228 原始，668,033 分区 | 源操作覆盖 32 区，写口 15 区，重建读者 27 区 | P25 3.54%–4.58% | 23,941 个 sink ASC，最大轴 659.86% |
| LoadQueueReplay | 132,400 原始，166,964 分区，增量 34,564，1.26× | 源操作 18 区，写口 12 区，重建读者 14 区 | P25 0.24%–0.31% | 9,387 个 sink ASC，最大轴 90.68% |
| FTQ | 283,229 原始，228,120 分区，分区操作少于源操作 | 源操作 27 区，写口 6 区，重建读者 9 区 | P25 0.98%–1.38%，P20 无显著样本 | 35,018 个 sink ASC，最大轴 290.47% |
| SSIT | 42,675 原始，43,282 分区，增量 607，1.01× | 源操作 25 区，写口 6 区，重建读者 6 区 | P25 0.01%–0.02% | 3,117 个 sink ASC，最大轴 50.32% |

全扫描浮现的最大物化分区展开包括 VectorDecodeChannel 的 57,234 个、LoadQueueReplay 的 34,564 个、MSHR 的 28,278 个、BloomFilter 的 18,428 个，以及多个 issue queue 模块的约 8,600–9,800 个。展开量、动态样本和 sink 容量给出的优先级各有不同。BloomFilter 的 RTL 与 ROB C++ 图之间少 18,087 个源操作增量，P20/P25 没有相应动态样本。VectorDecodeChannel 的 P20 样本最多，P20 本身比 P25 快约 16%–21%，因此适合作为总计算量候选和后续负载平衡候选。

完整 1,982 源文件表同时保留 RTL/C++ 的源操作数、分区操作数、增量、复制倍数、源操作分区、sink 分区、重建消费者分区、P20/P25 动态占比和 sink HGR 包络。表里的跨值差值有 3,600 个全局 residual，因此跨值的逐模块变化按重建值解读。

## 下一步 CModel 原型排序

### 第一优先级是 Dispatch 的 uop 选择与队列输出组

Dispatch 在 P25 的动态下界为 5.56%–6.23%，三个负载都稳定出现。它的 333 个源定位状态 sink 分散在 9 个分区，源值读者覆盖 13 个分区。聚合的 `uopSelIQ` 八个槽共 152 个 sink ASC，目前都位于 P25，最大 HGR 轴权重为 P25 单分区容量的 20.09%。单槽 19 个 sink ASC，占 1.72%–2.67%。`IQSort` 与 `IQSortValidCnt` 分别覆盖 P20、P25，占 0.50% 和 0.57%。`issueQueueCountReg` 分布在 8 个分区，占比最高 1.80%。

建议原型先收敛 `uopSelIQ` 的组合选择与写口，再按消费者分组处理 IQSort 和 issueQueueCount。这样从 P25 动态热点切入，也避免把 Dispatch 全部 333 个状态写口和所有消费者逻辑强制塞进一个调用。预期收益主要来自一次计算并复用队列选择结果，减少重复物化的组合锥和跨分区值传递。已有 RTL/C++ 图里 Dispatch 源文件展开增量差为 12,099，重建跨值边少 780。这些值描述 ROB 图变化和自由重分区时同步发生的结构变化，Dispatch CModel 自身的节省仍待原型测量。如果模型边界减少依赖触发，活动位更新也可能随之减少。这是机制推断，现有 P25 样本仍缺少按 Dispatch 活动位拆分的归因。调用输入闭包、跨分区输出来回和 valid/flush 的同拍语义仍需在后续原型逐位验证。

### 第二优先级是 LogPerfEndpoint 的小型计数器族

P25 对 LogPerfEndpoint 的动态下界为 6.16%–6.65%，但全模块有 31,762 个 sink ASC，散在 24 个有计算权重的分区，最大轴合计达到单分区容量的 3.78 倍。全模块仅有 1.03× 的源操作复制倍数，RTL/C++ 图的源文件增量差为 1,672，重建跨值边还增加 131。整模块单调用会把大量分散的状态更新聚到一处。当前 sink-root 包络显示明显的合并负载风险，实际 CModel 输入闭包仍需原型后测量。小计数器族的主要预期机制是直接计算计数器增量，并减少这组状态所触发的事件更新。整文件源操作增量差只有 1,672，重建跨值边还多 131，因此当前结构数据没有显示 LogPerfEndpoint 全模块有显著的跨分区通信收益。

较小的 `WriteBuffer` 计数器族有 1,512 个 sink ASC，位于 P7 和 P25，最大轴包络为 1.65%。P25 unknown 映射里的带状态符号采样中，该族每个负载记录 61–63 个样本，为这个低容量 pilot 提供了有限的直接动态证据。LogPerfEndpoint 全模块 6% 的样本占比仍覆盖更广的状态和操作。后续应以状态符号和对应写口逐项确认语义，再决定是否扩展到 MSHR 或 util 计数族。当前 MSHR 计数族为 5,207 个 sink ASC，分布 9 区，最大轴包络 53.31%。

VectorDecodeChannel 保留为紧随其后的总算力候选。其 57,234 个源操作增量和 P20 的 8.12%–8.70% 动态占比都高，但 P20 当前有明显时间余量。图扫描识别到的 128 个直接 sink 只有断言/DPI sink，八个 `out_uop` 功能输出还没有被 sink map 归属到消费者分区。当前 P25 关键路径路线把它列在第二优先级之后。若目标转向降低总核工作量或重新平衡分区，它会升到优先队列前列，接口应按八个输出槽分别追踪和建模。

本轮证据支持先做 Dispatch 的窄输出组，再做 LogPerf 的小计数器族。容量比例描述当前 sink ASC 权重，实际调用负载还取决于模型输入闭包、输出接口与放置结果。两个原型都应保留纯 RTL、当前 ROB C++ 和候选 CModel 三臂，使用正常重分区，并同步比较 walltime、最慢分区、分区展开和跨值指标。

## 数据

- [固定分区性能报告](./TNO0012_rob_sparse_wb_fixed_partition_20261130.md)
- [P25 源文件级归因](../../build/rob-route-audit-20261130/parts32-25-byfile.json)
- [P25 写口行为归因](../../build/rob-route-audit-20261130/parts32-25-write-attribution.json)
- [P25 unknown IR/RTL 映射](../../build/rob-route-audit-20261130/parts32-25-unknown-ir-origins.json)
- [P25 unknown 调用行和内联栈](../../build/rob-route-audit-20261130/parts32-25-unknown-operation-trace.json)
- [归因脚本与说明](../../build/rob-route-audit-20261130/README.md)
- [P25 原始 profiler 汇总](../../build/ssit-valid-array-20261130/profile/parts32-25-attribution.json)
- [分区计时与图统计](../../build/rob-fixed-partition-20261130/analysis-balanced.json)
- [全 RTL 文件分区展开与跨值统计](../../build/rob-route-audit-20261130/parts32-module-partition-audit.json)
- [全模块 sink 容量、扇出与动态采样交叉表](../../build/rob-route-audit-20261130/parts32-candidate-capacity-groups.json)
- [全图审计脚本与复现方法](../../build/rob-route-audit-20261130/README.md)
