# XiangShan 32 分区 GrhSIM 协同加速记录（`xs_grhsim32_opt`）

本目录记录 XiangShan 单核 `DefaultConfig` 的 CModel、分区、代码生成和 32 线程运行时优化。**更新到 2026-12-17，当前有完整验收数据的版本为 wallJ**，外层 `05af729`、Wolvrix `68d06ef`。在 node030 上用 `make xs_grhsim_wallj_build` 构建性能产物，再用 `make run_xs_grhsim_wallj_perf` 计时。

[wallJ 结果与构建开销](./TNO0064_wall_j_acceptance_20261217.md) · [离线交互图](./data/TNO0064_wall_j_profile.html) · [逐拍瓶颈](./TNO0065_wall_j_critical_path_20261217.md) · [复现命令与离线复算](./TNO0066_wall_j_reproduction_20261217.md) · [样本来源](./data/TNO0066_sources.csv) · [归档规则](./RULES.md)

## 当前结果

**相对同场 wallE，独立训练和重划的 wallJ 吞吐提升 8.62%，固定 200k 周期耗时减少 7.93%。** 冻结 wallE 的分区、核映射和 profile 后加速 1.0832×。两种比较均为 18/18 胜。

| 负载 | wallE kHz | 固定 J kHz | 重划 J kHz | 固定加速 | 重划加速 | 重划节省 ms |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| CoreMark | 38.82 | 42.05 | 42.25 | 1.0828× | 1.0877× | 415.6 |
| MicroBench | 41.52 | 44.68 | 44.66 | 1.0766× | 1.0740× | 330.7 |
| Linux | 32.42 | 35.36 | 35.61 | 1.0903× | 1.0969× | 545.2 |

- **测量条件**为 node030 NUMA 1、CPU 96–127、在线 NEMU DiffTest，三臂交错执行 54 次。每负载 199,999 条轨迹一致，各臂 1T/32T 的 35,064 条 PERF 均对齐。wallJ 只有一次完整重建，六个计时组衡量本次运行波动。
- **构建**从 DCE 检查点开始，包含两阶段 PGO。wallJ 耗时 405.49 s，Stage 2 为 92.76 s，ELF `.text` 从 69.665 降至 64.663 MiB。两份 E 参考构建分别为 408.97、393.96 s。主机负载不同，现有数据未见明显构建增长。
- **剩余瓶颈**集中在多个分区的组合计算。单独插桩显示，最后发布的核在工作期间有 78.0%–80.2% 的采样落在组合计算。每拍最慢核会轮换，不能把分区求值与最大累计工作之差全部算成同步开销。

## 按问题阅读

| 要查的内容 | 入口 |
| --- | --- |
| 三个 CModel 和静态分图各带来多少收益 | [四臂整机对照](./TNO0049_cmodel_activity_controls_20261210.md)，[BPU](./TNO0005_bpu_cmodel_v2_performance_20261127.md)，[ROB](./TNO0009_rob_sparse_wb_node030_retest_20261129.md)，[模型边界审计](./TNO0013_cmodel_candidate_boundary_audit_20261130.md) |
| Route H 到 L 试了什么，哪些改动保留下来 | [接收端拉取](./TNO0028_route_h_receiver_pull_20261204.md)，[冷事件与时钟](./TNO0029_route_i_cold_sinks_20261204.md)，[Route J 起点](./TNO0030_route_j1_comove_20261204.md)，[回到 I5](./TNO0042_route_i_consolidation_20261207.md) |
| 为什么 8 个初划、16 个重划候选，训练窗口与评测为何不同 | [P22d 默认值沿革](./TNO0046_p22d_communication_20261208.md)，[分桶](./TNO0047_pgo_buckets_20261209.md)，[并行求解](./TNO0058_parallel_solves_20261215.md) |
| Mux1H 固定布局有收益，为什么重建曾回退 | [早期重建](./TNO0056_mux1h_rebuild_20261214.md)，[两阶段计价](./TNO0057_two_stage_activity_20261214.md)，[三次独立重建](./TNO0058_parallel_solves_20261215.md) |
| wallE、wallRepeat、wallJ 之间改了什么 | [E 与独立复建](./TNO0059_wall_e_sparse_commit_20261216.md)，[F](./TNO0060_wall_f_compute_20261216.md)，[G](./TNO0061_wall_g_readers_20261216.md)，[H](./TNO0062_wall_h_reductions_20261216.md)，[I 的负结果](./TNO0063_wall_i_wait_order_20261217.md)，[J](./TNO0064_wall_j_acceptance_20261217.md) |

