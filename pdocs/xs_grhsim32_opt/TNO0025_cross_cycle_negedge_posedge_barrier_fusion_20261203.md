# TNO0025：跨周期延迟下降沿单屏障融合（negedge(t-1) + posedge(t)）与标定 __rdtsc() 计时（Route F）

## 1. 背景与动机

在完成方向 2 后切物化代价精化得到零魔数基线 **`E2f`**（`emu = eb313dc10f0c`，`node030` 满大页中位墙钟 `CoreMark = 6.487s`、`MicroBench = 6.081s`、`Linux = 7.379s`）后，基于 [TNO0024](./TNO0024_post_e2f_bottleneck_audit_and_p012_roadmap_20261203.md) 对 [`E2f`](./TNO0023_endogenous_zero_magic_postcut_and_p08_dpi_offload_20261203.md) 的全链路半步探针与硬件 PMU 剖析，发现剩余运行时间的首要结构性瓶颈已不再是单分区算术吞吐，而是 **`barrier_slack = part_eval - max_worker_eval`（高达 `1.83s ~ 1.95s`，占 `part_eval` 的 `28% ~ 36%`）**：

1. **双半周期全局屏障开销**：
   标准时钟驱动每个ゲスト周期调用两次 `step()`（`clock = 0` 下降沿 + `clock = 1` 上升沿），在 `100,000` 周期内共触发 **`200,102` 次 32 线程跨 CCD 全局屏障同步**（`4 × 8-core Zen 4 CCD`，`NUMA1 CPU96-127`），不仅承担了 `100,000` 次多余的跨 CCD cache-line 唤醒延迟，还把半周期间的局部负载波动硬性累加为 `sum_t max_p(neg_{p,t}) + sum_t max_p(pos_{p,t})`，无法利用不等式 `max_p(neg_{p,t} + pos_{p,t}) <= max_p(neg_{p,t}) + max_p(pos_{p,t})` 平滑波动。
2. **下降沿（`clock = 0`）跨分区输出极度稀疏**：
   对 `E2f` 在 `CoreMark`、`MicroBench`、`Linux` 共 `300,000` 个周期的逐端口实测审计表明：
   - 顶层输出（`difftest_exit`、`difftest_step`、`difftest_uart_*`）在下降沿发生变化的次数在全部 `300,000` 周期（含复位期）中恒为 **`0`**；
   - 非复位运行期，32 个分区中有 **30 个分区在下降沿从未产生任何跨分区输出变化（`neg_upd = 0`）**；全芯片 `2,400+` 个跨分区端口中，仅有 **3 个端口**（`P17->out_16`、`P17->out_52`、`P29->out_36`）偶发变化（`CoreMark` 仅占 `1.97%` 周期、`Linux` 仅占 `0.008%` 周期），且全部来自 Chisel `ClockGate` 的低电平透传锁存器（`kLatch`：`if (!CLK) en_latched = E`）。
3. **热路径计时调用开销**：
   测速协议默认开启 `XS_REPCUT_STEP_TIMING=1` 与 `WOLVI_REPCUT_TIMING_JSONL`，`E2f` 在 `100,000` 周期内执行约 `1,340` 万次 `std::chrono::steady_clock::now()`（`vDSO clock_gettime`）。

据此，Route F 在冻结 `E2f` 分区（`assignment.txt` 与 32 个 `Gpart_*` 模型代码完全不变）的前提下，在 RepCut C++ 包装层与编译器静态分析中推进两项正交优化：
- **`F1`（`WOLVRIX_REPCUT_TSC_TIMING=1`）**：在 x86-64 热路径用单条无序列化 `__builtin_ia32_rdtsc()` 替代 `steady_clock::now()`，并在汇总导出时与单次 `steady_clock` 窗口做比例标定，100% 保持 `[WOLVI][step-timing]`、`[WOLVI][part-timing]` 与 `WOLVI_REPCUT_TIMING_JSONL` 契约。
- **`F2`（`WOLVRIX_REPCUT_DEFER_NEGEDGE=1`）**：由编译器对 `grh::Design` 做精确静态不变性证明，在 `step(clock=0)` 满足安全守卫时将其延迟，并在紧随其后的 `step(clock=1)` 中把 **`negedge(t-1)` 与 `posedge(t)` 融合进单次 32 线程全局屏障派发**，对极少数真 `kLatch` 边采用双缓冲点对点拉取同步。
- **`F12`**：同时启用 `WOLVRIX_REPCUT_DEFER_NEGEDGE=1` 与 `WOLVRIX_REPCUT_TSC_TIMING=1`。

