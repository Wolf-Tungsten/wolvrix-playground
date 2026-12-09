# XiangShan 32 分区 GrhSIM 协同加速记录（`xs_grhsim32_opt`）

本目录按时间顺序归档自 2026-11-26 以来围绕单核 XiangShan（`DefaultConfig`）在 Wolvrix / GrhSIM（重点为 32 分区 RepCut 多核仿真 `grhsim32`，兼顾原生单线程对照）上的完整优化族谱：涵盖**高层行为 CModel 替换与语义化简**、**跨核通信与边界分包**、**Chisel 空闲翻转消除与向量累加银行化**、**纯静态分图代价与去魔数后切削峰**、**RepCut 屏障协议融合（含跨周期 `negedge(t-1)+posedge(t)` 单屏障融合）**，以及**面向单屏障的 C++ 发射器协同优化与 32 单元并行代码生成**。

文档维护与后续增量追加约定见 [RULES.md](./RULES.md)；仓库功能与构建总入口见 [docs/grhsim32.md](../../docs/grhsim32.md)。

---

## 一、32 分区端到端性能演进里程碑（`node030` `CPU96–127`, `NUMA1`）

统一评测口径：XiangShan 单核 `DefaultConfig`，运行前 `100,000` 个客体周期（报告 `100,001` cycles），**实时在线开启 NEMU DiffTest**（CoreMark / MicroBench / Linux 启动前段各对拍 `99,999` 条提交记录），关闭 ASLR，私有代码/数据页绑定 `NUMA1` 且监控 SMT 同胞核（`CPU288–319`）空闲率 `> 98%`。同轮加速比均采用 AB/BA 或 Williams 平衡拉丁方 8 组配对中位数（跨天绝对秒数受宿主背景负载存在约 `3%–4%` 漂移，结论一律以同轮同组配对比值为准）。

| 阶段里程碑 | 对应记录 | 核心机制增量 | CoreMark (s) | MicroBench (s) | Linux 100k (s) | 同轮相对上阶段配对加速 |
|---|---|---|---:|---:|---:|---|
| 初始纯 RTL（无 CModel） | [TNO0005](./TNO0005_bpu_cmodel_v2_performance_20261127.md) | 32 分区原始 RepCut（`node029` 换核净测 `7,346 cyc/s`） | ~13.61 | ~14.45 | ~15.07 | 基线 |
| 手写 BPU CModel v2 | [TNO0002](./TNO0002_bpu_handwritten_cmodel_v1_20261126.md)–[TNO0005](./TNO0005_bpu_cmodel_v2_performance_20261127.md) | Chisel 语义手写 `xs_bpu_step` + 16 项等价化简 + RAS 修复 | 12.53 | 11.44 | 14.16 | CM `1.125×`（单体 `3.75×`） |
| 稀疏 ROB 写回 CModel | [TNO0007](./TNO0007_rob_wb_meta_dense_cmodel_20261129.md)–[TNO0009](./TNO0009_rob_sparse_wb_node030_retest_20261129.md) | 修复 Wolvrix DPI 稀疏写调度 + ROB 三调试字段 64 位掩码仲裁 | 11.07 | 10.33 | 12.36 | `1.137× / 1.105× / 1.140×` |
| 路线 A：边界分块 + `LogPerf` 拆根 | [TNO0015](./TNO0015_repcut_sender_dirty_and_boundary_bundle_20261201.md)–[TNO0017](./TNO0017_logperf_sink_split_and_dispatch_closure_20261201.md) | 发送端脏门控 + `2,048b` 边界分包 + `35,064` 条 `LogPerf` 独立拆根 | 10.98 | 10.31 | 12.19 | `1.069× / 1.068× / 1.058×`¹ |
| 路线 B：向量累加 Bank + Chisel 门控（`B2BD`） | [TNO0018](./TNO0018_repcut_accumulate_bank_and_chisel_gating_20261201.md) | 32 分区 `accumulate_bank` + `BloomFilter` 字门控 + `DecodeChannels` 15b 门控 | 8.983 | 8.320 | 10.263 | `1.222× / 1.240× / 1.188×` |
| 路线 B3：分图前置银行化对齐（`F1`） | [TNO0019](./TNO0019_partition_cost_bugfix_and_static_sparsity_prior_20261202.md) | `--pre-bank-accumulate` 剥离 `32,454` 个幽灵计数反馈锥（消减 `barrier_slack`） | 8.133 | 7.596 | 9.065 | `1.071× / 1.062× / 1.098×` |
| 路线 C：RepCut 屏障快速路径（`C123e`） | [TNO0020](./TNO0020_repcut_runtime_barrier_and_sparse_dispatch_20261202.md) | `eval_step` 单屏障融合 + 单行 Epoch + 空更新快跳 + 零争用输入脏标志 | 7.359 | 6.826 | 8.287 | `1.105× / 1.113× / 1.094×`² |
| 路线 D：`P08` `DiffRat` CModel + `Mux1H`（`D12`） | [TNO0021](./TNO0021_p08_diff_rat_cmodel_and_scalar_mux1h_20261202.md) | `DiffRatStateBuffer` CModel + 分区内 `≤64b` `Mux1H` 8 字节稀疏表读 | 6.779 | 6.351 | 7.721 | `1.087× / 1.077× / 1.075×` |
| Direction 2：内生零魔数后切削峰（`E2f`） | [TNO0022](./TNO0022_postcut_materialized_seed_and_local_refinement_20261202.md)–[TNO0023](./TNO0023_endogenous_zero_magic_postcut_and_p08_dpi_offload_20261203.md) | 物化 `J_mat` 精确增量 + Schur 凸对偶梯度 + `P08` 有状态 DPI 分流至 `P26` | 6.404 | 6.020 | 7.321 | `1.059× / 1.055× / 1.055×` |
| 路线 F：跨拍 `negedge+posedge` 单屏障融合（`F12`） | [TNO0025](./TNO0025_cross_cycle_negedge_posedge_barrier_fusion_20261203.md) | 零样本不动点证明（`<0.8s`）+ 每拍 `2→1` 屏障融合 + 标定 `__rdtsc()` | 5.550 | 5.107 | 6.364 | `1.169× / 1.188× / 1.158×` |
| **路线 G：发射器协同 + 单屏障静态后切（`G2f`）** | [TNO0026](./TNO0026_emitter_coopt_parallel_emit_and_fused_postcut_20261203.md) | `>64b` 宽 `Mux1H` + 多端口入口门控 + 32 线程 `emit`（`4.74×`）+ `--fused-barrier` | **5.558**³ | **5.247**³ | **6.433**³ | **`1.043× / 1.033× / 1.036×`**（24/24 胜 `F12`） |

