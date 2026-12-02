# F44 · 单时钟模型的双端图结构对照

F43 第 5 轮后，单时钟 GRHSIM 的香山 CoreMark 50k 无 PGO 墙钟为 GSIM 的 **1.56 倍**（32.23 秒对 20.69 秒）。F40 到 F43 从生成代码和硬件计数反向找热点。F44 改为正向梳理：沿生成流程，对照两端单时钟模型实际处理的图，先回答分图前和分图后的结构各差在哪里、差多少。 [F43 第 5 轮](F43-single-clock-performance.md#第-5-轮--单周期-next-写入与活动位交接)

**F44 只做分析，交付一份按规模排序的结构差异清单。** 每项差异写明首次出现的边界、涉及的 Node 和边数、代表样本及其产生的 pass。修复放到后续阶段，按清单逐项立项。F44 期间只改采集和对照工具。

## 1. 起点

两端最终生成物的已知静态和动态计数如下。GRH 为第 5 轮模型，分图容量 64，逐拍系统任务独占分区。GSIM 为同批对照模型，分图容量 15。 [GRH 活动统计](../../ptmp/firrtl-ingest/F43/r05-next-activity/model/activation-stats.json) · [GSIM 发射统计](../../ptmp/firrtl-ingest/F42/benchmark/gsim-matched/gsim-compile/model/SimTop_supernode_stats.json) · [每拍执行次数](../../ptmp/firrtl-ingest/F43/r05-count/activity.json)

| 指标（沿用现有产物中的计数） | GRH 第 5 轮 | GSIM |
| --- | ---: | ---: |
| 分区（超节点）数 | 41,163 | 84,411 |
| 分区间数据边 | 400,222 | 644,597 |
| 每拍执行的分区数 | 15,463.7 | 15,323.3 |
| 每拍执行分区占全部分区的比例 | 37.6% | 18.2% |

这张表保留了启动计划时已有产物中的计数，用来呈现待核查差异。它们在阶段和纳入的超节点类别上尚未对齐，不能由现有总数直接推出两端每拍求值 Node 数的差异。结构对照会先统一统计边界，再分别分析分图前 Node 图、容量设置和相同容量下的成员划分。

**计数口径审计与容量 21 预实验（2026-11-30）** 发现表中的分区数不是同一 population。GRH `activation-stats.json.compute_supernodes` 统计单时钟 Compute owners，来自发射器读取的 `grhsim.computePartitionOrder`；GSIM `SimTop_supernode_stats.json.supernodes` 统计 C++ emitter 中 `cppId >= 0` 的所有发射超节点，包含非 Compute 特殊组。两端的分区间边统计也需要先按同一阶段和超节点类别过滤，再作差，不能用现有总分区数的差推断 GRH 漏了约一半工作。

按要求从 F42 未分区 flat GRH 检查点重分图，保留 F43 第 5 轮 emitter 设置和逐拍任务独占规则，容量 21 得到 **84,117 个 Compute owners**、**726,968 条 Compute 数据边**。容量 15、18、20 分别得到 102,768、91,503、87,419 个 Compute owners。容量 21 的 Compute owner 数值接近 GSIM 发射统计的 84,411，但仍相差 294，而且两侧总数的 population 不同。容量 21 CoreMark 50k 对账中，72,349 条提交 trace、UART 和两端共有的架构状态均一致，候选结束快照比 GSIM 少一条退休指令、一个 cycle，与 F43 第 5 轮相同。CPU 2 无 PGO 交错配对的两次候选耗时为 32.94、32.99 秒，GSIM 为 20.88、20.89 秒，均值分别为 **32.965 秒和 20.885 秒**，比值 **1.578**。F43 第 5 轮容量 64 的历史配对为 32.225 秒对 20.690 秒，比值 1.558。容量 21 候选比容量 64 的历史均值慢 **2.30%**，归一到各自同批 GSIM 后比值增加约 **1.34%**。本次对账、容量统计、配对 summary 和输入指纹分别见[正确性比较](../../ptmp/firrtl-ingest/F44-capacity21-r05/logs/coremark50k/comparison.json)、[GRH 活动统计](../../ptmp/firrtl-ingest/F44-capacity21-r05/model/activation-stats.json)、[配对 summary](../../ptmp/firrtl-ingest/F43/capacity21-vs-gsim/summary.json)和[配对注册信息](../../ptmp/firrtl-ingest/F43/capacity21-vs-gsim/registration.json)。容量 64 的历史基线见[F43 配对 summary](../../ptmp/firrtl-ingest/F43/r05-vs-gsim/summary.json)。后续结构分析应使用同阶段、同 population 的计数解释差异。

F38 和 F39 的分图对照建立在通用事件模型上，GRH 的写口、事件和输出在分图前已被剥离，入口成员比 GSIM 少 228,010 个。单时钟模型从转换后的整图直接分图，写口、NEXT 和逐拍任务都在图内，与 GSIM 的 `sortedSuper` 口径更接近。旧结论不能直接沿用，本阶段重新采集。 [F39 容量 15 结构](F39-compute-partition-alignment-plan.md#容量-15-的最终分图结构) · [单时钟分图入口](../../wolvrix/lib/transform/grhsim/activity-partition.cpp#L837)

## 2. 比较对象与观察点

对照的基本单位是 SemanticNode。GRH 侧取 `SemanticTree` 的叶 Node 及其成员 op，GSIM 侧取 `Node` 及其表达式树。两端用层级全名一对一配对，重名和拆分片段沿用 F38 的来源与依赖消歧。同名率是本阶段所有结构统计的分母，各观察点都报告，并报告双向未配对数。

| 观察点 | GRH 单时钟流程 | GSIM | 对照内容 |
| --- | --- | --- | --- |
| P0 分图前库存 | 第四次 `dead-code-elim` 返回后、`grh-to-grhsim` 前 | `RemoveDeadNodes3` 返回后 | Node 库存、同名率、Node 内容规模、状态与读写口 |
| P1 分图入口 | `event-free-activity-partition` 的 `entry` 快照 | `graphPartition()` 首次收缩前的 `sortedSuper` | 参与分图的 Node、Node 间数据边和顺序边、特殊标记 |
| P2 粗化各阶段 | `mergeResetAll` 至 `mergeSublings` 各快照 | 同名阶段快照 | 逐阶段组数、成员划分 |
| P3 分图后 | `graphInitPartition` 快照 | `DpProfileAfterInitPartition` | 成员划分、组大小、组间边、拓扑位置 |
| P4 发射前 | 发射器实际使用的分区和活动边 | `Replication` 后进入 `cppEmitter` 的超节点 | 分图后到发射之间两端各自的改动 |

P0 到 P1 之间，GRH 经过 `grh-to-grhsim` 和 Node 构建，GSIM 没有对应步骤。这一段单独核对：哪些 P0 Node 没有进入分图、哪些被拆成多个执行片段、哪些新增 Node 没有 SemanticNode 归属。P3 到 P4 之间，GSIM 的 `replicationOpt` 会把部分 Node 复制到使用方，F39 的容量 15 构建在分图后报告 84,561 组，发射统计为 84,411 组。这一段记录两端各自改了什么，以免把发射前的差异算到分图上。 [GRH 流水线](../../scripts/wolvrix_xs_grhsim.py#L87) · [GSIM 流水线](../../reference/gsim/src/main.cpp#L1008) · [GSIM 复制优化](../../reference/gsim/src/replication.cpp#L59)

**输入和配置固定。** 两端使用同一份 `SimTop.fir`，记录 SHA-256。GRH 从 F42 保存的优化后展平检查点恢复，沿用第 5 轮的分图和发射参数。GSIM 使用与跑分二进制相同的生成器和参数，包括 `__DOT__` 命名分隔符，配对前把名字规范化到同一分隔形式。GRH 采两档分图配置：

- **跑分配置**：容量 64，`when` 阈值 5，逐拍系统任务独占分区。它与性能数据直接对应。
- **同容量配置**：容量 15，其余不变。它与 GSIM 15 对照，把容量差异从成员划分差异中分离出来。

P0、P1 和 P2 与容量无关，两档共用一次采集。 [F42 检查点](../../ptmp/firrtl-ingest/F42/xiangshan-step-checkpoint/xiangshan_flat_grh.json) · [复验入口](../../ptmp/firrtl-ingest/F42/Makefile)

## 3. 分图前的结构对照

### 3.1 Node 库存和配对

P0 已从当前单时钟版本采集。GRH 使用 F42 保存的 post-opt flat checkpoint，GSIM 使用同一份 `SimTop.fir` 并停在 `RemoveDeadNodes3`。按完整层级路径精确匹配，GRH 的 2,559,438 个 Node 中有 2,543,818 个在 GSIM 找到同名 Node，命中率 **99.3897%**，剩余 15,620 个未匹配。GRH 和 GSIM 两侧均无匿名名或重名。反向 GSIM 命中率为 70.4144%，对应 3,612,639 个 GSIM Node。两侧输入 FIRRTL SHA-256 均为 `b313a3ecd154cbd9279b14403709806b95fb136cf44b475e9def46a926ecb26b`。完整计数、采集阶段、二进制指纹和未匹配列表见[比较结果](../../ptmp/firrtl-ingest/F44/single-clock-prepartition-nodes/comparison.json)和[未匹配 GRH Node](../../ptmp/firrtl-ingest/F44/single-clock-prepartition-nodes/unmatched-grh-nodes.tsv)。

P1 已采集 GRH 容量 21 的入口 trace。双端 P1 配对以及内容、依赖和类别对照待完成。历史 F35 结果使用通用事件流程。

- 报告 `M/N`（GRH Node 中有 GSIM 同名对应的比例）和反向比例，以及两端重名、无名数量。
- 两端 Node 按同一套类别划分并分类报告：组合 Node、寄存器读侧、寄存器写侧（GSIM 的 `$NEXT`）、memory 读口和写口、数组 Node、外部模块与 DPI、系统任务、顶层输入输出。每类给出两端数量、配对数和两侧独有数。
- GRH 独有的 Node 逐类列名并写明保留理由。没有正当理由的归为优化缺口，追到首次产生它的 pass。GSIM 独有的 Node 只分类计数。

#### GRH 从 SemanticNode 到分区入口的计数

容量 21 复跑的已分区检查点与原容量 21 检查点 SHA-256 一致。入口 trace 在任何超节点合并前记录了 **2,618,778 个 Compute Node**，其中 2,618,387 个使用了 P0 的 2,477,384 个不同 SemanticID。以 P0 的 2,559,438 个 SemanticNode 为起点，按每个 SemanticID 保留一个名额对账。 [入口 trace](../../ptmp/firrtl-ingest/F44/node-builder-audit/partition.tsv) · [计数明细](../../ptmp/firrtl-ingest/F44/node-builder-audit/reconciliation.tsv)

| 变化 | Node 数 |
| --- | ---: |
| 与其他 Compute Node 共用 SemanticID 的状态写节点 | +125,620 |
| 与普通节点共用 SemanticID、独立调度的逐拍系统任务 | +7,836 |
| 与普通节点共用 SemanticID、为维持调度图无环而保留的片段 | +7,547 |
| 分区入口没有 SemanticID 的节点 | +391 |
| 未被任何入口节点选作标识的 P0 SemanticID | −82,054 |
| 净变化 | **+59,340** |

`NodeBuilder` 将同一目标状态的普通写和复位写归到同一个写节点，整个模型的 330,332 个写操作形成 146,301 个写节点。写节点取目标状态声明的 SemanticID，因此会与读取或其他计算共用 ID。例如 `timer` 和 `timer$NEXT` 在 P0 各占一个叶节点，入口中 `node_2617887` 读取当前值，`node_2617886` 计算写入条件和数据，`node_2618777` 归并两个写口并更新状态。7,547 个普通片段在 trace 中标为 `cyclic-owner`。语义成员横跨其他节点时，把它们全并到一起可能在节点图中产生调度环。 [分区构图](../../wolvrix/lib/transform/grhsim/activity-partition.cpp#L328) · [定时器 trace](../../ptmp/firrtl-ingest/F44/node-builder-audit/partition.tsv#L13345020)

#### 系统任务的分图与激活

GRH 第 3 轮引入的逐拍独占规则在容量 21 的入口产生了 7,836 个独立任务节点，运行时每拍激活它们所在的超节点。GSIM 的 `assert`、`printf` 和 `stop` 建图为 `NODE_SPECIAL`，可以与组合逻辑合并进普通超节点，由活动位派发。DCache BloomFilter 的同一个 `$fatal` 在 GSIM 中转为 `gAssert`，与组合计算共用超节点 41457。该超节点在容量 15 的 CoreMark 50k 计数版中进入了 102 次，总步数为 50,101。F43 第 6 轮将单周期系统任务改为随组合逻辑共同分图、按值变化激活。 [GRH 第 3 轮](F43-single-clock-performance.md#第-3-轮--逐拍任务的分区) · [GSIM 活动位守卫](../../reference/gsim/src/cppEmitter.cpp#L845) · [生成的断言](../../ptmp/firrtl-ingest/F39/capacity15/gsim15/gsim-compile/model/SimTop140.cpp#L19477) · [执行次数](../../ptmp/firrtl-ingest/F41/r14/gsim-census/fires.tsv#L41460) · [F43 第 6 轮](F43-single-clock-performance.md#第-6-轮方案--写口分组与系统任务调度)

### 3.2 Node 内容规模

同名 Node 在两端的计算量可能不同。每个 Node 采集以下属性，已配对的逐对比较，未配对的分侧汇总。

| 属性 | GRH | GSIM |
| --- | --- | --- |
| 内容规模 | 成员 op 数，按 op 种类分计 | 表达式树 ENode 数，按 op 种类分计 |
| 位宽 | 锚点 Value 位宽，是否超过 64 位 | Node 位宽，是否超过 64 位 |
| 形状 | 标量或数组，数组维度和元素数 | 同左 |
| 共享 | 被多个 Node 共同引用的成员 op 数 | 表达式树内重复子树数 |

报告两端内容规模总量、已配对 Node 的规模比分布，以及规模差最大的 Node 清单。一个 op 在 GRH 可同时归属多个 Node，统计时区分按 Node 累计和按 op 去重两种口径。例如 GSIM 的 `a = mux(c, x + y, z)` 是一个含 3 个运算 ENode 的 Node，GRH 的同名 Node 若含 `add`、`mux` 及一个额外的位宽调整 op，则规模为 3 对 3 加 1 个单侧 op，后者进入单侧 op 种类统计。

### 3.3 Node 间的依赖

P1 的入口图是分图算法的直接输入。在已配对 Node 上比较：

- **边集。** 两端共有的边、GRH 独有边、GSIM 独有边，各按数据边和顺序边分计。独有边按形成原因归类，例如一端端点未配对、共享表达式改接、状态读写边的口径、副作用顺序。
- **度。** 每个已配对 Node 的入度和出度逐对比较。`mergeOut1` 和 `mergeIn1` 只看度是否为 1，统计度在两端跨越 1 这条界线的 Node 数，这部分直接决定粗化分歧。
- **状态读写。** 每个状态的读者 Node 数、写口数和写口所在 Node。GSIM 的寄存器读侧和 `$NEXT` 是两个 Node，GRH 的状态声明、读口和写口各有归属，先写明两端的对应规则再比较。F36 的状态配对结果可作起点。 [F36 状态与访问形状](F36-state-port-alignment-plan.md)
- **特殊 Node。** 两端标为特殊、不参与普通合并的 Node 清单及原因。GRH 包括外部模块、逐拍系统任务和无时钟系统任务，GSIM 包括外部模块、reset 组和恒活跃组。

### 3.4 交付

P0 和 P1 各一张库存表、一张类别表、内容规模分布、边集差异分类表，以及每类差异至少三个带全名的样本。样本记录两端 Node ID、成员或表达式、前驱和后继。

## 4. 分图后的结构对照

### 4.1 逐阶段组数

沿用 F39 的逐阶段表，在单时钟模型上重新填写入口、`mergeResetAll`、`mergeWhenNodes`、`mergeOut1`、`mergeIn1`、`mergeSublings` 和 `graphInitPartition` 七个阶段的两端组数、差值和分组不同的已配对 Node 数。两档容量各填一列最终阶段。

#### 容量 15 的 F43 第 6 轮对照

三组 GRH 均从同一份 F42 优化后展平检查点重分图。系统任务改为随超节点活动执行后，入口减少 7,833 个 Compute Node。加入 `$NEXT` 写口分组后，入口再减少 70,078 个 Compute Node，跨区数据边再减少 47,884 条。 [第 5 轮入口](../../ptmp/firrtl-ingest/F43/r06-control/logs/partition-counts.txt) · [第 5 轮分区统计](../../ptmp/firrtl-ingest/F43/r06-control/model/activation-stats.json) · [任务组计数](../../ptmp/firrtl-ingest/F43/r06-tasks/logs/partition-counts.txt) · [组合组计数](../../ptmp/firrtl-ingest/F43/r06-combined/logs/partition-counts.txt)

| 容量 15 构建 | GRH 入口 Compute Node | GRH Compute 超节点 | GRH 跨超节点数据边 |
| --- | ---: | ---: | ---: |
| F43 第 5 轮 | 2,618,778 | 102,768 | 827,398 |
| F43 第 6 轮，仅系统任务 | 2,610,945 | 97,309 | 826,742 |
| F43 第 6 轮，系统任务和写口 | 2,540,867 | 89,913 | 778,858 |

GSIM 同容量在初次分图后有 84,561 组，发射阶段有 84,411 组。GRH 的 89,913 个 Compute 超节点与 GSIM 的发射总数在数值上相差 5,502。要比较同一类超节点，还需从 GSIM 发射统计中过滤特殊组。 [GSIM 分图后统计](F39-compute-partition-alignment-plan.md#容量-15-的最终分图结构) · [GSIM 发射统计](../../ptmp/firrtl-ingest/F42/benchmark/gsim-matched/gsim-compile/model/SimTop_supernode_stats.json)

组合组在相同容量下较第 5 轮对照快 3.40%（32.550 秒对 33.695 秒）。另一批与 GSIM 直接配对，组合组用时 32.550 秒，GSIM 用时 20.715 秒。 [F43 第 6 轮测量](F43-single-clock-performance.md#容量-15-实测) · [GSIM 配对](../../ptmp/firrtl-ingest/F43/r06-combined-vs-gsim/summary.json)

### 4.2 成员划分

使用 F39 的交叉表指标。令 `M[g,w]` 为 GSIM 组 `g` 与 GRH 组 `w` 的公共已配对成员数。

- **GSIM 同组而 GRH 拆开** 的 Node 对数，以及 **GRH 同组而 GSIM 分开** 的 Node 对数，两项同时报告。
- 同容量配置下的两项数值反映划分算法和输入图的差异。跑分配置减去同容量配置的变化量反映容量的影响。
- 按对数排序列出前若干组，标出每组首次分歧的阶段。首次分歧在入口的，回到第 3 节的边集和度差异找原因。

### 4.3 分区形状

对两档 GRH 配置和 GSIM 分别统计，三列并排：

| 指标 | 说明 |
| --- | --- |
| 组大小分布 | 每组 Node 数的均值、P50、P90、P99 和最大值。另按第 3.2 节的内容规模加权，得到每组 op 数或 ENode 数的同样分布。 |
| 组间边 | 数据边、纯顺序边、总边，按有向组对去重。每组的入边和出边数分布。 |
| 状态相关 | 含写口的组数、每组写口数分布、纯写口组数、每个状态的读者组数分布。 |
| 活动源 | 每组中值变化后需要唤醒其他组的 Node 数，每个活动源唤醒的组数分布。 |
| 特殊组 | 每拍必执行的组及其成员数和内容规模，独占分区的任务组数。 |
| 拓扑位置 | 每组的拓扑层级，层级数和每层组数。 |

GRH 第 3 轮曾发现一个 `$fatal` 与 38,283 个 op 共处每拍必执行的分区。“每拍必执行的组及其内容规模”一项用于在全图范围找出同类结构。 [F43 第 3 轮](F43-single-clock-performance.md#第-3-轮--逐拍任务的分区)

### 4.4 发射前的改动

GSIM 侧记录 `replicationOpt` 复制的 Node 数、涉及的组数和复制后各组成员变化，以及分图后到发射的组数变化来源。GRH 侧核对发射器使用的分区、活动边与 P3 快照是否一致，不一致处逐项列出。

### 4.5 用每拍执行次数给差异排序

静态差异需要换算成每拍工作量才能排序。两端各采集一次按分区的执行次数，再投影到成员 Node：

```text
Node 的每拍执行次数 = 其所在分区的执行次数 / 步数
一端的每拍 Node 求值数 = Σ 全部 Node 的每拍执行次数
一端的每拍内容求值量 = Σ Node 的每拍执行次数 × Node 内容规模
```

GSIM 已有按组的执行次数。GRH 的计数构建只输出全局总数，需要增加按分区的计数输出。得到两端的每拍 Node 求值数后，把差值分配到四类：未配对 Node、已配对且两端执行次数相近的 Node 的内容规模差、已配对但 GRH 执行更频繁的 Node、已配对但 GSIM 执行更频繁的 Node。第三类再按所在 GRH 分区对应的差异来源细分，例如额外合并、容量、特殊组。这一步检验第 1 节的假设，并给出差异清单的排序依据。 [GSIM 按组执行次数](../../ptmp/firrtl-ingest/F41/r14/gsim-census/fires.tsv)

每拍执行次数只用于排序和估算规模。它不等同于主机周期，清单中的每一项在后续修复阶段仍以整机配对墙钟验证收益。

## 5. 采集和工具

构建、采集和对照全部通过 Makefile 目标执行，日志和产物放在 `ptmp/firrtl-ingest/F44/`。整机采集串行运行，沿用 `xs_firrtl_resource_capped` 的内存上限和压力守卫。

| 需求 | 现有设施 | F44 要补的部分 |
| --- | --- | --- |
| GSIM 分图 trace | `f38_trace_gsim`，停在 `DpProfileAfterInitPartition` | 使用跑分生成器参数；增加 Node 属性行（类型、位宽、形状、ENode 数）；记录 `Replication` 后的成员 |
| GRH 分图 trace | `reemit_grhsim` 的 `GRHSIM_REEMIT_MERGE_TRACE`，单时钟分图与通用分图共用 trace 代码 | 确认单时钟路径的 trace 完整可重放；增加 Node 属性行（类别、位宽、形状、成员 op 数） |
| 配对与逐阶段对照 | `compare_f38_partition_traces` | 核对其阶段排除规则在单时钟 trace 上的行为，原规则针对 Event、Commit 和 Output；支持 `__DOT__` 名字规范化 |
| 成员交叉表 | `f39_compute_membership` | 输出首次分歧阶段；支持三方并排 |
| P0 库存 | `f44_prepartition_nodes` 与 `capture_f44_prepartition_nodes.py` | 已完成当前单时钟 GRH 与 GSIM 库存采集和完整层级名称匹配，结果见第 3.1 节 |
| 状态和读写口 | F36 的采集和对照 | 在单时钟流程上复用 |
| 结构统计 | F39 容量 15 一节的统计脚本 | 整理为可复用的 `f44_*` 目标，增加第 4.3 节的各项分布 |
| 按分区执行次数 | GSIM 普查构建 | GRH 计数构建输出每个分区的执行次数 |

新增 trace 行要保持两端字段含义一致，并在对照脚本的测试中各加一个小图用例。属性行默认关闭，不影响正常生成的耗时和产物。 [GSIM trace](../../reference/gsim/src/partitionTrace.cpp#L50) · [GRH trace](../../wolvrix/lib/transform/grhsim/activity-partition.cpp#L712) · [F38 Make 入口](../../Makefile#L911) · [重发射入口](../../Makefile#L2735)

## 6. 步骤

| 步骤 | 内容 | 可观察结果 |
| --- | --- | --- |
| F44.1 工具准备 | 补齐第 5 节的 trace 属性行、名字规范化、单时钟 trace 支持和 `f44_*` 目标。用小 FIRRTL 用例在两端跑通采集和对照。 | 小图上两端 trace 可重放，对照脚本测试通过，属性行与手工核对一致。 |
| F44.2 整机采集 | 采集 GSIM 一次、GRH 两档容量各一次，包含 P0 库存、分图 trace 和 Node 属性。记录输入、二进制和参数指纹。容量 21 预实验作为运行性能参考，不作为两端 population 对齐的证据。 | 各端最终组数与对应跑分模型的发射统计一致或差异有记录。分别报告 GRH Compute owners 和 GSIM 各类 emitter 超节点，统一观察阶段和纳入范围。 |
| F44.3 分图前对照 | 完成第 3 节的库存、内容规模、边集和状态对照。 | 第 3.4 节的表格和样本。 |
| F44.4 分图后对照 | 完成第 4.1 到 4.4 节。 | 逐阶段表、交叉表、三列分区形状表、发射前改动记录。 |
| F44.5 加权和清单 | 采集 GRH 按分区执行次数，完成第 4.5 节，汇总差异清单。 | 两端每拍 Node 求值数和内容求值量、差值的四类分配、排序后的差异清单。 |

F44.3 和 F44.4 使用同一批采集产物，可以先后进行。P0 名称匹配率以本轮单时钟采集为准，后续配对和分图后统计继续使用同一批库存及匹配边界。

## 7. 差异清单的格式

清单是 F44 的最终交付，每项一行，按每拍内容求值量的估计差值降序排列。

| 字段 | 内容 |
| --- | --- |
| 类别 | 差异的结构描述，例如某类 GRH 独有 Node、某类独有边、某阶段的额外合并。 |
| 首次出现 | P0 到 P4 中最早可见的观察点，以及产生它的 ingest 步骤或 pass。 |
| 静态规模 | 涉及的 Node 数、边数、组数。 |
| 每拍规模 | 第 4.5 节估算的每拍 Node 求值数和内容求值量差值。 |
| 样本 | 至少三个层级全名及两端 ID。 |
| 性质 | 必要差异并写明理由，或优化缺口，或待查。 |
| 证据 | 报告和 trace 位置。 |

清单末尾列出未能归类的剩余量。必要差异的理由须说明 GSIM 在同样语义要求下为何不需要该结构。

## 8. 实施记录

- 2026-11-30。建立 F44 计划，并完成容量 15/18/20/21 的 GRH 重分图计数及容量 21 CoreMark 50k 预实验。计数审计确认起始表的两端总分区数 population 不一致；容量 21 运行均值为 32.965 秒，GSIM 为 20.885 秒。详见第 1 节。
- 2026-11-30。完成当前单时钟版本的 P0 Node 库存采集。GRH 全路径同名命中 2,543,818 / 2,559,438，命中率 99.3897%。FIRRTL 指纹及明细见第 3.1 节。
- 2026-11-30。完成 GRH 容量 21 的分区入口计数与 SemanticID 对账。状态写节点是 P0 到 P1 的最大增量来源。双端 P1 配对待完成。
- 2026-11-30。补录 F43 第 6 轮容量 15 的入口和分区计数。组合组为 89,913 个 Compute 超节点，较同容量第 5 轮减少 12,855 个。详见第 4.1 节。
