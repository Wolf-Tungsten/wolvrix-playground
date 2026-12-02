# F46 · 单时钟分图差异修复

以 F45 第 7 轮无环版本为起点，逐轮修复 GRH 与 GSIM 的单时钟分图差异。每轮选一个具体 Node，从该节点的合并决定和最终归属回溯，逐个核对分图之前的 pass，直至 ingest 和原始 FIRRTL。定位首次实质分歧后，在产生差异的阶段修改，再顺着同一条路径复测到最终分图。 [F45 无环版与容量 15 对照](F45-semantic-node-cycles.md#7-无环版容量-15-的超节点差额)

## 1. 整机基线

固定同一份香山 `SimTop.fir`，保留 F45 单时钟配置，分图容量为 15，`when` 阈值为 5。比较终点为两边 `graphInitPartition` 完成时。GRH 从本阶段计数中扣除 5 个专用复位组，GSIM 的专用复位组另列于 `allReset`。每轮记录输入 SHA-256、两边版本和配置。 [GRH 基线参数](../../ptmp/firrtl-ingest/F45/r07-dependency-sources/capacity15/summary.json#L15) · [GSIM 分图日志](../../ptmp/firrtl-ingest/F45/partition-gap-capacity15/gsim/gsim.log#L61)

| 观察点 | GRH | GSIM | GRH − GSIM |
| --- | ---: | ---: | ---: |
| `mergeOut1` 后 | 501,614 | 430,466 | +71,148 |
| 粗化结束 | 315,078 | 293,175 | +21,903 |
| 初次分图结束 | 92,501 | 84,553 | +7,948（9.40%） |

首批从 F45 的 `mergeOut1` 差集选样。该差集有 83,868 个 GSIM 源组，其成员都能配对到一个在 GRH 保留的源组，其中 71,397 个因 GRH 数据出度不等于 1 被跳过。后续也从其他粗化阶段及最终切分中选取具名样本。 [逐条差集](../../ptmp/firrtl-ingest/F45/partition-gap-capacity15/merge-out1-list/gsim-merged-grh-skipped.tsv) · [差集汇总](../../ptmp/firrtl-ingest/F45/partition-gap-capacity15/merge-out1-list/summary.json)

### 后续迭代目标

从第 4 轮起，在同一整机输入和相同超节点容量下，缩小 GRH 与 GSIM 在 `graphInitPartition` 完成后的两项差距，即**超节点总数**和**跨超节点数据边总数**。有数据依赖的两个不同超节点按有向端点对去重，每对计一条边。每轮报告两项总量各自相对 GSIM 的差值，以及差距比上一轮缩小或扩大多少。容量 15 的第 3 轮基线为 91,330 组、775,129 条跨组数据边，GSIM 为 84,553 组、645,010 条，差值分别为 +6,777 组和 +130,119 条。 [第 3 轮整机汇总](../../ptmp/firrtl-ingest/F46/r3/audit/result/summary.json) · [第 4 轮整机复验](#81-整机复验)

合并对交集、双向覆盖率、Jaccard 和整组对齐率仅作为逐阶段诊断反馈，用于定位差异和选择代表样本。

## 2. 每轮怎么做

1. **固定一个代表 Node。** 记录完整层级名、FIRRTL 来源、双方各阶段的 Node 和 SuperNode ID，以及 GSIM 合并目标和 GRH 实际后继。关联的生产者、消费者和同组成员作为证据。以层级路径建立对应关系，遇到重名、拆分、退役或共享时，用来源和实际依赖追踪其后继身份。
2. **从分图结果逐步回溯到 ingest。** 从 `graphInitPartition` 逆查各粗化阶段、分图入口、GRH 的 `NodeBuilder` 和 `grh-to-grhsim`、末次 DCE，再沿两边各自的 pass 顺序一直查到原始输入。GRH 的 ingest 后原生图与 `xmr-resolve`、`hier-flatten` 后的路径对照快照各有观察点。GSIM 从 `Init` 回查 `AST2Graph` 对原始 FIRRTL 的处理。每个 pass 核对样本的输入和输出，记录成员、生产者、使用者、数据边及顺序边的变化。现有采集缺少某个边界时，优先补采样本和直接相关的节点。 [GRH pass 顺序](../../scripts/wolvrix_xs_grhsim.py#L87) · [GSIM pass 顺序](../../reference/gsim/src/main.cpp#L980) · [F45 导出口径](F45-semantic-node-cycles.md#1-有向边导出与比较口径)
3. **证明首次分歧如何传到分图。** 对照 GRH 的 op、SSA use-def、语义归属和边界与 GSIM 的 `assignTree`、`resetTree` 及原生 `next`、`depNext`。找出最后一致的观察点和首次改变节点或依赖的规则。若分歧由分图阶段产生，就记录该步的实际输入、访问顺序和合并判据，或 DP 窗口、代价与切点。用这些记录解释样本为何合并、保留或进入另一个组。
4. **在根因处做定向修复。** 先在小用例复现样本所需的依赖和执行语义，再验证改动。涉及跨模块归属或全图拓扑时，保留足够的上下文。候选须保持正确的计算、状态写入、系统任务调度及依赖方向。用 GSIM 的组成员关系核对样本的分图变化。样本若受真实依赖或执行约束限制，记录约束和证据。
5. **顺向复测并记录结果。** 从最早受影响的阶段复跑，从 ingest 改起的候选用同一原始输入重跑。先核对修改处，再检查样本的合并决定、实际合并目标和 `graphInitPartition` 的最终成员关系。整机复验首先对照同容量下最终超节点总数和跨超节点数据边总数，再用逐阶段合并对、整组对齐率、未配对成员和组大小分布解释变化。根据改动运行相关功能回归，并核对分图依赖仍可拓扑排序。 [后续迭代目标](#后续迭代目标) · [单时钟分图复验入口](../../ptmp/firrtl-ingest/F46/p0/Makefile) · [合并对口径](#6-逐阶段合并对指标) · [整组对齐口径](#7-逐阶段整组对齐率)

每轮在 F46 追加记录，包含代表 Node、选样依据、逐 pass 证据、首次分歧、候选改动、局部与整机复测结果。沿用 F45 的节奏，以 90 分钟安排一轮，满 60 分钟检查进度并集中到代表样本和必要复测。采集、回归和整机复测通过 Makefile 入口，日志及 trace 放在 `ptmp/firrtl-ingest/F46/` 对应轮次目录。

## 3. 第 1 轮 · `common-expr` 改变条件节点的后继

代表 Node 选 `cpu.l_soc.socMisc.cork.pool._T_3`。FIRRTL 中 `_T_3` 和 `_T_19` 计算同一条件，分别供给 `select$NEXT` 与 `REG$NEXT`。GSIM 保留两个条件节点并把它们各自并入写入组。GRH 共享为 `_T_3`，它在 `mergeOut1` 决策时有两个数据后继，源组因此保留。整机初次分图后，这部分在 GRH 占 3 组，在 GSIM 占 2 组。 [FIRRTL 样本](../../ptmp/firrtl-ingest/F45/partition-gap-capacity15/structure/idpool/IDPool.fir#L80) · [整机合并决定](../../ptmp/firrtl-ingest/F45/partition-gap-capacity15/merge-out1-list/gsim-merged-grh-skipped.tsv#L68499) · [GRH 分组](../../ptmp/firrtl-ingest/F45/partition-gap-capacity15/structure/idpool-grh-membership.tsv#L10) · [GSIM 分组](../../ptmp/firrtl-ingest/F45/partition-gap-capacity15/structure/idpool-gsim-membership.tsv#L7)

F45 的全局消融提供对照。跳过 `common-expr` 后，`_T_3` 与 GSIM 对应的 `select$NEXT` 在整机上恢复同组。原有 71,397 个出度案例中，34,837 个恢复与对应目标同组，25,963 个仍因出度被跳过。最终超节点增至 101,965。首轮以恢复代表 Node 的正确依赖和分组为目标，按局部触发条件设计候选。 [整机样本复跑](../../ptmp/firrtl-ingest/F45/r07-dependency-sources/capacity15-no-common-expr/cohort.tsv#L56193) · [F45 整机消融](F45-semantic-node-cycles.md#整机跳过-common-expr)

1. 从原始 FIRRTL 和双方 ingest 输出确认两个条件及各自的消费者。到 GRH `pattern-detect` 后和 GSIM `PatternDetect` 后，核对两份表达式、节点和使用边是否仍各自独立。逐步检查前序 pass 是否已改变共享判定的输入。
2. 核对两边公共表达式 pass 的匹配键、候选范围、共享门槛和实际消费者集合。GRH 分别检查具名节点退役和 SSA 使用者重定向，GSIM 核对表达式树及原生后继。用 pass 前后的记录解释两边为什么作出不同的共享决定。 [GRH `common-expr`](../../wolvrix/lib/transform/common_expr.cpp) · [GSIM `commonExpr`](../../reference/gsim/src/commonExpr.cpp#L103)
3. 用能解释样本的最小规则改动复测 `IDPool`，再同源重跑香山整机。逐步确认 `_T_3` 与 `_T_19` 的有效消费者、`mergeOut1` 合并目标和最终分组，检查状态写入与复位行为。对同类差集复用原有样本分母，记录改动覆盖多少案例及其对粗化后超过 15 个成员的组、最终组数和跨组边的影响。

### P0 · 收窄具名 `grh.assign` 豁免

`mergeOut1` 按逆拓扑序处理，检查访问时刻的数据后继是否恰好为一个，再检查目标是否为专用组以及合并是否超容量。共享一组原本各有一个消费者的等价表达式时，若消费者分属多个尚未收缩的组，代表节点就会被出度条件跳过。该次跳过还可能让更上游的多个后继无法合流。F45 分别将入口已有多个后继和逆序收缩中保留多个后继的案例记为 `initial_fanout` 和 `contraction_fanout`。 [分图实现](../../wolvrix/lib/transform/grhsim/activity-partition.cpp#L665) · [F45 逐组差集](F45-semantic-node-cycles.md#mergeout1-逐组差集)

`IDPool` 的两个条件在 GRH 展平后至 `pattern-detect` 后各自保留，GSIM 从 ingest 的 `Init` 到 `PatternDetect` 也保留了两份。FIRRTL lowering 为 `or` 产生的中间值加上 `grh.assign` 作为具名锚点。旧规则在成员少于 5、位宽不超过 256、各成员未检测到多消费者时，仍能通过赋值豁免退役节点。`bitOr` 没有落入旧的计算排除项，GRH 首次合流发生在 `common-expr`。单层 `assign(sliceStatic)` 也可以通过该豁免。GSIM 的 `CommonExpr` 保留两个条件节点及各自唯一的原生后继。 [FIRRTL](../../ptmp/firrtl-ingest/F45/partition-gap-capacity15/structure/idpool/IDPool.fir#L82) · [GRH 展平后节点](../../ptmp/firrtl-ingest/F46/p0/idpool/hier-flatten/nodes.tsv) · [共享前的边](../../ptmp/firrtl-ingest/F46/p0/idpool/pattern-detect/connections.tsv) · [F45 共享后的边](../../ptmp/firrtl-ingest/F45/partition-gap-capacity15/structure/idpool/grh/common-expr/connections.tsv) · [GSIM ingest 节点](../../ptmp/firrtl-ingest/F46/p1/idpool-gsim/Init/nodes.tsv) · [GSIM 共享后的边](../../ptmp/firrtl-ingest/F46/p1/idpool-gsim/CommonExpr/native-adjacency.tsv)

P0 采用保守兼容方案。沿同一 SemanticNode 内的恒等赋值回查，一旦到达该节点私有的纯计算，含静态切片，便使用常规共享门槛。纯转发和字面量仍可走原有赋值豁免。新增两成员 `bitOr` 回归，并将用于验证合法共享的测试样本扩到能触发新门槛。`transform-f34-common-expr` 通过。 [实现](../../wolvrix/lib/transform/common_expr.cpp#L110) · [测试日志](../../ptmp/firrtl-ingest/F46/p0/native-v4/tests/test.log)

小样从 57 个 ComputeNode、7 个超节点变为 60 个 ComputeNode、6 个超节点，两次各含一个复位组。整机 `_T_3` 的数据出度从 2 降为 1，在 `mergeOut1` 并入 `select$NEXT`。`_T_19` 恢复为独立入口节点并在同一步并入 `REG$NEXT`。两对节点到初次分图结束仍各自同组，与 GSIM 的这两对成员关系一致。 [小样日志](../../ptmp/firrtl-ingest/F46/p0/idpool/run.log) · [整机合并决定](../../ptmp/firrtl-ingest/F46/p0/cohort.tsv#L56193) · [整机 `select$NEXT` 归属](../../ptmp/firrtl-ingest/F46/p0/trace.tsv#L73765829) · [整机 `REG$NEXT` 归属](../../ptmp/firrtl-ingest/F46/p0/trace.tsv#L74113599)

香山整机从同一 `SimTop.fir` ingest 重跑，容量 15、`when` 阈值 5，ingest 和展平均使用 24 线程。P0 和 P0＋P1 在末次 DCE 后的 Value 检环均为 0。下表扣除 GRH 各次运行的 5 个专用复位组。 [P0 输入及库指纹](../../ptmp/firrtl-ingest/F46/p0/summary.json) · [P0＋P1 输入及库指纹](../../ptmp/firrtl-ingest/F46/p1/summary.json)

| 观察点 | F45 GRH | P0 GRH | P0＋P1 GRH | GSIM |
| --- | ---: | ---: | ---: | ---: |
| 分图入口 | 2,541,148 | 2,664,813 | 2,681,663 | 2,704,289 |
| `mergeOut1` 后 | 501,614 | 466,293 | 462,759 | 430,466 |
| 粗化结束 | 315,078 | 308,048 | 306,140 | 293,175 |
| 粗化后超过容量 15 的组 | 29,418 | 30,076 | 29,893 | 21,775 |
| `graphInitPartition` 后 | 92,501 | 93,256 | 94,592 | 84,553 |
| 最终跨组数据边 | 784,624 | 781,042 | 802,381 | 645,010 |

固定 F45 的 71,397 个出度案例。P0 有 36,560 个对应源组完成合并，其中 29,289 个（41.02%）确认并入 GSIM 对应目标。33,092 个仍被出度条件跳过，29 个受容量限制，1,716 个源组未配对。整机共享事件由 1,283,889 降到 1,162,837，最终跨组数据边由 784,624 降到 781,042，而最终超节点增加 755，与 GSIM 的差额由 7,948 扩大到 8,703。 [固定样本统计](../../ptmp/firrtl-ingest/F46/p0/cohort.json) · [GRH 基线及跨组边](F45-semantic-node-cycles.md#整机跳过-common-expr)

粗化后的组总数减少 7,030，但超过容量 15、由初次分图整组保留的粗化组从 29,418 增至 30,076。它们贡献了最终增量中的 658 组。其余 97 组来自容量以内的分组，由 63,083 增至 63,180。 [F45 成员分布](../../ptmp/firrtl-ingest/F45/partition-gap-capacity15/replay/sizes-grh.tsv) · [P0 成员分布](../../ptmp/firrtl-ingest/F46/p0/sizes.tsv)

### P1 · 保持存活节点的所有权，按可达消费者判断共享

前一阶段分别保留的 SemanticNode 仍可能被后续物理 SSA 共享合流。数组样本中，`ld.arrayBit` 和 `st.arrayBit`、`ld.third` 和 `st.third` 各属不同数组边界，但旧实现让每对具名节点拥有同一个物理锚点和操作。NodeBuilder 给共享操作指派一个 ComputeNode 后，该组会承接多个节点的下游边。P1 在具名退役结束后，结合操作所有权、结果锚点和语义绑定按所有者划分 SSA 候选。仅在两侧都无主或属于同一个 SemanticNode 时共享。 [数组样本的共享前归属](../../ptmp/firrtl-ingest/F46/p1-ownership/pattern-detect-membership.tsv) · [旧规则的共享后归属](../../ptmp/firrtl-ingest/F46/p1-ownership/common-expr-membership.tsv) · [所有权回归](../../ptmp/firrtl-ingest/F46/p1-ownership/native-p1-only/tests/test.log)

延后到末次 DCE 的死操作也会提高共享判定使用的消费者数。`SameOwner` 样本的死 `concat` 让同一个 SemanticNode 内的两份单消费者计算触发物理共享。P1 从输出、双向端口的输出与使能、状态写入及效果操作反向标记可达操作。具名边界、SSA 使用者和重复数组 lane 的出度判断使用可达集合，缺少操作引用的边界继续参与判定。状态写入保守地全部作为根，操作删除仍由显式 DCE 完成。回归同时覆盖第二个消费者真实可达时应触发的共享。合并 P0 和 P1 后，`test_f34_passes` 的 5 项测试及 `test_grhsim_flow` 通过，后者包含 6 项 Python 测试和生成模型运行。 [本地 FIRRTL 样本](../../ptmp/firrtl-ingest/F46/p1-liveness/SameOwner.fir) · [基线失败日志](../../ptmp/firrtl-ingest/F46/p1-liveness/native-control/tests/test.log) · [原生回归](../../ptmp/firrtl-ingest/F46/p1/native/tests/test.log) · [生成模型回归](../../ptmp/firrtl-ingest/F46/p1/flow-tests.log)

整机组合候选保留了 `IDPool` 的两对合并关系。以 F45 的同一批 71,397 个出度案例为分母，43,069 个源组完成合并，其中 34,743 个（48.66%）并入 GSIM 对应目标。相对 P0，5,475 个新增对齐，21 个失去已确认的对齐。28,201 个仍因出度跳过，115 个受容量限制，1 个受专用组限制，11 个源组未配对。三缓 `topDown._missVecPref_T_171` 仍有两个后继。 [代表节点成员](../../ptmp/firrtl-ingest/F46/p1/idpool-membership.tsv) · [固定样本统计](../../ptmp/firrtl-ingest/F46/p1/cohort.json) · [三缓合并决定](../../ptmp/firrtl-ingest/F46/p1/cohort.tsv#L55801)

相对 P0，组合候选在 `mergeOut1` 后少 3,534 组，粗化结束少 1,908 组。超过容量 15 的粗化组少 183 个，而初次分图中容量以内的组从 63,180 增至 64,699，最终净增 1,336 组。相对 F45 基线，最终多 2,091 组和 17,757 条跨组数据边，与 GSIM 的最终组数差额扩大到 10,039。`common-expr` 的共享事件从 P0 的 1,162,837 降到 861,120。两项 P1 改动在整机上合并测量，独立影响由小样回归确认。 [阶段审计](../../ptmp/firrtl-ingest/F46/p1/stage-audit.tsv) · [分图重放](../../ptmp/firrtl-ingest/F46/p1/replay.json)

取 P0、P0＋P1 和 GSIM 都能配对的 2,571,299 个入口 Node，比较最终超节点中任意两成员是否同组。相对 P0，P1 恢复了 5,236,790 对 GSIM 同组关系，同时新增拆开 2,174,305 对。对于 GSIM 分组不同的成员对，P1 消除了 2,645,056 对 GRH 合组关系，同时新增 20,040,681 对。 [最终组成员对账](../../ptmp/firrtl-ingest/F46/p1/membership.json)

## 4. 第 2 轮 · 三缓 `topDown` 位选择的双后继

容量 15 的 P0＋P1 整机在 `mergeOut1` 后有 462,759 组，GSIM 有 430,466 组，净差 **32,293**。选 `cpu.l_soc.l3cacheOpt.topDown._missVecPref_T_171` 为本轮代表节点。两端源组和 GSIM 合并目标都能按成员配对，源组各只有一个成员。该节点在 F45、P0 和 P0＋P1 均因数据出度为 2 跳过合并。 [P0 对账](../../ptmp/firrtl-ingest/F46/p0/cohort.tsv#L55801) · [P0＋P1 对账](../../ptmp/firrtl-ingest/F46/p1/cohort.tsv#L55801)

原始 FIRRTL 分别用 `_missVecCPU_T_228` 和 `_missVecPref_T_171` 取 `io.msStatus[3][9].bits.channel[0]`，两份结果各供给一条统计链。P0＋P1 的分图入口中，`_missVecPref_T_171` 已同时指向 `_missVecPref_T_172` 和 `_missVecCPU_T_229`。逆拓扑收缩后，两条边分别指向 `_T_502` 和 `_T_376` 所在组，源组 41 因 `degree` 保留。GSIM 入口只记录它指向 `_missVecPref_T_172`，随后沿这条边并入 `_T_502` 所在组。初次分图结束时，GSIM 两者仍同组，GRH 的样本则进入以 `202282` 为 ID 的另一组。 [FIRRTL 两条统计链](../../ptmp/firrtl-ingest/F45/partition-gap-capacity15/stage-audit/witness.tsv#L1) · [GRH 入口边](../../ptmp/firrtl-ingest/F46/p1/trace.tsv#L46042403) · [GRH 合并决定](../../ptmp/firrtl-ingest/F46/p1/trace.tsv#L64229597) · [GRH 最终组](../../ptmp/firrtl-ingest/F46/p1/trace.tsv#L74637502) · [GSIM 入口边](../../ptmp/firrtl-ingest/F45/partition-gap-capacity15/gsim/trace.tsv#L6447710) · [GSIM 合并决定](../../ptmp/firrtl-ingest/F45/partition-gap-capacity15/gsim/trace.tsv#L31928584) · [GSIM 最终组](../../ptmp/firrtl-ingest/F45/partition-gap-capacity15/gsim/trace.tsv#L41836798)

### 首次分歧与修复

从同一份 `SimTop.fir` 重放 P0＋P1。GRH ingest 在 `TopDownMonitor_1` 中产生两份取位。展平至 `pattern-detect` 后两个名字一直保留，第三次 DCE、`alias-analysis` 和 `pattern-detect` 的详细快照均确认两份锚点分别供给各自的消费者。抽出 `topDown`、把端口作为顶层输入的小样会在 `alias-analysis` 退役两个名字，整机上该 pass 只改变了两个取位的输入来源。 [整机逐 pass 采集入口](../../ptmp/firrtl-ingest/F46/r2/Makefile) · [原生 ingest 样本](../../ptmp/firrtl-ingest/F46/r2/baseline/ingest/node-details.jsonl#L2) · [整机 alias-analysis 后](../../ptmp/firrtl-ingest/F46/r2/baseline/alias-analysis-1/node-details.jsonl) · [整机 pattern-detect 后](../../ptmp/firrtl-ingest/F46/r2/baseline/pattern-detect-1/node-details.jsonl#L150)

进入 `common-expr` 时，两份 `grh.sliceStatic` 各自取 SSA 值 `31721622` 的第 0 位，再通过各自的三层 `grh.assign` 到锚点。每条链中间的赋值带有 `used-bits` 写入的 `firrtl.narrowedSliceReference` 标记。旧的私有计算识别在带标记的赋值处停止，两个单消费者、1 位宽的等价表达式因此享受了小组转发豁免。共享 pass 退役 `_missVecCPU_T_228`，把 CPU 链 `grh.bitAnd` 的第 0 个操作数从 `31912726` 改为预取锚点 `31912989`，并新增 `7240078 → 7239816` 的具名数据边。末次 DCE 保留这条跨链依赖。 [标记赋值和取位](../../ptmp/firrtl-ingest/F46/r2/baseline/pattern-detect-1/node-details.jsonl#L94) · [新增跨链边](../../ptmp/firrtl-ingest/F46/r2/baseline/common-expr-1/node-details.jsonl#L1302) · [末次 DCE](../../ptmp/firrtl-ingest/F46/r2/baseline/dead-code-elim-4/node-details.jsonl)

修复只在识别同一 SemanticNode 的私有计算时穿过这类同类型赋值。回查发现各自的 `sliceStatic` 后，两个节点按常规共享门槛处理。回归在旧实现上复现取位退役，在改动后确认锚点和消费槽独立，并枚举输入以核对结果。带层次端口和寄存器源的小样也从共享后跨链恢复为分别取位。5 项原生回归及 GRHSIM 流程测试和生成模型运行通过。 [实现](../../wolvrix/lib/transform/common_expr.cpp#L113) · [旧实现失败日志](../../ptmp/firrtl-ingest/F46/r2/native-control/tests/test.log) · [原生回归](../../ptmp/firrtl-ingest/F46/r2/native/tests/test.log) · [小样修复后边](../../ptmp/firrtl-ingest/F46/r2/minimal/fixed/common-expr/node-details.jsonl#L47) · [GRHSIM 回归](../../ptmp/firrtl-ingest/F46/r2/flow/run.log)

### 整机复验

GSIM 整机的两条数据边在 `Init` 和 `RemoveDeadNodes3` 均保持独立。补采的 RHS 快照也确认，从第二次 DCE，经 `AliasAnalysis`、`PatternDetect`、`CommonExpr` 至末次 DCE，两个节点始终保有独立的单条 `OP_BITS` 表达式树。 [GSIM ingest 原生边](../../ptmp/firrtl-ingest/F45/gsim/ingest/native-adjacency.tsv#L12054263) · [GSIM 共享前](../../ptmp/firrtl-ingest/F46/r2/gsim/R2/rhs-root-signatures.tsv) · [GSIM 共享后](../../ptmp/firrtl-ingest/F46/r2/gsim/R3/rhs-root-signatures.tsv) · [GSIM 末次 DCE 原生边](../../ptmp/firrtl-ingest/F45/gsim/final-dce/native-adjacency.tsv#L4763685)

修复版的两个消费者在 `common-expr` 和末次 DCE 后仍各读自己的锚点，两个 `sliceStatic` 仍取 SSA 值 `31721622[0]`。整机末次 DCE 后 Value 检环为 0，单时钟分图通过依赖顺序验证。分图入口两份取位各有一条数据后继，`mergeOut1` 分别吸收到 `_T_502`、`_T_376` 所在组，初次分图后仍各自同组。两端的这两对成员关系一致。 [修复版末次 DCE](../../ptmp/firrtl-ingest/F46/r2/candidate/dead-code-elim-4/node-details.jsonl) · [整机日志](../../ptmp/firrtl-ingest/F46/r2/candidate/run.log) · [合并决定](../../ptmp/firrtl-ingest/F46/r2/candidate/trace.tsv#L64241370) · [预取最终组](../../ptmp/firrtl-ingest/F46/r2/candidate/trace.tsv#L74647762) · [CPU 最终组](../../ptmp/firrtl-ingest/F46/r2/candidate/trace.tsv#L74647737)

容量 15、`when` 阈值 5，GRH ingest 与展平均用 24 线程。各 GRH 列扣除 5 个专用复位组。 [分图重放](../../ptmp/firrtl-ingest/F46/r2/audit/final/replay.json) · [输入与库指纹](../../ptmp/firrtl-ingest/F46/r2/candidate/summary.json)

| 观察点 | P0＋P1 GRH | 第 2 轮 GRH | GSIM |
| --- | ---: | ---: | ---: |
| 分图入口 | 2,681,663 | 2,682,627 | 2,704,289 |
| `mergeWhenNodes` 后 | 2,673,037 | 2,674,001 | 2,650,806 |
| `mergeOut1` 后 | 462,759 | 462,360 | 430,466 |
| `mergeIn1` 后 | 380,688 | 380,686 | 335,135 |
| 粗化结束 | 306,140 | 306,139 | 293,175 |
| 粗化后超过 15 个成员的组 | 29,893 | 29,902 | 21,775 |
| `graphInitPartition` 后 | 94,592 | 94,587 | 84,553 |
| 最终跨组数据边 | 802,381 | 802,333 | 645,010 |

该修复使 `mergeOut1` 净差从 32,293 缩小到 31,894。最终少 5 组、少 48 条跨组数据边，超容量组多 9 个、容量以内的最终组少 14 个。预取和 CPU 对应最终组在 GRH 中分别含 283 和 339 个成员，GSIM 分别为 303 和 363 个。 [双端样本分组](../../ptmp/firrtl-ingest/F46/r2/audit/final/candidate-witness.json) · [GSIM 样本分组](../../ptmp/firrtl-ingest/F46/r2/audit/gsim-witness.json)

F45 固定的 71,397 个出度案例中，338 个从因出度跳过改为执行合并。205 个恢复到 GSIM 对应的合并目标，原已确认的对齐全部保留。修复后共 34,948 个对齐，27,863 个仍因出度被跳过，16,780 个在两侧目标均完整配对的情况下仍处于不同组，1,123 个对应组的成员在 GRH 中被拆开。11 个源组未配对，2,962 个目标组未配对，15,573 个目标组部分配对。 [固定样本统计](../../ptmp/firrtl-ingest/F46/r2/audit/final/cohort.json) · [对齐变化](../../ptmp/firrtl-ingest/F46/r2/audit/final/cohort-transitions.tsv)

取两版 GRH 和 GSIM 共同配对的 2,598,160 个入口 Node 核对最终组。对 GSIM 同组的成员对，修复恢复 19,229 对，同时新增拆开 4,943 对。对 GSIM 分组不同的成员对，修复消除 4,776 对 GRH 合组关系，同时新增 6,001 对。 [复验汇总](../../ptmp/firrtl-ingest/F46/r2/audit/final/summary.json) · [最终成员对账](../../ptmp/firrtl-ingest/F46/r2/audit/final/membership.json)

## 5. 第 3 轮 · `Repeater_3` 的共用写入条件

从第 2 轮整机和 GSIM 的 `mergeWhenNodes` 决策中选样。按双方唯一全路径名配对，GSIM 在本阶段合并的组对有 17,844 对在 GRH 同阶段仍异组。其中 14,260 对在 GRH 的 `mergeOut1` 及初次分图后仍异组，在 GSIM 初次分图后仍同组。10,064 对的两端均为 `$NEXT`。本轮选中 `cpu.l_simMMIO.widget.repeated_repeater.saved.data$NEXT` 和同实例的 `saved.address$NEXT`。 [取样脚本](../../ptmp/firrtl-ingest/F46/r3/when/Makefile) · [取样结果](../../ptmp/firrtl-ingest/F46/r3/when/samples.tsv#L16) · [两端对账](../../ptmp/firrtl-ingest/F46/r3/when/witness.md)

原始 FIRRTL 在 `when _T_1` 中用 `connect saved, io.enq.bits` 更新整个记录。GSIM ingest 的条件辅助节点指向两个写入节点。末次 DCE 两个写入各保有一棵以 `OP_WHEN` 为根的赋值树，共用 `_T_1`。GSIM 在 `mergeWhenNodes` 一次归并 6 个 `saved.*$NEXT` 组，地址和数据最终同组。第 2 轮 GRH 的地址、数据写入各占一个入口 Node，`mergeWhenNodes` 保留这两个组，`mergeOut1` 时二者的数据出度为 0，最终仍异组。 [FIRRTL](../../build/xs/rtl/rtl/SimTop.fir#L8778376) · [GSIM ingest 边](../../ptmp/firrtl-ingest/F45/gsim/ingest/native-adjacency.tsv#L12073348) · [GSIM 末次 DCE 边](../../ptmp/firrtl-ingest/F45/gsim/final-dce/native-adjacency.tsv#L4774944) · [GRH 第 2 轮轨迹](../../ptmp/firrtl-ingest/F46/r3/audit/repeater/baseline-witness.json) · [GSIM 轨迹](../../ptmp/firrtl-ingest/F46/r3/audit/repeater/gsim-witness.json)

GRH 在 ingest 将两个写入各自降为一条 `grh.registerWritePort`，其 enable 都是 `mux(_T_1, 1, 0)` 的结果。抽取原模块验证，`constant-analysis` 把 guard 化为转发 `_T_1` 的赋值，两个写口到末次 DCE 仍读取这份 guard。整机分图入口中，共享 guard 由名为 `full$NEXT` 的计算片段承载，并直接依赖 `_T_1`。两个写入 Node 均依赖该片段。首次分组差异来自 NodeBuilder 的条件识别：旧规则只识别具有 `firrtl.when` mux 锚点的组合 Node，并跳过状态 Node。 [GRH 小样 ingest](../../ptmp/firrtl-ingest/F46/r3/when/mini-baseline/ingest/node-details.jsonl) · [GRH 小样末次 DCE](../../ptmp/firrtl-ingest/F46/r3/when/mini-baseline/dce-4/node-details.jsonl) · [GRH 整机入口](../../ptmp/firrtl-ingest/F46/r2/candidate/trace.tsv#L44497200)

修改 NodeBuilder，使有独立 `$NEXT` 归属、仅含一条普通标量寄存器写的状态 Node 参加现有的条件合并。以实际 enable 的生产者所在 ComputeNode 为条件，只有该条件解除最后一条依赖时，写入才进入这一批合并。专用复位组、数组或掩码写及有多条写口的 Node 继续沿各自现有的调度路径。抽出的模块将顶层 `Reset` 具体化为 `UInt<1>`，让两端以同一个明确的复位类型执行。修复后，该模块 15 个 `saved.*$NEXT` 在 `mergeWhenNodes` 合为一组，与 GSIM 小样合并的成员数一致。 [条件识别实现](../../wolvrix/lib/transform/grhsim/activity-partition.cpp#L584) · [GRH 小样修复后分组](../../ptmp/firrtl-ingest/F46/r3/when/mini-candidate/trace.tsv#L585) · [GSIM 小样条件合并](../../ptmp/firrtl-ingest/F46/r3/when/mini-gsim/trace.tsv#L631)

整机复跑确认展平后两个写口分别为 op `32460536`、`32460545`，都以 op `32460528` 的结果 `31968818` 为 enable。该 guard 从 `grh.mux` 折叠为 `grh.assign`，经过第三次 DCE、`alias-analysis`、`pattern-detect`、`common-expr` 和末次 DCE 后仍保持这一 use-def 关系。其上游 `_T_1` 的值 `31968768` 与第 2 轮分图轨迹相符。GSIM 整机从第二次 DCE 至 `PatternDetect` 两个写节点均保持一棵 `OP_WHEN` 根赋值树；整机的 `CommonExpr` 后 RHS 尚未单独采集，末次 DCE 原生边及抽取模块的完整 RHS 轨迹可核对条件的保留。 [GRH 展平后](../../ptmp/firrtl-ingest/F46/r3/candidate/hier-flatten-1/node-details.jsonl) · [GRH 末次 DCE](../../ptmp/firrtl-ingest/F46/r3/candidate/dead-code-elim-4/node-details.jsonl#L945685) · [GSIM 第二次 DCE](../../ptmp/firrtl-ingest/F46/r3/when/gsim-repeater/R0/rhs-root-signatures.tsv) · [GSIM PatternDetect](../../ptmp/firrtl-ingest/F46/r3/when/gsim-repeater/R2/rhs-root-signatures.tsv)

### 5.1 整机复验

代表样本的两个入口 Node ID 与第 2 轮一致。修复后 `mergeWhenNodes` 将地址、数据等 6 个写入节点合入组 `2655377`，`mergeOut1` 后保持同组，初次分图后共同属于组 `2655007`。GSIM 同阶段分别为组 `18911`（6 个成员）和组 `18848`（12 个成员）；GRH 最终组为 14 个成员。代表写入对的同组关系已经恢复。 [条件合并决定](../../ptmp/firrtl-ingest/F46/r3/candidate/trace.tsv#L53907613) · [条件合并后](../../ptmp/firrtl-ingest/F46/r3/candidate/trace.tsv#L61120179) · [最终分组](../../ptmp/firrtl-ingest/F46/r3/candidate/trace.tsv#L74008916) · [两端样本对账](../../ptmp/firrtl-ingest/F46/r3/audit/result/candidate-witness.json)

同一整机输入，容量 15、`when` 阈值 5，ingest 与展平均为 24 线程。GRH 组数均扣除 5 个专用复位组。

| 观察点 | 第 2 轮 GRH | 第 3 轮 GRH | GSIM | 第 3 轮 GRH − GSIM |
| --- | ---: | ---: | ---: | ---: |
| 分图入口 | 2,682,627 | 2,682,627 | 2,704,289 | -21,662 |
| `mergeWhenNodes` 后 | 2,674,001 | 2,655,045 | 2,650,806 | +4,239 |
| `mergeOut1` 后 | 462,360 | 439,974 | 430,466 | +9,508 |
| `mergeIn1` 后 | 380,686 | 359,582 | 335,135 | +24,447 |
| 粗化结束 | 306,139 | 295,501 | 293,175 | +2,326 |
| 粗化后超过 15 个成员的组 | 29,902 | 28,556 | 21,775 | +6,781 |
| `graphInitPartition` 后 | 94,587 | 91,330 | 84,553 | +6,777 |
| 最终跨组数据边 | 802,333 | 775,129 | 645,010 | +130,119 |

本轮使 `mergeWhenNodes` 多收缩 18,956 组，`mergeOut1` 结束时少 22,386 组，其对 GSIM 的净差缩小 70.19%。最终少 3,257 组、少 27,204 条跨组数据边。容量以内的最终组为 62,774 个，与 GSIM 相差 4 个，超容量组仍差 6,781 个。末次 DCE 后 Value 检环为 0，包含复位组的 91,335 个最终组、775,129 条数据边和 32,445 条仅顺序边全部满足拓扑执行顺序。 [整机汇总](../../ptmp/firrtl-ingest/F46/r3/audit/result/summary.json) · [组大小](../../ptmp/firrtl-ingest/F46/r3/audit/result/sizes.tsv) · [执行顺序验证](../../ptmp/firrtl-ingest/F46/r3/audit/result/partition-order.json)

复用本轮选样时固定的 17,844 对差异，全部按唯一全路径名重新配对成功，入口 Node ID 与第 2 轮一致。下表统计原阶段异组、修复后同组的对数；状态写入样本包括 `$NEXT` 及其数字下标后缀。

| 固定样本范围 | 样本数 | `mergeWhenNodes` 恢复 | `mergeOut1` 恢复 | 初次分图恢复 |
| --- | ---: | ---: | ---: | ---: |
| 全部条件合并差异 | 17,844 | 2,209 | 2,216 | 1,784 |
| 第 2 轮至最终仍异组、GSIM 最终同组 | 14,260 | 1,751 | 1,757 | 1,784 |
| 上一行中两端均为状态写节点 | 10,064 | 1,626 | 1,626 | 1,634 |

17,844 对中最终新增拆开 65 对。F45 固定的 71,397 个出度案例中，因出度被跳过的数量由 27,863 降到 25,683，新增 1,055 个与 GSIM 合并目标同组的案例，原已确认的 34,948 个对齐全部保留。 [条件合并固定样本](../../ptmp/firrtl-ingest/F46/r3/when/candidate-cohort/summary.json) · [逐对结果](../../ptmp/firrtl-ingest/F46/r3/when/candidate-cohort/pairs.tsv) · [出度案例变化](../../ptmp/firrtl-ingest/F46/r3/audit/result/cohort-transitions.tsv)

在第 2、3 轮与 GSIM 共同配对的 2,599,022 个入口 Node 上，初次分图恢复 GSIM 同组关系 33,016,674 对，同时新增拆开 171,225 对；消除 GSIM 异组成员的 GRH 合组关系 195,509 对，同时新增 20,340,659 对异组成员的 GRH 合组关系。该统计按成员两两组合计数，超大组对结果的权重较高。 [成员对账](../../ptmp/firrtl-ingest/F46/r3/audit/result/membership.json)

### 5.2 回归与资源

新增原生回归覆盖 6 个共用 enable 的独立标量写入、反向条件和同一状态多写口，检查六个独立 Node 在 `mergeWhenNodes` 同组、反向和多写口在该阶段异组，并比较分图前后 32 组连续输入下的状态读回结果。原生回归与 `test_grhsim_flow` 的 6 项 Python 用例和生成模型运行均通过。 [原生回归](../../wolvrix/tests/transform/test_grhsim_virtual_partitions.cpp#L362) · [原生测试日志](../../ptmp/firrtl-ingest/F46/r3/regression/tests/test.log) · [流程回归日志](../../ptmp/firrtl-ingest/F46/r3/regression/flow.log)

先前并行的整机采集因运行会话中断未生成完整报告，原因未确定。随后复用第 2 轮基线与 F45 的 GSIM 数据，单独重跑 GRH 修复版，整机从 ingest 到分图退出码为 0，耗时 15 分 28 秒，峰值 RSS 为 79,779,812 KiB（76.1 GiB），运行期间监控的 cgroup OOM／OOM kill 计数未增加。整机释放内存后以 2 路并行完成固定差集和成员审计。条件合并样本审计峰值约 60.8 MiB、耗时 6.27 秒。 [整机资源日志](../../ptmp/firrtl-ingest/F46/r3/candidate/resources.log) · [采集日志](../../ptmp/firrtl-ingest/F46/r3/candidate/run.log) · [样本审计资源日志](../../ptmp/firrtl-ingest/F46/r3/when/candidate-cohort/resources.log)

## 6. 逐阶段合并对指标

在同一个分图阶段，属于同一个 SuperNode 的两个不同入口 Node 构成一个无序合并对。例如 GSIM 将 `A、B、C` 放在一组，GRH 将 `A、B、D` 放在一组，双方共同合并 `(A, B)`。GSIM 单侧有 `(A, C)` 和 `(B, C)`，GRH 单侧有 `(A, D)` 和 `(B, D)`。

每次复验使用基线 GRH、候选 GRH 与 GSIM 都能一一配对的入口 Node，并在各阶段保持这批成员固定。主匹配使用唯一全路径名，重名仅在入口依赖签名能唯一判定时补配。一对的两个端点都须在固定集合内。第 2、3 轮与 GSIM 的共同集合共有 2,599,022 个入口 Node，其中 2,598,968 个以唯一全路径名配对。集合覆盖 GRH 入口 Node 的 96.88%、GSIM 的 96.11%。 [成员配对实现](../../scripts/compare_f38_partition_traces.py#L404) · [第 3 轮成员对账](../../ptmp/firrtl-ingest/F46/r3/audit/result/membership.json)

每个组按固定集合中的成员数 `n` 贡献 `n(n−1)/2` 个合并对。双方共同合并的对数按 GSIM 组与 GRH 组的非空交集使用同一公式求和。两侧总数减去交集分别得到各自的差集。GRH → GSIM 和 GSIM → GRH 分别用共同对数除以对应侧总数，Jaccard 用共同对数除以并集。分母为零时记为 `null`。大组的权重随成员数平方增长，解释差异时同时看组大小分布和具名样本。 [计数实现](../../scripts/census_f39_compute_membership.py#L77) · [报告入口](../../Makefile#L963)

| 阶段 | 第 3 轮共同对 | 仅 GRH | 仅 GSIM | GRH → GSIM | GSIM → GRH | Jaccard 第 2 轮 → 第 3 轮 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 分图入口 | 0 | 0 | 0 | — | — | — |
| `mergeResetAll` | 0 | 0 | 0 | — | — | — |
| `mergeWhenNodes` | 1,020,181 | 164,831 | 2,872,181 | 86.09% | 26.21% | 2.11% → 25.14% |
| `mergeOut1` | 756,716,613 | 166,638,526 | 698,086,077 | 81.95% | 52.02% | 45.19% → 46.67% |
| `mergeIn1` | 967,518,373 | 199,189,901 | 805,710,037 | 82.93% | 54.56% | 47.87% → 49.05% |
| `mergeSublings` | 968,817,120 | 200,537,106 | 806,151,109 | 82.85% | 54.58% | 47.87% → 49.04% |
| `graphInitPartition` | 969,729,651 | 201,914,166 | 807,481,153 | 82.77% | 54.56% | 47.83% → 49.00% |

第 3 轮在 `mergeWhenNodes` 后的主要缺口是 GSIM 合并对的覆盖率仅 26.21%。`mergeOut1` 将其提高到 52.02%，同时仅 GRH 的合并对增长到 1.67 亿。初次分图相对粗化结束增加 912,531 个共同对，两侧单侧差集也各增加超过 130 万对，Jaccard 略降。最终 Jaccard 相对第 2 轮提高 1.17 个百分点，GRH → GSIM 则从 83.75% 降到 82.77%。 [逐阶段合并对报告](../../ptmp/firrtl-ingest/F46/r3/audit/result/merge-pairs.json)

已有成员对账 JSON 时，可直接用 `make f46_merge_pairs F46_MEMBERSHIP_INPUT=路径/membership.json` 在同一目录生成 `merge-pairs.json`。第三轮报告复用 13 KiB 的成员对账 JSON，耗时 0.05 秒，峰值 RSS 约 3.4 MiB。新一轮的 trace 可先用 `make f39_compute_membership` 生成成员对账。成员对通过组大小和组交集计数。 [报告资源日志](../../ptmp/firrtl-ingest/F46/r3/audit/result/merge-pairs-resources.log) · [成员对账入口](../../Makefile#L952)

## 7. 逐阶段整组对齐率

将每个 SuperNode 的完整成员名单按分图 trace 中的全路径名字典序排列。两端排序后的名单逐项相同，即记为一个整组对齐。名单保留重复成员名，重复名单按两端较少的出现次数一一计入对齐。包含无名成员的组计入分母，无法通过名单匹配。每个组权重为 1，单成员组也计入。两侧对齐率分别以各自的组总数为分母。沿用 F46 的分图口径，GRH 扣除 5 个专用复位组，GSIM 使用主分图快照，其专用复位组在 `reset-groups` 中单独导出。 [整组比较实现](../../scripts/compare_f46_supernode_members.py) · [GSIM 专用复位快照](../../reference/gsim/src/graphPartition.cpp#L57)

| 阶段 | 第 2 轮对齐组数 | 第 3 轮对齐组数 | 第 3 轮 GRH 对齐率 | 第 3 轮 GSIM 对齐率 |
| --- | ---: | ---: | ---: | ---: |
| 分图入口 | 2,609,092 | 2,609,092 | 97.26% | 96.48% |
| `mergeResetAll` 后 | 2,609,092 | 2,609,092 | 97.26% | 96.48% |
| `mergeWhenNodes` 后 | 2,556,981 | 2,552,602 | 96.14% | 96.30% |
| `mergeOut1` 后 | 307,341 | 302,532 | 68.76% | 70.28% |
| `mergeIn1` 后 | 216,891 | 212,841 | 59.19% | 63.51% |
| `mergeSublings` 后 | 173,405 | 171,679 | 58.10% | 58.56% |
| `graphInitPartition` 后 | 16,168 | 15,511 | 16.98% | 18.34% |

第 3 轮条件合并后，整组对齐的多成员组由第 2 轮的 8 个增加到 259 个。初次分图后，整组对齐总数从 16,168 降到 15,511，两侧覆盖率分别从 17.09% 降到 16.98%、从 19.12% 降到 18.34%，同一轮的合并对交集却有所增加。仅看第 3 轮最终多成员组，15,477 个完整名单对齐，分别占 GRH 89,908 组的 17.21% 和 GSIM 83,809 组的 18.47%。 [逐阶段整组对账](../../ptmp/firrtl-ingest/F46/r3/audit/result/supernode-alignment.json)

`make f46_supernode_alignment` 读取既有的分图 trace，使用 `F39_MEMBERSHIP_BASELINE`、`F39_MEMBERSHIP_CANDIDATE` 和 `F39_MEMBERSHIP_GSIM` 指定输入。脚本按阶段比较以字典序编号表示的完整名单，现有整机 trace 对账耗时 1 分 36 秒，峰值 RSS 约 1.12 GiB。 [Makefile 入口](../../Makefile#L972) · [资源日志](../../ptmp/firrtl-ingest/F46/r3/audit/result/supernode-alignment-resources.log)

## 8. 第 4 轮 · `PTWFilterEntry` 的计算归属

从第 3 轮固定的 71,397 个出度案例中，筛出 15,719 个两端完整配对、GSIM 在 `mergeOut1` 合并且 GRH 因多后继保留的案例。其中 98 个在 GRH 的两个粗化组都超过容量 15，91 个一直保留两个组以及组间直接数据边到初次分图结束，分布在 15 个 GSIM 结果组中。这批样本中没有两组都处于 16–30 成员范围的案例。选取最大组尺寸最小的 `dtlbRepeater.load_filter_load_entry.canenq_3 → enqvalid_3`。GRH 最终保留 20、72 成员两个组和组间数据边，GSIM 两端最终在同一个 74 成员组。 [筛选清单](../../ptmp/firrtl-ingest/F46/r4/sample/candidates.tsv#L2) · [筛选报告](../../ptmp/firrtl-ingest/F46/r4/sample/witness.md)

原始 FIRRTL 的第 2、3 路分别使用 `canenq[2]` 和 `canenq[3]`。GRH 整机在分图入口把计算 `canenq_2` 锚点的 mux `29672755` 放入 `canenq_3` ComputeNode。于是 `_enqvalid_2_T_4` 和 `_io_hint_req_2_full_T` 等消费者也从后者接入。GSIM 的 `canenq_3` 在入口只有 `_enqvalid_3_T_4` 这一个数据后继，逆序收缩后并入 `enqvalid_3`。GRH 入口有 5 个后继，实际访问时为 4 个。 [原始 FIRRTL](../../build/xs/rtl/rtl/SimTop.fir#L8001477) · [GRH 操作归属](../../ptmp/firrtl-ingest/F46/r3/candidate/trace.tsv#L4019217) · [GRH 合并决定](../../ptmp/firrtl-ingest/F46/r3/candidate/trace.tsv#L62843321) · [GSIM 合并决定](../../ptmp/firrtl-ingest/F45/partition-gap-capacity15/gsim/trace.tsv#L30909520)

抽取 `PTWFilterEntry` 后将顶层 reset 具体化为 `UInt<1>`，Probe 转为普通输出。小样从 ingest 逐 pass 跟踪，`split-static-array` 生成的 mux `13255` 同时具有第 2、3 路的操作归属，其结果 `13502` 只锚定 `canenq_2`，该关系一直保留到末次 DCE。还有三条转发 `_T_7`、`_T_8`、`_T_9` 的无锚同类型赋值被归入 `canenq_3`，将公共条件的消费者附到该组。 [归属与逐 pass 记录](../../ptmp/firrtl-ingest/F46/r4/dtlb/ownership-audit.md) · [拆分后](../../ptmp/firrtl-ingest/F46/r4/dtlb/mini-grh/split-static-array-1/node-details.jsonl) · [末次 DCE](../../ptmp/firrtl-ingest/F46/r4/dtlb/mini-grh/dead-code-elim-4/node-details.jsonl)

首个候选让单时钟 NodeBuilder 对所有符合多归属、单结果及唯一结果锚点条件的计算采用结果锚点，并将多归属的无锚同类型转发尝试并入具名输入生产者。小样只采用结果锚点时，`canenq_3` 的决策出度从 3 降到 2。再调整共享转发后，出度降到 1，`mergeOut1` 将它并入 `enqvalid_3` 的 85 成员组，并保持到初次分图。GSIM 小样同一步合入 88 成员组。 [结果锚点候选](../../ptmp/firrtl-ingest/F46/r4/dtlb/mini-anchor/trace.tsv#L45842) · [两项修正后的合并](../../ptmp/firrtl-ingest/F46/r4/dtlb/mini-ownership/trace.tsv#L45835) · [GSIM 小样](../../ptmp/firrtl-ingest/F46/r4/dtlb/mini-gsim/trace.tsv#L24389)

### 8.1 整机复验

首个候选在整机恢复了样本的合并，同时分图入口比第 3 轮多 15,612 个组和 94,899 条数据边。初次分图为 94,114 组、803,916 条跨组数据边，两项分别增加 2,784 和 28,787，因此归档该候选。 [首个候选的整机汇总](../../ptmp/firrtl-ingest/F46/r4/verify/ownership/summary.json) · [首个候选的逐阶段边数](../../ptmp/firrtl-ingest/F46/r4/verify/ownership/stage-edges.tsv)

采用收窄后的规则。单时钟下，仅对多归属的 FIRRTL `when` mux 采用唯一结果锚点。多归属的无锚同类型赋值仅在存在多个使用者、且每次使用都是 FIRRTL `when` mux 的条件时，尝试并入唯一锚定的输入生产者。沿用已有依赖检环。整机中 `canenq_3` 在 `mergeOut1` 的实际数据出度从 4 降到 1，直接并入 `enqvalid_3`，两端到初次分图仍同属 76 成员组 `793265`。 [结果锚点](../../wolvrix/lib/transform/grhsim/activity-partition.cpp#L344) · [共享条件转发](../../wolvrix/lib/transform/grhsim/activity-partition.cpp#L523) · [代表样本的整机决定与成员关系](../../ptmp/firrtl-ingest/F46/r4/verify/when-only/candidate-witness.json)

| 观察点 | 第 3 轮 GRH | 第 4 轮 GRH | GSIM | 第 4 轮 GRH − GSIM |
| --- | ---: | ---: | ---: | ---: |
| 分图入口组数 | 2,682,627 | 2,682,738 | 2,704,289 | -21,551 |
| `mergeOut1` 后组数 | 439,974 | 439,377 | 430,466 | +8,911 |
| 粗化结束组数 | 295,501 | 295,116 | 293,175 | +1,941 |
| `graphInitPartition` 后组数 | 91,330 | 91,277 | 84,553 | +6,724 |
| 最终跨组数据边 | 775,129 | 774,976 | 645,010 | +129,966 |

两项主指标较第 3 轮分别减少 53 组和 153 条边。固定的 71,397 个出度案例中，因出度被跳过的数量由 25,683 降到 25,418，新增 317 个与 GSIM 合并目标同组的案例，原已同组的案例中有 66 个失去对应。最终合并对 Jaccard 在固定的 2,598,969 个入口 Node 上由 49.00% 升到 50.31%，整组完整名单对齐由 15,511 组变为 15,510 组。 [整机汇总](../../ptmp/firrtl-ingest/F46/r4/verify/when-only/summary.json) · [合并对](../../ptmp/firrtl-ingest/F46/r4/verify/when-only/merge-pairs.json) · [整组对齐](../../ptmp/firrtl-ingest/F46/r4/verify/when-only/supernode-alignment.json)

原生分图回归的 3 个套件、仿真流程的 6 个 Python 用例及生成模型运行通过。整机分图使用 24 线程单独跑，耗时 14 分 25 秒，峰值 RSS 78.3 GiB。审计确认 774,976 条数据边和 32,471 条仅顺序边均满足最终拓扑执行顺序。 [原生回归](../../ptmp/firrtl-ingest/F46/r4/regression/when/native.log) · [流程回归](../../ptmp/firrtl-ingest/F46/r4/regression/when/flow.log) · [整机资源](../../ptmp/firrtl-ingest/F46/r4/when-only/partition-resources.log) · [拓扑顺序](../../ptmp/firrtl-ingest/F46/r4/verify/when-only/partition-order.json)

### 8.2 下一轮取样依据

- 超节点数的净差由粗化保留下来的大组贡献。第 4 轮有 28,531 个超过 15 成员的组，GSIM 为 21,775 个，相差 6,756 个，其中 16–30 成员这一档相差 5,014 个。容量以内为 62,746 对 62,778。可按 16–30 成员的 GRH 组到 GSIM 组的映射选样，回溯多个 GRH 组首次未能合流的阶段。 [GRH 组大小](../../ptmp/firrtl-ingest/F46/r4/verify/when-only/sizes.tsv) · [GSIM 组大小](../../ptmp/firrtl-ingest/F45/partition-gap-capacity15/replay/sizes-gsim.tsv)
- 数据边差额在第 4 轮 `mergeOut1` 前为 62,323 条，经过这一步扩大到 287,940 条，最终为 129,966 条。优先按样本解释的跨组数据边数量和独立受影响组数筛选多后继案例。 [逐阶段边数](../../ptmp/firrtl-ingest/F46/r4/verify/when-only/stage-edges.tsv)
- 固定第 4 轮粗化图，只在初次分图前用含顺序依赖的 FIFO 拓扑排序做离线重放，可得到 87,466 组、752,521 条最终跨组数据边，比同图的实际结果少 3,811 组、22,455 条边。超容量组仍为 28,531 个，组数变化全部来自容量以内的组。第 3 轮也观察到同向变化。第 4 轮切分后跨组的粗化图数据边从 1,288,452 增到 1,345,398，按最终有向超节点对去重后却减少。原生复验可单独改变初次分图顺序，核对执行依赖、两项主指标和这两种边数口径。 [第 3 轮重放](../../ptmp/firrtl-ingest/F46/r3/audit/result/replay.json) · [第 4 轮重放](../../ptmp/firrtl-ingest/F46/r4/verify/when-only/replay.json)

## 9. 第 5 轮 · 初次分图的拓扑顺序

选取 `cpu.l_simMMIO.intrGen.REG_996$NEXT` 与附近的写入节点作为样本。这批写入在粗化图上分别接受组 `2664011` 的数据依赖。第 4 轮的粗化顺序把这些写入组和其他组交错排列。FIFO 重排后，15 个无需相互等待的写入组连续进入同一个容量窗口。其中 `REG_996$NEXT`、`REG_989$NEXT` 和 `REG_982$NEXT` 原先分属 `172241`、`172255`、`172269`，原生复验合入 `172264`，原有三个目标组的相关跨组边归并为一条。GSIM 的这三个写入分属三个最终组。受影响的源组 `2664011` 在 GRH 的全图数据出度从 49,528 降到 43,790。 [离线窗口与样本](../../ptmp/firrtl-ingest/F46/r5/fifo-audit/sample.json) · [第 4 轮 trace](../../ptmp/firrtl-ingest/F46/r4/when-only/trace.tsv) · [第 5 轮 trace](../../ptmp/firrtl-ingest/F46/r5/candidate/trace.tsv) · [GSIM trace](../../ptmp/firrtl-ingest/F45/partition-gap-capacity15/gsim/trace.tsv)

单时钟在 `mergeSublings` 完成后，用全部数据和顺序依赖建立 FIFO 拓扑序。初始就绪组和同一前驱释放的就绪组均按粗化顺序入队，随后用已有的容量、代价和专用组切分规则运行 `graphInitPartition`。trace 增加可选的 `partition-order` 行供完整回放。整机二进制编译于该行加入前，审计从粗化快照重建同一 FIFO 次序。原生小样确认 trace 行已写出，并核对了初始就绪顺序、三条普通写入到同步复位的顺序边及 32 组输入下的状态一致性。原生分图 3 个套件和 trace 回放 8 项测试通过。 [分图入口](../../wolvrix/lib/transform/grhsim/activity-partition.cpp#L928) · [原生回归](../../ptmp/firrtl-ingest/F46/r5/regression/native.log) · [trace 回归](../../ptmp/firrtl-ingest/F46/r5/regression/trace.log)

| 指标 | 第 4 轮 GRH | 第 5 轮 GRH | GSIM | 第 5 轮相对第 4 轮 | 第 5 轮 GRH − GSIM |
| --- | ---: | ---: | ---: | ---: | ---: |
| 最终超节点数 | 91,277 | 87,466 | 84,553 | -3,811 | +2,913 |
| 最终跨组数据边 | 774,976 | 752,521 | 645,010 | -22,455 | +107,511 |
| 最终超过 15 成员的组 | 28,531 | 28,531 | 21,775 | 0 | +6,756 |
| 最终不超过 15 成员的组 | 62,746 | 58,935 | 62,778 | -3,811 | -3,843 |

从分图入口直到 `mergeSublings`，第 4、5 轮各快照的组和边记录哈希一致。原生切点、各组 ID 和大小与 FIFO 重放逐项一致。最终 752,521 条数据边和 30,238 条仅顺序边均通过拓扑顺序验证。末次 DCE 后 Value 环为 0。整机使用 24 线程，耗时 15 分 2 秒，峰值 RSS 79.8 GiB，审计在整机退出后运行。 [整机汇总](../../ptmp/firrtl-ingest/F46/r5/candidate/summary.json) · [粗化快照哈希](../../ptmp/firrtl-ingest/F46/r5/fifo-audit/coarse-compare.json) · [切点重放](../../ptmp/firrtl-ingest/F46/r5/fifo-audit/verified-replay.json) · [拓扑顺序](../../ptmp/firrtl-ingest/F46/r5/verify/partition-order.json) · [资源日志](../../ptmp/firrtl-ingest/F46/r5/candidate/partition-resources.log)

在 2,599,013 个固定配对 Node 上，最终合并对 Jaccard 从 50.31% 变为 50.30%。完整名单相同的超节点由 15,510 个降为 14,219 个，GRH 侧对齐率为 16.26%，GSIM 侧为 16.82%。本轮按两项主指标采用 FIFO。第 6 轮继续从 16–30 成员的 GRH 超节点中取样，优先追踪多个 GRH 组共同对应一个 GSIM 组且仍有跨组数据边的案例。 [合并对](../../ptmp/firrtl-ingest/F46/r5/verify/merge-pairs.json) · [整组对齐](../../ptmp/firrtl-ingest/F46/r5/verify/supernode-alignment.json)

`test_grhsim_flow` 的 6 项用例及生成模型运行通过。 [流程回归](../../ptmp/firrtl-ingest/F46/r5/regression/flow.log)

## 10. 第 6 轮 · 同步复位寄存器的写入条件

第 5 轮的 15,952 个 16–30 成员粗化组全部保留到最终分图。其中 11,294 个组的完整成员可以按唯一全路径名配对到单个 GSIM 最终组。在两端都满足此条件的 GRH 组之间，有 150 条边位于同一个 GSIM 组内部，涉及 13 个 GSIM 组。按两端组的全部对应成员首次在 GSIM 同组的阶段统计，140 条对应 `mergeOut1`，10 条对应 `mergeIn1`。筛选耗时 25 秒，峰值 RSS 1.18 GiB。 [筛选报告](../../ptmp/firrtl-ingest/F46/r6/group-census/summary.json) · [资源日志](../../ptmp/firrtl-ingest/F46/r6/group-census/screen-resources.log)

代表源节点为 `exuALU2_AluI2fVsetriwiVsetriwvfI2v.i2f.fcvt.output1H_invMatrixOutputs`。第 5 轮的 28 成员组 `1203498` 到包含 `expReg$NEXT` 的 16 成员组 `1223382` 仍有最终数据边。GSIM 在 `mergeWhenNodes` 把另一后继 `output1HReg$NEXT` 纳入 `2826758`，余下两条后继路径在逆序 `mergeOut1` 中也汇入该组，源节点随后并入，最终组为 783 成员。GRH 在访问源节点时仍有两个数据后继，分别是 `float1HOutNext` 和 `output1HReg$NEXT`，故跳过源节点。 [GRH 分图决定](../../ptmp/firrtl-ingest/F46/r5/candidate/trace.tsv#L61976961) · [GRH 最终边](../../ptmp/firrtl-ingest/F46/r5/candidate/trace.tsv#L73980780) · [GSIM 条件合并](../../ptmp/firrtl-ingest/F45/partition-gap-capacity15/gsim/trace.tsv#L21834820) · [GSIM 逆序合并](../../ptmp/firrtl-ingest/F45/partition-gap-capacity15/gsim/trace.tsv#L32238851)

抽取 `FPCVT` 及其依赖，将 reset 端口具体化为 `UInt<1>`。FIRRTL 将 `io.output1H` 同时用于 `float1HOutNext` 的高位选择和 `output1HReg` 的普通写入。GSIM 小样在 `AliasAnalysis` 展平该转发后，源节点有这两个直接消费者，后续保留到分图入口。GRH ingest 为复位寄存器产生 `guard & !reset`，带 `firrtl.resetInhibit` 的 `bitNot` 及 `bitAnd` 保留到末次 DCE。分图入口的普通写留在其 `$NEXT` Node，其中也包含这两项计算。原规则读取实际 enable 的生产者，因生产者属于写节点本身而失去外部条件。GSIM 小样能按源 `when` 条件将两个写入合在一起。 [FIRRTL 样本](../../ptmp/firrtl-ingest/F46/r6/local/FPCVT.fir#L587) · [GRH lowering](../../wolvrix/lib/ingest/firrtl/lower.cpp#L838) · [GRH 末次 DCE](../../ptmp/firrtl-ingest/F46/r6/local/grh/dead-code-elim-4/node-details.jsonl) · [GSIM AliasAnalysis](../../ptmp/firrtl-ingest/F46/r6/local/gsim/stages/AliasAnalysis/native-adjacency.tsv) · [GSIM 小样条件合并](../../ptmp/firrtl-ingest/F46/r6/local/gsim/trace.tsv#L5621)

候选改动只在识别单时钟标量单写口的分组条件时，识别带合成复位抑制标记的 `guard & !reset`，用 `guard` 识别等待的条件。原写入操作数继续承载复位抑制，分组仍等候全部依赖就绪。小样中两个写节点在 `mergeWhenNodes` 并入同一个 7 成员组，源节点作 `mergeOut1` 决策时只剩一个后继，四个观察节点最终同组。 [候选实现](../../wolvrix/lib/transform/grhsim/activity-partition.cpp#L637) · [小样条件合并](../../ptmp/firrtl-ingest/F46/r6/local/reset-inhibit/grh/trace.tsv#L9848) · [小样逆序合并](../../ptmp/firrtl-ingest/F46/r6/local/reset-inhibit/grh/trace.tsv#L11861)

### 10.1 整机复验

整机中的 `output1H_invMatrixOutputs` 在 `mergeOut1` 决策时仍有两个数据后继，代表边 `1203498 → 1223382` 保留到初次分图结束。这一轮验证了小样中的条件识别机制及整机总量收益。整机样本还需回查展平后的 enable 生产者和各写节点在条件队列中的就绪时机。 [整机决定及最终边](../../ptmp/firrtl-ingest/F46/r6/verify/candidate-witness.json) · [整机 trace](../../ptmp/firrtl-ingest/F46/r6/candidate/trace.tsv#L61936084)

| 指标 | 第 5 轮 GRH | 第 6 轮 GRH | GSIM | 第 6 轮相对第 5 轮 | 第 6 轮 GRH − GSIM |
| --- | ---: | ---: | ---: | ---: | ---: |
| `mergeWhenNodes` 后组数 | 2,654,601 | 2,646,213 | 2,650,806 | -8,388 | -4,593 |
| `mergeOut1` 后组数 | 439,377 | 436,100 | 430,466 | -3,277 | +5,634 |
| 最终超节点数 | 87,466 | 85,836 | 84,553 | -1,630 | +1,283 |
| 最终跨组数据边 | 752,521 | 724,632 | 645,010 | -27,889 | +79,622 |
| 最终 16–30 成员的组 | 15,952 | 11,683 | 10,938 | -4,269 | +745 |
| 最终 31–100 成员的组 | 10,382 | 10,195 | 8,554 | -187 | +1,641 |

第 6 轮的最终组数和数据边分别比 GSIM 多 1.52% 和 12.34%。按 2,599,013 个固定配对 Node 统计，最终合并对 Jaccard 由 50.30% 升至 51.25%，完整名单相同的超节点由 14,219 个降为 14,113 个。本轮保留复位抑制条件识别的改动，代表边继续跟踪。 [整机汇总](../../ptmp/firrtl-ingest/F46/r6/candidate/summary.json) · [组大小](../../ptmp/firrtl-ingest/F46/r6/verify/sizes.tsv) · [合并对](../../ptmp/firrtl-ingest/F46/r6/verify/merge-pairs.json) · [整组对齐](../../ptmp/firrtl-ingest/F46/r6/verify/supernode-alignment.json)

新增回归覆盖普通写入与带标记的复位抑制写入同组，未标记的用户条件单独处理，并在 32 组输入下核对分图前后的状态读回。原生分图 3 个套件均通过。24 线程整机运行耗时 15 分 13 秒，峰值 RSS 77.0 GiB。末次 DCE 后 Value 环为 0，724,632 条数据边和 23,995 条仅顺序边通过最终拓扑顺序检查。 [原生回归](../../ptmp/firrtl-ingest/F46/r6/regression/native.log) · [整机日志](../../ptmp/firrtl-ingest/F46/r6/candidate/partition.log#L20147) · [资源日志](../../ptmp/firrtl-ingest/F46/r6/candidate/partition-resources.log) · [拓扑顺序](../../ptmp/firrtl-ingest/F46/r6/verify/partition-order.json)

## 11. 第 7 轮 · 单时钟常量触发值的分图归属

第 6 轮整机还有 79,622 条跨组数据边差额。选取 `cpu.l_soc.socMisc.xbar.effect@824577`，它对应 Arbiter 断言。GRH 的入口 Node `2664011` 有 154,217 个数据后继，`mergeIn1` 把 2,138 个只有一个数据前驱的源组折入该组。最终该组有 6,346 个成员、37,533 条数据出边，其中 28,448 条指向容量以内的组。GSIM 的断言 Node `31038` 和 `_readys_T_1` 同在 9 成员组 `7198395`，最终数据出度为 0。 [扇出审计](../../ptmp/firrtl-ingest/F46/r7/edge-fanout-audit.md) · [FIRRTL 断言](../../build/xs/rtl/rtl/SimTop.fir#L824577)

原始断言使用 `clock`、`_readys_T_1` 和 `_readys_T_3`。GRH ingest 导出的三个依赖都指向断言。末次 DCE 后，GRH 和 GSIM 都只保留指向断言的 `_readys_T_1` 和 `xbar_4._readys_T_25` 两条数据依赖，断言无数据出边。GRH 的 `grh-to-grhsim` 随后给无显式事件脉冲的操作插入共享 `1'h1`，在第 6 轮该常量随其他匿名计算一起参与归属和依赖构建。小样复现了它给多个写入节点引入数据依赖。 [GRH ingest](../../ptmp/firrtl-ingest/F45/grh/ingest/edges.tsv#L249084) · [GRH 末次 DCE](../../ptmp/firrtl-ingest/F45/r07-dependency-sources/grh/final-dce/edges.tsv#L67997) · [GSIM ingest](../../ptmp/firrtl-ingest/F45/gsim/ingest/native-adjacency.tsv#L34150) · [GSIM 末次 DCE](../../ptmp/firrtl-ingest/F45/gsim/final-dce/native-adjacency.tsv#L34754) · [转换实现](../../wolvrix/lib/transform/grhsim/grh-to-grhsim.cpp#L861)

候选在单时钟阶段归属时识别专用触发常量。条件是无语义或声明锚点的两态一位真常量，且所有使用都来自写口、系统任务或 DPI 调用的第 0 操作数。SSA 触发值供校验和代码生成读取，无需执行归属。生成代码使用字面量，写入使能、复位和外部效果继续按各自依赖调度。小样核对了共享常量供三个写口及两个任务使用、普通数据常量仍有归属，以及 checkpoint 往返和重启。三项原生分图套件和六项流程测试通过。 [识别条件](../../wolvrix/lib/transform/grhsim/validation.cpp#L170) · [阶段归属](../../wolvrix/lib/transform/grhsim/split-event-output.cpp#L68) · [原生回归](../../ptmp/firrtl-ingest/F46/r7/regression/native.log) · [流程回归](../../ptmp/firrtl-ingest/F46/r7/regression/flow.log)

### 11.1 整机复验

整机 trace 确认操作 `36574947` 是 `1'h1`，同一个 SSA 值的 338,283 次引用都在第 0 操作数。其中 330,332 次来自写口，7,837 次来自系统任务，114 次来自 DPI。修复后断言入口 `2664011` 的数据出度从 154,217 降到 0，两个数据前驱和一条效果顺序出边仍存在。`mergeOut1` 将 `_readys_T_1` 并入断言组，该组以 2 个成员进入最终分图，数据出度为 0，与 GSIM 对应组的出度相同。 [触发值使用统计](../../ptmp/firrtl-ingest/F46/r7/candidate/trace.tsv#L3) · [断言节点和各阶段依赖](../../ptmp/firrtl-ingest/F46/r7/verify/witness-rows.tsv)

| 指标 | 第 6 轮 GRH | 第 7 轮 GRH | GSIM | 第 7 轮相对第 6 轮 | 第 7 轮 GRH − GSIM |
| --- | ---: | ---: | ---: | ---: | ---: |
| 最终超节点数 | 85,836 | 85,640 | 84,553 | -196 | +1,087 |
| 最终跨组数据边 | 724,632 | 685,944 | 645,010 | -38,688 | +40,934 |
| 最终 16–30 成员的组 | 11,683 | 11,387 | 10,938 | -296 | +449 |
| 最终 31–100 成员的组 | 10,195 | 10,358 | 8,554 | +163 | +1,804 |

第 7 轮保留此改动。组数和跨组数据边分别比 GSIM 多 1.29% 和 6.35%，跨组数据边差额缩小 48.6%。末次 DCE 后 Value 环为 0，最终 685,944 条数据边和 27,879 条仅顺序边均通过拓扑顺序检查。24 线程运行耗时 16 分 12 秒，峰值 RSS 75.8 GiB。生成 C++ 的六项单时钟用例运行通过，覆盖逐拍状态更新、按活动触发的任务、DPI 异常恢复、复位和混合写口。 [整机计数](../../ptmp/firrtl-ingest/F46/r7/candidate/summary.json) · [组大小](../../ptmp/firrtl-ingest/F46/r7/verify/sizes.tsv) · [Value 检环](../../ptmp/firrtl-ingest/F46/r7/candidate/partition.log#L20147) · [拓扑顺序](../../ptmp/firrtl-ingest/F46/r7/verify/partition-order.json) · [资源日志](../../ptmp/firrtl-ingest/F46/r7/candidate/partition-resources.log) · [生成模型回归](../../ptmp/firrtl-ingest/F46/r7/regression/cpu.log)

在 2,599,013 个固定配对 Node 上，最终合并对 Jaccard 从 51.25% 升至 51.53%。完整名单相同的组从 14,113 个增至 14,302 个，第 7 轮两端整组对齐率为 16.70% 和 16.91%。 [合并对](../../ptmp/firrtl-ingest/F46/r7/verify/merge-pairs.json) · [整组对齐](../../ptmp/firrtl-ingest/F46/r7/verify/supernode-alignment.json)

## 12. 第 8 轮 · 门控时钟的写入分组条件

第 7 轮边差最大的两档为 16–30 成员组到容量以内组（+30,053）和容量以内组之间（+26,268），其余档的正负差互相抵消。三位复位同步器 `pipe_reset` 所在的大组还有 10,406 条指向容量以内组的数据边。这一组包含异步复位控制和真实组合计算。GSIM 对应复位生产节点保留为专用组，L3 的三个配对写入依赖在 GSIM 入口为顺序边，而普通组合消费者 `_readys_T_25` 在两端保持数据依赖。 [剩余边差分桶](../../ptmp/firrtl-ingest/F46/r8/edge-bin-deltas.tsv) · [复位样本](../../ptmp/firrtl-ingest/F46/r8/reset/witness.md)

本轮选择 `Vidiv.vidiv._64bit_divide_1.IterBlock.csa_iter_2._temp_60_T`。第 7 轮仍有两条最终数据边指向 `_T_1` 和 `_T` 所在组。沿两条路径向下可到达同一局部条件控制的两个 `iterB_reg$NEXT`。原始 FIRRTL 在父级 `ClockGate_4` 提供外层时钟门控，在除法器内部用 `_iterB_reg_T_7` 控制写入。GSIM 在 `clockOptimize` 将门控放到每棵赋值树根 `OP_WHEN`，分图按根条件等待，两个写入在 `mergeWhenNodes` 进入同一个 1,092 成员组。GRH 在 `event-exemption` 将门控加入实际写使能，第 7 轮的两个写入在 `mergeWhenNodes` 后仍分开。仅抽取无父级门控的除法器时，两侧都保留样本的两个后继。 [整机样本](../../ptmp/firrtl-ingest/F46/r7/candidate/trace.tsv#L72756205) · [FIRRTL 门控](../../build/xs/rtl/rtl/SimTop.fir#L6742048) · [FIRRTL 局部条件](../../ptmp/firrtl-ingest/F46/r7/local/SRT16Divint_7.fir#L6755) · [GSIM 门控降级](../../reference/gsim/src/clockOptimize.cpp#L180) · [GSIM 合并](../../ptmp/firrtl-ingest/F45/partition-gap-capacity15/gsim/trace.tsv#L21849440)

候选在 `event-exemption` 为合成门控 `bitAnd` 标记外层条件的位置。单时钟标量单写口的门控计算与写口同属一个 ComputeNode，且门控输入来自外部节点时，`mergeWhenNodes` 以该外部输入识别等待者，合成使能和原有依赖继续决定写入和就绪。小样中六个各带独立写使能的寄存器随外层门控同组，并以 32 组输入核对分图前后的状态。事件降级、分图和调度等六个原生套件通过。 [门控标记](../../wolvrix/lib/transform/event_exemption.cpp#L283) · [写入条件识别](../../wolvrix/lib/transform/grhsim/activity-partition.cpp#L639) · [小样分图](../../wolvrix/build/artifacts/grhsim-partitions/virtual/shared-write-clock-gate.tsv#L81) · [原生回归](../../ptmp/firrtl-ingest/F46/r8/regression/event-lowering.log)

### 12.1 整机复验

两个写入在候选的 `mergeWhenNodes` 并入 542 成员组 `933079`。该组最终为 7,001 成员。上游 `_T_1`、`_T` 所在组各仍有 68 个数据后继，代表源组的出度仍为 2，两条最终数据边保留。下次追查这 68 条后继中的首次分歧，可以核对还有哪些消费者在 GSIM 汇入同一组。 [候选条件合并](../../ptmp/firrtl-ingest/F46/r8/candidate/trace.tsv#L53594944) · [候选逆序合并](../../ptmp/firrtl-ingest/F46/r8/candidate/trace.tsv#L62914909) · [候选最终边](../../ptmp/firrtl-ingest/F46/r8/candidate/trace.tsv#L72647753)

| 指标 | 第 7 轮 GRH | 第 8 轮 GRH | GSIM | 第 8 轮相对第 7 轮 | 第 8 轮 GRH − GSIM |
| --- | ---: | ---: | ---: | ---: | ---: |
| 最终超节点数 | 85,640 | 83,500 | 84,553 | -2,140 | -1,053 |
| 最终跨组数据边 | 685,944 | 674,419 | 645,010 | -11,525 | +29,409 |
| 最终 16–30 成员的组 | 11,387 | 11,025 | 10,938 | -362 | +87 |
| 最终 31–100 成员的组 | 10,358 | 10,047 | 8,554 | -311 | +1,493 |

第 8 轮保留门控条件识别。最终组数从高于 GSIM 1.29% 变为低于 1.25%，绝对差缩小 34 组。跨组数据边差额缩小 28.2%，仍高于 GSIM 4.56%。末次 DCE 后 Value 无环，674,419 条最终数据边和 27,760 条仅顺序边通过拓扑顺序检查。24 线程耗时 15 分 2 秒，峰值 RSS 80.4 GiB。 [整机结果](../../ptmp/firrtl-ingest/F46/r8/candidate/summary.json) · [组大小](../../ptmp/firrtl-ingest/F46/r8/verify/sizes.tsv) · [拓扑顺序](../../ptmp/firrtl-ingest/F46/r8/verify/partition-order.json) · [资源日志](../../ptmp/firrtl-ingest/F46/r8/candidate/partition-resources.log)

本轮 2,599,015 个固定配对 Node 的最终合并对 Jaccard 从 51.53% 升至 51.80%。完整名单相同的组从 14,302 个变为 14,168 个，两端整组对齐率为 16.97% 和 16.76%。 [合并对](../../ptmp/firrtl-ingest/F46/r8/verify/merge-pairs.json) · [整组对齐](../../ptmp/firrtl-ingest/F46/r8/verify/supernode-alignment.json)

## 13. 第 9 轮 · 浮点发射队列的写入扇出

第 8 轮后，16–30 成员组到容量以内组仍是正差最大的分桶（+28,545 条）。选 `issueQueueFEX0_FaluFmacFcvtFcmpF2v.entries.compEnqOH_0_15 → _othersEntryEnqVec_17_T_283` 作为下一轮样本。两端入口均有这条边。第 7 轮的这批 16 个 `compEnqOH_0_*` 源，在 GRH `mergeOut1` 后各仍连到 32 个后继，GSIM 各连到 3 个。`mergeIn1` 随后在两端形成成员名单完全相同的 21 成员组，数据出度分别为 513 和 49，最终为 387 和 36。第 8 轮 GRH 该组的最终出度仍为 387。 [第 8 轮边差分桶](../../ptmp/firrtl-ingest/F46/r8/verify/edge-bin-deltas.tsv) · [FIRRTL 样本](../../build/xs/rtl/rtl/SimTop.fir#L5367493) · [GRH 各阶段边](../../ptmp/firrtl-ingest/F46/r8/issue-grh-stages.tsv) · [GSIM 各阶段边](../../ptmp/firrtl-ingest/F46/r8/issue-gsim-stages.tsv)

GRH 将 `_T_283` 及 `_T_285` 并入 `othersEntriesComp_15.entryReg.status.fuType$NEXT_15`。GSIM 把 `_T_283` 对应组并入 `2230338`，该组在前一步 `mergeWhenNodes` 已按 `_othersEntryEnqVec_17_T_376` 吸收了 42 个成员。下一步回查 GRH 对应计算的 FIRRTL `when`、末次 DCE 后表达式与 NodeBuilder 的条件和归属，并对照 `$NEXT` 写入的就绪依赖。 [GRH 收缩](../../ptmp/firrtl-ingest/F46/r7/candidate/trace.tsv#L62609410) · [GSIM 收缩](../../ptmp/firrtl-ingest/F45/partition-gap-capacity15/gsim/trace.tsv#L30384909) · [GSIM 条件分组](../../ptmp/firrtl-ingest/F45/partition-gap-capacity15/gsim/trace.tsv#L28260063)

抽取 `EntriesFaluFmacFcvtFcmpF2v` 及其 152 个依赖模块，将顶层抽象 `Reset` 具体化为 `UInt<1>`，两端使用同一输入。FIRRTL 的 `when io.commonIn.enq.valid` 给整个 `entryRegNext` 赋值。GRH 展平后，数组字段 `fuType` 的 mux `392429` 带 `firrtl.when`，`split-static-array` 创建第 15 个元素的 mux `436290` 时丢失该标记。`constant-analysis` 将正向共享条件化为 `assign`，`alias-analysis` 将其输入重定向到 `_T_376`，`common-expr` 前后定义一致。入口两种共享条件在 GRH 小样归到同一 `robIdx.flag` 计算片段，向 `fuType_15` 提供实际 mux 条件。 [原始 FIRRTL](../../build/xs/rtl/rtl/SimTop.fir#L5343855) · [展平后的数组 mux](../../ptmp/firrtl-ingest/F46/r9/local/grh-baseline/hier-flatten-1/node-details.jsonl#L5543) · [投影后的标量 mux](../../ptmp/firrtl-ingest/F46/r9/local/grh-baseline/split-static-array-1/node-details.jsonl#L5755) · [GRH 入口依赖](../../ptmp/firrtl-ingest/F46/r9/local/grh-baseline/trace.tsv#L577569) · [小样提取入口](../../ptmp/firrtl-ingest/F46/r9/local/Makefile)

候选在创建标量 mux 时复制原条件标记。小样末次 DCE 后仍保留该标记。`fuType_15` 的候选入口有多个片段，承载外层 mux 的主片段在 `mergeWhenNodes` 进入 67 成员组，另一片段仍是单成员。最终代表边继续跨组，目标组大小从 11 增至 558，GSIM 小样为 688。三版源组均为 21 成员，最终数据出度为 GRH 基线 498、候选 176、GSIM 19。数组投影与分图的两个原生测试套件通过。 [候选末次 DCE](../../ptmp/firrtl-ingest/F46/r9/local/grh/dead-code-elim-4/node-details.jsonl#L3614) · [候选条件分组](../../ptmp/firrtl-ingest/F46/r9/local/grh/trace.tsv#L769189) · [候选最终分组](../../ptmp/firrtl-ingest/F46/r9/local/grh/trace.tsv#L880119) · [GSIM 最终分组](../../ptmp/firrtl-ingest/F46/r9/local/gsim/trace.tsv#L624318) · [原生回归](../../ptmp/firrtl-ingest/F46/r9/regression/tests/test.log)

### 13.1 整机复验

整机中，`fuType_15` 的主片段在 `mergeWhenNodes` 进入 32 成员组 `1194517`。代表消费者 `_T_283` 在 `mergeOut1` 并入该组，数组片段随后也并入。实际写口 `fuType$NEXT_15` 最终位于另一个 12 成员组。代表边保留，仍从 21 成员源组指向一个 210 成员组。16 个 `compEnqOH_0_*` 在 `mergeOut1` 后各有 12 个数据后继，第 8 轮为 32 个，GSIM 为 3 个。该源组的最终出度由 387 降至 179，GSIM 为 36。 [第 9 轮代表样本](../../ptmp/firrtl-ingest/F46/r9/verify/issue-witness-summary.tsv) · [合并决定](../../ptmp/firrtl-ingest/F46/r9/candidate/trace.tsv#L53656802)

| 指标 | 第 8 轮 GRH | 第 9 轮 GRH | GSIM | 第 9 轮 GRH − GSIM |
| --- | ---: | ---: | ---: | ---: |
| 分图入口组数 | 2,682,738 | 2,687,138 | 2,704,289 | -17,151 |
| `mergeWhenNodes` 后组数 | 2,641,478 | 2,640,805 | 2,650,806 | -10,001 |
| `mergeOut1` 后组数 | 430,342 | 428,127 | 430,466 | -2,339 |
| `mergeSublings` 后组数 | 280,326 | 273,270 | 293,175 | -19,905 |
| 最终超节点数 | 83,500 | 79,761 | 84,553 | -4,792 |
| 最终跨组数据边 | 674,419 | 645,762 | 645,010 | +752 |
| 最终 ≤15 成员组 | 60,403 | 57,200 | 62,778 | -5,578 |
| 最终 >15 成员组 | 23,097 | 22,561 | 21,775 | +786 |

第 9 轮使跨组数据边差额缩小 28,657 条（97.4%），超节点绝对差扩大 3,739 组。组数缺口集中在容量以内。按源和目标组大小分桶，16–30 成员组指向容量以内组的边仍多 25,234 条，容量以内组指向 101–1,000 成员组的边少 17,984 条。整机使用 24 线程，耗时 15 分 8 秒，峰值 RSS 76.7 GiB。末次 DCE 后 Value 检环为 0。最终 645,762 条数据边和 27,619 条仅顺序边通过拓扑执行顺序核对。 [整机汇总](../../ptmp/firrtl-ingest/F46/r9/candidate/summary.json) · [组大小](../../ptmp/firrtl-ingest/F46/r9/verify/sizes.tsv) · [拓扑顺序](../../ptmp/firrtl-ingest/F46/r9/verify/partition-order.json) · [资源日志](../../ptmp/firrtl-ingest/F46/r9/candidate/partition-resources.log)

在 2,594,617 个固定配对 Node 上，最终合并对 Jaccard 从 51.83% 升到 51.89%，整组名单对齐由 14,168 个降到 13,491 个，第 9 轮两边整组对齐率分别为 16.91% 和 15.96%。 [合并对](../../ptmp/firrtl-ingest/F46/r9/verify/merge-pairs.json) · [整组对齐](../../ptmp/firrtl-ingest/F46/r9/verify/supernode-alignment.json)

## 14. 第 10 轮 · 容量以内的初次分图窗口

对第 9 轮容量以内的 GRH 最终组按全路径核对。329 个组的完整成员恰好是多个 GSIM 最终组的并集，涉及 871 个净少的组。328 个案例的粗化组也能按完整成员一一配对，在 GSIM 的初次分图顺序中均存在隔开的粗化组。其中 120 个案例的相关粗化组在 GRH 粗化快照中也分开，FIFO 重排把它们放到一起。 [取样统计](../../ptmp/firrtl-ingest/F46/r10/sample/sample.json)

组数差在 `mergeIn1` 后为 −1,900，经过 `mergeSublings` 扩大到 −19,905。双方兄弟组合并的阈值均为 30，GRH 输入中符合前驱条件的组为 75,267 个，GSIM 为 54,851 个。离线将 GRH 该步阈值调到 15 后得到 84,377 个最终组，同时把跨组数据边升至 671,420 条。 [兄弟组合并统计](../../ptmp/firrtl-ingest/F46/r10/siblings/stage-comparison.json) · [阈值重放](../../ptmp/firrtl-ingest/F46/r10/siblings/result.json)

选取 CSR InterruptFilter 的 `_ipriosTmp_result_minIprio_T_2640` 与 `_ipriosTmp_result_minIprio_T_2765`。原始 FIRRTL 分别从 `WIRE_22` 和 `WIRE_23` 的字段计算。两个节点所在的 5、8 成员粗化组在 GRH 和 GSIM 成员相同。GRH FIFO 将两组排列于 213435、213436，初次分图用一个 13 成员窗口收下。两组没有相互依赖，且各有独立的外部数据前驱和后继，DP 中该窗口的数据边代价 7 等于分开的 4＋3。GSIM 在位置 239853、239866 各自切分，中间有 15 成员粗化组。代表样本的合并差异首先发生在初次分图的拓扑顺序和切点。 [原始 FIRRTL](../../build/xs/rtl/rtl/SimTop.fir#L5094795) · [GRH 窗口及依赖](../../ptmp/firrtl-ingest/F46/r10/sample/csr-neutral-grh.tsv) · [GSIM 窗口及依赖](../../ptmp/firrtl-ingest/F46/r10/sample/csr-neutral-gsim.tsv)

固定第 9 轮粗化图，离线重放逐项复现已有 FIFO 顺序、切点、最终组 ID 和大小。LIFO 按组 ID 释放就绪后继时得到 82,908 组和 675,180 条数据边。直接使用粗化快照顺序得到 82,892 组和 665,527 条边。保持 FIFO，按数据和顺序依赖细分现有窗口，并要求拆开的每段都有原窗口外的数据前驱，得到 83,263 组和 645,762 条数据边，全部依赖边仍为 673,381 条。代表样本在 213436 切开。两份离线重放峰值 RSS 均低于 0.8 GiB。 [拓扑重放](../../ptmp/firrtl-ingest/F46/r10/replay/results.json) · [细分重放](../../ptmp/firrtl-ingest/F46/r10/replay/ties.json) · [代表样本重放](../../ptmp/firrtl-ingest/F46/r10/sample/subdivisions.json)

候选在单时钟初次分图生成原切点后，阻止会暴露原窗口内部依赖的切点。两窗口之间的依赖按源端和目标端各自的粗化组范围保护，保持已有的去重边。每个新增子窗口至少有一个来自原窗口外的数据前驱。原生回归核对具有公共前驱的写入保持同组，两组可独立触发的写入分开，且四条数据依赖保留。用 16 个输入组合、三次初始化比较状态。三个原生套件、六项流程用例和生成模型运行通过。 [实现](../../wolvrix/lib/transform/grhsim/activity-partition.cpp#L826) · [原生回归](../../ptmp/firrtl-ingest/F46/r10/regression/independent-windows.log) · [流程回归](../../ptmp/firrtl-ingest/F46/r10/regression/flow.log)

### 14.1 整机复验

| 指标 | 第 9 轮 GRH | 第 10 轮 GRH | GSIM | 第 10 轮 GRH − GSIM |
| --- | ---: | ---: | ---: | ---: |
| 最终超节点数 | 79,761 | 83,263 | 84,553 | −1,290（−1.53%） |
| 最终跨组数据边 | 645,762 | 645,762 | 645,010 | +752（+0.12%） |
| 最终 ≤15 成员组 | 57,200 | 60,702 | 62,778 | −2,076 |
| 最终 >15 成员组 | 22,561 | 22,561 | 21,775 | +786 |

与第 9 轮相比，组数绝对差缩小 73.1%。粗化结束的完整成员、边和 FIFO 顺序一致。原生切点、最终成员顺序及全部 645,762 条数据边和 27,619 条仅顺序边逐项符合重放，均满足拓扑执行顺序。代表样本恢复成原来的两个粗化组 `2323426`、`2323091`，成员分别与 GSIM 的 5、8 成员组相同。末次 DCE 后 Value 检环为 0。整机使用 24 线程，耗时 15 分 11 秒，峰值 RSS 78.8 GiB。 [整机汇总](../../ptmp/firrtl-ingest/F46/r10/candidate/summary.json) · [逐项复验](../../ptmp/firrtl-ingest/F46/r10/verify/result.json) · [资源日志](../../ptmp/firrtl-ingest/F46/r10/candidate/partition-resources.log)

在 2,594,617 个固定配对 Node 上，最终合并对 Jaccard 从 51.885% 变为 51.887%。整组名单对齐由 13,491 增至 13,769，两侧对齐率为 16.54% 和 16.28%。 [合并对](../../ptmp/firrtl-ingest/F46/r10/verify/merge-pairs.json) · [整组对齐](../../ptmp/firrtl-ingest/F46/r10/verify/supernode-alignment.json)

固定的 328 个粗化成员完全对应案例中，11 个在整机候选重新切分，其中 5 个恢复为与 GSIM 相同的成员分组。其余 317 个保持原分组。 [整机样本复验](../../ptmp/firrtl-ingest/F46/r10/sample/native-samples.json)

使用同一 FIRRTL、Wolvrix 库及容量 15、`when` 阈值 5 生成香山模拟器，分图组数和两类边总量复现整机审计。CoreMark 50k 启用 NEMU，双方的 72,349 条提交跟踪记录及拍号、35 个 UART 字节及观测时点一致，均止于模拟器周期 50,001。第 15,000 拍的首个进度快照差异与 F42 一致。`TrapEvent` 终点快照也复现 F42 的结果，GRH 为 73,583 条指令、第 49,997 拍、PC `0x8000131c`，GSIM 为 73,584 条、第 49,998 拍、PC `0x8000131e`。 [生成指纹](../../ptmp/firrtl-ingest/F46/r10/benchmark/model/generation-identity.json) · [发射统计](../../ptmp/firrtl-ingest/F46/r10/benchmark/model/activation-stats.json) · [CoreMark 50k 对账](../../ptmp/firrtl-ingest/F46/r10/benchmark/logs/coremark50k/comparison.json) · [F42 对账](../../ptmp/firrtl-ingest/F42/xiangshan-step-final/logs/coremark50k/comparison.json)

吞吐测量沿用 F42 留存的容量 15 GSIM 对照。两侧使用 Clang 22.1.2 及 `-O3 -march=native`，关闭 PGO、波形与提交跟踪，固定 CPU 2，按 GSIM、GRH、GRH、GSIM 的顺序运行。GRH 两次墙钟为 34.29、35.55 秒，GSIM 为 29.58、29.06 秒。两侧平均约为 1,432 和 1,705 模拟拍/秒，GRH 墙钟为 GSIM 的 1.191 倍，主机周期为 1.186 倍，主机退休指令为 1.339 倍。本次测量给出第 10 轮与留存 GSIM 的整机吞吐，细分窗口对第 9 轮的吞吐变化仍需同批对照。 [复验入口](../../ptmp/firrtl-ingest/F46/r10/benchmark/Makefile) · [配置和指纹](../../ptmp/firrtl-ingest/F46/r10/benchmark/paired/registration.json) · [逐次数据](../../ptmp/firrtl-ingest/F46/r10/benchmark/paired/results.json) · [配对汇总](../../ptmp/firrtl-ingest/F46/r10/benchmark/paired/summary.json)

## 15. 第 11 轮 · RenameBuffer 提交读的复位顺序

从第 10 轮沿用的粗化图选 `backend.inner.ctrlBlock.rob.rab.diffPtr.value`，追踪 `io.diffCommits.info.pdest_0` 和 `pdest_1` 的计算。原始 FIRRTL 从带复位的 `diffPtr.value` 计算两个循环队列下标，再各自读取 `renameBufferEntries[ptr].info`。GRH 在 `mergeIn1` 后保留两个 `pdest` 单成员组，两组的数据前驱相同，`mergeSublings` 将其归入同一兄弟组。GSIM 对应的两个下标计算各在 `mergeOut1` 形成 8 成员组，各仅剩 `diffPtr.value` 一个数据前驱以及 `_raw_reset_T` 一个顺序前驱。复位前驱在 `diffPtr.value` 之后就绪，因此 `mergeIn1` 拒绝将这些下标组折入 `diffPtr.value`。两个下标组分别给对应 lane 的 `pdest` 和 `ldest` 提供数据前驱。 [FIRRTL 下标与读取](../../build/xs/rtl/rtl/SimTop.fir#L1878195) · [GRH 粗化图](../../ptmp/firrtl-ingest/F46/r10/siblings/snapshots.tsv) · [GSIM 合并决定](../../ptmp/firrtl-ingest/F46/r10/siblings/rename-gsim-mergein.tsv)

GSIM 在 `AST2Graph` 的 `Node::updateDep` 中将异步复位条件连接到寄存器当前值的直接读者。整机入口的 `_raw_reset_T` 指向两个 `new_value` 组，随后在 `mergeOut1` 随成员转入下标组。本轮抽出 `RenameBuffer`，将顶层 reset 分别具体化为同步和异步类型。GSIM 异步版的 reset 组 `154574` 向两个 `new_value` 组各提供一条顺序边。同步版的对应入口没有这两条边，两个 8 成员下标组在 `mergeIn1` 均并入 `diffPtr.value`。异步版因 `dependency-order` 保留两组，最终两个下标各进入一个 32 成员组。整机同一源寄存器下共有 520 个 8 成员下标组被这条复位依赖阻止合并。 [GSIM 建边](../../reference/gsim/src/Node.cpp#L52) · [异步读者入边](../../ptmp/firrtl-ingest/F46/r11/local/async/gsim/reset-summary.tsv) · [异步合并决定](../../ptmp/firrtl-ingest/F46/r11/local/async/gsim/trace.tsv#L1575065) · [同步合并决定](../../ptmp/firrtl-ingest/F46/r11/local/gsim/trace.tsv#L1494364) · [整机合并决定统计](../../ptmp/firrtl-ingest/F46/r10/siblings/rename-gsim-blockers.txt)

GRH ingest 区分两种复位写口，整机 `diffPtr.value` 的专用写口标记为 `async`。抽取样本中，标记从 ingest 保留到分图，NodeBuilder 分别创建同步或异步专用复位组，两种类型的 `diffPtr.value` 都进入同一个 10 成员计算组。独立的 `ResetReaders` 小样把两个直接读者化为 `raw0` 和 `raw1`。两边都保留 `ptr` 到读者的数据边。GSIM 额外从复位条件指向读者，`mergeIn1` 的两次合并均被顺序约束阻止。GRH 的两个读者均并入 `ptr`，只有普通写口到专用复位写口的顺序边。 [GRH 同步抽取](../../ptmp/firrtl-ingest/F46/r11/local/grh/reset-summary.tsv) · [GRH 异步抽取](../../ptmp/firrtl-ingest/F46/r11/local/async/grh/reset-summary.tsv) · [最小 FIRRTL](../../ptmp/firrtl-ingest/F46/r11/minimal-reader/ResetReaders.fir) · [GSIM 小样](../../ptmp/firrtl-ingest/F46/r11/minimal-reader/gsim-witness.tsv) · [GRH 小样](../../ptmp/firrtl-ingest/F46/r11/minimal-reader/grh-witness.tsv)

GSIM 的异步复位组在 Compute 内执行复位，写入当前状态并激活读者。GRH 单时钟模型的普通执行路径在 Compute 读当前状态，把复位结果写到下一状态，再由 Commit 发布。首拍针对顶层复位的常量初始化另行处理。复制 GSIM 的复位顺序边无法提前发布 GRH 的复位值。若改从 GRH 专用复位写口连到读者，普通写入 `ptr := ptr + 1` 的读路径将经普通写口和复位写口闭合为环。异步复位候选需要先明确状态发布和读者激活的语义，再验证正常写入、复位及反馈路径。整机两项主指标目前沿用第 10 轮的 83,263 组和 645,762 条边，差额为 −1,290 组和 +752 条边。 [GRH 写口次序](../../wolvrix/lib/transform/grhsim/activity-partition.cpp#L470) · [GRH 单步和状态发布](../../wolvrix/lib/emit/grhsim/cpu-st-cpp.cpp#L3189) · [GSIM 复位调用](../../reference/gsim/src/cppEmitter.cpp#L975) · [第 10 轮整机汇总](../../ptmp/firrtl-ingest/F46/r10/candidate/summary.json)

为度量该合并决定对两项总量的影响，从第 10 轮的整机 `mergeOut1` 快照重放后续阶段。对照复现了粗化组顺序、规模、数据边及顺序边，并得到原有的最终组数与边数。只跳过代表读者的两次 `mergeIn1` 合并时，最终为 83,266 组、645,778 条数据边，组数差缩小 3，数据边差扩大 16。跳过该寄存器的全部 520 次同类合并时，最终为 83,428 组、646,756 条数据边，组数差缩小 165，数据边差扩大 994。两种重放中，代表读者都在 `mergeSublings` 再次同组。该重放保留了 GRH 的状态模型，用于衡量合并决定的影响。 [整机结果](../../ptmp/firrtl-ingest/F46/r11/rename-replay/result.json) · [重放入口](../../ptmp/firrtl-ingest/F46/r11/rename-replay/Makefile)

## 16. 第 12 轮 · 相邻窗口的去重数据边

从第 10 轮整机容量以内的相邻窗口取样。代表 Node 为 `cpu.l_soc.l3cacheOpt.slices_0.ms_2._T_216`，来自 `MSHR_66` 的缓存探测响应条件 `or(someClientHasProbeAckData, io.resps.sink_c.bits.hasData)`。抽取模块后，GRH 从 ingest 到末次 DCE 保留该 OR 及其两个直接前驱，GSIM 从 `Init` 到 `RemoveDeadNodes3` 保留相同的表达式类型和直接前驱数。同窗的任务有效位、`no_wait` 和 `can_start` 计算也符合这项核对。抽取会改变端口归属，整机窗口使用原始 trace 验证。 [原始 FIRRTL](../../build/xs/rtl/rtl/SimTop.fir#L8479900) · [GRH 末次 DCE](../../ptmp/firrtl-ingest/F46/r12/local-mshr/grh/dead-code-elim-4/rhs-root-signatures.tsv) · [GSIM 末次 DCE](../../ptmp/firrtl-ingest/F46/r12/local-mshr/gsim/stages/RemoveDeadNodes3/rhs-root-signatures.tsv) · [抽取复验](../../ptmp/firrtl-ingest/F46/r12/local-mshr/Makefile)

整机样本的五个粗化组按完整成员分别对应 GSIM 组。GRH 将它们连续排在 FIFO 的 `121744` 至 `121748`，按 `121748` 分成 10、1 成员两组。GSIM 将这五个粗化组分散在多个窗口，两个任务有效位的小组最终同组，`_T_216`、`no_wait` 和 `can_start` 各在不同组。GRH 改在 `121745`、`121747` 切分后得到 1、4、6 成员三组。`no_wait` 和 `can_start` 均依赖原最终组 `274082`，且都指向原最终组 `277990` 和 `278000`，将两者放入同组可共用这些边。全窗粗化数据边的跨窗次数相同，去重后的入边和出边合计由 16 降到 15。与 GSIM 共同的同组关系保持 16 对，GRH 多合并的关系由 29 降到 5 对。 [整机成员和证据边](../../ptmp/firrtl-ingest/F46/r12/adjacent-witness/result.json)

先对固定粗化图做离线重放。放开有数据出边的多成员根组参与第 10 轮的独立窗口细分，得到 83,648 组、645,762 条数据边。进一步考察把两个相邻窗口改切成三个的选择。保持容量、FIFO 次序和粗化数据边的跨窗次数，移动原切点一个粗化组，并新增一个切点。以原有外部窗口为端点计数，候选须减少一条去重数据边和一条去重依赖边。顺序选取互不重叠的窗口对，离线得到 865 次重切、84,128 组和 644,891 条数据边。865 个样本中有 279 个可完整配对，其中 259 个缩小与 GSIM 的同组关系差异，17 个扩大，3 个持平。 [根组细分重放](../../ptmp/firrtl-ingest/F46/r12/windows/results.json) · [相邻窗口重放](../../ptmp/firrtl-ingest/F46/r12/adjacent/result.json) · [配对样本](../../ptmp/firrtl-ingest/F46/r12/adjacent-witness/result.json)

原生候选在单时钟独立窗口细分之后应用这条规则，排除专用组、超容量组以及带效果顺序标记的组。若窗口包含入边与出边合计超过 500 的粗化组，也跳过搜索，以限制候选计数的开销。候选以同一 FIFO 顺序产生连续窗口。容量 4 的局部回归验证写入组重切后的成员关系和 51 条去重数据边，并比较三次初始化、每次 512 组输入的状态和输出。三个原生分图套件、六项流程测试和生成模型运行通过。生成 C++ 的单时钟复位、派生时钟和混合写口用例也通过。 [实现](../../wolvrix/lib/transform/grhsim/activity-partition.cpp#L914) · [原生回归](../../ptmp/firrtl-ingest/F46/r12/regression/adjacent.log) · [流程回归](../../ptmp/firrtl-ingest/F46/r12/regression/flow.log) · [生成 C++ 回归](../../ptmp/firrtl-ingest/F46/r12/regression/cpu.log)

### 16.1 整机复验

| 指标 | 第 10 轮 GRH | 第 12 轮 GRH | GSIM | 第 12 轮 GRH − GSIM |
| --- | ---: | ---: | ---: | ---: |
| 最终超节点数 | 83,263 | 84,120 | 84,553 | −433 |
| 最终跨组数据边 | 645,762 | 644,900 | 645,010 | −110 |
| 最终 ≤15 成员组 | 60,702 | 61,559 | 62,778 | −1,219 |
| 最终 >15 成员组 | 22,561 | 22,561 | 21,775 | +786 |

相对上一次原生基线，最终组数增加 857，跨组数据边减少 862。与 GSIM 的绝对差分别缩小 857 组和 642 条边。使用同一 `SimTop.fir`，容量 15、`when` 阈值 5，并复用 F45 的 GSIM 对照。整机使用 24 线程，耗时 14 分 48 秒，峰值 RSS 80.1 GiB。末次 DCE 后 Value 检环为 0。 [整机汇总、输入及库指纹](../../ptmp/firrtl-ingest/F46/r12/candidate/summary.json) · [GSIM 配置及版本](../../ptmp/firrtl-ingest/F45/partition-gap-capacity15/gsim/trace.tsv#L1) · [Value 检环](../../ptmp/firrtl-ingest/F46/r12/candidate/partition.log#L20147) · [资源日志](../../ptmp/firrtl-ingest/F46/r12/candidate/partition-resources.log)

粗化结束的完整成员、边和 FIFO 顺序逐项一致。857 处原生重切均符合各自的离线候选，包含代表窗口的 `121745`、`121747` 两个切点。审计从切点和粗化边重建全部成员及有向边，原生结果逐项吻合，644,900 条数据边及 27,619 条仅顺序边均满足拓扑顺序。跨窗的粗化数据边仍为 1,158,018 条。离线普查得到 865 处重切，原生额外排除了有效果顺序标记的窗，且多个窗口同时重切时有向端点对会共同变化。 [完整切点、成员及边核查](../../ptmp/firrtl-ingest/F46/r12/verify/result.json)

在 2,594,617 个固定配对 Node 上，最终合并对 Jaccard 从 51.8870% 升至 51.8876%。完整名单相同的组由 13,769 增至 13,786，GRH 和 GSIM 两侧对齐率分别为 16.39% 和 16.30%。 [合并对](../../ptmp/firrtl-ingest/F46/r12/verify/merge-pairs.json) · [整组对齐](../../ptmp/firrtl-ingest/F46/r12/verify/supernode-alignment.json)

以同一份冻结输入重新生成香山模拟器，发射统计与整机分图审计一致。CoreMark 50k 启用 NEMU。第 12 轮与第 10 轮的 72,349 条提交记录、35 个 UART 观测、50 个进度快照和终点一致。与 GSIM 对照时，双方的提交记录、拍号和 UART 观测一致，并均在模拟器周期 50,001 停止。第 15,000 拍的进度快照差异和 `TrapEvent` 终点差异与第 10 轮相同。 [生成指纹](../../ptmp/firrtl-ingest/F46/r12/benchmark/model/generation-identity.json) · [发射统计](../../ptmp/firrtl-ingest/F46/r12/benchmark/model/activation-stats.json) · [第 10 轮对照](../../ptmp/firrtl-ingest/F46/r12/benchmark/compare-r10/comparison.json) · [GSIM 对照](../../ptmp/firrtl-ingest/F46/r12/benchmark/logs/coremark50k/comparison.json)

吞吐使用第 10、12、12、10 轮的顺序，在 CPU 2 上各跑两次。两侧均为容量 15，使用同一编译配置，关闭 PGO、波形与提交跟踪。第 10 轮墙钟为 35.66、35.60 秒，第 12 轮为 35.58、35.61 秒，两轮平均分别为 35.630、35.595 秒，相差 0.10%，平均主机周期相差 0.0023%。四次均达到同一 NEMU 终点。 [配对配置](../../ptmp/firrtl-ingest/F46/r12/benchmark/paired-r10/registration.json) · [逐次结果](../../ptmp/firrtl-ingest/F46/r12/benchmark/paired-r10/results.json) · [配对汇总](../../ptmp/firrtl-ingest/F46/r12/benchmark/paired-r10/summary.json)

## 17. 第 13 轮 · ROB 入队选择的消费组

第 12 轮最终数据边净差为 −110 条。按源、目标组大小统计，16–30 成员组指向容量内组的边为 GRH 72,033 条、GSIM 46,849 条，相差 +25,184 条。容量内组指向 101–1,000 成员组的边相差 −18,062 条。逐阶段统计中，`mergeWhenNodes` 后 GRH 少 106,207 条数据边，经 `mergeOut1` 后多 79,147 条。 [最终分桶](../../ptmp/firrtl-ingest/F46/r13/sizes/difference.tsv) · [逐阶段边数](../../ptmp/firrtl-ingest/F46/r13/stage-edges/difference.tsv)

从第一档选 `cpu.l_soc.core_with_l2.core.backend.inner.ctrlBlock.rob._enqOH_T_4696`。它对入队 lane 0 的地址 `0x125` 比较结果加上 `canEnqueue[0]`，给该槽的字段选择提供条件。GRH 的 30 成员源组有 245 条边指向容量内组，GSIM 中该节点所在的 30 成员组有 60 条。GRH 源组的 30 个配对成员在 GSIM 分属两个组，追踪时固定同名节点及其 29 个同名直接消费者。`mergeWhenNodes` 后，这些消费者在两端仍分别占 29 个组。`mergeOut1` 后分别为 27 和 15 个，到最终分图分别为 27 和 14 个。 [FIRRTL 入队条件](../../build/xs/rtl/rtl/SimTop.fir#L2698906) · [源组扇出](../../ptmp/firrtl-ingest/F46/r13/fanout/result.json) · [固定消费者逐阶段对照](../../ptmp/firrtl-ingest/F46/r13/fanout/rob.json)

代表消费者 `_T_700941` 在 FIRRTL 中按 `enqOH_293[0]` 选择 lane 0 的 `crossFtqCommit`，经 OR 链汇入 `_T_700955`。GRH 的 `_T_700955` 在 `mergeOut1` 访问时只有一个数据后继，但目标 `2297744` 已有 7,001 个成员，容量条件阻止合并。随后 `_T_700941` 并入 `_T_700955` 的组，该组最终为 15 成员。GSIM 把 `_T_700941` 并入 `8110170`，最终 245 成员，其中有同一批直接消费者中的 14 个。GRH 的拒绝目标在 `mergeWhenNodes` 已聚合 5,280 个成员，下一步回查这批写入的实际 enable 与源 `when` 的对应关系。 [FIRRTL 字段选择](../../build/xs/rtl/rtl/SimTop.fir#L2699018) · [GRH 条件合并快照](../../ptmp/firrtl-ingest/F46/r12/candidate/trace.tsv#L59343615) · [GRH 容量决定](../../ptmp/firrtl-ingest/F46/r12/candidate/trace.tsv#L61904401) · [GRH 消费者合并](../../ptmp/firrtl-ingest/F46/r12/candidate/trace.tsv#L61924015) · [GSIM 消费者合并](../../ptmp/firrtl-ingest/F45/partition-gap-capacity15/gsim/trace.tsv#L30024478)

代表写口 `robEntries.debug_fusionNum$NEXT_351` 的源 FIRRTL 在 `_T_839612` 的 `when` 内，条件取自 `enqOH_351`。第 12 轮 GRH 生成代码中的实际使能为 `_T_849939` 经 `grh.assign` 转发后与 `!_raw_reset_T` 相与。`_T_849939` 来自同一槽位的另一套 `enqOH_703`，其原始 `when` 更新该槽的 `valid`。转发 op `9533456` 属于入口 ComputeNode `2303990`，该节点的语义名是 `robEntries.debug_commitType$NEXT`。入口的数据路径为 `2297743`（`_T_849939`）→ `2303990`（转发）→ `2297744`（写入）。GSIM 的入口从 `_T_849939` 所在组 `1461267` 直接连到该写口所在组 `8122900`，写口随后在 `mergeWhenNodes` 并入 15 成员组 `8110228`。 [FIRRTL 写入条件](../../build/xs/rtl/rtl/SimTop.fir#L2852586) · [FIRRTL 字段写入](../../build/xs/rtl/rtl/SimTop.fir#L2855186) · [FIRRTL 同槽条件](../../build/xs/rtl/rtl/SimTop.fir#L2985572) · [GRH 实际转发](../../ptmp/firrtl-ingest/F46/r12/benchmark/model/grhsim_SimTop_tu175.cpp#L37102) · [GRH 实际使能](../../ptmp/firrtl-ingest/F46/r12/benchmark/model/grhsim_SimTop_tu198.cpp#L30636) · [GRH 转发归属](../../ptmp/firrtl-ingest/F46/r12/candidate/trace.tsv#L11834604) · [GRH 入口入边](../../ptmp/firrtl-ingest/F46/r12/candidate/trace.tsv#L43625947) · [GRH 入口出边](../../ptmp/firrtl-ingest/F46/r12/candidate/trace.tsv#L43754637) · [GSIM 入口边](../../ptmp/firrtl-ingest/F45/partition-gap-capacity15/gsim/trace.tsv#L12561824) · [GSIM 条件组](../../ptmp/firrtl-ingest/F45/partition-gap-capacity15/gsim/trace.tsv#L29240158)
两套 FIRRTL 入队向量逐路等价。每一路都用对应的 `canEnqueue[i]` 限定 `allocatePtrVec[i].value == 0x15f)，再归约八路并与 `!io.redirect.valid` 相与。第一份条件控制字段写入，第二份条件用于 `valid` 的更新分支。展平时两份具名条件各自保留。此时最终的转发 op `9533456` 仍是一个无结果锚点的 mux，挂在多个字段的原始数组写入语义下，写口 `9533572` 已使用其结果和复位抑制组合成使能。 [源条件第一套](../../build/xs/rtl/rtl/SimTop.fir#L2852540) · [源条件第二套](../../build/xs/rtl/rtl/SimTop.fir#L2985489) · [展平后的具名条件](../../ptmp/firrtl-ingest/F46/r13/whole-provenance/hier-flatten-1/rhs-root-signatures.tsv#L8) · [展平后的条件 mux](../../ptmp/firrtl-ingest/F46/r13/whole-provenance/hier-flatten-1/node-details.jsonl#L181902) · [展平后的实际使能](../../ptmp/firrtl-ingest/F46/r13/whole-provenance/hier-flatten-1/node-details.jsonl#L181992)

组 `2297744` 的 5,280 个成员都是普通写入，覆盖 352 个 ROB 槽位，每槽 15 个字段。全部成员的入口数据前驱都包含 `2303990` 和 `_raw_reset_T`。GSIM 的槽 293 条件组 `8110170` 包含同样的 15 个字段写入。GRH 的共享转发在这一阶段把独立的槽位条件集中到同一个调度前驱。 [GRH 前几次合并](../../ptmp/firrtl-ingest/F46/r12/candidate/trace.tsv#L53628972) · [成员和共同前驱核对](../../ptmp/firrtl-ingest/F46/r13/fanout/writer-groups.json)

以第 12 轮入口边为输入，将这 5,280 个写入按槽位改为 352 个条件组，再重放 `mergeOut1` 至单窗细分。对照逐项复现第 12 轮的粗化顺序和边，以及相邻窗口重切前的 83,263 组、645,762 条数据边。按槽拆分后，`_T_700941` 在 `mergeOut1` 进入 260 成员组，接近 GSIM 的最终 245 成员组。该重放的整机结果为 78,768 组、574,319 条数据边，两项差距均扩大。重放保留入口依赖，末尾使用单窗细分，因此用于衡量这个条件分组决定的影响。 [离线重放](../../ptmp/firrtl-ingest/F46/r13/lane-replay/result.json) · [复验入口](../../ptmp/firrtl-ingest/F46/r13/lane-replay/Makefile)

原生候选扩展 NodeBuilder 对共享恒等赋值的归属规则。对于没有独立锚点的同类型转发，如果所有用途都是 FIRRTL `when` 条件或带标记的复位抑制条件，则使用已有的检环逻辑尝试将它归入具名输入的生产者。写口的实际使能和复位继续决定执行，`mergeWhenNodes` 仍按实际依赖判定就绪。两个独立条件各驱动六个复位寄存器的小样中，两批写入各自合并成组，32 组输入下分图前后状态读回一致。三个原生分图套件和六项流程测试通过。 [小样分图](../../wolvrix/build/artifacts/grhsim-partitions/virtual/forwarded-write-conditions.tsv) · [原生回归](../../ptmp/firrtl-ingest/F46/r13/regression/native.log) · [流程回归](../../ptmp/firrtl-ingest/F46/r13/regression/flow.log)

两槽 FIRRTL 小样保留每槽的两份同义比较、六个受复位抑制的字段写入和单独的 `valid` 更新。GRH 在 `alias-analysis` 后仍有两份具名条件，`common-expr` 后只保留各槽的 `validGate`。原生候选与 GSIM 在 `mergeWhenNodes` 均将每槽的六个字段写入组成一组。 [FIRRTL 小样](../../ptmp/firrtl-ingest/F46/r13/local-rob/RobSlots.fir) · [共享前具名条件](../../ptmp/firrtl-ingest/F46/r13/local-rob/grh/alias-analysis-1/rhs-root-signatures.tsv#L3) · [共享后具名条件](../../ptmp/firrtl-ingest/F46/r13/local-rob/grh/common-expr-1/rhs-root-signatures.tsv#L3) · [GRH 条件合并](../../ptmp/firrtl-ingest/F46/r13/local-rob/grh/trace.tsv#L1163) · [GSIM 条件合并](../../ptmp/firrtl-ingest/F46/r13/local-rob/gsim/trace.tsv#L666)

### 17.1 整机回溯与候选复验

整机逐 pass 快照中，`constant-analysis` 将 op `9533456` 从 mux 化为恒等赋值，仍读取 `_T_839612` 的 Value `4547904`。`alias-analysis` 和 `pattern-detect` 保留该输入。`common-expr` 首次将其改为同槽等价条件 `_T_849939` 的 Value `4663438`。末次 DCE 保留转发结果 `9192038` 和普通写入口。第 12 轮 NodeBuilder 将这项多归属转发放入共享数组字段片段，多个槽位的条件因而共享一个调度前驱。GSIM 的末次 DCE 图已由槽 351 的条件直接连到代表写口。 [逐 pass 汇总](../../ptmp/firrtl-ingest/F46/r13/whole-provenance/result.json) · [共享前赋值](../../ptmp/firrtl-ingest/F46/r13/whole-provenance/pattern-detect-1/node-details.jsonl#L1011440) · [共享后赋值](../../ptmp/firrtl-ingest/F46/r13/whole-provenance/common-expr-1/node-details.jsonl#L964309) · [末次 DCE](../../ptmp/firrtl-ingest/F46/r13/whole-provenance/dead-code-elim-4/node-details.jsonl#L824806) · [GSIM 末次 DCE](../../ptmp/firrtl-ingest/F45/gsim/final-dce/native-adjacency.tsv#L1107016)

整机候选将转发 op `9533456` 归入 `_T_849939` 的 ComputeNode，恢复到代表写口的直接数据边。槽 293 和 351 在 `mergeWhenNodes` 各进入一个 15 成员组。`_T_700941` 经 `mergeOut1` 并入槽 293 的 260 成员组，并保持到最终分图，GSIM 对应组为 245 成员。固定的 29 个同名直接消费者在 `mergeOut1` 后分属 14 组，GSIM 此时为 15 组。最终两端均为 14 组，第 12 轮 GRH 为 27 组。 [候选见证节点](../../ptmp/firrtl-ingest/F46/r13/verify/witness.json) · [第 12 轮和 GSIM 对照](../../ptmp/firrtl-ingest/F46/r13/fanout/rob.json)

| 最终指标 | 第 12 轮 GRH | 第 13 轮候选 | GSIM | 第 13 轮候选 − GSIM |
| --- | ---: | ---: | ---: | ---: |
| 超节点数 | 84,120 | 79,435 | 84,553 | −5,118 |
| 跨组数据边 | 644,900 | 573,186 | 645,010 | −71,824 |
| ≤15 成员组 | 61,559 | 57,208 | 62,778 | −5,570 |

保持同一香山输入、容量 15 和 `when` 阈值 5。候选比第 12 轮少 4,685 组和 71,714 条数据边，两项绝对差分别扩大相同数量。16–30 成员组指向容量内组的差值从 +25,184 变为 −7,095，容量内组之间的差值从 −4,512 变为 −37,841。`mergeOut1` 后的全图数据边差从 +79,147 缩到 +41,208，到最终分图已变为 −71,824。24 线程整机采集耗时 17 分 37 秒，峰值 RSS 74.2 GiB。末次 DCE 后 Value 无环，573,186 条最终数据边和 27,930 条仅顺序边均通过拓扑顺序检查。生成 C++ 的单时钟复位、派生时钟及混合写口用例通过。 [整机汇总及指纹](../../ptmp/firrtl-ingest/F46/r13/candidate/summary.json) · [候选边分桶](../../ptmp/firrtl-ingest/F46/r13/verify/sizes.tsv) · [逐阶段数据边](../../ptmp/firrtl-ingest/F46/r13/verify/stage-edges.tsv) · [Value 检环](../../ptmp/firrtl-ingest/F46/r13/candidate/partition.log#L20147) · [拓扑核验](../../ptmp/firrtl-ingest/F46/r13/verify/partition-order.json) · [资源日志](../../ptmp/firrtl-ingest/F46/r13/candidate/partition-resources.log) · [生成 C++ 回归](../../ptmp/firrtl-ingest/F46/r13/regression/cpu.log)

在两轮共同配对的 2,594,532 个 Node 上，最终合并对 Jaccard 从 51.89% 升至 52.89%。完整成员名单相同的组从 13,786 降至 13,737，候选的 GRH、GSIM 两侧整组对齐率分别为 17.29% 和 16.25%。 [合并对](../../ptmp/firrtl-ingest/F46/r13/verify/merge-pairs.json) · [整组对齐](../../ptmp/firrtl-ingest/F46/r13/verify/supernode-alignment.json)

F46 以第 13 轮作为默认分图实现。该轮将代表 ROB 槽位恢复为独立条件组，整机容量 15 的 CoreMark 50k 配对均值比第 12 轮快 3.02%。第 12 轮作为分图数量对照保留在实验产物中，容量 15 下比 GSIM 少 **433 组和 110 条数据边**。第 13 轮的组数及边数差距更大，分别为 −5,118 组和 −71,824 条边。第 13 轮实现与回归已同步到 Wolvrix 默认源码，分图相关的三个原生 CTest 全部通过。 [默认实现](../../wolvrix/lib/transform/grhsim/activity-partition.cpp#L539) · [回归](../../wolvrix/tests/transform/test_grhsim_virtual_partitions.cpp#L501) · [恢复后 CTest](../../ptmp/firrtl-ingest/F46/r13/regression/default-restored.log) · [第 13 轮整机汇总](../../ptmp/firrtl-ingest/F46/r13/candidate/summary.json) · [第 12 轮整机对照](../../ptmp/firrtl-ingest/F46/r12/candidate/summary.json) · [配对吞吐汇总](../../ptmp/firrtl-ingest/F46/r13/benchmark/paired-r12/summary.json)

### 17.2 CoreMark 50k 配对吞吐

使用容量 15 的两轮整机分图，各从同一份冻结 `SimTop.fir` 生成模型。第 13 轮在只读的隔离源码和 Python 安装目录中使用归档候选实现，源码指纹与候选记录一致。生成 activation stats 复现 79,440 个含复位组的超节点、573,186 条数据边和 601,116 条依赖边。模型均以 `O3 -march=native` 编译，Clang 22.1.2，关闭 PGO、波形和性能插桩。用相同的第 12 轮 CoreMark 50k 日志逐拍对账，两轮均有 72,349 条提交、35 个一致的 UART 观测、50 个一致的进度快照，且终点均为第 49,997 拍的 PC `0x8000131c`。 [第 13 轮生成指纹与分图计数](../../ptmp/firrtl-ingest/F46/r13/benchmark/model/generation-identity.json) · [激活统计](../../ptmp/firrtl-ingest/F46/r13/benchmark/model/activation-stats.json) · [CoreMark 对账](../../ptmp/firrtl-ingest/F46/r13/benchmark/logs/coremark50k/comparison.json) · [隔离构建源码及库指纹](../../ptmp/firrtl-ingest/F46/r13/benchmark/compiler-fingerprints.json)

两个版本使用同一台主机的 CPU 2，以第 12、13、13、12 轮的顺序各测两次。每次都跑到同一 NEMU 终点。第 12 轮墙钟为 35.55、35.60 秒，均值 35.575 秒。第 13 轮为 34.42、34.58 秒，均值 34.500 秒。第 13 轮均值少 1.075 秒，即墙钟耗时降低 **3.02%**。平均主机周期从 183.549G 降至 178.002G，少 **3.02%**。这批测量中，第 13 轮模型运行更快，尽管其最终超节点数和跨组数据边总量与 GSIM 的差距更大。 [配对配置和输入指纹](../../ptmp/firrtl-ingest/F46/r13/benchmark/paired-r12/registration.json) · [逐次运行结果](../../ptmp/firrtl-ingest/F46/r13/benchmark/paired-r12/results.json) · [配对汇总](../../ptmp/firrtl-ingest/F46/r13/benchmark/paired-r12/summary.json)
