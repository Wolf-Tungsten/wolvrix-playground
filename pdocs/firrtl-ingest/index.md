# FIRRTL 输入支持推进文档

建立日期：2026-10-30。已完成 F01 目录/读取层迁移和 F02 属性/作用域基础；
F03 parser 和接口索引已完成，冻结输入通过香山全模块语法与接口验收。
F04 组合 lowering、Bundle/Vector 和真实 node 标注已完成，验收见 F04-acceptance.md。
F05 寄存器、复位及有序数组写已完成，验收见 F05-acceptance.md。
F06 memory、效果与目标版本特性已完成，验收见 F06-acceptance.md。
F08 完整 node CSE、属性传播和 checkpoint 已完成，验收见
F08-acceptance.md。F09 已将 node 改为不阻碍 simplify 的 op 级软提示，
撤除 source-node 隔离并接入统一 nonsink 分图。设计与实际验收分别见
F09-plan.md、F09-acceptance.md；F02/F08 验收记录保留历史含义。
2026-10-31 当前决定：先形成统一 node——有 FIRRTL 提示按提示，无提示按
MFFC；再按 node 数划分 supernode，不感知内部 op 数/work。F09.6 已实现并验收，见 [F09.6-acceptance.md](F09.6-acceptance.md)，
取代前次“单 node 超 work 预算豁免”的规划。

2026-11-13：SemanticTree 的当前定义以 [F28](F28-semantic-tree-refactor-plan.md)
为准：内部是 Path，只有一种具名叶 Node，成员是实际 GRH op；flatten 后所有
Node 直属根。[F29](F29-node-changes.md) 将生产维护范围推进至
`ingest→xmr-resolve→hier-flatten→comb-loop-elim→split-static-array`，
统一以 add/delete/replace 修改 Node，并可原生记录演化 trace。
未迁移的后续 pass 明确拒绝。以下早期分图与来源标注说明保留对应阶段的历史含义。

2026-11-14：[F30](F30-array-update.md) 新 op 与 ingest→split 主流程已实现，新增支持多维、单次到多次
有序组合数组更新的 `kArrayUpdate`，首阶段覆盖 GRH IR 定义、持久化及正常
ingest→split-static-array 流程。性能按用户最新要求，对照 GSIM 等价阶段，开关
semantic trace 均使用固定 3% / 10 ms 抖动带。v9 已实现 source freeze 并行、
comb CSR 两次 op 扫描及 offsets 复用、target 优先连接排序与去归并；专项
26/26 通过。GSIM 派生超时工具的轻量契约 53/53 通过，以
`F30_BENCH_GSIM_REFERENCE` 指定冻结参考，当前硬上限 91.808 s。
最新全图 `alignment-v11-20261114` 已完成 GRH comb/split 新精确重放、
GSIM 缓存文件绑定校验及阶段连续性；split 后唯一名称候选仍为
9,297,125 / 9,328,200（99.666870%），两侧未匹配 31,075 / 337,889。
GRH 细分为 26,260 个未拆父、3 个拆后残留父、1,238 个单侧拆分成员、
1,045 个命名项和 2,529 个前态差异（含原先未解释的 976 个地址名）。
另确认 5 个唯一同名候选实际违反稳定原始身份，因此该比例不能称身份对齐率。
当前名称映射下独有连接为 GRH 885,376 / GSIM 960,642，另有
518,889 条来源歧义 dependency；跨端演化/功能等价仍未证明。
v9 正确性轮次通过；
首个正式无 trace 样本 prefix 138.298 s、comb+split 51.255 s，性能未达标。
v10 已移除 flatten 及生产 prefix 不必要的 source compact，沿用现有 ingest/bulk
路线直接导入原始来源列；split 状态引用收集改为单次全图扫描加稀疏引用解析。
公共显式 compact/freeze API 保持兼容，完整专项 27/27 通过，v10 已冻结。
v10 首次大图在 flatten 被 systemd-oomd 终止，失败样本与系统日志保留。
v11 已修复历史 payload 导入和冗余映射，专项 27/27；无 trace 和 trace+
全图校验均完成原生大图，峰值 RSS 79.40 / 80.65 GiB，未重现 OOM。
guard 的大进程退出误判另已修复，轻量 73/73。v11 正式性能验收已完成新六轮，
无 OOM/超时，峰值 RSS 82.63 GiB；comb＋split 中位数无 trace 48.314 s
（旧1＋新3）、trace 53.399 s，均超过原定 GSIM 允许上限 47.281 s。
**2026-11-14 用户接受当前实测性能，保持 v11，暂不继续本轮性能优化。**
原定自动性能门失败及全部数据保留；此接受不改变未来默认阈值。
F30 其他对齐/功能等价事项仍按下表跟踪，后端仿真性能未验收。

