# `xs_grhsim32_opt` 文档管理与增量记录规则

本文定义 `pdocs/xs_grhsim32_opt` 目录的归档与增量记录规范。参考了 [`../armor_grhsim/README.md`](../armor_grhsim/README.md) 的紧凑索引风格与 [`../grhsim_opt_thj/RULES.md`](../grhsim_opt_thj/RULES.md) 的增量编号约定，并针对 **XiangShan 单核 CModel 与 32 分区 GrhSIM RepCut（`grhsim32`）持续协同迭代**做了精简，确保后续工作能以最小维护负担持续追加记录。

---

## 1. 目录定位与文件分类

1. **管理文件**（不占用 `TNO` 编号）：
   - [`README.md`](./README.md)：阶段里程碑总表、按时间顺序排列的 `TNOxxxx` 索引表、以及代码/构建/复现入口速查。
   - [`RULES.md`](./RULES.md)：本规则与新记录快速模板。
2. **记录文件**：
   - 统一命名为 `TNOxxxx_<英文短主题>_YYYYMMDD.md`（四位递增序号，如 `TNO0027_xxx_20261204.md`）。
   - 新文档永远取当前目录最大 `TNOxxxx` 的下一个编号；同一天内有多篇记录时按实际推进与因果依赖顺序递增编号，编号一经分配不再改号或复用。
3. **随档数据目录 [`./data/`](./data/)**：
   - 用于存放轻量级、高价值的正式配对计时样本 CSV 或关键静态汇总表（建议单文件 `< 200 KB`，命名前缀与对应 `TNOxxxx` 一致，如 `./data/TNO0026_route_g2_samples.csv`）。
   - 大体积二进制产物（`postcut_model*.bin`、`libgrhsim_SimTop.a`、`emu`、原始 DiffTest 轨迹）保留在 `build/<experiment-dir>/` 中，在文档内通过相对路径引用。

---

## 2. 议题拆分与“只追加、不覆盖”原则

1. **一议题一记录，避免巨型长文**：
   - 以下工作均视为独立议题，应单开一篇新的 `TNOxxxx`：
     - **诊断与路线规划**（如全片 PMU/`perf` 热点归因、半步探针审计、候选边界筛查与优先级排序）；
     - **CModel 建模与边界验证**（如单模块 C++20 建模、端口语义收敛、固定切分对照）；
     - **分图 / 后切成本建模与求解演进**（如静态通信超边、静态稀疏度先验、后切物化削峰、去魔数化闭环）；
     - **运行时与发射器优化及消融**（含具有明确归因价值的负向实验与消融修正，必须如实保留负向证据，避免后人重复踩坑）。
2. **历史结论不可覆盖**：
   - 后续轮次推翻、改进或精简了前序方案时（例如某开关保持默认关闭，或下一轮消融剥离了某子项），应**新建 `TNO` 记录演进过程**；若仅对旧文档做局部勘误或补充编译耗时数据，在旧文档末尾以 `## 增量补充（YYYY-MM-DD）` 小节追加，不涂改原始实验数据。

---

## 3. 路径与链接规范

1. **仓库内 Markdown 链接一律使用相对路径**：
   - 同目录互引：`[TNO0025](./TNO0025_cross_cycle_negedge_posedge_barrier_fusion_20261203.md)`
   - 跨文档族互引：`[armor_grhsim TNO0029](../armor_grhsim/TNO0029_xiangshan_rob_indexed_writeback_20261122.md)`
   - 源码与脚本引用：`[grhsim_cpp.cpp](../../wolvrix/lib/emit/grhsim_cpp.cpp)`、`[postcut_refine.cpp](../../tools/grhsim32/postcut_refine.cpp)`
   - 本地实验目录引用：`[timing-summary-route-g2.json](../../build/route-g-emitter-and-postcut-20261203/timing-summary-route-g2.json)`
2. **禁止在仓库 `.md` 文件中使用 `file:///...` 绝对路径链接**（命令行代码块中的示例参数除外），保证仓库在不同工作区或机器打开时链接均可跳转。

---

## 4. 后续新增记录的推荐轻量模板（3 分钟闭环清单）

后续每完成一轮独立实验或诊断，按以下三步归档即可：

1. **若产生了正式配对计时 CSV**，将紧凑样本表拷入 `./data/TNOxxxx_<slug>.csv`；
2. **新建 `./TNOxxxx_<slug>_YYYYMMDD.md`**，建议包含以下最小完备要素（无需冗长铺垫，首段直接亮核心结论与数字）：
   - **首段摘要 / 核心结果表**：对比基线臂（注明切分来源与开关身份）、三负载（`CoreMark / MicroBench / Linux`）配对中位数、加速比与胜率（如 `8/8`），或静态/诊断核心指标；
   - **机制与改动范围**：涉及的静态证明、切分目标（须遵守**纯静态指标、零运行采样反馈、零硬编码魔数**约束）、运行时或发射器代码位置；
   - **构建开销与等价性门禁**：记录 `emit_s / compile_s` 变化（关注编译时间红线），以及 `35,064` 条 `PERF` 计数器一致性（`serial` + `atomic32`）和 `99,999` 条 NEMU DiffTest 轨迹 SHA-256 校验状态；
   - **正/负向归因与产物链接**：关键分区（`max_worker_eval`、`part_sum`、`global_update`、`barrier_slack`）变化及对应 `build/` 证据路径。
3. **在 [`README.md`](./README.md) 索引表末尾追加一行**（若刷新了全栈最优里程碑，同步在顶部里程碑速览表追加一行）。

---

## 5. 初始归档来源说明（`TNO0001 .. TNO0026`）

本目录初始 `TNO0001..TNO0026` 系统整理自父仓 `18eb3d3` / Wolvrix `8977612`（`2026-11-26`）起至 `2026-12-03` 的全部研究工作：
- 原位于 `../draft/` 下的草稿保留原位不删，以兼容旧外部引用；本目录各 `TNO` 文档已完成统一编号、相对链接规范化与交叉引用串联；
- 原 `../draft/` 未单独立档的关键环节——包括 BPU v2 后的全片 RTL 模块热点采样（`TNO0006`）、Wolvrix 稀疏数组写口 DPI 依赖修复（并入 `TNO0008`）、后切物化削峰初版与内生零魔数闭环的阶段拆分（`TNO0022` / `TNO0023`）、以及 `E2f` 后的逐半步屏障探针与 `P0/P1/P2` 路线图（`TNO0024`）——均已结合源码与原始实验产物补齐。