---

## 一、端到端性能里程碑

### 1. 早期 100k 基线和 G2f（截至 2026-12-03）

以下是首批记录的历史口径。主要在 node030 NUMA 1 使用 CPU 96–127，例外见各场原文。XiangShan 单核 `DefaultConfig`，运行前 `100,000` 个客体周期（报告 `100,001` cycles），**实时在线开启 NEMU DiffTest**（CoreMark / MicroBench / Linux 启动前段各对拍 `99,999` 条提交记录），关闭 ASLR，私有代码/数据页绑定 `NUMA1` 且监控 SMT 同胞核（`CPU288–319`）空闲率 `> 98%`。同轮加速比均采用 AB/BA 或 Williams 平衡拉丁方 8 组配对中位数（跨天绝对秒数受宿主背景负载存在约 `3%–4%` 漂移，结论一律以同轮同组配对比值为准）。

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

¹ 路线 A 同轮 `A → B` 实测 `11.801→11.05s / 10.910→10.436s / 13.319→12.592s`。表中 `10.98 / 10.31 / 12.19s` 为路线 B 同轮全大页复测基线。

² 路线 C 同轮相对冻结 `F1`（`8.041 / 7.523 / 9.019s`）实测 `1.093× / 1.102× / 1.088×`（表中列相对 `B3` 报告中位数比值）。

³ 白天同轮 `F12` 对照中位数为 `5.802 / 5.442 / 6.670 s`，`G2f` 在全部 `24/24` 个配对组胜出。`G2f` 单次最优已达 **`5.481 s`（`18.24 kHz`）/ `5.134 s`（`19.48 kHz`）/ `6.349 s`（`15.75 kHz`）**，在 `E2f` 之后两步累计再提速 **`1.221× / 1.227× / 1.202×`**，全流程 `emit` 墙钟同步从 `408.73 s` 降至 `86.29 s`（**`4.74×`**）。

### 2. 从 G2f 到 P22d（100k）

本节和下一节列出**候选的外部墙钟中位数**。加速比先在同场同负载的每一组内用基线时间除以候选时间，再取中位数，最后对三个负载取几何平均。胜场按三负载的配对数统计。不同场次的机器负载、编译器和布局会变，不能用相邻行秒数推导增量，也不将多行加速相乘。

| 记录 | 同场基线 → 候选 | CoreMark s | MicroBench s | Linux s | 配对加速 | 胜场 |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| [TNO0028](./TNO0028_route_h_receiver_pull_20261204.md) | G2f → H3，node031 | 4.981 | 4.727 | 5.729 | 1.0764× | 24/24 |
| [TNO0029](./TNO0029_route_i_cold_sinks_20261204.md) | H3 → I5，四臂复测 | 4.176 | 3.806 | 4.865 | 1.1861× | 24/24 |
| [TNO0031](./TNO0031_route_j2_guarded_refine_20261204.md) | I5 → J2，后撤下 | 4.127 | 3.745 | 4.858 | 1.0130× | 18/18 |
| [TNO0037](./TNO0037_route_l2_balance_20261205.md) | I5 → L2，静态重划 | 5.086 | 4.409 | 5.876 | 0.9716× | 3/18 |
| [TNO0044](./TNO0044_pgo_local_and_global_20261208.md) | 清理版 I5 → 局部 PGO | 3.995 | 3.658 | 4.706 | 1.0468× | 18/18 |
| [TNO0045](./TNO0045_pgo_statement_dpi_20261208.md) | 清理版 I5 → P22d | 3.797 | 3.485 | 4.621 | 1.1467× | 18/18 |
| [TNO0046](./TNO0046_p22d_communication_20261208.md) | Make 版 → 通信校准和 16 候选 | 4.085 | 3.831 | 4.847 | 1.0418× | 18/18 |

Route H 在 node031 运行。Route I、J1–J3 有部分组切换过核集，详见[各组 CPU](./data/TNO0066_other_cpu_groups.csv)。从 J4 起，新增主表样本都使用 node030 CPU 96–127。早期 Route J 研究分区迁移，后期 wallJ 研究生成器和线程分发，两者独立。

### 3. 分桶 PGO 到 wallJ（200k）

正式评测在 [TNO0047](./TNO0047_pgo_buckets_20261209.md) 扩到 200k，训练仍为每镜像预热 16k、采样 84k。两类周期数不混算。表内每行选取一个可追溯场次，另有失败重建、复测与诊断记录可按编号展开。