¹ 路线 A 同轮 `A → B` 实测 `11.801→11.05s / 10.910→10.436s / 13.319→12.592s`；表中 `10.98 / 10.31 / 12.19s` 为路线 B 同轮全大页复测基线。  
² 路线 C 同轮相对冻结 `F1`（`8.041 / 7.523 / 9.019s`）实测 `1.093× / 1.102× / 1.088×`（表中列相对 `B3` 报告中位数比值）。  
³ 白天同轮 `F12` 对照中位数为 `5.802 / 5.442 / 6.670 s`，`G2f` 在全部 `24/24` 个配对组胜出；`G2f` 单次最优已达 **`5.481 s`（`18.24 kHz`）/ `5.134 s`（`19.48 kHz`）/ `6.349 s`（`15.75 kHz`）**，在 `E2f` 之后两步累计再提速 **`1.221× / 1.227× / 1.202×`**，全流程 `emit` 墙钟同步从 `408.73 s` 降至 `86.29 s`（**`4.74×`**）。

---

## 二、时间顺序实验记录总索引（`TNO0001` – `TNO0026`）

> 注：下表“状态”列中标注的 **默认启用** 指在 `G2f` 一键式实验主线（`make xs_grhsim_g2f` / `make xs_grhsim_g2f_perf`）中默认开启；阶段性推进期间，保守正式入口 `make xs_grhsim` / `make xs_grhsim_perf` 维持原始纯 RTL 默认配置不变以供基线对照。

