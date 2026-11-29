# F41 · GRHSIM 运行时分支优化

F41 的首要目标是缩短香山 CoreMark 50k 的实际运行时间，同时使整机退休分支数与同机 GSIM 持平，并保持 GRHSIM 的 `Event → Compute → Commit` 定点轮次。**F41 的整机性能基准和候选验收统一使用无 PGO 构建，GRHSIM 和 GSIM 两侧都关闭 PGO。** 整机以无并行编译的配对主机耗时决定候选取舍，并用 CPU 周期交叉核验。退休分支、预测失败、退休指令和代码体积用于解释结果。

已有的无 PGO 同批次复测中，容量 64 的 GRHSIM 正式日志参数下沉版使用独立超节点函数，平均 **36.16 秒**。容量 15 的 GSIM 平均 **22.37 秒**，耗时比为 **1.62 倍**。两侧平均退休分支分别为 8.239G 和 4.470G。 [同批次逐次硬件计数](../../ptmp/firrtl-ingest/F41/r04/capacity/paired-native-capacities.log)

同一配置另做了一批无 PGO 缓存计数，GRHSIM 平均 **36.30 秒**，GSIM **21.37 秒**，耗时比为 **1.70 倍**。独立采样中，GRHSIM 的 Compute 和 Commit 分别占 50.80% 和 47.75% 的用户态 CPU 周期，Commit 占 66.58% 的分支预测失败。 [第 13 轮](#第-13-轮--无-pgo-基准的分阶段归因)

F41 按用户要求在第 16 轮收尾。保留容量 64、独立超节点函数和完整 Commit 脏位提示作为性能对照。该配置与 GSIM 容量 15 的最新无 PGO 同批结果为 **34.36 秒对 21.31 秒**，耗时比为 **1.61 倍**，退休分支为 8.409G 对 4.470G。第 15 轮缩小提示范围和第 16 轮嵌套 mux 下沉均归档。 [第 14 轮同批对照](#第-14-轮--收尾与-gsim-同批对照) · [第 15 轮](#第-15-轮--缩小-commit-脏位提示范围) · [第 16 轮](#第-16-轮--嵌套私有-mux-下沉)

### 近期无 PGO 配对结果

| CoreMark 50k 实验 | 对照均值（秒） | 候选均值（秒） | 耗时变化 | 记录 |
| --- | ---: | ---: | ---: | --- |
| 独立超节点函数，容量 15 调到 64 | 41.78 | 37.98 | −9.1% | [第 4 轮](#第-4-轮--compute-分区容量对照) |
| 容量 64，正式日志参数下沉 | 37.73 | 35.98 | −4.6% | [第 6 轮](#第-6-轮--正式发射器的日志参数下沉) |
| 容量 64，ROB RAB 候选值移入 `isCommit` 守卫 | 36.30 | 35.90 | −1.1% | [第 7 轮](#第-7-轮--rob-rab-候选值按-iscommit-求值) |
| 容量 64，守卫内联，1,024 行函数预算 | 36.32 | 42.23 | +16.3% | [第 10 轮](#第-10-轮--容量-64-的整机发射器内联) |
| 容量 64，守卫内联，约 8 MiB 分段 | 36.63 | 43.95 | +20.0% | [第 11 轮](#第-11-轮--按-gsim-的源码体积切分-compute) |
| 容量 15，守卫内联，约 8 MiB 分段 | 40.95 | 66.58 | +62.6% | [第 12 轮](#第-12-轮--容量-15-的-8-mib-分段内联) |
| 容量 64，分段内联加 64 位 pending 预检 | 43.42 | 39.41 | −9.2% | [第 14 轮](#第-14-轮--分段内联恢复-64-位-pending-预检) |
| 容量 64，原生发射分段内联 pending 预检 | 44.94 | 39.66 | −11.7% | [第 14 轮](#第-14-轮--分段内联恢复-64-位-pending-预检) |
| 容量 64，影子 Commit 脏位提示 | 36.32 | 34.58 | −4.8% | [第 14 轮](#第-14-轮--影子-commit-脏位提示) |
| 容量 64，原生发射影子 Commit 脏位提示 | 36.67 | 34.92 | −4.8% | [第 14 轮原生复测](#第-14-轮--原生发射影子-commit-脏位提示) |
| 容量 64，Commit 脏位提示仅用于 0 号块和派发器 | 34.905 | 35.229 | +0.9% | [第 15 轮](#第-15-轮--缩小-commit-脏位提示范围) |
| 容量 64，嵌套私有 mux 下沉 | 34.322 | 36.019 | +4.95% | [第 16 轮](#第-16-轮--嵌套私有-mux-下沉) |

各行以各自同批次的对照计算变化。容量 64 的两组内联实验均启用日志参数下沉，容量 15 的分段实验使用第 4 轮配置。第 7 至 9 轮记录了 LLVM PGO、x86 后端选项及掩码派发的实验结果。 [PGO 配对](#第-7-轮--llvm-pgo) · [掩码派发](#第-8-轮--容量-64-compute-派发掩码普查) · [编译选项](#第-8-轮--pgo-选择指令的-x86-降低) · [两端 PGO](#第-9-轮--gsim-也启用-llvm-pgo)

## 1. 起点与首轮靶点

沿用 F40 的香山 CoreMark 50k。GRHSIM 开启影子 Commit 和静态索引读口过滤，关闭发射器 SuperNode 内联，非计数构建使用 Clang `-O3 -march=native -fno-strict-aliasing`。GSIM 用容量 15 的非 PGO 对照。两端启用 NEMU difftest，均到 50,001 个模拟器周期，分别提交 73,580 和 73,584 条客体指令。F40 的 GSIM 采样中，96.71% 的退休分支在 `subStep`，其中包含调度、计算和状态更新，函数级采样只给出整体归属。 [F40 复测](F40-generated-cpp-performance-review.md#718-块内派发和写后标脏的实现与复测) · [GSIM 采样](../../ptmp/firrtl-ingest/F40/commit-branches/gsim-compare/gsim-branch-phases.tsv) · [GSIM 运行日志](../../ptmp/firrtl-ingest/F40/commit-branches/gsim-compare/gsim-sample.log)

| F40 配置 | 退休分支 (G) | 预测失败 (G) | CPU 周期 (G) | 耗时（秒） |
| --- | ---: | ---: | ---: | ---: |
| 读口过滤基线 | 22.805 | 6.663 | 314.770 | 61.730 |
| 只开稀疏派发 | 22.461 | 6.366 | 293.621 | 57.877 |
| 只改 sibling 标脏 | 14.755 | 6.649 | 303.770 | 60.022 |
| 两项合并 | 14.411 | 6.355 | 302.462 | 59.301 |
| GSIM | 4.472 | 2.163 | 105.875 | 20.985 |

按静态写入地址和已知读索引过滤唤醒的配对中，Compute 超节点执行减少 4.52%，Commit 块调用减少 9.18%，写口体执行只减少 0.47%，实际标量变化次数一致。主机耗时从 61.637 秒变为 61.720 秒。这组数据把读口误唤醒从本负载的 Commit 优先优化项中排除。 [读口过滤对照](F40-generated-cpp-performance-review.md#715-静态数组写入的读口唤醒)

最初的 5.10 倍退休分支差距对应 F40 的读口过滤版。该版采样权重中，36.24% 的退休分支在 Commit 块体，34.75% 在 sibling 标脏辅助函数，合计约 16.2G。块体还占全机 62.46% 的预测失败，IBS 样本中影子脏位检查占块体预测失败的 55.15%。容量 64 的 F41 基准中，影子 Commit 的 `enable_word_probes` 和 `bitmapped_writers` 均为零，块内仍有共享写使能和状态差异检查。 [F40 分支归因与生成代码](F40-generated-cpp-performance-review.md#716-下一项验证commit-块内逐位检查影子脏位) · [当前 Commit 发射统计](../../ptmp/firrtl-ingest/F41/r04/capacity/capacity64-native-guard-write/model/commit-stats.json)

首轮保留两条 GRHSIM 对照。用合并版定位降低分支后的剩余成本，并与相同开关的单项派发候选做因果对照。首轮性能基线为只开稀疏派发的 57.877 秒。候选通过局部筛选后，优先和最快配置做整机对照。若发现与 sibling 标脏开关有交互，再测两种开关组合。合并版的 Commit 块体仍有约 6.93G 退休分支，约 4.93G 在 0 号之外。块体约占全机 60.7% 的预测失败。 [分阶段折算](../../ptmp/firrtl-ingest/F40/commit-branches/gsim-compare/normalized-phases.tsv)

首轮从合并版的 **453、3、456、567 号块**选样，这四块合计约占全机 33% 的预测失败采样权重。先查 453 与 3，另用 0 号已优化字作对照。按实际二进制把 PC 对到汇编、生成 C++ 和状态路径，分别标注字级探测、影子位测试、写口使能、索引守卫、新旧值判断及调用返回。453 号可从 1569、1570 号字的 `logEndpoint` 复位写入入手，3 号可从 611 号字的 ROB `isRVC` 和 652 号字的 `crossFtqCommit` 写入入手。实际抽取窗口按目标分支的动态频率确定。块号、脏字索引和 PC 随发射结果变化，跨候选使用事件、优先级、状态路径和写口来源重新配对。 [合并版采样](../../ptmp/firrtl-ingest/F40/commit-branches/combined-sample.data) · [453 号生成代码](../../ptmp/firrtl-ingest/F40/commit-branches/combined/model/grhsim_SimTop_tu284.cpp#L31666) · [3 号 ROB 写口](../../ptmp/firrtl-ingest/F40/commit-branches/combined/model/grhsim_SimTop_tu278.cpp#L23672) · [3 号 `crossFtqCommit` 写口](../../ptmp/firrtl-ingest/F40/commit-branches/combined/model/grhsim_SimTop_tu278.cpp#L64010)

## 2. 用热点小模块获得反馈

| 层级 | 输入与边界 | 每次检查 |
| --- | --- | --- |
| 生成代码局部回放 | 取真实生成的一个热字、相邻字或少量 chunk，保留写口体、位图、目标状态和必要标脏路径。用整机记录的到访顺序驱动。 | 状态和发布结果逐步核对，测每次访问的退休分支、预测失败、周期，查看热跳转和代码体积。 |
| 独立模块 | 优先复用 `Rob` 的生成和真实 trace 回放。测试 LSQ 路径时尝试独立 LoadQueueReplay 或其相关状态与写入闭包。 | 用相同输入逐周期核对状态和输出，测模块每周期的分支数。确认同一热点机制和频率也出现在整机。 |
| 香山整机 | 同一分区检查点、编译参数和 CoreMark 镜像。复用基线二进制，候选通过现有 Make 入口重发射。 | 用 NEMU difftest、计数版和串行硬件 A/B 验证语义、阶段归属和全机收益。 |

局部回放优先复用 F40 已有汇编、源码和密度数据。0 号字的直方图可用于快速产生稀疏和密集用例。为 453、3 的选中字补采**有序**记录，保存块触发、入字脏位、使能、索引/掩码、输入值和回放所需状态。初始状态从快照恢复，或从复位开始回放前缀。保留同轮写后标脏以及未触发事件上脏位的延迟消费。验证版逐步对比写入、状态、pending、脏位和 `needs_next_round`。若重放只能提供每次调用的独立快照，用它比较局部机器码，同时用有序模块回放验证跨调用发布。 [F40 密度统计](../../ptmp/firrtl-ingest/F40/commit-branches/census/word-popcount.tsv) · [按位派发反汇编](../../ptmp/firrtl-ingest/F40/commit-branches/sparse/word0.asm)

训练窗口用于统计密度和选阈值，留出另一段未参与调参的有序输入复验。两段都保留冷启动之外的常见输入，也留出密集置位、使能翻转和跨块写状态等压力用例。回放循环按原序消费，避免把同一个常量样本反复喂给分支预测器。初始化、读 trace、日志和逐步断言放在验证构建或计量区间之外。计量构建用最终状态和输出校验和保证计算可观察。微观计数以每次字访问、每个实际置位或每周期归一化，并记录非零访问数和实际写入数，便于按整机频率折算预期降幅。

`testcase/xs-components` 的 `rob-bench-build` 和 `rob-bench-trace` 已支持双模型、真实 trace、输出掩码及 `--vectors` 前缀。当前工作区缺少历史 ROB 波形、trace 和输出掩码，已有提取输入和 plain Verilator 参考程序。需要 ROB 回放时，先核对输入和参考身份，再用 `rob-trace-plain-wave` 和 `rob-trace-plain-pack` 补采一次。前缀长度按复位后的目标分支覆盖决定，用 `ROB_BENCH_TRACE_FLAGS='--vectors N'` 控制计时前缀，并用 `ROB_BENCH_VERIFY=N` 校验同一范围。补采期间可用局部回放推进 453、3 号的试验。组件矩阵中的 `XsReal026LsqueueLoadqueuereplayLarge` 可用于初筛形态，真实 LSQ 收益由匹配的实例回放或整机确认。独立抽取可能改变常量、并组和扇出，进模块计时前先检查目标分支是否仍属于同类生成形态。 [ROB 回放说明](../../testcase/xs-components/rob/README.md) · [ROB Make 入口](../../testcase/xs-components/rob.mk#L467) · [组件矩阵](../../testcase/xs-components/README.md)

## 3. 每轮怎么跑

1. **量清当前热点。** 先用周期采样选对整机耗时贡献大的机制，再用退休分支与预测失败采样定位具体指令。列出 PC、机器跳转、源码判断、每次事件的开销和每周期的事件次数。分阶段同时记录绝对计数与份额。GSIM 先复用整机与 `subStep` 计数，需比较条件写时再对到同一状态的 `$NEXT` 生产及更新代码。 [F40 IBS 归类](F40-generated-cpp-performance-review.md#716-下一项验证commit-块内逐位检查影子脏位)
2. **局部试一个变量。** 复用冻结的样本和 Make 构建，改一处派发、算术或写口模板。先核对输出、状态和调度计数，再用汇编确认变化。至少三组交错 A/B，先看每次调用的 `cycles`，再看 `branches`、`branch-misses`、`instructions` 和代码体积。以重复基线波动判断微小变化，对意外增量补看 L1I 或额外内存访问。局部反馈以数分钟为目标，抽取或重建慢时先缩到同类脏字和生成的热点函数。
3. **把通过的机制放回发射器。** 保留独立开关以便定位增量，复用 `make generate_grhsim_cpu_st_cpp` 与 `make run_grhsim_cpu_st_cpp GRHSIM_CPU_ST_CPP_CASES=...` 验证发射和执行。针对改动覆盖零字、尾字、跨块重标脏、优先级、未触发事件、状态采样及有效同值数组写入。若窗口内出现负收益或语义变化，记录触发组合，收窄适用范围或保留原路径。
4. **整机筛选并确认。** 只对有局部证据的候选通过 `make reemit_grhsim` 和 `make xs_firrtl_grhsim_build_emu` 构建。可先用短窗口检查终点、热块和明显回归，最终以 `make run_xs_firrtl_grhsim_emu` 的同一 CoreMark 50k 串行 A/B 为准。GRHSIM 基准、候选和 GSIM 对照均使用关闭 PGO 的二进制。固定 CPU、输入、编译参数，退出编译负载后交错运行，每侧至少两次。有波动重叠时补配对运行，按实测差异决定是否纳入默认路径。用单独计数构建核对轮次、影子执行、有效写口、状态变化和 NEMU 终点。若候选改变影子访问集合，逐类对账变化并核对实际写入、状态和轮次。 [生成模型测试入口](../../Makefile#L2506) · [整机运行入口](../../Makefile#L3924) · [F40 A/B 顺序](../../ptmp/firrtl-ingest/F40/commit-branches/compare.sh)

每轮在本页追加一条记录，写明基线及候选身份、目标分支、覆盖范围、微观与整机的预测值和实测值、语义核对和取舍。源码补丁、二进制哈希、输入映射、采样、汇编和原始日志存于 `ptmp/firrtl-ingest/F41/<轮次>/`。同一检查点、GSIM 二进制和验证 trace 跨轮复用。微观改善若未传到整机，先对账命中次数以及新引入的跳转或访存，随后决定修改或归档。

每轮围绕一个主要假设推进。与该假设直接相关的原生复测、独立计数和反汇编归入同一轮。配对数据与语义核对足以决定取舍时写明结果并收尾，其他假设及尚待验证的候选列入后续轮次。发射、整机编译和跑分串行，整机编译使用两个槽，记录发射及构建峰值 RSS 和宿主机 OOM 计数。

分图实验从同一第四次 DCE 检查点重分区，以同一发射开关与编译参数做对照。依赖块编号或位图索引的选择需从新分图重新采样。分图变化时单独核对每次 eval 的轮次分布、有效写入和 NEMU 终点，再判断耗时变化。

## 4. 候选顺序

1. **推广按置位派发。** 先量 453、3 号的零字率和非零访问密度。对频繁访问的稀疏字复用 `std::countr_zero` 路径，保留位序、块顺序、事件守卫和写后实时发布。密集字维持展开，按实测决定是否试分段派发。汇编和计数同时计入循环回跳、间接跳转和拆块调用。首轮在独立窗口复核 F40 选字策略的收益，然后看 456、567。
2. **压缩块内写口守卫。** 重新排名剩余 PC。若同一使能的分支占主要部分，先试复用同一块中可证明等价的使能判断，保持写入优先级和影子清位时机。若索引守卫占主要部分，发射时消除可证明恒在范围内的比较，保留动态索引的访问保护。若新旧值分支仍热，先试低扇出窄标量的条件选择及掩码发布，测清额外读改写。F40 测量配置的写口使能位图探测已为零。
3. **优先处理复测后仍热的调度成本。** 若 sibling 路径仍消耗显著周期，在同一 ROB、LSQ 记录上统计同一影子内重复发布的频率，再验证可在下一次消费前合并的 OR。若主要剩余分支转到 Compute，则用模块回放比较每轮实际激活、pending 扫描、函数体和调用返回，保持定点轮次。每次推广后重新排序，单独记录新增开销。

## 5. 迭代记录

F41 已立项。先用 F40 的 0 号字稀疏派发和 ROB sibling 标脏校准回放，分别检查能否复现预测失败下降和退休分支大幅下降。随后建立 453、3 号块的有序局部回放，并用原发射代码复现目标分支。F40 的 4 个 GRHSIM 配置和 GSIM 数据作为起始对照。

### 第 1 轮 · 按写使能合并 Commit 影子

在 F40 合并版上补采 3、453、456、567 和 570 号块。971 个脏字的原路径约有 1.995G 次逐位测试。按 F40 阈值从这些块筛出 198 个新增字，静态成本模型预计减少约 0.423G 次分支。加上 F40 漏选的 3 个字，共发射 347 个稀疏派发字。最初选作局部回放的 611、652、1569、1570 号字在非零访问中平均置 22–28 位，适合比较同使能分组的代价。 [逐字普查](../../ptmp/firrtl-ingest/F41/commit-census/word-summary.tsv) · [选中字](../../ptmp/firrtl-ingest/F41/r01/sparse-expanded/selected-words.txt) · [短窗口使能分布](../../ptmp/firrtl-ingest/F41/commit-census/replay-summary.tsv)

在四个字的有序留出窗口中，局部原路径平均每次访问退休约 204.44 条分支，连续同使能分组约 127.79 条，单纯按置位派发约 185.93 条。同使能分组的微基准保留各次访问的实测写口输入和前态，回放框架开销包含在上述计数中。整机选用单一可证明稳定的使能保护整个字，关闭时批量清位，计数版以 `popcount` 计入相同数量的影子访问。开启时执行原写口，以原顺序发布状态及脏位。相同机制随后推广到展开路径中连续的同使能子组，禁用分支仅清该组的位。 [回放对照](../../ptmp/firrtl-ingest/F41/commit-replay/summary.tsv) · [使能普查](../../ptmp/firrtl-ingest/F41/commit-census/gates-summary.tsv) · [生成器实现](../../wolvrix/lib/emit/grhsim/cpu-st-cpp.cpp)

首批三个非计数构建使用相同 CoreMark 50k 并通过 NEMU difftest，均提交 73,580 条客体指令。计数为单次初筛，亦未做同轮 GSIM 复跑。

| 配置 | 退休分支 (G) | 预测失败 (G) | CPU 周期 (G) | 主机耗时（秒） |
| --- | ---: | ---: | ---: | ---: |
| F40 合并版复跑 | 14.401 | 6.347 | 303.367 | 59.247 |
| 扩大稀疏派发至 347 字 | 13.925 | 5.881 | 371.811 | 71.546 |
| 提取 600 个整字共用使能 | 12.783 | 5.274 | 359.419 | 69.133 |

整字提取本次少 1.618G 条退休分支，仍为 GSIM 历史计数的 2.86 倍。两个候选的周期和耗时均升高，当前作为诊断和后续 A/B 对照。小模型测试覆盖整字使能关闭、尾字局部清位、下一个仍使能的写口和再次使能。待靠后整机比较字内分组候选及未改动控制。 [基线硬件计数](../../ptmp/firrtl-ingest/F41/r01/results/f40-combined/perf.stat) · [扩大派发硬件计数](../../ptmp/firrtl-ingest/F41/r01/results/sparse-expanded/perf.stat) · [整字使能硬件计数](../../ptmp/firrtl-ingest/F41/r01/results/hoist/perf.stat) · [小模型执行](../../ptmp/firrtl-ingest/F41/r01/targeted-group-tests.log)

Compute 的 20k IBS 诊断在批次内观察到大量低八位逐位测试。另一个临时生成代码候选把 26 个日志节点的除法放入现有打印守卫，20k 退休分支下降 1.80%，耗时上升 25.1%。暂保留为诊断记录。下一组 Compute 对照使用实测 pending 密度选字节，测试按置位分发及同字节向前激活，和 Commit A/B 独立。 [Compute 采样](../../ptmp/firrtl-ingest/F41/compute-audit/combined/compute-ibs-phases.tsv) · [日志节点诊断 A/B](../../ptmp/firrtl-ingest/F41/compute-audit/lazy-20000-abba.log)

### Commit 生成代码的独立筛选

从 F40 合并版抽取四个热字的 256 个写口体。两段有序记录各含 16,000 次实际字访问，保留入字脏位、使能、写入值和写前状态。局部逐次核对了寄存器、Compute pending、Commit 脏位、状态采样脏位和下一轮标记。三次交错硬件复测取中值，留出窗中 611 号 ROB 字的连续使能分组从每次访问 305.82 条退休分支降到 243.49 条，预测失败从 0.187 次降到 0.125 次。这些计数包含快照装入与回放循环。同一窗口混合四个字回放时，单纯按置位派发每次少退休 18.50 条分支，预测失败由 0.240 增到 0.507 次。 [局部回放记录](../../ptmp/firrtl-ingest/F41/commit-replay/README.md) · [逐字汇总](../../ptmp/firrtl-ingest/F41/commit-replay/summary-611.tsv)

三个临时整机候选分别改动 F40 合并版的生成 C++。所有运行通过 NEMU difftest，提交 73,580 条指令，终点是设计周期 49,996 和模拟器周期 50,001。

| 单独变更 | 退休分支 (G) | 预测失败 (G) | CPU 周期 (G) | 主机耗时（秒） |
| --- | ---: | ---: | ---: | ---: |
| F40 合并版，两次均值 | 14.411 | 6.355 | 302.462 | 59.301 |
| 混合字内连续同使能组 | 14.021 / 14.002 | 6.027 / 6.025 | 414.016 / 373.501 | 80.049 / 72.646 |
| 四张 sibling 表改直线写入 | 13.743 / 13.764 | 6.342 / 6.365 | 298.797 / 333.605 | 58.571 / 66.149 |
| 相邻 Commit 块的共用事件守卫 | 14.099 / 14.086 | 6.140 / 6.139 | 298.260 / 291.140 | 58.458 / 57.308 |

混合字候选对 227 个优先字内的 1,343 个连续组提取使能。真分支保持逐位实时检查、消费和发布，假分支批量清理当前组的掩码。整机两次少退休约 0.40G 条分支，少预测失败约 0.33G 次。采样时有并行构建，耗时和周期留待编译结束后做配对复测。 [首次计数](../../ptmp/firrtl-ingest/F41/commit-groups/f41-commit-groups-1.stat) · [重复计数](../../ptmp/firrtl-ingest/F41/commit-groups/f41-commit-groups-2.stat)

sibling 候选在写入前记住当前消费位的旧值，将整张静态表按字直接 OR，再恢复该位。生成的 ROB `uopNum` helper 中仅有返回指令这一条分支。四个 helper 的机器码共由 2.44 KB 增到 13.74 KB，两次均少退休约 0.66G 条分支和 14G 条指令。 [首次计数](../../ptmp/firrtl-ingest/F41/commit-siblings/f41-commit-siblings-1.stat) · [重复计数](../../ptmp/firrtl-ingest/F41/commit-siblings/f41-commit-siblings-2.stat)

在整字与字内使能提取版上再单独替换 sibling helper，同输入整机通过 difftest，退休分支由 12.062G 降至 11.462G，退休指令由 130.186G 降至 116.393G。预测失败为 4.751G，周期为 374.463G，主机耗时 77.052 秒。该次有并行生成和构建，耗时留给后续配对复测。 [使能提取对照](../../ptmp/firrtl-ingest/F41/r01/results/groups/perf.stat) · [叠加测试](../../ptmp/firrtl-ingest/F41/commit-groups-siblings/f41-commit-groups-siblings-1.stat)

事件守卫候选只合并 13 段相邻且事件条件完全相同的块，生成的事件条件数由 3,591 降到 1,684。运行中每个块仍在原先顺序检查自身脏字，因此先行块的同步发布仍可触发后续块。两次整机测量均少退休约 0.32G 条分支和 0.22G 次预测失败。 [生成代码变换](../../ptmp/firrtl-ingest/F41/commit-replay/prepare_events.py) · [首次计数](../../ptmp/firrtl-ingest/F41/commit-events/f41-commit-events-1.stat) · [重复计数](../../ptmp/firrtl-ingest/F41/commit-events/f41-commit-events-2.stat)

在四字回放上也试了先用使能掩码过滤脏位，再按置位派发。留出窗口的逐次等价验证通过。每次访问的退休分支由同使能分组的 127.79 降到 126.39，预测失败从 0.096 增到 0.426，因此未做整机推广。 [留出回放计数](../../ptmp/firrtl-ingest/F41/commit-replay/summary-all-eligible.tsv)

另一变体把 241 个低扇出标量写口的新旧值分支换为无条件存值与掩码发布。32,000 条实际记录及 8,192 条压力记录都通过逐次比对。留出窗口每次访问的退休分支由 127.79 增至 129.47，退休指令由 1043.14 增至 1053.63，预测失败基本持平。该变体在当前热字上结束筛选。 [标量掩码发布回放](../../ptmp/firrtl-ingest/F41/commit-replay/summary-all-branchless.tsv)

### Compute 派发的独立筛选

在同一 CoreMark 50k 输入上采集 33 个批次的 792 个 pending 字节。记录入口置位数、同字节追加唤醒和实际执行次数。热点批次的非零访问有 75.4% 在入口就已置满。按每节点 3 条派发分支估算，样本内 201 个适合按置位遍历的字节合计可省约 0.010G 条，全部热字节一起改动会增加分支。最高采样权重的 509 号批次包含外部副作用，其 24 个字节沿用逐位派发。 [活动采集](../../ptmp/firrtl-ingest/F41/compute-census/by-byte.tsv) · [候选折算](../../ptmp/firrtl-ingest/F41/compute-dispatch/census-savings.txt)

对 202、203、426 号批次的 72 个字节试了清最低置位后按 `countr_zero` 跳转。同字节调用仍可将后继位置入局部标志。单次 20k 对照少退休 0.0026G 条分支，预测失败增加 0.0017G 次，保留 `GRHSIM_CPP_SPARSE_COMPUTE_BYTES` 供单项实验。在 97 个频繁置满的字节另试了满字节直通，其余输入走原有逐位派发。50k 少退休 0.0413G 条分支，主机耗时从 57.836 升至 64.166 秒。两项筛选均通过 NEMU difftest。 [按置位派发](../../ptmp/firrtl-ingest/F41/compute-dispatch/hot-batches-screen20k.log) · [满字节直通](../../ptmp/firrtl-ingest/F41/compute-dispatch/full-mask-census-screen50k.log)

在 510 个完整的 Compute 批次调用前加入三个 64 位 pending 字的合并检查。检查按原批次顺序读取实时位图，后续批次能看到本轮前序批次发布的位。批内三组检查继续在各组开始时执行。单次检查替代空批次的调用、返回和三个组检查。20k 两组交错测试均值如下，四次运行的 NEMU difftest 和终点一致。 [20k 硬件计数](../../ptmp/firrtl-ingest/F41/compute-dispatch/guard-batches-screen20k.log)

| CoreMark 20k | 退休分支 (G) | 预测失败 (G) | CPU 周期 (G) | 主机耗时（秒） |
| --- | ---: | ---: | ---: | ---: |
| F40 合并版 | 4.800 | 2.254 | 102.709 | 20.091 |
| 调用前检查完整批次 | 4.666 | 2.174 | 92.381 | 17.966 |

发射器通过 `GRHSIM_CPP_ENABLE=guard-compute-batches` 启用批次检查。生成和执行用例验证了前一批激活下一批、尾字节、跨 64 位组、空轮及 DPI 异常恢复。整机隔离变体由同一 F40 合并版生成 C++ 修改，随后单独重编受影响的翻译单元。 [生成测试](../../ptmp/firrtl-ingest/F41/compute-dispatch/generate-guard-tests.log) · [执行测试](../../ptmp/firrtl-ingest/F41/compute-dispatch/targeted-guard-tests.log)

CoreMark 50k 按基线、候选、候选、基线在 CPU 2 上串行复测。四次均通过 NEMU difftest，提交 73,580 条客体指令并到达 50,001 个模拟器周期。平均少退休 0.339G 条分支，CPU 周期下降 11.7%，墙钟耗时下降 9.8%。汇编确认每批以三个 64 位读的 OR 结果触发一个条件跳转。 [50k 硬件计数](../../ptmp/firrtl-ingest/F41/compute-dispatch/guard-batches-screen50k.log)

| CoreMark 50k | 退休分支 (G) | 预测失败 (G) | CPU 周期 (G) | 主机耗时（秒） |
| --- | ---: | ---: | ---: | ---: |
| F40 合并版 | 14.398 | 6.356 | 303.203 | 59.503 |
| 调用前检查完整批次 | 14.059 | 6.159 | 267.649 | 53.676 |

相邻 SuperNode 如果在每个发布点都一起置位，可以共用一个派发条件。检查了 F40 合并版的全局和局部 pending 更新掩码，11,641 个局部缓冲字节中有 1,111 个可合并部分相邻位，共涉及 4,555 个额外位测试。七个热点批次没有命中可删条件。其余 26 个分层样本批次的 50k 权重合计约 0.0011G 条，可用于估计整机约 0.022G 的规模。暂不进行整机变体。 [静态激活掩码](../../ptmp/firrtl-ingest/F41/compute-dispatch/coactivation-census.tsv) · [动态访问频次](../../ptmp/firrtl-ingest/F41/compute-census/by-byte.tsv)

对同一 F40 合并版的 26 个 `LogEndpoint` 节点另做了 20k 算术筛选。基线的无符号 64 位除法包含除零检查，Clang 还生成了 32 位除法的运行时快路径。两种临时变体都改用固定宽度的 `divq`，分别保留除零判断和用掩码处理除零。局部算术验证覆盖零、最大值、32 位分界及 200 万组伪随机输入，四趟整机运行均通过 NEMU difftest。含 68 个除法的 `sn_97908` 中，条件跳转从 273 个降到 137 和 1 个。两种变体都增加了主机周期，暂留作为定位记录。 [局部校验](../../ptmp/firrtl-ingest/F41/compute-dispatch/verify-div.log) · [生成汇编](../../ptmp/firrtl-ingest/F41/compute-dispatch/divq-masked-sn97908.asm) · [20k 硬件计数](../../ptmp/firrtl-ingest/F41/compute-dispatch/divq-screen20k.log)

| CoreMark 20k | 退休分支 (G) | 预测失败 (G) | CPU 周期 (G) | 主机耗时（秒） |
| --- | ---: | ---: | ---: | ---: |
| F40 合并版，前后两次均值 | 4.799 | 2.251 | 103.815 | 20.641 |
| 固定宽度除法，保留除零判断 | 4.763 | 2.171 | 109.834 | 21.656 |
| 固定宽度除法，掩码处理除零 | 4.719 | 2.172 | 117.398 | 23.320 |

### 第 1 轮 · 整机组合

在同一分区检查点上保留 F40 的 146 个稀疏字。整字和字内提取版覆盖 600 整字、3,193 字内组。Commit 组合版再合并 1,919 次重复事件条件，并对四个大 sibling 表发射直线写入。所有 GRHSIM 运行通过 NEMU difftest，均提交 73,580 条指令，设计周期为 49,996，PC 为 `0x80001312`。同一 CPU 2 上复跑容量 15 的 GSIM，也通过 NEMU difftest，提交 73,584 条指令，设计周期 49,998，PC 为 `0x8000131e`。两端均运行到 50,001 模拟器周期。 [发射统计](../../ptmp/firrtl-ingest/F41/r01/combined/model/commit-stats.json) · [反序复跑](../../ptmp/firrtl-ingest/F41/r01/repeat-screen.log) · [组合运行](../../ptmp/firrtl-ingest/F41/r01/results/combined/run.log) · [GSIM 运行](../../ptmp/firrtl-ingest/F41/r01/results/gsim-stat-a/run.log)

| CoreMark 50k | 退休分支 (G) | 预测失败 (G) | CPU 周期 (G) | 主机耗时（秒） |
| --- | ---: | ---: | ---: | ---: |
| F40 合并版 | 14.401 / 14.402 | 6.347 / 6.361 | 303.367 / 307.927 | 59.247 / 62.082 |
| 提取整字与字内使能 | 12.062 / 12.066 | 4.726 / 4.743 | 260.003 / 312.616 | 50.755 / 63.887 |
| Commit 组合版 | 11.076 | 4.512 | 244.691 | 47.824 |
| Commit 组合版 + Compute 空批次检查 | 10.741 / 10.751 | 4.387 / 4.393 | 223.232 / 216.698 | 45.634 / 42.493 |
| GSIM 容量 15 | 4.469 / 4.470 | 2.163 / 2.163 | 105.850 / 108.403 | 20.817 / 21.288 |

Commit 组合版本次少退休 3.325G 条分支，比同机 GSIM 多 6.607G 条。部分运行与构建重叠，两次整字和字内提取的退休分支相差约 0.004G，耗时相差约 13 秒。耗时以独占环境复跑判断。 [两次提取的计数](../../ptmp/firrtl-ingest/F41/r01/results/groups/perf.stat) · [复跑计数](../../ptmp/firrtl-ingest/F41/r01/results/groups-repeat/perf.stat) · [Commit 组合计数](../../ptmp/firrtl-ingest/F41/r01/results/combined/perf.stat) · [同机 GSIM 计数](../../ptmp/firrtl-ingest/F41/r01/results/gsim-stat-a/perf.stat)

按同版用户态采样权重折算，Commit 约 5.78G 条，Compute 约 5.14G 条。相对 F40，下降集中在 Commit 块体、dispatcher 和 sibling 辅助函数。下一轮分别量 Commit 块内未命中位测试，以及 Compute 派发和活跃节点内部的机器跳转。单独优化其中一个阶段，即使消除该阶段全部分支，也不足以填平当前差距。 [组合版采样](../../ptmp/firrtl-ingest/F41/r01/results/combined-phases/phases.tsv) · [F40 分阶段计数](../../ptmp/firrtl-ingest/F40/commit-branches/gsim-compare/normalized-phases.tsv)

| Commit 组合版，按符号折算 | 退休分支占比 | 退休分支 (G) | 预测失败 (G) |
| --- | ---: | ---: | ---: |
| Commit 块体与稀疏派发 | 40.69% | 4.507 | 2.220 |
| Commit dispatcher | 4.90% | 0.542 | 0.333 |
| Commit 状态采样 | 3.12% | 0.345 | 0.051 |
| Sibling 标脏函数 | 3.46% | 0.383 | 0.060 |
| Compute 派发及编译器内联节点 | 21.17% | 2.344 | 0.817 |
| 非内联 SuperNode | 25.21% | 2.793 | 1.011 |
| 其他模型函数、测试框架及库 | 1.46% | 0.162 | 0.020 |

叠加 Compute 检查的候选从 Commit 组合版的生成 C++ 复用原对象文件，单独修改并重编 Compute 派发所在翻译单元，在 510 个完整批次的入口读取实时 pending。两次平均比 Commit 组合版少 0.330G 条退休分支，和 F40 上单项 A/B 的 0.339G 接近。相对两次同机 GSIM 的均值仍多 6.276G 条，约为其 2.40 倍。 [构建日志](../../ptmp/firrtl-ingest/F41/r01/stacked-build.log) · [首次计数](../../ptmp/firrtl-ingest/F41/r01/compute-dispatch/r01-stacked-stat-a/perf.stat) · [GRHSIM 复跑](../../ptmp/firrtl-ingest/F41/r01/results/stacked-stat-b/perf.stat) · [GSIM 复跑](../../ptmp/firrtl-ingest/F41/r01/results/gsim-stat-b/perf.stat)

Commit 组合版的独立软件计数构建与 F40 合并版一致。两版都有 200,657 个总定点轮次、1,209,602,932 次影子访问、733,784,638 次写口体执行和 202,858,751 次标量状态变化。Compute 和 Commit 的执行计数也相同。 [F41 计数](../../ptmp/firrtl-ingest/F41/r01/results/combined-counts-counters/counts.txt) · [F40 计数](../../ptmp/firrtl-ingest/F40/commit-branches/combined-counts/counts.txt) · [F41 生成测试](../../ptmp/firrtl-ingest/F41/r01/generate-final-tests.log) · [F41 定向执行测试](../../ptmp/firrtl-ingest/F41/r01/targeted-final-tests.log)

### 第 2 轮 · 定位剩余 Commit 分支

对 Commit 组合版的 50k IBS Op 样本，按反汇编中设置条件码的指令及操作数地址分类，再以块体和稀疏派发的硬件采样总量折算。下表只统计块体与其稀疏派发。Compute 操作数测试含写使能、索引等条件，精确到单条写口使能仍需回到生成 C++。 [逐指令归类](../../ptmp/firrtl-ingest/F41/commit-ibs/combined-ibs.commit-branch-sites.tsv)

| 块体内条件来源 | 退休分支 (G) | 预测失败 (G) |
| --- | ---: | ---: |
| 影子脏位图检查 | 1.512 | 0.929 |
| Compute 操作数测试 | 1.190 | 0.628 |
| 提交状态比较 | 1.100 | 0.604 |
| 调用与返回 | 0.589 | <0.001 |
| 其他跳转和未归类地址 | 0.116 | 0.059 |

整个 Commit 样本中有 5,590 次可明确识别的单比特脏位检查，其中 3,652 次检查到未置位。未置位样本主要来自 0、453、3 和 456 号块。这个分布用于选字，位图扫描的净收益还要计入替代派发新增的循环和跳转。 [脏位检查结果](../../ptmp/firrtl-ingest/F41/commit-ibs/shadow-bitmap.tsv)

ROB 的第 41 个 `isRVC` 状态能看出同一写入的差别。GSIM 先在一个公共 `if` 内生产约 15 个 `$NEXT` 值，再由另一个活动位批量分派 15 个 `isRVC` 状态的提交。每个状态直接赋值，并将旧值异或的结果按位 OR 到下游活动字节。GRHSIM 组合版已经提取了该写口的公共使能，但组内仍逐影子检查脏位，且每次执行写口时，用新旧值的条件跳转控制状态写入、唤醒和下一轮标记。下一步优先测在保持组内顺序和实时发布的前提下，哪些影子标脏可在生产端收紧，以及同状态的值变化能否合并为一次掩码发布。 [GSIM `$NEXT` 生成](../../ptmp/firrtl-ingest/F39/capacity15/gsim15/gsim-compile/model/SimTop281.cpp#L19104) · [GSIM 状态提交](../../ptmp/firrtl-ingest/F39/capacity15/gsim15/gsim-compile/model/SimTop18.cpp#L5602) · [GRHSIM 写口](../../ptmp/firrtl-ingest/F41/r01/combined/model/grhsim_SimTop_tu278.cpp#L15423)

在四个热点字抽取的生成代码上，将连续同使能组内的逐位分支换为条件选择。组内按原顺序处理状态，在组末将变化位合成按目标发布的掩码。只替换写入表达式独立于组内状态、且无同字重标脏的标量组。32,000 条真实记录和 16,384 条压力记录通过逐访问校验。ROB 611 号字留出窗口做三组交错测量，按 160 万次到访归一化，每次少退休约 0.74 条分支，多退休约 13.09 条指令。该函数的机器码由 5,076 字节增至 6,713 字节。继续采用原有组派发。 [回放验证](../../ptmp/firrtl-ingest/F41/commit-replay/packed/verify.log) · [回放计数](../../ptmp/firrtl-ingest/F41/commit-replay/packed/)

用 `precise-scalar-shadows` 将 109,147 个窄两态标量影子改为在写口操作数变化时标脏，并保留目标状态变化的 sibling 唤醒。原路径在所属 Compute 节点执行后就标脏。数组和可能产生外部副作用的节点沿用原路径。CoreMark 50k 通过 NEMU difftest。软件计数显示 200,657 个定点轮次和 202,858,751 次标量状态变化均与 Commit 组合版相同。影子访问由 1,209,602,932 降至 528,503,199，写口体执行由 733,784,638 降至 579,142,629。 [发射统计](../../ptmp/firrtl-ingest/F41/precise-scalar/model/commit-stats.json) · [定向执行测试](../../ptmp/firrtl-ingest/F41/precise-scalar/runtime-tests.log) · [软件计数运行](../../ptmp/firrtl-ingest/F41/precise-scalar/counters/run.log)

| CoreMark 50k | 退休分支 (G) | 预测失败 (G) | CPU 周期 (G) | 主机耗时（秒） |
| --- | ---: | ---: | ---: | ---: |
| Commit 组合版对照 | 11.091 | 4.499 | 285.580 | 58.680 |
| 精确标脏 | 10.321 | 4.154 | 230.940 | 45.724 |
| 精确标脏 + Compute 空批次检查 | 9.988 / 10.000 | 4.045 / 4.049 | 207.900 / 208.869 | 40.682 / 40.716 |

同四个硬件事件的初筛中，精确标脏减少 0.769G 条分支，叠加 Compute 空批次检查再少约 0.33G。组合两次平均 9.994G，比两次同机 GSIM 的均值多 5.525G 条，约为其 2.24 倍。部分运行与构建重叠，主机耗时用于筛选。 [对照计数](../../ptmp/firrtl-ingest/F41/r01/results/combined-stat-b/perf.stat) · [精确标脏计数](../../ptmp/firrtl-ingest/F41/r01/results/precise-scalar-stat-a/perf.stat) · [叠加首次](../../ptmp/firrtl-ingest/F41/r01/results/precise-stacked-stat-a/perf.stat) · [叠加复跑](../../ptmp/firrtl-ingest/F41/r01/results/precise-stacked-stat-b/perf.stat)

精确标脏单项完成两组成对复测，顺序为对照、候选、候选、对照，固定 CPU 2，四次均通过同一 50k NEMU difftest。平均退休分支由 11.081G 降至 10.334G，预测失败由 4.503G 降至 4.162G，CPU 周期由 243.193G 降至 236.905G，主机耗时由 47.777 降至 46.451 秒。退休指令由 113.735G 降至 113.643G。 [逐次计数](../../ptmp/firrtl-ingest/F41/precise-scalar/paired/results.tsv)

最新组合版的符号采样折算如下。Commit 约 4.93G，Compute 约 4.89G。与精确标脏前相比，Commit 的主要变化落在块体与稀疏派发路径。 [最新组合采样](../../ptmp/firrtl-ingest/F41/r01/results/precise-stacked-phases/phases.tsv)

| 最新组合版，按符号折算 | 退休分支 (G) | 预测失败 (G) |
| --- | ---: | ---: |
| Commit 块体与稀疏派发 | 3.673 | 1.765 |
| Commit dispatcher | 0.525 | 0.316 |
| Commit 状态采样 | 0.347 | 0.049 |
| Sibling 标脏函数 | 0.385 | 0.053 |
| Compute 派发及编译器内联节点 | 1.889 | 0.749 |
| 非内联 SuperNode | 3.004 | 1.094 |
| 其他模型函数、测试框架及库 | 0.171 | 0.021 |

### 第 2 轮 · 定位剩余 Compute 分支

同一组合版的 50k IBS Op 样本折算出约 5.06G 条 Compute 分支，其中 3.46G 为条件跳转、0.49G 为调用、0.96G 为返回、0.15G 为无条件跳转。该版尚未开启 Compute 空批次检查。批次内以单比特掩码为条件的跳转约为 1.20G，样本包含编译器内联进批次的计算代码。 [Compute 指令归类](../../ptmp/firrtl-ingest/F41/compute-dispatch/combined-ibs/README.md)

在 1,527 个批次调用 SuperNode 或其辅助函数的样本中，610 个跨翻译单元，其中 457 个调用目标的机器码不超过 512 字节。假设这些小节点的调用和返回各能省去一条，折算上限约为 0.21G。调用点分布广，先用定向内联确认实际去掉的跳转和代码体积变化。 [调用统计](../../ptmp/firrtl-ingest/F41/compute-dispatch/combined-ibs/node-call-audit.tsv) · [调用点](../../ptmp/firrtl-ingest/F41/compute-dispatch/combined-ibs/sampled-node-calls.tsv)

从启用空批次检查的组合版中选了采样权重最高的 8 个翻译单元，把 116 个不超过 512 字节的跨单元节点放进现有派发守卫。保留原运行顺序和同字节唤醒指针。反汇编确认这 116 条调用指令消失，8 个批次函数合计由 74,091 增到 102,530 字节。两组 CoreMark 20k 交错运行均通过 NEMU difftest。退休分支均值由 3.57844G 降到 3.57458G，预测失败约为 1.553G 与 1.552G，耗时均值由 14.185 降到 13.880 秒。 [汇编和代码大小](../../ptmp/firrtl-ingest/F41/compute-dispatch/inline-code-size.tsv) · [20k 硬件计数](../../ptmp/firrtl-ingest/F41/compute-dispatch/inline-nodes-screen20k.log)

一组 50k 对照同样通过 NEMU difftest。退休分支从 10.7522G 降到 10.7393G，少 0.0129G，预测失败从 4.3889G 增到 4.3928G。耗时由 42.514 秒降到 40.757 秒，两次的耗时仅用于初筛。当前保留这一生成代码实验，用它校准后续内联的收益和代码体积。 [50k 硬件计数](../../ptmp/firrtl-ingest/F41/compute-dispatch/inline-nodes-screen50k.log)

ROB RAB 的 352 项布尔数组读取有 385 个 IBS 条件跳转样本，其中 23 个预测失败。以精确标脏和空批次检查组合版为对照，将 5 个这类数组的 3,840 个读取改为先选取安全索引，再用布尔掩码返回越界零值。`sn_10012_chunk2` 的 73 个条件跳转和 73 个无条件跳转被 146 个 `cmov` 取代。CoreMark 20k 的四次交错运行均通过 NEMU difftest，退休分支均值从 3.318G 降到 3.297G，预测失败基本持平。退休指令增加约 0.044G，周期增加约 1.28G，耗时从 13.329 秒升到 13.569 秒。实验保留在生成代码对照中。 [汇编](../../ptmp/firrtl-ingest/F41/compute-dispatch/bool-slice/sn_10012_chunk2.asm) · [20k 硬件计数](../../ptmp/firrtl-ingest/F41/compute-dispatch/bool-slice-screen20k.log)

### 第 3 轮 · 精确标脏后重新选择稀疏字

沿用最新组合版，在 0、1、3、453、456、567、570 号块记录 1,551 个 Commit 脏字的入口位数与共用使能。50k 的两次采集均通过 NEMU difftest。原热点 611 号字的非零到访从 30,143 降至 957 次，1569 号字从 49,999 降至 24 次。相反，0 号块 310 号字仍有 50,001 次非零到访，平均置位由 35.40 降至 1.47，适合复测稀疏派发。 [逐字对照](../../ptmp/firrtl-ingest/F41/precise-census/word-summary.tsv)

扣除字内共用使能已经省掉的检查，再按实际到访和置位次数估入扫描、跳转及个别写口使能的开销。原有 146 个稀疏字全部保留，新增 196 个全部发射，估算降幅为 0.337–0.384G 条。原生发射的 510 个 Compute 批次守卫与上一轮生成代码叠加版逐项一致。汇编显示拆分引入三对调用和返回，按 200,657 轮折算约 0.0012G 条。 [使能修正排名](../../ptmp/firrtl-ingest/F41/precise-census/gate-aware-ranking.tsv) · [发射统计](../../ptmp/firrtl-ingest/F41/r03/gated-sparse/model/commit-stats.json) · [原生 Compute 派发](../../ptmp/firrtl-ingest/F41/r03/gated-sparse/model/grhsim_SimTop_tu266.cpp#L14554)

| CoreMark 50k | 退休分支 (G) | 预测失败 (G) | CPU 周期 (G) | 主机耗时（秒） |
| --- | ---: | ---: | ---: | ---: |
| 精确标脏 + Compute 空批次检查 | 9.988 / 10.000 | 4.045 / 4.049 | 207.900 / 208.869 | 40.682 / 40.716 |
| 再增加 196 个稀疏字 | 9.618 / 9.614 | 3.649 / 3.650 | 206.158 / 198.512 | 40.123 / 38.797 |
| GSIM 容量 15 | 4.469 / 4.470 | 2.163 / 2.163 | 105.850 / 108.403 | 20.817 / 21.288 |

两次候选均通过 NEMU difftest，终点和上一轮一致。退休分支平均减少 0.378G，预测失败减少约 0.397G。均值 9.616G，比 GSIM 多 5.147G，约为其 2.15 倍。独立软件计数与精确标脏版一致，共 200,657 轮、787,924,094 次 Compute 节点执行、72,506,290 次 Commit 块执行、528,503,199 次影子访问、579,142,629 次写口体执行和 202,858,751 次标量状态变化。 [候选第一次](../../ptmp/firrtl-ingest/F41/r01/results/gated-sparse-stat-a/perf.stat) · [候选复跑](../../ptmp/firrtl-ingest/F41/r01/results/gated-sparse-stat-b/perf.stat) · [软件计数](../../ptmp/firrtl-ingest/F41/r01/results/gated-sparse-counters/counts.txt)

同一精确标脏和空批次检查组合版的状态采样有 253 个脏字。200,657 轮中共检查 50,766,221 次，只有 3,094,567 次非零，累计置位 20,020,980 次。生成代码筛选在调用 252 个状态采样 helper 前检查其脏字，并对 107 个低密度字按置位顺序遍历。对照和两次候选均通过 CoreMark 50k NEMU difftest。退休分支由 10.005G 降至两次均为 9.787G，预测失败保持约 4.050G。对照耗时 40.955 秒，候选耗时 42.071 与 41.162 秒。保留局部生成代码试验。 [逐字普查](../../ptmp/firrtl-ingest/F41/state-sample/word-summary.tsv) · [对照](../../ptmp/firrtl-ingest/F41/compute-dispatch/precise-scalar-guarded/f41-precise-scalar-guarded-state-sample-base.stat) · [候选第一次](../../ptmp/firrtl-ingest/F41/state-sample/dispatch/f41-dispatch-1.stat) · [候选第二次](../../ptmp/firrtl-ingest/F41/state-sample/dispatch/f41-dispatch-2.stat)

追加一次四事件对照，计数器全程运行。状态采样候选为 9.777G 条退休分支、4.055G 次预测失败，对照为 9.998G、4.048G。该次候选和对照的主机耗时分别为 39.450 和 40.964 秒，三次筛选的耗时方向有波动。 [候选](../../ptmp/firrtl-ingest/F41/r01/results/state-sample-stat-a/perf.stat) · [对照](../../ptmp/firrtl-ingest/F41/r01/results/state-sample-control-stat-a/perf.stat)

在第 3 轮组合版的 Commit 顶层派发中，给 237 组连续的八个单字块加了组内全零检查。组内各块在原位置读取实时脏位。四次 50k 交错测试均通过 NEMU difftest。对照与候选平均分支分别为 9.626G 与 9.590G，预测失败分别为 3.650G 与 3.616G。耗时分别为 45.659 / 41.009 秒与 40.863 / 37.815 秒，首次对照与构建重叠。继续以原路径测其余候选。 [逐次硬件计数](../../ptmp/firrtl-ingest/F41/commit-empty-groups/results.tsv)

### 第 3 轮 · 重新分配剩余分支

新增稀疏字后的符号采样以 9.616G 条整机计数折算。Commit 块体和稀疏派发约 3.24G，顶层派发约 0.52G，状态采样约 0.35G，sibling 辅助函数约 0.36G，Commit 合计约 4.47G。Compute 约 4.98G，其中 3.06G 落在独立 SuperNode 及其分块函数，1.92G 落在派发及编译器内联进派发的节点。 [第 3 轮采样](../../ptmp/firrtl-ingest/F41/r01/results/gated-sparse-phases/phases.tsv)

同机 GSIM 的 50k IBS 捕获中，`subStep` 占 95.15% 的退休分支样本。活动位和整字节守卫分别折算为 1.090G、0.524G 条，调用和返回合计约 0.045G。条件跳转的直接路径中，约 0.606G 含 `$NEXT` 存储，其余约 0.228G 含活动位 OR。前者包括已定位到 `logEndpoint` 的约 0.303G 和 ROB 的约 0.188G。按被保护组的源码内容进一步归类，1.090G 条活动位检查中 0.530G 对应 `$NEXT` 生产组，0.120G 对应纯提交组，0.092G 对应混合组。具体的写使能和值比较需按源码逐点核对，另有约 1.42G 条 `subStep` 条件跳转待细分。GRHSIM 上一轮精确标脏和空批次组合的 Compute 调用与返回约 1.37G，包含批次、SuperNode 及分块辅助函数。 [GSIM IBS 归因和同状态位置](../../ptmp/firrtl-ingest/F41/gsim-ibs-attribution/README.md) · [GRHSIM IBS 明细](../../ptmp/firrtl-ingest/F41/compute-dispatch/precise-ibs/compute-ibs-phases.tsv)

挑选仍热的 sibling 辅助函数做局部试验。原表循环对每个脏字判断是否含本次消费的影子位。候选在循环前记录该位，循环只做 OR，返回前恢复该位，后继块看到相同的位图。使用热函数 888964 的实际掩码表，以全部有效槽位、越界槽位和哨兵验证 358,400 次有序发布，逐次位图相同。整机生成代码替换 52 个通用表循环，CoreMark 50k 两次通过 NEMU difftest，平均退休分支 **9.277G**、预测失败 **3.644G**。相比只加 196 个稀疏字约少 0.340G 条分支。主机耗时分别为 45.562 秒和 39.403 秒，首轮有编译重叠。当前相对 GSIM 还差 **4.807G**，约为其 **2.08 倍**。 [位图验证与构建](../../ptmp/firrtl-ingest/F41/r03/siblings/launch.log) · [首次硬件计数](../../ptmp/firrtl-ingest/F41/r01/results/sibling-table-loop-stat-a/perf.stat) · [复跑硬件计数](../../ptmp/firrtl-ingest/F41/r01/results/sibling-table-loop-stat-b/perf.stat)

Compute 的直接节点到分块辅助函数调用与返回只约 0.10G。四位掩码派发在生成时排除存在同半字节追加唤醒的四位组，上半字节在下半字节执行后读取。215 号批次四个热字节的反汇编已确认生成单次跳表派发。局部回放核对了待执行位和前向唤醒掩码的全部 65,536 种组合。每次少退休约 5–6 条分支。掩码恒满、每 32 次变化、每次变化的三组输入中，周期分别增加 3.5%、80% 和 108%，后两组伴随间接跳转预测失败增加。整机覆盖暂不扩大，旧版活动样本给出的约 0.39G 仍是分支量级估算。 [执行顺序、汇编与局部硬件计数](../../ptmp/firrtl-ingest/F41/compute-dispatch/precise-ibs/README.md)

同一影子内，相邻数组写口有 2,588 组调用相同的 sibling helper 并传入同一个消费槽位。CoreMark 50k 普查记录到 4,865,696 次发布，其中 21,170 次重复，占 0.435%。ROB `fflags` 和 `vxsat` 各发布 100,470 次，均由各自组内的第二个写口触发。按反汇编中的实际循环展开折算，消掉重复调用最多省约 1.09M 条退休分支，尚未计入合并守卫，因此保留现有发射路径。 [计数与复跑入口](../../ptmp/firrtl-ingest/F41/commit-sibling-coalesce/README.md)

### 第 4 轮 · 热点标量写口的无分支发布

状态采样守卫叠加到 sibling 表循环版后，两次完整 50k 测量平均为 9.057G 条退休分支。其 Commit 块体和稀疏派发的 IBS 样本中，脏位守卫、新旧值比较和 Compute 操作数条件分别约占 26.6%、25.2% 和 27.4%。以整机计数折算，三项约为 0.890G、0.842G 和 0.917G。 `commit_sparse_word_201_bit1` 及其 55 个分块贡献 612 个新旧值比较样本，其中 596 个预测失败。 [组合版采样归类](../../ptmp/firrtl-ingest/F41/commit-ibs/state-stacked-ibs.commit-branches.tsv)

从该影子抽取第 16 个分块，把使能与新旧差异合成掩码，并将各写口的常量位图 OR 合并到分块末。16,384 组随机输入的状态、唤醒位、下一轮标记和软件计数一致。局部生成汇编的条件跳转由 92 条减至零。单影子整机候选覆盖 2,513 个写口。两次 CoreMark 50k 均通过 NEMU difftest，退休分支平均降至 **8.874G**，预测失败由 3.654G 降至 3.563G，退休指令由 108.341G 增至 108.534G。主机耗时均值由 38.735 降至 38.198 秒。对照和候选分开测量，耗时作为筛选数据。该候选比同机 GSIM 多约 **4.404G** 条退休分支，约为其 **1.99 倍**。 [局部回放和两次整机计数](../../ptmp/firrtl-ingest/F41/commit-scalar-publish/README.md)

### 第 4 轮 · Compute 分区容量对照

从 F39 的同一第四次 DCE 检查点重新分区，以容量 15 对照 64。两个容量使用同一套原生发射开关和编译参数。两版均省略依赖旧影子编号的稀疏字选择，以免新分图误用另一版的位图索引。旧版最快组合保留作整体性能参照。 [构建和配对复测入口](../../ptmp/firrtl-ingest/F41/r04/capacity/Makefile)

| 发射计数 | 容量 15 | 容量 64 |
| --- | ---: | ---: |
| Compute 超节点 | 97,964 | 34,318 |
| Compute 数据依赖边 | 771,381 | 376,734 |
| 激活边 | 1,407,150 | 1,175,644 |
| Compute pending 字节 | 12,246 | 4,290 |
| 有入口守卫的 Compute 批次 | 510 | 178 |
| Commit 影子 | 122,459 | 53,859 |
| Commit 写口 | 331,546 | 331,546 |

| CoreMark 50k 串行 A/B | 退休分支 (G) | 预测失败 (G) | 退休指令 (G) | CPU 周期 (G) | 主机耗时（秒） |
| --- | ---: | ---: | ---: | ---: | ---: |
| 容量 15 | 9.873 | 4.221 | 110.467 | 213.540 | 41.532 / 42.020 |
| 容量 64 | 8.442 | 3.524 | 117.455 | 193.472 | 37.774 / 38.183 |

以容量 15、64、64、15 的顺序复测，两组均通过 NEMU difftest。容量 64 平均耗时少 9.1%，CPU 周期少 9.4%，退休分支少 1.432G，退休指令增加 6.3%。与已叠加专项优化的 38.198 秒组合相比，容量 64 两次耗时接近，仍需配对比较。两档独立计数版均完成 100,103 次 eval、200,657 轮定点，逐 eval 轮次数的顺序摘要同为 `e684f6f6d3865c46`。容量 64 仍为 GSIM 退休分支数的 1.89 倍，平均耗时为 1.80 倍。 [容量 15 发射统计](../../ptmp/firrtl-ingest/F41/r04/capacity/capacity15/model/activation-stats.json) · [容量 64 发射统计](../../ptmp/firrtl-ingest/F41/r04/capacity/capacity64/model/activation-stats.json) · [配对计数](../../ptmp/firrtl-ingest/F41/r04/capacity/paired.log) · [容量 15 轮次](../../ptmp/firrtl-ingest/F41/r01/results/capacity15-rounds-counters/counts.txt) · [容量 64 轮次](../../ptmp/firrtl-ingest/F41/r01/results/capacity64-rounds-counters/counts.txt)

容量控制最后一次分区时可合并的连续节点窗口。窗口放宽后，更多生产者和消费者落入同一 Compute 超节点，组内中间值可直接使用，跨组边界值和活动位发布随之减少。同一 Commit 块按 Compute 所属超节点归组，所以写口数量相同时也生成更少的影子脏位。两组配对给出整机收益，Compute 和 Commit 各自节省的周期尚待归因。 [分区代码](../../wolvrix/lib/transform/grhsim/activity-partition.cpp#L652) · [边界值发射](../../wolvrix/lib/emit/grhsim/cpu-st-cpp.cpp#L1153) · [Commit 影子归组](../../wolvrix/lib/transform/grhsim/split-compute-commit.cpp#L143) · [派发统计](../../ptmp/firrtl-ingest/F41/r04/capacity/compute-shape-final.tsv)

容量 64 叠加状态采样守卫后，单次 50k 为 37.336 秒、190.767G 个 CPU 周期、8.225G 条退休分支，通过 NEMU difftest。容量 64 新分图的稀疏字普查已覆盖 4,278 个脏字和 1,837 个使能组，依据新测的非零率、实际置位和共用使能开销选字。容量 128 已生成 18,522 个 Compute 超节点和 96 个有入口守卫的批次，整机结果待测。 [状态采样候选计数](../../ptmp/firrtl-ingest/F41/r01/results/capacity64-state-sample-stat-a/perf.stat) · [新分图普查](../../ptmp/firrtl-ingest/F41/r04/capacity/prepare-census.py) · [容量 128 发射统计](../../ptmp/firrtl-ingest/F41/r04/capacity/capacity128/model/activation-stats.json)

### 第 4 轮 · 日志守卫下移入打印参数求值

周期采样中，26 个 `LogEndpoint` 节点占整机约 2.99% 的用户态周期权重，其中 `divl` 指令地址约占 1.70%。生成代码在检查打印使能前先计算统计平均值。候选将只供本节点 `$write` 使用的纯标量参数求值移入原有守卫，保留任务开启时的参数顺序、值、位宽和符号。抽取 26 个真实生成函数，以四种边沿和使能组合核对任务调用和参数字节，`-O0` 与 `-O3` 均通过 6,656 次访问。 [周期采样、代码和回放](../../ptmp/firrtl-ingest/F41/runtime-hotspots/README.md)

容量 15 的交错对照，主机耗时由平均 41.739 秒降至 39.360 秒，CPU 周期少 6.0%，退休分支由 9.880G 降至 9.653G。四次均通过 NEMU difftest。候选的 200,657 个定点轮次及逐次摘要与对照一致。实测差值包含函数变短后重新链接的布局影响。 [交错计数](../../ptmp/firrtl-ingest/F41/runtime-hotspots/compare.log) · [候选定点计数](../../ptmp/firrtl-ingest/F41/r01/results/task-args-cold-rounds-counters/counts.txt)

容量 64 的生成代码实验覆盖 22 个单任务节点，将仅供打印使用的 4,792 个操作移入原有守卫。两处含连续多条 `$write` 的节点保留原有求值顺序。四次串行交错对照均通过 NEMU difftest。独立计数确认 100,103 次 eval、200,657 轮及逐 eval 轮次数摘要 `e684f6f6d3865c46`。 [生成代码实验](../../ptmp/firrtl-ingest/F41/runtime-hotspots/README.md) · [配对计数](../../ptmp/firrtl-ingest/F41/runtime-hotspots/capacity64-compare.log) · [轮次计数](../../ptmp/firrtl-ingest/F41/r01/results/capacity64-task-args-cold-rounds-counters/counts.txt)

| CoreMark 50k | 主机耗时（秒） | CPU 周期 (G) | 退休指令 (G) | 退休分支 (G) | 预测失败 (G) |
| --- | ---: | ---: | ---: | ---: | ---: |
| 容量 64 对照 | 37.854 | 193.120 | 117.466 | 8.444 | 3.526 |
| 容量 64 加参数下沉 | 36.853 | 187.384 | 116.209 | 8.235 | 3.329 |
| 同机 GSIM 容量 15，历史两次均值 | 21.053 | 107.127 | 79.560 | 4.469 | 2.163 |

容量 64 参数下沉的配对耗时下降 2.64%，周期下降 2.97%。相对同机 GSIM 历史对照，候选耗时约 1.75 倍，退休分支约 1.84 倍。后续在最快组合上重新采样热点，并用同批次 GSIM 复测更新差距。 [GSIM 首次](../../ptmp/firrtl-ingest/F41/r01/results/gsim-stat-a/perf.stat) · [GSIM 复跑](../../ptmp/firrtl-ingest/F41/r01/results/gsim-stat-b/perf.stat)

### 第 5 轮 · 单独核对状态采样守卫的收益

以容量 64 加日志参数下沉作为对照，只叠加状态采样守卫与稀疏采样，按对照、候选、候选、对照运行 50k。四次均通过 NEMU difftest。同期有绑定到其他 CPU 的稀疏 Commit 编译负载，耗时用于初筛。 [逐次硬件计数](../../ptmp/firrtl-ingest/F41/r04/capacity/paired-state-on-cold.log)

| CoreMark 50k | 主机耗时（秒） | CPU 周期 (G) | 退休指令 (G) | 退休分支 (G) | 预测失败 (G) |
| --- | ---: | ---: | ---: | ---: | ---: |
| 仅日志参数下沉 | 38.170 / 38.043 | 188.704 | 116.196 | 8.232 | 3.328 |
| 再加状态采样守卫 | 38.273 / 38.336 | 190.001 | 115.839 | 8.014 | 3.330 |

少退休 0.217G 条分支，耗时均值增加 0.52%，周期增加 0.69%。当前继续用仅日志参数下沉版作性能对照，状态采样候选留作诊断。

### 第 5 轮 · 容量 64 稀疏 Commit 与容量 128

容量 64 发射了新普查筛选的全部 104 个稀疏字。和同设置的容量 64 做交错测量，四次都通过 NEMU difftest。两对结果之间插入一次容量 128 的功能筛选。稀疏字减少约 0.182G 条退休分支和 0.154G 次预测失败，主机耗时与周期的变化方向在两对之间相反。平均耗时高约 2.0%，周期高约 2.5%，暂不并入性能基线。 [发射统计](../../ptmp/firrtl-ingest/F41/r04/capacity/capacity64-sparse/model/commit-stats.json) · [前半计数](../../ptmp/firrtl-ingest/F41/r04/capacity/paired-wide.log) · [后半计数](../../ptmp/firrtl-ingest/F41/r04/capacity/paired-sparse-back.log)

| CoreMark 50k | 主机耗时（秒） | CPU 周期 (G) | 退休指令 (G) | 退休分支 (G) | 预测失败 (G) |
| --- | ---: | ---: | ---: | ---: | ---: |
| 容量 64 对照 | 37.806 / 36.560 | 189.477 | 117.455 | 8.442 | 3.523 |
| 容量 64 加稀疏字 | 37.340 / 38.520 | 194.285 | 116.972 | 8.260 | 3.370 |

容量 128 的 Clang 22.1.2 后端在编译 `sn_114` 时崩溃，提高栈上限后也能复现。两种变通均成功构建，一种只对该函数关闭优化，另一种在 `-O3` 下把四个宽切片拆成独立函数。两版均在设计周期 16,087 的同一条 `mulw` 提交时出现 NEMU `a2` 差异。两次运行提前终止，性能对照只使用完成 50k 的配置。 [编译复现与变通](../../ptmp/firrtl-ingest/F41/r04/capacity/compute-shape.md) · [NEMU 日志](../../ptmp/firrtl-ingest/F41/r01/results/capacity128-stat-wide-a/run.log)

容量 64 加日志参数下沉的周期样本中，Compute 占 50.70%，其中独立 SuperNode 占 45.21%。Commit 占 47.82%，其中块体及其拆分函数占 38.56%。Compute 的 IBS 指令估算显示，批次和顶层条件跳转约 0.80G，独立节点和分块条件跳转约 1.19G，调用和返回合计约 1.15G。独立节点到辅助函数的调用及返回约占其中 0.10G。下一轮优先在热节点和 Commit 写口内减少实际计算、数据搬运和预测失败，并用配对耗时判断收益。 [周期阶段归因](../../ptmp/firrtl-ingest/F41/r01/results/capacity64-task-args-cold-phases/phases.tsv) · [Compute IBS 归因](../../ptmp/firrtl-ingest/F41/compute-dispatch/capacity64-cold-ibs/README.md)

在同一二进制上，用生成头文件的实际字段偏移解释 Commit 块体的 IBS 操作数。17,414 个退休分支样本中，Compute 操作数判断占 29.6%，提交状态比较占 27.5%，脏位图检查占 24.9%。三项分别占块体预测失败的 33.4%、30.0% 和 35.1%。0、453、3 号是样本权重最高的三块。该分类把位于同一 Compute 字段区的写使能、索引和其他操作数归在一起，具体优化按热指令回到生成代码确认。 [字段偏移](../../ptmp/firrtl-ingest/F41/commit-ibs/capacity64-fields.log) · [块体归因](../../ptmp/firrtl-ingest/F41/commit-ibs/capacity64-task-args-cold-ibs.commit-branches.tsv) · [指令地址](../../ptmp/firrtl-ingest/F41/commit-ibs/capacity64-task-args-cold-ibs.commit-branch-sites.tsv)

### 第 5 轮 · 与 GSIM 同批次复测

固定 CPU 2，按 GSIM、GRHSIM、GRHSIM、GSIM 顺序完成四次 CoreMark 50k。各次均通过 NEMU difftest 并达到各引擎此前确认的终点。GRHSIM 使用已通过独立轮次计数的容量 64 日志参数下沉版。 [逐次计数](../../ptmp/firrtl-ingest/F41/r04/capacity/paired-gsim-cold.log)

| CoreMark 50k | 主机耗时（秒） | CPU 周期 (G) | 退休指令 (G) | 退休分支 (G) | 预测失败 (G) |
| --- | ---: | ---: | ---: | ---: | ---: |
| GSIM 容量 15 | 21.217 / 21.186 | 108.156 | 79.551 | 4.468 | 2.163 |
| GRHSIM 容量 64 加日志参数下沉 | 35.335 / 35.308 | 179.699 | 116.203 | 8.234 | 3.329 |

GRHSIM 的同批次耗时为 GSIM 的 1.67 倍，周期为 1.66 倍，仍多 3.766G 条退休分支。35.322 秒与前一批 36.853 秒来自同一 GRHSIM 二进制，不归因于新增改动。

### 第 6 轮 · 容量 96 与日志候选的增量验证

容量 96 的 `sn_148` 遇到与容量 128 同类的 Clang 后端崩溃。将 ICache 的同四个宽切片拆成独立函数后，仍用 `-O3 -march=native` 完成构建。一次 CoreMark 50k 通过 NEMU difftest，耗时 36.411 秒、184.843G 周期、8.196G 条退休分支。独立计数仍为 100,103 次 eval、200,657 个定点轮次和 `e684f6f6d3865c46`。这版未开启日志参数下沉，耗时目前来自单次筛选。 [宽切片变通](../../ptmp/firrtl-ingest/F41/r04/capacity/capacity96-repair-wide-slice.log) · [首次筛选](../../ptmp/firrtl-ingest/F41/r04/capacity/capacity96-screen.log) · [轮次计数](../../ptmp/firrtl-ingest/F41/r04/capacity/capacity96-rounds-run.log)

容量 64 再合并 26 个节点中错误日志的共用时钟与复位检查，少退休 0.105G 条分支。两对耗时方向相反，均值由 36.772 升至 37.196 秒，周期增加 1.23%。四次均通过 NEMU difftest，独立计数确认轮次及顺序一致。保留原性能日志参数下沉版。 [局部回放与整机复测](../../ptmp/firrtl-ingest/F41/runtime-hotspots/README.md)

### 第 6 轮 · 正式发射器的日志参数下沉

通过 `GRHSIM_CPP_ENABLE=guard-write-arguments` 可启用正式实现，默认关闭。仅移动同一 Compute 超节点内专供一条 `$write` 使用的无副作用标量操作。容量 64 重发射覆盖 22 个节点及 1,198 个除法。小模型在 16 和 1,024 行函数预算下验证了日志开关、除零和共享的寄存器写入数据。抽取全部 22 个生成节点，在 `-O0` 和 `-O3` 下各对照了 5,632 次访问的任务调用次数、参数顺序及字节。 [开关与适用范围](../../wolvrix/docs/emit/grhsim-cpu-st-cpp.md#L104) · [小模型执行](../../ptmp/firrtl-ingest/F41/runtime-hotspots/native-fixture-run.log) · [生成代码回放](../../ptmp/firrtl-ingest/F41/runtime-hotspots/README.md)

| CoreMark 50k，串行 ABBA | 主机耗时（秒） | CPU 周期 (G) | 退休指令 (G) | 退休分支 (G) | 预测失败 (G) |
| --- | ---: | ---: | ---: | ---: | ---: |
| 容量 64 对照 | 37.722 / 37.730 | 192.601 | 117.466 | 8.444 | 3.524 |
| 正式发射器参数下沉 | 35.309 / 36.655 | 183.233 | 116.341 | 8.234 | 3.328 |

耗时均值由 37.726 降至 35.982 秒，下降 4.62%，CPU 周期下降 4.86%。四次均通过 NEMU difftest，独立计数为 100,103 次 eval、200,657 个定点轮次，轮次顺序摘要为 `e684f6f6d3865c46`。这次重发射改变了 333 个未改函数的翻译单元归属，复测包含编译和链接布局变化。正式发射仍在热入口为部分打印临时量初始化栈，之前与 GSIM 同批次的 35.322 秒来自把任务体提取到独立函数的生成代码实验。 [串行复测](../../ptmp/firrtl-ingest/F41/r04/capacity/paired-native-guard-write.log) · [轮次计数](../../ptmp/firrtl-ingest/F41/r04/capacity/capacity64-native-guard-write-rounds.log) · [函数布局核对](../../ptmp/firrtl-ingest/F41/runtime-hotspots/native-function-audit.log)

两档容量均启用正式日志优化时，容量 96 的守卫覆盖 12 个单任务节点和 824 个除法。两档各跑两次，与 GSIM 串行交错，六次均通过 NEMU difftest。两档的独立计数均为 200,657 轮，摘要同为 `e684f6f6d3865c46`。 [容量 96 回放](../../ptmp/firrtl-ingest/F41/runtime-hotspots/README.md) · [同批次硬件计数](../../ptmp/firrtl-ingest/F41/r04/capacity/paired-native-capacities.log) · [容量 96 轮次](../../ptmp/firrtl-ingest/F41/r04/capacity/capacity96-native-guard-write-rounds.log)

| CoreMark 50k | 主机耗时（秒） | CPU 周期 (G) | 退休指令 (G) | 退休分支 (G) | 预测失败 (G) |
| --- | ---: | ---: | ---: | ---: | ---: |
| GSIM 容量 15 | 21.270 / 23.477 | 114.250 | 79.564 | 4.470 | 2.162 |
| GRHSIM 容量 64、日志参数下沉 | 36.236 / 36.080 | 184.095 | 116.363 | 8.239 | 3.330 |
| GRHSIM 容量 96、日志参数下沉 | 36.901 / 35.642 | 184.622 | 122.100 | 8.042 | 3.340 |

容量 96 少退休 0.196G 条分支，指令多 4.93%，周期和平均耗时均增加约 0.3%。两对耗时方向相反，保留容量 64 作为性能对照。本批次 GSIM 耗时范围为 21.270–23.477 秒，两次退休分支均接近 4.47G。

将容量 64 的正式实现和已有的日志任务体提取实验直接做 ABBA。正式实现两次耗时 36.565 / 36.018 秒，任务体提取实验为 36.592 / 35.286 秒。平均耗时下降 0.97%，周期下降 1.00%，两版均约 8.235G 条退休分支，四次通过 NEMU difftest。两对差值为 +0.027 和 −0.732 秒，二进制的函数布局也有变化，继续保留正式实现作为对照。 [任务体提取配对](../../ptmp/firrtl-ingest/F41/r04/capacity/paired-log-outlining.log)

### 第 7 轮 · 容量 64 的定向 Compute 内联

依据同一容量 64 日志任务体提取二进制的 IBS 调用样本，在 8 个翻译单元的现有活动位守卫中内联 92 个调用点。用未内联的任务体提取版做对照，四次 CoreMark 20k 均通过 NEMU difftest。对照两次耗时 12.169 / 12.794 秒、62.232 / 65.679G 周期，候选为 12.149 / 12.131 秒、62.102 / 62.062G 周期，退休分支均约 2.74G。第一对只差 20 毫秒，第二次对照主导了均值差异。 [调用点清单](../../ptmp/firrtl-ingest/F41/compute-dispatch/capacity64-inline-nodes/inlined-nodes.tsv) · [20k 逐次硬件计数](../../ptmp/firrtl-ingest/F41/compute-dispatch/capacity64-inline-screen20k.log)

同一对照和候选完成 50k 串行 ABBA，四次均通过 NEMU difftest。对照耗时 36.531 / 35.302 秒、186.514 / 179.620G 周期，候选耗时 36.569 / 36.071 秒、186.739 / 184.034G 周期。实际耗时均值增加 1.12%，周期增加 1.27%，退休分支只少 0.0039G。结束这一内联方案。 [50k 逐次硬件计数](../../ptmp/firrtl-ingest/F41/compute-dispatch/capacity64-inline-screen50k.log)

### 第 7 轮 · 容量 128 的正确性复核

对原布局的 ALU4 Compute 节点做单函数回放，复现了 Clang 22.1.2 后端生成的 `kshiftrw` 读取尚未由该函数写入的 `%k0`。保持模型输入相同，只改调用前的 `%k0`，即可切换四个部分积的结果。保留四处 ICache 宽切片函数，并仅在 TU147 和 TU148 禁用机器调度后，容量 128 完成 CoreMark 50k NEMU difftest。新二进制的独立计数同样是 100,103 次 eval、200,657 轮，顺序摘要为 `e684f6f6d3865c46`。 [诊断和回放](../../ptmp/firrtl-ingest/F41/r04/capacity/compute-shape.md) · [50k 功能输出](../../ptmp/firrtl-ingest/F41/r04/capacity/failure-trace/capacity128-no-misched-50k/run.log) · [独立轮次](../../ptmp/firrtl-ingest/F41/r04/capacity/failure-trace/capacity128-no-misched-rounds/run.log)

在 CPU 2 串行配对容量 64、128、128、64。两档均关闭日志参数下沉，四次都通过 NEMU difftest。表中容量 128 包含上述两个编译器变通。该批次与容量 64 PGO 构建重叠，绝对耗时用于初筛。 [逐次硬件计数](../../ptmp/firrtl-ingest/F41/r04/capacity/paired-misched.log) · [同期构建记录](../../ptmp/firrtl-ingest/F41/r04/capacity/capacity64-native-guard-write-pgo/profiled/logs/xs_firrtl_stage_f41-pgo-profiled.jsonl)

| CoreMark 50k | 主机耗时（秒） | CPU 周期 (G) | 退休指令 (G) | 退休分支 (G) | 预测失败 (G) |
| --- | ---: | ---: | ---: | ---: | ---: |
| 容量 64 | 42.717 / 37.828 | 201.056 | 117.458 | 8.443 | 3.523 |
| 容量 128，加编译器变通 | 44.360 / 39.046 | 208.912 | 127.705 | 8.168 | 3.490 |

容量 128 两对均更慢，耗时均值上升 3.55%，周期上升 3.91%。少退休 0.274G 条分支的同时多退休了 10.247G 条指令。保留容量 64 作为性能对照。

### 第 7 轮 · LLVM PGO

将容量 64 正式日志参数下沉版的生成 C++ 和头文件原样复制到独立构建目录。两阶段沿用 `-O3 -march=native -fno-strict-aliasing`。Clang 22.1.2 在插桩编译 TU30 的 `sn_2374_chunk27` 时发生 X86 指令选择崩溃，两个阶段均从对照版 archive 复用 TU30 原对象。插桩版在 CoreMark 30k 通过 NEMU difftest，训练数据覆盖 67,383 个函数。运行时收益用训练前缀之外的 CoreMark 50k 完整测量判断。 [Make 入口](../../ptmp/firrtl-ingest/F41/r04/capacity/Makefile.pgo) · [编译器崩溃](../../ptmp/firrtl-ingest/F41/r04/capacity/capacity64-pgo-build.log) · [训练输出](../../ptmp/firrtl-ingest/F41/r04/capacity/capacity64-native-guard-write-pgo/instrumented-model/train-30000.log)

| CoreMark 50k 串行 ABBA | 主机耗时（秒） | CPU 周期 (G) | 退休指令 (G) | 退休分支 (G) | 预测失败 (G) |
| --- | ---: | ---: | ---: | ---: | ---: |
| 容量 64 正式日志参数下沉 | 36.639 / 36.579 | 186.783 | 116.348 | 8.236 | 3.329 |
| 同源码加 LLVM PGO | 21.318 / 21.320 | 107.726 | 110.089 | 8.898 | 0.910 |

四次都通过 NEMU difftest。平均耗时减少 41.77%，CPU 周期减少 42.33%。退休分支增加 8.04%，预测失败次数下降 72.65%，失败率由 40.42% 降至 10.23%。ELF 的 `.text` 段由 79.8 MB 增至 102.1 MB。 [50k 逐次硬件计数](../../ptmp/firrtl-ingest/F41/r04/capacity/paired-pgo.log) · [实际构建](../../ptmp/firrtl-ingest/F41/r04/capacity/capacity64-pgo-selective.log)

| 同机 CoreMark 50k 串行 ABBA | 主机耗时（秒） | CPU 周期 (G) | 退休指令 (G) | 退休分支 (G) | 预测失败 (G) |
| --- | ---: | ---: | ---: | ---: | ---: |
| GSIM 容量 15，非 PGO | 20.908 / 21.217 | 107.360 | 79.546 | 4.467 | 2.162 |
| GRHSIM 容量 64，加 LLVM PGO | 21.264 / 20.732 | 106.254 | 110.086 | 8.897 | 0.909 |

两档各两次均通过 NEMU difftest。平均耗时仅差 0.065 秒，两组配对方向相反。独立计数确认 GRHSIM PGO 版仍执行 100,103 次 eval、200,657 个定点轮次，顺序摘要为 `e684f6f6d3865c46`。退休分支相差 4.430G。第 7 至 9 轮沿用该 PGO 构建验证编译器及生成代码候选。 [同批次逐次硬件计数](../../ptmp/firrtl-ingest/F41/r04/capacity/paired-pgo-gsim-rounds-sample.log) · [独立轮次](../../ptmp/firrtl-ingest/F41/r01/results/capacity64-native-guard-write-pgo-rounds-counters/counts.txt)

以各自的 50k IBS 捕获估算，PGO 前后 Compute 条件跳转约为 1.99G 和 3.34G，调用和返回合计由约 1.15G 降至 0.67G。非 PGO 采样来自日志任务体提取版，因此差值包含发射和布局差异。PGO 二进制中可逐地址对应到 `$fatal` 的两级检查约占 0.303G 条，前置检查约占 0.192G 条。优先验证同一边沿和相邻纯检查的合并，并核对首次失败的诊断。 [分支归因和汇编地址](../../ptmp/firrtl-ingest/F41/r04/capacity/pgo-branch-audit.md)

### 第 7 轮 · ROB RAB 候选值按 `isCommit` 求值

七个热点超节点在 `isCommit` 判断前分别读取并计算 352 个 commit 候选和 352 个 walk 候选，第八个提前计算 352 个仅供 commit 使用的候选。逐个核对 5,280 条赋值、`chunkFrame` 字段和两个分支的消费者后，把这些赋值移到原有分支里的读取点之前。容量 64 正式日志参数下沉版只重编 TU27 和 TU28 的模型对象。用实际对象文件及原布局回放 2,048 组输入，覆盖两个分支，八个边界输出、三个 shadow 字、一个 pending 字及本地活动标志逐项一致。 [变换与约束](../../ptmp/firrtl-ingest/F41/compute-dispatch/prepare-rab-candidates.py) · [原布局回放](../../ptmp/firrtl-ingest/F41/compute-dispatch/rab-replay.log)

现有私有 mux 区域分析从外层 `isCommit` mux 的两臂向上追踪值的生产者，遇到内层 `grh.mux` 就停止。候选中的标量 mux 由此留在守卫外。在 `sn_2169` 的生成代码里，`o1967928` 和 `o1967931` 都读取 Compute 边界上的使能和数据，按使能选择数据或常量零，结果只供 `isCommit` 的真臂使用。后续函数切分把这些值放进 `chunkFrame`，因此代码重写通过对应分块追踪其消费者。 [发射器分析](../../wolvrix/lib/emit/grhsim/cpu-st-cpp.cpp#L2217) · [生成代码](../../ptmp/firrtl-ingest/F41/r04/capacity/capacity64-native-guard-write/model/grhsim_SimTop_tu27.cpp#L18448)

四次串行 CoreMark 50k 均通过 NEMU difftest。无 PGO 对照耗时 36.610 / 35.992 秒，候选 36.513 / 35.284 秒。平均耗时从 36.301 降至 35.899 秒（−1.11%），CPU 周期从 185.179G 降至 183.064G（−1.14%）。平均退休指令从 116.339G 降至 116.028G，退休分支从 8.234G 降至 8.217G，预测失败从 3.329G 降至 3.311G。两次配对分别缩短 97 和 708 毫秒，收益仍待更多配对验证。 [50k 逐次硬件计数](../../ptmp/firrtl-ingest/F41/compute-dispatch/capacity64-rab-candidates-screen50k.log) · [复现入口](../../ptmp/firrtl-ingest/F41/compute-dispatch/rab-candidates.md)

沿用原 PGO 训练 profile 重编这两个 TU 后，四次 50k 均通过 NEMU difftest。对照耗时 21.386 / 21.301 秒，候选 21.179 / 21.282 秒。平均耗时由 21.344 降至 21.231 秒，周期由 107.849G 降至 107.272G，少退休约 0.019G 条分支。两对只差 207 和 19 毫秒，暂保留为小收益候选。部分运行与 Commit 局部编译重叠。 [PGO 配对](../../ptmp/firrtl-ingest/F41/r04/capacity/paired-pgo-rab.log) · [PGO 增量构建](../../ptmp/firrtl-ingest/F41/r04/capacity/capacity64-pgo-rab-build.log)

### 第 7 轮 · Commit 标量掩码发布复测

基于稳定写口和状态身份选择同使能的连续标量写口。PGO 候选覆盖 49 个分块的 1,884 个写口。在原脏位守卫内共用使能，按原顺序更新各状态，再一次发布本组的变化掩码。4,096 组局部回放的状态、活动位、下一轮请求和软件计数一致。两处代表性分块的静态条件跳转各由 92 条降至 1 条。候选的 49 个改动函数与旧训练 profile 的哈希失配，Clang 对它们使用普通优化。 [真实写口与回放](../../ptmp/firrtl-ingest/F41/commit-pgo-overlay/README.md)

四次 CoreMark 50k 均通过 NEMU difftest。PGO 对照耗时 21.214 / 21.273 秒，候选 21.504 / 21.257 秒。平均退休分支从 8.897G 降到 8.763G，少约 0.135G，预测失败增加约 0.009G，平均耗时和 CPU 周期分别增加 0.65% 和 0.72%。较窄的非 PGO 版也通过了四次 difftest，少退休约 0.025G 条分支，两次候选耗时均超过 67 秒，非 PGO 同批有局部编译重叠。保留现有 PGO 基准。 [PGO 配对](../../ptmp/firrtl-ingest/F41/commit-pgo-overlay/paired-pgo-masked.log) · [非 PGO 配对](../../ptmp/firrtl-ingest/F41/commit-pgo-overlay/paired-masked.log)

### 第 7 轮 · 相邻 `$fatal` 共享边沿守卫

在五个热点翻译单元内，把 763 个相邻 `$fatal` 守卫合并为 158 组。每组只读取已有的标量失败条件，在原位置检查共用边沿和任一失败，再按原顺序进入各自的诊断体。原任务调用和参数构造原样保留。局部布尔检查覆盖八项条件和边沿的 512 种组合。沿用旧 profile 使 109 个修改函数的 profile 哈希失配。 [生成代码变换](../../ptmp/firrtl-ingest/F41/compute-dispatch/prepare-fatal-guards.py) · [构建与逐次计数](../../ptmp/firrtl-ingest/F41/r04/capacity/paired-pgo-fatal.log)

四次 CoreMark 50k 均通过 NEMU difftest。对照耗时 21.181 / 21.103 秒，候选 21.457 / 21.387 秒。退休分支少约 0.062G，预测失败增加 0.014G，平均耗时和 CPU 周期均增加约 1.3%。重训独立 profile 后再比较机制本身的收益。 [50k 配对](../../ptmp/firrtl-ingest/F41/r04/capacity/paired-pgo-fatal.log)

使用相同 30k 前缀重训并重编上述五个翻译单元，其余模型对象继续复用对照版。改动函数的 profile 全部匹配。四次 50k 均通过 NEMU difftest。对照耗时 20.930 / 21.321 秒，候选 21.329 / 21.060 秒。候选少退休约 0.064G 条，预测失败也少约 0.020G，平均耗时增加 0.33%，周期增加约 0.17%。两组方向相反，继续保留原 PGO 基准。 [重训及 50k 复测](../../ptmp/firrtl-ingest/F41/r04/capacity/paired-pgo-fatal-trained.log)

### 第 7 轮 · Commit 单字派发条件

对 1,635 处单字派发，在原位置读取实时脏字，将边沿条件和 `dirty != 0` 合为布尔按位运算。块调用以及读取相对前序块的顺序一致。使用原训练 profile，10 个改动 dispatcher 分块的哈希失配。四次 CoreMark 50k 均通过 NEMU difftest。对照耗时 21.197 / 21.103 秒，候选 21.892 / 21.452 秒。退休分支少 0.036G，预测失败多 0.081G，平均耗时增加 2.47%，CPU 周期增加 2.58%。保留现有守卫。 [生成代码变换](../../ptmp/firrtl-ingest/F41/r04/capacity/prepare-commit-dispatch.py) · [局部构建](../../ptmp/firrtl-ingest/F41/r04/capacity/pgo-commit-dispatch-build.log) · [50k 配对](../../ptmp/firrtl-ingest/F41/r04/capacity/paired-pgo-commit-dispatch.log)

### 第 8 轮 · 容量 64 Compute 派发掩码普查

在 4,290 个 pending 字节真正开始派发的位置，逐字节记录全部 256 种掩码的频次及相邻非零掩码的重复次数。该 CoreMark 50k 运行通过 NEMU difftest。仅统计使用局部活动字节的全宽路径，按每次未命中增加一次检查、每次命中去掉原八次位检查估算。全满直跑约 0.084G，逐位稀疏跳表按每个进入时置位耗三条分支估算约 0.066G，后者尚未扣除本轮后续唤醒。对每字节选择最常见的、且其活跃节点不会追加唤醒掩码外节点的掩码，估计约 0.233G。最高的 768 字节贡献约 0.175G，作为首个整机候选。回退仍按原位序实时检查。上述数字来自源码执行形态，机器码的净变化用 PGO 配对硬件计数确认。 [普查结果](../../ptmp/firrtl-ingest/F41/compute-dispatch/capacity64-dispatch-census-run.log) · [逐字节数据](../../ptmp/firrtl-ingest/F41/compute-dispatch/capacity64-dispatch-census/mask-summary.tsv) · [Make 入口](../../ptmp/firrtl-ingest/F41/compute-dispatch/Makefile.capacity64)

用旧 profile 重编 124 个翻译单元后，129 个函数的控制流哈希失配。四次 CoreMark 50k 全部通过 NEMU difftest。对照耗时 21.223 / 21.020 秒，候选为 22.444 / 23.180 秒。退休分支由 8.897G 增到 9.031G，预测失败由 0.909G 增到 1.086G。另用相同 30k 输入重训，以测有匹配 profile 时的净变化。候选选择来自对 50k 负载本身的普查。 [首次配对](../../ptmp/firrtl-ingest/F41/compute-dispatch/capacity64-dispatch-common-768-paired.log) · [增量编译](../../ptmp/firrtl-ingest/F41/compute-dispatch/capacity64-dispatch-common-768-build.log)

重训后，第一批配对的候选均值为 21.582 秒，对照为 21.934 秒。后续串行复测中，候选均值为 21.371 秒，对照为 21.280 秒，退休分支均值从 8.900G 降至 8.712G。两批耗时方向相反。独立计数确认候选的 200,657 个定点轮次及轮次顺序摘要与原 PGO 基准一致。 [重训配对](../../ptmp/firrtl-ingest/F41/compute-dispatch/capacity64-dispatch-common-768-trained-paired.log) · [串行复测与轮次](../../ptmp/firrtl-ingest/F41/compute-dispatch/capacity64-round8-serial.log)

### 第 8 轮 · PGO 选择指令的 x86 降低

在相同生成源码、相同 profile、相同 TU30 对象下，全量关闭 LLVM `SelectOptimize` 后，ELF `.text` 段逐字节相同。四个热点翻译单元另测 `-disable-cgp-select2branch` 和 `-x86-cmov-converter=false`，静态分支变化集中在 TU28 和 TU120。前者条件跳转由 659 条降到 81 条，后者由 5,103 条降到 648 条，两者的 `cmov` 均增加。TU48、TU256 的条件跳转略增。编译器选项效果以整机退休分支、预测失败及耗时为准。 [SelectOptimize 构建](../../ptmp/firrtl-ingest/F41/r04/capacity/pgo-no-select-opt-build.log) · [定向反汇编统计](../../ptmp/firrtl-ingest/F41/r04/capacity/codegen-probe.log)

在容量 64 PGO 构建中同时使用 `-disable-cgp-select2branch` 和 `-x86-cmov-converter=false`。两组 CoreMark 50k 配对均通过 NEMU difftest。平均耗时下降 3.1%，CPU 周期下降 3.0%，退休分支下降 16.7%。独立计数核对了 100,103 次 eval、200,657 个定点轮次及顺序摘要 `e684f6f6d3865c46`，与原 PGO 基准一致。 [构建日志](../../ptmp/firrtl-ingest/F41/r04/capacity/pgo-no-select-branch-build.log) · [50k 串行复测](../../ptmp/firrtl-ingest/F41/compute-dispatch/capacity64-round8-serial.log) · [独立轮次](../../ptmp/firrtl-ingest/F41/r04/capacity/pgo-no-select-branch-rounds-run.log)

| CoreMark 50k | 主机耗时（秒） | CPU 周期 (G) | 退休分支 (G) | 预测失败 (G) |
| --- | ---: | ---: | ---: | ---: |
| 原 PGO 基准 | 21.252 / 21.307 | 107.443 | 8.900 | 0.911 |
| PGO 加两项编译器选项 | 20.310 / 20.928 | 104.218 | 7.415 | 0.864 |
| 组合复测对照，PGO 加两项编译器选项 | 21.084 / 20.870 | 106.128 | 7.419 | 0.865 |
| 再叠加常见掩码派发 | 21.355 / 20.939 | 107.027 | 7.346 | 0.866 |

组合版使用重训的派发 profile 重编改动的翻译单元。四次运行均通过 NEMU difftest。组合版平均少退休 0.073G 条分支，两组主机耗时分别增加 0.271 秒和 0.069 秒，平均 CPU 周期增加 0.85%。本轮保留单独使用两项编译器选项的候选作为性能对照。 [组合构建](../../ptmp/firrtl-ingest/F41/compute-dispatch/capacity64-dispatch-common-768-codegen-build.log) · [组合配对](../../ptmp/firrtl-ingest/F41/compute-dispatch/capacity64-dispatch-common-768-codegen-paired.log)

### 第 9 轮 · GSIM 也启用 LLVM PGO

复用 F39 容量 15 对照的生成源码，通过 difftest 的 `emu-gsim` 目标，以 Clang 22.1.2 做 LLVM IR PGO，关闭 BOLT。GSIM 与现有 GRHSIM PGO 候选都使用同一 CoreMark 镜像的前 30k 模拟器周期训练。编译结束后，固定 CPU 2，按 GSIM 基准、GSIM PGO、GRHSIM PGO、GRHSIM PGO、GSIM PGO、GSIM 基准的顺序串行测量 CoreMark 50k。六次均通过 NEMU difftest，到达 50,001 模拟器周期。两种 GSIM 构建均提交 73,584 条客体指令，GRHSIM 提交 73,580 条。 [构建日志](../../ptmp/firrtl-ingest/F41/gsim-pgo/build-30k.log) · [训练日志](../../ptmp/firrtl-ingest/F41/gsim-pgo/build/gsim-compile/pgo/1795912789.log) · [逐次硬件计数](../../ptmp/firrtl-ingest/F41/gsim-pgo/paired-50k.log)

| CoreMark 50k | 主机耗时（秒，两次） | 主机耗时均值（秒） | CPU 周期 (G) | 退休指令 (G) | 退休分支 (G) | 预测失败 (G) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| GSIM 容量 15，无 PGO | 20.884 / 21.277 | 21.081 | 107.245 | 79.561 | 4.470 | 2.162 |
| GSIM 容量 15，LLVM PGO | 11.395 / 11.531 | 11.463 | 57.670 | 84.369 | 6.883 | 0.324 |
| GRHSIM 容量 64，LLVM PGO 加两项 x86 后端选项 | 21.383 / 20.955 | 21.169 | 106.848 | 108.660 | 7.419 | 0.865 |

GSIM 开启 PGO 后，耗时下降 45.6%，退休分支增加 54.0%，预测失败减少 85.0%，失败率由 48.4% 降至 4.7%。两边都开 PGO 时，GRHSIM 耗时为 GSIM 的 1.85 倍，多退休 7.8% 的分支和 28.8% 的指令，预测失败次数是 GSIM 的 2.67 倍。此前 21 秒级耗时相近的结论对应只给 GRHSIM 开 PGO 的配置。F41 整机基准和候选验收采用两端无 PGO 的配置。

### 第 10 轮 · 容量 64 的整机发射器内联

F40 已验证把计算体直接发进活动位守卫的写法。F41 的容量对照关闭了发射器内联，第 7 轮只内联了 92 个调用点。本轮从同一第四次 DCE 检查点重发射容量 64 的正式日志参数下沉版，只切换 `inline-supernodes`，两侧关闭 PGO。生成代码中的独立 `sn_N` 函数由 34,318 个降为零。沿用 1,024 行函数预算，Compute 批次入口由 179 个增至 4,244 个。`p_compute` 仍检查各批次的 pending，批次内部分较大的计算体被拆入 `_chunk` 辅助函数。 [F40 整机内联](F40-generated-cpp-performance-review.md#714-按-gsim-方式消费-pending-字节) · [发射与构建](../../ptmp/firrtl-ingest/F41/r04/capacity/capacity64-native-inline-launch.log) · [活动位守卫内的计算体](../../ptmp/firrtl-ingest/F41/r04/capacity/capacity64-native-inline/model/grhsim_SimTop_tu1.cpp#L10773) · [批次入口守卫](../../ptmp/firrtl-ingest/F41/r04/capacity/capacity64-native-inline/model/grhsim_SimTop_tu259.cpp#L2778)

| CoreMark 50k，CPU 2 串行 ABBA | 主机耗时（秒） | CPU 周期 (G) | 退休指令 (G) | 退休分支 (G) | 预测失败 (G) |
| --- | ---: | ---: | ---: | ---: | ---: |
| 容量 64，独立超节点函数 | 36.667 / 35.976 | 185.043 | 116.366 | 8.239 | 3.328 |
| 容量 64，发射器内联 | 41.559 / 42.891 | 216.915 | 116.944 | 9.023 | 3.916 |

四次均通过 NEMU difftest。两版激活统计中的图规模和激活边计数一致，Commit 统计逐字节一致。独立计数版同为 100,103 次 eval、200,657 个定点轮次及顺序摘要 `e684f6f6d3865c46`。当前内联实现平均耗时增加 16.3%，退休分支增加 9.5%。这组对照包含批次粒度和辅助函数布局变化的开销。 [整机配对](../../ptmp/firrtl-ingest/F41/r04/capacity/paired-native-inline.log) · [独立轮次](../../ptmp/firrtl-ingest/F41/r04/capacity/capacity64-native-inline-rounds.log)

### 第 11 轮 · 按 GSIM 的源码体积切分 Compute

容量 64 的 GRHSIM 开启发射器内联，按约 8 MiB 的生成源码在完整 pending 字节之间分段。`p_compute` 按顺序直接调用各段，每段内部检查 pending 字节和活动位，并在活动位守卫下执行计算。生成 452 个 Compute 段，最长 132,028 行。Compute 段内没有 `_chunk` 辅助调用。使用同一第四次 DCE 检查点、同一 Commit 配置和 Clang 22.1.2，关闭 PGO。GSIM 的构建使用 8 MiB 的源文件预算，本轮 GRHSIM 用该值作为 Compute 段的目标，局部变量仍由 GRHSIM 的函数写入器发射在段入口。 [构建命令](../../ptmp/firrtl-ingest/F41/r04/capacity/inline-segment-launch.log) · [顺序调用](../../ptmp/firrtl-ingest/F41/r04/capacity/capacity64-native-inline-segment/model/grhsim_SimTop_tu451.cpp#L12517) · [段内计算](../../ptmp/firrtl-ingest/F41/r04/capacity/capacity64-native-inline-segment/model/grhsim_SimTop_tu1.cpp#L22219)

| CoreMark 50k，CPU 2 串行 ABBA | 主机耗时（秒） | CPU 周期 (G) | 退休指令 (G) | 退休分支 (G) | 预测失败 (G) |
| --- | ---: | ---: | ---: | ---: | ---: |
| 容量 64，独立超节点函数 | 36.693 / 36.563 | 186.831 | 116.373 | 8.240 | 3.329 |
| 容量 64，按约 8 MiB 分段内联 | 44.791 / 43.117 | 223.719 | 107.293 | 8.021 | 3.788 |

四次均通过 NEMU difftest。独立计数确认 200,657 个定点轮次及顺序摘要 `e684f6f6d3865c46` 与基准一致。分段版平均耗时增加 20.0%，CPU 周期增加 19.7%，退休分支减少 2.7%，预测失败增加 13.8%。第 10 轮 1,024 行内联版平均 42.225 秒，本轮分段版平均 43.954 秒，两个内联版本的数据来自不同批次。F41 继续使用独立超节点函数的配置作为性能基准。 [整机配对](../../ptmp/firrtl-ingest/F41/r04/capacity/paired-native-inline-segment.log) · [独立轮次](../../ptmp/firrtl-ingest/F41/r04/capacity/capacity64-native-inline-segment-rounds.log)

复用容量实验 Makefile 的 `emit build` 目标时，传入 `GRHSIM_CPP_DISABLE=` 启用发射器内联，传入 `F38_INLINE_COMPUTE_SEGMENT_BYTES=8388608` 启用源码体积切分。容量 64 版在 `FEATURES` 中加 `guard-write-arguments`，容量 15 版使用原基准的 `FEATURES`。发射测试及跨 pending 字节唤醒、DPI 异常后恢复 pending 的两项定向运行均通过。 [容量实验 Makefile](../../ptmp/firrtl-ingest/F41/r04/capacity/Makefile) · [F38 参数入口](../../Makefile#L908) · [测试日志](../../ptmp/firrtl-ingest/F41/r04/capacity/inline-segment-test.log)

### 第 12 轮 · 容量 15 的 8 MiB 分段内联

沿用第 4 轮容量 15 基准的检查点和发射开关，两档 GRHSIM 均关闭日志参数下沉。候选把 Compute 改为约 8 MiB 分段内联，生成 470 个段，最长 141,250 行。两档 Compute 超节点、激活边和 Commit 统计一致。三档构建均关闭 PGO，编译完成后在 CPU 2 上交错运行，各两次。六次均通过 NEMU difftest。 [构建日志](../../ptmp/firrtl-ingest/F41/r04/capacity/capacity15-inline-segment-launch.log) · [逐次硬件计数](../../ptmp/firrtl-ingest/F41/r04/capacity/paired-capacity15-inline-segment.log)

| CoreMark 50k，容量 15 | 主机耗时（秒） | 平均耗时（秒） | CPU 周期 (G) | 退休指令 (G) | 退休分支 (G) | 预测失败 (G) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| GSIM | 22.149 / 21.388 | 21.769 | 109.787 | 79.695 | 4.498 | 2.166 |
| GRHSIM，独立超节点函数 | 41.521 / 40.379 | 40.950 | 209.592 | 110.525 | 9.885 | 4.223 |
| GRHSIM，按约 8 MiB 分段内联 | 68.593 / 64.564 | 66.579 | 339.215 | 107.260 | 10.858 | 6.164 |

容量 15 分段内联使耗时增加 62.6%，达到同批 GSIM 的 3.06 倍。相对独立函数版，CPU 周期增加 61.8%，退休指令减少 3.0%，退休分支增加 9.9%，预测失败增加 46.0%。独立计数与基准同为 100,103 次 eval、200,657 个定点轮次，轮次顺序摘要为 `e684f6f6d3865c46`。独立函数版可用一次 64 位检查跳过连续 8 个全空的 pending 字节，分段内联版逐字节检查。容量 15 的 pending 字节数为 12,246，容量 64 为 4,290。 [独立轮次](../../ptmp/firrtl-ingest/F41/r04/capacity/capacity15-inline-segment-rounds.log) · [独立函数版派发](../../ptmp/firrtl-ingest/F41/r04/capacity/capacity15/model/grhsim_SimTop_tu221.cpp#L14616) · [分段内联版派发](../../ptmp/firrtl-ingest/F41/r04/capacity/capacity15-inline-segment/model/grhsim_SimTop_tu1.cpp#L25098)

另跑两次 50k 用户态采样，两版各一次，均通过 NEMU difftest。按符号归类后，Compute 约占新增采样周期的 96%。IPC 按上表的整机配对值折算，由 0.527 降到 0.316。 [独立函数版采样](../../ptmp/firrtl-ingest/F41/r01/results/capacity15-phases/phases.tsv) · [分段内联版采样](../../ptmp/firrtl-ingest/F41/r01/results/capacity15-inline-segment-phases/phases.tsv)

| 用户态采样权重 | 独立函数 CPU 周期 (G) | 分段内联 CPU 周期 (G) | 独立函数预测失败 (G) | 分段内联预测失败 (G) |
| --- | ---: | ---: | ---: | ---: |
| Compute 派发和计算体 | 119.0 | 250.3 | 1.825 | 3.626 |
| Commit、状态采样和 sibling 标脏 | 89.6 | 95.3 | 2.350 | 2.484 |
| 其余模型函数、测试框架和库 | 3.3 | 3.3 | 0.029 | 0.027 |

实验采用了相近的源码体积目标，并把计算体放进活动位守卫。GSIM 在发射一个新的整字节守卫前检测当前源文件大小，超过 8 MiB 阈值时换文件并开始新的 `subStep`。GRHSIM 在完整 pending 字节之间切分 Compute 段，每个定点轮次调用全部 470 个段。以 12,246 个 pending 字节乘 200,657 轮，估算有 2.457G 次源码级整字节检查。GSIM 的 10,552 个活动字节中，10,519 个有整字节守卫，另 33 个字节含始终执行的节点，直接检查其中需要守卫的活动位。10,519 个守卫乘 50,001 次 `step()` 约为 0.526G 次。相同模拟窗口内，GRHSIM 的整字节检查约为 GSIM 的 **4.67 倍**。该比值按生成源码和执行次数估算。 [GRHSIM 段调用](../../ptmp/firrtl-ingest/F41/r04/capacity/capacity15-inline-segment/model/grhsim_SimTop_tu447.cpp#L8823) · [GSIM 活动字节发射](../../reference/gsim/src/cppEmitter.cpp#L1009) · [GSIM 文件切分](../../reference/gsim/src/cppEmitter.cpp#L1129) · [GSIM 构建参数](../../Makefile#L4207) · [GSIM 字节检查归因](../../ptmp/firrtl-ingest/F41/gsim-ibs-attribution/README.md#L19)

GRHSIM 把许多临时量声明在段入口。热段 `compute_active_batch_466` 的函数序言预留 82,312 字节栈空间，在第一个 pending 检查前执行 320 条栈清零指令。GSIM 的 `subStep98` 在函数序言后即读活动字节，计算临时量声明在活动位守卫内，并给活动字节和活动位加了 `unlikely`。逐字节扫描、入口清零和分支布局各自的耗时贡献仍待单项配对。 [GRHSIM 热段源码](../../ptmp/firrtl-ingest/F41/r04/capacity/capacity15-inline-segment/model/grhsim_SimTop_tu445.cpp#L36) · [GRHSIM 入口反汇编](../../ptmp/firrtl-ingest/F41/r04/capacity/capacity15-inline-batch466-prologue.asm) · [GSIM 入口反汇编](../../ptmp/firrtl-ingest/F41/r04/capacity/gsim15-substep98-prologue.asm) · [GSIM 活动位检查](../../ptmp/firrtl-ingest/F39/capacity15/gsim15/gsim-compile/model/SimTop100.cpp#L2)

### 第 13 轮 · 无 PGO 基准的分阶段归因

用容量 64 的正式日志参数下沉版及容量 15 的 GSIM，关闭两侧 PGO，固定 CPU 2，以 GSIM、GRHSIM、GRHSIM、GSIM 的顺序运行 CoreMark 50k。四次硬件计数及另外四次用户态采样均通过 NEMU difftest，达到各引擎此前确认的 50,001 模拟器周期终点。下表为两次 `perf stat` 均值，缓存及 TLB 项使用用户态事件。 [逐次耗时和硬件计数](../../ptmp/firrtl-ingest/F41/r04/capacity/no-pgo-baseline-attribution.log) · [测量入口及终点检查](../../ptmp/firrtl-ingest/F41/r01/profile.sh)

| CoreMark 50k，无 PGO | 主机耗时（秒，两次） | CPU 周期 (G) | L1D load misses (G) | L1I load misses (G) | iTLB load misses (G) |
| --- | ---: | ---: | ---: | ---: | ---: |
| GSIM 容量 15 | 21.427 / 21.314 | 108.349 | 2.012 | 0.364 | 0.274 |
| GRHSIM 容量 64，正式日志参数下沉 | 36.560 / 36.036 | 184.088 | 3.453 | 1.002 | 0.323 |
| GRHSIM / GSIM | 1.70× | 1.70× | 1.72× | 2.75× | 1.18× |

分阶段值按两组独立的 `perf record` 样本 period 加权，相对于各自的整机用户态样本。表中的 Compute 覆盖派发和超节点计算，Commit 覆盖块体、派发、轮前状态采样和 sibling 标脏。GSIM 的 `subStep` 同时覆盖活动位派发、计算与状态更新。 [GRHSIM 周期及缓存采样](../../ptmp/firrtl-ingest/F41/r01/results/capacity64-native-guard-write-phases-cache-f41/phases.tsv) · [GRHSIM 指令与分支采样](../../ptmp/firrtl-ingest/F41/r01/results/capacity64-native-guard-write-phases-instructions-f41/phases.tsv) · [GSIM 周期及缓存采样](../../ptmp/firrtl-ingest/F41/r01/results/gsim-phases-cache-f41/phases.tsv) · [GSIM 指令与分支采样](../../ptmp/firrtl-ingest/F41/r01/results/gsim-phases-instructions-f41/phases.tsv)

| 阶段及采样占比 | CPU 周期 | 退休指令 | 退休分支 | 预测失败 | L1D 缺失 | L1I 缺失 | iTLB 缺失 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| GRHSIM Compute 总计 | 50.80% | 81.38% | 40.91% | 32.81% | 47.79% | 51.52% | 56.01% |
| 其中独立 SuperNode | 45.10% | 74.39% | 35.70% | 28.81% | 42.19% | 46.51% | 49.15% |
| GRHSIM Commit 总计 | 47.75% | 16.49% | 56.88% | 66.58% | 47.25% | 47.98% | 42.89% |
| 其中 Commit 块体 | 38.68% | 11.99% | 44.44% | 53.95% | 43.14% | 43.72% | 34.91% |
| GSIM `subStep` | 98.63% | 98.92% | 96.67% | 99.33% | 95.42% | 99.22% | 98.99% |

GRHSIM 约 4.64G 的退休分支样本权重归于 Commit，其中约 3.62G 在块体。Compute 约 3.34G，独立 SuperNode 占其中约 2.91G。GSIM 的 `subStep` 约 4.28G。结合第 5 轮对 Commit 块体的 IBS 归因，写口操作数条件、提交状态比较和脏位检查都贡献了预测失败。L1I 缺失约为 GSIM 的 2.75 倍，在 GRHSIM 的 Compute 和 Commit 之间近乎均分。采样定位了各类事件，仍需单项配对测出它们各自消耗的 CPU 周期。同一 GRHSIM 二进制的两次 iTLB 计数为 0.381G 和 0.266G，均值仅作参考。 [第 5 轮 IBS](#第-5-轮--容量-64-稀疏-commit-与容量-128) · [缓存计数原始记录](../../ptmp/firrtl-ingest/F41/r04/capacity/no-pgo-baseline-attribution.log)

### 第 14 轮 · 无 PGO 下合并相邻 `$fatal` 守卫

在容量 64 的正式日志参数下沉版上复用第 7 轮的变换。五个翻译单元内将 763 个相邻 `$fatal` 检查合为 158 组，保持诊断顺序。仅重编这五个模型对象。在 CPU 2 串行运行 CoreMark 50k，四次均通过 NEMU difftest 并达到 GRHSIM 基准终点。 [无 PGO 构建](../../ptmp/firrtl-ingest/F41/r14/fatal-no-pgo/build.log) · [逐次硬件计数](../../ptmp/firrtl-ingest/F41/r14/paired-fatal.log)

| CoreMark 50k，无 PGO | 主机耗时（秒，两次） | CPU 周期 (G) | 退休指令 (G) | 退休分支 (G) | 预测失败 (G) |
| --- | ---: | ---: | ---: | ---: | ---: |
| 容量 64 正式日志参数下沉 | 36.691 / 36.520 | 186.729 | 116.368 | 8.239 | 3.330 |
| 相邻 `$fatal` 共享边沿 | 37.019 / 38.453 | 193.065 | 116.343 | 8.177 | 3.292 |

候选少退休 0.062G 条分支，少 0.038G 次预测失败。两对均变慢，分别多 0.328 秒和 1.933 秒，平均耗时增加 3.09%，CPU 周期增加 3.39%。保留当前基准。 [配对结果](../../ptmp/firrtl-ingest/F41/r14/paired-fatal.log)

### 第 14 轮 · 诊断分支的静态提示

在容量 64 的正式日志参数下沉版上，对 6,920 个 `$fatal` 守卫和 915 个 `$write` 守卫加入静态低概率提示。四次无 PGO CoreMark 50k 均通过 NEMU difftest。主机耗时均值从 **36.337 秒增至 73.511 秒**，CPU 周期从 185.175G 增至 383.798G。退休指令由 116.361G 增至 116.638G，退休分支由 8.238G 增至 8.309G，预测失败由 3.329G 降至 3.169G。IPC 从 0.628 降至 0.304。反汇编确认 `sn_34311` 的一组诊断体被移到集中冷路径。候选版的周期归属仍待采样确认。 [提示普查](../../ptmp/firrtl-ingest/F41/r14/hints/diagnostics-prepare.log) · [配对计数](../../ptmp/firrtl-ingest/F41/r14/paired-diagnostics.log)

### 第 14 轮 · 分段内联恢复 64 位 pending 预检

在容量 64 的 8 MiB 分段内联 C++ 中，从每个段的首个 pending 字节起，每连续八字节先做一次实时 64 位零检查。共加入 343 个完整字守卫，段末不足八字节的 1,546 个字节沿用原检查。进入非空字后逐字节读取实时 pending，保留组内及跨组前向唤醒的消费顺序。沿用原分段边界、节点体及 Commit。四次 CoreMark 50k 均通过 NEMU difftest。 [生成代码变换](../../ptmp/firrtl-ingest/F41/r14/inline/prepare-inline.py) · [候选构建及覆盖统计](../../ptmp/firrtl-ingest/F41/r14/inline/build-launch.log) · [逐次计数](../../ptmp/firrtl-ingest/F41/r14/paired-inline-word.log)

| CoreMark 50k，无 PGO | 主机耗时（秒，两次） | CPU 周期 (G) | 退休指令 (G) | 退休分支 (G) | 预测失败 (G) |
| --- | ---: | ---: | ---: | ---: | ---: |
| 容量 64，8 MiB 分段内联 | 43.451 / 43.382 | 220.712 | 107.288 | 8.020 | 3.790 |
| 分段内联加 64 位预检 | 39.426 / 39.394 | 200.859 | 106.013 | 7.626 | 3.435 |

平均耗时下降 **9.23%**，CPU 周期下降 9.00%，退休分支和预测失败分别下降 4.91% 和 9.37%。独立计数版仍为 100,103 次 eval、200,657 个定点轮次，摘要 `e684f6f6d3865c46`。候选平均 39.410 秒，高于此前批次独立超节点函数约 36 秒的水平。 [轮次计数](../../ptmp/firrtl-ingest/F41/r14/inline/rounds-run.log) · [独立函数版历史配对](../../ptmp/firrtl-ingest/F41/r04/capacity/paired-native-capacities.log)

早期多项并行全量构建被 `systemd-oomd` 终止。随后复用已构建的二进制、归档 C++ 和未改对象，每批只进行一项构建或运行。轮次计数版重编使用两个编译槽和 12 GiB 单进程虚拟地址空间上限。模拟器及 NEMU 需要大块虚拟地址映射，运行的峰值 RSS 单独记录。 [轮次构建资源](../../ptmp/firrtl-ingest/F41/r14/inline/rounds-prepare-resources.log) · [轮次运行资源](../../ptmp/firrtl-ingest/F41/r14/inline/rounds-run-resources.log)

发射器已提供 `guard-inline-compute-words` 开关，复用原有的 pending 字检查。生成测试和定向执行覆盖段尾、分段边界、同轮前向唤醒及 DPI 异常。原生发射与生成代码实验逐项匹配 452 个段、4,290 个字节守卫及 343 个整字守卫。 [开关文档](../../wolvrix/docs/emit/grhsim-cpu-st-cpp.md#L118) · [生成及定向执行日志](../../ptmp/firrtl-ingest/F41/r14/emitter-tests.log) · [守卫位置核对](../../ptmp/firrtl-ingest/F41/r14/inline/audit-native.log)

| 原生发射 CoreMark 50k，无 PGO | 主机耗时（秒，两次） | CPU 周期 (G) | 退休指令 (G) | 退休分支 (G) | 预测失败 (G) |
| --- | ---: | ---: | ---: | ---: | ---: |
| 容量 64，8 MiB 分段内联 | 44.949 / 44.923 | 228.973 | 107.313 | 8.024 | 3.787 |
| 分段内联加 64 位预检 | 39.833 / 39.491 | 201.815 | 106.028 | 7.628 | 3.438 |

四次均通过 NEMU difftest。原生候选平均耗时和 CPU 周期分别下降 **11.74%** 和 11.86%，退休分支减少 4.94%，预测失败减少 9.20%。独立计数与对照同为 100,103 次 eval、200,657 个定点轮次，顺序摘要为 `e684f6f6d3865c46`。预检优化后的分段内联耗时仍高于独立超节点函数历史基准。原生发射峰值 RSS 为 18.51 GiB，双槽编译的最大单进程 RSS 为 1.21 GiB。两侧配对和轮次校验未增加宿主机 `oom_kill` 计数。 [原生配对计数](../../ptmp/firrtl-ingest/F41/r14/paired-native-inline-word.log) · [轮次计数](../../ptmp/firrtl-ingest/F41/r14/native-inline-word-rounds.log) · [发射资源](../../ptmp/firrtl-ingest/F41/r14/native-inline-word-emit-resources.log) · [构建资源](../../ptmp/firrtl-ingest/F41/r14/native-inline-word-build-resources.log)

### 第 14 轮 · 内联临时量局部化

单独把只在一个活动位守卫内引用的 6,200,235 个平凡临时量移入各自守卫，覆盖 452 个段。热段 449 在首个 pending 检查前的连续栈清零消失，函数入口仍预留 82,680 字节栈空间，原来是 88,280 字节。四次无 PGO CoreMark 50k 均通过 NEMU difftest。退休指令从 107.298G 降到 104.868G，预测失败约 3.79G。两对耗时变化分别为 −0.443 和 +0.967 秒，均值从 44.113 升至 44.375 秒。单独采用这项局部化的耗时收益仍未观察到。 [变换覆盖统计](../../ptmp/firrtl-ingest/F41/r14/inline/scope-launch.log) · [热段入口反汇编](../../ptmp/firrtl-ingest/F41/r14/inline/capacity64-inline-local-scope-batch449-prologue.asm) · [配对计数](../../ptmp/firrtl-ingest/F41/r14/inline/paired-local-scope.log)

### 第 14 轮 · 影子 Commit 脏位提示

仅对容量 64 正式日志参数下沉版的影子 Commit 添加结构性的低概率提示。覆盖 53,859 个影子位检查、6,198 个直接脏字或脏字范围检查，以及 1,671 个事件守卫之后的脏状态检查。共重编 40 个翻译单元。四次无 PGO CoreMark 50k 均通过 NEMU difftest。 [生成代码变换](../../ptmp/firrtl-ingest/F41/r14/hints/prepare.py) · [覆盖统计](../../ptmp/firrtl-ingest/F41/r14/hints/commit-prepare.log) · [配对计数](../../ptmp/firrtl-ingest/F41/r14/paired-commit-hints.log)

| CoreMark 50k，无 PGO | 主机耗时（秒，两次） | CPU 周期 (G) | 退休指令 (G) | 退休分支 (G) | 预测失败 (G) |
| --- | ---: | ---: | ---: | ---: | ---: |
| 容量 64 正式日志参数下沉 | 36.582 / 36.065 | 185.057 | 116.375 | 8.241 | 3.330 |
| 影子 Commit 脏位提示 | 34.596 / 34.554 | 176.746 | 117.141 | 8.410 | 2.831 |

两对均更快，平均耗时下降 **4.81%**，CPU 周期下降 4.49%。退休分支增加 2.05%，预测失败减少 14.98%。发射器已提供默认关闭的 `commit-dirty-hints` 开关，生成及定向执行测试通过。整机表格来自生成代码实验。 [开关文档](../../wolvrix/docs/emit/grhsim-cpu-st-cpp.md#L98) · [定向测试](../../ptmp/firrtl-ingest/F41/r14/commit-dirty-hints-fixtures.log)

### 第 14 轮 · 原生发射影子 Commit 脏位提示

从同一第四次 DCE 检查点重发射容量 64 的模型，继续使用独立超节点函数和日志参数下沉，并启用 `commit-dirty-hints`。原生发射复现了上述三类守卫的 61,728 处提示，覆盖 40 个翻译单元。关闭 PGO，编译结束后在 CPU 2 按对照、候选、候选、对照的顺序运行 CoreMark 50k。四次均通过 NEMU difftest，在模拟器第 50,001 周期到达 `0x80001312`，提交 73,580 条客体指令。 [发射入口](../../ptmp/firrtl-ingest/F41/r14/Makefile) · [逐次硬件计数](../../ptmp/firrtl-ingest/F41/r14/paired-native-commit-hints.log)

| CoreMark 50k，无 PGO | 主机耗时（秒，两次） | CPU 周期 (G) | 退休指令 (G) | 退休分支 (G) | 预测失败 (G) |
| --- | ---: | ---: | ---: | ---: | ---: |
| 容量 64 正式日志参数下沉 | 36.656 / 36.678 | 186.916 | 116.379 | 8.241 | 3.329 |
| 原生发射影子 Commit 脏位提示 | 34.885 / 34.949 | 178.566 | 117.137 | 8.409 | 2.833 |

两对分别节省 1.771 和 1.729 秒。平均耗时下降 **4.77%**，CPU 周期下降 4.47%，预测失败下降 14.89%，退休分支增加 2.03%。生成代码覆盖实验观察到同方向、近似幅度的变化。独立计数核对了相同的 100,103 次 eval、200,657 个定点轮次和顺序摘要 `e684f6f6d3865c46`。 [轮次计数](../../ptmp/firrtl-ingest/F41/r14/native-commit-rounds.log)

发射峰值 RSS 为 18.53 GiB，双槽编译的最大单进程 RSS 为 1.36 GiB。发射、编译、轮次校验和整机跑分串行，宿主机 `oom_kill` 计数前后均为 20。 [发射资源](../../ptmp/firrtl-ingest/F41/r14/native-commit-emit-resources.log) · [构建资源](../../ptmp/firrtl-ingest/F41/r14/native-commit-build-resources.log)

### 第 14 轮 · GSIM 活动组执行频次

复用容量 15 无 PGO 对照的生成 C++，在活动位守卫内按 ordinal 计数，另计每次模型 `step()`。CoreMark 50k 通过 NEMU difftest，在 50,001 个模拟器周期内执行了 50,101 次模型 `step()`，含复位步骤。84,411 个静态活动组共执行 **767,711,104 次**，每模型步平均 **15,323.3 次**。其中 111 个始终活跃组每步计入一次。 [计数方法](../../ptmp/firrtl-ingest/F41/r14/gsim-census/README.md) · [运行终点](../../ptmp/firrtl-ingest/F41/r14/gsim-census/run.log) · [汇总](../../ptmp/firrtl-ingest/F41/r14/gsim-census/summary.tsv)

| GSIM 活动组的生成代码形态 | 静态组数 | 执行次数 | 每模型步执行次数 |
| --- | ---: | ---: | ---: |
| 直接写入 `$NEXT` | 33,969 | 376,992,403 | 7,524.6 |
| 直接从 `$NEXT` 提交状态 | 13,162 | 79,925,301 | 1,595.3 |
| 同时含上述两类语句 | 6,715 | 45,869,519 | 915.5 |
| 其他有活动位守卫的组 | 30,454 | 259,362,670 | 5,176.8 |
| 始终活跃组 | 111 | 5,561,211 | 111.0 |

表按每组可直接匹配的语句形态统计进入次数。条件写入的实际执行频次需要另行计数。GSIM 活动组与 GRHSIM 的 Compute 超节点、影子 Commit 使用不同分区，后续按同类状态路径比较。计数版 C++ 准备和双槽编译记录的最大单进程 RSS 分别约为 161 和 788 MiB。 [逐组源码位置](../../ptmp/firrtl-ingest/F41/r14/gsim-census/build/gsim-compile/sites.tsv) · [编译资源](../../ptmp/firrtl-ingest/F41/r14/gsim-census/build-resources.log)

### 第 14 轮 · GRHSIM 容量 64 活动位和 Commit 脏位普查

复用两次容量 64 正式日志参数下沉版的无 PGO 计数运行。两次 CoreMark 50k 均通过 NEMU difftest，执行了 100,103 次 eval，并达到 GRHSIM 对照终点。Compute 在 4,290 个 pending 字节的入口处共读到 **375,478,632 个置位**。这次读数之后，同字节内的早序超节点仍可追加活动位，实际超节点执行次数需要在守卫内计数。 [Compute 插桩](../../ptmp/firrtl-ingest/F41/compute-dispatch/capacity64-dispatch.py) · [掩码统计](../../ptmp/firrtl-ingest/F41/compute-dispatch/capacity64-dispatch-census/mask-summary.tsv) · [运行记录](../../ptmp/firrtl-ingest/F41/r01/results/capacity64-dispatch-census-counters/run.log)

Commit 的 4,278 个外层字守卫共访问 **108,429,294 次**。其中 94,884,210 次读到非空字，共 **437,966,349 个入口脏位**。另有 1,837 个使能快速跳过路径，共记录 42,895,017 次跳过及这时的 98,352,343 个脏位。两处在不同位置读取同一张脏位表。提交时产生的 sibling 标脏可能发生在两次读取之间。要与 GSIM 的状态路径比执行频次，需要分别统计进入影子、进入写口和实际改变状态的次数。 [Commit 插桩](../../ptmp/firrtl-ingest/F41/r04/capacity/prepare-census.py) · [逐字和使能统计](../../ptmp/firrtl-ingest/F41/r01/results/capacity64-census-counters/run.log)

### 第 14 轮 · GRHSIM Compute 和影子 Commit 实际执行频次

用容量 64 的正式日志参数下沉版，在活动位守卫内统计实际 `sn_N()` 调用，在 Commit 的原计数位置记录块入口、影子体、使能快跳、写口体和标量状态变化。计数版 CoreMark 50k 通过 NEMU difftest，产生 100,103 次 eval、200,657 个定点轮次和顺序摘要 `e684f6f6d3865c46`。以下每模拟器周期以含复位的完整计数除以报告的 50,001 个模拟器周期。 [计数位置](../../ptmp/firrtl-ingest/F41/r14/grhsim-census/prepare.py) · [逐节点与逐块计数](../../ptmp/firrtl-ingest/F41/r14/grhsim-census/counts.tsv) · [运行记录](../../ptmp/firrtl-ingest/F41/r01/results/r14-grhsim-census-counters/run.log)

| GRHSIM 计数位置 | 全程次数 | 每模拟器周期 |
| --- | ---: | ---: |
| Compute 超节点调用 | 383,124,675 | 7,662.3 |
| Commit 块入口 | 74,737,179 | 1,494.7 |
| 进入影子体 | 339,614,006 | 6,792.1 |
| 使能为假时快跳 | 42,895,017 | 857.9 |
| 快跳批量清除的影子位 | 98,352,343 | 1,967.0 |
| 进入写口体 | 724,147,113 | 14,482.7 |
| 标量状态变化 | 202,858,751 | 4,057.1 |

Compute 实际调用比 pending 字节入口快照多 **7,646,043 次**，净差为 2.04%。影子体执行与快跳清位合计 437,966,349 次，在本窗口恰与入口脏位总数相等，约 22.46% 由使能快跳清除。GSIM 同长度窗口执行 767,711,104 个活动组，其中含直接从 `$NEXT` 提交形态的组执行 125,794,820 次。两侧计数单位分别对应超节点调用、影子或写口体以及 GSIM 分区守卫。需要按同一状态及写入口径建立对应关系，才能据此估算多出的状态路径开销。双槽编译最大单进程 RSS 约 1.19 GiB，宿主机 `oom_kill` 计数维持 20。 [GRHSIM 汇总](../../ptmp/firrtl-ingest/F41/r14/grhsim-census/summary.tsv) · [GSIM 汇总](../../ptmp/firrtl-ingest/F41/r14/gsim-census/summary.tsv) · [资源与验证](../../ptmp/firrtl-ingest/F41/r14/grhsim-census/launch.log)

### 第 14 轮 · 发射器中的嵌套私有 mux

可选的嵌套私有 mux 分析允许把同一超节点中仅供一个 mux 臂使用的纯计算移入该臂。当前实现先分析内层 mux，再由外层区域复用内层的守卫。16 行和 1,024 行函数预算下的定向执行覆盖两层条件和共享消费者，均通过。 [发射器实现](../../wolvrix/lib/emit/grhsim/cpu-st-cpp.cpp#L2210) · [定向执行](../../ptmp/firrtl-ingest/F41/r14/rab/fixtures-inner-first.log)

对早期实现被中断时留下的香山函数体做流式检查，沿八个 RAB 热点超节点的分块调用追踪第 7 轮选定的 5,280 个赋值。2,816 个 commit 候选和 2,464 个 walk 候选均已进入对应的 `isCommit` 分支。检查约用 1 秒，峰值 RSS 约 68 MiB。当前实现的完整香山模型及整机性能待复测。 [检查脚本](../../ptmp/firrtl-ingest/F41/r14/rab/audit-rab.py) · [逐节点检查结果](../../ptmp/firrtl-ingest/F41/r14/rab/audit-spool.log) · [资源记录](../../ptmp/firrtl-ingest/F41/r14/rab/audit-spool-resources.log)

### 第 14 轮 · 收尾与 GSIM 同批对照

容量 64 的独立超节点函数版启用 `commit-dirty-hints`，同批与容量 15 的 GSIM 在 CPU 2 串行交错运行。两侧均关闭 PGO，四次 CoreMark 50k 均通过各自的 NEMU difftest。 [逐次计数](../../ptmp/firrtl-ingest/F41/r14/paired-native-commit-gsim.log)

| CoreMark 50k，无 PGO | 主机耗时（秒，两次） | CPU 周期 (G) | 退休指令 (G) | 退休分支 (G) | 预测失败 (G) |
| --- | ---: | ---: | ---: | ---: | ---: |
| GSIM 容量 15 | 21.320 / 21.300 | 108.573 | 79.564 | 4.470 | 2.164 |
| GRHSIM 容量 64，原生 Commit 脏位提示 | 34.917 / 33.800 | 175.448 | 117.135 | 8.409 | 2.833 |
| GRHSIM / GSIM | 1.61× | 1.62× | 1.47× | 1.88× | 1.31× |

另用两次整机用户态采样对照提示前后的阶段开销。按样本 period 加权，Commit 的预测失败估计由 2.183G 降至 1.692G，其中第 0 块一类减少约 0.266G，派发减少约 0.139G，其余块减少约 0.096G。其余 Commit 块的退休分支权重同时由 2.411G 增至 2.632G，增加约 0.221G，高于全机约 0.173G 的净增量。Commit 周期权重从 89.212G 降至 78.649G，Compute 从 93.719G 增至 97.108G。这组是各一次独立采样，整机收益采用前面的配对计数。 [无提示阶段采样](../../ptmp/firrtl-ingest/F41/r01/results/r14-commit-hints-phase-control-phases/phases.tsv) · [有提示阶段采样](../../ptmp/firrtl-ingest/F41/r01/results/r14-commit-hints-phase-candidate-phases/phases.tsv)

第 14 轮以原生 Commit 脏位提示版作为后续整机对照。分段内联的预检保留为可选优化，该组合的耗时仍高于独立超节点版。活动普查已完成。嵌套 mux 的整机验证、活动位提示和无 PGO 编译选项各自仍待筛选。发射器开关继续由实验配置显式启用。

### 第 15 轮 · 缩小 Commit 脏位提示范围

从第 14 轮原生 Commit 提示版出发，在 28 个翻译单元的生成 C++ 中去掉 0 号以外 Commit 块及其分块内的 43,154 处提示，保留 0 号块和 Commit 派发器中的 18,574 处提示。此前采样中，0 号块一类和派发器合计贡献了约 0.405G 的预测失败降幅，本轮检验缩小提示范围能否保留耗时收益，同时降低退休分支数。 [变换及覆盖统计](../../ptmp/firrtl-ingest/F41/r15/prepare.log)

| CoreMark 50k，无 PGO | 主机耗时（秒，两次） | CPU 周期 (G) | 退休指令 (G) | 退休分支 (G) | 预测失败 (G) |
| --- | ---: | ---: | ---: | ---: | ---: |
| 完整 Commit 脏位提示 | 34.844 / 34.965 | 178.594 | 117.133 | 8.408 | 2.833 |
| 仅 0 号块和派发器使用提示 | 35.221 / 35.236 | 179.709 | 116.795 | 8.353 | 2.961 |

缩小范围后少退休约 0.056G 条分支（−0.66%），预测失败增加 4.52%。两对分别慢 0.377 秒和 0.271 秒，均值增加 0.93%，CPU 周期增加 0.62%。按第 6.3 节的小幅差异口径归档此候选，后续沿用完整 Commit 脏位提示。首次配对启动中止，表中取自随后完整的四次独立运行。 [四次有效计数](../../ptmp/firrtl-ingest/F41/r15/paired-summary.tsv) · [启动记录](../../ptmp/firrtl-ingest/F41/r15/paired.log)

四次均通过 NEMU difftest。独立计数版复核了相同的 100,103 次 eval、200,657 个定点轮次和顺序摘要 `e684f6f6d3865c46`。双槽构建最大单进程 RSS 约 1.02 GiB，宿主机 `oom_kill` 计数维持 20。 [轮次校验](../../ptmp/firrtl-ingest/F41/r15/rounds.log) · [构建资源](../../ptmp/firrtl-ingest/F41/r15/build-resources.log)

### 第 16 轮 · 嵌套私有 mux 下沉

以容量 64、完整 Commit 脏位提示、独立超节点函数版为对照。从同一第四次 DCE 检查点重发射，只启用 `nested-private-mux-regions`，测试将仅供一个外层 mux 臂使用的内层计算移入守卫后，能否缩短 CoreMark 50k 的主机耗时。 [发射与复测入口](../../ptmp/firrtl-ingest/F41/r16/Makefile)

原生发射在 8 个 ROB RAB 超节点中覆盖全部 5,280 个目标赋值，其中 2,816 个 commit 候选和 2,464 个 walk 候选均在对应的 `isCommit` 臂中。全机发射统计中，非空私有区域从 53,258 个增至 127,196 个，受守卫保护的操作从 704,711 个增至 1,547,790 个。激活图统计和 Commit 统计逐字节一致。发射峰值 RSS 为 18.53 GiB，宿主机 `oom_kill` 计数保持 20。 [结构核对](../../ptmp/firrtl-ingest/F41/r16/audit.log) · [发射资源](../../ptmp/firrtl-ingest/F41/r16/emit-resources.log)

| CoreMark 50k，无 PGO | 主机耗时（秒，两次） | CPU 周期 (G) | 退休指令 (G) | 退休分支 (G) | 预测失败 (G) |
| --- | ---: | ---: | ---: | ---: | ---: |
| 完整 Commit 脏位提示 | 33.743 / 34.900 | 175.151 | 117.137 | 8.409 | 2.833 |
| 完整提示加嵌套私有 mux 下沉 | 36.040 / 35.998 | 184.712 | 109.531 | 9.193 | 3.102 |

两对耗时分别增加 2.297 秒和 1.098 秒，平均增加 4.95%，CPU 周期增加 5.46%。退休指令减少 6.49%，退休分支增加 9.32%，预测失败增加 9.51%。在同一 1,024 行函数预算下，生成的 Compute 分块从 5,310 增至 30,681，其中 25,431 个在 50 行以内。分块和守卫都发生了变化，各自的动态开销仍待定位。候选保留为默认关闭的发射器选项。 [配对计数](../../ptmp/firrtl-ingest/F41/r16/paired.log) · [生成结构](../../ptmp/firrtl-ingest/F41/r16/model-shape.md)

四次均通过 NEMU difftest。独立计数版仍为 100,103 次 eval、200,657 个定点轮次和顺序摘要 `e684f6f6d3865c46`。双槽编译最大单进程 RSS 为 1.44 GiB，全轮宿主机 `oom_kill` 计数保持 20。 [轮次校验](../../ptmp/firrtl-ingest/F41/r16/rounds.log) · [构建资源](../../ptmp/firrtl-ingest/F41/r16/build-resources.log) · [启动记录](../../ptmp/firrtl-ingest/F41/r16/launch.log)

## 6. 下一步迭代建议

以下记录供恢复迭代时使用。所有候选沿用两侧关闭 PGO 的验收口径，第 7 至 9 轮的 PGO 结果用于诊断。容量 64 的正式日志参数下沉版提供历史可比基准，开启完整原生 Commit 脏位提示的版本用于后续组合对照。最新同批结果中，GRHSIM 比 GSIM 多退休 88% 的分支，预测失败多 31%。 [第 14 轮收尾](#第-14-轮--收尾与-gsim-同批对照) · [第 15 轮](#第-15-轮--缩小-commit-脏位提示范围)

### 6.1 已有实验给出的判断

**退休分支数已不能预测耗时。** 下列无 PGO 配对都减少了分支，耗时持平或变慢。

| 无 PGO 配对 | 退休分支变化 (G) | 耗时变化 | 记录 |
| --- | ---: | ---: | --- |
| 状态采样守卫 | −0.217 | +0.5% | [第 5 轮](#第-5-轮--单独核对状态采样守卫的收益) |
| 容量 64 稀疏字 | −0.182 | +2.0% | [第 5 轮](#第-5-轮--容量-64-稀疏-commit-与容量-128) |
| 容量 96 | −0.196 | +0.3% | [第 6 轮](#第-6-轮--正式发射器的日志参数下沉) |
| 容量 128 | −0.274 | +3.6% | [第 7 轮](#第-7-轮--容量-128-的正确性复核) |
| 错误日志共用时钟与复位检查 | −0.105 | +1.2% | [第 6 轮](#第-6-轮--容量-96-与日志候选的增量验证) |

容量 15 调到 64 的配对耗时下降 9.1%。正式日志参数下沉减少了未打印时的计算，配对耗时下降 4.6%。ROB RAB 按 `isCommit` 求值也减少了未被消费的计算，两组耗时均缩短，平均降幅 1.1%，仍待更多配对。 [RAB 配对](#第-7-轮--rob-rab-候选值按-iscommit-求值)

**第 7、8 轮的取舍是在 PGO 二进制上做的。** PGO 已消掉 73% 的预测失败，当时被否的候选在无 PGO 下收益可能不同，结论不能直接沿用到当前验收口径。

容量 64 的 GRHSIM 基准模型尚未使用静态分支提示。已核对的 Compute 候选包括 34,318 个活动位检查、4,290 个 pending 字节检查和 536 个 64 位预检。其中 1,774 个活动位检查直接读取实时 pending，其余读取局部活动字节。GSIM 生成模型有 94,823 处 `unlikely`。已有的 CoreMark 普查中，通过外层守卫后到访的 pending 字节有 57.47% 非空。在非空且使用局部活动字节的路径中，首次读取时已有 51.41% 的候选位为 1，同轮还可能发生追加唤醒。静态提示目前完成了生成代码普查，整机影响待测。 [GRHSIM 模型](../../ptmp/firrtl-ingest/F41/r04/capacity/capacity64-native-guard-write/model/) · [GSIM 模型](../../ptmp/firrtl-ingest/F39/capacity15/gsim15/gsim-compile/model/SimTop100.cpp#L2) · [掩码普查](../../ptmp/firrtl-ingest/F41/compute-dispatch/capacity64-dispatch-census/mask-summary.tsv)

### 6.2 建议顺序

1. **对照同一状态路径的活动。** 第 14 轮已拿到两侧同长度窗口的活动频次。ROB 第 41 项的 `isRVC` 和 `crossFtqCommit` 已准备好局部计数探针，整机计数结果待验证。探针区分下一值求值、写口进入和实际状态变化，另计复位路径。 [第 14 轮 GRHSIM 计数](#第-14-轮--grhsim-compute-和影子-commit-实际执行频次) · [第 14 轮 GSIM 计数](#第-14-轮--gsim-活动组执行频次) · [双侧探针](../../ptmp/firrtl-ingest/F41/r17/README.md)
2. **缩小守卫内求值的适用范围。** 第 16 轮的全模型嵌套 mux 下沉减少了退休指令，也增加了分块、退休分支和耗时。后续用热点小模块检查只在写使能为真时才被消费的下一值逻辑，估算进入守卫的频率和拆分开销。 [第 16 轮配对](#第-16-轮--嵌套私有-mux-下沉)
3. **在无 PGO 下重筛 PGO 时期的候选。** 待复测项包括 Commit 标量掩码发布、768 字节常见掩码派发和两项 x86 后端选项。测后端选项时 GSIM 也用同样的选项编译。相邻 `$fatal` 共享边沿已完成无 PGO 配对，两次均变慢。 [标量掩码发布](#第-7-轮--commit-标量掩码发布复测) · [掩码派发](#第-8-轮--容量-64-compute-派发掩码普查) · [后端选项](#第-8-轮--pgo-选择指令的-x86-降低) · [第 14 轮](#第-14-轮--无-pgo-下合并相邻-fatal-守卫)
4. **独立复测 Compute 活动位提示。** 诊断守卫提示已测得回归，Commit 脏位提示已完成原生复测。先在无提示历史基准上单测 Compute 候选，有收益再与 Commit 提示组合。 [第 14 轮诊断提示](#第-14-轮--诊断分支的静态提示) · [第 14 轮原生 Commit 复测](#第-14-轮--原生发射影子-commit-脏位提示)
5. **继续筛选容量 64 的内联临时量局部化。** 把可局部化的临时量移进活动位守卫，核对入口栈帧和清零指令。64 位预检已有生成代码对照及独立轮次计数。局部化通过与原分段版的配对后，再测两项组合与独立超节点函数基准。小幅差异沿用下节的复测口径。 [第 12 轮](#第-12-轮--容量-15-的-8-mib-分段内联) · [第 14 轮字预检](#第-14-轮--分段内联恢复-64-位-pending-预检)

### 6.3 测量口径

同一 GRHSIM 二进制在不同批次为 35.3 到 36.7 秒，同批次 GSIM 两次也出现过 21.270 和 23.477 秒，多组配对与构建重叠。两对 ABBA 分辨不了 1% 到 2% 的候选。耗时变化小于约 3% 的候选，在空闲机器上至少跑五对再取舍，否则归档。重发射会改变未改函数的翻译单元归属，小幅差值同时包含链接布局的影响。 [同二进制跨批次](#第-5-轮--与-gsim-同批次复测) · [函数布局核对](../../ptmp/firrtl-ingest/F41/runtime-hotspots/native-function-audit.log)

### 6.4 建议停止的方向

- **容量继续上调。** 96 和 128 都没有换来耗时，还需要编译器变通。
- **逐点改写派发形态。** 稀疏字、状态采样守卫、常见掩码和单字派发条件在容量 64 上均未给出稳定的耗时收益。
