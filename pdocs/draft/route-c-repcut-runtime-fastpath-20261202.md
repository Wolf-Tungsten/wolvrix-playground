# Route C：RepCut 32 线程运行时屏障融合与分区内稀疏批分派优化记录（2026-12-02）

## 1. 背景与问题定义

在完成 [route-b3-static-sparsity-prior-20261202.md](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/pdocs/draft/route-b3-static-sparsity-prior-20261202.md) 后，确定性修复基线 `F1`（`--pre-bank-accumulate`，`seed=1`）在 `node030`（`CPU96-127`, `NUMA1`）上的 100,000 周期配对实测耗时已推进至：
- **CoreMark**：`8.133 s`（`12.30 kHz`）
- **MicroBench**：`7.596 s`（`13.17 kHz`）
- **Linux**：`9.065 s`（`11.03 kHz`）

对 `F1` 在 Linux 100,000 周期（共 `200,102` 次 `step()` 半周期调用：`100,051` 次 `posedge` + `100,051` 次 `negedge`）上的宿主墙钟时间逐项拆解，得到如下物理画像：

| 阶段 | 宿主耗时 (`s`) | 占比 | 内部真实有效工作 | 冗余同步 / 调度 / 访存开销来源 |
|---|---:|---:|---|---|
| `non_repcut_harness` | `0.209` | `2.3%` | NEMU DiffTest + SimTop 外壳 | 非 RepCut 范畴 |
| `input_load` | `0.377` | `4.2%` | 全部 worker `input_apply_ns` 均值仅 `0.021 s` | `200,102` 次独立的 32 线程全核屏障（`~0.356 s` 纯同步开销） |
| `part_eval` | `7.679` | `84.8%` | 32 分区 `mean = 3.319 s`，最慢 `P08 = 6.509 s`，次慢 `P17 = 5.332 s` | ① 屏障等待间隙 `1.170 s`；② 每个半步无条件跨 TU 调用空激活 `eval_compute_batch_*` / `eval_commit_batch_*`；③ `posedge` 半步无跨核输入翻转却全量扫描按 64B 对齐放大的 `input_changes_` 数组冲刷 32 KB L1D |
| `global_update` | `0.792` | `8.7%` | 单核最大 `update_push = 0.302 s` | `negedge` 半步几乎零跨分区输出翻转，却仍拉起 `100,051` 次 32 线程屏障并扫描 `9,791` 个 `output_changes_` 分支 |

### 关键物理事实核查（双半步因果链）
1. **`Step 2t`（`posedge`, `clock: 0 -> 1`）**：
   - 入口处因前一拍 `Step 2t-1`（`negedge`）无跨分区输出更新，**全部 32 个分区的跨分区 `input_changes_` 恒为全零**，仅有非追踪顶层时钟 `in_clock` 发生 `0 -> 1` 翻转；
   - Round 1 提交寄存器与计数器阵列（`commit_activated_readers_ = true`）；Round 2 收敛分区内组合锥及输出打包超节点，`refresh_outputs()` 标记 `output_changes_[i] = 1`；
   - `global_update` 将新提交的跨分区状态值写入下游 `unit_part_dst_->in_*` 并置 `input_changes_[idx * 64] = 1`。
2. **`Step 2t+1`（`negedge`, `clock: 1 -> 0`）**：
   - **`part_eval` 并非空转**：下游分区必须在 `Step 2t+1` 的 Round 1 消费 `Step 2t` 末尾推入的跨分区状态输入，收敛组合逻辑锥以供下一次 `posedge` 采样；
   - **但 `Step 2t+1` 末尾的 `global_update` 几乎完全为空**：RepCut 仅在状态边界切分，香山全图 `352,330` 个状态写原语中 `352,240` 个为 `posedge` 触发（仅 `2` 个 `negedge` 与 `88` 个 latch）；且 `F1` 生成代码中 `9,791` 个跨分区写块 **100% 受 `output_changes_` 追踪（`untracked_unit_writes = 0`）**，顶层标量输出仅 `5` 个。

---

## 2. 正交子机制与冻结切分消融设计（Route C）

为彻底消除重切分（`Mt-KaHyPar` 种子噪声）对运行时与代码生成收益评估的干扰，Route C **严格冻结 `F1`（`seed=1`，`assignment_sha256 = f9a8619243cf...`，`banked_registers = 32,043`）的 32 分区切分**，通过显式属性与环境变量开关正交叠加各子机制：

- **`F1`（冻结基线）**：保持 `F1` 切分与既有 RepCut/GrhSim 代码生成。
- **`C1`（`repcut_fuse_load_epoch` / `WOLVRIX_REPCUT_FUSE_LOAD_EPOCH=1`：`input_load` 屏障融合 + 单缓存行 Epoch 广播唤醒）**：
  1. 在 `grhSim` 模式下将各分区顶层只读输入拷贝（`top_in_* -> unit_part_k_->in_*`）直接内联至 `run_eval_part_k_` 入口，彻底消除每半步独立的 `load_step_fns_` 32 线程屏障（100k 周期共消除 `200,102` 次全核屏障），同时完整保留 `[WOLVI][step-timing]` 与 `WOLVI_REPCUT_TIMING_JSONL` schema。
  2. 在 `all-spin` 快速路径中，以单缓存行 `alignas(64) BroadcastPhaseState`（`epoch` + `fns`）release 原子发布替代宿主对 31 个 worker 私有缓存行的串行 RFO 写唤醒循环，使 4 个 EPYC CCD 上的 31 个核心以 Shared 态并发唤醒；归并侧保留各 worker 独占缓存行 `completedEpoch` acquire 轮询。
