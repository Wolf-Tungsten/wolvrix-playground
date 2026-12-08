# TNO0024：`E2f` 后的全片逐半步屏障探针诊断与 `P0 / P1 / P2` 协同优化路线图

在完成内生零魔数分图后物化削峰 [`E2f`](./TNO0023_endogenous_zero_magic_postcut_and_p08_dpi_offload_20261203.md)（`node030` 中位墙钟推进至 CoreMark `6.395 s`、MicroBench `6.019 s`、Linux `7.321 s`，相对 [BPU v2](./TNO0005_bpu_cmodel_v2_performance_20261127.md) 初始 32 分区基线累计提速约 `1.90× ~ 1.96×`）之后，单纯依靠搬移分区原子已接近边际平台期。为客观决定下一阶段主攻方向，本轮在冻结 `E2f` 二进制与源码包上开展了三项只读诊断：（1）`node030` 32 核硬件 PMU 与逐核 `perf` 采样；（2）全 32 分区 7,799 个生成 C++ 编译单元的静态算子普查；（3）逐半步（`posedge` / `negedge`，100,000 客体周期共 `200,102` 半步）耗时探针拆解。

诊断结论直接改写了原先“优先做 `P17/P30/P04` 无状态 `DecodeStage` 查表化”的直觉排序，确立了 **[`P0` 跨拍单屏障融合](./TNO0025_cross_cycle_negedge_posedge_barrier_fusion_20261203.md) -> [`P1` 宽掩码选路/入口精简 + `P2` 字节切片 PLA 查表与单屏障静态后切](./TNO0026_emitter_coopt_parallel_emit_and_fused_postcut_20261203.md)** 的三级协同路线。

---

## 1. 历史阶段复盘：四类优化手段的边界规律

1. **高层 CModel 替换（[BPU v2](./TNO0005_bpu_cmodel_v2_performance_20261127.md)、[稀疏 ROB](./TNO0012_rob_sparse_wb_fixed_partition_20261130.md)、[`DiffRatStateBuffer`](./TNO0021_p08_diff_rat_cmodel_and_scalar_mux1h_20261202.md) vs [`SSIT`](./TNO0011_ssit_fixed_partition_ablation_20261130.md)、[`Dispatch`](./TNO0014_dispatch_uop_sel_iq_cmodel_20261201.md)）**：
   成败分水岭在于**跨分区边界规整度**。纯寄存器接口且状态内聚于单核的模块（如 `DiffRatStateBuffer`）可无副作用削掉 `-0.5 s`；反之，跨多核切分且含同拍组合反馈的模块（如 `Dispatch` 导致整机慢 `3.1%~3.9%`）会把外部组合锥拖过切分边界并推高 `global_update`。
2. **跨核脏门控、边界打包与性能计数器银行化（[TNO0015](./TNO0015_repcut_sender_dirty_and_boundary_bundle_20261201.md)–[TNO0018](./TNO0018_repcut_accumulate_bank_and_chisel_gating_20261201.md)）**：
   `<= 2048-bit` `(src, dst)` 捆绑与 `32,027` 个 `XSPerfAccumulate` 向量累加行消除了早期最主要的通信与重复计数洪峰。
3. **RepCut 运行时快路径与标量稀疏表读（[TNO0020](./TNO0020_repcut_runtime_barrier_and_sparse_dispatch_20261202.md)–[TNO0021](./TNO0021_p08_diff_rat_cmodel_and_scalar_mux1h_20261202.md)）**：
   `input_load` 屏障融合、单缓存行 `BroadcastPhaseState`、空 `negedge` `global_update` 跳过与 `2..64-bit` `Mux1H` 稀疏表读合计贡献约 `1.18×` 提速。
4. **分图后物化削峰（[TNO0022](./TNO0022_postcut_materialized_seed_and_local_refinement_20261202.md)–[TNO0023](./TNO0023_endogenous_zero_magic_postcut_and_p08_dpi_offload_20261203.md)，`E2f`）**：
   已将 Linux 前 8 慢核压平至 `4.01 ~ 4.78 s` 的紧凑高原（`P17, P24, P30, P20, P21, P18, P19, P06`）。然而 `perf` 实测显示全芯片 32 核总 CPU 周期中仍有 **`58.41%` 空转在 `phase_worker_loop_` 屏障自旋**（连 `#1` 慢核 `P17` 自身也有 `33.11%` 的墙钟周期在空转等其它核！）。