| 记录 | 日期 | 状态 | 内容摘要 |
|---|---|---|---|
| [TNO0001](./TNO0001_bpu_dpi_prototype_20261126.md) | 2026-11-26 | 原型基线 | BPU 自动 RTL 状态转移转译 DPI 原型：单线程 CoreMark −1.37%，定位早期 32 分区 RepCut 两处故障并建立 `node030` NUMA1 + ASLR 关闭 + NEMU 99,999 条对拍基准规范 |
| [TNO0002](./TNO0002_bpu_handwritten_cmodel_v1_20261126.md) | 2026-11-26 | 已演进 | 从 Chisel 语义手写 BPU CModel 初版：覆盖 2,113 输入 / 473 输出端口与 194 个间接 SRAM 测试口，修复高相位异步复位撤销 SC 读旁路问题，通过百万拍随机与定向锁步对拍 |
| [TNO0003](./TNO0003_bpu_cmodel_semantic_audit_20261126.md) | 2026-11-26 | 已合入 | 从公开端口可观测性重审手写 BPU CModel：穷举证明 `CommonHR` 8 项队列可缩至 2 份历史、主 RAS 载荷共享与投机写使能拆分等 6 项等价化简，定位并修复原始手写版 RAS 前驱指针采样条件缺陷 |
| [TNO0004](./TNO0004_bpu_cmodel_behavior_simplification_20261126.md) | 2026-11-26 | 已合入 | 第二轮手写 BPU 行为精简：完成 TAGE/ITTAGE 折叠历史增量更新、SC 阈值与槽位压缩等 10 项内部化简（累计 16 项），单体吞吐量再提升约 2.5% |
| [TNO0005](./TNO0005_bpu_cmodel_v2_performance_20261127.md) | 2026-11-27 | **默认启用** | `XS_BPU_MODEL=cpp`（`chisel-cmodel-v2`）正式发布测速：BPU 单体相对纯 RTL 加速 `3.72×–3.85×`（24/24 胜）；诊断 `CPU120–127` 外部抢占后换核复测，32 分区整机 CoreMark 加速 `1.1248×` |
| [TNO0006](./TNO0006_post_bpu_v2_module_hotspot_profile_20261129.md) | 2026-11-29 | 诊断选型 | BPU v2 后的全片 RTL 模块热点剖析：单线程可归属样本前三为 `Rob.sv`（`3.2%–4.2%`）、`VectorDecodeChannel.sv`（`1.8%–1.9%`）、`Ftq.sv`；32 分区最慢线程 `P29` 有 `9.70%` 周期落在入口扫描 `eval_with_input_changes`，确立 ROB 写回元数据为下一靶点 |
| [TNO0007](./TNO0007_rob_wb_meta_dense_cmodel_20261129.md) | 2026-11-29 | 过渡版 | ROB 三个调试写回字段（`debug_lqIdx / sqIdx / exuData`）稠密整表 DPI 原型：单线程 `1.014×–1.020×`、32 分区 `1.010×–1.032×`，暴露每拍拷入拷出 `3,080 B` 稠密接口的带宽瓶颈与 Wolvrix DPI 稀疏写限制 |
| [TNO0008](./TNO0008_wolvrix_dpi_fix_and_rob_sparse_wb_20261129.md) | 2026-11-29 | **编译器修复** | 修复 Wolvrix `ingest.cpp`（DPI 参数前置求值）与 `activity_schedule.cpp`（稀疏 `MemoryWritePort` 计算依赖），将 ROB CModel 切换为 `592b → 64b` 稀疏掩码仲裁驱动 95 个原位数组写口，`node029` 初测 32 分区 MicroBench / Linux 加速 `1.096× / 1.130×` |
| [TNO0009](./TNO0009_rob_sparse_wb_node030_retest_20261129.md) | 2026-11-29 | **默认启用** | `XS_ROB_WB_META_MODEL=cpp` 在 `node030` 固定核八对复测：单线程加速 `1.029×–1.038×`（22/24 胜），32 分区加速 `1.1050×–1.1402×`（24/24 全胜，CoreMark 达 `9,156 cyc/s`） |
| [TNO0010](./TNO0010_ssit_valid_cmodel_20261130.md) | 2026-11-30 | 默认关闭 | `SSIT.valid_array` CModel 实验：单线程 CoreMark 微增 `1.022×`，但自由重切分下 32 分区 24/24 对回退（walltime `+12.1%–15.3%`），保持默认 `rtl` |
| [TNO0011](./TNO0011_ssit_fixed_partition_ablation_20261130.md) | 2026-11-30 | 机制归因 | 固定 `287,757` 个公共原子分区复测 `SSIT` CModel：24/24 对消除重切分回退（相对自由切分缩短 `10.7%–13.7%`），证明 `TNO0010` 退化源于 `Mt-KaHyPar` 全局布局扰动，确立后续 **公共原子投影固定切分消融** 方法论 |
| [TNO0012](./TNO0012_rob_sparse_wb_fixed_partition_20261130.md) | 2026-11-30 | 机制归因 | ROB 稀疏写回固定分区 vs 独立切分三臂复测：独立切分快 `1.100×–1.143×`，而强行投射旧 RTL 标签会把跨 4 个分区的 `984` 个旧原子合并进 `ASC` 并压在最重核 `P31`（慢 `12%–13%`），揭示多分区分散数组坍缩为单点 DPI 的结构风险 |
| [TNO0013](./TNO0013_cmodel_candidate_boundary_audit_20261130.md) | 2026-11-30 | 诊断审计 | ROB 后的全片 1,982 个 SV 文件归因与 `P25` 慢核二次剖析：`eval` 占 `91%`、`update_push` 占 `8%–9%`，具名模块高度分散（`Dispatch ~5%`、`LogPerfEndpoint ~5%`），警示跨区耦合模块单点 CModel 化的边界成本 |
| [TNO0014](./TNO0014_dispatch_uop_sel_iq_cmodel_20261201.md) | 2026-12-01 | 默认关闭 | `Dispatch` 队列选择 CModel（单调用与五队列族拆分）三臂实验：跨区排序候选扇入导致 32 分区配对回退 `0.961×–0.969×`（23/24 慢），证伪跨多核耦合控制逻辑的 CModel 收益，保持默认 `rtl` |
| [TNO0015](./TNO0015_repcut_sender_dirty_and_boundary_bundle_20261201.md) | 2026-12-01 | **默认启用** | 冻结分区下的 RepCut 发送端脏门控与 `2,048` 位边界分块四臂消融：单开任一项均因宽包全写或端口膨胀变慢，**两项联开**同时省去冷块探测与拷贝，显著压低 `global_update` |
| [TNO0016](./TNO0016_static_width_hyperedge_and_endpoint_cap_20261201.md) | 2026-12-01 | 默认关闭 | 位宽感知状态超边权重与单分区通信端点峰值约束实验：虽降低跨区通信量，但破坏计算均衡使 `part_eval` 增加 `+0.54–1.60 s`（整机 `0.889×–0.950×`），确立“静态超图不宜为降通信牺牲求值均衡”准则 |
| [TNO0017](./TNO0017_logperf_sink_split_and_dispatch_closure_20261201.md) | 2026-12-01 | **默认启用** | `LogPerfEndpoint` 从千条打包拆分为 `35,064` 条独立打印 sink 四臂实验：解除跨模块计数器强行同核捆绑，稀疏 ROB 路线加速 `1.058×–1.069×`（`Δwall -0.67~-0.75 s`），并正式终结 `Dispatch` CModel 支线 |
| [TNO0018](./TNO0018_repcut_accumulate_bank_and_chisel_gating_20261201.md) | 2026-12-01 | **默认启用** | 路线 B：Wolvrix 32 分区 `accumulate_bank`（收拢 `32,366` 个计数器，`.text -11.3 MB`）+ Chisel `BloomFilter` 64 字门控（IR 操作 `-99.2%`）+ `DecodeChannels` 15 位向量门控，整机提速 `1.188×–1.240×` 进入 `8.3–10.3 s` |
| [TNO0019](./TNO0019_partition_cost_bugfix_and_static_sparsity_prior_20261202.md) | 2026-12-02 | **默认启用 (`F1`)** | 路线 B3 分层消融：隔离确定性修复 `--pre-bank-accumulate`（`F1`，剥离 `32,454` 个幽灵计数锥），24/24 全胜提速 `1.062×–1.098×`；同时验证纯静态门控稀疏度先验 `P` 在受控对照下 44/48 胜出及 `F2/F3` 的通信膨胀副作用 |
| [TNO0020](./TNO0020_repcut_runtime_barrier_and_sparse_dispatch_20261202.md) | 2026-12-02 | **默认启用** | 路线 C（`C123e`）：RepCut 运行时 `eval_step` 屏障二合一、单缓存行 `PhaseSense`、零输出变化快跳与零争用阶段输入脏标志，并修复分区内稀疏批分派在宽度 `>64` 时的级联重排退化，整机再提速 `1.088×–1.102×` |
| [TNO0021](./TNO0021_p08_diff_rat_cmodel_and_scalar_mux1h_20261202.md) | 2026-12-02 | **默认启用** | 路线 D（`D12`）：基于 `P08` 215 批次 `RDTSC` 与全片原子归属审计，实现零外部锥拖入的 `DiffRatStateBuffer` CModel（20 万拍含异步复位锁步零误差）与 `≤64b` `Mux1H` 8 字节稀疏表读，固定切分 `2×2` 消融提速 `1.075×–1.087×` |
| [TNO0022](./TNO0022_postcut_materialized_seed_and_local_refinement_20261202.md) | 2026-12-02 | 框架落地 | Direction 2 初版（`E1/E2/E12/E2b`）：构建物化复制代价 `J_mat` 评分、多 seed 选种、`postcut_refine` 局部迁移与 `--objcache` 分区增量编译缓存，暴露手工参数导致 `P08` 未被解锁的结构瓶颈 |
| [TNO0023](./TNO0023_endogenous_zero_magic_postcut_and_p08_dpi_offload_20261203.md) | 2026-12-03 | **默认启用** | Direction 2 去魔数内生闭环（`E2c → E2f`）：消除全部手工超参，用 Schur 凸对偶梯度、精确二阶 `ΔJ_mat`、动态锥门控稀疏缩放与多输出有状态 DPI 原子分流（将 `P08` 的 `xs_diff_rat_step` 迁至 `P26`），24/24 全胜推进至 `6.40 / 6.02 / 7.32 s` |
| [TNO0024](./TNO0024_post_e2f_bottleneck_audit_and_p012_roadmap_20261203.md) | 2026-12-03 | 诊断与规划 | `E2f` 后的逐半步屏障探针诊断与路线图：量化 `negedge` 纯开销 `0.94–1.07 s`（99.99% 零输出翻转）、证伪 `DecodeStage` 优化上限（`< 0.18 s`）、发现 `16,996` 个 `>64b` 宽掩码 `Mux1H` 漏网热点，确立 `P0（Route F）→ P1/P2（Route G）` 路线 |
| [TNO0025](./TNO0025_cross_cycle_negedge_posedge_barrier_fusion_20261203.md) | 2026-12-03 | **默认启用** | 路线 F（`F12`）：零样本静态证明全片 `clock=0` 零值不动点（耗时 `< 0.8 s`），实现 100% 等价的跨拍 `negedge(t-1)+posedge(t)` 单屏障融合（含动态回退护栏）与标定 `__rdtsc()` 计时，零重编译直降 `-0.94 ~ -1.07 s`（`1.158×–1.188×`） |
| [TNO0026](./TNO0026_emitter_coopt_parallel_emit_and_fused_postcut_20261203.md) | 2026-12-03 | **默认启用** | 路线 G（`G2f`）：实现 `>64b` 宽 `Mux1H` 稀疏表读 + 多端口入口门控、诊断剔除 `G12` 跨 CCD 字级掩码回退、实现 32 单元并行 `emit`（`408.73s → 86.29s`，`4.74×`）及纯静态 `--fused-barrier` 边际秩加权后切微调，24/24 胜 `F12` |