---

## 2. 零魔数编译器 IR 静态证明与运行期协议

全部静态分析与代码生成均实现在 [verilator_repcut_package.cpp](../../wolvrix/lib/emit/verilator_repcut_package.cpp)（`buildDeferNegedgePlan` 与 `generatePartitionedWrapperCode`），不引入任何魔法常数或香山信号名硬编码：

### 2.1 主时钟自动识别与门控时钟零值证明
1. **主时钟投票识别**：扫描所有驱动单元内部 `eventEdge` 操作数的 1-bit 顶层输入端口，自动选出票数唯一领先的主时钟端口（在 `SimTop` 上自动识别为 `clock`）。
2. **`isZeroWhenClockLow(v)` 证明**：对任意事件操作数递归证明当主时钟为 `0` 时其值恒为 `0`（覆盖主时钟直连、`kAssign` 透传以及与主时钟相与的 `kAnd` / `kLogicAnd` 门控时钟树 `clock & en_latched`）。凡仅具有 `posedge` 且满足 `isZeroWhenClockLow` 的寄存器/存储写端口，在 `clock = 0` 半周期数学上不可能触发写入。

### 2.2 递归异步复位写端口不变性证明（消除 `ResetGen` 伪依赖）
- 香山各子系统大量使用异步复位同步器链（`AsyncResetSynchronizerShiftReg`：`R_sync` 受 `posedge clock` 与 `posedge reset` 驱动，下游数百个寄存器受 `posedge R_sync[2]` 异步复位）。
- 由于每个 `GrhSIM` 单元在 `eval()` 内部执行完备的不动点迭代（`while (pending_eval_round)`）并在返回前清空局部 `event_edge_storage_`，编译器通过带环检测（`writeGuardedVisiting`）的递归 `checkWriteGuarded(wId)` 证明：只要顶层非时钟输入与跨分区异步复位切片（`sliceGuards`）自上一拍 `posedge` 起未发生变化，`R_sync` 及其下游寄存器在 `clock = 0` 半周期均严格不可能写入。
- 在 `E2f` 上，该递归证明将静态识别出的跨分区下降沿可变边（`neg_u2u_edges`）从初版的 `92` 条精准压缩至 **`12` 条**（彻底消除了 `P24` 的 51 条与 `P03` 的 29 条伪下降沿发布，使 `P00, P04, P24, P30` 等 20 个分区实现零中途自旋等待，`P17` 仅对极轻量分区 `P29` 做一次原子读确认）。

### 2.3 `kSliceStatic` 精确位切片守卫（消除宽打包总线伪脏中断）
- 对于驱动顶层输出（`unit_to_top`，如 `P00` 中的 `difftest_uart_*` 与 `difftest_exit`）或异步复位事件的跨分区输入锥，编译器自动穿透 `kAssign` 并拦截 `kSliceStatic(u2u_port, lo, hi)`，按 64-bit 字边界切分为精确的位掩码守卫 `DeferNegedgeSliceGuard(instance, port, bitOffset, bitWidth)`。
- 在 `posedge` 步 `eval` 完成后、`normal_update_step_fns_` 覆盖输入端口前，由 `snapshot_pos_defer_baseline_()` 记录 `V_before`；在紧随其后的 `negedge` 步入口由 `can_defer_negedge_step_()` 比较更新后的 `V_after == V_before`。
- 在 `E2f` 上，粗粒度整端口脏标志守卫（`port_guards`）从 `3` 降至 **`0`**（若监控 `1,984`-bit 的 `P00->in_1` 整端口脏位，会被无关的 L2/CHI 流量高频误伤），仅保留 **`11` 个精确位切片守卫**，使 `100,000` 周期内的实测屏障融合率达到 **`99.55% ~ 99.985%`**（仅在极少数真实 MMIO UART 交互拍自动回退为同步单步刷新，保证逐半周期顶层输出 100% 一致）。