| 记录 | 同场基线 → 候选 | CoreMark s | MicroBench s | Linux s | 配对加速 | 胜场 |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| [TNO0047](./TNO0047_pgo_buckets_20261209.md) | 双负载标量 → 分桶相位 | 7.579 | 6.871 | 9.558 | 1.0269× | 18/18 |
| [TNO0048](./TNO0048_native_pgol_refine_20261209.md) | 分桶相位 → 原生探针 | 7.325 | 6.673 | 8.733 | 0.9887× | 5/18 |
| [TNO0050](./TNO0050_cold_commit_accumulate_20261211.md) | 原生探针 → 稀疏累加重划 | 6.926 | 6.418 | 8.462 | 1.0412× | 18/18 |
| [TNO0052](./TNO0052_cutmemread_v22_20261211.md) | 仅 CCX 映射 → 可切读口 V2.2 | 7.718 | 7.014 | 9.222 | 1.0397× | 18/18 |
| [TNO0053](./TNO0053_dce_v23_20261212.md) | V2.2 → V2.3 DCE | 7.172 | 6.786 | 8.538 | 1.0427× | 17/18 |
| [TNO0054](./TNO0054_bitmask_boundary_20261213.md) | V2.3 DCE → P0.1 | 6.089 | 5.899 | 7.373 | 1.0394× | 18/18 |
| [TNO0055](./TNO0055_p3_p4_compute_20261213.md) | P0.1 → P3 | 6.833 | 6.381 | 8.426 | 1.0386× | 18/18 |
| [TNO0055](./TNO0055_p3_p4_compute_20261213.md) | P3 → P4，固定 | 5.774 | 5.383 | 7.059 | 1.0139× | 18/18 |
| [TNO0056](./TNO0056_mux1h_rebuild_20261214.md) | P4 → 早期 Mux1H 重建 A | 6.052 | 5.795 | 7.613 | 0.9758× | 3/18 |
| [TNO0057](./TNO0057_two_stage_activity_20261214.md) | P4 → 稳定求解 B | 6.311 | 6.122 | 7.592 | 1.0354× | 16/18 |
| [TNO0058](./TNO0058_parallel_solves_20261215.md) | P4 → 并行求解 finalC | 5.421 | 5.214 | 6.465 | 1.0639× | 18/18 |
| [TNO0059](./TNO0059_wall_e_sparse_commit_20261216.md) | finalC → wallE | 5.328 | 4.979 | 6.398 | 1.0535× | 18/18 |
| [TNO0062](./TNO0062_wall_h_reductions_20261216.md) | wallENear → wallHRepeat | 4.773 | 4.515 | 5.631 | 1.0685× | 18/18 |
| [TNO0064](./TNO0064_wall_j_acceptance_20261217.md) | wallE → wallJ | 4.734 | 4.478 | 5.617 | 1.0862× | 18/18 |

[并行求解三次独立重建](./TNO0058_parallel_solves_20261215.md) 相对 P4 的配对加速为 1.0639–1.0715×。[wallE 与 wallRepeat](./TNO0059_wall_e_sparse_commit_20261216.md) 对 finalC 分别为 1.0535×、1.0599×。进入 F 至 J 阶段后，每场都重新测量自己的基线。[固定 H 到固定 J](./TNO0064_wall_j_acceptance_20261217.md) 的独立增量是 1.0179×，该场开启了硬件采样。

---

## 二、时间顺序实验记录总索引（`TNO0001` – `TNO0066`）

