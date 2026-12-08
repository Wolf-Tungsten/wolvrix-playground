# Route G：面向单屏障融合的 GrhSim 发射器协同优化与纯静态单屏障后切微调报告（2026-12-03）

## 1. 执行摘要

在完成 **Route F（`P0`：跨拍延迟 `negedge(t-1) + posedge(t)` 单屏障融合 + 校准 `__rdtsc()` 计时，`E2f -> F12` 提速 `1.160× ~ 1.188×`）** 后，本轮推进 **Route G（新 `P1` + 新 `P2`）**，围绕单屏障周期执行模型同时攻克了**发射器指令级开销**、**32 分区发射/编译迭代瓶颈**与**纯静态单屏障后切微调目标对齐**：

1. **Step 0a — 跨 `u2u` 零值不动点证明消除 L2 门控时钟伪半拍屏障**（[verilator_repcut_package.cpp](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/wolvrix/lib/emit/verilator_repcut_package.cpp)）：证明 `clock == 0` 时经 DFT 选路 `mux(0, 0, clock & latch)` 派生的门控时钟恒为 `0`，将 `neg_u2u_edges` 从 `12` 压至 `5`（`G2f` 为 `6`），彻底消除 `P20 / P22 / P23` 半拍伪等待对 `P19 / P01` 的拖累。
2. **Step 0b — 基于 `Design::cloneSubdesign` 的 32 分区并行发射**（[grh.hpp](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/wolvrix/include/core/grh.hpp)、[grh.cpp](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/wolvrix/lib/core/grh.cpp)、[verilator_repcut_package.cpp](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/wolvrix/lib/emit/verilator_repcut_package.cpp)）：全量 32 分区 `grhsim32_replay` 发射耗时从 **`409.5s` 降至 `85.4s`（`4.79×` 加速）**，`7,800+` 个编译单元冷编译仅耗时 **`74.9s`**。
3. **新 P1 — 发射器数据通路与入口门控优化**（[grhsim_cpp.cpp](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/wolvrix/lib/emit/grhsim_cpp.cpp)）：
   - **P1a（精简端口级增量门控 + 死 `prev_in_` 快照剔除）**：对无位级掩码的受追踪输入仅在 `!external_input_changes` 回退路径更新 `prev_in_`，并在多端口共享种子组按端口脏标志跳过干净端口 `XOR` 扫描；同时通过实测消融（`G12` vs `G2`）验证并剥离了在 32 核跨 CCD 写直达路径上引发读改写停顿（`global_update +76~97ms`）与 `eval.cpp` 膨胀的 64-bit 字级掩码分支。
   - **P1b（全图广播掩码证明 `allBitsEqualValues` + `1,704` 条宽位掩码优先级选路链 + `2,647` 族稀疏 `Mux1H` 表读）**：识别 `(A & M) | (B & ~M)` 位掩码二选一链与 `1-bit` `kAnd`（如 `P17` `uopSelectMod`）/ `>64-bit` 宽 `Mux1H` 树，并将超节点读安全判定从粗粒度整超节点早退收敛为候选级精确 `canReadValueAt` 判定，使 `P17` 的 `Mux1H` 覆盖从 `63` 翻倍至 `124`。
4. **新 P2a & P2b — 通用字节切片 PLA 查表化 + 锁步提交读激活去重**（[grhsim_cpp.cpp](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/wolvrix/lib/emit/grhsim_cpp.cpp)）：
   - 对 `>= 16` 最小项的拼接约简 PLA 生成 128-bit 内容寻址 C++17 `inline` COMDAT 字节切片位集查表（全片共 `760` 处定义，高度命中译码重分区 `P04: 215`、`P17: 137`、`P30: 123`，跨 `normal`/`fullpass` 与多译码通道在 `.rodata` 自动去重）。
   - 对 `emitLockstepScalarWriteGroup` 成员的下游读超节点激活位与 `commit_activated_readers_` 去重合并。