### 2.4 单屏障内双半周期执行与点对点拉取同步
当 `deferred_negedge_pending_ && can_fuse_deferred_with_current_()` 成立时，`run_fused_negedge_posedge_step_()` 仅发起 **1 次** `run_phase_workers_(fused_eval_step_fns_)`：
1. 各工作线程先装载缓存的 `deferred_top_in_*`（`clock = 0`），执行 `eval_tracked_repcut(deferred_normal_inputs_dirty_)`；
2. 仅包含出向 `neg_u2u_edges` 的 6 个发送分区（`P05, P17, P20, P22, P23, P29`）在输出变化时写入独立暂存槽 `neg_edge_val_<i>_` 并通过 `release` 语义发布 `neg_unit_done_epoch_[sender] = fused_sync_epoch_`；
3. 仅包含入向 `neg_u2u_edges` 的接收分区通过 `acquire` 自旋等待对应发送分区完成 Half 1 并按需拉取更新槽，其余 20 个无入向下降沿边的分区零等待直接进入 Half 2；
4. 紧接着在同一线程局部栈与热 L1I/L2 工作集上装载当前 `top_in_*`（`clock = 1`），执行 `eval_tracked_repcut(posInputsDirty)`，随后统一进入原有的 `normal_update_step_fns_`。
5. 在 `init()`、`dump_runtime_profile()`、析构函数以及任何不满足融合条件的 `step()` 入口均自动调用 `flush_deferred_negedge_()`，确保单线程（`1T`）、任意线程数（`1..32T`）、`cv` 等待策略、连续低电平/高电平步以及中途顶层输入改写均 100% 无死锁、逐拍等价。

---

## 3. 快速增量构建与双模等价验证

为严格控制迭代编译耗时，我们在 `verilator_repcut_package.cpp` 中同时加入了 `WOLVRIX_REPCUT_REUSE_UNITS_DIR` 单元复用通道（当 32 个 `Gpart_*` 单元代码不变、仅迭代 RepCut 包装层时跳过重复的单元发射并符号链接复用）：

| 实验臂 | 配置说明 | `emit_s` | `.o` 缓存命中 / 重编 | `compile_s` + `link_s` | `emu` SHA-256 前缀 | `PERF` 校验（`serial` + `atomic32`） | `node030` 三负载 `99,999` DiffTest 轨迹 |
| :--- | :--- | ---: | ---: | ---: | :--- | :--- | :--- |
| **`E2f`** | 方向 2 零魔数基线 | `408.7s` | — | `79.3s + 4.3s` | `eb313dc10f0c` | `35,064 / 35,064` PASS | `3 / 3` SHA-256 PASS |
| **`F1`** | `E2f` + `TSC` | `62.3s` | `7,796` 命中 / `3` 重编 | `94.5s + 3.7s` | `ae30584bf5b5` | `35,064 / 35,064` PASS | `3 / 3` SHA-256 PASS |
| **`F2`** | `E2f` + `DeferNegedge` | `64.3s` | `7,796` 命中 / `4` 重编 | `67.4s + 4.0s` | `8015075f9301` | `35,064 / 35,064` PASS | `3 / 3` SHA-256 PASS |
| **`F12`** | `E2f` + `DeferNegedge` + `TSC` | `64.0s` | `7,796` 命中 / `4` 重编 | `67.4s + 4.4s` | `6915f38d8402` | `35,064 / 35,064` PASS | `3 / 3` SHA-256 PASS |

同时新增 [test_emit_grhsim_repcut_package.cpp](../../wolvrix/tests/emit/test_emit_grhsim_repcut_package.cpp) 中的 `runDeferNegedgeFusionCase` 单元测试（覆盖跨分区低电平透传 `kLatch` 门控时钟、窄位切片异步复位包、下降沿寄存器、130-bit 宽组合透传、半周期改写顶层输入、重复同相沿、`dump_runtime_profile()` / `init()` 挂起冲刷、`N=1,2,3` 线程及 `all-spin`/`cv` 策略），连同 `emit-verilator-repcut-package`、`ctest`（`2/2`）与 `scripts/test_grhsim32.py`（`27/27`）全部一次通过。

---

## 4. `node030` 严格 8 组 Williams 平衡拉丁方实测结果

测速环境：`node030`，`CPU96-127`（`NUMA1`，SMT 兄弟核 `CPU288-319` 全程 `min_sibling_idle > 99%`），`setarch x86_64 -R` 关闭 ASLR，实时开启 NEMU DiffTest，`8` 组 4 臂 Williams 平衡拉丁方 × `3` 负载 = **`96` 个正式样本**。本次 `96/96` 个样本全部达成 `100%` `2MB` 代码大页映射（`full_huge_count = 8/8`）。

