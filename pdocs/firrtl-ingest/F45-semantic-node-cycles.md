# F45 · 从 ingest 开始对齐 SemanticNode 依赖

F45 从香山单周期模型的 ingest 后快照开始，先对齐 GRH 与 GSIM 最初的 SemanticNode 有向依赖，再按流水线顺序核对各 pass 新引入的差异。末次 DCE 的整机快照用于最终验收。F44 发现的依赖环和分区入口的 `cyclic-owner` 片段可用于验证上游修复的影响。 [F44 分区入口对账](F44-single-clock-graph-structure-plan.md#grh-从-semanticnode-到分区入口的计数)

## 1. 有向边导出与比较口径

每个观察点导出 `nodes.tsv` 和 `edges.tsv`。点表记录快照内 ID、路径组件和原生名称。边表的两列是 `src_id` 和 `dst_id`，方向从提供值的 Node 指向使用值的 Node。同一有向点对只写一次，按两个 ID 的数值依次排序。端点必须在同一份点表中，快照中已解析的自边照常导出。比如从 ID 17 的 `input` 流向 ID 42 的 `result`，边表记一行 `17<TAB>42`。两表记录相同的快照身份，末行记录导出状态和行数。

本轮主表使用两端公共连接快照中可解析的 `dependency` 点对。GRH 按锚点、实际 op 依赖和记录的语义边界解析；GSIM 从表达式树、动态左值下标和时钟引用采集。状态更新、存储读写和外部绑定继续记录在 `connections.tsv` 中。源端无法解析的依赖也留在原表中，供核对主表覆盖范围。GSIM 另存原生 `Node::next` 邻接，以便在定位环时核对原生调度图。

| 观察点 | GRH | GSIM |
| --- | --- | --- |
| Ingest 后 | 对刚 ingest 的层级图执行 `xmr-resolve` 和 `hier-flatten`，把同一模块的各个实例投影到顶层路径 | `AST2Graph` 返回后的 `Init` |
| 末次 DCE 后 | 单时钟流水线第四次 `dead-code-elim` 后、`grh-to-grhsim` 前。初始基线取自 F42 检查点 | `RemoveDeadNodes3` 后、`graphPartition` 前 |

两端使用同一份香山 `SimTop.fir`。GRH 沿用单时钟构建的外部模块源清单。GRH 的 ingest 对比快照包含 `xmr-resolve` 和 `hier-flatten`，GSIM 的 `Init` 包含 `AST2Graph` 内部执行的 `clockOptimize`。归因时在相关步骤前后检查原生操作或表达式，以定位边最早在哪一步分歧。 [GSIM 建图](../../reference/gsim/src/AST2Graph.cpp#L1777)

跨端比较用完整层级路径配对，路径组件按 `.` 连接，同一路径必须在两端分别只出现一次。再比较有序点对，分别统计共同边、两个端点均匹配时的单侧边、以及至少一个端点未匹配的边。“方向相反”要求同一对端点在双方各只有一个方向。每个引擎也按同样规则从 ingest 对到末次 DCE，便于区分由 Node 库存变化和由边变化带来的差异。

## 2. 有向边对照结果

基线的四份快照均通过端点、行数和输入身份校验，路径均无空名或规范化后重名。输入 `SimTop.fir` 的 SHA-256 为 `b313a3ecd154cbd9279b14403709806b95fb136cf44b475e9def46a926ecb26b`。 [对照汇总及样本](../../ptmp/firrtl-ingest/F45/comparison/summary.json) · [GRH ingest 采集身份](../../ptmp/firrtl-ingest/F45/grh/ingest/capture.json) · [GRH 末次 DCE 采集身份](../../ptmp/firrtl-ingest/F45/grh/final-dce/capture.json)

| 观察点 | 指标 | GRH | GSIM |
| --- | --- | ---: | ---: |
| Ingest 后 | Node 总数 | 7,671,189 | 7,829,556 |
| | 按同名路径匹配的 Node | 7,671,181（99.9999%） | 7,671,181（97.98%） |
| | 已解析有向边 | 12,758,877 | 13,165,192 |
| | 两端共有的有向边 | 12,287,459 | 12,287,459 |
| | 两个端点均匹配的单侧边 | 471,418 | 340,294 |
| | 至少一个端点未匹配的边 | 0 | 537,439 |
| | 自边／未解析依赖 | 35／0 | 35／0 |
| 末次 DCE 后 | Node 总数 | 2,559,438 | 3,612,639 |
| | 按同名路径匹配的 Node | 2,543,818（99.39%） | 2,543,818（70.41%） |
| | 已解析有向边 | 4,701,877 | 4,964,246 |
| | 两端共有的有向边 | 4,322,410 | 4,322,410 |
| | 两个端点均匹配的单侧边 | 287,728 | 119,498 |
| | 至少一个端点未匹配的边 | 91,739 | 522,338 |
| | 自边／未解析依赖 | 0／7,356 | 0／315,397 |

**GRH 有向边对齐率** = GRH 中能在 GSIM 找到对应同向边的数量 ÷ GRH 在该观察点保留的全部有向依赖边数量。分母取 GRH 的 `edges.tsv` 全部边记录，包含端点未配对的边。未解析依赖另记于 `connections.tsv`。

| 观察点 | GSIM 中有对应的 GRH 边 | GRH 保留的全部边 | GRH 有向边对齐率 |
| --- | ---: | ---: | ---: |
| Ingest 后（基线） | 12,287,459 | 12,758,877 | **96.30518%** |
| 末次 DCE 后（基线） | 4,322,410 | 4,701,877 | **91.92946%** |
| 末次 DCE 后（第 1 轮复测） | 4,322,410 | 4,697,097 | **92.02301%** |
| 末次 DCE 后（第 2 轮复测） | 4,324,480 | 4,699,457 | **92.02084%** |
| 末次 DCE 后（第 3 轮复测） | 4,331,876 | 4,699,057 | **92.18607%** |
| 末次 DCE 后（第 4 轮同步复位实验） | 4,331,876 | 4,699,057 | **92.18607%** |
| Ingest 后（第 5 轮复测） | 12,473,413 | 12,840,002 | **97.14495%** |
| 末次 DCE 后（第 5 轮复测） | 4,413,332 | 4,699,065 | **93.91936%** |

第 1 轮复测的末次 DCE 对齐率提高 **0.09355 个百分点**。复测沿用原始 ingest 快照和 GSIM 快照。 [整机复测汇总](../../ptmp/firrtl-ingest/F45/r01/replay/comparison/summary.json)

两处横向对照均有 0 对双方各自仅有反向边。Ingest 后的 35 条自边在两端都出现，例如 Dispatch 的 `allowDispatch`。 [Ingest GRH 单侧边](../../ptmp/firrtl-ingest/F45/comparison/ingest/left-only-edges.tsv) · [Ingest GSIM 单侧边](../../ptmp/firrtl-ingest/F45/comparison/ingest/right-only-edges.tsv) · [GRH 自边端点](../../ptmp/firrtl-ingest/F45/grh/ingest/self-edges.tsv) · [末次 DCE GRH 单侧边](../../ptmp/firrtl-ingest/F45/comparison/dce/left-only-edges.tsv) · [末次 DCE GSIM 单侧边](../../ptmp/firrtl-ingest/F45/comparison/dce/right-only-edges.tsv)

Ingest 的代表边是顶层 `reset → timer$NEXT`。FIRRTL 声明 `timer` 使用 `UInt<1>` 同步复位，复位时写 0，正常写入来自 `_timer_c_T_1`。GRH 将复位清零和正常写入都降为 `timer$NEXT` 的写口，复位信号分别参与两个写口的使能。GSIM 将正常赋值树放在 `timer$NEXT`，将同步复位树挂在当前状态节点 `timer`。导出器以复位树的所有者作为目标，因此 GSIM 导出 `reset → timer`，两边共有 `_timer_c_T_1 → timer$NEXT` 和 `timer$NEXT → timer`（`state_update`）。该单侧边来自建图时对同步复位的不同归属。 [FIRRTL 声明](../../build/xs/rtl/rtl/SimTop.fir#L9375097) · [GRH 写口](../../wolvrix/lib/ingest/firrtl/lower.cpp#L1695) · [GSIM 复位树](../../reference/gsim/src/Node.cpp#L208) · [GRH 复位边](../../ptmp/firrtl-ingest/F45/grh/ingest/edges.tsv#L12) · [GSIM 复位边](../../ptmp/firrtl-ingest/F45/gsim/ingest/edges.tsv#L3871)

Ingest 整机对账找到 **104,941** 对同源复位边，其中 GRH 的目标是 `$NEXT`，GSIM 的目标是同一寄存器的当前状态。它们占 **471,418** 条 GRH 单侧边的 **22.26%**，两端的 `state_update` 记录验证了涉及的 **81,054** 对寄存器节点。按 GSIM 的复位类型，**37,559** 对由原生同步复位树导出确认，另 **67,382** 对由 `Init` 的建图规则判为异步复位。`Init` 中当前状态的赋值树只读取其配对的 `$NEXT`，或在时钟优化后读取常量。排除时钟和状态更新后，当前状态的入边来自复位树，而该树只为同步和异步复位创建。 [逐边明细](../../ptmp/firrtl-ingest/F45/ingest-reset-audit/reset-pairs.tsv) · [统计汇总](../../ptmp/firrtl-ingest/F45/ingest-reset-audit/reset-pairs.json) · [状态配对核验](../../ptmp/firrtl-ingest/F45/ingest-reset-audit/state-pair-verification.json) · [GSIM 同步复位树导出](../../reference/gsim/src/SemanticNodeExchange.cpp#L918)

**基线的复位归属差异保留到分图入口。** 对仍保留复位树的寄存器，GSIM 在分图前把 `resetTree` 保留在当前状态节点 `NODE_REG_SRC` 上，正常赋值留在 `NODE_REG_DST`（`$NEXT`）。`RemoveDeadNodes3` 后、`graphPartition()` 前的基线快照中，GRH 仍导出 `reset → timer$NEXT`，GSIM 仍导出 `reset → timer`。第 5 轮复测记录了调整后的归属。 [GSIM 流水线顺序](../../reference/gsim/src/main.cpp#L1015) · [GRH 末次 DCE 复位边](../../ptmp/firrtl-ingest/F45/grh/final-dce/edges.tsv#L3) · [GSIM 末次 DCE 复位边](../../ptmp/firrtl-ingest/F45/gsim/final-dce/edges.tsv#L3032)

**GSIM 在分图开始时构造专用复位组。** `graphCoarsen()` 先调用 `mergeResetAll()`，从 `NODE_REG_SRC` 读取原有复位树。它为当前状态新建 `NODE_REG_RESET` 节点。如果配对的 `$NEXT` 仍是 `VALID_NODE`，也为它新建一个复位节点。两个专用节点都引用原复位表达式。GSIM 按复位信号和同步、异步类型归组，将复位组放入 `allReset` 供代码生成。原 `resetTree` 仍归 `NODE_REG_SRC`，普通 `$NEXT` 的 `assignTree` 继续承载正常更新。 [分图调用顺序](../../reference/gsim/src/graphPartition.cpp#L53) · [复位组构造](../../reference/gsim/src/mergeNodes.cpp#L220) · [复位代码生成](../../reference/gsim/src/cppEmitter.cpp#L1088)

末次 DCE 后，`clock → timer$NEXT` 只出现在 GSIM 的已解析边中。GRH 的 7,356 条未解析依赖有多个候选语义边界。GSIM 的 315,397 条未解析依赖均指向带时钟引用的目标，这些时钟引用涉及点表之外的 4,308 个 ID。两侧的未解析行保留在各自的连接表中。 [差异样本](../../ptmp/firrtl-ingest/F45/comparison/summary.json) · [GRH 未解析原因](../../ptmp/firrtl-ingest/F45/grh/final-dce/capture.json) · [GSIM 时钟引用核查](../../ptmp/firrtl-ingest/F45/gsim/final-dce/unresolved-clock-targets.txt)

| 同引擎从 ingest 到末次 DCE | GRH | GSIM |
| --- | ---: | ---: |
| 两处均存在且唯一的同名 Node | 2,402,420 | 3,176,412 |
| 两处共有的有向边 | 2,348,699 | 2,440,426 |
| 端点均延续，仅早期快照有的边 | 19,550 | 560,834 |
| 端点均延续，仅末次 DCE 快照有的边 | 1,713,093 | 1,839,943 |
| 早期快照中至少一个端点未延续的边 | 10,390,628 | 10,163,932 |
| 末次 DCE 快照中至少一个端点无法回配的边 | 640,085 | 683,877 |

两处观察点之间包含各自的数组拆分、表达式优化、别名消除等 pass。上表描述这段流水线前后的净变化。对齐后的 ingest 快照将作为逐 pass 对照的起点。 [GRH 早期单侧边](../../ptmp/firrtl-ingest/F45/comparison/grh_ingest_to_dce/left-only-edges.tsv) · [GRH 末次 DCE 单侧边](../../ptmp/firrtl-ingest/F45/comparison/grh_ingest_to_dce/right-only-edges.tsv) · [GSIM 早期单侧边](../../ptmp/firrtl-ingest/F45/comparison/gsim_ingest_to_dce/left-only-edges.tsv) · [GSIM 末次 DCE 单侧边](../../ptmp/firrtl-ingest/F45/comparison/gsim_ingest_to_dce/right-only-edges.tsv)

复验使用 `make f45_capture_grh`、`make -j10 f45_capture_gsim` 和 `make f45_compare_node_edges`。环境沿用仓库的 `env.sh` 和已安装的 Wolvrix Python 包，重采时可用 `F45_WORK` 指定 `ptmp/` 下的新目录。 [Makefile 入口](../../Makefile#L995) · [对照测试](../../ptmp/firrtl-ingest/F45/tests/run.log) · [GSIM 导出回归](../../ptmp/firrtl-ingest/F45/gsim/test-final.log)

## 3. 差异修复迭代

最终验收为香山单周期整机末次 DCE 后的 GRH 有向边对齐率 **≥ 99%**。首批迭代处理 ingest 差异。现有 ingest 基线的 **471,418** 条 GRH 单侧边两端都已有同名 Node，适合从相同的源和目标回查 FIRRTL 原文与两端建图行为。先修复本阶段可确认的差异并复测，再以已验证的上游结果逐个检查后续 pass。 [Ingest 基线和代表边](../../ptmp/firrtl-ingest/F45/comparison/summary.json) · [GRH ingest 单侧边](../../ptmp/firrtl-ingest/F45/comparison/ingest/left-only-edges.tsv)

1. **选代表边。** 从当前最早出现差异的观察点选样。写下两端点的完整层级路径、方向、快照和替代路径。优先选择影响范围较大且能用原生操作或表达式验证的差异。
2. **追到根因。** 从同一条 FIRRTL 声明、赋值或引用出发，核对 GRH 的值和边界以及 GSIM 的表达式和引用。Ingest 有差异时，补采有关建图步骤前后。进入后续 pass 时，先验证代表边在两端输入快照的状态，再定位首次产生、删除或重接该边的改写。配对或导出差异也需用两端原生证据确认。
3. **修复并复测。** 在首次产生差异的步骤修复，使用同一份 FIRRTL、配置和匹配规则。先定向验证代表边，再整机重采首次分歧所在的观察点，核对同因差异和新增差异。前序快照核验通过后，再沿流水线检查修改对后续阶段的影响。涉及执行语义的改动运行相关回归。
4. **确认消除。** 用当前观察点的整机复测确认所选边出现了预期对应，或两端均正确消除了依赖。核查替代路径、端点和未解析记录，记录共有边数、全部 GRH 保留边数、对齐率和逐边差异。末次 DCE 结果用于验证上游修复的传递效果和最终目标。

每轮从选样开始计时，预算 **90 分钟**，包含追因、修复、复测和记录。到 **60 分钟**仍未完成时，立即更新进展并加快收敛，将本轮集中到代表边、最小可验证的修复和必要复测。到 **90 分钟**仍未完成时，记录已有证据、当前阻塞和下一步，标为待续并留到后续轮次验证。

每轮在本节下面追加一条记录。从选样起持续更新，写明轮次和耗时、观察点、代表边与选样依据、首次分歧的步骤和证据、改动、复测命令与产物、修复前后的统计，以及最终状态。产物放在 `ptmp/firrtl-ingest/F45/` 下的对应轮次目录。

### 第 1 轮 · 共享字面量的具名依赖

2026-12-01 约 00:01 开始，整机对照于 00:44 完成，pass 前后补采于 01:14 完成。代表边从 `cpu.l_soc.socMisc.axi4frag.aw_last` 指向 `cpu.l_soc.core_with_l2.core.backend.inner.intRegion.intExuBlock.exuALU0_AluCsrFence.csr.csrMod.commidIdMod.printCommitIDMod.dirty`。两端 ingest 快照均无此边，末次 DCE 后只出现在 GRH。选样时从两组共享赋值中找到 4,345 条待复核的 GRH 单侧边。 [选样统计](../../ptmp/firrtl-ingest/F45/r01/census.md)

末次 DCE 的 GRH 快照中，`dirty` 锚定共享的常量赋值，赋值使用的字面量还归于 `aw_last`。对 `dirty` 缺少该具名引用的边界记录时，依赖回溯用了字面量的所有者。修复在解析已有边界之后，阻止带常量赋值标记的 op 对字面量做所有者回退。定向回归检查了额外边和显式具名引用，原生测试 3/3 通过。 [依赖解析](../../wolvrix/lib/transform/semantic_exchange.cpp) · [定向回归](../../ptmp/firrtl-ingest/F45/r01/native/tests/test.log)

首次使这两条误边成立的改写在 `common-expr`。补采重放中，`pattern-detect` 后，`dirty` 和 `logEndpoint.data_0_10275` 分别使用各自的赋值锚点 18399362 和 32146168。`common-expr` 为它们分别加入共享锚点 622746 和 28499213。这两个锚点由带 `firrtl.constantAssignment` 标记的 `grh.assign` 定义，其字面量的唯一所有者分别是 199575 和 6415644。两个目标对共享赋值均没有指向这些所有者的显式边界，按旧回退规则会得到两条误边。末次 DCE 移除原来的两个锚点，保留共享锚点。阶段结论来自修复版本重放的原生锚点、操作和边界，按旧规则回推。修复前的边由原始末次 DCE 快照直接确认。 [共享前](../../ptmp/firrtl-ingest/F45/r01/literal-stage-check/pattern-detect-1/node-details.jsonl) · [共享后](../../ptmp/firrtl-ingest/F45/r01/literal-stage-check/common-expr-1/node-details.jsonl) · [末次 DCE](../../ptmp/firrtl-ingest/F45/r01/literal-stage-check/dead-code-elim-4/node-details.jsonl) · [补采命令](../../ptmp/firrtl-ingest/F45/r01/literal-stage-check/Makefile)

从同一份 FIRRTL 重跑单时钟流水线至末次 DCE，ingest 和层级展开各用 10 线程。重跑导出的 Node、依赖边和连接表的数据行与修复后的 F42 检查点重导出逐字节一致。两条代表性误边 `199575 → 3944175` 和 `6415644 → 7348310` 消失，使用显式边界的真边 `199575 → 199290` 和 `6415644 → 6419909` 仍在，未解析依赖记录逐条一致。逐边比较共移除 4,780 条，新增 0 条，其中两组样本的 4,345 条双端点已配对误边均已移除。对照工具的 2 项测试通过。 [整机重跑日志](../../ptmp/firrtl-ingest/F45/r01/replay/grh/final-dce.log) · [逐边差集](../../ptmp/firrtl-ingest/F45/r01/checkpoint/edge-delta.tsv) · [对照工具测试](../../ptmp/firrtl-ingest/F45/r01/replay/tests/run.log)

| 末次 DCE 指标 | 修复前 | 第 1 轮复测 |
| --- | ---: | ---: |
| 两端共有有向边 | 4,322,410 | 4,322,410 |
| GRH 保留的全部有向边 | 4,701,877 | 4,697,097 |
| GRH 有向边对齐率 | 91.92946% | **92.02301%** |
| 两个端点均匹配的 GRH 单侧边 | 287,728 | 283,240 |
| 至少一个端点未匹配的 GRH 边 | 91,739 | 91,447 |
| 两个端点均匹配的 GSIM 单侧边 | 119,498 | 119,498 |
| GRH 未解析依赖 | 7,356 | 7,356 |

本轮已验证，耗时约 74 分钟。

在仓库根目录加载 `env.sh`，使用安装了修复版本 Wolvrix Python 包的环境重放。`F45_COMPARE_GRH_DCE` 默认读取本轮的 GRH 输出，复验输出写入新目录。

```sh
f45_base="$PWD/ptmp/firrtl-ingest/F45"
f45_round="$(mktemp -d "$f45_base/r01/replay.XXXXXX")"
make f45_capture_grh PYTHON="$PWD/.venv/bin/python" F45_WORK="$f45_round" \
    F45_GRH_STAGES=final-dce F45_GRH_REPLAY_FINAL_DCE=1 F45_GRH_THREADS=10
make f45_compare_node_edges PYTHON="$PWD/.venv/bin/python" F45_WORK="$f45_round" \
    F45_COMPARE_GRH_INGEST="$f45_base/grh/ingest" \
    F45_COMPARE_GSIM_INGEST="$f45_base/gsim/ingest" \
    F45_COMPARE_GSIM_DCE="$f45_base/gsim/final-dce"
```

### 第 2 轮 · 拆分寄存器数组时的写数据锚点

2026-12-01 约 01:38 开始。选择 ROB 的 `deqPtrVec.flag$NEXT_0 → _deqPtrVecNext_0_new_ptr_flag_T_1`，两端点均位于 `cpu.l_soc.core_with_l2.core.backend.inner.ctrlBlock.rob.rab`。第 1 轮整机复测仍保留该差异和同源的 `deqPtrVec.flag$NEXT_0 → _deqPtrVecNext_0_new_ptr_flag_T`。GRH 在 `split-static-array` 中让写节点锚定共享 RHS，随后 `alias-analysis` 消除计算值原有的别名节点，解析器于是将两条消费边归给写节点。 [逐 pass 证据与小用例](../../ptmp/firrtl-ingest/F45/r01/rob-analysis.md)

单周期数组拆分把标量写口及其输入依赖迁移到对应写节点，保留 `RegisterNext` 绑定，并让共享 RHS 保持计算侧归属。小用例和整机末次 DCE 均验证两条误边消失、两条正确组合依赖与 GSIM 对齐、原有写入依赖保留。第 1 轮发现的 2,145 条带下标 `$NEXT` 单侧出边均消失，其中 2,104 条的两端仍在，另 41 条的目标退出末次 DCE。GRH 多节点强连通分量从 173 个降到 1 个，涉及节点从 1,257 个降到 33 个。原生测试 3/3 通过。 [复现实验](../../ptmp/firrtl-ingest/F45/r02/rob-edge-check/directed-replay.md) · [整机五条边](../../ptmp/firrtl-ingest/F45/r02/rob-edge-check/report.tsv) · [逐边检查](../../ptmp/firrtl-ingest/F45/r02/rob-edge-check/indexed-next-delta.tsv) · [检环结果](../../ptmp/firrtl-ingest/F45/r02/rob-edge-check/r02-cycles.json)

| 末次 DCE 指标 | 第 1 轮 | 第 2 轮 |
| --- | ---: | ---: |
| 两端共有有向边 | 4,322,410 | 4,324,480 |
| GRH 保留的全部有向边 | 4,697,097 | 4,699,457 |
| GRH 有向边对齐率 | 92.02301% | 92.02084% |
| 两个端点均匹配的 GRH 单侧边 | 283,240 | 280,811 |
| 至少一个端点未匹配的 GRH 边 | 91,447 | 94,166 |
| 两个端点均匹配的 GSIM 单侧边 | 119,498 | 116,391 |
| GRH 未解析依赖 | 7,356 | 2,375 |

逐边差集有 4,151 条 GRH 单侧边和 2,017 条共有边移除，新增 4,441 条 GRH 单侧边和 4,087 条共有边。对齐率下降了约 0.00216 个百分点。整机复测约耗时 39 分钟，已验证代表边修复。整机复验使用第 1 轮相同的采集和对照命令，将输出目录设在 `r02/` 下，另运行 `make -f ptmp/firrtl-ingest/F45/r02/rob-edge-check/Makefile rob-edge-check rob-cycle-check`。 [整机复测](../../ptmp/firrtl-ingest/F45/r02/replay/comparison/summary.json) · [逐边差集](../../ptmp/firrtl-ingest/F45/r02/edge-audit/changed-edges.tsv)

### 第 3 轮 · 门控使能的外部端口转发

2026-12-01 约 02:34 开始，整机对照于 02:59 完成。本轮沿用此前从末次 DCE 选样的流程。代表边为 `ClockGate_4.E → Vidiv.io_out_bits_ctrl_pdest_r$NEXT`，两端位于 `cpu.l_soc.core_with_l2.core.backend.inner.vecRegion.vecExuBlock.exuVFEX1_VialuFixVfaluVfmaVfdivVidiv`。小用例中，GRH 的 `event-exemption` 把门控使能接入写口，使用展平后的外部输入端口值。GSIM 在 `Init` 中把门控表达式复制到写树，随后通过 `AliasAnalysis` 转发端口别名。GRH 修复后，写口从同类型的外部端口赋值取父层源，代表边经 `_T_59` 直接接到同一写节点。小用例核对了 16 组输入的写使能，原生测试 3/3 通过。 [根因、命令和定向复测](../../ptmp/firrtl-ingest/F45/r03/gate/analysis.md)

末次 DCE 的整机复测确认 7,002 条候选旧边消失，对应新边均与 GSIM 对齐。整图移除 7,894 条 GRH 单侧边，新增 7,396 条共有边和 98 条 GRH 单侧边。未解析依赖为 2,375 条。对齐率由 92.02084% 升至 **92.18607%**，对应 4,331,876 / 4,699,057 条边。该轮复用了 ingest 基线。 [整机对照](../../ptmp/firrtl-ingest/F45/r03/replay/comparison/summary.json) · [逐边差集](../../ptmp/firrtl-ingest/F45/r03/edge-audit/changed-edges.tsv) · [候选边核查](../../ptmp/firrtl-ingest/F45/r03/gate/cohort.json)

### 第 4 轮 · BloomFilter 寄存器切分的同步复位实验

代表边在 `cpu.l_soc.core_with_l2.core.memBlock.inner.dcache.dcache.bloomFilter`，指向 `_data_next_0_T`。GRH 从 `data$127_0` 读取第 0 位，GSIM 从 `data$63_0` 读取。同步复位小样在 `split-nodes` 首次出现切分差异。GRH 将正常更新和复位各建一个写口，旧逻辑看到两个写口后使用全宽分量计算切分代价。候选让唯一的普通全宽写口提供更新分量，随后按相同范围投影两个写口。原生回归 3/3 通过。抽取的 4,096 位模块将顶层复位具体化为 `UInt<1>`，并将探针改成普通输出。两侧末次 DCE 均保留 64 个 64 位成员，所选 8,192 条依赖全部同向对齐。 [根因、小样与复验命令](../../ptmp/firrtl-ingest/F45/r04/bloom/analysis.md) · [原生测试](../../ptmp/firrtl-ingest/F45/r04/bloom/native/tests/test.log)

整机从 ingest 重跑至末次 DCE，沿用原有 ingest 和 GSIM 对照快照。逐边对账显示新增和删除均为 0，GRH 有向边对齐率为 **92.18607%（4,331,876 / 4,699,057）**，未解析依赖为 2,375 条。整机 `data$NEXT$127_0` 的写口 8135655 带 `firrtl.resetWriter=async`，BloomFilter 仍保留 32 个 128 位成员，8,192 条代表边待修复。整机回放和对照于 03:32 完成，本轮保留同步复位场景的验证结果。 [异步复位写口](../../ptmp/firrtl-ingest/F42/xiangshan-step-checkpoint/xiangshan_flat_grh.json#L23193854) · [整机对照](../../ptmp/firrtl-ingest/F45/r04/bloom/replay/comparison/summary.json) · [逐边对账](../../ptmp/firrtl-ingest/F45/r04/bloom/replay/edge-audit/summary.json) · [代表边核查](../../ptmp/firrtl-ingest/F45/r04/bloom/replay/bloom-cohort.json)

### 第 5 轮 · 当前状态的复位归属与单时钟复位组

2026-12-01 约 08:45 开始。FIRRTL ingest 将复位写口及其条件和值归到当前状态的 SemanticNode，正常写口继续归 `$NEXT`。语义边导出将降级生成的复位屏蔽及异步事件操作数归入复位写口的依赖，FIRRTL 在普通写入中显式引用的复位信号仍作为 `$NEXT` 的依赖。执行时保留写口的使能、事件和优先级。 [Ingest 写口归属](../../wolvrix/lib/ingest/firrtl/lower.cpp#L620) · [语义边提取](../../wolvrix/lib/transform/semantic_exchange.cpp#L642)

单时钟分图在建立 Compute Node 时，按实际使能值和同步、异步类型提取最高优先级的复位写口。复位组按依赖排在同一状态的普通写入之后，执行时共用暂存的 NEXT，提交最终值并激活读取者。门控时钟参与同步复位写口的使能。 [复位组构造](../../wolvrix/lib/transform/grhsim/activity-partition.cpp#L360) · [NEXT 提交](../../wolvrix/lib/emit/grhsim/cpu-st-cpp.cpp#L3240)

整机 ingest 对齐率由 **96.30518%** 提高到 **97.14495%（12,473,413 / 12,840,002）**。复测使用相同的 GSIM `Init` 快照。原有 **104,941** 条指向 `$NEXT` 的复位单侧边全部消失，新的当前状态入边逐条与 GSIM 匹配，覆盖 **37,559** 条同步复位和 **67,382** 条异步复位。 [整机 ingest 对照](../../ptmp/firrtl-ingest/F45/r05-reset/ingest-comparison/summary.json) · [复位边逐条复核](../../ptmp/firrtl-ingest/F45/r05-reset/ingest-reset-cohort.tsv)

整机末次 DCE 后，`reset → timer` 仍与 GSIM 对齐。GRH 边对齐率从第 4 轮的 **92.18607%** 升至 **93.91936%（4,413,332 / 4,699,065）**，仍有 **285,733** 条 GRH 单侧边，其中 **76,738** 条至少有一个端点未配对。未解析依赖共 **2,389** 条。 [整机末次 DCE 对照](../../ptmp/firrtl-ingest/F45/r05-reset/dce-comparison/summary.json) · [GRH 末次 DCE 复位边](../../ptmp/firrtl-ingest/F45/r05-reset/grh/final-dce/edges.tsv#L3)

12 项原生回归和 5 个生成模型用例通过，覆盖门控时钟下的同步和异步复位、复位持续置位时的写入竞争，以及 DPI 异常后的提交恢复。 [原生回归](../../ptmp/firrtl-ingest/F45/r05-reset/native/test.log) · [生成模型运行](../../ptmp/firrtl-ingest/F45/r05-reset/native/generated-latest.log)

香山单时钟整机于 09:25 完成分图验证。沿用 F42 检查点的分图容量 64 和 `mergeWhenSize=5`，生成 **32,285** 个超节点，其中 **5** 个是专用复位组，分图记录中有 1 个同步组和 4 个异步组。 [分图汇总](../../ptmp/firrtl-ingest/F45/r05-reset/partition/summary.json) · [分图记录](../../ptmp/firrtl-ingest/F45/r05-reset/partition/trace.tsv)

### 第 6 轮 · 拆分带动态读取的 IFU `boundary`

按 `boundary[15]` 到 `boundary[16]` 的路径选样。`comb-loop-elim` 已将静态读改接到元素的生产值。`boundary[io.req.firstFetchBlockEndPos]` 仍读取整条数组，抽取模块的 `split-static-array` 决策记录显示它因此被保留为 `dynamic_consumer_index`，16 个三节点环的公共数组节点一直留到整机第四次 DCE。 [动态读取](../../build/xs/rtl/rtl/SimTop.fir#L1541219) · [原生保留决策](../../ptmp/firrtl-ingest/F45/r06-cycles/repro/baseline/split-exchange/evolution.tsv#L9)

`split-static-array` 现在允许已完成静态读改接、由独立标量组装的单轴一位元素内部数组拆成成员。静态读取连到各自的成员，动态读取从成员重组的数组取值，索引和越界检查沿用原逻辑。抽取模块从 `split-static-array` 后到第四次 DCE 的 Node SCC 均为 0。新增回归检查第四次 DCE 后的 Value 和 SemanticNode 依赖，并用 32 组输入覆盖静态读、动态读和越界下标。相关原生回归通过 12 项。 [拆分实现](../../wolvrix/lib/transform/split_static_array.cpp#L2018) · [逐 pass 结果](../../ptmp/firrtl-ingest/F45/r06-cycles/repro/candidate/cycle-audit.jsonl) · [原生回归](../../ptmp/firrtl-ingest/F45/r06-cycles/repro/native-candidate/native/test.log)

整机复验使用 `make -j24 f45_capture_grh F45_GRH_STAGES=final-dce F45_GRH_REPLAY_FINAL_DCE=1 F45_GRH_AUDIT_VALUE_CYCLES=1 F45_GRH_THREADS=24`，通过 `F45_WORK` 指定新的输出目录。第四次 DCE 后运行关闭修复的 `comb-loop-elim` 检查 Value 图，再使用同一快照的 SemanticNode 依赖检查自环及强连通分量。 [整机运行日志](../../ptmp/firrtl-ingest/F45/r06-cycles/grh/final-dce.log)

香山整机第四次 DCE 后，Value 层检出 **0 个环**。**4,698,920** 条已解析的 SemanticNode 依赖中，自环和含环强连通分量均为 **0**，第 5 轮的 `instrBoundary.boundary` 含环分量消失。另有 **2,487** 条来源不唯一的依赖。将其 **17,984** 条候选边同时加入会得到 **23** 个含环分量，仍需核对这些分量中的候选来源。 [同一快照的 Value 结果](../../ptmp/firrtl-ingest/F45/r06-cycles/grh/final-dce/capture.json) · [已解析 Node 依赖检环](../../ptmp/firrtl-ingest/F45/r06-cycles/resolved-node-audit/scc.json) · [候选边检环](../../ptmp/firrtl-ingest/F45/r06-cycles/candidate-node-audit/scc.json)

### 第 7 轮 · 共享锚点与位段写入的依赖来源

第 6 轮候选环内有 4,716 条边的源和目标共享同一个 Value 锚点。另有六条候选边把 `$NEXT` 写节点当作 DTLB 组合计算的来源，例如 `ptw_resp_next.data.s1.entry.tag$NEXT$23_6 → dtlbRepeater.store_filter_store_entry._ptwResp_ReqMatchVec_noS2_hit_tag_match_1_T_3`。对应数据由组合逻辑产生，位段写节点和组合节点共享写入数据。 [候选边核查](../../ptmp/firrtl-ingest/F45/r06-cycles/r06-node-candidate-anchors.json)

语义依赖遍历优先使用原生边界。缺少边界且访问目标自身的锚点时，沿该值的定义追溯输入，避免从共享锚点推断其他所有者与目标之间的依赖。单时钟 `split-nodes` 将投影写口和实际来源保留在 `$NEXT` 成员，写入数据继续由原有组合节点提供。定向回归核对了共享锚点、显式自边，以及 `$NEXT` 拆分后的生产节点归属和 128 组行为样本。 [共享锚点回归](../../ptmp/firrtl-ingest/F45/r07-dependency-sources/native/tests/test.log) · [显式自边回归](../../ptmp/firrtl-ingest/F45/r07-dependency-sources/semantic-tree-test/test.log) · [位段写入回归](../../ptmp/firrtl-ingest/F45/r07-dependency-sources/writer-test/split-nodes/tests/test.log)

香山整机从 ingest 复跑至第四次 DCE。关闭修复后的 Value 检查报告 **0 个真实环、0 个假环**。SemanticNode 共有 **2,559,277** 个节点和 **4,698,896** 条已解析组合依赖。将 **2,149** 条仍有歧义的依赖展开为 **13,256** 条候选边并全部加入后，依然有 **0 个自环、0 个含环强连通分量**，全部 2,559,277 个节点通过拓扑排序。每条未解析依赖都有候选来源。同一版本通过 10 项原生回归和 2 项导出对照测试。 [Value 检环](../../ptmp/firrtl-ingest/F45/r07-dependency-sources/grh/final-dce/capture.json) · [已解析边检环](../../ptmp/firrtl-ingest/F45/r07-dependency-sources/node-audit/resolved-scc.json) · [含候选边检环](../../ptmp/firrtl-ingest/F45/r07-dependency-sources/node-audit/candidates/scc.json) · [整图拓扑排序](../../ptmp/firrtl-ingest/F45/r07-dependency-sources/node-audit/topological.json) · [原生回归](../../ptmp/firrtl-ingest/F45/r07-dependency-sources/combined-tests/tests/test.log) · [导出对照测试](../../ptmp/firrtl-ingest/F45/r07-dependency-sources/tests/run.log)

复验沿用第 6 轮的采集命令，指定 `F45_WORK=ptmp/firrtl-ingest/F45/r07-dependency-sources`。随后执行 `make -f ptmp/firrtl-ingest/F45/r07-dependency-sources/Makefile audit` 检查 Value 报告、两份 SCC 结果及整图拓扑排序。 [检环入口](../../ptmp/firrtl-ingest/F45/r07-dependency-sources/Makefile)

### Ingest 差异 · `when` 条件节点（暂缓修复）

第 5 轮 ingest 差集中的一条 GRH 单侧边是 `F64Adder.io.fire → F64Adder.r_3$NEXT`。FIRRTL 在 `when io.fire` 的分支内给无复位寄存器 `r_3` 赋值。GRH 将规约后的条件用作写口使能，并将条件引用归给消费节点 `$NEXT`，导出 `4569619 → 4570107`。GSIM 为这条 `when` 分配独立的 `NODE_OTHERS`，写入表达式引用该节点。原生邻接表保留 `io.fire → when@5859383 → r_3$NEXT`，即 `4586868 → 4588248 → 4588247`。这一条差异源于 ingest 时两侧选择了不同的条件节点边界。 [FIRRTL 分支](../../build/xs/rtl/rtl/SimTop.fir#L5859383) · [GRH 条件归属](../../wolvrix/lib/ingest/firrtl/lower.cpp#L689) · [GRH 单侧边](../../ptmp/firrtl-ingest/F45/r05-reset/ingest-comparison/ingest/left-only-edges.tsv#L138041) · [GSIM 条件建图](../../reference/gsim/src/AST2Graph.cpp#L1412) · [GSIM 条件节点](../../ptmp/firrtl-ingest/F45/gsim/ingest/nodes.tsv#L4587826)

第 5 轮 ingest 的 **366,589** 条 GRH 单侧边中，**349,483** 条（**95.33%**）在 GSIM `Init` 存在 `源 → when@行号 → 目标` 的两跳路径。沿用原有同名端点配对，每条 GRH 边只计一次。其中 **231,886** 条指向寄存器的 `$NEXT`。用 GSIM 的原生邻接表和导出的依赖边表分别核对，得到完全相同的逐边名单。 [统计汇总](../../ptmp/firrtl-ingest/F45/r05-reset/ingest-when-audit/native-adjacency.summary.tsv) · [逐边明细](../../ptmp/firrtl-ingest/F45/r05-reset/ingest-when-audit/native-adjacency.matches.tsv)

## 4. 既有同源快照的环统计

两侧使用同一份 `SimTop.fir`。按快照中已解析的有向 `dependency` 边计算强连通分量，单独记录未解析依赖。状态更新、存储读写及外部绑定边在本次统计范围之外。 [输入指纹](../../ptmp/firrtl-ingest/F44/single-clock-prepartition-nodes/comparison.json)

| 观察点 | 已解析依赖 | 未解析依赖 | 多节点强连通分量 | 涉及节点 |
| --- | ---: | ---: | ---: | ---: |
| GRH 第四次 DCE 后 | 4,701,877 | 7,356 | 173 | 1,257 |
| GSIM `RemoveDeadNodes3` 后 | 4,964,246 | 315,397 | 0 | 0 |

两侧已解析边均无自环。GSIM 的原生检环在 `splitArray` 后和容量 15 构建的 `mergeWhenNodes` 后均输出 `NO Loop!`。原生检查跳过自边，代码注释说明这是为了允许零延迟 memory 读口的自环。 [GRH 快照检环](../../ptmp/firrtl-ingest/F44/semantic-cycle-audit/grh-dependency.json) · [GSIM 快照检环](../../ptmp/firrtl-ingest/F44/semantic-cycle-audit/gsim-dependency.json) · [GSIM 建图日志](../../ptmp/firrtl-ingest/F44/single-clock-prepartition-nodes/gsim/gsim.log#L17) · [GSIM 分图日志](../../ptmp/firrtl-ingest/F39/capacity15/gsim15/gsim-compile/gsim-gen-cpp.log#L50) · [原生检环](../../reference/gsim/src/loopDetector.cpp#L59)

## 5. 环样本与后续定位

### 第 5 轮 · IFU `instrBoundary.boundary`

GRH 在 ingest 后和末次 DCE 后均导出 `boundary → _boundary_16_T_1 → _boundary_16_T_2 → boundary`，对应 SemanticID `607442 → 607541 → 607542 → 607442`。FIRRTL 中，`boundary` 是 `UInt<1>[32]`。这条路径读取 `boundary[15]`，经过 AND 和 mux 写入 `boundary[16]`。导出的数组 Node 将读写两端归到同一个 `boundary`，形成三节点环。 [FIRRTL 数据流](../../build/xs/rtl/rtl/SimTop.fir#L1540835) · [Ingest 三条边](../../ptmp/firrtl-ingest/F45/r05-reset/grh/ingest/edges.tsv#L1101567) · [末次 DCE 三条边](../../ptmp/firrtl-ingest/F45/r05-reset/final-dce-cycle-audit/summary.json#L87)

GRH 的 `comb-loop-elim` 将读取改接到 `boundary[15]` 的生产值并记录元素偏移，操作数替换保留原有语义边界端点。第 5 轮该 pass 共修复 452 个 Value 层假环，真实组合环为 0。成员 SemanticNode 的创建和边界迁移由后续的 `split-static-array` 负责。第 5 轮末次 DCE 快照仍保留形状为 `[32]` 的 `boundary` SemanticNode。第 6 轮定位到阻止成员化的动态读取并修复。 [元素偏移记录](../../wolvrix/lib/transform/comb_loop_elim.cpp#L2455) · [操作数替换](../../wolvrix/lib/core/wolvrix.cpp#L6571) · [成员边界迁移](../../wolvrix/lib/transform/split_static_array.cpp#L2122) · [运行日志](../../ptmp/firrtl-ingest/F45/r05-reset/grh/final-dce.log#L20103) · [末次 DCE 节点](../../ptmp/firrtl-ingest/F45/r05-reset/grh/final-dce/node-endpoints.tsv#L141027)

GSIM 的 `Init` 原生邻接表也包含这三条边，对应 Node ID `575990 → 576089 → 576090 → 575990`。用同一份香山 FIRRTL 补采的拆分映射确认，`splitArray` 将 `boundary` 拆成 32 个独立 Node，其中 `boundary_15` 和 `boundary_16` 的 ID 分别为 `7831534` 和 `7831535`。`splitArray` 按成员重接表达式和节点依赖，随后的原生 `detectLoop` 报告 `NO Loop!`。 [Init 原生边](../../ptmp/firrtl-ingest/F45/gsim/ingest/native-adjacency.tsv#L806157) · [拆分映射](../../ptmp/firrtl-ingest/F45/r05-reset/gsim-split-audit/split-array-map.json#L1461672) · [成员引用改写](../../reference/gsim/src/splitArray.cpp#L544) · [检环日志](../../ptmp/firrtl-ingest/F45/gsim/final-dce.log#L17)

GRH 第 5 轮末次 DCE 的 4,699,065 条已解析 `dependency` 边中，自环为 **0**，含环的多节点强连通分量只有 **1 个**。该分量从 ingest 的 63 个节点缩到 33 个。核对末次 DCE 的 48 条分量内部边，共有 **16 条三节点简单环**，全部经过同一个 `boundary` 节点。一条经过 `_boundary_16_T_1 → _boundary_16_T_2`，另外 15 条分别经过 `_boundary_i_T → _boundary_i_T_1`（`i = 1…15`）。例如 `boundary → _boundary_1_T → _boundary_1_T_1 → boundary` 对应 `boundary[0]` 到 `boundary[1]` 的数据流。另有 2,389 条未解析依赖在统计范围之外。 [Ingest 检环](../../ptmp/firrtl-ingest/F45/r05-reset/ingest-cycle-audit/summary.json#L21772) · [末次 DCE 检环](../../ptmp/firrtl-ingest/F45/r05-reset/final-dce-cycle-audit/summary.json#L4) · [分量出边](../../ptmp/firrtl-ingest/F45/r05-reset/grh/final-dce/edges.tsv#L346467) · [数组成员数据流示例](../../build/xs/rtl/rtl/SimTop.fir#L1540695)

### 历史环样本

- **ROB `deqPtrVec.flag$NEXT_0`**。分图前，锚点值 1905503 经 `_deqPtrVecNext_0_new_ptr_flag_T_1` 的 mux 和 assign，再流入 `$NEXT_0` 的写数据计算。op 级是单向依赖链，按 SemanticNode 边界折叠后，SemanticID 9521732 和 2125826 之间形成双向依赖。 [写侧成员与锚点](../../ptmp/firrtl-ingest/F42/xiangshan-step-checkpoint/xiangshan_flat_grh.json#L2482334) · [强连通分量与环路径](../../ptmp/firrtl-ingest/F44/semantic-cycle-audit/grh-dependency-example.json)
- **DTM `chainIn.shift`**。分区入口的纯数据路径为 Compute Node 2498550 → 2498596 → 2498592。首尾同属 `chainIn.shift`，中间归 `chainIn.update`，合并首尾会产生调度环。两侧 SemanticNode 在分图前已有共享 op，`NodeBuilder` 选定每个 op 的执行归属后会改变节点图的依赖。 [分图前成员](../../ptmp/firrtl-ingest/F42/xiangshan-step-checkpoint/xiangshan_flat_grh.json#L18681) · [入口节点归属](../../ptmp/firrtl-ingest/F44/node-builder-audit/partition.tsv#L12693560) · [第一条数据边](../../ptmp/firrtl-ingest/F44/node-builder-audit/partition.tsv#L18383929) · [第二条数据边](../../ptmp/firrtl-ingest/F44/node-builder-audit/partition.tsv#L23959593)

选择环上的边作为迭代样本时，从 ingest 开始检查环及其成员边，沿流水线定位首次闭环的快照，再核对该步骤前后的成员、锚点和 op 数据边。涉及分区入口拆分时，再检查 `NodeBuilder` 的执行归属和调度边。

## 6. 分区入口片段统计

按 `cyclic-owner` 片段的入口 Compute Node 找到对应的 SemanticID，再与第四次 DCE 后的 1,257 个含环 ID 取交集。容量 15 的两组来自同一份 F42 检查点，均启用逐拍任务的活动调度，组合组额外将能确定执行归属的写口并入原有 `$NEXT` 节点。

| 构建 | `cyclic-owner` 片段 | 涉及 SemanticID | 与上游含环集合重合的 SemanticID |
| --- | ---: | ---: | ---: |
| F44 历史构建，容量 21 | 7,547 | 7,537 | 16 |
| F43 第 6 轮仅改任务调度，容量 15 | 7,551 | 7,541 | 16 |
| F43 第 6 轮组合组，容量 15 | 14,850 | 14,776 | 143 |

容量 15 的两组相比，写口归属变化后入口片段增加 7,299 个。`NodeBuilder` 先按 op 的数据和 effect 顺序构造执行依赖，遇到有环归属时重新分配相关 op。分配执行归属时，若 op 无法归并到已有节点且其 SemanticID 已被占用，trace 将新节点标为 `cyclic-owner`。归并限制包括保持执行图无环，以及为承载状态写入的节点保留既有成员。组合组中有 146 个片段落在重合的 143 个 SemanticID 上。 [归属与检环实现](../../wolvrix/lib/transform/grhsim/activity-partition.cpp#L257) · [归并条件](../../wolvrix/lib/transform/grhsim/activity-partition.cpp#L456) · [容量 21 交集](../../ptmp/firrtl-ingest/F44/semantic-cycle-audit/fragment-overlap.tsv) · [容量 15 任务调度组](../../ptmp/firrtl-ingest/F43/r06-tasks/logs/partition-counts.txt) · [容量 15 组合组](../../ptmp/firrtl-ingest/F43/r06-combined/logs/partition-counts.txt)

## 7. 无环版容量 15 的超节点差额

使用第 7 轮无环 GRH 与 GSIM 重跑同一份香山 `SimTop.fir`。初次分图容量为 15，`when` 阈值为 5。GRH 各阶段扣除 5 个专用复位组。GSIM 的 4 个专用复位组本来就在 `sortedSuper` 之外。带 trace 的 GSIM 复跑再次得到 84,553 组，两侧重放逐个核对了初次分图切点。 [GRH 参数与结果](../../ptmp/firrtl-ingest/F45/r07-dependency-sources/capacity15/summary.json#L15) · [GSIM 复跑](../../ptmp/firrtl-ingest/F45/partition-gap-capacity15/gsim/gsim.log) · [GRH 重放](../../ptmp/firrtl-ingest/F45/partition-gap-capacity15/replay/grh.json) · [GSIM 重放](../../ptmp/firrtl-ingest/F45/partition-gap-capacity15/replay/gsim.json)

| 阶段 | GRH | GSIM | GRH − GSIM |
| --- | ---: | ---: | ---: |
| 分图入口 | 2,541,148 | 2,704,289 | −163,141 |
| `mergeWhenNodes` 后 | 2,532,420 | 2,650,806 | −118,386 |
| `mergeOut1` 后 | 501,614 | 430,466 | +71,148 |
| `mergeIn1` 后 | 394,604 | 335,135 | +59,469 |
| `mergeSublings` 后 | 315,078 | 293,175 | +21,903 |
| `graphInitPartition` 后 | 92,501 | 84,553 | **+7,948（9.40%）** |

容量 15 约束 `graphInitPartition` 合并的连续粗化组，组的大小按成员 Node 数计算。超过 15 个成员的现成粗化组会整组保留。粗化阶段仍使用目标组大于 7,000 时拒绝单度合并、目标组达到 30 时停止当前兄弟合并的各自判据。`graphInitPartition` 优化跨组数据边代价，在两边的原始拓扑顺序上改为同代价时优先少分组，分别只少 1 组和 3 组。 [GRH 粗化和初次分图](../../wolvrix/lib/transform/grhsim/activity-partition.cpp#L665) · [GSIM 初次分图](../../reference/gsim/src/graphPartition.cpp#L75) · [GRH 平局重放](../../ptmp/firrtl-ingest/F45/partition-gap-capacity15/replay/grh.json#L79) · [GSIM 平局重放](../../ptmp/firrtl-ingest/F45/partition-gap-capacity15/replay/gsim.json#L79)

| 初次分图后的成员数 | GRH | GSIM | GRH − GSIM |
| --- | ---: | ---: | ---: |
| 1–15 | 63,083 | 62,778 | +305 |
| 16–30 | 17,437 | 10,938 | +6,499 |
| 31–100 | 9,962 | 8,554 | +1,408 |
| 101 及以上 | 2,019 | 2,283 | −264 |

粗化结束时，GRH 有 29,418 个超过 15 的组，覆盖 1,802,526 个成员。GSIM 对应为 21,775 组和 1,985,357 个成员。GRH 的超容量组更多、包含的成员更少，整组保留后贡献 **7,643** 个净差额，占最终差额的 **96.16%**。超容量组差额从 `mergeWhenNodes` 后的 −626，在 `mergeOut1` 后反转为 +6,259，再经 `mergeIn1` 和 `mergeSublings` 扩大至 +6,459 和 +7,643。按两边同一批 2,455,852 个配对入口 Node 对账，带配对成员的最终组相差 7,696 个，其余组净差 252 个。 [GRH 成员分布](../../ptmp/firrtl-ingest/F45/partition-gap-capacity15/replay/sizes-grh.tsv#L20) · [GSIM 成员分布](../../ptmp/firrtl-ingest/F45/partition-gap-capacity15/replay/sizes-gsim.tsv#L20) · [共同成员对账](../../ptmp/firrtl-ingest/F45/partition-gap-capacity15/membership.json#L116)

`mergeWhenNodes` 在 GRH 合并 8,728 次，在 GSIM 合并 53,483 次。`mergeOut1` 又分别合并 2,030,806 次和 2,220,340 次，组数首次反转。在另一个只取唯一同名、且两边执行 `mergeOut1` 前均为单成员组的样本集里，60,717 个 Node 在 GSIM 合并、在 GRH 因数据出度被拒绝，反方向为 20,055 个。前一类有 50,083 个在该阶段开始时就已是 GRH 多后继、GSIM 单后继，另有 10,633 个在两边起初都有多个后继，GSIM 在逆序合并中把它们收缩到同一目标组。这些是阶段内的决定计数，后续合并还会改变最终归属。 [GRH 合并决定](../../ptmp/firrtl-ingest/F45/partition-gap-capacity15/stage-audit/grh.tsv#L731) · [GSIM 合并决定](../../ptmp/firrtl-ingest/F45/partition-gap-capacity15/stage-audit/gsim.tsv#L827) · [同名 Node 的出度迁移](../../ptmp/firrtl-ingest/F45/partition-gap-capacity15/stage-audit/out1-named.json#L139)

`cork.pool` 验证了一个上游成因。FIRRTL 的 `_T_3` 和 `_T_19` 计算同一条件。GSIM 保留两份，分别合并进 `select$NEXT` 和 `REG$NEXT`。GRH 的 `common-expr` 将它们共享为 `_T_3`，其数据出度变成 2，`mergeOut1` 无法合并。整机初次分图后，相关节点在 GRH 占 3 组，在 GSIM 占 2 组。抽取同一个模块并用观测端口保留 `REG` 后，只跳过 `common-expr` 就恢复这两次合并。入口从 57 增至 60 个 Node，超节点从 7 降至 6 个，两次均含一个专用复位组。小样复验定位了这个实例，整机共有多少差额可归于同类共享仍待统计。 [FIRRTL 小样](../../ptmp/firrtl-ingest/F45/partition-gap-capacity15/structure/idpool/IDPool.fir#L80) · [GRH 整机分组](../../ptmp/firrtl-ingest/F45/partition-gap-capacity15/structure/idpool-grh-membership.tsv#L10) · [GSIM 整机分组](../../ptmp/firrtl-ingest/F45/partition-gap-capacity15/structure/idpool-gsim-membership.tsv#L7) · [小样基线](../../ptmp/firrtl-ingest/F45/partition-gap-capacity15/structure/idpool/grh/run.log#L47) · [小样跳过共享](../../ptmp/firrtl-ingest/F45/partition-gap-capacity15/structure/idpool/grh-skip-cse/run.log#L47)

三缓 `topDown` 模块也出现了同类出度差异。两条 miss 统计路径读取同一个 channel 位。末次 DCE 后 GRH 只保留一个位选择，`mergeOut1` 处理它时仍有两个数据后继。GSIM 的两个位选择各自只有一个后继。抽取模块后的优化路径与整机有差别，这个样本目前确认到整机末次 DCE 和实际合并决定。 [整机 FIRRTL、末次 DCE 和合并记录](../../ptmp/firrtl-ingest/F45/partition-gap-capacity15/stage-audit/witness.tsv)

固定 GRH 的 `mergeWhenNodes` 后快照做图上反事实。屏蔽指向专用复位组的 71,711 条纯顺序边，粗化组数相同，最终少 1 组。单独屏蔽指向这些组的 71,739 条数据边，粗化少 25,518 组，最终少 1,318 组，其中超过 15 的组反而多 446 个。此实验用来量化复位边对分图的影响，实际流水线保留这些依赖。 [复位顺序边重放](../../ptmp/firrtl-ingest/F45/partition-gap-capacity15/replay/coarsen-grh.json#L86) · [复位数据边重放](../../ptmp/firrtl-ingest/F45/partition-gap-capacity15/replay/coarsen-grh.json#L256) · [重放入口](../../ptmp/firrtl-ingest/F45/partition-gap-capacity15/replay/Makefile)

### `mergeOut1` 逐组差集

从 GSIM 的 **2,220,340** 次合并决定出发，要求源组每个成员都能配对，且配对成员在 GRH 的 `mergeOut1` 前同属一个组。按 `mergeOut1` 后快照确认 GSIM 源组已并入后继，且相应 GRH 源组仍保留。满足口径的差集有 **83,868** 个 GSIM 源组，对应 **29,373** 个 GSIM 合并结果组。另有 1,933,923 次对应的 GRH 源组也执行了合并，202,497 个 GSIM 源组没有配对成员，52 个组的配对成员分散在多个 GRH 源组。 [差集汇总](../../ptmp/firrtl-ingest/F45/partition-gap-capacity15/merge-out1-list/summary.json) · [逐条清单](../../ptmp/firrtl-ingest/F45/partition-gap-capacity15/merge-out1-list/gsim-merged-grh-skipped.tsv) · [按合并结果汇总](../../ptmp/firrtl-ingest/F45/partition-gap-capacity15/merge-out1-list/gsim-result-groups.tsv)

| GRH 源组保留原因 | GSIM 源组数 |
| --- | ---: |
| 数据出度不等于 1 | 71,397 |
| 目标组超过粗化容量 | 12,287 |
| 涉及专用组 | 184 |

### 整机跳过 `common-expr`

在同一份香山输入、同一套 Wolvrix 库和单时钟配置上，从 ingest 重跑。实验组只跳过 `common-expr`，随后执行第四次 DCE，并在只读 Value 检环确认 0 个环后，以容量 15、`when` 阈值 5 分图。计数扣除两次 GRH 运行各自的 5 个专用复位组。 [实验入口](../../ptmp/firrtl-ingest/F45/r07-dependency-sources/capacity15-no-common-expr/partition.py) · [运行汇总](../../ptmp/firrtl-ingest/F45/r07-dependency-sources/capacity15-no-common-expr/summary.json) · [阶段审计](../../ptmp/firrtl-ingest/F45/r07-dependency-sources/capacity15-no-common-expr/stage-audit.tsv)

| 阶段或指标 | GRH 基线 | GRH 跳过 `common-expr` | GSIM |
| --- | ---: | ---: | ---: |
| 分图入口组数 | 2,541,148 | 3,115,089 | 2,704,289 |
| `mergeWhenNodes` 后组数 | 2,532,420 | 3,106,360 | 2,650,806 |
| `mergeOut1` 后组数 | 501,614 | 471,604 | 430,466 |
| `mergeIn1` 后组数 | 394,604 | 384,309 | 335,135 |
| 粗化结束组数 | 315,078 | 304,566 | 293,175 |
| 粗化结束时超过 15 个成员的组数 | 29,418 | 36,709 | 21,775 |
| 初次分图结束组数 | 92,501 | 101,965 | 84,553 |

跳过 `common-expr` 后，入口多 **573,941** 个组，`mergeOut1` 多做 **603,950** 次合并。粗化结束时总组数少了 **10,512** 个，但超过 15 个成员、会原样保留的组多了 **7,291** 个。初次分图最后多 **9,464** 组（**10.23%**），与 GSIM 的差额扩大到 **17,412** 组（**20.59%**）。两版 GRH 的跨组数据边分别为 784,624 和 856,646。 [基线分图重放](../../ptmp/firrtl-ingest/F45/partition-gap-capacity15/replay/grh.json) · [实验组分图重放](../../ptmp/firrtl-ingest/F45/r07-dependency-sources/capacity15-no-common-expr/replay.json)

固定基线中因数据出度跳过的 **71,397** 个 GSIM 源组，逐组追踪实验结果。其中 **25,963** 个（**36.36%**）的 GRH 对应组仍因出度被跳过。**45,244** 个对应组执行了合并，其中 **34,837** 个（占原集合 **48.79%**）能确认源组和 GSIM 合并目标的对应成员在 `mergeOut1` 中进入同一个 GRH 组。另有 163 个对应组受粗化容量限制，1 个涉及专用组，26 个源组无法配对。跳过 `common-expr` 消除了部分出度差异，其余案例仍需沿数据边和粗化决定追溯。 [基线逐组核对](../../ptmp/firrtl-ingest/F45/r07-dependency-sources/capacity15-no-common-expr/baseline-cohort.json) · [实验组核对](../../ptmp/firrtl-ingest/F45/r07-dependency-sources/capacity15-no-common-expr/cohort.json) · [实验逐条清单](../../ptmp/firrtl-ingest/F45/r07-dependency-sources/capacity15-no-common-expr/cohort.tsv)

两次 GRH 运行中，有同一批 9,372 个差集源组在作出合并决定时都指向专用同步复位组。跳过 `common-expr` 后，其中 9,364 个的数据出度仍为 2。IOPMP 的 `ctrl._T_31` 则在原始 FIRRTL 同时控制 `io.reg.i_errinfo_v` 和条件写入 `state`，跳过后对应的两个数据后继仍然存在。 [复位后继样本](../../ptmp/firrtl-ingest/F45/r07-dependency-sources/capacity15-no-common-expr/cohort.tsv#L10) · [IOPMP 合并决定](../../ptmp/firrtl-ingest/F45/r07-dependency-sources/capacity15-no-common-expr/cohort.tsv#L76) · [FIRRTL 条件分支](../../build/xs/rtl/rtl/SimTop.fir#L8777142)

### `common-expr` 前后的节点计数

同源整机上，按各自原生节点口径，GRH 的 `common-expr` 直接移除了 **525,176** 个 SemanticNode，GSIM 的 `commonExpr` 移除了 **400,074** 个 Node。GRH 多移除 **125,102** 个（**31.27%**）。GRH 通过 `semantic_stats` 记录 pass 前后节点数，GSIM 的 pass 日志记录被替换的 Node 数和移除后的总数，移除前总数由两者相加得到。GRH 日志中的 `shared=1,283,889` 还计入了 SSA 表达式使用者的重定向。 [GRH 节点计数](../../ptmp/firrtl-ingest/F45/r07-dependency-sources/common-expr-counts/summary.json) · [GRH 共享计数实现](../../wolvrix/lib/transform/common_expr.cpp#L1112) · [GSIM 日志](../../ptmp/firrtl-ingest/F45/partition-gap-capacity15/gsim/gsim.log#L54)

| 节点计数 | GRH SemanticNode | GSIM Node |
| --- | ---: | ---: |
| 公共表达式合并前 | 3,133,298 | 3,128,384 |
| 公共表达式合并后 | 2,608,122 | 2,728,310 |
| 末次 DCE 后 | 2,559,277 | 2,704,303 |