- **`C12`（`C1` + `repcut_skip_empty_update` / `WOLVRIX_REPCUT_SKIP_EMPTY_UPDATE=1`：64-bit 分组输出刷新与空 `global_update` 零屏障跳过）**：
  1. 在 `GrhSIM_<model>::refresh_outputs()` 中按 64-bit `output_touched_[w]` 分组快跳未触达输出端口，并维护 `any_output_changed_` 汇总位，使无翻转分区在 `run_update_final_part_k_` 入口 `O(1)` 返回且免于无意义清空 `output_changes_`。
  2. 将 `unit_to_top` 顶层输出（5 个标量）移入宿主内联 `refresh_final_top_outputs_()`；各 worker 在 `eval` 结束时记录 `hasPendingUpdate`，宿主归并发现 `!anyFinalUpdate` 时**直接跳过整次 `normal_update_step_fns_` 32 线程屏障**（消除全部 `~100,051` 次 `negedge` 更新屏障）。
- **`C3a`（`sparse_batch_dispatch` / `WOLVRIX_GRHSIM_SPARSE_BATCH_DISPATCH=1`：纯分区内稀疏批分派）**：
  1. 在 `emitDirectPhaseDispatch` 中将连续单字节活跃标志的计算批次（`2 / 4 / 8` 字节 `supernode_active_curr_`）聚合为单次 `uint16_t / uint32_t / uint64_t` 非零预检，慢路径内重读实时活跃字节以严格保持同轮前向激活语义，减少跨 `96 MB` `.text` 的空批次调用。
  2. 基于 `buildCommitEventWordClusters` 在 `eval_with_input_changes` 调用侧对纯边沿触发的 `eval_commit_batch_*()` 施加 `hot_event_posedge_` 等精确边沿门控，在 `posedge` Round 2 与 `negedge` Round 1 直接跳过纯 `posedge` 大型提交 TU（如 `sched_213` / `sched_214`）。
- **`C3b`（`repcut_input_summary` / `WOLVRIX_REPCUT_INPUT_SUMMARY=1`：跨分区追踪输入零翻转快跳，含两版微架构实现对比）**：
  - 背景物理机制：为避免 `global_update` 阶段不同发送核伪共享，`Gpart_k::input_changes_` 按每端口独占 64B 缓存行对齐分配（`trackedPorts.size() * 64u`，在 `P08` 上达数十 KB，超出 Zen 4 单核 `32 KB` L1D 容量）。若不加汇总门控，每个 `posedge` 半步（明明无任何跨分区输入变化）仍会 4 次全量扫过这数百条缓存行，反复冲刷 L1D。
  - **初版 `C123`（接收端原子汇总位）**：由发送线程在 `global_update` 中调用 `sink->mark_input_changed()` 写接收分区共享缓存行 `any_input_changed_`。Block 1 实测揭示该单缓存行被跨 4 个 CCD 的十余个发送核并发写入，引发 `+56~63 ms` 跨 CCD RFO 写争用。
  - **终版 `C123e`（零 RFO 宿主阶段脏标志 `normal_inputs_dirty_` / `early_inputs_dirty_`）**：利用“所有追踪输入严格来自 `unit_to_unit` 边，且 `C2` 已在宿主侧精确知晓上一拍 `early_update` / `normal_update` 是否执行”的不变量，直接在 `WolviRepCutGrhSimSim` 上维护阶段级 `early_inputs_dirty_` / `normal_inputs_dirty_`，随既有阶段屏障零额外同步传入 `eval_tracked_repcut(bool anyChanged)`。**`global_update` 阶段零原子写、零跨核 RFO 争用**，同时 100% 消除全部 `100,051` 个 `posedge` 半步对 `input_changes_` 的 64B 步长全量扫描与快照拷贝。

---

## 3. 执行阶段追踪