### 4.1 四臂核心指标中位数汇总

| 负载（`100k` 周期） | 实验臂 | 全局屏障派发数 | 融合周期对数 | 外部墙钟 `wall_med` | `host_med` | `part_eval` | `global_update` | `max_worker_eval` | `barrier_slack` | 进程总核时 `cpu_s` |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **CoreMark** | `E2f` | `200,102` | `0` | `6.487s` | `6.405s` | `5.734s` | `0.493s` | `3.865s` | `1.871s` | `205.38s` |
| **CoreMark** | `F1` | `200,102` | `0` | `6.461s` | `6.328s` | `5.705s` | `0.473s` | `3.840s` | `1.867s` | `202.81s` |
| **CoreMark** | `F2` | `100,223` | `99,879` (`99.93%`) | `5.552s` | `5.469s` | `4.810s` | `0.472s` | `3.872s` | **`0.948s`** | `175.39s` |
| **CoreMark** | **`F12`** | **`100,223`** | **`99,879` (`99.93%`)** | **`5.545s`** | **`5.459s`** | **`4.781s`** | `0.478s` | `3.848s` | **`0.941s`** | **`175.18s`** |
| **MicroBench** | `E2f` | `200,102` | `0` | `6.081s` | `5.999s` | `5.419s` | `0.441s` | `3.453s` | `1.952s` | `192.38s` |
| **MicroBench** | `F1` | `200,102` | `0` | `6.041s` | `5.954s` | `5.402s` | `0.418s` | `3.476s` | `1.925s` | `190.99s` |
| **MicroBench** | `F2` | `100,556` | `99,546` (`99.60%`) | `5.115s` | `5.030s` | `4.480s` | `0.424s` | `3.488s` | **`1.012s`** | `161.43s` |
| **MicroBench** | **`F12`** | **`100,556`** | **`99,546` (`99.60%`)** | **`5.106s`** | **`5.027s`** | **`4.456s`** | `0.428s` | `3.473s` | **`0.996s`** | **`161.27s`** |
| **Linux** | `E2f` | `200,102` | `0` | `7.379s` | `7.296s` | `6.542s` | `0.550s` | `4.723s` | `1.831s` | `233.88s` |
| **Linux** | `F1` | `200,102` | `0` | `7.395s` | `7.314s` | `6.595s` | `0.527s` | `4.742s` | `1.833s` | `234.45s` |
| **Linux** | `F2` | `100,117` | `99,985` (`99.99%`) | **`6.348s`** | **`6.261s`** | **`5.503s`** | `0.554s` | `4.739s` | **`0.769s`** | **`200.77s`** |
| **Linux** | **`F12`** | **`100,117`** | **`99,985` (`99.99%`)** | **`6.359s`** | **`6.274s`** | **`5.528s`** | `0.546s` | `4.786s` | **`0.764s`** | **`201.20s`** |

### 4.2 成对加速比与消融归因（8 组组内配对中位数）

| 对比对 | 负载 | 配对墙钟加速比 | 配对胜率 | `Δwall` | `Δhost` | `Δpart_eval` | `Δbarrier_slack` | `Δprocess_cpu_s` |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **`E2f -> F1`**（仅 `TSC`） | CoreMark | `1.003×` | `6/8` | `-0.017s` | `-0.041s` | `-0.015s` | `-0.018s` | `-1.35s` |
| **`E2f -> F1`**（仅 `TSC`） | MicroBench | `1.005×` | `7/8` | `-0.030s` | `-0.029s` | `-0.010s` | `-0.028s` | `-1.00s` |
| **`E2f -> F1`**（仅 `TSC`） | Linux | `1.002×` | `5/8` | `-0.018s` | `-0.012s` | `+0.025s` | `-0.004s` | `-0.38s` |
| **`E2f -> F2`**（仅 `DeferNegedge`） | CoreMark | **`1.174×`** | **`8/8`** | **`-0.953s`** | `-0.956s` | `-0.927s` | **`-0.940s`** | `-30.59s` |
| **`E2f -> F2`**（仅 `DeferNegedge`） | MicroBench | **`1.182×`** | **`8/8`** | **`-0.928s`** | `-0.927s` | `-0.907s` | **`-0.954s`** | `-29.60s` |
| **`E2f -> F2`**（仅 `DeferNegedge`） | Linux | **`1.168×`** | **`8/8`** | **`-1.075s`** | `-1.075s` | `-1.059s` | **`-1.073s`** | `-34.48s` |
| **`E2f -> F12`**（`DeferNegedge + TSC`） | CoreMark | **`1.171×`** | **`8/8`** | **`-0.942s`** | `-0.946s` | `-0.955s` | **`-0.943s`** | `-30.21s` |
| **`E2f -> F12`**（`DeferNegedge + TSC`） | MicroBench | **`1.188×`** | **`8/8`** | **`-0.957s`** | `-0.959s` | `-0.951s` | **`-0.961s`** | `-30.64s` |
| **`E2f -> F12`**（`DeferNegedge + TSC`） | Linux | **`1.160×`** | **`8/8`** | **`-1.016s`** | `-1.020s` | `-1.015s` | **`-1.082s`** | `-32.66s` |

