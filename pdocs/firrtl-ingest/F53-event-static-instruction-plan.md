# F53 · 通过减少静态机器指令优化 GRHSIM-event 仿真性能

香山 CoreMark 50k 同批测量中，F51 R18 到 R04 的墙钟由 **61.155 s 降至 58.955 s（−3.60%）**。R07 到当前前沿 R10 的两批合计墙钟为 **64.743 → 64.285 s（−0.71%）**，落在 3.23% 的标定波动内。最近一次 GSIM 同批对照测的是 R08 候选，墙钟为 **59.170 s 对 28.595 s（2.069 倍）**。R08 在测量完成后超过 60 分钟判定截止，以超时失败归档。 [起点配对采样](../../ptmp/firrtl-ingest/F53/rounds/R05/sample.json) · [R10 配对采样](../../ptmp/firrtl-ingest/F53/rounds/R10/sample.json) · [R08 GSIM 对照](../../ptmp/firrtl-ingest/F53/rounds/R08/baseline.json) · [R08 超时记录](../../ptmp/firrtl-ingest/F53/rounds/R08/timeout.json)

已晋升的 R10 相对 F51 R18，ELF 的 `.text` 从 **68.335 MB 降至 60.477 MB（−11.50%）**。整 ELF 静态指令从 13,404,647 降至 **11,704,621 条（−12.68%）**，为冻结 GSIM 的 **1.1954 倍**，距 1.10 倍达成线还差 934,122 条。 [F51 R18 静态基线](../../ptmp/firrtl-ingest/F53/rounds/R00/static.json) · [R10 静态计数](../../ptmp/firrtl-ingest/F53/rounds/R10/static.json)

## CoreMark 50k 仿真性能

用同一份香山设计执行 CoreMark 50k，**完成仿真的墙钟耗时**是运行性能的直接读数。用户态周期、退休指令和取指填充用于定位耗时变化。墙钟和硬件计数均先对同一装载位置取中位数，再对各位置取中位数。

| 同批对照 | 墙钟（秒） | 墙钟比值 | 静态指令比值 | 用户态周期（十亿） | 退休指令（十亿） |
| --- | ---: | ---: | ---: | ---: | ---: |
| F53 R08 · 候选对冻结 GSIM | 59.170 / 28.595 | 2.069× | 1.2108× | 337.33 / 162.73 | 131.184 / 79.318 |
| F53 R05 · R04 对冻结 GSIM | 58.52 / 28.99 | 2.019× | 1.2794× | 333.15 / 164.68 | 130.126 / 79.318 |
| F51 R18 · F53 起点对冻结 GSIM | 59.98 / 28.62 | 2.096× | 1.3690× | 342.08 / 162.88 | 131.008 / 79.318 |

R08 和 R05 的两侧 ELF 哈希均与各自登记一致，各测 3 个独立装载位置和 5 次正式运行。两批的 GSIM 单次墙钟极差分别为均值的 10.35% 和 1.45%，均低于 18% 作废线。R08 与 F51 R18 尚缺直接同批对照。 [R08 同批采样](../../ptmp/firrtl-ingest/F53/rounds/R08/baseline.json) · [R05 同批采样](../../ptmp/firrtl-ingest/F53/rounds/R05/baseline.json) · [F51 R18 同批采样](../../ptmp/firrtl-ingest/F51/rounds/R18/verdict.json)

R05 另取一批直接比较 F51 R18 与 R04。相对 F53 起点，仿真墙钟从 **61.155 s 降至 58.955 s（−3.60%）**，用户态周期从 348.26 降至 335.74 十亿（−3.60%），退休指令从 131.008 降至 130.126 十亿（−0.67%）。静态指令累计减少 877,923 条（−6.55%）。 [R05 起点配对采样](../../ptmp/firrtl-ingest/F53/rounds/R05/sample.json)

下表逐轮记录优化时的独立配对测量。箭头从该轮前沿指向候选，墙钟变化以当轮前沿为分母。

| 轮次 | 静态指令变化（条） | 墙钟（秒） | 墙钟变化 | 用户态周期（十亿） | 退休指令（十亿） | 性能判定与采样 |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| R01 · 减少分块帧 | −50,752 | 65.63 → 66.07 | +0.67% | 374.11 → 376.85 | 131.008 → 130.134 | 墙钟在标定波动内。 [配对采样](../../ptmp/firrtl-ingest/F53/rounds/R01/sample.json) |
| R02 · 系统任务格式字面量 | −242,450 | 62.38 → 62.81 | +0.68% | 355.57 → 358.05 | 130.134 → 130.135 | 墙钟在标定波动内。 [配对采样](../../ptmp/firrtl-ingest/F53/rounds/R02/sample.json) |
| R03 · 共享 `$fatal` 冷路径 | −241,997 | 62.05 → 60.57 | −2.39% | 353.71 → 345.17 | 130.135 → 130.136 | 墙钟在标定波动内。 [配对采样](../../ptmp/firrtl-ingest/F53/rounds/R03/sample.json) |
| R04 · 低频活动字节共享派发 | −342,724 | 60.36 → 59.11 | −2.07% | 343.83 → 336.59 | 130.136 → 130.126 | 墙钟在标定波动内。 [配对采样](../../ptmp/firrtl-ingest/F53/rounds/R04/sample.json) |
| R06 · 扩大共享派发范围 | −71,519 | 59.03 → 57.98 | −1.78% | 336.09 → 330.05 | 130.126 → 130.316 | 墙钟在标定波动内。 [配对采样](../../ptmp/firrtl-ingest/F53/rounds/R06/sample.json) |
| R07 · 共享低频标量提交 | −599,698 | 58.85 → 58.23 | −1.05% | 335.14 → 331.56 | 130.316 → 133.286 | 墙钟在标定波动内，各侧有一个慢装载位置。 [配对采样](../../ptmp/firrtl-ingest/F53/rounds/R07/sample.json) |
| R08 · 共享标量提交定长读写 | −117 | 58.605 → 58.110 | −0.84% | 333.48 → 330.84 | 133.286 → 131.184 | 墙钟在标定波动内，R07 有一个慢装载位置。 [配对采样](../../ptmp/firrtl-ingest/F53/rounds/R08/sample.json) |
| R09 · 扩大共享标量写入覆盖 | −88,096 | 58.965 → 61.088 | +3.60% | 335.78 → 348.14 | 133.286 → 132.603 | 两批合计每侧 6 个装载位置，墙钟和周期均超过回退线。 [配对采样](../../ptmp/firrtl-ingest/F53/rounds/R09/sample.json) |
| R10 · 共享可中断活动字节派发 | −150,886 | 64.743 → 64.285 | −0.71% | 369.24 → 366.66 | 133.286 → 133.274 | 两批各有慢装载位置，合并后的墙钟和周期在标定波动内。 [配对采样](../../ptmp/firrtl-ingest/F53/rounds/R10/sample.json) |