---

## 三、核心代码、构建开关与归档样本索引

### 1. 高层行为 CModel 与 Chisel 等价改写
- **前端 BPU CModel v2**（`XS_BPU_MODEL=cpp`，默认启用）：[tools/bpu/cmodel/](../../tools/bpu/cmodel/) · 锁步校验与说明见 [TNO0002](./TNO0002_bpu_handwritten_cmodel_v1_20261126.md)–[TNO0005](./TNO0005_bpu_cmodel_v2_performance_20261127.md)
- **ROB 写回元数据稀疏仲裁 CModel**（`XS_ROB_WB_META_MODEL=cpp`，默认启用）：[tools/rob_wb_meta/](../../tools/rob_wb_meta/) · [scripts/xs_rob_wb_meta.py](../../scripts/xs_rob_wb_meta.py)
- **`DiffRatStateBuffer` 高层 CModel**（`XS_DIFF_RAT_MODEL=cpp`，默认启用）：[tools/diff_rat_buffer/](../../tools/diff_rat_buffer/) · [scripts/xs_diff_rat_buffer.py](../../scripts/xs_diff_rat_buffer.py)
- **对照归档 CModel（默认关闭，保留 `rtl`）**：`SSIT`（[tools/ssit_valid/](../../tools/ssit_valid/)，见 [TNO0010](./TNO0010_ssit_valid_cmodel_20261130.md)）· `Dispatch`（[tools/dispatch_cmodel/](../../tools/dispatch_cmodel/)，见 [TNO0014](./TNO0014_dispatch_uop_sel_iq_cmodel_20261201.md)）
- **Chisel 空闲翻转消除与 `LogPerf` 拆根**：[FDP.scala](../../testcase/xiangshan/src/main/scala/xiangshan/mem/prefetch/FDP.scala)（`BloomFilter`）· [DecodeChannels.scala](../../testcase/xiangshan/src/main/scala/xiangshan/backend/vector/Decoder/DecodeChannels.scala) · [LogUtils.scala](../../testcase/xiangshan/utility/src/main/scala/utility/LogUtils.scala) · [PerfCounterUtils.scala](../../testcase/xiangshan/utility/src/main/scala/utility/PerfCounterUtils.scala)