2026-11-16：[F31](F31-dce-alignment-plan.md#1041-f31-完成最终-v51-库存与-dce-后对应占比)
已按用户要求以 v51 收尾；第一次 DCE 后 GRH Node 在 GSIM 后态有唯一同名对应的
最终占比为 **99.67992900%**，剩余差异冻结。
[F32](F32-post-dce-pass-alignment-plan.md) 于2026-11-18按用户初步接受当前对齐结果
及性能的决定收尾，保留package-v31，停止本轮性能优化与差异追查。范围严格限定
为显式二值的 `expr-opt → used-bits → split-nodes → 第二次 DCE`，支持新SemanticNode
及`kCombArrayUpdate`，不向后端扩展。v31联合20/20通过，单轮诊断UsedBits /
SplitNodes为15.737 / 100.893秒；原定正式性能组仍仅有效GRH1/GSIM3、未通过。
package-v25完整捕获的第二DCE删除GRH21,717 / GSIM121,487个Node；P4有5,625,297个
GRH Node，其中5,604,205个有唯一GSIM同名候选，占99.62505091%，不是语义通过率。
删除量差99,770尚未逐项归因，严格全图语义证明未完成；U1/U2/U4未批准、未应用，
前驱/ingest修复仍须单独批准。最终接受范围、数据和限制见F32 §9.36。

[F33](F33-constant-analysis-dce-alignment-plan.md) 于2026-11-18推进F33.1–3：组合常量、
新Node/有序数组、状态/memory证明与GSIM参考/实时守卫已实现，原生3/3、既有回归20/20、
guard21/21及capture12/12通过。两个实际batch16 fixture配对完整到Q2且两pass均在2倍内；
安装API6/6、flow2/2及最终既有回归20/20通过，F33.1–3在有界支持范围内完成。
曾触发第三DCE两倍门并先优化native批次调用，旧失败保留。
范围为第二次DCE之后的`ConstantAnalysis → 第三次DCE`。香山全图首轮对照已完成，
GRH 第三次 DCE 删除 1,009,108 个 Node，比局部规则对齐前多删除 187,114 个。
正式性能采样中，第三次 DCE 和连续窗口通过，ConstantAnalysis 超出正式门 0.956 秒。
功能期每个pass强制受同输入/配置GSIM参考的2倍时限保护；运行中超限即终止、
先优化该pass，再恢复功能对齐。AliasAnalysis等后续pass不在本阶段范围。

[F34](F34-post-third-dce-alignment-plan.md) 已完成 F34.0–F34.4。窗口从第三次 DCE 返回后开始，
覆盖 AliasAnalysis、PatternDetect、CommonExpr 和第四次 DCE。沿用 F33 提交作为
前缀基线，逐界核对香山 Node，四个 pass 和连续窗口各自判定正式性能门。

[F35](F35-fourth-dce-alignment-plan.md) 按用户要求在第十四轮全图结果上收尾。香山第四次 DCE 后的 Node 同名率为 99.39027%，15 个生产 pass 均通过耗时门。收尾提交中的两项后续改动已在模块级验证。

[F36](F36-state-port-alignment-plan.md) 修复 CHIRRTL mport 行内写索引和 588 个拆分寄存器的双路径归属。第四次 DCE 后有 145,103 / 147,100 个状态同名同形配对，其中 145,007 个读写访问形状一致。原有 128 个写侧差异全部消除。

[F37](F37-core-dialect-decoupling.md) 将 GRHSIM 的图级执行校验移到仿真流程。Wolvrix IR 通过 `OpDefination` 接入方言，GRH 和 GRHSIM 统一使用小驼峰 op 注册名。

[F39](F39-compute-partition-alignment-plan.md) 从 F38 香山分图基线选取具体 Node 样本，沿 ingest 到最终分图追踪拆分与额外合并的根因，逐轮修复并复验。

[F40](F40-generated-cpp-performance-review.md) 对照最新生成的 GRHSIM 与 GSIM C++，用硬件计数器把 3.3 倍耗时差距分到 SuperNode 函数体、Commit 和 Compute 分发，并列出待验证的问题。

[F41](F41-branch-optimization-plan.md) 以香山 CoreMark 50k 的配对耗时和 CPU 周期衡量运行时收益，用退休分支与预测失败归因，并以热点生成代码回放和模块基准筛选候选。

[F44](F44-single-clock-graph-structure-plan.md) 正向对照单时钟模型在 GRH 和 GSIM 两端处理的图：先比分图前的 SemanticNode 库存、内容规模和依赖，再比分图后的成员划分与分区形状，交付按每拍工作量排序的结构差异清单。

F46 从单时钟分图差集逐轮选取一个 Node，回溯各 pass 至 ingest，定位根因后修复并复验。后续目标是在相同超节点容量下，让 GRH 最终的超节点总数和跨超节点数据边总数贴近 GSIM。合并对和整组对齐率用于诊断分图差异。 [F46 分图修复计划](F46-single-clock-partition-alignment-plan.md#后续迭代目标)

目标是在 Wolvrix 内实现不依赖 CIRCT 的 FIRRTL 前端，与现有 SV 前端共同
构建设计。FIRRTL `node` 与 ops 的关联以 attribute 保存；普通 GRH 优化与
仿真转换不受来源标注限制，允许跨 node CSE、内联、重关联和 DCE。分图
以优化后的真实 op 图为准，有提示按提示构建 node，其余按 MFFC。共享和
语义冲突在 node 构建层规范化；supernode 只组合完整 node，按 node 数
限制容量。数组保留 shape，Bundle 按现有 SV struct 规则递归展平。

## 文档入口

| 文档 | 内容 |
| --- | --- |
| [architecture.md](architecture.md) | 源码组织、混合读取、类型与时序语义、node 属性及分图合约 |
| [steps.md](steps.md) | F00–F16 的依赖、交付、Make 验证入口及退出条件 |
| [firrtl-parser.md](../../wolvrix/docs/ingest/firrtl-parser.md) | 已实现 parser 的语法、接口签名、资源与验证边界 |
| [F03-acceptance.md](F03-acceptance.md) | F03 逐项验收、目标构造矩阵、冻结输入和复验命令 |
| [firrtl-combinational.md](../../wolvrix/docs/ingest/firrtl-combinational.md) | F04 类型、连接、聚合、逻辑域及 node lowering 的实际支持范围 |
| [F04-acceptance.md](F04-acceptance.md) | F04 逐项验收、组合执行样例和实际回归证据 |
| [firrtl-state.md](../../wolvrix/docs/ingest/firrtl-state.md) | F05 状态类型、初始化、复位屏障及有序读写的实际支持范围 |
| [F05-acceptance.md](F05-acceptance.md) | F05 逐项验收、FIRRTL/SV 多周期记分板和最终模型回归证据 |
| [firrtl-memory.md](../../wolvrix/docs/ingest/firrtl-memory.md) | F06 memory 归一化、延迟、mask、冲突及四态策略 |
| [firrtl-effects.md](../../wolvrix/docs/ingest/firrtl-effects.md) | F06 effects、layer、Probe、annotation 和外部引用边界 |
| [F06-acceptance.md](F06-acceptance.md) | F06 验收矩阵、目标模块执行和专项/全量回归证据 |
| [mixed.md](../../wolvrix/docs/ingest/mixed.md) | F07 混合读取、参数 specialization、ABI、黑盒源及事务式发布 |
| [F07-acceptance.md](F07-acceptance.md) | F07 交替层次仿真、负例、Python 和完整回归证据 |
| [F08-acceptance.md](F08-acceptance.md) | F08生产变换审计、回归和真实大模块属性成本 |
| [F09-plan.md](F09-plan.md) | 当前两层分图设计：提示/MFFC 构建 node，按 node 数划分 supernode；F09.6 已实现 |
| [F09.6-acceptance.md](F09.6-acceptance.md) | 当前统一 node / Node DAG / 节点容量、迁移及代表模块验收 |
| [F10-plan.md](F10-plan.md) | 香山混合入口、独立 Chisel 输出及分阶段正确性验证 |
| [F12-ingest-performance-plan.md](F12-ingest-performance-plan.md) | FIRRTL ingest 分阶段计时、热点定位和无语义损失加速计划；F11 的前置专项 |
| [F13-grh-performance-plan.md](F13-grh-performance-plan.md) | 层次展平、普通 GRH 化简与 core 数据搬运的五项优化及验收记录 |
| [F14-gsim-performance.md](F14-gsim-performance.md) | GSIM 直接从香山 FIRRTL 生成 C++ 的性能基线 |
| [F15-grhsim-performance-plan.md](F15-grhsim-performance-plan.md) | GrhSIM 分图、node key/cache 与并行 FIRRTL lowering 优化 |
| [F15-ingest-flatten-perf.md](F15-ingest-flatten-perf.md) | 10T ingest 到 hier-flatten 的 perf 热点、allocator 全堆扫描和 Operation 快照复制 |
| [F16-ingest-flatten-performance-plan.md](F16-ingest-flatten-performance-plan.md) | ingest→hier-flatten 的分配器策略、Operation 快照与字符串/符号表三项修复计划 |
| [F16-ingest-flatten-results.md](F16-ingest-flatten-results.md) | F16 逐项实现、native 身份、完整图正确性和性能证据 |
| [F16-node-attribute-ablation.md](F16-node-attribute-ablation.md) | node 关闭单轮与旧开启基线对照：308.525→205.778 s，缩短 33.3% |
| [F16-remaining-pipeline-analysis.md](F16-remaining-pipeline-analysis.md) | 剩余重复解析/语义分析、串行检查、逐实例构图和前置 pass 扫描的优化方向 |
| [F17-ingest-flatten-structural-plan.md](F17-ingest-flatten-structural-plan.md) | ingest→flatten 三项结构性方案：单一 SoA core 存储（基础）、列块拼接 flatten、一次解析/分析的模块流水 |
| [F17.1-grh-storage-results.md](F17.1-grh-storage-results.md) | F17.1/2/3 单一 GRH 存储、列块 flatten、单遍流水的完整正确性与最终实测；性能预算未达项按实测记录 |
| [F18-ingest-flatten-unit-cost-plan.md](F18-ingest-flatten-unit-cost-plan.md) | F17 未达预期的实测原因（node 文本、名字、Rob 长尾）及 F18 方案；含 F17 formal 数字更正 |
| [F19-semantic-tree-json-plan.md](F19-semantic-tree-json-plan.md) | 自包含 SemanticTree：字符数组、批量深拷贝、本地 ID 与单一 v4 JSON，不兼容旧格式 |
| [F20-gsim-init-alignment-plan.md](F20-gsim-init-alignment-plan.md) | 无重写 pass 的 flatten 图与 GSIM Init 图的对齐实验：对齐键、统计采集、指标及判定门槛 |
| [F21-dead-code-elim-plan.md](F21-dead-code-elim-plan.md) | comb-loop-elim 后静态数组拆分、独立 op 级 DCE、SemanticTree 回收、GSIM 删除矩阵及 Node DAG/性能对照 |
| [F22-expr-opt-used-bits.md](F22-expr-opt-used-bits.md) | GSIM 对齐的独立 ExprOpt/UsedBits、外部 DCE 边界、SemanticTree 传播及 XiangShan 全图性能 |
| [F26-native-semantic-bindings.md](F26-native-semantic-bindings.md) | 历史来源树模型的完整流程、阶段对应与来源覆盖率；旧分析脚本已退役，当前模型见 F28 |
| [F27-node-evolution.md](F27-node-evolution.md) | 历史来源模型的 split 演化／后态重放与差异记录；旧离线工作流已退役，原生 trace 设施保留 |
| [F28-semantic-tree-refactor-plan.md](F28-semantic-tree-refactor-plan.md) | SemanticTree 首阶段重构完成：统一叶 Node、正常 ingest→hier-flatten、JSON v5；原生 22/22 回归及整机跨端库存核验完成，剩余差异完整列出 |
| [F29-node-changes.md](F29-node-changes.md) | 统一 Node 修改、双端五文件全图重放与静态对比；44,183 个 GRH 未匹配 Node 已归类，跨端功能等价未证明 |
| [F30-array-update.md](F30-array-update.md) | 多维、多次有序组合数组更新 op；v7 全图重放/差异分类完成，v11 专项 27/27、原生大图 trace 校验通过；性能实测获用户接受，本轮优化停止，原定自动门失败数据保留，峰值 RSS 82.63 GiB |
| [F31-dce-alignment-plan.md](F31-dce-alignment-plan.md) | 首次 DCE 与新 Node 对齐已完成；v51 最终静态同名对应率 99.67992900%，剩余差异冻结 |
| [F32-post-dce-pass-alignment-plan.md](F32-post-dce-pass-alignment-plan.md) | F32 唯一文档：阶段计划、实施进展、前驱审核项、工具合同和验证范围 |
| [F33-constant-analysis-dce-alignment-plan.md](F33-constant-analysis-dce-alignment-plan.md) | 第二次至第三次 DCE 窗口的实施、全图对照与正式性能结果 |
| [F34-post-third-dce-alignment-plan.md](F34-post-third-dce-alignment-plan.md) | 第三次 DCE 后至第四次 DCE 的实现步骤、五界核对与性能验收 |
| [F35-fourth-dce-alignment-plan.md](F35-fourth-dce-alignment-plan.md) | 第四次 DCE 后的香山全图同名率、逐 pass 耗时与收尾记录 |
| [F36-state-port-alignment-plan.md](F36-state-port-alignment-plan.md) | 第四次 DCE 后的状态与读写访问形状，以及双端采集方法 |
| [F39-compute-partition-alignment-plan.md](F39-compute-partition-alignment-plan.md) | Compute 分图的香山基线、结构指标、差异样本与迭代记录 |
| [F40-generated-cpp-performance-review.md](F40-generated-cpp-performance-review.md) | 生成 C++ 的阶段耗时分解、与 GSIM 的代码形态差异和待验证问题清单 |
| [F41-branch-optimization-plan.md](F41-branch-optimization-plan.md) | 动态分支优化计划、热点小模块回放和整机 A/B 流程 |
| [F44-single-clock-graph-structure-plan.md](F44-single-clock-graph-structure-plan.md) | 单时钟模型分图前后的双端图结构对照计划：观察点、指标、工具缺口和差异清单格式 |
| [F45-semantic-node-cycles.md](F45-semantic-node-cycles.md) | 单周期 GRH 与 GSIM 从 ingest 开始的 SemanticNode 依赖边对齐及环样本 |
| [F46-single-clock-partition-alignment-plan.md](F46-single-clock-partition-alignment-plan.md) | 单时钟分图差异的逐节点回溯、修复和整机复验计划 |
| [F47-perf-counter-analysis.md](F47-perf-counter-analysis.md) | F46 R13 GRH 与 GSIM 的 CoreMark 50k 硬件计数器对照 |
| [pass-optimization-20261101.md](pass-optimization-20261101.md) | 保留完整优化的 flatten/simplify 实现加速、严格 A/B 与 20 分钟整机复测 |
| [F10-components.md](F10-components.md) | 真实代表模块的双路线比较、激励、记分板及当前证据 |
| [F10-replacer.md](F10-replacer.md) | AheadBtbReplacer 独立 PLRU 记分板、四路线执行与 reference 断言缩减 |
| [F09-acceptance.md](F09-acceptance.md) | F09.0–F09.5 实施、结构透明性、回归及真实模块消融结果 |
| [inputs.json](inputs.json) | FIRRTL、生成 SV、fixture、规范及语法统计的冻结身份 |

## 已确定的设计决策

| 项目 | 决策 |
| --- | --- |
| FIRRTL 实现 | 自有 C++ lexer/parser、类型检查与 lowering；运行和构建均不链接或调用 CIRCT/firtool |
| ingest 目录 | `lib/core/ingest.cpp` 迁移为 `lib/ingest/sv.cpp`；新增 `lib/ingest/firrtl.cpp` 和共享 driver |
| 公开头文件 | 统一放在 `include/ingest/`；删除旧 `include/core/ingest.hpp`，同步迁移全部调用方 |
| 混合输入 | 一次读取事务同时接收 FIRRTL 与 SV，先解析接口及跨语言引用，再 elaboration、链接到统一 GRH |
| 聚合类型 | Bundle/struct 递归拆字段；Vector/数组维度迁移到叶子 shape，端口也保留数组 |
| SemanticTree 重构 | F28 首阶段完成：内部仅 Path，叶子只有一种具名 Node，持有实际 op 集合；flatten 后根直接连接全部 Node。整机 7,671,189 个 Node，99.9670% 有唯一 GSIM 候选，66.2471% 在已配对边界下结构相符；行为未全部证明 |
| Node 持久化 | F28 JSON v5 保存显式 Path/Node ID、限定名字状态、实际 op/anchor 成员；v4 必须从源重新 ingest；后续未迁移 pass 明确拒绝新树 |
| Node 演化 | F29 在正常 comb/split 中维护单一叶 Node；增加、删除、多对多替换为唯一编辑语义；原位实现改写保持 ID，成员化分配新 ID，退役 ID 不复用；trace 可独立重建 Node 身份、名字及成员引用 |
| 组合数组更新 | F30 实现 Pure kArrayUpdate，以 indexCounts 分组多维有序更新；首阶段保留索引语义到 split，替代提前的组合动态写 packed merge；专项/原生大图校验与 v7 重放已通过，正式性能待验收 |
| simplify | node 不进入功能键、CSE 作用域或重写准入；优化后合并/更新提示，维护不了则降级，不加属性载体或保活根 |
| GSIM 策略迁移 | F09 已撤除普通优化屏障；独立整体选项采用 gsim-soft-v2，只消费仍可证明的候选，门槛不限制 primitive CSE |
| node 构建 | 有可用 FIRRTL 提示按提示构建 node；其余按 MFFC，均不因 op 数或 work cap 拆分；共享/语义冲突先规范化 |
| supernode 分组 | 统一 Node DAG，每 node 容量权重为 1，按 max-supernode-nodes 分组，不读取内部 op 数/work |
| 无注解输入 | SV、FIRRTL 无提示逻辑和混合 glue 都按 MFFC 构建 node，进入同一 Node DAG；无根不等于无提示 |
| 混合分组 | 链接后的真实 ValueId 连接两种输入，不按 node/wire 名称匹配；语言来源不阻止合法跨界合并 |
| 正确性 | 混合绑定、旧值采样、写优先级、memory 语义、DPI/效果均纳入验收 |
| 性能 | 分别测量输入路线、完整 node CSE 和 node 分图的收益；不预先承诺整机提升百分比 |

## 阶段看板

| 阶段 | 交付 | 状态 |
| --- | --- | --- |
| F00 | 固定输入、特性清单和对照基线 | 进行中；F03 输入身份已冻结，整机依赖及基线验收待补 |
| F01 | ingest 目录迁移和公共读取边界 | 已完成（2026-10-30，验证见 steps.md） |
| F02 | node attribute schema、CSE 作用域及验证器 | 历史实现已完成；F09 已迁移为 schema 2 / soft-node-v2 |
| F03 | FIRRTL parser、版本检查和模块接口索引 | 已完成（2026-10-30，冻结输入和验收见 F03-acceptance.md） |
| F04 | 类型推导、组合语义、Bundle/Vector 和 node lowering | 已完成（2026-10-31，验收见 F04-acceptance.md） |
| F05 | 寄存器、复位及有序数组写 | 已完成（2026-10-31，验收见 F05-acceptance.md） |
| F06 | memory、效果及目标版本特性 | 已完成（2026-10-31，验收见 F06-acceptance.md） |
| F07 | FIRRTL/SV 混合 elaboration、链接和 Python API | 已完成（2026-10-31，完整验收见 F07-acceptance.md） |
| F08 | GSIM 模式 node 级 CSE、属性传递和 checkpoint | 历史实现已验收；F09 已迁移普通优化与独立 CSE 配置 |
| F09 | 统一 node 构建与 nonsink 分图 | F09.0–F09.5 为旧版验收；F09.6 提示/MFFC node + 按 node 数划 SN 已完成（F09.6-acceptance.md） |
| F10 | 香山混合输入和差分正确性 | 实施中；full20 已在 20min 硬时限由 SIGKILL 终止（第二轮 mux-tree-fold），尚无最终 C++、整机 emu/运行 |
| F12 | FIRRTL ingest 性能分解与实现加速 | 初步版本收尾；已保留完整语义优化并移除原生插桩。收尾版固定 CPU 0 为 293.761 s，完整 40.95 GB 图 hash 与 6,007 条诊断对照通过；81/81 CTest、65/65 workflow 和指定 Make 门禁通过。完整 FIRRTL→C++ 20 分钟目标留待后续整机工作 |
| F13 | 层次展平、GRH 化简与 core 数据搬运优化 | 已完成（2026-11-02）；五项实现及正确性门禁通过。后续完整默认 40 分钟试跑推进至后端 simplify，仍无 C++；flatten 381.999 s，普通 simplify 首轮 603.358 s，详见 F13-grh-performance-plan.md |
| F14 | GSIM FIRRTL→C++ 性能基线 | 已完成（2026-11-02）；`default-xiangshan` 直接生成 244 个 C++ 文件，外层墙钟 778.590 s（12 分 58.6 秒）；详见 F14-gsim-performance.md |
| F11 | 前端/node CSE/分图性能消融、默认策略和正式文档 | 待实施；依赖 F12、F13、F15、F16 |
| F15 | GrhSIM 化简诊断与 dirty 调度、node key/cache、并行 FIRRTL lowering | 核心实现完成；ingest 1/2/10T 与展平 perf 已记录，完整 FIRRTL→C++ A/B 待测 |
| F16 | ingest→hier-flatten 分配器、Operation 快照和字符串查询修复 | 已完成（2026-11-03）；三轮中位数 513.804→308.525 s，完整图/诊断及最终 perf 通过；F16.3 额外提速未证实，见实施结果 |
| F17 | ingest→hier-flatten 结构性提速：单一 SoA core 存储、列块拼接 flatten、单遍模块流水 | 已完成（2026-11-04）；F17.1/2/3 代码、81/81 CTest、Python/workflow、oracle、完整图 identity 与 roundtrip 全部通过；最终 fused 约 195.45 s、峰值 RSS 约 67.2 GiB，≤50/10/60 s 与热点 ≤25% 预算按实测未达 |
| F18 | ingest→hier-flatten 单位成本：SemanticTree 来源模型、内部名延迟生成、flatten 真批量化、Rob 并行可行性结论 | 已完成（2026-11-05）；三轮 formal 中位数 70.64 s、flatten 19.60 s，达到 ≤75 s 目标；F18.4 不做模块内并行，见 F18-ingest-flatten-unit-cost-plan.md |
| F19 | 自包含 SemanticTree 底层改造与统一 JSON 导入导出 | 功能与性能达标；生产默认省略 def/users/loc，实测体积减少 65.54%，调试时可显式开启，见 F19-semantic-tree-json-plan.md |
| F20 | ingest→flatten 与 GSIM AST2Graph 对齐实验 | 已完成（2026-11-06）；普通寄存器、memory、地址 pipeline、写口、false loop 和 Node DAG 按既定口径验收，见 F20-gsim-init-alignment-plan.md §3.13 |
| F21 | comb-loop-elim 后静态数组拆分、独立 DCE 与 SemanticTree 回收 | 原验收完成；2026-11-08 完成拆分闭环复核。split 后 4,832/4,832 状态族、58,255 个元素与 GSIM 全对齐；post-DCE 为 18,242,935 op，GrhSIM 净多删 14,841 个共同 K，但仍有 332/16 个状态元素双向差异。三轮 split+DCE 中位数 102.900 s（GSIM 84.656 s），共同存活 DAG 精确率 88.1968%、召回率 91.9049%；4,737,527 个存活并集 Node 上，GrhSIM/GSIM 总边为 6,858,586/6,880,937；ROB 的 113,226 条 GrhSIM 独有边已逐条归因，未见 DCE 漏删活跃依赖的证据；全部 1,715,271 条不重合边已按形成原因分类闭合；全部 array-typed value 已对比，post-DCE 为 GrhSIM/GSIM 128,636/7,858 条，81 个形状差异均已解释。无新增整机动态等价证明，见 F21-dead-code-elim-plan.md §15–16 |
| F22 | GSIM ExprOpt/UsedBits 独立 pass | 已完成；DCE 保持外部可见，F22 不调用 simplify；XiangShan 全图单轮 17.371 s（ExprOpt 2.059 s、UsedBits 15.312 s），总位宽下降 1.87%，operation/value 行未被删除，详见 F22-expr-opt-used-bits.md |
| F23.1 | GSIM SplitNodes 的 GRH 前置安全子集 | 已完成 `split-nodes` 独立 pass；接在 `used-bits` 后、显式第二次 DCE 前；当前覆盖无符号 scalar 纯表达式的静态位段，寄存器/数组/有符号/算术节点留待后续步骤 |
| [F23.2](F23-constant-analysis.md) | GSIM ConstantAnalysis 的 GRH 前置独立 pass | 已完成 `constant-analysis`；接在 SplitNodes 后的显式 DCE 之后，按拓扑顺序折叠可证明常量的纯逻辑操作；不执行 DCE 或 simplify |
| [F23.3](F23-alias-pattern-common.md) | GSIM AliasAnalysis、PatternDetect、CommonExpr 的 GRH 前置独立 pass | 已完成 `alias-analysis → pattern-detect → common-expr`；三者均不执行 DCE，最后由流程中的显式 DCE 回收别名、模式中间值和重复表达式 |
| [F23.3](F23-alias-pattern-common.md) | GSIM AliasAnalysis、PatternDetect、CommonExpr 的 GRH 前置独立 pass | 已完成；接在 ConstantAnalysis 后，三者均不执行 DCE，最后由流程显式 DCE；默认不把 `declaredSymbols` 作为保活根 |
| [F24](F24-xs-firrtl-grhsim.md) / [正确性提交](F24-correctness-checkpoint.md) | XiangShan 全图 FIRRTL → GrhSIM canonical 联调、CoreMark 100k、difftest 与分图门禁 | 已完成；22阶段、生成/完整编译预算、activation及100k NEMU/231568条精确提交通过；用户将性能移出本阶段完成门，旧工具和临时产物已清理 |
| [F25](F25-simulation-performance.md) | 保留 GrhSIM 模型能力，对齐 GSIM 全图 CoreMark 100k 仿真性能 | 按用户“做完v14就先停一下”要求暂停；v14本轮完整身份/资源/正确性/profile验收链PASS，新的主性能观测quiet143.02s wall/142.98s user、独立profile149.85/149.73s；231568 commits字段/顺序/周期/导出字节一致，122runtime/9CTest/9effects、selected122/generated206/extra84及13串行330s/128GiB/swap0/omit服务通过，原最终审计status=pass/failures=[]。主/独立对账14809samples/770023179677period/lost0及8942 symbol+DSO闭合；NS+其dispatch估算47.371771s、writer78.181119s，混合general dispatch另计1.100926s、不含在NS，正式NS/GSIM报告已展示并显式record。真实安装/230controls、原始raw22stage生成773.223699471s与fresh完整编译263.774657780s均通过；实际1134batches/34groups覆盖1064/max5events/scalar265397保持，不能套旧44组/1019的机器样本包络。历史v13原主155.55s/user155.51s、单B同期149.95s、旧suite库存FAIL/补充118runtime与原最终审计PASS均保留，v12仍拒绝；原v9→v13→v9 157.48→149.95→157.58s只是single-B诊断。可选v13→v14→v13诊断仅部分准备，准备/review已中断，未授权或执行paired freeze/run、未验收；单次v14观测不证明稳定收益，GSIM端点/组件分母不同，不声明严格parity，F25仍远未完成；[新证据与限制](F25-simulation-performance.md#v14完整-writer-指令调查与调用端-fresh-fire-分组) |
| [F26](F26-native-semantic-bindings.md) | 历史 SemanticTree 来源与 op 归属覆盖 | F28 前模型的冻结记录（2026-11-12）：核验到 comb-loop-elim，旧来源对应率99.940245%、op owner覆盖99.945505%；旧离线脚本及入口已退役，不能作为新Node对齐结论 |
| [F27](F27-node-evolution.md) | 历史来源模型的原生演化与重放 | 历史全量重放／比较完成：79,279,752个after、2,321,461条事件，联合通过仍为0；旧离线工作流已退役，原生trace设施保留；F28新树的后续pass尚待迁移 |
| [F28](F28-semantic-tree-refactor-plan.md) | SemanticTree 重构：内部路径＋唯一具名 Node 叶子及 op 集合，先接通 ingest→flatten | 首阶段完成（2026-11-13）；正常生产链及 v5 已迁移，原生22/22、比较器20/20；整机库存／差异清单完成，不等于全部行为对齐 |
| [F29](F29-node-changes.md) | 统一 Node 编辑、comb/split 迁移与公共交换格式 | 双端原生五文件全图导出、各侧独立重放、GRH阶段连续性及静态对比完成；GRH after 唯一同名候选99.523%，44,183个未匹配已归类；跨端演化/功能等价未证明 |
| [F30](F30-array-update.md) | 多维、单次到多次组合数组更新 op 与 ingest→split-static-array | 新 op/主流程已实现，对齐继续（2026-11-14）；双端生产 split 命名修复及完整香山核验通过：原始 Node 保名，新成员避让活跃/待生成/本 pass 退休名字，5 例已知身份误配消除，208 个公共路径重名 Node 降为 0。GRH/GSIM 后态仍为 9,328,200 / 9,635,014 Node，唯一名称候选 9,298,160（占 GRH 99.67796574%），缺项 30,040 / 336,854。专项 27/27、命名检查器 10/10、双端原生重放与开关 trace 回归通过；本轮完整 trace 诊断 comb＋split 52.168 s。v11 旧名称映射下连接差 885,376 / 960,642、GRH 来源歧义 518,889 保留为基线，当前映射连接差未重算，跨端演化/功能等价未证明。用户已接受 v11 性能（no-trace/trace 中位数 48.314 / 53.399 s，旧自动门失败保留），GSIM 派生硬上限仍 91.808 s；本轮未重做正式性能验收，后端仿真性能未验收 |
| [F31](F31-dce-alignment-plan.md) | F28 新树上的独立 DCE、Node 身份回收及 GSIM 对照 | **已完成（2026-11-16，按用户要求以 v51 收尾）**；DCE 后 GRH 5,635,937 个 Node 中，5,617,898 个在 GSIM DCE 后有唯一同名对应，最终占比 **99.67992900%**。未配对 18,039 项作为已知差异冻结；13/13 原生及 snapshot API 回归通过，完整最终库存保留，旧中间数据/一次性工具已清理；未启 trace、未做 trace 校验，不宣称整机功能等价 |
| [F32](F32-post-dce-pass-alignment-plan.md) | 第一次 DCE（不含）到第二次 DCE（含）的 SemanticNode、组合数组更新与 GSIM 对齐 | **2026-11-18按用户初步接受当前结果与性能收尾**；保留v31，联合20/20通过，停止性能优化。P4唯一同名率99.62505091%；第二DCE删除GRH21,717 / GSIM121,487，差额99,770未逐项归因。严格全图语义及正式性能门未通过；U1/U2/U4未批准未应用，U3四态不属二值行为门。最终记录见§9.36 |
| [F33](F33-constant-analysis-dce-alignment-plan.md) | 第二次 DCE（不含）至第三次 DCE（含）的 ConstantAnalysis 与新 Node、组合数组更新对齐 | **香山首轮全图对照和正式性能采样已完成**。GRH Q2 共 4,616,189 个 Node，99.5743% 有唯一 GSIM 同名候选。第三次 DCE 和连续窗口通过正式门，ConstantAnalysis 超出 0.956 秒。逐项功能归因与最终验收待完成。 |
| [F34](F34-post-third-dce-alignment-plan.md) | AliasAnalysis、PatternDetect、CommonExpr 与第四次 DCE 对齐 | 历史版本的香山五界采集及功能守卫已通过。§8 按 R0 右值根签名追踪前缀差异，并按 GSIM 判定重写 AliasAnalysis。当前 R1 唯一同名率验收门为 99.6%，同时检查双向退役差异。 |
| [F35](F35-fourth-dce-alignment-plan.md) | 第四次 DCE 后的全图 Node 对齐 | 按用户要求收尾。第十四轮全图同名率 99.39027%，剩余 15,328 个差异，99.50% 目标暂停。 |
| [F36](F36-state-port-alignment-plan.md) | 第四次 DCE 后的状态与读写访问对齐 | 145,007 / 145,103 个配对状态读写一致，写侧差异 0，读侧差异 96，未配对 1,997。 |
| [F39](F39-compute-partition-alignment-plan.md) | Compute 超图结构对齐 | 第七轮将跨三个 replay lane 的 115 成员组改为 40、37、37 三组。同一改写拆开 LoadQueueRAR 的三个 `matchMask` 组。候选归档，工作树恢复第六轮。第七轮候选的香山 CoreMark 50k 可读版关闭计数和 PGO 测得 62.691 秒，GSIM 非 PGO 版为 20.759 秒。每轮逐步记录，满 1 小时检查并加速，满 2 小时硬截止。 |
| [F40](F40-generated-cpp-performance-review.md) | 生成 C++ 的性能差距复盘与影子分区 Commit | 影子分区及 4.3 到 4.6 的发射改动已接入。全开版香山 CoreMark 50k 通过 NEMU difftest，耗时 128.856 秒，F39 同机复跑为 68.154 秒。单项对照中关闭 SuperNode 内联为 81.010 秒。全开的 writer body 次数较 F39 下降 78.0%。[实现与复测记录](F40-generated-cpp-performance-review.md#712-实现与-coremark-50k-复测) |
| [F41](F41-branch-optimization-plan.md) | 仿真运行时性能 | 按用户要求在第 16 轮收尾，保留完整 Commit 脏位提示作为性能对照。两侧关闭 PGO 的香山 CoreMark 50k 同批复测中，GRHSIM 容量 64 平均 34.36 秒，GSIM 容量 15 平均 21.31 秒，退休分支为 8.409G 对 4.470G。 |
| [F42](F42-single-clock-simulation-plan.md) | GRHSIM 单时钟简化仿真模型 | 最终版通过香山 CoreMark 50k NEMU 复验，提交和 UART 与 GSIM 一致，结束 TrapEvent 快照差一拍和一条指令。三轮无 PGO 平均 43.78 秒，F41 为 34.16 秒，GSIM 为 20.92 秒。从原始 FIRRTL 生成尚未达到默认预算。 |
| [F43](F43-single-clock-performance.md) | 单周期模型运行性能 | 第 6 轮将可合并的写口和局部计算保留在同一个 `$NEXT` Compute Node，系统任务随超节点活动执行。容量 15 的组合构建较第 5 轮快 3.40%，与 GSIM 直接配对为 32.550 秒对 20.715 秒。 |
| [F44](F44-single-clock-graph-structure-plan.md) | 单时钟模型分图前后的双端图结构对照 | P0 全路径同名命中 99.3897%。容量 21 的入口较 P0 净增 59,340 个 Compute Node，状态写节点是最大增量来源。F43 第 6 轮容量 15 的 Compute 超节点从 102,768 降至 89,913。双端 P1 配对待完成。 |
| [F45](F45-semantic-node-cycles.md) | 从 ingest 开始对齐 SemanticNode 依赖边，末次 DCE 验收目标 99% | Ingest 基线为 96.30518%，有 471,418 条 GRH 单侧边。第 3 轮末次 DCE 复测为 92.18607%。 |
| [F46](F46-single-clock-partition-alignment-plan.md) | 同容量下缩小最终超节点总数和跨超节点数据边总数与 GSIM 的差距 | 第 13 轮作为默认配置，修复了代表 ROB 槽位的条件分组并以 CoreMark 50k 配对测得比第 12 轮快 3.02%。第 12 轮保留为较接近 GSIM 分图总量的对照。 |
| [F47](F47-perf-counter-analysis.md) | 从硬件计数器定位双端仿真速度差距 | 首轮对照完成。CoreMark 50k 的 GRH/GSIM 用户态周期比为 1.68×，退休指令比与 CPI 比均约为 1.30×。 |
| [F48](F48-single-clock-performance-iteration-plan.md) | 单周期 GRH 仿真性能迭代，目标是 CoreMark 50k 同批达到 GSIM 的 1.2 倍速度 | **R21 后暂停做回顾（2026-12-03，阶段 C）**。前沿 R21 为 93.20 G 周期，GSIM 102.18 G，周期比 0.912，墙钟比 0.925；目标 0.833。起点 133.04 G。已接受 R07、R09、R13a、R15、R16、R18、R21；有效方法及解释见文档第 13 节。 |
| [F49](F49-complete-model-performance-iteration-plan.md) | 单周期模型与完整模型（通用事件路线，FIRRTL + 外部 SV）同步性能迭代，三方（含 GSIM）从同一份 `SimTop.fir` 出发，以同批 GSIM 墙钟为参照：单周期须超过 GSIM，完整模型接近 GSIM | **R00e 已完成，R01 尚未开始。** Ryzen 9 9950X 的 R00e-b 起始基线按墙钟均值为 S = 1.253、C = 3.375。P7 为完整模型前沿。[R00e-b 报告](../../ptmp/firrtl-ingest/F49/rounds/R00e/codex/b/report.md) |
| [F50](F50-event-model-upgrade-plan.md) | GRHSIM 事件模型升级：写口并入 Compute 就地写并受事件门（event-gate）控制，`p_nba` 发布被推迟的写入，副作用调用保持 Verilog 的执行次数 | **F50.0–F50.5 已完成。** FIRRTL XiangShan CoreMark 50k 正确性通过，旧 event 影子 Commit 路线已清理。F50 默认配置平均墙钟较同批 P7 增加 34.42%，C 从 3.243 增至 4.359，F49 性能判定为 `reject`。[实施记录](F50-event-model-upgrade-plan.md#11-实施记录) |
| [F51](F51-complete-model-surpass-gsim-plan.md) | GRHSIM 完整模型性能迭代，从输入、pass、分图调度、代码生成各角度减少指令并提高 IPC，目标是 CoreMark 50k 同批墙钟超过 GSIM（C ≤ 0.98） | **2026-12-03 文档框架已建立，R00 尚未开始。** 起点为 F50 默认配置，C = 4.359。每轮硬截止 70 分钟，轮后立即复盘并写入方法库。 |
| [F52](F52-dynamic-operation-counts.md) | 香山 CoreMark 50k 的 GSIM、GRHSIM 单周期和事件模型动态 ENode / op 计数 | 三版诊断计数已复现。跨引擎计数口径尚未对齐，撤回首轮相对差额。 |
| [F53](F53-event-static-instruction-plan.md) | 从 F51 R18 优化 GRHSIM-event 仿真性能，静态机器指令数须 ≤ GSIM 的 1.10 倍 | 前沿 R10 的 `.text` 较 F51 R18 缩小 11.50%，静态指令 11,704,621 条（GSIM 的 1.1954 倍）。R04 对 F51 R18 的同批墙钟下降 3.60%。R10 对 R07 的两批合计墙钟下降 0.71%，在标定波动内。 |
| [F54](F54-event-three-stage-methodology.md) | GRHSIM-event 编译流程的三阶段方法论：以分图为界，每个阶段配一个性能代理模型（初始形式为 op 成本 `C_op`、跨超节点边数 `E`、每 op 指令数 `I_op`），模型由图结构等信息直接导出，指导优化并预测仿真性能 | **2026-12-05 建立。** 三个代理模型均为初始假设，尚未标定和回测。流水线自成体系，pass 统一命名 `grhsim-stageN-xxx`，不修改也不复用现有 pass，要求多线程并行且生成时间不慢于 GSIM；pass 骨架已列出，尚未实现。SemanticNode 在事件路线降为来源标注，单周期路线保持与 GSIM 对齐作为参照。 |
| [F55](F55-event-model-and-pass-tuning.md) | GRHSIM-event 的模型与规则调优：流水线分为化简、模型、分图（含放大型改写）、发射四段；化简和发射是固定规则，模型只负责指导分图；维护化简、分图、发射三张规则表 | **R50 后收尾（2026-12-08）。** 两轮代码整理和三张规则表（77 条）完成；整机端到端基准为 GSIM 拓扑装箱版的 1.430 倍（difftest 开，R48）。R50 的 P-05 放宽在独立 ROB 上节点数 −17.95%，已提交、默认关；R51 的整机裁决中断，无结论。后续转入 F56。 |
| [F56](F56-rule-guided-partition-alignment.md) | 分图指导模型的画像和预定义模型两种来源统一到同一接口，用预定义模型（按图结构由规则生成指导记录）指导分图，使香山整机的超节点数和跨超节点传值数与 GSIM 默认配置各相差不超过 10%；规则集尽量小，迭代期间只看分图结构指标 | **2026-12-08 规划已审定。** 轮次尚未开始。先做准备阶段（R00–R05：两边整机基线、不少于 6 个模块的微观模型组、诊断工具、预定义来源接入），R06 起迭代。 |
| [F57](F57-simulation-model-revisit.md) | 重新讨论 GRHSIM-event 仿真模型与调度循环本身的问题 | **2026-12-09 持续讨论中。** 已完成现行调度循环基线梳理，并收敛新模型核心定义：事件格 `∅ ⊂ G ⊂ ⊤`、`op_self_event` / `op_user_event` / `sn_event`、`sn_event(Q) ⊆ sn_event(P)` 出边约束、生效通知/reactivate 统一逻辑、单遍拓扑序 1 轮收敛机制，以及顶层输出独立走 `p_output()` 策略；`p_event()` 增量触发与活动字按 `sn_event` 分桶待继续讨论。 |
| [F58](F58-two-layer-partition-plan.md) | 为 F57 实现两层分图，先把运算组成语义 node，再按事件和容量组成超节点。 | **R37 零样本整机配对完成。** 将共享写使能移到叶段调用处，SimTop CoreMark 50k 同批 R36／R37 中位墙钟 160.080／160.160 秒（+0.05%），完整提交与 UART 匹配。继续以 R36 为性能对照。R36 的常量下标折叠相对 R34 的同批收益为 4.19%。[R37 整机报告](../../ptmp/firrtl-ingest/F58/rounds/R37-perf/report.md) · [R36 整机报告](../../ptmp/firrtl-ingest/F58/rounds/R36/report.md) |
| [F59](F59-zero-sample-scheduling.md) | 补全 F57／F58 的零样本事件调度规则。 | **R05 GSIM 字节派发复测完成。** `gsim-byte` 通过整机 Difftest，CoreMark 50k 单次配对为 125.91 秒，`switch` 为 129.85 秒，耗时下降 3.03%。含 Difftest 共三次整机运行。[R05 复测](F59-zero-sample-scheduling.md#86-r05-gsim-字节派发复测) |
| [F60](F60-instruction-count-gap.md) | 量化并迭代缩小 GSIM 与最新 GRHSIM 零样本整机的宿主静态／动态指令和仿真性能差距。 | **已完成（R23/R24 收官）：正式实现香山整机 GRHSIM 静态指令、`.text` 体积、动态退休指令、动态分支失误、宿主周期与墙钟全线低于并击败冻结 GSIM！** `F60-R23`（`wolvrix` `86eeec3`、ELF `37ca0865…`）将 **SimTop `.text` 压至 `46,083,039 B`（`0.9497×` GSIM，`−5.03%`）、静态指令压至 `9,246,403`（`0.9443×` GSIM，`−5.57%` / `−544,960` 条！纯计算指令 `9.094 M` vs GSIM `9.715 M`）、五模块静态合计压至 `1,982,660`（`0.6143×` GSIM，`LogPerfEndpoint` 动态周期较 GSIM 快 `−33.14%`、`ROB` 快 `−9.99%`）；CoreMark 50k 动态退休指令 `68.600 G` vs `79.318 G`（`0.8649×` GSIM，`−13.51%`）、分支失误 `1.719–1.723 G` vs `1.851–1.858 G`（`−7.1% ~ −7.3%`），R23 同批对决 GSIM 快 `−9.69%`，R24 三方同批终验刷出 `22.17 s` / `126.264 G` 周期（CPI `1.841`，较 GSIM 历史最佳 `29.38 s / 167.21 G` 快 `−24.5%`、较起点 `F59-R05` `123.24 s` 提速 `5.56×`）！**[R23/R24 收官记录](F60-instruction-count-gap.md#r24--冻结-gsim-vs-f60-r22-vs-f60-r23-三方同批双-ccd-闲置终验与-f60-收官f60-r23-实测达-2217-s--126264-g-周期cpi-1841动静态指令体积与性能全维度超越-gsim) |
| [F61](F61-2x-gsim-performance.md) | 承接 `F60-R23` 前沿，保持 100% 通用事件语义，继续以大幅削减宿主静态／动态指令为驱动（将 `.text` 压入单 CCD `32 MiB` L3 安全容量内并深挖运行时冗余工作量），调度 Codex 迭代演进冲击香山整机仿真速度达到冻结 `GSIM` 的 **`2.0×`**（同批配对 `<= 0.50×` GSIM 墙钟与周期，且绝对墙钟 `<= 14.69 s`、周期 `<= 83.60 G`）。 | **R12 后按用户要求暂停（当前最佳已接受前沿为 `F61-R11` `wolvrix` `86525d5`；R01 `e1c9657`、R02 `cefbcc3`、R03 `d6e9b4a`、R04 `c19dc1d`、R05 `0a7e036`、R07 `cee9690`、R09 `75a7979`、R11 `86525d5` 已接受；完整 CoreMark 296,749 拍对黄金 Verilator 100% 零差异验证通过）。** **`F61-R11`（`a`，标准 GNU `ld` 默认链接）将整机静态指令压至 `6,486,941`（`0.6625×` GSIM）、`.text` 压至 `30.48 MiB`（`0.6586×` GSIM）、`[eval..last_warm_end]` 热跨度压至 `18.26 MiB`（零冷闭包／外提节点穿插）、五模块静态指令压至 `1,593,966`（`0.4938×` GSIM），并在 `CPU 2` 同批配对全历史最低周期冻结 `GSIM`（`29.37 s / 164.696 G`）中刷出 `14.61 s` 墙钟与 `82.501 G` 周期（分支失误 `655.6 M` = `0.3542×` GSIM、CPI `1.0814` / IPC `0.9247`）：四项 `>= 2.00×` 硬门槛已击穿三项（同批墙钟 `2.0103×` `0.49745× <= 0.500×`、绝对墙钟 `14.61 s <= 14.69 s`、绝对周期 `82.501 G <= 83.60 G`），同批周期达 `1.9963×`（仅差 `152.4 M` 周期 / `0.185%`）**；`R12` 进一步将 CoreMark 50k 动态指令压至 `75.316 G`（`−973.6 M`）、动态分支压至 `4.184 G`（`−121.8 M`）、`LogPerfEndpoint` 周期再降 `−2.35%`，并由逐批反汇编定位移除非快照字节 `__builtin_expect(selected != 0, 0)` 提示会新增 `+6,068` 条批内 `Jcc`（致整机 `15.18 s / 85.760 G`、`1.9671×` GSIM），故归档 `R12` 三阶段补丁并保持 `wolvrix` 于 `F61-R11`（`86525d5`）洁净前沿暂停。[阶段主文档](F61-2x-gsim-performance.md) |
| [F62](F62-coremark-pgo.md) | `kunminghu-v2-sting` 整机，DRAMsim3、完整 CoreMark、双侧 LLVM PGO。 | 9950X 单进程 R11 为 2.022325×。7950X3D 同 CCD 八进程前沿 V146src 为 1.496856×，尚未达到 3×。 |
| [F63](F63-coremark-structure.md) | 沿用 F62 同 CCD 八进程、完整 CoreMark 和双侧 PGO，诊断执行成本并规划全流程迭代。 | D24–D28 和[三项前置条件](F63-coremark-structure.md#f63-前置条件)已完成。GSIM 主线 `4ffac766`。GRHSIM 性能版含按需 FST 和整机快照，关闭采样时 7.40730 对 4.85645 kHz，墙钟比 **1.502704×**。未启动优化迭代。 |
| [F64](F64-xiangshan-sv.md) | 修复香山默认 SV 兼容性，保留 FIRRTL 性能优势。 | 原始 SV 和 FIRRTL 的完整 CoreMark 轨迹均与 Verilator 一致。单线程 PGO 下分别为 5.8764 和 7.6693 kHz，达到同批 GSIM 的 **1.106× 和 1.444×**。新旧版未见明显回退。 |

F08 曾以本地 GSIM `a3ecb26` 的 `commonExpr()` 为依据保留源表达式边界。
当前方案保留 simplify 自由：之后才按提示/MFFC 形成执行 node，再按
node 数形成 SN；迁移及阶段顺序见 [architecture.md](architecture.md) 第 8–10 节。

## 推进记录规则

每阶段开始时核对两仓状态、输入身份及前置阶段；完成后在本表记录状态，并在
[steps.md](steps.md) 对应阶段追加实际提交、Make 命令、结果和证据目录。
未通过退出条件的阶段保持进行中，后续阶段可以做独立准备，不能把缺失语义
包装为已支持。设计变更先同步架构合约，再调整实现和回归。

工作流日志、临时源码和测量数据放在 `ptmp/firrtl-ingest/Fxx/`；CMake 测试
fixture 放在 `wolvrix/tests/ingest/data/`，测试产物沿用
`wolvrix/build/artifacts/`。不提交生成的香山 FIRRTL、SV 或仿真模型。