5. **新 P2c — 100% 纯静态单屏障后切微调 `--fused-barrier`**（[postcut_refine.cpp](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/tools/grhsim32/postcut_refine.cpp)）：
   - **严格零运行实测数据、零魔数**：将静态后切目标从旧双屏障 `env(load0) + env(load1)` 切换为单屏障融合周期目标 **`env(load0 + load1)`**，并按目标函数自身几何衰减率 `theta = 0.72` 的精确 Schur 边际权重 `theta^rank(src)` 对候选切片排序。仅耗时 **`22.98s`** 即完成 `124` 次重复锥重汇聚消除，静态同步压降 `P30 / P17 / P21 / P08 / P04` 五大融合周期峰值，跨分区未捆绑总字数降至 `229,196`（较 `E2f` 再降 `-2,670` 字）。

### `node030` 权威配对基准结果总览（`CPU96-127`，`NUMA1`，`100%` 2MB 代码大页，8 组 Williams 平衡配对）

| 负载 | `F12` 中位 Wall | `G0`（Step 0a） | `G2`（冻结 `E2f` 切分 + 新 P1/P2ab） | **`G2f`（+ 纯静态 `--fused-barrier` 后切）** | **`F12 -> G2f` 配对净收益（胜率）** | **相对 `E2f` 累计加速比（`E2f -> F12 -> G2f`）** |
|---|---:|---:|---:|---:|---:|---:|
| **CoreMark** | `5.790 s` | `5.819 s` | `5.630 s`（`-0.214 s`, `8/8`） | **`5.558 s`**（静默组最低 **`5.478 s`**） | **`-0.240 s` / `1.0431×`（`8/8` 全胜）** | **`1.221×`** |
| **MicroBench** | `5.400 s` | `5.425 s` | `5.275 s`（`-0.137 s`, `8/8`） | **`5.247 s`**（静默组最低 **`5.127 s`**） | **`-0.170 s` / `1.0328×`（`8/8` 全胜）** | **`1.227×`** |
| **Linux** | `6.673 s` | `6.699 s` | `6.609 s`（`-0.107 s`, `7/8`） | **`6.433 s`**（静默组最低 **`6.353 s`**） | **`-0.232 s` / `1.0363×`（`8/8` 全胜）** | **`1.202×`** |

- **`24 / 24` 配对组全胜**：`G2f` 在三大负载全部 24 组 Williams 平衡配对中 `24/24` 击败 `F12`。
- **32 核累计分区算力开销大幅下降**：`part_sum` 在 CoreMark 下降 **`-8.56 s`**（`92.06s -> 83.70s`），MicroBench 下降 **`-7.98 s`**（`84.28s -> 76.26s`），Linux 下降 **`-9.34 s`**（`111.41s -> 102.41s`）。
- **100% 逐拍逐位精确等价**：全部实验臂均通过 `serial`（1T）+ `atomic32`（32T）共 `35,064` 条（`8,512` 非零）CoreMark `PERF` 计数器一致性校验，以及三负载各 `99,999` 条 NEMU DiffTest 退休轨迹 SHA-256 校验。

---

## 2. 关键技术设计与消融发现

### 2.1 Step 0a & 0b：门控时钟零值不动点证明与 32 分区并行发射