---

## 2. 三大核心诊断发现

### 发现 1：`1.80 ~ 1.92 s` `barrier_slack` 的根源——正负半拍错峰互斥与无条件系统调用计时税

在 `E2f` 上对 100,000 客体周期（`200,102` 个半步）做逐半步探针拆解，得到精确时间账本：

| 指标 | CoreMark（`100k` 拍） | Linux（`100k` 拍） | 物理含义 |
|---|---:|---:|---|
| 当前 `part_eval` 总墙钟 | `5.907 s` | `6.635 s` | 20 万次半步屏障总耗时 |
| ├─ `posedge` 逐拍最大核之和 $\sum_t \max_p t_p^{(+)}$ | `2.411 s` | `2.742 s` | `P08(2.06s) / P19(2.14s) / P21(2.13s) / P00(1.74s)` 领跑 |
| ├─ **`negedge` 逐拍最大核之和 $\sum_t \max_p t_p^{(-)}$** | **`3.251 s`** | **`3.652 s`** | **隐藏慢核 `P10`（`2.97s` CM / `3.41s` LX，90%+ 在 `neg`）与 `P30 / P17` 领跑** |
| └─ 纯 32 线程屏障唤醒/轮询与计时开销 | `0.246 s` | `0.240 s` | 20 万次屏障同步 + 每半步 64 次无条件 `WolviClock::now()` |
| 单核全周期累计最大 $\max_p(T_p^{(+)} + T_p^{(-)})$ | `3.853 s` (`P17`) | `4.745 s` (`P17`) | 传统按整场汇总看到的 `max_worker_eval` |
| **`negedge` 产生跨核更新的拍数 `neg_upd`** | `1,974 / 100,050` (`1.97%`) | **`9 / 100,050` (`0.009%`)** | **Linux `99.991%`、CoreMark `98.03%` 的下降沿零跨核状态传播** |
| **融合 `neg(t-1) + pos(t)` 后 $\sum_t \max_p(t_p^{(-)} + t_p^{(+)})$** | **`4.596 s`（省 `-1.066 s`）** | **`5.414 s`（省 `-0.981 s`）** | **叠加少掉 10 万次屏障（`-0.12 s`），理论直降 `-1.10 ~ -1.19 s`** |

- **正负半拍错峰浪费**：`P08` 被削平后，`posedge` 重核（`P08 / P19 / P21 / P00`）与 `negedge` 重核（`P10 / P30 / P17 / P06`）在两个半拍分别独占峰值，静态错峰项 $\max_p T_p^{(+)} + \max_q T_q^{(-)} - \max_p(T_p^{(+)}+T_p^{(-)})$ 单项白白消耗 **`0.81 ~ 1.00 s`**。
- **跨拍融合的硬件语义基础**：顶层 `emu.cpp` 在 `clock=0` 半拍不改变任何非时钟输入、也不读取任何输出（所有 DiffTest DPI 提交与 `difftest_step` 均在 `posedge` 采样）；只要静态识别极少数下降沿可变 `u2u` 边与顶层边沿敏感端口并在触发时回退拆步，即可在不改切分、不改算子的前提下把每周期两次全线程屏障压缩为一次。
- **计时器税**：生成包装层每半步在 32 个线程无条件调用 `std::chrono::steady_clock::now()`（`[vdso]` 占宿主核 `1.76%`、工作核 `0.7%~1.0%`），改用标定 `__rdtsc()` 可免费省下 `0.07 ~ 0.11 s`。

### 发现 2：隐藏的 `#1 negedge` 慢核 `P10` 与宽位掩码选路链 / 入口拷贝开销