### 2. 分图建模与纯静态后切削峰（`tools/grhsim32/`）
- **前置银行化对齐与静态稀疏先验**：[initial_graph.hpp](../../tools/grhsim32/initial_graph.hpp) · [frontend.cpp](../../tools/grhsim32/frontend.cpp) · [static_sparsity_prior.hpp](../../tools/grhsim32/static_sparsity_prior.hpp) · [state_hold_analysis.hpp](../../tools/grhsim32/state_hold_analysis.hpp)
- **去魔数物化代价与单屏障后切微调**：[postcut_model.hpp](../../tools/grhsim32/postcut_model.hpp) · [postcut_export.hpp](../../tools/grhsim32/postcut_export.hpp) · [postcut_refine.cpp](../../tools/grhsim32/postcut_refine.cpp)（`--fused-barrier`）
- **流水线编排、一键式 `G2f` 入口与 `--objcache` 增量构建**：[Makefile](../../Makefile)（`make xs_grhsim_g2f` / `make xs_grhsim_g2f_perf` / `make xs_grhsim_g2f_build`）· [scripts/grhsim32.py](../../scripts/grhsim32.py) · 回归测试 [scripts/test_grhsim32.py](../../scripts/test_grhsim32.py)

### 3. Wolvrix C++ 发射器与 RepCut 多核运行时（`wolvrix/`）
- **分区内代码生成（宽/标量 `Mux1H` 稀疏表读、多端口入口门控、稀疏批分派、向量累加 Bank）**：[grhsim_cpp.cpp](../../wolvrix/lib/emit/grhsim_cpp.cpp)
- **RepCut 包生成、32 线程并行 `emit`、零值不动点证明与跨拍单屏障融合运行时**：[verilator_repcut_package.cpp](../../wolvrix/lib/emit/verilator_repcut_package.cpp) · 单测 [test_emit_grhsim_repcut_package.cpp](../../wolvrix/tests/emit/test_emit_grhsim_repcut_package.cpp)
- **XiangShan 宿主驱动与跨拍融合安全快路径**：[emu.cpp](../../testcase/xiangshan/difftest/src/test/csrc/emu/emu.cpp)