- [x] **Stage 0**：完成 `F1` 宿主墙钟物理拆解与正交消融方案制定。
- [x] **Stage 1**：在 [verilator_repcut_package.cpp](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/wolvrix/lib/emit/verilator_repcut_package.cpp)、[grhsim_cpp.cpp](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/wolvrix/lib/emit/grhsim_cpp.cpp)、[grhsim_repcut_unit.cpp](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/wolvrix/lib/emit/grhsim_repcut_unit.cpp) 中实现受控开关，并在 [test_emit_grhsim_repcut_package.cpp](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/wolvrix/tests/emit/test_emit_grhsim_repcut_package.cpp) 新增 `runRuntimeFastpathCase` 覆盖 `Early + Normal`、重初始化、异常传播、`N=1/2/3` 线程及 JSONL 契约。
- [x] **Stage 2**：通过 `emit-grhsim-repcut-package`、`ctest -R grhsim32-static-communication`（1/1）及 [test_grhsim32.py](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/scripts/test_grhsim32.py)（25/25）全量回归。
- [x] **Stage 3**：基于冻结 `F1` 切分构建全部五个实验臂（`C1`: `bf65814094c6`、`C12`: `817d6c7fcb4c`、`C123`: `7441bdf6983f`、`C123a`: `1aa9dfb85e16`、`C123e`: `856918e8f994`），五臂全部通过 CoreMark 100,000 周期 `serial` 与 `atomic32` `35,064` 条 `PERF` 计数器精确对齐（`8,512` 非零，`missing=0, extra=0`）及 `node030` 三负载各 `99,999` 条在线 NEMU DiffTest 提交轨迹 SHA-256 逐字节对齐。
- [x] **Stage 4a（Block 1：96 样本 `F1 / C1 / C12 / C123`）**：完成首轮四臂平衡拉丁方评测（24/24 组 100% 2 MiB 代码大页命中），验证 `C1` 与 `C2` 显著正收益，并精准捕获 `C123` 中接收端原子汇总位导致的 `+56~63 ms` 跨 CCD RFO 写争用。
- [x] **Stage 4b（Block 2：96 样本 `F1 / C12 / C123a / C123e`）**：解耦纯 `C3a`（`C123a`）与零 RFO 阶段脏标志 `C3b`（`C123e`），完成第二轮 96 样本平衡拉丁方评测（24/24 组 100% 代码大页命中），彻底消除更新争用并实现全阶段单调提速。
- [x] **Stage 5（Block 3：96 样本 `F1 / F12P / C123e / F12P_C123e` 2×2 正交组合验证）**：零重求解复用 `F12P` 切分（`seed=2`，`banked_registers = 31,729`）构建 `F12P_C123e`（`00958ab2ac67`），通过双模式 `35,064` `PERF` 与三负载 `99,999` DiffTest 校验并完成 `node030` 96 样本正交配对评测，精准定性 `stateEdgeScale = 0` 下锥复制与 `posedge` 跨核流量对整机墙钟的边界约束，并定位 `F1` 关键路径分区 `P08` 的核心硬件模块组成（`FTQ + Rename/RAT`）。

---

## 4. `node030` Block 1 配对实测与跨 CCD RFO 争用诊断（96 样本）

评测环境：`node030`，`CPU96-127`（`NUMA1`，SMT 兄弟核 `CPU288-319` 空闲率均 `>99%`，远端私有 NUMA 页 `= 0`），`setarch -R`，NEMU DiffTest 开启，`codepages="auto"`（96/96 样本 `huge_ratio = 1.0`），Williams 平衡拉丁方 8 组 × 3 负载。原始数据见 [samples.csv](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/build/route-c-runtime-fastpath-20261202/samples.csv) 与 [timing-summary.json](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/build/route-c-runtime-fastpath-20261202/timing-summary.json)。

| 负载 | 实验臂 | 墙钟 `wall` (`s`) | 宿主 `host` (`s`) | `input_load` (`s`) | `part_eval` (`s`) | 最慢核 `maxW` (`s`) | 屏障间隙 `slack` (`s`) | 32 核累计 `part_sum` (`s`) | `global_update` (`s`) | 32 核累计 `upd_sum` (`s`) | 配对加速比（vs `F1`） |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| **CoreMark** | `F1` | `8.113` | `8.022` | `0.377` | `6.758` | `5.535` | `1.199` | `88.613` | `0.727` | `3.078` | `1.0000×` |
| **CoreMark** | `C1` | `7.582` | `7.489` | **`0.000`** | `6.706` | `5.617` | `1.090` | `88.627` | `0.601` | `3.284` | **`1.0722×` (`8/8`, `−0.547s`)** |
| **CoreMark** | `C12` | `7.505` | `7.409` | **`0.000`** | `6.738` | `5.629` | **`1.077`** | `88.289` | **`0.497`** | **`2.982`** | **`1.0852×` (`8/8`, `−0.641s`)** |
| **CoreMark** | `C123` | **`7.460`** | **`7.366`** | **`0.000`** | **`6.631`** | **`5.481`** | `1.118` | **`86.375`** | `0.560` | `4.598` | **`1.0896×` (`8/8`, `−0.668s`)** |
| **MicroBench** | `F1` | `7.579` | `7.479` | `0.352` | `6.334` | `4.999` | `1.324` | `80.632` | `0.645` | `2.628` | `1.0000×` |
| **MicroBench** | `C1` | `7.056` | `6.966` | **`0.000`** | `6.273` | `5.001` | `1.259` | `80.555` | `0.551` | `2.746` | **`1.0725×` (`8/8`, `−0.512s`)** |
| **MicroBench** | `C12` | `6.963` | `6.869` | **`0.000`** | `6.282` | `5.040` | `1.250` | `80.189` | **`0.443`** | **`2.456`** | **`1.0879×` (`8/8`, `−0.609s`)** |
| **MicroBench** | `C123` | **`6.946`** | **`6.852`** | **`0.000`** | **`6.204`** | **`4.972`** | **`1.234`** | **`78.324`** | `0.501` | `3.791` | **`1.0932×` (`8/8`, `−0.645s`)** |
| **Linux** | `F1` | `9.155` | `9.059` | `0.383` | `7.687` | `6.396` | `1.244` | `106.159` | `0.787` | `4.140` | `1.0000×` |
| **Linux** | `C1` | `8.515` | `8.424` | **`0.000`** | `7.551` | `6.406` | `1.099` | `105.753` | `0.666` | `4.414` | **`1.0702×` (`8/8`, `−0.601s`)** |
| **Linux** | `C12` | **`8.410`** | **`8.308`** | **`0.000`** | `7.541` | `6.502` | **`1.063`** | `105.175` | **`0.557`** | **`4.023`** | **`1.0886×` (`8/8`, `−0.745s`)** |
| **Linux** | `C123` | `8.420` | `8.325` | **`0.000`** | **`7.509`** | **`6.333`** | `1.113` | **`103.625`** | `0.615` | `5.693` | **`1.0897×` (`8/8`, `−0.754s`)** |