### 4.3 物理机制验证与累计收益
1. **`barrier_slack` 精准腰斩，与理论预测完全吻合**：
   - 在完全不改动 32 个分区算术指令（`max_worker_eval` 保持不变）的情况下，仅凭消除约 `100,000` 次跨 CCD 下降沿全局屏障并让相邻半周期负载波动自然对冲，`barrier_slack` 在三负载上分别直降 **`-0.943s`（`-50.4%`）**、**`-0.961s`（`-49.2%`）** 与 **`-1.082s`（`-59.1%`）**，几乎 1:1 地转化为外部墙钟缩减（**`-0.942s`、`-0.957s`、`-1.016s`**），精准落在事前硬件分析预测区间（`-0.80s ~ -1.10s`，`1.13× ~ 1.20×`）正中心。
   - 同時 32 核累计自旋消耗（`process_cpu_s`）每 `100k` 周期减少 **`30.2 ~ 34.5` 核秒**。
2. **消融清晰度**：
   - `F1`（`__rdtsc()` 计时）贡献约 **`0.017s ~ 0.030s`**（`~0.3% ~ 0.5%`，主要减少宿主线程与最慢工作线程的 `vDSO` 调用指令）；
   - `F2`（跨周期单屏障融合 `repcut_defer_negedge`）贡献了 **`97%` 以上**的核心收益（**`-0.93s ~ -1.08s`**，`24/24` 配对全胜）。
3. **相对 `D12` 的两阶段累计推进（`D12 -> E2f -> F12`）**：
   - CoreMark：`6.780s -> 6.487s -> 5.545s`（累计 **`-1.235s`，`1.223×`**，单组最优达 `5.457s` / `18.33 kHz`）；
   - MicroBench：`6.348s -> 6.081s -> 5.106s`（累计 **`-1.242s`，`1.243×`**，单组最优达 `5.063s` / `19.75 kHz`，`host_ms = 4,987ms` 首次突破 5 秒大关）；
   - Linux：`7.723s -> 7.379s -> 6.359s`（累计 **`-1.364s`，`1.214×`**，单组最优达 `6.275s`）。

---

## 5. 产物索引

- 编译器与包装层实现：[verilator_repcut_package.cpp](../../wolvrix/lib/emit/verilator_repcut_package.cpp)
- 新增单元测试：[test_emit_grhsim_repcut_package.cpp](../../wolvrix/tests/emit/test_emit_grhsim_repcut_package.cpp)（`runDeferNegedgeFusionCase`）
- 增量构建与 `PERF` 校验脚本：[build_route_f.py](../../build/route-f-cycle-barrier-fusion-20261203/build_route_f.py)
- 构建汇总元数据：[route-f-build-summary.json](../../build/route-f-cycle-barrier-fusion-20261203/route-f-build-summary.json)
- `node030` 测速脚本：[measure_route_f_node030.py](../../build/route-f-cycle-barrier-fusion-20261203/measure_route_f_node030.py)
- `node030` 96 样本明细与统计汇总：
  - [TNO0025_route_f_samples.csv](./data/TNO0025_route_f_samples.csv)（原位置 [samples-route-f.csv](../../build/route-f-cycle-barrier-fusion-20261203/samples-route-f.csv)）
  - [timing-summary-route-f.json](../../build/route-f-cycle-barrier-fusion-20261203/timing-summary-route-f.json)