旧表中的“默认启用”指当时的 G2f 实验入口。通用 `make xs_grhsim` 默认走纯 RTL 功能检查。新建 P22d 性能配置在相应条件下默认并行求解。[wallJ 专用入口](../../docs/grhsim32.md#wallj-make-targets) 已包含 [TNO0066](./TNO0066_wall_j_reproduction_20261217.md) 所列的六项附加开关。

### 1. CModel 与 G2f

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

### 2. 静态路线 H 到 L、I5 整理与二进制前端

| 记录 | 日期 | 状态 | 主题与结论 |
| --- | --- | --- | --- |
| [TNO0027](./TNO0027_g2f_pipeline_and_replay_20261203.md) | 2026-12-03 | 工程接入 | **G2f 的正式入口、线程安全与构建路径**。分离普通与性能入口，修复日志交错和跨拍收尾，重放直接发射并行编译 |
| [TNO0028](./TNO0028_route_h_receiver_pull_20261204.md) | 2026-12-04 | 运行时 | **Route H · 接收端拉取与门控锁存器复制**。相对 G2f 为 1.0764×，主要收益来自移除单独的全局推送，历史场次在 node031 |
| [TNO0029](./TNO0029_route_i_cold_sinks_20261204.md) | 2026-12-04 | 静态基线 | **Route I · 冷事件、时钟折叠与单次求值**。I5 对 H3 为 1.1861×，全局稀疏提交 I3 回退 |
| [TNO0030](./TNO0030_route_j1_comove_20261204.md) | 2026-12-04 | 未保留 | **J1 · 保护寄存器组并迁移共享锥**。实际数组从 437 增至 447，峰值机器码增大，三负载均回退 |
| [TNO0031](./TNO0031_route_j2_guarded_refine_20261204.md) | 2026-12-04 | 实验正向 | **J2 · 限制共享锥的迁入成本**。对 I5 为 1.0130×，18/18 胜，后续撤下依赖多项阈值的搜索 |
| [TNO0032](./TNO0032_route_j3_reduction_cost_20261204.md) | 2026-12-04 | 未保留 | **J3 · 将拼接归约降本计入切前模型**。消去部分译码副本，关键工作迁至 P17，0/18 胜 I5 |
| [TNO0033](./TNO0033_route_j4_fused_union_20261204.md) | 2026-12-04 | 未保留 | **J4 · 融合并集与数组碰撞检查**。稳定了存储转换，对 I5 约持平，对 J2 为 0.9859× |
| [TNO0034](./TNO0034_route_k_mem_to_reg_20261205.md) | 2026-12-05 | 未保留 | **K1、K2 · 浅表展开与隔离容量**。额外展开 7 个队列，独占分区从 2 增至 3，P05 拖尾 |
| [TNO0035](./TNO0035_route_k_lpt_20261205.md) | 2026-12-05 | 未保留 | **K3、K4 · 消除隔离项后的切片开销**。展开 21 个存储后 32 区均可用，下降沿保护切片从 11 增至 20,759 |
| [TNO0036](./TNO0036_route_l1_guard_masks_20261205.md) | 2026-12-05 | 部分保留 | **L1 · 固定 K3 的发布掩码、快照与时钟证明**。同布局快 1.4025×，仍落后于 I5，保留可复用的后端修复 |
| [TNO0037](./TNO0037_route_l2_balance_20261205.md) | 2026-12-05 | 实验对照 | **L2 · 32 个普通分区的静态均衡**。重选并精化后比 L1 快 1.1724×，对 I5 为 0.9716× |
| [TNO0038](./TNO0038_route_l3_activity_20261205.md) | 2026-12-05 | 未保留 | **L3 · 状态翻转与通信估算**。总求值下降，最长线程增大，对 L2 为 0.9481× |
| [TNO0039](./TNO0039_route_l3b_wakeup_20261205.md) | 2026-12-05 | 未保留 | **L3b · 分包唤醒概率与接收上限**。对 L2 为 1.0004×，P13 在 18 组中都最慢 |
| [TNO0040](./TNO0040_route_l3c_migration_20261206.md) | 2026-12-06 | 未保留 | **L3c · 接收计价与迁出资格**。P13 减负，P24 和 P16 接替长尾，对 L2 为 0.9948× |
| [TNO0041](./TNO0041_route_l4_cold_prior_20261206.md) | 2026-12-06 | 未保留 | **L4、L4b · 冷锥先验与静态体积约束**。纯静态计价低估活跃核，两轮均未超过 L2 |
| [TNO0042](./TNO0042_route_i_consolidation_20261207.md) | 2026-12-07 | 已合入 | **回到 I5 并保留通用修复**。同编译器复测约持平，去掉重复选表和存储重放 |
| [TNO0043](./TNO0043_binary_grh_build_20261207.md) | 2026-12-07 | 构建 | **前端、建图与二进制 GRH 检查点**。验证四份导出逐字节一致，二进制输入的建图墙钟 199.55 秒 |

### 3. 两阶段 PGO、通信与代码体积

| 记录 | 日期 | 状态 | 主题与结论 |
| --- | --- | --- | --- |
| [TNO0044](./TNO0044_pgo_local_and_global_20261208.md) | 2026-12-08 | 两阶段原型 | **从局部 PGO 校准到全局重划**。P1 局部校准快 1.0468×，第一版全局重划在 Linux 上回退 |
| [TNO0045](./TNO0045_pgo_statement_dpi_20261208.md) | 2026-12-08 | PGO 入口 | **P21 到 P22d · 发射语句与 DPI 计时**。P22d 对 I5 清理版为 1.1467×，当时使用 8 个重划候选 |
| [TNO0046](./TNO0046_p22d_communication_20261208.md) | 2026-12-08 | 已合入 | **P22d 工程复测、通信校准与 16 个候选**。区分参考二进制与 Make 重建，记录 ROB 版本和编译器差异 |
| [TNO0047](./TNO0047_pgo_buckets_20261209.md) | 2026-12-09 | 200k 起点 | **多负载校准与 32 桶相位互补**。200k 下分桶版对双负载标量版为 1.0269×，采样窗口仍为 84k |
| [TNO0048](./TNO0048_native_pgol_refine_20261209.md) | 2026-12-09 | 构建与维护 | **原生 PGOL 与增量精调**。16 份分配逐字节相同，精调 220.60 → 18.52 秒，单列原生探针结果 |
| [TNO0049](./TNO0049_cmodel_activity_controls_20261210.md) | 2026-12-10 | 独立诊断 | **静态先验、PGO 与三个 CModel 的交叉对照**。四种整包配置，区分模型、静态先验和重新分区的影响 |
| [TNO0050](./TNO0050_cold_commit_accumulate_20261211.md) | 2026-12-11 | 部分保留 | **冷事件、寄存器写回与稀疏累加**。稀疏累加和行成本校准对原生分桶版为 1.0412× |
| [TNO0051](./TNO0051_ccx_registered_reads_20261211.md) | 2026-12-11 | 结构诊断 | **四个 CCX、隔离项与可切内存读口**。强行解除隔离或直接切读口均比只改映射慢 |
| [TNO0052](./TNO0052_cutmemread_v22_20261211.md) | 2026-12-11 | 可选 | **CutMemRead V2.2 与读者集合压缩**。对 CCX 映射版为 1.0397×，共享拓扑并行精调 |
| [TNO0053](./TNO0053_dce_v23_20261212.md) | 2026-12-12 | 可选 | **全图 DCE 与 V2.3 重划修正**。独立保留无 DCE 对照，最终 DCE 组合对 V2.2 为 1.0427× |
| [TNO0054](./TNO0054_bitmask_boundary_20261213.md) | 2026-12-13 | 运行时 | **P0、P0.1 · 位掩码边界与输入基线更新**。固定布局 P0.1 对 V2.3 DCE 为 1.0394× |
| [TNO0055](./TNO0055_p3_p4_compute_20261213.md) | 2026-12-13 | 阶段基线 | **P3、P4 · 通信重估、冷热分离与稀疏分发**。同场 P4 对 P3 为 1.0139×，归档热代码减少 12.06 MiB |

### 4. Mux1H、并行求解与 wall 系列

| 记录 | 日期 | 状态 | 主题与结论 |
| --- | --- | --- | --- |
| [TNO0056](./TNO0056_mux1h_rebuild_20261214.md) | 2026-12-14 | 固定版有效 | **Mux1H 置位扫描与重建偏差**。固定布局快约 5%–6%，早期 16 候选独立重建未复现 |
| [TNO0057](./TNO0057_two_stage_activity_20261214.md) | 2026-12-14 | 方案选择 | **重划反馈消融与两阶段活动模型**。保留两阶段 PGO，活动率生成候选，计时用于排名和映射 |
| [TNO0058](./TNO0058_parallel_solves_20261215.md) | 2026-12-15 | 性能入口默认 | **并行初划、重划与三次独立重建**。完整流程对 P4 为 1.0639–1.0715×，finalC 后端 431.78 秒 |
| [TNO0059](./TNO0059_wall_e_sparse_commit_20261216.md) | 2026-12-16 | 已提交 | **wallE · 拼接、切片和校准后稀疏提交**。对 finalC 两次重建为 1.0535×、1.0599×，区分 wallRepeat |
| [TNO0060](./TNO0060_wall_f_compute_20261216.md) | 2026-12-16 | 可选 | **wallF · 消除拷贝、生产顺序布局与条件移动**。固定 wallE 输入的两轮加速为 1.0502×、1.0490× |
| [TNO0061](./TNO0061_wall_g_readers_20261216.md) | 2026-12-16 | 随预算启用 | **wallG · 合并相同读者的写回通知**。对固定版 F 为 1.0063×，逐寄存器保留变化位 |
| [TNO0062](./TNO0062_wall_h_reductions_20261216.md) | 2026-12-16 | 可选 | **wallH · 提取公共条件与按字读取**。对固定版 G 为 1.0131×，两次完整重建对 E 均快约 6.9% |
| [TNO0063](./TNO0063_wall_i_wait_order_20261217.md) | 2026-12-17 | 已放弃 | **wallI · 比较扫描与按序收集**。同地址和独立编译对照未显示一致优势，保留顺序等待 |
| [TNO0064](./TNO0064_wall_j_acceptance_20261217.md) | 2026-12-17 | 当前实测基线 | **wallJ · 合并取位、简化分发与正式验收**。对 wallE 固定版 1.0832×、完整重划 1.0862×，后端 405.49 秒 |
| [TNO0065](./TNO0065_wall_j_critical_path_20261217.md) | 2026-12-17 | 插桩诊断 | **wallJ · 逐拍长尾与剩余瓶颈**。末核工作样本中组合计算占 78%–80%，区分逐拍峰值和同步开销 |
| [TNO0066](./TNO0066_wall_j_reproduction_20261217.md) | 2026-12-17 | 操作指南 | **wallJ · 构建、开关和验收复现**。给出实际提交、编译器、计划检查、配对复算与适用范围 |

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

### 4. 首批配对测速样本（`./data/`）
[TNO0005 BPU v2 样本](./data/TNO0005_bpu_v2_samples.csv) · [TNO0021 Route D 四臂 96 样本](./data/TNO0021_route_d_samples.csv) · [TNO0023 Direction 2 (`E2f`) 样本](./data/TNO0023_e2f_samples.csv) · [TNO0025 Route F 四臂 96 样本](./data/TNO0025_route_f_samples.csv) · [TNO0026 Route G (`G0/G12/G12f`) 消融样本](./data/TNO0026_route_g12_ablation_samples.csv) · [TNO0026 Route G (`F12/G2/G2f`) 终测样本](./data/TNO0026_route_g2_samples.csv)

### 5. P22d 和 wallJ 的复现入口

- 先看 [wallJ 完整参数](./TNO0066_wall_j_reproduction_20261217.md)，再对照 [Makefile](../../Makefile)、[构建驱动](../../scripts/grhsim32.py)、[运行配置](../../config/grhsim32.json) 与[并行求解说明](../../tools/grhsim32/parallel-solve.md)。通用使用方式见 [GrhSIM32 文档](../../docs/grhsim32.md)。
- 训练与重划涉及[原生探针](../../scripts/grhsim32_pgo_probe.py)、[活动模型](../../tools/grhsim32/postcut_pgo.hpp)、[校准](../../tools/grhsim32/pgo_calibrate.cpp)、[全图 DCE](../../tools/grhsim32/whole_graph_dce.hpp) 与[增量精调](../../tools/grhsim32/postcut_refine.cpp)。
- 生成与运行时涉及[Mux1H 识别](../../wolvrix/include/core/mux1h.hpp)、[私有分区图](../../wolvrix/lib/emit/grhsim_repcut_unit.cpp)、[计算与写回](../../wolvrix/lib/emit/grhsim_cpp.cpp)、[分发和收集](../../wolvrix/lib/emit/verilator_repcut_package.cpp)。
- 本次增补可从[场次清单](./data/TNO0066_sources.csv)追溯 85 场 4,668 条计时。[wall 系列构建](./data/TNO0064_wall_builds.csv)、[wallJ 产物哈希与校验](./data/TNO0066_wall_j_manifest.json)和[逐拍摘要](./data/TNO0065_wall_j_diagnostics.json)均随文档保留。`build/` 下的二进制、完整日志和脚本仅在保有原实验产物的工作区可用。

---

## 四、后续增量记录速查

按 [RULES.md](./RULES.md) 使用下一个编号 `TNO0067_<topic>_<YYYYMMDD>.md`。将轻量样本放入 `data/TNO0067_*.csv`，在第二节末尾添加索引。出现新阶段基线时同步更新开头的当前结果、第一节里程碑与第三节复现入口。

本系列从父仓 `18eb3d3` 与 Wolvrix `8977612` 开始，承接 [ARMOR 与单模型 GrhSIM 评估](../armor_grhsim/README.md)。[历史草稿](../draft/)保留原位。