**Block 1 诊断结论**：
- **`F1 -> C1`**：`input_load` 彻底归零（`−0.35~0.38s`），单缓存行 `epoch` 广播同时削减了 `part_eval` 屏障间隙（`−0.05~0.17s`）与 `global_update` 屏障开销（`−0.10~0.12s`），单步赢得 **`1.070×–1.073×`（`24/24` 全胜）**。
- **`C1 -> C12`**：跳过 `negedge` 空更新屏障使 `global_update` 再降 `−0.104~0.108s`，64-bit `output_touched_` 分组刷新顺带削减 `part_sum` `−0.34~0.56s`，相对 `C1` 赢得 **`23/24` 胜（整机相对 `F1` 达 `1.085×–1.089×`）**。
- **`C12 -> C123` 的正负抵消**：`C123` 使 `part_sum` 骤降 `−1.66~1.90s`、最慢核 `P08` 下降 `−64~98 ms`，但 `mark_input_changed()` 跨 CCD 写共享缓存行导致 `upd_sum` 暴涨 `+41%~+54%`（`global_update` 回升 `+56~63 ms`），吞噬了大半分区内收益。

---

## 5. `node030` Block 2 解耦消融与零争用终版 `C123e` 实测（96 样本）

为严格隔离 **`C3a`（纯分区内 64-bit 活跃字聚合 + 提交批边沿门控）** 与 **`C3b`（零 RFO 宿主阶段输入脏标志 `normal_inputs_dirty_`）**，在相同 `node030` 准入条件下执行第二轮 96 样本 Williams 平衡拉丁方评测（24/24 组 100% 2 MiB 代码大页命中）。原始数据见 [samples-block2.csv](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/build/route-c-runtime-fastpath-20261202/samples-block2.csv) 与 [timing-summary-block2.json](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/build/route-c-runtime-fastpath-20261202/timing-summary-block2.json)。

### 5.1 四臂中位数总览（`F1` vs `C12` vs `C123a` vs `C123e`）

| 负载 | 实验臂 | 墙钟 `wall` (`s`) | 等效频率 | 宿主 `host` (`s`) | `part_eval` (`s`) | 最慢核 `maxW` (`s`) | 屏障间隙 `slack` (`s`) | 32 核累计 `part_sum` (`s`) | `global_update` (`s`) | 32 核累计 `upd_sum` (`s`) | 配对加速比（vs `F1`） |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| **CoreMark** | `F1` | `8.054` | `12.42 kHz` | `7.962` | `6.729` | `5.535` | `1.184` | `88.712` | `0.705` | `3.129` | `1.0000×` |
| **CoreMark** | `C12` | `7.429` | `13.46 kHz` | `7.335` | `6.672` | `5.590` | **`1.078`** | `88.220` | `0.494` | `2.970` | **`1.0847×` (`8/8`, `−0.628s`)** |
| **CoreMark** | `C123a` (`+C3a`) | `7.442` | `13.44 kHz` | `7.344` | `6.679` | `5.527` | `1.139` | `87.362` | `0.497` | `2.960` | **`1.0832×` (`8/8`, `−0.619s`)** |
| **CoreMark** | **`C123e` (`+C3a+C3b`)** | **`7.359`** | **`13.59 kHz`** | **`7.265`** | **`6.628`** | **`5.476`** | `1.120` | **`86.334`** | **`0.478`** | **`2.867`** | **`1.0936×` (`8/8`, `−0.690s`)** |
| **MicroBench** | `F1` | `7.651` | `13.07 kHz` | `7.556` | `6.358` | `5.000` | `1.348` | `80.703` | `0.665` | `2.597` | `1.0000×` |
| **MicroBench** | `C12` | `6.985` | `14.32 kHz` | `6.886` | `6.291` | `5.038` | **`1.244`** | `80.270` | `0.442` | `2.463` | **`1.0936×` (`8/8`, `−0.655s`)** |
| **MicroBench** | `C123a` (`+C3a`) | `6.906` | `14.48 kHz` | `6.811` | `6.221` | `4.964` | `1.249` | `79.000` | `0.447` | `2.450` | **`1.1051×` (`8/8`, `−0.728s`)** |
| **MicroBench** | **`C123e` (`+C3a+C3b`)** | **`6.826`** | **`14.65 kHz`** | **`6.735`** | **`6.165`** | **`4.938`** | **`1.244`** | **`78.168`** | **`0.430`** | **`2.367`** | **`1.1218×` (`8/8`, `−0.833s`)** |
| **Linux** | `F1` | `9.092` | `11.00 kHz` | `8.996` | `7.625` | `6.475` | `1.139` | `105.999` | `0.793` | `4.157` | `1.0000×` |
| **Linux** | `C12` | `8.367` | `11.95 kHz` | `8.276` | `7.518` | `6.454` | **`1.081`** | `105.358` | `0.549` | `4.045` | **`1.0836×` (`8/8`, `−0.701s`)** |
| **Linux** | `C123a` (`+C3a`) | `8.457` | `11.82 kHz` | `8.360` | `7.598` | `6.393` | `1.151` | `104.641` | `0.556` | `4.031` | **`1.0767×` (`8/8`, `−0.646s`)** |
| **Linux** | **`C123e` (`+C3a+C3b`)** | **`8.287`** | **`12.07 kHz`** | **`8.191`** | **`7.458`** | **`6.331`** | `1.109` | **`103.478`** | **`0.536`** | **`3.898`** | **`1.0955×` (`8/8`, `−0.792s`)** |