### 4. 随目录归档的配对测速原始样本（`./data/`）
[TNO0005 BPU v2 样本](./data/TNO0005_bpu_v2_samples.csv) · [TNO0021 Route D 四臂 96 样本](./data/TNO0021_route_d_samples.csv) · [TNO0023 Direction 2 (`E2f`) 样本](./data/TNO0023_e2f_samples.csv) · [TNO0025 Route F 四臂 96 样本](./data/TNO0025_route_f_samples.csv) · [TNO0026 Route G (`G0/G12/G12f`) 消融样本](./data/TNO0026_route_g12_ablation_samples.csv) · [TNO0026 Route G (`F12/G2/G2f`) 终测样本](./data/TNO0026_route_g2_samples.csv)

---

## 四、后续增量记录速查

后续在此分支继续推进实验（无论正向合入还是负向证伪）时：
1. 按 [RULES.md](./RULES.md) 取下一个顺延编号（下一篇为 `TNO0027_<topic>_<YYYYMMDD>.md`），一轮独立闭环实验对应一篇短文，不回改历史 `TNO` 结论；
2. 将配对测速 CSV（如有）拷入 `./data/TNO0027_*.csv`，所有内部链接一律使用相对路径；
3. 在本文件第 二 节表格末尾追加一行（若刷新最优默认基线，同步在第一、三节补充一行）。

本系列从父仓 `18eb3d3`（承接 [ARMOR 与单模型 GrhSIM 评估](../armor_grhsim/README.md) 的 `accumulate_bank` 基线）、Wolvrix `8977612`（及稀疏 DPI 修复 `2e52b13`）开始。完整中间产物、二进制与诊断日志保存在本地 `build/` 目录；早期草稿原文仍保留在 `pdocs/draft/` 以兼容历史引用。
