# F58 · SimTop 整机性能复盘

R36 的零样本 CoreMark 50k 约 **160 秒**。旧完整事件模型 F53 R10 的历史读数是 **64.285 秒**，原版冻结 GSIM 在 R33 的同批对照中为 **29.675 秒**。F58 的首要问题是解释箱内计算与状态访问的周期差额，同时量化扫描、派发和续轮的代价。R37 对 196 个叶段的局部改动实测持平，继续以 R36 作为零样本基线。 [R37 配对](../../ptmp/firrtl-ingest/F58/rounds/R37-perf/report.md) · [F53 历史配对](F53-event-static-instruction-plan.md#coremark-50k-仿真性能) · [R33 配对](../../ptmp/firrtl-ingest/F58/rounds/R33/report.md)

## 整机参照

| SimTop CoreMark 窗口 | 配置 | 墙钟 | 证据口径 |
| --- | --- | ---: | --- |
| 50k | F58 R36 零样本／R37 | 160.080／160.160 s | 同批、多装载位置、NEMU 差分开启，计时无提交输出 |
| 50k | F58 R34 零样本／原版 GSIM | 169.00／33.91 s | R35 同批各一次 PMU 累计，另各采样一次 |
| 50k | F58 R27 零样本／原版 GSIM | 179.495／29.675 s | R33 同批、多装载位置 |
| 50k | F58 R27 零样本／R30 画像／R30 预定义 | 175.66／113.51／177.73 s | 启用提交输出及进度，同负载每配置各一次 |
| 50k | F53 R10 旧完整事件模型 | 64.285 s | 历史配对批次汇总 |
| 15k | F58 R20／F58 R23／F53 R10 | 39.96／63.33／9.74 s | R24 同窗口与运行条件，旧 F58 配置 |

出处为 [R37 配对](../../ptmp/firrtl-ingest/F58/rounds/R37-perf/measurement-audit.md) · [R35 计数](../../ptmp/firrtl-ingest/F58/rounds/R35/measurement.md) · [R33 配对](../../ptmp/firrtl-ingest/F58/rounds/R33/measurement-audit.md) · [R30 整机](../../ptmp/firrtl-ingest/F58/rounds/R30/simtop-report.md) · [F53 原始批次](../../ptmp/firrtl-ingest/F53/rounds/R10/sample.json) · [R24 三方同机画像](../../ptmp/firrtl-ingest/F58/rounds/R24/report.md)。

R36 的每拍宿主指令和周期分别为 3.663 M、18.265 M，IPC 为 0.2005。F53 R10 历史约为 2.665 M、7.333 M 和 0.3635。跨批读数给出的量级是 **1.37 倍指令 × 1.81 倍 CPI ≈ 2.49 倍周期**。R24 已在同机同窗确认早期 F58 有大幅差距，且两边在第 12,000–12,100 拍的每次 `eval` 均约两轮。R24 中的巨箱、过度切分和字符串热路径后来已经处理。旧模型与当前 R36 的周期归因仍需同批复测。各后端须复现各自冻结参考的提交、UART 与终点，原版 GSIM 和完整事件模型的冻结轨迹间有少量已知差异。 [R24 计数与归因](../../ptmp/firrtl-ingest/F58/rounds/R24/report.md) · [R27 整机](../../ptmp/firrtl-ingest/F58/rounds/R27/report.md) · [R33 跨参考审计](../../ptmp/firrtl-ingest/F58/rounds/R33/report.md)

这段回退在 F58 之前已有实测。F54 R23 的三阶段路线在同批 50k 用时 237.0 秒，旧完整事件前沿与原版 GSIM 分别为 62.7、31.0 秒。F54 R58 后续在 8k–20k 归因中，将当时差额的 74.0% 定位到整数区、`LogPerfEndpoint`、ROB、LSQ 和 BPU。它们是对照 R36 的首批来源，排序取当前样本的每拍绝对周期。F55 R48 另有 133.57 秒的完整 GRHSIM 历史读数，使用开启提交输出的外壳，其 GSIM 对照采用实验装箱 15。 [F54 同批历史](F54-event-three-stage-methodology.md#9-实施顺序先打通最小流水线) · [F54 模块归因](../../ptmp/firrtl-ingest/F54/rounds/R58/report.md) · [F55 同批报告](../../ptmp/firrtl-ingest/F55/rounds/R48/report.md)

## 周期预算

R35 同批的 R34／GSIM 各为 **19.281／3.861 M 宿主周期／拍** 和 **3.670／1.586 M 宿主退休指令／拍**，IPC 为 **0.1904／0.4108**。周期比例约为 **2.31 倍指令 × 2.16 倍 CPI = 4.99 倍**。CPI 合并了取指、分支、数据访问等效应，分项需独立测量。 [R35 计数与地址归因](../../ptmp/firrtl-ingest/F58/rounds/R35/report.md)

| R35 代码归属 | R34 − GSIM，M 周期／拍 | 占总差额 | 仅按分类歧义估计的范围，M／拍 |
| --- | ---: | ---: | ---: |
| 箱内计算与状态访问 | +8.502 | 55.1% | +8.193 至 +12.340 |
| 活动字扫描与派发 | +2.390 | 15.5% | +2.081 至 +6.228 |
| 边界值发布与通知 | +0.265 | 1.7% | −0.044 至 +4.103 |
| 其他已定位代码 | +0.734 | 4.8% | +0.425 至 +4.572 |
| 混合或未定位 | +3.530 | 22.9% | — |
| **全进程** | **+15.419** | **100%** | — |

上下界按每行独立分配两侧未分类权重，不能相加。R34 的周期样本按记录顺序等数量分成十组。箱内计算与状态访问在十组中都是最大的已归类项，占本组周期权重的 **44.7%–58.1%**，扫描与派发为 **13.1%–23.0%**。这个口径说明该排序贯穿采样记录，分组边界未对齐来宾拍号。采到的 27,113 个箱编号中，单箱最高占整机周期 **1.21%**，前百箱合计 **25.57%**。应按跨箱重复机制和来源子系统统计候选覆盖。 [R35 差额及误差口径](../../ptmp/firrtl-ingest/F58/rounds/R35/gap.md) · [采样顺序与细类](../../ptmp/firrtl-ingest/F58/rounds/R35/r34-analysis/profile.json) · [逐箱汇总](../../ptmp/firrtl-ingest/F58/rounds/R35/r34-analysis/overview.json)

R34 的箱内值计算、选择与搬运区域占 **8.105 M 周期／拍**，功能守卫区域占 **2.442 M／拍**。两者包含有用工作。`p_event` 函数本身占周期 **2.86%**、退休指令 **17.81%**，续轮引起的箱运行归在 Compute。已定位的 NEMU、difftest 和 harness 合计约占 R34 周期 **0.19%**。 [R34 分项](../../ptmp/firrtl-ingest/F58/rounds/R35/r34-analysis/profile.json)

## R37 的动态覆盖估计

从 R37 生成的 C++ 提取 196 个受保护叶段及其 **71 个父箱**。R34、R36、R37 的 412,549 项逐箱成员数，以及 6,447 个 `compute_word` 的 `case` 和箱调用序列逐项相同。按这些父箱编号回查 R35 的 R34 周期样本，24 个父箱有周期样本。把 `compute_node` 分类中这 71 个父箱的本体、叶段与相关 lambda 的排他样本全部相加，占 R34 整机样本周期权重 **1.78%**，按独立总周期缩放约 **0.343 M／拍**。这里包含父箱中未被 R37 改动的部分。发码、布局和内联随版本变化，这个历史比重用于判断选题量级，实际可省周期由 R36／R37 配对给出。 [R37 生成调用示例](../../ptmp/firrtl-ingest/F58/rounds/R37/xs/generation/model/grhsim_SimTop_tu3665.cpp#L4608) · [R36 结构对照](../../ptmp/firrtl-ingest/F58/rounds/R36/structure.md) · [R35 逐 PC 权重](../../ptmp/firrtl-ingest/F58/rounds/R35/r34-analysis/classified-pcs.tsv.gz) · [R37 整机配对](../../ptmp/firrtl-ingest/F58/rounds/R37-perf/report.md)

早期 R23 的常量同守卫巨箱占周期 **39.67%**。R25 去掉造成该箱的跨状态聚合，15k 同窗口用时从 63.84 秒降至 36.67 秒。两次实验都只改一个机制，改动前动态周期覆盖相差很大。 [R24 巨箱归因](../../ptmp/firrtl-ingest/F58/rounds/R24/report.md) · [R25 对照](../../ptmp/firrtl-ingest/F58/rounds/R25/report.md)

## 各方向的证据与优先级

1. **装箱、活动稀疏性和状态访问，先做整机对照。** R30 画像的整机单次是 113.51 秒，较 R27 零样本少 35.38%。采样窗外三个 6k 区间合计也少 35.94%，仍来自同一 CoreMark。R27 零样本、R30 画像、R30 预定义三者的 B1 都有 504,098 个簇，B3 分别为 42,279、88,532、46,997 个箱。预定义整机为 177.73 秒。ROB 上画像使派发成员减少 15.43%，通知增加 16.80%，进箱由 321,637 增至 471,568 次，四窗用时 92.76／92.80 ms。R34 的另一种 B3 取舍将 R27 的箱数增到 412,549，发布值只增加 145，实测指令减少 14.24%、墙钟缩短 6.46%，分支失误增加 53.61%。B3 的代价要同时解释守卫内工作、活跃小箱的进入代价和实际通知。若同版本画像仍快且实际工作减少，沿活动选择追查收益，并把观测用于检验可泛化的零样本判据。若实际工作量接近，则用派发顺序及机器码布局解释差额。 [R30 整机](../../ptmp/firrtl-ingest/F58/rounds/R30/simtop-report.md) · [R30 ROB](../../ptmp/firrtl-ingest/F58/rounds/R30/rob-report.md) · [R34 消融](../../ptmp/firrtl-ingest/F58/rounds/R34/report.md)
2. **工作量相当时的宿主执行效率，同步量化。** F53 R10 的 `.text` 为 60.477 MB，R36 为 105.130 MB。旧完整模型的 F51 R04 曾定位取指停顿，并留有 Zen 5 计数和 IBS 入口。F58 的 R30 画像版静态 `.text` 略大于 R27，运行却明显更快。以同源 FIRRTL 路径核对有效计算、重复装载、持久槽／分段帧搬运、守卫与寻址，同时测取指来源、分支失误、数据侧延迟和实际到达的机器码范围。R36 是已验证的发码消融案例，固定分图后每拍约少 0.799 M 周期（−4.19%），指令只少 0.21%。该净收益包含生成形态和布局变化。 [F53 静态计数](F53-event-static-instruction-plan.md) · [F51 R04 取指分析](F51-complete-model-surpass-gsim-plan.md#r04--完整模型每条指令为何贵2026-12-04完成用时-4200) · [R36 消融](../../ptmp/firrtl-ingest/F58/rounds/R36/report.md)
3. **扫描、派发与续轮，按动态频次和每次成本拆开。** R35 给出至少 2.081 M 周期／拍的已定位派发差额下界。F53 R10 有 76,173 个 Compute 超节点，R36 有 412,549 个箱，其中 208,525 个只含一个运算。用 R36 的求值、轮次和派发计数对齐启动与稳态，再记录活动字已扫描／非零／合格、实际箱进入、分段调用，以及 `again`／`need_event` 触发的后续 Compute 工作。若开销集中在首轮的扫描和小箱入口，则检查活动字布局与入口。若集中在额外轮次，则追溯触发源及后续成本。R24 提供快照方法，R36 的续轮成本尚未量化。 [R35 差额](../../ptmp/firrtl-ingest/F58/rounds/R35/gap.md) · [F53 静态结构](../../ptmp/firrtl-ingest/F53/rounds/R10/candidate/pending-dispatch-5k/model/activation-stats.json) · [R36 静态结构](../../ptmp/firrtl-ingest/F58/rounds/R36/xs/generation/partition/model.json) · [R24 轮次审计](../../ptmp/firrtl-ingest/F58/rounds/R24/report.md) · [R24 快照入口](../../ptmp/firrtl-ingest/F58/rounds/R24/runtime.mk)
4. **写使能、数组通知及 A1 复制，由当前动态量决定是否进入实验。** R36 每拍约 51,948 次直接包住写体的源码守卫，通过率 16.16%。R37 的 196 处调用守卫只覆盖全部 2,098 叶段的 9.34%，现有守卫计数无法算出这些叶段的动态覆盖。实际同批从 160.080 到 160.160 秒，宿主指令 −0.10%，周期 +0.05%。更广的写工作重组要先证明能跳过热路径上的数据准备或消除重复状态访问。数组探针每拍提及约 3,335 个异叶目标位，相关读箱实际运行约 597 次，多个通知会合并，还须确认哪部分工作只因异叶通知执行。A1 有规则 2 的静态候选，副本执行与减少发布的净成本待测。 [R37 报告](../../ptmp/firrtl-ingest/F58/rounds/R37-perf/report.md) · [状态写入审计](../../ptmp/firrtl-ingest/F58/state-write-audit/report.md) · [数组探针](../../ptmp/firrtl-ingest/F58/state-write-audit/cases/probe/measurement.md) · [A1 准备情况](../../ptmp/firrtl-ingest/F58/rounds/R30/a1-readiness.md)

## 可验证的下一组对照

1. **先对齐整机差距。** 冻结 R36、R30 画像、F53 R10 和原版 GSIM，用同一 CPU、CoreMark 镜像、NEMU、50k 请求拍、运行外壳、计时开关和装载策略交错运行。校验 ELF、输入及各自的冻结端点。先收集未插桩墙钟、周期、退休指令、分支和取指计数，并保留分位置读数。R30 冻结版提供画像收益能否复现的对照。 [R35 采集入口](../../ptmp/firrtl-ingest/F58/rounds/R35/record.mk) · [R37 配对审计](../../ptmp/firrtl-ingest/F58/rounds/R37-perf/measurement-audit.md)
2. **同一发码版本隔离 B3。** 固定 SimTop 输入、语义层、B1／B2、`K=15`、R36 发码及编译配置，测现有 R36 零样本、关闭发布收益限制的零样本、真实画像三组。当前开关在零样本 B3 路径生效，因此后两组使用同一开关设定对照画像来源。各组核对第一层和 B1 归属、运行终点、提交和 UART，再用同批周期给出净收益。跨负载用仓库现有的 `microbench.bin` 做独立 NEMU 对照，先核验可比较的窗口。 [R34 开关与控制变量](../../ptmp/firrtl-ingest/F58/rounds/R34/report.md) · [R30 画像输入](../../ptmp/firrtl-ingest/F58/profile-simtop/report.md) · [备选镜像](../../testcase/xiangshan/ready-to-run/README.md)
3. **按相位和同源路径解释差距。** 对未插桩二进制按 R35 方法分配绝对周期，另用计数副本记录箱进入、进入箱的静态成员之和、守卫内实际发生的工作、改值／通知尝试／有效置位和续轮。把活动计数与已验证的源行、机器码形态对齐。启动、稳定段分别核算，按子系统和重复代码机制列出差额及未定位部分。跨后端按 FIRRTL 来源、位段和守卫条件对齐；GRH op 与 GSIM Node 直接相除混入了表示粒度差。最后据各候选在整机上的动态覆盖、证据可支持的可省周期范围和伴随成本选消融。 [R35 行表核验](../../ptmp/firrtl-ingest/F58/rounds/R35/report.md) · [F52 同源计数口径](F52-dynamic-operation-counts.md) · [既有组件计数实现](../../scripts/grhsim/logperf-count.mk) · [既有整机 IBS 入口](../../scripts/f51/measure_r04.mk)