### 5.2 关键配对差分表（`C12 -> C123a -> C123e` 逐步归因）

| 对比对 | CoreMark 配对比 (`胜/8`, `Δwall`, `ΔmaxW`, `Δupd`, `Δpart_sum`) | MicroBench 配对比 (`胜/8`, `Δwall`, `ΔmaxW`, `Δupd`, `Δpart_sum`) | Linux 配对比 (`胜/8`, `Δwall`, `ΔmaxW`, `Δupd`, `Δpart_sum`) |
|---|---|---|---|
| `F1 / C1`（Block 1：屏障融合+Epoch） | **`1.0722×`** (`8/8`, `−0.547s`, `+0.058s`, `−0.121s`, `−0.028s`) | **`1.0725×`** (`8/8`, `−0.512s`, `−0.008s`, `−0.096s`, `−0.021s`) | **`1.0702×`** (`8/8`, `−0.601s`, `+0.011s`, `−0.120s`, `−0.378s`) |
| `C1 / C12`（Block 1：空更新零屏障跳过） | **`1.0120×`** (`7/8`, `−0.089s`, `+0.029s`, `−0.104s`, `−0.338s`) | **`1.0106×`** (`8/8`, `−0.074s`, `+0.076s`, `−0.108s`, `−0.426s`) | **`1.0115×`** (`8/8`, `−0.097s`, `+0.008s`, `−0.108s`, `−0.564s`) |
| `C12 / C123a`（Block 2：纯 `C3a` 批分派） | `0.9961×` (`3/8`, `+0.029s`, `−0.020s`, `+0.003s`, **`−0.943s`**) | **`1.0116×`** (`7/8`, `−0.081s`, `−0.052s`, `+0.005s`, **`−1.232s`**) | `0.9890×` (`1/8`, `+0.093s`, `−0.001s`, `+0.005s`, **`−0.640s`**) |
| `C123a / C123e`（Block 2：纯零争用 `C3b`） | **`1.0140×`** (`6/8`, `−0.103s`, **`−0.054s`**, **`−0.020s`**, **`−1.062s`**) | **`1.0141×`** (`6/8`, `−0.096s`, **`−0.026s`**, **`−0.017s`**, **`−0.856s`**) | **`1.0189×`** (`7/8`, `−0.158s`, **`−0.077s`**, **`−0.020s`**, **`−1.190s`**) |
| **`C12 / C123e`（完整零争用 `C3`）** | **`1.0092×`** (**`8/8`**, **`−0.068s`**, **`−0.072s`**, **`−0.016s`**, **`−1.872s`**) | **`1.0180×`** (**`8/8`**, **`−0.123s`**, **`−0.101s`**, **`−0.011s`**, **`−2.135s`**) | **`1.0092×`** (**`7/8`**, **`−0.077s`**, **`−0.079s`**, **`−0.012s`**, **`−1.990s`**) |
| **`F1 / C123e`（Route C 总收益）** | **`1.0936×`** (**`8/8`**, **`−0.690s`**) | **`1.1218×`** (**`8/8`**, **`−0.833s`**) | **`1.0955×`** (**`8/8`**, **`−0.792s`**) |

### 5.3 核心微架构归因与全局演进里程碑

