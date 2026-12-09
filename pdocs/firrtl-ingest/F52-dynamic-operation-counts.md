# F52 · GSIM 与 GRHSIM 的动态算子计数

**三版诊断计数已复现。跨引擎的同口径动态计数尚未取得。上一版用组合表达式小计得出的 +7.07% 和 +1.34% 已撤回。**

## 1. 输入与仿真窗口

三版使用 F49 冻结的香山 `SimTop.fir`、CoreMark 镜像和 NEMU difftest，运行到 `-C 50000`，计数包含初始化和复位。GSIM 沿用 F49 的默认分图，`grhsim-single-clock` 沿用 F49 冻结检查点，`grhsim-event` 采用 F51 R18 前沿。三个冻结终点的设计周期分别为 49,998、49,997 和 49,996。 [输入身份](../../ptmp/firrtl-ingest/F49/identity.json) · [F51 R18](F51-complete-model-surpass-gsim-plan.md#r18--多余装载存储的根因与分块帧2026-12-04接受)

F49 的三份冻结日志均有 72,349 条提交记录、35 个 UART 观测。GSIM 与单周期模型的提交内容一致。事件模型的 PC 与指令序列也一致，首个写回值差异位于索引 98。计数运行分别与各自的冻结日志核验。 [冻结轨迹对照](../../ptmp/firrtl-ingest/F49/rounds/R00e/codex/b/reference-comparison.json)

## 2. 各模型的计数口径

- **GSIM** 在生成的 C++ 表达式、条件判断和部分读取、赋值位置加计数。报告中的 51,971,889,064 次由 36,331,660,848 次 `OP_*`、12,625,035,299 次寄存器引用、2,128,233,772 次数组读取和 886,959,145 次下一状态赋值相加得到。还记录了 33,726,659,831 次普通赋值、寄存器提交和复位写入。原有 GSIM profiler 的 181,038,685,494 则来自各超节点的触发次数乘其静态 ENode 数。 [GSIM 计数明细](../../ptmp/firrtl-ingest/F52/op-count/gsim/normalized-1.tsv) · [汇总代码](../../ptmp/firrtl-ingest/F52/op-count/gsim/summarize.py)
- **GRHSIM** 在发射的 GRH op 上加计数。单周期的 83,235,694,510 次由 82,437,941,329 次普通 op 和 797,753,181 次启用的 Commit 写口 op 构成。事件版的 78,636,899,568 次由 77,185,421,368 次普通 op、1,451,069,874 次启用的 Compute 写口 op 和 408,326 次 NBA 写口 op 构成。两版普通 op 中的 `grh.assign` 分别为 42,793,492,187 和 35,327,115,546 次，涵盖复制和类型适配。实际触发的任务和 DPI 副作用分别为 415,629 和 378,012 次。 [单周期汇总](../../ptmp/firrtl-ingest/F52/op-count/single-clock/summary-50000-1.json) · [事件汇总](../../ptmp/firrtl-ingest/F52/op-count/event/summary-50000-1.json) · [GRHSIM 插桩](../../wolvrix/lib/emit/grhsim/cpu-st-cpp.cpp#L591)

## 3. 同一类操作的计数边界

**选择与条件更新。** GSIM 可能把条件更新变成语句 `if`，检查条件时记为 `OP_STMT_WHEN`。GRHSIM 的写口自带 enable，检查通过才记写口一次。GSIM 也可以把 mux 展开为位掩码表达式。现有小例的生成代码在每次计算 mux 时同时读取 `state` 和计算 `a ^ b`，两侧计数器均递增。GRHSIM 把分支私有的生产者放进 `if/else` 时，只有选中分支里的生产者递增。这两种代码形态确实做了不同的工作。要统计差多少，需要追踪到同一个源选择及其分支，区分选择本身、两个分支的工作和条件写入。 [GSIM 生成小例](../../ptmp/firrtl-ingest/F52/op-count/gsim/smoke/enode-smoke/CounterSmoke0.cpp#L195) · [GRHSIM 分支发射](../../wolvrix/lib/emit/grhsim/cpu-st-cpp.cpp#L2744) · [GRHSIM 写口计数](../../wolvrix/lib/emit/grhsim/cpu-st-cpp.cpp#L3226)

**位段抽取。** 汇总表曾把 GSIM `OP_BITS_NOSHIFT` 的 253,631,220 次执行归入 GRHSIM `grh.sliceStatic` 所在的类。例如源值的第 7 到第 4 位，前者可以发射为 `x & 0xf0`，保留位的位置，后者把该位段移到结果低位。两者要连同下游的位段拼接或移动一起核对。 [GSIM 掩码发射](../../reference/gsim/src/instsGenerator.cpp#L1233) · [GRHSIM 位段发射](../../wolvrix/lib/emit/grhsim/cpu-st-cpp.cpp#L2320) · [GSIM 计数明细](../../ptmp/firrtl-ingest/F52/op-count/gsim/normalized-1.tsv)

**寄存器读。** GSIM 的 `REF_REG_SRC` 按插桩后的引用求值记。GRHSIM 的 `grh.registerReadPort` 按读口 op 的访问记，后续多个消费者可以复用一次读口的结果。这使两边的状态读总数同时受 IR 表示和生成方式影响。 [GSIM 寄存器引用插桩](../../ptmp/firrtl-ingest/F52/op-count/gsim/source/src/instsGenerator.cpp#L1589) · [GRHSIM op 插桩](../../wolvrix/lib/emit/grhsim/cpu-st-cpp.cpp#L2789)

## 4. 复核

三个诊断构建各运行两次。GSIM 的逐类计数和逐超节点触发次数一致，两个 GRHSIM 的逐点计数逐字节一致。NEMU difftest 均通过，各版均复现自身的冻结轨迹和终点。单周期的 6,926,298 个计数点覆盖 50,101 次模型求值，事件模型的 7,395,619 个计数点覆盖 100,103 次求值。 [GSIM 复跑](../../ptmp/firrtl-ingest/F52/op-count/gsim/normalized-2.tsv) · [单周期正确性](../../ptmp/firrtl-ingest/F52/op-count/single-clock/correctness-1.json) · [事件正确性](../../ptmp/firrtl-ingest/F52/op-count/event/correctness-1.json)

GSIM 的计数标签写入表达式文本，而发射器也用表达式文本做局部化简。GRHSIM 计数选项会改变部分内联和发射策略。事件诊断构建中一个翻译单元遇到 Clang `-O3` 崩溃，同一生成源码改用 `-O1`，其余单元保持 `-O3`。因此这些读数的范围是本次诊断构建。 [GSIM 插桩](../../ptmp/firrtl-ingest/F52/op-count/gsim/instrumentation.patch) · [事件重编记录](../../ptmp/firrtl-ingest/F52/op-count/event/compile-grhsim_SimTop_tu134.o.log)

现有汇总按 opcode 名称聚类。GSIM 的动态文件只记录类别合计和超节点触发次数，缺少每个 ENode 发射位置的标识及独立次数，无法从中还原短路分支的实际执行和跨模型对应关系。 [逐类汇总原件](../../ptmp/firrtl-ingest/F52/op-count/by-class.tsv) · [汇总脚本](../../ptmp/firrtl-ingest/F52/op-count/compare.py)

## 5. 对齐测量所需数据

用相同的设计周期窗口采样。以同一 FIRRTL 来源、操作数角色、位段和控制条件建立对应关系。直接对应的操作逐点记录次数。遇到拆分、融合和消去，记录对应的表达式子图及计算结果，明确哪些计算实际执行、在哪个条件下执行。以配对成功的覆盖量、未配对量和逐类次数报告结果。GSIM 需补发射位置身份与运行计数，GRHSIM 可从现有的 op 级明细起步。用插桩剥离后的源码对照核验计数构建的发射形态。F32 的静态来源与局部等价证据可以用来筛选配对候选。 [F32 静态分析](F32-post-dce-pass-alignment-plan.md#f32-pass-anchor-preservation) · [F47 插桩复核](F47-perf-counter-analysis.md#L48)