## 1. 目标与起点

目标是缩短香山 `grhsim-event` 完成 CoreMark 50k 的仿真耗时。迭代以减少最终链接的 CPU 模拟器 ELF 中的静态机器指令为着力点，**静态达成线为 GRHSIM-event 的指令数 ≤ GSIM 的 1.10 倍**。各轮记录实际耗时，以同批前沿为性能回退基线。GSIM 沿用 F49 冻结的默认构建。GRHSIM-event 起点为 F51 R18 已晋升的构建及其检查点。 [F51 R18](F51-complete-model-surpass-gsim-plan.md#r18--多余装载存储的根因与分块帧2026-12-04接受) · [F49 GSIM 构建身份](../../ptmp/firrtl-ingest/F49/gsim/build-identity.json)

R00 用 GNU objdump 2.42 核验两份冻结 ELF。R18 有 **13,404,647** 条静态指令，GSIM 有 **9,791,363** 条，起始比值为 **1.3690×**。达成线对应 **10,770,499** 条，R18 还需减少 **2,634,148** 条（19.65%）。F51 R18 当时的 CoreMark 50k 同批墙钟中位数为 59.98 s 对 28.62 s。 [R00 静态计数](../../ptmp/firrtl-ingest/F53/rounds/R00/static.json) · [R18 判定记录](../../ptmp/firrtl-ingest/F51/rounds/R18/verdict.json)

## 2. 主指标与归因

| 指标 | 口径 | 用途 |
| --- | --- | --- |
| 静态指令数 `I` | 最终模拟器 ELF 的已分配可执行节（`SHF_ALLOC` 和 `SHF_EXECINSTR`）。按节和指令起始地址去重，每条指令计一次，含可解码的对齐 NOP、冷路径和静态链接代码。经核实的节内数据按其实际字节区间登记 | 逐轮主判定和最终验收 |
| 静态指令比值 `I_event / I_gsim` | 两侧用同一反汇编器版本和计数规则。门槛用整数比较 `10 * I_event <= 11 * I_gsim` | 判定是否达成 |
| 代码与来源 | 按节和机器码范围统计指令数及字节数，归因到生成模型、调度、状态读写、运行时辅助代码和测试台。通过链接映射、符号或行表取证，归属不明的区间保留原始地址和计数 | 决定下一轮优先级 |
| CoreMark 50k 读数 | 墙钟、用户态周期、退休指令和取指事件。墙钟沿用 F51 的装载位置采样，同批前沿和候选成对比较 | 验证仿真收益，识别运行时回退 |

初测运行 `LC_ALL=C objdump -d -w -z <emu>`，反汇编字节数与 ELF 可执行节总字节数一致，未见解码异常。R00 对 `.text`、`.init`、`.fini`、`.plt` 等节逐一核验，记录指令、填充、已确认的嵌入数据和未解析区间。符号区间用于归因。遇到不明区间，先核实 ELF 与反汇编证据再发布达成判定。分别记录 NOP 数、各节字节数和退休指令数。F49 的 NEMU 共享库用于 difftest，计算范围以模拟器 ELF 为准。冻结测试台和链接范围，避免通过把模型代码移出计数范围改变结果。 [F51 ELF 归因脚本](../../scripts/f51/measure_r09b_inventory.py) · [F51 指令形态分析](../../scripts/f51/measure_r17_shapes.py)

两侧基准登记 ELF、输入、检查点、工具链和构建参数的身份。候选用同一份冻结的 `SimTop.fir`、模型配置和仿真负载作对照。编译参数本身是实验变量时，任务书写明实际改动，并记录静态指令的净变化和运行时影响。 [F49 输入身份](../../ptmp/firrtl-ingest/F49/identity.json)

## 3. 每轮 60 分钟硬截止

**每轮总共 3,600 秒。** 从 Codex 协调者开始本轮定题计时，包含编码、构建、等待资源、重试、结果校验、判定和复盘。服务中断和环境故障计入墙钟时间。到点时凡缺少完整结论和必要证据的轮次，一律记超时失败，立即开启下一轮。失败候选不得晋升，已有日志和补丁留档供下一轮定题。

| 用时区间 | 默认交付 |
| --- | --- |
| 00:00–05:00 | 从上轮复盘和当前前沿中选假设，给出预计节省的指令、验证方法、变体和最晚构建开始时间 |
| 05:00–20:00 | 隔离实现，跑定向测试或代表性翻译单元，检查生成形态和负对照 |
| 20:00–42:00 | 重放检查点或重新生成，构建最终 ELF，统计静态指令及分项变化 |
| 42:00–54:00 | 验证整机正确性，执行已选候选的配对性能测量 |
| 54:00–60:00 | 写判定、复盘和下一轮排序，接受时登记新前沿 |

阶段预算根据实际关键路径调整，总截止保持 3,600 秒。每个子任务继承同一个截止时间。余量不足时，提前收敛变体或结束本轮，保留已有证据。R00 实现独立看门狗，使用单调时钟追踪实际耗时，记录本轮 Make 进程组和 Codex 任务句柄。到点终止本轮仍在进行的工作，拒绝迟到的结果和晋升请求。记录超时所在阶段和已落盘证据，下一轮从最后一次有效晋升开始。R00 用缩短时限的自测验证等待、构建子进程和迟到判定三条超时路径。 [F51 计时实现](../../scripts/f51/timing.py) · [F51 R02 超时复盘](F51-complete-model-surpass-gsim-plan.md#r02--事件门上提到活动字2026-12-04超时用时-7700)

## 4. Codex 协作、构建与判定

- **协调者和实施者均使用 Codex。** 主会话负责取证、定题、分配时间和资源、审查补丁、判定、晋升、记录及启动下一轮。可以并行委派互不冲突的代码切片、源码阅读或二进制归因。候选隔离在各自工作目录，协调者统一串行调度整机重生成和正式性能采样。子任务的返回时间计入本轮预算。
- **复用 F51 构建路径。** 发射器候选优先重放冻结检查点，变更涉及变换或分图时从对应检查点或原始输入重放。沿用 F51 `candidate`、`regen` 所调用的构建与检查流程，F53 独立保存前沿和实验判定。构建、安装和测试都由 Makefile 目标执行。日志与临时产物放在 `ptmp/firrtl-ingest/F53/`。 [F51 构建目标](../../scripts/f51/build.mk) · [F51 候选生命周期](../../scripts/f51/builds.py)
- **功能判定。** 沿用 F51 的事件模型语义范围及 CoreMark 50k NEMU difftest，候选逐条复现事件模型自身冻结的提交、UART 与终点。触及调度、事件、时钟和复位的轮次走 F50 逐次求值差分。主线集成前跑 `make test_wolvrix`，轮内的验证范围由任务书根据改动列明。 [F51 正确性口径](F51-complete-model-surpass-gsim-plan.md#3-约束) · [F50 逐次求值差分](../../scripts/f50/semantics.mk)
- **候选晋升。** 完整链接产物的静态指令数须低于同口径的当前前沿，且通过正确性验证。运行速度采用同批对照，按 R00 记录的前沿自比较波动判定回退。静态减少且性能改善或在波动范围内可晋升，复现的性能回退则撤下候选。临界读数可用本轮余量补测。结论未闭合时保留当前前沿。提前锁定产物与证据摘要，由协调者完成前沿更新。
- **最终复验。** 候选首次满足 1.10 倍的要求时，单开一轮，从原始输入用接受的配置重新生成、编译、核验正确性，并用同一冻结 GSIM ELF 复算静态指令比值。用 CoreMark 50k 同批对照复测重建产物相对 F51 R18 的墙钟变化及相对冻结 GSIM 的墙钟比值，同时报告周期和退休指令。最终复验同样受 3,600 秒截止约束。

## 5. 初始搜索顺序

先用 R00 的实测指令数给 F51 的字节归因重新定量。F51 的采样和外推用于提出假设，整机 ELF 的静态指令变化负责验证。每轮优先拆一个机制，样本选取覆盖大函数、热路径和能检验假设的反例。仅对通过样本和定向检查的优先候选做整机测量。 [F51 R15s](F51-complete-model-surpass-gsim-plan.md#r15s--r14-前沿的静态对账2026-12-04测量轮) · [F51 R17](F51-complete-model-surpass-gsim-plan.md#r17--a-类归因与多余掩码2026-12-04静态接受用时-5756)

| 初始方向 | 核对与试验 |
| --- | --- |
| 跨超节点重复装载 | 统计同一边界值或状态在不同函数中的首次装载。从高重复且满足活动与排序约束的区域入手，核对合并或复用后减少的装载以及增加的守卫和扇出处理 |
| 分块帧与编译关键路径 | 对照 R18 的剩余分块函数，追踪跨块活跃值、帧读写和调用指令。用小样本比较选择性切分和翻译单元装箱，按净节省和最慢翻译单元耗时选候选 |
| 状态提交与读者激活 | 统计变化检测、发布和活动位置位的重复机器码。先核对可共享的连续区域，测量代码共享额外引入的分支与访存 |
| 大块重复生成代码 | 从整机指令归因找可用数据表或共用例程表达的结构。先在代表性翻译单元验证静态收益，再检查热路径运行代价 |

F51 R15 的守卫点减少与二进制增大同时发生，R05 的 `-Os` 减小了 `.text` 却增加了执行周期。这两类方法只有在新的证据能说明净指令收益及运行代价时才重新入队。R18 的帧开销是已验证线索，边界值和状态重复装载的规模仍需用新口径量化。 [F51 R05](F51-complete-model-surpass-gsim-plan.md#r05--编译配置的代码密度2026-12-04丢弃用时-4700) · [F51 R15](F51-complete-model-surpass-gsim-plan.md#r15--数组写口折叠与按使能分图2026-12-04丢弃) · [F51 R18](F51-complete-model-surpass-gsim-plan.md#r18--多余装载存储的根因与分块帧2026-12-04接受)

每轮按可消除指令量、影响范围、运行时代价、证据可信度及验证所需时间重排候选。实测与预期不符时，核对具体机器码范围或流程环节，并记录仍待验证的原因。初始规则是连续两轮未晋升后，用下一轮重新归因。若主要损失来自生成、构建或等锁，下一轮改查耗时关键路径，并据实际耗时调整样本范围和阶段预算。Codex 可修订方向、搜索方式和筛选规则，修订需写明证据与生效轮次。60 分钟截止始终按第 3 节执行。

## 6. 轮次记录

每轮证据保存在 `ptmp/firrtl-ingest/F53/rounds/RNN/`。任务书记录前沿与假设、预计指令变化、负责的 Codex 任务和回归范围。执行记录保留 Make 目标、阶段起止、输入与 ELF 摘要、前后反汇编差异、正确性报告和性能样本。复盘记下实际与预期的差额、证据支持的原因、最慢环节，以及下一轮据此新增、调整或撤下的候选。超时记录由看门狗落盘，包含截止时的阶段和最后一项有效证据。

| 轮次 | 任务 | 静态指令变化与比值 | 仿真性能 | 用时与判定 | 证据 |
| --- | --- | --- | --- | --- | --- |
| R00 | 冻结 F51 R18 与 F49 GSIM，建立静态计数与硬截止 | 13,404,647 对 9,791,363，1.3690× | 本机 GSIM 两批作废，采用 F51 R18 历史参考。R18 自比较墙钟 3.23%、周期 0.85% | 43:22，基线已登记 | [判定](../../ptmp/firrtl-ingest/F53/rounds/R00/verdict.json) · [静态计数](../../ptmp/firrtl-ingest/F53/rounds/R00/static.json) · [自比较](../../ptmp/firrtl-ingest/F53/rounds/R00/calibrate.json) |
| R01 | 独立事件超节点分块预算由 4,096 提到 8,192 行 | −50,752，降至 13,353,895 条，1.3638× | 65.63 → 66.07 s，墙钟 +0.67%，周期 +0.73%，均在标定波动内 | 31:29，晋升 | [判定](../../ptmp/firrtl-ingest/F53/rounds/R01/verdict.json) · [静态计数](../../ptmp/firrtl-ingest/F53/rounds/R01/static.json) · [配对采样](../../ptmp/firrtl-ingest/F53/rounds/R01/sample.json) |
| R02 | 将仅供 `$fatal` 和 `$fwrite` 首个格式实参使用的常量发射为字面量 | −242,450，降至 13,111,445 条，1.3391× | 62.38 → 62.81 s，墙钟 +0.68%，周期 +0.70%，均在标定波动内 | 34:35，晋升 | [判定](../../ptmp/firrtl-ingest/F53/rounds/R02/verdict.json) · [静态计数](../../ptmp/firrtl-ingest/F53/rounds/R02/static.json) · [配对采样](../../ptmp/firrtl-ingest/F53/rounds/R02/sample.json) |
| R03 | 共享仅有常量退出码和字面格式的 `$fatal` 冷路径 | −241,997，降至 12,869,448 条，1.3144× | 62.05 → 60.57 s，墙钟 −2.39%，用户态周期对称变化 −2.44% | 28:42，晋升 | [判定](../../ptmp/firrtl-ingest/F53/rounds/R03/verdict.json) · [静态计数](../../ptmp/firrtl-ingest/F53/rounds/R03/static.json) · [配对采样](../../ptmp/firrtl-ingest/F53/rounds/R03/sample.json) |
| R04 | 低频活动字节共享派发 | −342,724，降至 12,526,724 条，1.2794× | 60.36 → 59.11 s，墙钟 −2.07%，用户态周期对称变化 −2.13% | 50:08，晋升 | [判定](../../ptmp/firrtl-ingest/F53/rounds/R04/verdict.json) · [静态计数](../../ptmp/firrtl-ingest/F53/rounds/R04/static.json) · [配对采样](../../ptmp/firrtl-ingest/F53/rounds/R04/sample.json) |
| R05 | 当前前沿与冻结 GSIM、F53 起点的两组同批性能对照 | R04 为 12,526,724 条，1.2794× | R04 用时为 GSIM 的 2.019×，较 F51 R18 起点少 3.60% | 24:15，测量完成 | [判定](../../ptmp/firrtl-ingest/F53/rounds/R05/verdict.json) · [GSIM 对照](../../ptmp/firrtl-ingest/F53/rounds/R05/baseline.json) · [起点对照](../../ptmp/firrtl-ingest/F53/rounds/R05/sample.json) |
| R06 | 共享派发的历史执行上限从每字节 5,000 提到 20,000 | −71,519，降至 12,455,205 条，1.2721× | 59.03 → 57.98 s，墙钟 −1.78%，退休指令 +0.15% | 24:41，晋升 | [判定](../../ptmp/firrtl-ingest/F53/rounds/R06/verdict.json) · [静态计数](../../ptmp/firrtl-ingest/F53/rounds/R06/static.json) · [配对采样](../../ptmp/firrtl-ingest/F53/rounds/R06/sample.json) |
| R07 | 共享低频 Write 节点的标量比较、提交和通知 | −599,698，降至 11,855,507 条，1.2108× | 58.85 → 58.23 s，墙钟 −1.05%，退休指令 +2.28% | 39:56，晋升 | [判定](../../ptmp/firrtl-ingest/F53/rounds/R07/verdict.json) · [静态计数](../../ptmp/firrtl-ingest/F53/rounds/R07/static.json) · [配对采样](../../ptmp/firrtl-ingest/F53/rounds/R07/sample.json) |
| R08 | 共享标量提交定长读写 | 候选净减 117 条至 11,855,390 条，1.2108× | 对 R07 为 58.605 → 58.110 s（−0.84%），对 GSIM 为 59.170 / 28.595 s（2.069×） | 60:00，判定超时失败 | [超时记录](../../ptmp/firrtl-ingest/F53/rounds/R08/timeout.json) · [静态计数](../../ptmp/firrtl-ingest/F53/rounds/R08/static.json) · [配对采样](../../ptmp/firrtl-ingest/F53/rounds/R08/sample.json) · [GSIM 对照](../../ptmp/firrtl-ingest/F53/rounds/R08/baseline.json) |
| R09 | 定长写入的历史执行上限从每节点 10,000 提到 20,000 | 候选净减 88,096 条至 11,767,411 条，1.2018× | 58.965 → 61.088 s（+3.60%），用户态周期对称变化 +3.61% | 39:53，性能回退，淘汰 | [判定](../../ptmp/firrtl-ingest/F53/rounds/R09/verdict.json) · [静态计数](../../ptmp/firrtl-ingest/F53/rounds/R09/static.json) · [配对采样](../../ptmp/firrtl-ingest/F53/rounds/R09/sample.json) |
| R10 | 低频可中断活动字节共享派发 | 净减 150,886 条至 11,704,621 条，1.1954× | 64.743 → 64.285 s（−0.71%），用户态周期对称变化 −0.70% | 45:27，晋升 | [判定](../../ptmp/firrtl-ingest/F53/rounds/R10/verdict.json) · [静态计数](../../ptmp/firrtl-ingest/F53/rounds/R10/static.json) · [配对采样](../../ptmp/firrtl-ingest/F53/rounds/R10/sample.json) |
| R11 | 共享大型 `$write` 的参数构造 | 候选净减 377,960 条至 11,326,661 条，1.1568× | 64.148 → 67.115 s（+4.63%），用户态周期对称变化 +4.55% | 43:21，性能回退，淘汰 | [判定](../../ptmp/firrtl-ingest/F53/rounds/R11/verdict.json) · [静态计数](../../ptmp/firrtl-ingest/F53/rounds/R11/static.json) · [两批采样](../../ptmp/firrtl-ingest/F53/rounds/R11/sample.json) |

### R00 · 静态基线

R18 和 GSIM 各有五个已分配可执行节，分别核对了 68,337,373 和 48,524,697 字节，反汇编范围连续覆盖节内容。其中可解码 NOP 分别为 83,586 条和 1,308 条。静态计数 9 项自测和硬截止 5 项自测通过，含 GNU `timeout` 新建进程组时的清理。 [计数实现](../../scripts/f53/static_count.py) · [静态计数](../../ptmp/firrtl-ingest/F53/rounds/R00/static.json) · [硬截止自测](../../ptmp/firrtl-ingest/F53/rounds/R00/check-clock-session.log)

F51 R18 的历史归因中，多个函数各自首次装载同一个边界值的类别比 GSIM 多 1,139,875 条。其后的差额包括栈存储 416,253 条、读改写 327,254 条和边界存储 275,876 条。R18 内仍有 335,574 条分块帧装载和存储，上一轮提高分块预算虽消掉了 265,527 条帧指令，却新增约 140,343 条普通栈访问。历史归因覆盖的指令范围小于 F53 整 ELF，因此这些数字用于候选排序，各轮收益由整 ELF 复算。 [F51 R18 归因](../../ptmp/firrtl-ingest/F51/rounds/R18/codex/r18-frame4096-static/summary.json)

两批本机对照中，GSIM 单次墙钟的极差分别为各批均值的 49.88% 和 41.83%，均超过 F51 的 18% 作废线。每批都保留装载位置、墙钟和硬件计数。F53 将哈希一致且 GSIM 哨兵极差为 0.77% 的 F51 R18 同批结果登记为历史参考。候选仍须与当前 GRHSIM-event 前沿同批测量。 [本机首批](../../ptmp/firrtl-ingest/F53/rounds/R00/baseline-void-1.json) · [本机复测](../../ptmp/firrtl-ingest/F53/rounds/R00/baseline-void-2.json) · [F51 R18 有效批次](../../ptmp/firrtl-ingest/F51/rounds/R18/verdict.json)

### R01 · 减少分块帧

4,096 行对照从冻结的 Activity 检查点重放，347 个生成文件与 R18 归档逐字节一致。8,192 行候选把独立超节点分块数从 1,358 降至 386，拆分函数中的帧字段从 132,171 降至 56,056。符号区间内分块帧访存净减 141,157 条，普通栈访问净增 129,721 条。整 ELF 指令减少 50,752 条，已分配可执行节增加 377,068 字节。最慢翻译单元由 210.22 s 降至 174.12 s，整机编译由 309.21 s 降至 291.17 s。 [重放对照](../../ptmp/firrtl-ingest/F53/rounds/R01/candidate/control4096/logs/control-sources.json) · [帧与栈归因](../../ptmp/firrtl-ingest/F53/rounds/R01/candidate/frame8192/frame-stats/report.json)

CoreMark 50k 的 72,349 条提交记录、35 条 UART 观测和终点逐条匹配。正确性报告生成后的 `jq` 封装失败，修正命令后重新执行并核对同一 ELF。候选退休指令减少 0.67%，墙钟和用户态周期变化均在 R00 的标定范围内。8,192 行仍作为 F53 的构建参数传入发射器。 [正确性报告](../../ptmp/firrtl-ingest/F53/rounds/R01/candidate/frame8192/logs/correctness-comparison.json) · [晋升判定](../../ptmp/firrtl-ingest/F53/rounds/R01/verdict.json)

帧访存的节省大部分被普通栈访问抵消，继续扩大预算暂缓。小型标量超节点按形状共享的筛查中，一到两个地址基准的方案估计只能省 1.4 万至 3.1 万条。R02 优先消除冷路径上仅供格式使用的字符串辅助函数。R18 和 R01 各有 6,921 个符合这一用途。 [同形函数筛查](../../ptmp/firrtl-ingest/F53/rounds/R01/reuse/report.md) · [字符串格式审计](../../ptmp/firrtl-ingest/F53/rounds/R01/string-format-audit.md) · [后续候选归因](../../ptmp/firrtl-ingest/F53/rounds/R00/next-hypotheses.md)

### R02 · 系统任务格式常量直接发射

事件发射器逐一检查格式常量的使用，仅对无模型存储、所有使用均为 `$fatal` 或 `$fwrite` 的首个格式实参的值发射字面量。保留首个 NUL 截断和原操作计数。候选 ELF 净减 242,450 条，其中对齐 NOP 净减 6,740 条。全部减量来自 `.text`，已分配可执行节缩小 1,013,008 字节。重放耗时 2:50，整机编译耗时 4:41，最慢翻译单元耗时 165.45 s。 [补丁](../../ptmp/firrtl-ingest/F53/rounds/R02/wolvrix.patch) · [静态计数](../../ptmp/firrtl-ingest/F53/rounds/R02/static.json) · [编译记录](../../ptmp/firrtl-ingest/F53/rounds/R02/candidate/task-literal/logs/compile-tus.time)

生成模型回归实际触发 `$fwrite` 和 `$fatal`，复核动态参数、混合使用的常量和嵌入 NUL 的格式。首次断言把 NUL 前的长度写成 16，按实际 17 字节修正后通过。109 项 Wolvrix 测试全部通过，CoreMark 50k 的 72,349 条提交记录、35 条 UART 观测和终点逐条匹配。首轮配对采样因沙箱无法读取宿主机进程而退出，随后以同一候选 ELF 从宿主环境重跑。 [生成模型复测](../../ptmp/firrtl-ingest/F53/rounds/R02/emitter-tests-retry.log) · [全量测试](../../ptmp/firrtl-ingest/F53/rounds/R02/full-tests.log) · [正确性报告](../../ptmp/firrtl-ingest/F53/rounds/R02/candidate/task-literal/logs/correctness-comparison.json) · [采样重跑](../../ptmp/firrtl-ingest/F53/rounds/R02/sample-native.log)

6,921 个已移除的辅助函数在前沿对象文件中占约 22.8 万条指令，整 ELF 的净减量比任务书的 22 万条估计多约 2.2 万条。配对样本的退休指令变化约 +0.0006%。R02 的收益集中于静态代码。R03 优先验证剩余 5,950 个有实际机器码的简单 `$fatal` 调用点，现有样本以 27 条指令构造参数并调用通用入口，净减量粗估为 10.7 万到 13.1 万条。正式采样单批有 12 次启动，其中 2 次预热。本机每次约 63 秒，后续任务书预留至少 14 分钟给采样和判定。 [调用点审计](../../ptmp/firrtl-ingest/F53/rounds/R02/fatal-call-audit.md) · [配对采样](../../ptmp/firrtl-ingest/F53/rounds/R02/sample.json)

### R03 · 共享简单 `$fatal` 调用代码

6,442 处生成调用改为传入字面格式的地址和有效长度，一个冷入口复用通用 `system_task` 的解析、输出和退出逻辑。代表调用者 `sn_60923` 由 27 条指令降至 7 条。整机 ELF 净减 241,997 条，可解码对齐 NOP 净减 11 条，可执行节缩小 1,518,864 字节。检查点重放用时 2:50，整机编译 4:43，最慢翻译单元 166.94 s。 [补丁](../../ptmp/firrtl-ingest/F53/rounds/R03/wolvrix.patch) · [静态计数](../../ptmp/firrtl-ingest/F53/rounds/R03/static.json) · [编译记录](../../ptmp/firrtl-ingest/F53/rounds/R03/candidate/fatal-cold/logs/compile-tus.time)

8 个生成模型用例通过，覆盖退出码、带动态参数的通用入口、嵌入 NUL 以及任务格式抛异常后继续求值。CoreMark 50k 的 72,349 条提交记录、35 条 UART 观测和终点一致。 [生成模型日志](../../ptmp/firrtl-ingest/F53/rounds/R03/model-tests.log) · [正确性报告](../../ptmp/firrtl-ingest/F53/rounds/R03/candidate/fatal-cold/logs/correctness-comparison.json)

R03 的退休指令对称变化为 +0.0009%，取指填充为 −0.88%，用户态周期为 −2.44%。墙钟约少 1.48 s，落在 R00 标定范围内，按静态减量和正确性结果晋升。整机静态减量高于基于代表函数的 10.7 万至 13.1 万条预测，尚未对齐到各调用点的指令差额。R04 按历史执行频次筛选活动字节，优先检查覆盖率和新增的间接派发成本。 [配对采样](../../ptmp/firrtl-ingest/F53/rounds/R03/sample.json) · [R04 候选分析](../../ptmp/firrtl-ingest/F53/rounds/R03/r04-dispatch-analysis.md)

### R04 · 低频活动字节共享派发

从 3,573 个低频完整字节中，经发射器安全检查选出 3,072 个，对应历史 CoreMark 节点执行的 0.336%。397 个 Compute 批次加上共享派发函数合计净减 342,562 条，解释了全 ELF 净减 342,724 条中的 99.95%。描述表占用 589,824 字节 `.data.rel.ro`，可执行节净减 1,628,482 字节。 [筛选记录](../../ptmp/firrtl-ingest/F53/rounds/R04/cold-bytes.json) · [符号计数](../../ptmp/firrtl-ingest/F53/rounds/R04/dispatch-elf-tally.tsv)

7 个定向生成模型用例通过。F50 的四组轨迹逐次求值一致，共享派发在 `event` 夹具容量为 1 时实际覆盖两个字节。首次 F50 执行导入了环境中的旧包，隔离 Python 的站点包搜索后复测通过。CoreMark 50k difftest 的 72,349 条提交、35 条 UART 观测和终点全部匹配。配对样本的退休指令对称变化为 −0.0075%，取指填充为 −2.66%。 [生成模型测试](../../ptmp/firrtl-ingest/F53/rounds/R04/model-tests-control.log) · [F50 复测](../../ptmp/firrtl-ingest/F53/rounds/R04/semantics-retry.log) · [正确性报告](../../ptmp/firrtl-ingest/F53/rounds/R04/candidate/cold-dispatch/logs/correctness-comparison.json) · [配对采样](../../ptmp/firrtl-ingest/F53/rounds/R04/sample.json)

### R05 · 当前前沿的仿真性能复测

两批均使用已登记的 ELF、冻结 CoreMark 50k 输入和逐次终点检查。GSIM 对照的哨兵通过，墙钟中位数分别为 58.52 s 和 28.99 s。起点对照的三个位置中位数在 R04 侧为 58.625–59.180 s，在 F51 R18 侧为 60.600–61.240 s。起点对照的原始采样将 R04 登记为 `frontier`，将 F51 R18 登记为 `candidate`。原始 `regression` 表示 R18 相对 R04 更慢，本文累计变化以 R18 为分母。 [任务书](../../ptmp/firrtl-ingest/F53/rounds/R05/task.md) · [GSIM 对照](../../ptmp/firrtl-ingest/F53/rounds/R05/baseline.json) · [起点对照](../../ptmp/firrtl-ingest/F53/rounds/R05/sample.json)

### R06 · 扩大低频活动字节共享派发

通过安全筛选的共享派发字节从 3,072 增至 3,760，覆盖历史节点执行的 1.796%。每个新增字节平均净减约 104 条静态指令，整机可执行节缩小 341,280 字节，描述表增加 132,096 字节。CoreMark difftest 的 72,349 条提交、35 条 UART 观测和终点一致，四组 F50 轨迹逐次求值一致。 [覆盖核验](../../ptmp/firrtl-ingest/F53/rounds/R06/dispatch-coverage.md) · [静态计数](../../ptmp/firrtl-ingest/F53/rounds/R06/static.json) · [正确性报告](../../ptmp/firrtl-ingest/F53/rounds/R06/candidate/dispatch-20k/logs/correctness-comparison.json)

退休指令增加 0.15%，墙钟减少 1.78%，波动范围内按静态减量晋升。下一轮转向重复标量提交和装载。同一目标字节的重复通知在低频筛选后估计最多可去掉 63,744 条机器指令，后续优先检查能一起消除提交指令的重复写入序列。 [配对采样](../../ptmp/firrtl-ingest/F53/rounds/R06/sample.json) · [写节点归因](../../ptmp/firrtl-ingest/F53/rounds/R06/writer-notifications.md)

### R07 · 共享低频标量提交

按每节点在历史 CoreMark 50k 中至多执行 10,000 次初筛 Write 节点。发射器在 5,211 个节点中将 70,923 处连续标量写入合为 5,517 组。写入按原顺序进行，保留各次状态变化的活动通知。受影响节点与共享入口净减 619,350 条指令，整 ELF 净减 599,698 条，描述表占 1,702,152 字节。定向生成模型回归、四组 F50 逐次求值和整机 difftest 均通过。 [机器码归因](../../ptmp/firrtl-ingest/F53/rounds/R07/writer-codegen.md) · [定向回归](../../ptmp/firrtl-ingest/F53/rounds/R07/writer-regression-execution.log) · [整机正确性](../../ptmp/firrtl-ingest/F53/rounds/R07/candidate/scalar-writers-10k/logs/correctness-comparison.json)

三处装载位置的墙钟中位数在前沿为 86.53、58.68、58.85 s，在候选为 76.52、58.23、58.16 s。各侧的慢位置在复跑同一副本时重复出现，汇总沿用既定位置中位数。退休指令增加约 29.70 亿，分支数的对称变化为 +12.47%。共享入口的反汇编保留了按表内长度调用的通用 `memcpy`。R08 先用定长读写检验这部分运行成本，再评估扩大覆盖。 [配对采样](../../ptmp/firrtl-ingest/F53/rounds/R07/sample.json) · [共享入口反汇编](../../ptmp/firrtl-ingest/F53/rounds/R07/writer-helper-linked.txt)

### R08 · 共享标量提交使用定长访问

沿用 R07 的 5,517 组和 70,923 处写入。共享循环把按字段长度调用的 `memcpy` 改为 1、2、4、8 字节定长比较和写回，并关闭此循环的展开。链接后的共享入口从 173 条降至 56 条，解释整 ELF 的全部 117 条减量。候选为 11,855,390 条静态指令，距达成线还差 1,084,891 条。首轮重放传入了选区文件路径，改为文件中的范围列表后成功。 [机器码及重放记录](../../ptmp/firrtl-ingest/F53/rounds/R08/writer-codegen.md) · [静态计数](../../ptmp/firrtl-ingest/F53/rounds/R08/static.json)

定向生成模型对照覆盖四种存储宽度、同值写入、清零和同一目标的有序覆盖。F50 四组逐次求值轨迹一致，香山 CoreMark 50k difftest 的 72,349 条提交、35 条 UART 观测和终点一致。 [定向回归](../../ptmp/firrtl-ingest/F53/rounds/R08/writer-width-regression-execution.log) · [F50 轨迹检查日志](../../ptmp/firrtl-ingest/F53/rounds/R08/candidate-retry.log) · [整机正确性](../../ptmp/firrtl-ingest/F53/rounds/R08/candidate/scalar-writers-fixed/logs/correctness-comparison.json)

三个装载位置的墙钟中位数在 R07 为 92.610、58.605、58.340 s，在 R08 为 57.445、58.110、58.200 s。按既定位置中位数汇总，墙钟下降 0.84%，用户态周期下降 0.79%，退休指令下降 1.58%，分支下降 9.84%（对称变化）。对 R07 的共享写入增量做覆盖筛查，预计将每节点历史执行上限从 10,000 提到 15,000 可再减少约 4.1 万条静态指令，静态收益和运行成本仍待验证。 [配对采样](../../ptmp/firrtl-ingest/F53/rounds/R08/sample.json) · [写入扩围分析](../../ptmp/firrtl-ingest/F53/rounds/R08/writer-expansion.md)

两组配对采样在第 43 分钟内完成归档。协调者未在 06:14:11（UTC+08:00）硬截止前写入判定，R08 按超时失败处理，后续候选仍与 R07 比较。R08 采样结果保留为定长读写的实测证据。 [GSIM 同批采样](../../ptmp/firrtl-ingest/F53/rounds/R08/baseline.json) · [超时记录](../../ptmp/firrtl-ingest/F53/rounds/R08/timeout.json)

### R09 · 扩大共享标量写入覆盖

按历史执行次数放宽选区后，生成模型新增 710 个命中节点、792 组及 9,163 个写入位置。最终 `.text` 减少 462,878 字节，整 ELF 相对 R07 减少 88,096 条。扣除 R08 固定选区已测得的 117 条，扩围实测节省 87,979 条，比约 77,500 条的预估多约 10,500 条。首次选区命令引用了尚未复制的脚本，补齐后在本轮时钟内恢复。F50 四组轨迹和 CoreMark 50k 的 72,349 条提交、35 项 UART 观测及终点一致。四种宽度的定向回归沿用同一 R08 发射器的结果。 [任务书](../../ptmp/firrtl-ingest/F53/rounds/R09/task.md) · [静态计数](../../ptmp/firrtl-ingest/F53/rounds/R09/static.json) · [构建与 F50 日志](../../ptmp/firrtl-ingest/F53/rounds/R09/candidate.log) · [整机正确性](../../ptmp/firrtl-ingest/F53/rounds/R09/candidate/scalar-writers-20k/logs/correctness-comparison.json)

首批墙钟增加 2.53%，用户态周期对称变化 +2.58%。复测分别为 +4.67% 和 +4.64%。合并两批六个装载位置的等权中位数后，墙钟增加 3.60%，周期对称变化 +3.61%，退休指令减少 0.51%。候选六个位置中有三个超过 61 秒，最慢位置中位数为 75.78 秒。R09 淘汰，继续从 R07 验证低频可中断活动字节的共享派发。 [首批](../../ptmp/firrtl-ingest/F53/rounds/R09/sample-first.json) · [复测](../../ptmp/firrtl-ingest/F53/rounds/R09/repeat/sample.json) · [合并判定](../../ptmp/firrtl-ingest/F53/rounds/R09/sample.json) · [后续选区](../../ptmp/firrtl-ingest/F53/rounds/R09/persistent-dispatch.md)

### R10 · 低频可中断活动字节共享派发

新增 1,349 个共享活动字节，选区中每字节的历史执行次数不超过 5,000。入口在每次调用前重读模型待处理位和门控位，仅清除当前位。四个定向驱动覆盖 DPI 异常后续跑、门控和递归求值。检查点重放用时 2:55，整机编译用时 5:16。整 ELF 相对 R07 净减 150,886 条，其中对齐 NOP 净减 8 条，`.text` 缩小 681,394 字节。实际净减量比预估区间上沿多约 2.5 万条。 [任务书](../../ptmp/firrtl-ingest/F53/rounds/R10/task.md) · [发射器补丁](../../ptmp/firrtl-ingest/F53/rounds/R10/wolvrix.patch) · [DPI 回归](../../ptmp/firrtl-ingest/F53/rounds/R10/dpi-regression.log) · [静态计数](../../ptmp/firrtl-ingest/F53/rounds/R10/static.json)

F50 四组逐次求值轨迹一致。CoreMark 50k difftest 的 72,349 条提交、35 项 UART 观测和终点一致。 [F50 比对](../../ptmp/firrtl-ingest/F53/rounds/R10/candidate.log) · [整机正确性](../../ptmp/firrtl-ingest/F53/rounds/R10/candidate/pending-dispatch-5k/logs/correctness-comparison.json)

首批墙钟减少 17.43%，复测增加 13.80%。前三个装载位置中 R07 有两处约 72 s，复测中 R10 有一处约 95 s。两批以每侧六个装载位置等权汇总，墙钟下降 0.71%，周期对称变化 −0.70%，退休指令变化 −0.009%。按静态减量、正确性和合并性能结果晋升。下一轮优先缩减大型 `$write` 的参数构造。R07 归档的 35 个调用函数共 379,628 条机器指令，历史运行对每一处只实际触发一次输出。 [首批](../../ptmp/firrtl-ingest/F53/rounds/R10/sample-first.json) · [复测](../../ptmp/firrtl-ingest/F53/rounds/R10/repeat/sample.json) · [归因](../../ptmp/firrtl-ingest/F53/rounds/R10/large-write-arguments.md)

### R11 · 共享大型 `$write` 的参数构造

事件模型中，至少有 128 个参数的字面格式 `$write` 可以用只读表引用 Compute 边界字段和无符号 64 位零常量。共享入口在原守卫通过后按原顺序填充调用私有的参数缓冲，再调用原格式化例程。香山命中 35 处。该范围的调用符号从 379,628 降到 455 条指令，新增只读参数表为 2,195,520 字节。计入共享入口、对齐和其余代码布局之后，整 ELF 净减 377,960 条，`.text` 缩小 3,545,748 字节。 [任务书](../../ptmp/firrtl-ingest/F53/rounds/R11/task.md) · [符号核算](../../ptmp/firrtl-ingest/F53/rounds/R11/candidate-write-symbols.json) · [只读表符号](../../ptmp/firrtl-ingest/F53/rounds/R11/shared-write-symbols.txt) · [静态计数](../../ptmp/firrtl-ingest/F53/rounds/R11/static.json)

定向回归在两个 `$write` 站点混用不同宽度的边界字段和零常量，验证关闭守卫、单独开启和同时开启。开启压缩与关闭压缩的输出各为 1,174 字节，逐字节一致。Wolvrix 的 109 项测试和 F53 的 14 项计数及计时自测通过。 [定向回归](../../ptmp/firrtl-ingest/F53/rounds/R11/fixture.log) · [Wolvrix 全量测试](../../ptmp/firrtl-ingest/F53/rounds/R11/full-tests.log) · [F53 自测](../../ptmp/firrtl-ingest/F53/rounds/R11/workflow-check.log)

检查点重放用时 2:59，整机编译用时 2:02。CoreMark 50k difftest 的 72,349 条提交、35 项 UART 观测和终点一致。F50 四组逐次求值轨迹逐字节一致。考虑 R10 两批出现的装载位置波动，R11 从一开始安排两批独立装载位置，第二批交换配对起始侧。 [构建与 F50 轨迹](../../ptmp/firrtl-ingest/F53/rounds/R11/candidate.log) · [整机正确性报告](../../ptmp/firrtl-ingest/F53/rounds/R11/candidate/compact-write/logs/correctness-comparison.json)

两批各有六个装载位置，墙钟中位数汇总从 R10 的 64.148 s 增至 R11 的 67.115 s（+4.63%），用户态周期对称变化 +4.55%，两者均超过登记波动线。退休指令减少 0.033%，取指填充减少 0.638%。R11 淘汰，R10 保持为有效前沿。只读参数表增加 2.20 MB，换得 3.55 MB 的 `.text` 净缩减，表明静态指令优化造成了仿真性能回退。原型保存在本轮证据中，后续如重测应从已晋升 R10 重新选择实现方案。 [两批配对采样](../../ptmp/firrtl-ingest/F53/rounds/R11/sample.json) · [候选淘汰判定](../../ptmp/firrtl-ingest/F53/rounds/R11/verdict.json) · [候选 ELF 归档](../../ptmp/firrtl-ingest/F53/rounds/R11/candidate/compact-write/emu/grhsim-compile/emu)