1. **为什么零争用 `C3b`（`C123a -> C123e`）连 `global_update` 都比 `C12` 再降 `11–16 ms`？**
   - 相比 `C123` 因跨核写 `any_input_changed_` 导致 `global_update` 恶化 `+58~63 ms`，`C123e` 改由宿主阶段布尔位 `normal_inputs_dirty_` 驱动，不仅实现了 **零发送端指令与零跨 CCD RFO**，还因 `posedge` 求值期间不再扫过数十 KB 的 64B 步长 `input_changes_` 数组，避免了各核 `32 KB` L1D 中热状态与 `output_changes_` 被挤出，使紧随其后的 `posedge` `global_update` 额外提速 `11–16 ms`（`upd_sum` 从 `2.97s / 2.46s / 4.05s` 进一步降至 `2.87s / 2.37s / 3.90s`）。
   - 与此同时，瓶颈分区 `P08`（`maxW`）在三负载上一致下降 **`−72 ms / −101 ms / −79 ms`**，`C12 -> C123e` 在 24 组配对中拿下 **`23/24` 胜（CoreMark `8/8`、MicroBench `8/8`、Linux `7/8`）**。
2. **多阶段累计进展对照（`node030` 100,000 周期实测中位数）**：

| 阶段里程碑 | CoreMark (`wall` / 频率) | MicroBench (`wall` / 频率) | Linux (`wall` / 频率) | 关键机制贡献 |
|---|---:|---:|---:|---|
| Route B2 基线（`B2BD`） | `8.759 s` (`11.42 kHz`) | `8.077 s` (`12.38 kHz`) | `9.957 s` (`10.04 kHz`) | 计数器银行化 `A2` + BPU/RobWbMeta C 模型 |
| Route B3 修复基线（`F1`） | `8.054 s` (`12.42 kHz`) | `7.651 s` (`13.07 kHz`) | `9.092 s` (`11.00 kHz`) | `--pre-bank-accumulate` 消除切分图幽灵权重 |
| **Route C 终版（`C123e`）** | **`7.359 s` (`13.59 kHz`)** | **`6.826 s` (`14.65 kHz`)** | **`8.287 s` (`12.07 kHz`)** | **屏障融合 + 单行 Epoch + 空更新跳过 + 零争用稀疏分派/输入汇总（较 `B2BD` 累计提速 `1.190× / 1.183× / 1.202×`）** |

3. **`C123e` 之后的剩余瓶颈画像**：
   - 在 Linux `8.287 s`（宿主 `8.191 s`）中：`input_load = 0.000 s`（`0%`），`global_update = 0.536 s`（仅占 `6.5%`），**`part_eval = 7.458 s` 已占宿主时间的 `91.1%`**。
   - 在 `part_eval` 内部，32 分区平均求值耗时仅 `3.234 s`，而**单一最慢分区 `P08` 独占 `6.331 s`（全部 48 组评测 `100%` 由 `P08` 卡住关键路径，接近全核均值的 `2.0×`）**。

---

## 6. `F12P + C123e` 2×2 正交组合实测与关键路径模块归因（Block 3，96 样本）

为低成本检验 Route B3 纯静态稀疏度先验切分 `F12P`（`--pre-bank-accumulate --bit-hold-fix --static-sparsity-prior`，`seed=2`，`assignment_sha256 = 988576dcd9a7...`，`banked_registers = 31,729`）与 Route C 运行时快速路径 `C123e` 的正交叠加效应，直接复用 `F12P` 的 `partitioned.json` 构建 `F12P_C123e`（`emu = 00958ab2ac67`），通过双模式 `35,064` `PERF` 与三负载 `99,999` DiffTest 校验后，在 `node030`（`CPU96-127`, `NUMA1`，96/96 样本 100% 命中 2 MiB 代码大页）执行 `F1 / F12P / C123e / F12P_C123e` 四臂 2×2 正交平衡拉丁方评测（注：本轮期间 `node030` 其他 NUMA 节点存在共享内存带宽负载，四臂在每组内按平衡拉丁方紧邻混跑，组内配对比值完全受控）。原始记录见 [samples-f12p.csv](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/build/route-c-runtime-fastpath-20261202/samples-f12p.csv) 与 [timing-summary-f12p.json](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/build/route-c-runtime-fastpath-20261202/timing-summary-f12p.json)。

### 6.1 2×2 正交四臂中位数与组内配对比值