- **跨分区 `checkValueZeroWhenClockLow`**（[verilator_repcut_package.cpp](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/wolvrix/lib/emit/verilator_repcut_package.cpp#L1060-L1155)）：
  香山 L2 SRAM 阵列的门控时钟普遍具有 `dft_clk_mux = kMux(dft_en=0, dft_clk=0, clock & latch_q)` 结构。此前保守语法检查将该信号判为“下降沿潜在活跃事件”，导致 `P20 / P22 / P23` 的 `negedge` 半拍无法安全推迟，连带阻塞下游 `P19 / P01`。通过引入按模块缓存的代数零值证明与跨 `u2u` 边最小不动点迭代，静态证出 `clock == 0` 时该锥输出恒为 `0`，使 `neg_u2u_edges` 从 `12` 降至 `5`（仅保留真实 `negedge` 触发寄存器边），`P19` 单分区耗时立降 `-0.53s ~ -0.79s`。
- **子设计克隆与 32 分区并行发射**（[grh.cpp](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/wolvrix/lib/core/grh.cpp)、[verilator_repcut_package.cpp](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/wolvrix/lib/emit/verilator_repcut_package.cpp#L6225-L6320)）：
  新增 `Design::cloneSubdesign` 将每个分区可达实例闭包独立克隆，按当前进程 `sched_getaffinity` 可用核数自适应划分外层分区并发（`WOLVRIX_REPCUT_EMIT_JOBS`）与内层分片并发（`WOLVRIX_GRHSIM_EMIT_PARALLELISM`），把全量 32 分区发射耗时从 `409.5s` 压缩至 `85.4s`（`4.79×`），完全满足快速迭代与低编译开销约束。

### 2.2 新 P1 消融教训：为什么剥离跨 CCD 字级掩码（`G12 -> G2`）能追回 `+150~200ms`

在首轮冻结切分实验臂 `G12` 中，我们同时启用了跨分区 `copy_tracked_wide_words_mask_`（在发送端逐 64-bit 字比较接收端旧值并写 `+8u` 字级脏掩码）以及接收端 `eval_with_input_changes` 的逐字 `if (wmask & (1ULL << w))` 分支展开。`node030` 首轮 96 样本评测（[timing-summary-route-g.json](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/build/route-g-emitter-and-postcut-20261203/timing-summary-route-g.json)）暴露出两个极为关键的微架构反直觉现象：

1. **跨 CCD 读改写破坏写流式吞吐（`global_update` 回退 `+76ms ~ +97ms`）**：
   对于已通过 `output_changes_[idx] != 0` 门控的 `u2u` 宽端口，旧路径直接执行 `dst = src; input_changes_[slot] = 1;`（纯流式写合并 / RFO，无需等待远端核心旧缓存行返回到寄存器做逐字比较）。改为逐字比较生成 `changedMask` 后，发送核必须同步读取接收核私有的 `dst[0..words-1]` 与 `input_changes_[slot + 8u]`，引发跨 CCD L3 读取停顿。
2. **接收端逐字条件分支导致 `.text` 膨胀与分支误预测（`P08 +0.20s`、`P21 +0.23s`）**：
   将宽端口按字拆成独立分支使 `P30` 的 `eval.cpp` 从 `841 KB` 膨胀至 `1,789 KB`、`P21` 从 `1,158 KB` 膨胀至 `2,073 KB`，而没有任何 `sched_*.cpp` 改动的 `P08` 单纯因 `eval.cpp` 膨胀（`540 KB -> 856 KB`）回退 `+0.20s`。

在修正臂 `G2` 中，我们果断剥离 `copy_tracked_wide_words_mask_` 与逐字 `wmask` 分支，**仅保留零分支膨胀的两项精确优化**（无位掩码受追踪端口 `if (!external_input_changes) prev_in_ = in;` 死快照剔除 + 多输入种子组的单层端口级 `external_input_changes[slot] != 0` 门控）：
- `P21 / P30 / P08` 的 `eval.cpp` 立即回落至 `1,228 KB / 962 KB / 570 KB`；
- `global_update` 不仅消除回退，反而较 `F12` **净快 `-20ms ~ -22ms`**；
- 冻结切分上 `G2` 相比 `F12` 直接跑出 CoreMark `-214ms`（`8/8`）、MicroBench `-137ms`（`8/8`）、Linux `-107ms`（`7/8`）的显著净提速！

### 2.3 新 P1b + 新 P2a/P2b：发射器算子降级命中统计

在 [grhsim_cpp.cpp](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/wolvrix/lib/emit/grhsim_cpp.cpp) 中，除了实现宽位掩码优先级选路、1-bit/宽 `Mux1H` 表读与字节切片 PLA LUT 外，我们还定位并修复了一个长期隐蔽的覆盖率杀手：原先 `collectPriorityMuxChains` 与 `collectMux1HTableReads` 只要超节点内**任意无关算子**读取了事件信号（如 `clock` 或异步复位 `reset`）或存在互不重叠的槽位复用，就会整超节点放弃优化（`return {};`）。改为按候选根位置精确校验 `canReadValueAt(operand, readPos)` 后，全片命中规模大幅跃升：

| 发射器优化项 | 全片命中规模（`G2`） | Top 命中分区与典型收益 |
|---|---:|---|
| **宽位掩码优先级选路链**（`(A & M) | (B & ~M)` -> 标量分支选字） | **`1,704` 条链**（吸收上万级宽 `and/not/or/replicate` 循环） | `P13(457)`、`P10(153)`、`P07(135)`、`P06(132)`、`P11(131)`、`P01(94)`；单 `P06` 耗时立降 **`-1.03s`**（`-25%`），`P01` 立降 **`-1.58s ~ -1.90s`** |
| **稀疏 `Mux1H` 表读族**（含 `1-bit` `kAnd` 与 `>64-bit` 宽树） | **`2,647` 族** | `P31(253)`、`P26(249)`、`P13(193)`、`P28(168)`、`P30(165)`、`P04(128)`、`P17(63 -> 124)` |
| **128-bit 内容寻址 COMDAT 字节切片 PLA LUT** | **`760` 处定义**（链接期跨 TU 去重） | 精准命中三大译码分区：`P04(215)`、`P17(137)`、`P30(123)`，及 `P03(93)`、`P02(85)`、`P18(51)` |

### 2.4 新 P2c：100% 纯静态单屏障后切微调（`--fused-barrier`）

严格遵循**绝不依赖任何运行实测数据、零魔数、仅基于静态后切模型指标**的原则，我们在 [postcut_refine.cpp](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/tools/grhsim32/postcut_refine.cpp) 中演进了单屏障静态目标：

1. **静态目标与协议结构同构**：
   旧版 `E2f` 面向双屏障协议最小化 `env(load0) + env(load1)`，且在移动接受条件中强制要求 `candPs.load0[dst] < curPs.max0`（`118,290`）并将 `load0` 前 1/8 分区标为热源禁止迁入。这导致许多 `combined = load0 + load1` 仅 `140k~148k` 的清闲分区因 `load0 ≈ 116k~118k` 被人为封死，无法吸收单屏障真正峰值 `P30`（`221k`）与 `P17`（`212k`）的负载。`--fused-barrier` 直接最小化排序后单周期总静态负载 `sortedComb[r] = load0 + load1` 的 Schur 凸包络 `envCombined`。
2. **基于目标函数自身偏导的静态秩加权（`theta^rank(src)`，零新增参数）**：
   对比实验 `G12f`（未按源分区秩加权）与 `G2f`（乘以精确静态边际权重 $\partial\,\text{envCombined}/\partial\,\text{load}_p \propto \theta^{\text{rank}(p)}$，直接复用已有的 $\theta = 0.72$）：
   - 未加权时，排名 `#10~#14` 的次热分区（边际权重 `< 0.04`）凭借局部共享锥抢先填满了冷谷分区的静态 `.text` 容量上限（`initQ3Static`），导致排名 `#3` 的 `P08` 第二颗有状态 DPI 原子无处可迁，`G12f` 在 CoreMark / MicroBench 上出现 `P08` 反超成为新慢核。
   - 引入精确静态秩权重 $\theta^{\text{rank}(p)}$ 后（[postcut_refine.cpp](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/tools/grhsim32/postcut_refine.cpp#L1018-L1098)），`G2f` 在 `22.98s` 纯静态求解中自动将 `P08` 第二颗 DPI 原子分流至 `P16`，完成 **`124` 次重复锥重汇聚消除**（高于 `E2f` 的 `98` 次），实现了五大峰值分区的全面静态削峰：

| 静态指标（源自 `postcut_model_v3.bin`） | `D12`（初始切分） | `E2f`（旧双屏障静态后切） | **`G2f`（纯静态 `--fused-barrier` 后切）** | `G2f` vs `E2f` 静态变化 |
|---|---:|---:|---:|---:|
| 融合包络 `env_combined` | `200,770` | `191,879` | **`187,313`** | **`-4,566`（更平坦）** |
| 最大融合负载 `max_combined` | `221,313` (`P30`) | `218,105` (`P30`) | **`215,342` (`P30`)** | **`-2,763`** |
| **`P17` 静态融合负载 `combined`** | `211,685` | `201,875` | **`192,206`** | **`-9,669`（`hgr_axis0` `-10,996`）** |
| **`P21` 静态融合负载 `combined`** | `202,076` | `197,457` | **`192,636`** | **`-4,821`** |
| **`P04` 静态融合负载 `combined`** | `186,857` | `182,350` | **`173,316`** | **`-9,034`** |
| **`P08` 静态融合负载 `combined`** | `197,685`（`dpic=2`） | `148,822`（`dpic=1`） | **`155,778`（`dpic=1`）** | 保持单 DPI 分流且不超调 |
| 30 普通分区总静态功 `sum_all` | `4,631,568` | `4,613,704` | **`4,607,278`** | **`-6,426`** |
| 跨分区未捆绑总字数 `unbundled_words` | `236,862` | `231,866` | **`229,196`** | **`-2,670`** |

---

## 3. 分阶段拆解与瓶颈迁移实测详情

以下数据来自 [timing-summary-route-g2.json](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/build/route-g-emitter-and-postcut-20261203/timing-summary-route-g2.json)（`node030`，8 组全部 `8/8` 命中 `100%` 2MB THP 代码大页）：

### 3.1 阶段耗时分解（中位数，单位：秒）

| 负载 | 实验臂 | `wall` | `part_eval` | `global_update` | `max_worker_eval` | `barrier_slack` | `part_sum`（32 核和） | `process_cpu_s` | 8 组最慢分区分布 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|
| **CoreMark** | `F12` | `5.790` | `4.987` | `0.535` | `4.023` | `0.967` | `92.06` | `182.8` | `P17 × 8` |
| | `G2` | `5.630` | `4.868` | `0.513` | `3.976` | `0.884` | `84.00` | `177.9` | `P17 × 8` |
| | **`G2f`** | **`5.558`** | **`4.781`** | **`0.516`** | **`3.869`** | **`0.919`** | **`83.70`** | **`175.7`** | `P17 × 8`（与 `P24: 3.776s` 逼近） |
| **MicroBench** | `F12` | `5.400` | `4.687` | `0.477` | `3.658` | `1.031` | `84.28` | `170.5` | `P17 × 7, P19 × 1` |
| | `G2` | `5.275` | `4.577` | `0.458` | `3.588` | `1.002` | `76.05` | `166.3` | `P17 × 8` |
| | **`G2f`** | **`5.247`** | **`4.529`** | **`0.459`** | **`3.531`** | **`0.997`** | **`76.26`** | **`165.0`** | **`P24 × 7, P17 × 1`**（`P17` 已退居 `#2`） |
| **Linux** | `F12` | `6.673` | `5.753` | `0.606` | `4.985` | `0.773` | `111.41` | `211.2` | `P17 × 8` |
| | `G2` | `6.609` | `5.720` | `0.585` | `4.994` | `0.732` | `103.71` | `209.0` | `P17 × 8` |
| | **`G2f`** | **`6.433`** | **`5.540`** | **`0.580`** | **`4.733`** | **`0.792`** | **`102.41`** | **`203.5`** | **`P17: 4.714s` vs `P24: 4.720s` 双核齐平** |

### 3.2 编译与迭代耗时统计（`node029`，`CPU64-319`）

| 阶段 | 旧基线（`E2f` 串行发射） | **本轮 `G2` / `G2f`** | 说明 |
|---|---:|---:|---|
| 纯静态单屏障后切微调（`grhsim32_postcut_refine --fused-barrier`） | `19.2 s` | **`23.0 s`** | 纯静态 `postcut_model_v3.bin` 求解，零运行采样 |
| 32 分区 C++ 代码发射（`grhsim32_replay`） | `409.5 s` | **`85.4 s ~ 86.3 s`** | **`4.79×` 提速**（含 `partitioned.json` 反序列化） |
| 全量 `7,800+` 编译单元冷编译 + 静态库归档 | `79.0 s` | **`74.9 s ~ 75.0 s`** | 增量改发射器（`G12 -> G2`）命中 `7,732/7,800` 缓存仅 `43.4 s` |
| Harness 链接（`emu`） | `4.1 s` | **`4.0 s ~ 4.1 s`** | 保持秒级链接 |

---

## 4. 产物清单与后续演进建议

### 4.1 关键代码与实验产物路径

- **核心实现代码**：
  - 子设计独立克隆：[grh.hpp](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/wolvrix/include/core/grh.hpp)、[grh.cpp](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/wolvrix/lib/core/grh.cpp)
  - 门控时钟零值证明与 32 分区并行发射：[verilator_repcut_package.cpp](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/wolvrix/lib/emit/verilator_repcut_package.cpp)
  - 宽位掩码选路链、1-bit/宽 `Mux1H`、共享字节切片 PLA LUT、提交读激活去重与入口门控：[grhsim_cpp.cpp](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/wolvrix/lib/emit/grhsim_cpp.cpp)
  - 纯静态单屏障后切微调器：[postcut_refine.cpp](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/tools/grhsim32/postcut_refine.cpp)
  - 单测覆盖：[test_emit_grhsim_repcut_package.cpp](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/wolvrix/tests/emit/test_emit_grhsim_repcut_package.cpp)
- **构建与 `node030` 实测证据**：
  - 构建脚本与汇总：[build_route_g.py](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/build/route-g-emitter-and-postcut-20261203/build_route_g.py)、[route-g-build-summary.json](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/build/route-g-emitter-and-postcut-20261203/route-g-build-summary.json)
  - 纯静态后切报告：[G2f/report.json](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/build/route-g-emitter-and-postcut-20261203/refined/G2f/report.json)
  - `node030` 评测脚本与两组完整 96 样本数据：[measure_route_g_node030.py](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/build/route-g-emitter-and-postcut-20261203/measure_route_g_node030.py)、[timing-summary-route-g.json](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/build/route-g-emitter-and-postcut-20261203/timing-summary-route-g.json)（首轮消融 `F12/G0/G12/G12f`）、[timing-summary-route-g2.json](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/build/route-g-emitter-and-postcut-20261203/timing-summary-route-g2.json) & [samples-route-g2.csv](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/build/route-g-emitter-and-postcut-20261203/samples-route-g2.csv)（终版 `F12/G0/G2/G2f`）

### 4.2 当前瓶颈画像与下一步建议

在 `G2f` 上，32 分区的顶层负载已非常均衡（以 Linux 为例，前六慢分区为 `P24: 4.72s`、`P17: 4.71s`、`P20: 4.37s`、`P30: 4.25s`、`P21: 4.17s`、`P19: 4.14s`，`P17` 与 `P24` 几乎完全齐平），下一阶段最具潜力的两个方向为：
1. **压降单屏障逐拍抖动（`barrier_slack ≈ 0.79s ~ 1.00s`）与 `global_update`（`0.46s ~ 0.58s`）**：目前 `part_eval - max_worker_eval`（不同拍由不同分区偶发冲高引起的逐拍包络差）占整机 `12%~18%`，且 `global_update` 仍需一次独立屏障；探索将无反向读冲突的 `u2u` 推送并入生产者 worker 尾部（消除每拍第二次轻量屏障或串行尾部）有望直接削减 `global_update` 与屏障同步开销。
2. **初切阶段（M1 多随机种子选择）接入单屏障融合目标 `--fused-barrier`**：本轮 `G2f` 仅在冻结 `D12` 初切上做局部微调即取得显著收益；若在 8 种子 Mt-KaHyPar 初切优选阶段同步采用 `--fused-barrier` 目标，可在全局拓扑层面进一步均衡 `P24 / P17 / P30` 的重组合锥分布。