1. **`> 64-bit` 宽位掩码选路与 `Mux1H` 漏网结构**：
   逐半步探针揭出 `P10` 在 `negedge` 单相耗时高达 `2.967 s`（CM）/ `3.411 s`（LX，全片第 1），仅因 `posedge` 极轻才在总和榜排第 11。静态扫描全片生成 C++ 发现：Chisel 将 ROB 8 银行读端口与向量发射管道中的宽选路展开为 `(A & replicate(sel)) | (B & ~replicate(sel))` 与宽 `Mux1H` 掩码与或树，全片共 **`16,996` 处**（集中于 `P10: 2,376`、`P07: 2,366`、`P23: 2,100`、`P06: 2,036`、`P11: 2,024`），而 [TNO0021](./TNO0021_p08_diff_rat_cmodel_and_scalar_mux1h_20261202.md) 的 `MUX1H_TABLE_READ` 仅覆盖了 `2..64-bit` 标量 `kMux(sel, x, 0)`。
2. **`eval_with_input_changes` 死快照拷贝与多端口种子组扫描**：
   `eval_with_input_changes` 在 `P30 / P09 / P06 / P20` 单函数占有效计算时间 `6%~12%`；其中无位级掩码的受追踪输入在稳态 `external_input_changes != nullptr` 路径上从不读取 `prev_in_`，却仍执行拷贝，且多输入共享种子组未按单端口脏标志门控 `XOR` 扫描。

### 发现 3：定量证伪“`DecodeStage` 独立查表化优先”假说

- 静态上，Chisel 译码 PLA 拼接归约在全片共 `319+` 处，集中在 `P04`、`P17`、`P30`。
- 但逐核 `perf` 实测显示：`P30`（`4.25 s`）中纯 `DecodeUnit` 批次仅占 `3.46%`（约 `0.25 s`）；`#1` 慢核 `P17`（`4.78 s`）最热批 `sched_194`（`3.76%`）实为 `uopSelectMod` 1-bit `Mux1H` 树，纯 `DecodeUnit` 占比 `< 4%`（约 `0.18 s`），主体均为发射队列与访存队列；且紧随其后的 `P24 / P20 / P21 / P18 / P19 / P06` 中 `DecodeStage` 占比均为 **`0%`**。
- 因此，即便把 `DecodeStage` 耗时降为 0，整机净收益上限也仅约 `0.10 ~ 0.18 s`，不应手改 RTL 做专用译码 CModel，而应放入 **P2** 作为 [grhsim_cpp.cpp](../../wolvrix/lib/emit/grhsim_cpp.cpp) 对通用拼接归约 PLA 的字节切片 LUT 合成。

---

## 3. 确立的推进优先级路线图

| 优先级 | 推进方向 | 作用层面 | 预期净提速（基于 `E2f`） | 实际落地记录 |
|---:|---|---|---:|---|
| **P0（首选）** | **跨拍 `negedge(t-1) + posedge(t)` 单屏障融合 + `__rdtsc()` 计时** | RepCut 运行时与步进协议（零重切分、复用现有分区 `.o`） | `1.13× ~ 1.20×` | 见 [`TNO0025`](./TNO0025_cross_cycle_negedge_posedge_barrier_fusion_20261203.md)（实测 **`1.160× ~ 1.188×`**） |
| **P1（正交主力）** | **宽位掩码优先级选路链 + `1-bit`/`>64-bit` 稀疏 `Mux1H` + 入口 `prev_in_` 门控** | GrhSIM C++ 发射器（`grhsim_cpp.cpp`）+ 32 分区并行发射 | 与 P0 正交叠加 | 见 [`TNO0026`](./TNO0026_emitter_coopt_parallel_emit_and_fused_postcut_20261203.md) |
| **P2（收官闭环）** | **通用字节切片 PLA COMDAT LUT + 提交读激活去重 + 纯静态单屏障后切 `--fused-barrier`** | GrhSIM C++ 发射器 + 静态后切微调器（`postcut_refine.cpp`） | 与 P0/P1 叠加突破 `1.20×+` | 见 [`TNO0026`](./TNO0026_emitter_coopt_parallel_emit_and_fused_postcut_20261203.md)（累计较 `E2f` 达 **`1.202× ~ 1.227×`**） |