| 负载 | 实验臂 | 墙钟 `wall` (`s`) | `part_eval` (`s`) | 最慢核 `maxW` (`s`) | 屏障间隙 `slack` (`s`) | 32 核累计 `part_sum` (`s`) | `global_update` (`s`) | 32 核累计 `upd_sum` (`s`) | 最慢分区 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|
| **CoreMark** | `F1` | `8.415` | `6.922` | `5.723` | `1.200` | `91.678` | `0.796` | `3.371` | `P08` (8/8) |
| **CoreMark** | `F12P` | `8.400` | `6.819` | `5.061` | `1.774` | `94.363` | `0.882` | `4.925` | `P04` (7/8), `P19` (1/8) |
| **CoreMark** | **`C123e` (`F1+C123e`)** | **`7.594`** | `6.794` | `5.653` | **`1.160`** | **`88.874`** | **`0.542`** | **`3.329`** | `P08` (8/8) |
| **CoreMark** | `F12P_C123e` | `7.653` | **`6.717`** | **`5.028`** | `1.637` | `92.281` | `0.622` | `4.380` | `P04` (8/8) |
| **MicroBench** | `F1` | `7.820` | `6.447` | `5.139` | `1.344` | `82.798` | `0.714` | `2.954` | `P08` (8/8) |
| **MicroBench** | `F12P` | `7.940` | `6.433` | `4.746` | `1.715` | `85.672` | `0.828` | `4.208` | `P04` (7/8), `P03` (1/8) |
| **MicroBench** | **`C123e` (`F1+C123e`)** | **`7.091`** | `6.346` | `5.075` | **`1.290`** | **`80.535`** | **`0.480`** | **`2.713`** | `P08` (8/8) |
| **MicroBench** | `F12P_C123e` | `7.177` | **`6.325`** | **`4.698`** | `1.641` | `83.958` | `0.561` | `3.737` | `P04` (8/8) |
| **Linux** | `F1` | `9.504` | `7.913` | `6.724` | `1.214` | `109.994` | `0.883` | `4.839` | `P08` (8/8) |
| **Linux** | `F12P` | `9.665` | `7.827` | `6.167` | `1.685` | `113.622` | `1.008` | `6.623` | `P04` (5/8), `P19` (3/8) |
| **Linux** | **`C123e` (`F1+C123e`)** | **`8.537`** | `7.636` | `6.584` | **`1.144`** | **`105.801`** | **`0.604`** | **`4.511`** | `P08` (8/8) |
| **Linux** | `F12P_C123e` | `8.735` | **`7.630`** | **`6.042`** | `1.588` | `110.351` | `0.726` | `5.956` | `P04` (8/8) |

| 关键正交对比对 | CoreMark (`比值`, `胜/8`, `Δwall`, `Δeval`, `ΔmaxW`, `Δslack`, `Δupd`, `Δpart_sum`) | MicroBench (`比值`, `胜/8`, `Δwall`, `Δeval`, `ΔmaxW`, `Δslack`, `Δupd`, `Δpart_sum`) | Linux (`比值`, `胜/8`, `Δwall`, `Δeval`, `ΔmaxW`, `Δslack`, `Δupd`, `Δpart_sum`) |
|---|---|---|---|
| `F1 / C123e`（`F1` 上叠加 Route C） | **`1.1087×`** (`7/8`, `−0.799s`, `−0.140s`, `−0.072s`, `−0.065s`, `−0.264s`, `−2.405s`) | **`1.1062×`** (`8/8`, `−0.757s`, `−0.133s`, `−0.041s`, `−0.054s`, `−0.235s`, `−2.287s`) | **`1.0996×`** (`8/8`, `−0.850s`, `−0.157s`, `−0.167s`, `−0.055s`, `−0.279s`, `−3.123s`) |
| **`F12P / F12P_C123e`（`F12P` 上叠加 Route C）** | **`1.1048×`** (**`8/8`**, **`−0.791s`**, **`−0.159s`**, `−0.059s`, `−0.095s`, **`−0.257s`**, `−2.532s`) | **`1.1221×`** (**`8/8`**, **`−0.882s`**, **`−0.199s`**, `−0.075s`, `−0.126s`, **`−0.271s`**, `−2.605s`) | **`1.1069×`** (**`8/8`**, **`−0.929s`**, **`−0.217s`**, `−0.136s`, `−0.101s`, **`−0.289s`**, `−3.095s`) |
| `F1 / F12P_C123e`（相对 `F1` 联合加速） | **`1.1047×`** (**`8/8`**, `−0.783s`, `−0.222s`, **`−0.674s`**, `+0.448s`, `−0.191s`, `+0.545s`) | **`1.0992×`** (**`8/8`**, `−0.706s`, `−0.177s`, **`−0.468s`**, `+0.236s`, `−0.162s`, `+0.439s`) | **`1.0874×`** (**`8/8`**, `−0.773s`, `−0.291s`, **`−0.676s`**, `+0.378s`, `−0.160s`, `+0.049s`) |
| **`C123e / F12P_C123e`（Route C 下切分对比）** | `0.9980×` (`3/8`, **`+0.015s`**, **`−0.109s`**, **`−0.632s`**, `+0.477s`, `+0.075s`, **`+2.750s`**) | `0.9971×` (`3/8`, **`+0.020s`**, **`−0.078s`**, **`−0.371s`**, `+0.345s`, `+0.076s`, **`+2.697s`**) | `0.9870×` (`0/8`, **`+0.111s`**, **`−0.072s`**, **`−0.504s`**, `+0.470s`, `+0.123s`, **`+3.557s`**) |

### 6.2 关键物理结论与下一步工程决策

1. **Route C 运行时优化具备跨切分普适性且在 `F12P` 上绝对减时更大**：
   - `F12P -> F12P_C123e` 在三类负载上取得 **`24/24` 全胜（`1.1048× / 1.1221× / 1.1069×`，绝对墙钟减少 `0.79s–0.93s`）**，同时创下全实验最低的 `part_eval`（`6.717s / 6.325s / 7.630s`）与最低的单核峰值 `maxW`（较 `C123e` 再降 `−632 ms / −371 ms / −504 ms`）。
2. **为什么 `F12P_C123e` 压低了 `500–630 ms` 的 `maxW`，整机墙钟却仍与 `C123e`（`F1` 切分）持平或慢 `15–111 ms`？**
   - **`stateEdgeScale = 0` 下的组合锥复制与打包膨胀（`Δpart_sum = +2.70s ~ +3.56s`）**：在零割边惩罚下强行拆散紧密耦合的热点控制逻辑，导致跨分区共享组合扇出锥在多个接收分区重复求值，32 核总求值工作量反而增加了 `2.7–3.6 秒`；
   - **逐拍瓶颈核轮换抖动（`Δslack = +345 ~ +477 ms`）**：100,000 周期累计最慢核虽然从 `P08`（`6.58s`）降为 `P04`（`6.04s`），但不同周期最慢核在 `P04 / P19 / P03` 之间轮换，吃掉了约 80% 的单核均值削减，仅剩 `−72 ~ −109 ms` 的 `part_eval` 净收益；
   - **真实的 `posedge` 跨核状态搬运增量（`Δupd = +75 ~ +123 ms`）**：即使 `C123e` 已消除全部 `negedge` 空屏障，`F12P` 在 `posedge` 真实翻转的跨核状态线仍比 `F1` 多 `+32%~+38%`（Linux `upd_sum: 5.96s` vs `4.51s`），仅此一项便刚好抵消 `part_eval` 的 `−72 ~ −109 ms` 净赢面。
3. **`F1` 瓶颈分区 `P08` 的内部硬件构成拆解与主攻方向确认**：
   - 静态盘点 `C123e` 生成包可见：`P08` 代码体积仅 `42.15 MB`（远小于富含冷向量/浮点逻辑的 `P00 = 108.6 MB`、`P21 = 63.9 MB`），却独占 `6.33 s` 求值耗时；其内部核心热点高度集中于两块每拍必翻转的多端口密集控制结构：
     1. **前端 `FTQ`（`frontend_inner_ftq`：`ftq__GEN`、`metaQueueRedirect_0`、`metaQueueCommit_0`、`resolveQueue` 及 34 个 `mem_rtm_mem_cpu` 阵列）**；
     2. **后端重命名表 `Rename / RAT`（`backend_inner_ctrlBlock_rename_rat` 推测/架构寄存器别名表）**。
   - **明确决策**：保留 **`C123e`（`F1` 切分 + Route C 零争用快速路径）** 作为当前整机最优默认基线；不再在 `stateEdgeScale = 0` 纯重切分上消耗迭代预算，直接转向 **方向 2——针对 `FTQ` / `Rename(RAT)` 等高翻转控制结构推进高层 C 模型替换或分区内阵列求值精简**，从源头削减 `P08` 的真实计算量（而非将其跨核切碎引发锥复制）。

---

## 7. 产物与代码索引

- 核心代码实现：
  - [verilator_repcut_package.cpp](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/wolvrix/lib/emit/verilator_repcut_package.cpp)（`repcut_fuse_load_epoch`、`repcut_skip_empty_update`、零 RFO 阶段输入脏标志 `early_inputs_dirty_` / `normal_inputs_dirty_`）
  - [grhsim_cpp.cpp](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/wolvrix/lib/emit/grhsim_cpp.cpp)（64-bit `output_touched_` 分组输出刷新、`any_output_changed_`、64-bit 连续活跃字预检与提交批边沿门控 `sparse_batch_dispatch`、`any_external_input_changed` 门控 `repcut_input_summary`）
  - [grhsim_repcut_unit.cpp](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/wolvrix/lib/emit/grhsim_repcut_unit.cpp)（`any_output_changed()` 与零原子 `eval_tracked_repcut(bool anyChanged)` 适配层）
  - [test_emit_grhsim_repcut_package.cpp](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/wolvrix/tests/emit/test_emit_grhsim_repcut_package.cpp)（`runRuntimeFastpathCase` 单元回归）
- 构建与评测脚本：
  - [build_c_arms.py](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/build/route-c-runtime-fastpath-20261202/build_c_arms.py)
  - [measure_c_node030.py](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/build/route-c-runtime-fastpath-20261202/measure_c_node030.py)
- 实验汇总与 `node030` 288 样本原始记录：
  - [c-build-summary.json](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/build/route-c-runtime-fastpath-20261202/c-build-summary.json)
  - Block 1（`F1 / C1 / C12 / C123`）：[samples.csv](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/build/route-c-runtime-fastpath-20261202/samples.csv)、[timing-summary.json](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/build/route-c-runtime-fastpath-20261202/timing-summary.json)
  - Block 2（`F1 / C12 / C123a / C123e`）：[samples-block2.csv](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/build/route-c-runtime-fastpath-20261202/samples-block2.csv)、[timing-summary-block2.json](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/build/route-c-runtime-fastpath-20261202/timing-summary-block2.json)
  - Block 3（`F1 / F12P / C123e / F12P_C123e`）：[samples-f12p.csv](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/build/route-c-runtime-fastpath-20261202/samples-f12p.csv)、[timing-summary-f12p.json](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/build/route-c-runtime-fastpath-20261202/timing-summary-f12p.json)
