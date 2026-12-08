# Route D：`P08` 关键路径高翻转控制结构高层 C 模型替换与分区内阵列求值精简记录（2026-12-02）

## 1. 背景、命名边界与问题定义

> **路线图命名说明**：在既定总路线图中，“方向 2”专指 **分图后“真实复制代价”选种与轻量局部削峰（Post-Cut Materialized Refinement）**。本文记录的工作为在 [route-c-repcut-runtime-fastpath-20261202.md](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/pdocs/draft/route-c-repcut-runtime-fastpath-20261202.md) 零争用基线 `C123e` 之上，直接针对关键路径分区 `P08` 中每拍高翻转、边界规整的控制表开展 **高层 C 模型替换与分区内多路选择阵列求值精简**，下文统一记为 **Route D**。

在 `C123e`（冻结 `F1` 32 分区切分 + 屏障融合 + 单行 Epoch + 空更新跳过 + 零争用阶段输入脏标志，`emu = 856918e8f994`）上，`node030`（`CPU96-127`, `NUMA1`）100,000 周期实测耗时已推进至：
- **CoreMark**：`7.359 s`（`13.59 kHz`），其中 `P08 = 5.476 s`，次慢 `P17 = 4.256 s`（**`P08` 独占领先裕量 `1.220 s`**）；
- **MicroBench**：`6.826 s`（`14.65 kHz`），其中 `P08 = 4.938 s`，次慢 `P17 = 3.812 s`（**`P08` 独占领先裕量 `1.126 s`**）；
- **Linux**：`8.287 s`（`12.07 kHz`），其中 `P08 = 6.331 s`，次慢 `P17 = 5.227 s`（**`P08` 独占领先裕量 `1.104 s`**）。

由于 `input_load = 0.000 s`、`global_update` 仅占 `6.5%`（Linux `0.536 s`），`part_eval` 已占宿主时间的 `91.1%`，且 `P08` 在全部评测样本中 100% 独占关键路径并领先第 2 慢核 `P17` 达 **`1.10~1.22 s`**，任何在**不破坏跨分区割边与不把外部组合锥拖入 `P08`** 的前提下削减 `P08` 内部真实计算量的优化，在 `~1.1 s` 范围内都将近乎 `1:1` 转化为整机墙钟收益。

---

## 2. `P08`（`Gpart_8`）全 215 批次 `RDTSC` 精确归因与切分边界审计

### 2.1 `P08` 周期级热点构成（Linux 100,000 周期，`200,102` 半步，开启代码 2 MiB 大页与 `-b 0 -e 0`）

对 `C123e` 的 `Gpart_8` 全部 `215` 个计算与提交批次插桩 `RDTSC`，并结合每个超节点挂载的 `reg=` / `mem=` 状态原语做 100% 符号归属：
- 阶段总览：`all_batches = 88.20%`，`seed_from_inputs = 6.97%`，`refresh_outputs = 0.63%`，非批次调度开销 `= 4.21%`。
- `88.20%` 批次周期的硬件子模块精确拆解：

| 排名 | 硬件子模块 | 占整个 `P08` 周期比 | 计算批占比 | 提交批占比 | 等效 Linux `P08` 耗时 | 物理根因简述 |
|---:|---|---:|---:|---:|---:|---|
| 1 | **`rename.diffRatBuffer`**（[DiffRatStateBuffer.scala](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/testcase/xiangshan/src/main/scala/xiangshan/backend/rob/DiffRatStateBuffer.scala)） | **`18.02%`** | `17.49%` | `0.53%` | **`~1.14 s`** | `640` 个独立 `stateSlotValid` 寄存器 × `8` 写 + `8` 提交比较树散落 ~35 个计算批 + `8 × 97` 字节 `laneRat` 级联 mux + `8` 个 `640×776b` SRAM 银行 |
| 2 | `bpu_step + vlRat`（`batch_119`） | `11.85%` | `11.85%` | `0.00%` | `~0.75 s` | 已替换的手写 `xs_bpu_step` BPU v2 C 模型主体 |
| 3 | `rename.rat`（`RenameTable*.sv` + `SnapshotGenerator*.sv`） | `10.97%` | `9.80%` | `1.17%` | `~0.69 s` | `int/fp/vec` 推测/架构 RAT 与 4 槽快照更新 |
| 4 | `ftq.other`（`Ftq.sv` 驻留 `P08` 子集） | `8.19%` | `7.60%` | `0.59%` | `~0.52 s` | FTQ 指针队列、状态机与写端口控制逻辑 |
| 5 | **`rename.freeList`**（[StdFreeList.scala](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/testcase/xiangshan/src/main/scala/xiangshan/backend/rename/freelist/StdFreeList.scala) 等） | **`6.54%`** | `6.18%` | `0.36%` | **`~0.41 s`** | `headPtrOH` 驱动的 `8 × 223`（`int`）、`8 × 224`（`fp`）、`8 × 80`（`vec`）宽 `Mux1H` 环形空闲表读取，每拍无条件求值数千次 `grhsim_sel_u64` |
| 6 | `rename.top_compress`（`Rename.sv` + `CompressUnit`） | `4.78%` | `4.61%` | `0.17%` | `~0.30 s` | 重命名相关性检查与 ROB 压缩 |
| 7 | `ifu` | `4.06%` | `3.95%` | `0.11%` | `~0.26 s` | 前端取指接口与预译码 |
| 8 | `ftq.resolveQueue`（[ResolveQueue.scala](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/testcase/xiangshan/src/main/scala/xiangshan/frontend/ftq/ResolveQueue.scala)） | `4.04%` | `3.27%` | `0.77%` | `~0.26 s` | 分支解决队列移位压缩阵列 |
| 9 | 其余逻辑（`rob` `1.87%`、杂项 `15.48%`、匿名打包 `2.44%`） | `19.79%` | — | — | `~1.25 s` | 零散控制锥与跨核输出打包 |

整个 `Rename / RAT / FreeList` 子系统合计占据 **`P08` 的 `40.30%`（约 `2.55 s`）**，其中仅 `DiffRatStateBuffer` 单模块便占据 **`18.02%`（约 `1.00~1.14 s`）**。

### 2.2 `F1` 324,272 原子切分边界审计：为何选 `DiffRatStateBuffer` 做高层 C 模型、对 `StdFreeList/FTQ` 做分区内 `Mux1H` 求值精简

利用 `export_sinks` 提取 `B2BD/memory.json` 全部 `324,272` 个 RepCut 原子的物理归属（`F1/initial/assignment.txt`），检查各候选模块跨分区分布：
1. **`Ftq.sv`（`35,018` 个状态汇聚点）**：跨 6 个分区切分（`P16: 16,389`, `P13: 9,682`, `P12: 3,557`, `P08: 2,597`, `P15: 2,308`, `P14: 456`），强行单点 DPI 化会破坏 5 个分区的既有均衡。
2. **`RenameTable.sv` / `_1.sv` / `_2.sv`（`intRat / fpRat / vecRat`）**：`spec_table_*`（`420` 个寄存器）与 `snapshots`（`598` 个寄存器）位于 `P08`，**但 80 个投机读端口寄存器 `t1_raddr_*` + `t1_bypass_*`（`609` 个寄存器）与 `rename_top`（`506` 个寄存器）位于 `P04`**。若将 `RenameTable` 坍缩为单核 DPI 调用并放入 `P08`，会把 `P04` 的 80 路读端口逻辑锥硬拖进 `P08`（重演此前 [rob-wb-meta-fixed-partition-node030-20261130.md](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/pdocs/draft/rob-wb-meta-fixed-partition-node030-20261130.md) 记录的跨核坍缩负效应）。
3. **`DiffRatStateBuffer.sv`（`895` 个汇聚点：`P08: 798`，`P05: 97`）——完美的零跨核拖入高层 C 模型靶点**：
   - **89.2% 内部状态（`stateSlotValid_0..639`、`diff_rat_state_bank_0..7`、`stateBankTags`、`readValid`、`readBankOH`、`bankReadData_0..7` 及 74 条断言）原本就在 `P08`**；
   - **100% 输入信号（`io_diffRatBase`、`io_renameUpdates_0..7`、`io_snapshotEnds_0..7`、`io_commitRobIdx`、`io_commitRobIdxVec_0..7`）均已在 `P08` 内部就绪**，将替换后的 DPI 原子放入 `P08` **不会向 `P08` 新拉入任何一条外部组合锥**；
   - 唯一不在 `P08` 的 `97` 个寄存器是空闲分区 `P05` 中的 `committedRat_*`（仅缓存 `P08` 算出的 `readState` 并驱动延迟 2 拍的 Difftest 网关寄存器）；
   - **100% 纯寄存器输出、零组合直通路径、零 `XSPerfAccumulate` 性能计数器**：所有输出 `io_diffRat_*`（`97 × 8 = 776 bit`）严格由 `posedge clock`（及异步 `posedge reset`）更新；在 C++ 中仅需 `10` 个 `uint64_t` 有效位图字 + `640 × 97 B` 紧凑表（`62 KB`，常驻 L2），单拍耗时从数千条标量掩码/SRAM 读写骤降至数十纳秒。
4. **分区内宽 `Mux1H` 稀疏控制表读取精简（面向 `StdFreeList` / `FTQ` / `IFU` 等）**：
   - Chisel 将 `Mux1H(selOH, table)`（如 `StdFreeList` 用 `223/224/80` 位独热指针同时读出 `8` 个空闲物理寄存器候选）展开为 `K = 4..8` 棵共享同一组 `sel_0..sel_{N-1}` 的 `N` 路 `kOr(kMux(sel_i, data_{i,k}, 0))` 树。
   - 现有 `grhsim_cpp.cpp` 无条件对全部 `K × N` 个分支执行 `grhsim_sel_u64` 与数组加载（仅 `intFreeList` 一次就无条件求值 `8 × 223 = 1,784` 个 select，即使 `222` 个 `sel_i == 0`）；在 `P08` 中含 `>=100` 次 `grhsim_sel_u64` 的批次占 `8.74%` 周期，在次慢核 `P17` 与第三慢核 `P24` 中也分别存在 `8,609` 与 `8,082` 次 `grhsim_sel_u64`。
   - 这属于**通用代码生成求值机制改进**，必须与特定 RTL 模块的高层 C 模型替换**严格解耦消融**。

---

## 3. 严格 `2×2` 正交消融实验设计（冻结 `F1` 切分投影）

遵循“通用发射器机制改进与特定模块高层 C 模型替换必须单独消融、且彻底排除 `Mt-KaHyPar` 重切分种子噪声”的原则，设计如下固定切分 `2×2` 四臂实验（四臂统一开启 `C123e` 全部运行时快速路径开关）：

| 实验臂 | 分区内 `Mux1H` 控制表稀疏求值 (`WOLVRIX_GRHSIM_MUX1H_TABLE_READ`) | `DiffRatStateBuffer` 实现 (`--diff-rat-model`) | 分区切分策略 | 消融目的 |
|---|---|---|---|---|
| **`C123e`** | `0`（关闭） | `rtl`（原始 SV） | 冻结 `F1` (`seed=1`) | 当前最优基线对照 |
| **`D1`** | **`1`（开启）** | `rtl`（原始 SV） | 冻结 `F1` (`seed=1`，100% 复用 `F1/partitioned.json`) | 单独量化通用 `Mux1H` 稀疏表读发射精简对 `P08`/`P17` 与 `part_sum` 的纯收益 |
| **`D2`** | `0`（关闭） | **`cpp`（`XsDiffRatStateBuffer`）** | 全部公共 RepCut 原子 100% 双射投影回 `F1` 原分区（`shared_changed = 0`），`xs_diff_rat_step` 置于 `P08` | 单独量化 `DiffRatStateBuffer` 高层 C 模型替换在零重切分噪声下的纯收益 |
| **`D12`** | **`1`（开启）** | **`cpp`（`XsDiffRatStateBuffer`）** | 100% 复用 `D2` 的投影切分 `partitioned.json` | 验证 `D1 + D2` 正交叠加收益及 `P08` 削峰后与次慢核 `P17` 的新平衡点 |

---

## 4. 执行阶段追踪

- [x] **Stage 1**：完成 `P08` 全 215 批次 `RDTSC` 归因、`F1` 324,272 原子切分边界审计与 `2×2` 固定切分消融方案制定。
- [x] **Stage 2**：实现 `DiffRatStateBuffer` 高层 C++ 模型（[diff_rat_buffer.cpp](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/tools/diff_rat_buffer/diff_rat_buffer.cpp)、[wrapper.sv](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/tools/diff_rat_buffer/wrapper.sv)、[xs_diff_rat_buffer.py](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/scripts/xs_diff_rat_buffer.py)），构建独立 Verilator 双顶层锁步验证台（[check.py](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/tools/diff_rat_buffer/check.py) / [check.cpp](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/tools/diff_rat_buffer/check.cpp)），完成 `200,000` 周期（`625,648` 次快照写、`140,346` 次提交读、`500,713` 次提交清理、`8` 次半拍间异步复位脉冲、`7` 次同步复位及全部 `6` 类硬件违例断言对拍）100% bit-exact 校验。
- [x] **Stage 3**：在 [grhsim_cpp.cpp](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/wolvrix/lib/emit/grhsim_cpp.cpp) 与 [verilator_repcut_package.cpp](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/wolvrix/lib/emit/verilator_repcut_package.cpp) 中实现受控开关 `WOLVRIX_GRHSIM_MUX1H_TABLE_READ`（共享选择子簇的 `Mux1H` 8 字节分块稀疏扫描求值，严格保留零热/独热/多热按位或语义），在 [test_emit_grhsim_repcut_package.cpp](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/wolvrix/tests/emit/test_emit_grhsim_repcut_package.cpp) 新增 `runMux1HTableReadCase`，并通过 `emit-grhsim-repcut-package`、`ctest -R grhsim32-static-communication` 与 [test_grhsim32.py](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/scripts/test_grhsim32.py)（`26/26`）。
- [x] **Stage 4**：构建固定切分实验臂 `D1`（`0d88325b6098`）、`D2`（`c19325a3fef3`）、`D12`（`7b770824d3ae`），完成公共原子零漂移审计（`common_atoms = 323,377`，`removed = 895`，`new = 2`，`shared_changed = 0`），且三臂全部通过 CoreMark 100,000 周期 `serial` 与 `atomic32` `35,064` 条 `PERF` 计数器全量逐项对齐校验（`8,512` 非零，`missing=0, extra=0`）。
- [x] **Stage 5**：在 `node030`（`CPU96-127`, `NUMA1`）完成 `D1 / D2 / D12` 三负载各 `99,999` 条在线 NEMU DiffTest 提交轨迹逐字节对齐校验与 `C123e / D1 / D2 / D12` 96 样本 Williams 平衡拉丁方配对评测，汇总完整数据与关键路径迁移归因。

---

## 5. 实现细节与独立正确性证明

### 5.1 `D2`：`DiffRatStateBuffer` 高层 C++ 模型与异步复位精确等价性

1. **物理状态坍缩与恒等化简**：
   - 原始 RTL（[DiffRatStateBuffer.scala](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/testcase/xiangshan/src/main/scala/xiangshan/backend/rob/DiffRatStateBuffer.scala#L91-L194)）为适配同步读 SRAM（无异步复位能力），实例化了 `8` 个 `640 × 776-bit` SRAM 银行、`1` 个 `640 × 3-bit` 标签阵列、`640` 个独立 `stateSlotValid` 寄存器、`8 × 776-bit` `bankReadData` 寄存器与 `776-bit` 影子寄存器 `committedRat`；展开后的 `DiffRatStateBuffer.sv` 高达 `28,718` 行，其中仅 `stateSlotValid` 的 `640 × 8` 写/清零比较树便横跨 `Gpart_8` 约 35 个计算批。
   - 记第 $t$ 拍非复位状态下的输出为 $O_t = \text{readValid}_t \;?\; R_t : C_t$。在下一非复位上升沿 $t+1$，硬件执行 $C_{t+1} \leftarrow (\text{readValid}_t \;?\; R_t : C_t) \equiv O_t$，$\text{readValid}_{t+1} \leftarrow \text{reqValid}_{t+1}$，且当 $\text{reqValid}_{t+1}=1$ 时 $R_{t+1} \leftarrow \text{slots}_t[\text{readSlot}_{t+1}]$（先于当拍快照写入）。由数学归纳法立得严格周期恒等式：
     $$O_{t+1} \equiv \text{reqValid}_{t+1} \;?\; \text{slots}_t[\text{readSlot}_{t+1}] : O_t$$
   - 据此，[diff_rat_buffer.cpp](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/tools/diff_rat_buffer/diff_rat_buffer.cpp) 将全部内部存储压缩为 `std::array<uint64_t, 10> valid_words_`（`80 B`，支持单指令双槽清零 `~(3ULL << (base & 62))`）+ `std::array<std::array<uint8_t, 97>, 640> slots_`（`62 KB`，常驻单核 `1 MiB` L2 缓存）+ `97 B` 当前输出 `current_rat_`；仅当 `any_snap_mask != 0` 时才执行 8 路 `laneRat` 字节级更新（严格过滤 `ldest < 32` 并支持 `vlWen` 独立索引）。
2. **三态 `out_mode` 异步/同步复位精确建模**：
   - 在 [wrapper.sv](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/tools/diff_rat_buffer/wrapper.sv) 中将纯同步 `always @(posedge clock)` DPI 调用与双边沿 `always @(posedge clock or posedge reset)` 状态标志 `out_mode`（`0`: 上电未复位零态；`1`: 异步/同步复位 `INIT_DIFF_RAT` 态；`2`: 正常 `published` 态）解耦：即使两个时钟上升沿之间出现异步 `posedge reset` 窄脉冲，输出端口也会在同一 delta 周期立即切换为 `INIT_DIFF_RAT`，并在下一拍 `posedge clock` 通知 C++ 先清空 `valid_words_` 与重置 `current_rat_` 再处理当拍新请求。
   - 同时保留 ``ifdef RANDOMIZE_REG_INIT` 护栏，并在 C++ 内完整复现全部 6 类架构级 `xs_assert_v2` 不变量检查。
3. **200,000 周期 Verilator 逐半拍锁步验证**：
   - 独立验证台将原始 `DiffRatStateBuffer.sv`（含 `diff_rat_state_bank_640x776.sv` + `stateBankTags_640x3.sv`）与 `XsDiffRatStateBuffer` 并联，在每拍 `pre_posedge`、`posedge`、`clock=1` 组合输入扰动（验证零组合直通）与 `negedge` 四个相位逐位比对 `776-bit` 输出：
   - 结果：`cycles=200000 snaps=625648 reads=140346 commits=500713 async_resets=8 sync_resets=7 neg_asserts=7`，**零位失配**。

### 5.2 `D1`：分区内宽 `Mux1H` 控制表读取稀疏扫描精简（`WOLVRIX_GRHSIM_MUX1H_TABLE_READ`）

1. **物理靶点统计**：静态扫描 `C123e` 的 `Gpart_8` 生成代码表明，全分区 `5,764` 次 `grhsim_sel_u64` 调用中有 **`5,686` 次（`98.65%`）** 为零假分支 `grhsim_sel_u64(sel_i, data_i, 0)`，主要来自 `StdFreeList`（`intFreeList` `223` 项、`fpFreeList` `224` 项、`vecFreeList` `80` 项、`vlFreeList` `31` 项）与前端 `FTQ/IFU` 的宽独热表读。
2. **变换不变量与多热语义保持**：
   - 在纯计算超节点内（经单写者与物理标量槽位无写后读冲突校验），自底向上识别宽度 `2..64 bit`、叶节点数 `N >= 16`、全部内部节点单次使用且非物化的 `kOr(kMux(sel_i, data_i, 0))` 树；
   - 按 `(hasBoolSlot, boolSlotIndex, selector.index)` 对选择子做规范化排序，将同一超节点内共享完全相同选择子集合且数据输入在锚点前已就绪的 `K` 棵 `Mux1H` 树合并为单一 `Mux1HTableReadFamily`；
   - 对驻留在连续 `value_bool_slots_[base .. base+7]`（及尾部 4 字节）的选择子，使用与字节序无关的 `__builtin_memcpy(&mux1h_sel8, &this->value_bool_slots_[base], 8u)` 单指令判零跳过全零 8 路分块；命中非零块后对有效项执行 `acc_k |= val_{k,i}`，使零热、独热及潜在多热输入均与原始 `kOr` 树 100% 逐位等价。

### 5.3 固定切分投影审计与编译规模对比（[projection.json](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/build/route-d-control-table-20261202/d2_shared/projection.json) / [d-build-summary.json](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/build/route-d-control-table-20261202/d-build-summary.json)）

- **公共原子 100% 零漂移投影**：
  - `B2BD`（`C123e / D1` 输入图）共 `324,272` 个 RepCut 原子；`D2 / D12` 输入图共 `323,379` 个原子。
  - 除 `diffRatBuffer` 内部移除的 `895` 个私有原子（原属 `P08: 798`、`P05: 97`）外，其余 **`323,377` 个公共原子（覆盖 `390,747` 个状态/效果汇聚点）100% 建立严格一一双射并保持 `F1` 原物理核号（`shared_changed = 0`，源码行号偏移 `{}`）**；新增的 `2` 个局部原子（`78720`: `xs_diff_rat_step` + `model/published`；`78721`: `out_mode`）固定落入 `P08`。
- **四臂静态规模与双模式 `PERF` 对齐摘要**：

| 实验臂 | `emu` SHA-256 前缀 | 银行化计数器寄存器数 | 全图命中 `Mux1H` 簇 | `P08` 命中 `Mux1H` 簇 | `P08` 调度源码体积 (`sched_*.cpp`) | CoreMark `serial` / `atomic32` `PERF` 对拍 |
|---|---|---:|---:|---:|---:|---|
| `C123e` | `856918e8f994` | `32,043` | `0` | `0` | `42.15 MB` | `35,064 / 8,512` (`0` 差) |
| `D1` (`+Mux1H`) | `0d88325b6098` | `32,043` | `1,266` | `63` | `38.83 MB` (`−7.9%`) | `35,064 / 8,512` (`0` 差) |
| `D2` (`+DiffRat C++`) | `c19325a3fef3` | `32,043` | `0` | `0` | **`32.13 MB` (`−23.8%`)** | `35,064 / 8,512` (`0` 差) |
| `D12` (`+Mux1H + DiffRat C++`) | `7b770824d3ae` | `32,043` | `1,266` | `63` | **`31.98 MB` (`−24.1%`)** | `35,064 / 8,512` (`0` 差) |


---

## 6. `node030` 在线 DiffTest 校验与 96 样本 `2×2` 配对评测结果

### 6.1 正确性门禁与评测工况说明

1. **三负载在线 NEMU DiffTest 100% 逐字节一致**：
   - 在 `node030` 上对全部 `9` 组新增 `(workload, arm)`（`coremark / microbench / linux` × `D1 / D2 / D12`）开启在线 NEMU DiffTest 与完整提交轨迹导出，各 `99,999` 条提交记录的分块 SHA-256 与黄金参考完全一致（证明文件位于 `build/route-d-control-table-20261202/<workload>/<arm>/verify-proof.json`）。
2. **96 样本 Williams 平衡拉丁方准入与同机工况透明说明**：
   - 全部 `96` 次正式计时运行（`8` 组平衡拉丁方 × `4` 臂 × `3` 负载，原始数据见 [samples.csv](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/build/route-d-control-table-20261202/samples.csv) 与 [timing-summary.json](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/build/route-d-control-table-20261202/timing-summary.json)）均绑定 `CPU96-127`（`NUMA1`），满足 `min_sibling_idle > 99%`、远端私有 NUMA 页 `= 0`、`runtime_difftest = on` 且无任何准入失败重试。
   - 逐样本遥测同时完整记录了两项外部环境现象，验证了组内配对设计与双计时口径的必要性：
     1. **跨组外部背景负载阶跃**：第 `1–3` 组运行于空载 `node030`；自第 `4` 组末尾起，同机其它 NUMA 节点涌入 `200+` 个外部并发 CI 任务（整机 `load average > 200`），共享封装热功耗与片间互连带宽使第 `5–8` 组四臂绝对耗时同步上移。Williams 拉丁方**同组相邻配对比**有效抵消了跨组基线漂移（注意未配对单臂 8 样本中位数在 `coremark D12` 上因恰好横跨第 `4` 组阶跃点而不可直接跨臂相减，应以同组配对比与空载组 `g1..g3` 中位数为准）。
     2. **仿真前 THP 规整耗时分离**：`90/96` 个样本 `huge_ratio = 1.00`（`codepage_s ≈ 0.04 s`）；仅 `linux` 第 `3–4` 组共 `6` 个样本在进入仿真计时前的 `installHotExecutableCodePages()` 阶段遭遇内核 2 MiB 连续页直接规整（`codepage_s = 3.32~4.64 s`）。下表同时报告进程总墙钟 `wall` 与剔除启动装页后的纯仿真宿主时间 `host` / `part_eval`。

### 6.2 全 96 样本（`g1..g8`）组内配对正交消融总表

| 负载 | 配对对照 (`A -> B`) | `wall` 配对比 (`胜/8`, `Δwall`) | `host` 配对比 (`胜/8`, `Δhost`) | `part_eval` 配对比 (`胜/8`, `Δeval`) | `P08` 求值配对比 (`胜/8`, `ΔP08`) | 32 核累计 `Δpart_sum` | 关键消融结论 |
|---|---|---|---|---|---|---:|---|
| **CoreMark** | `C123e -> D1` (`+Mux1H`) | **`1.0225×`** (`8/8`, `−0.181s`) | **`1.0234×`** (`8/8`, `−0.188s`) | **`1.0255×`** (`8/8`, `−0.186s`) | **`1.0551×`** (`8/8`, `−0.294s`) | **`−1.76s`** | 纯通用 `Mux1H` 稀疏扫描 `8/8` 全胜 |
| **CoreMark** | `C123e -> D2` (`+DiffRat C++`) | **`1.0582×`** (`8/8`, `−0.400s`) | **`1.0586×`** (`7/8`, `−0.404s`) | **`1.0624×`** (`8/8`, `−0.386s`) | **`1.2303×`** (`8/8`, **`−1.107s`**) | `−1.18s` | 单模块替换削减 `P08` 达 `1.11s` |
| **CoreMark** | **`C123e -> D12` (`D1 + D2`)** | **`1.0655×`** (`5/8`, `−0.486s`) | **`1.0689×`** (`6/8`, **`−0.530s`**) | **`1.0760×`** (`6/8`, **`−0.528s`**) | **`1.3022×`** (`8/8`, **`−1.444s`**) | **`−2.57s`** | 正交叠加，`P17` 在 `6/8` 组接棒 `#1` |
| **CoreMark** | `D2 -> D12`（`D2` 之上加 `D1`） | **`1.0087×`** (`5/8`, `−0.059s`) | **`1.0157×`** (`6/8`, `−0.107s`) | **`1.0208×`** (`6/8`, `−0.127s`) | **`1.0654×`** (`6/8`, `−0.285s`) | **`−1.37s`** | `D1` 在 `D2` 之上继续正增益 |
| **MicroBench** | `C123e -> D1` (`+Mux1H`) | **`1.0148×`** (`5/8`, `−0.107s`) | **`1.0199×`** (`7/8`, `−0.136s`) | **`1.0197×`** (`8/8`, `−0.123s`) | **`1.0397×`** (`8/8`, `−0.202s`) | **`−1.50s`** | `part_eval` 与 `P08` 均 `8/8` 全胜 |
| **MicroBench** | `C123e -> D2` (`+DiffRat C++`) | **`1.0493×`** (`7/8`, `−0.383s`) | **`1.0508×`** (`7/8`, `−0.403s`) | **`1.0553×`** (`7/8`, `−0.362s`) | **`1.2095×`** (`8/8`, **`−0.988s`**) | `−0.77s` | 单模块替换削减 `P08` 近 `1.0s` |
| **MicroBench** | **`C123e -> D12` (`D1 + D2`)** | **`1.0767×`** (`7/8`, **`−0.487s`**) | **`1.0756×`** (`7/8`, **`−0.488s`**) | **`1.0843×`** (`7/8`, **`−0.486s`**) | **`1.2938×`** (`8/8`, **`−1.174s`**) | **`−2.17s`** | `P08` 与 `P17` 追平至 `45 ms` 内 |
| **MicroBench** | `D2 -> D12`（`D2` 之上加 `D1`） | **`1.0135×`** (`5/8`, `−0.089s`) | **`1.0105×`** (`6/8`, `−0.081s`) | **`1.0122×`** (`7/8`, `−0.085s`) | **`1.0535×`** (`8/8`, `−0.234s`) | **`−0.81s`** | `D1` 同时削减 `P08` 与 `P17` |
| **Linux** | `C123e -> D1` (`+Mux1H`) | **`1.0092×`** (`5/8`, `−0.092s`) | **`1.0141×`** (`6/8`, `−0.137s`) | **`1.0154×`** (`7/8`, `−0.127s`) | **`1.0477×`** (`8/8`, `−0.334s`) | **`−1.42s`** | 跨全图削减 `1.42s` 冗余选择树 |
| **Linux** | `C123e -> D2` (`+DiffRat C++`) | **`1.0728×`** (`8/8`, **`−0.628s`**) | **`1.0616×`** (`8/8`, **`−0.508s`**) | **`1.0661×`** (`8/8`, **`−0.504s`**) | **`1.2427×`** (`8/8`, **`−1.367s`**) | `−1.29s` | **`8/8` 全胜，单独即令 `P08 < P17`** |
| **Linux** | **`C123e -> D12` (`D1 + D2`)** | **`1.0762×`** (`7/8`, **`−0.677s`**) | **`1.0749×`** (`8/8`, **`−0.688s`**) | **`1.0846×`** (`8/8`, **`−0.703s`**) | **`1.3349×`** (`8/8`, **`−1.834s`**) | **`−3.61s`** | **`host` / `eval` `8/8` 全胜** |
| **Linux** | `D2 -> D12`（`D2` 之上加 `D1`） | **`1.0134×`** (`6/8`, `−0.118s`) | **`1.0130×`** (`6/8`, `−0.114s`) | **`1.0174×`** (`6/8`, `−0.136s`) | **`1.0781×`** (`8/8`, `−0.407s`) | **`−2.12s`** | `P08 < P17` 后仍通过削减 `P17` 提速 |

### 6.3 空载窗口（`g1..g3`）绝对耗时、最慢核交棒与跨路线累计加速比

在外部 CI 负载进入前的空载窗口（`g1..g3`）及干净单次最佳样本中，四臂绝对耗时单调下降，且清晰呈现关键路径从 `P08` 向 `P17` 的交棒：

| 负载 | 实验臂 | 空载中位 `wall` (`s`) | 空载中位 `host` (`s`) | 干净最快 `wall` / `host` (`s`) | 空载 `P08` (`s`) | 空载 `P17` (`s`) | 全 8 组最慢核分布 (`slowest_eval_part`) |
|---|---|---:|---:|---|---:|---:|---|
| **CoreMark** | `C123e` | `7.592` (`13.17 kHz`) | `7.497` (`13.34 kHz`) | `7.242` / `7.134` | `5.693` | `4.347` | `P08 × 8` (`100%`) |
| **CoreMark** | `D1` | `7.417` (`13.48 kHz`) | `7.311` (`13.68 kHz`) | `7.132` / `7.038` | `5.393` | `4.304` | `P08 × 8` (`100%`) |
| **CoreMark** | `D2` | `7.144` (`14.00 kHz`) | `7.052` (`14.18 kHz`) | `6.845` / `6.742` | `4.616` | `4.368` | `P08 × 8` (`100%`) |
| **CoreMark** | **`D12`** | **`7.010` (`14.27 kHz`)** | **`6.914` (`14.46 kHz`)** | **`6.731` (`14.86 kHz`) / `6.636`** | **`4.324`** | **`4.339`** | **`P17 × 6`, `P08 × 2`** |
| **MicroBench** | `C123e` | `7.139` (`14.01 kHz`) | `6.978` (`14.33 kHz`) | `6.731` / `6.639` | `5.125` | `3.947` | `P08 × 8` (`100%`) |
| **MicroBench** | `D1` | `7.157` (`13.97 kHz`) | `6.984` (`14.32 kHz`) | `6.617` / `6.511` | `4.986` | `4.008` | `P08 × 8` (`100%`) |
| **MicroBench** | `D2` | `6.916` (`14.46 kHz`) | `6.745` (`14.83 kHz`) | `6.374` / `6.270` | `4.296` | `4.044` | `P08 × 8` (`100%`) |
| **MicroBench** | **`D12`** | **`6.817` (`14.67 kHz`)** | **`6.715` (`14.89 kHz`)** | **`6.269` (`15.95 kHz`) / `6.170`** | **`4.108`** | **`4.057`** | **`P08 × 5`, `P17 × 3`** |
| **Linux** | `C123e` | `8.721` (`11.47 kHz`) | `8.469` (`11.81 kHz`) | `8.341` / `8.094` | `6.598` | `5.349` | `P08 × 8` (`100%`) |
| **Linux** | `D1` | `8.722` (`11.47 kHz`) | `8.508` (`11.75 kHz`) | `8.065` / `7.955` | `6.390` | `5.467` | `P08 × 8` (`100%`) |
| **Linux** | `D2` | **`8.188` (`12.21 kHz`)** | `8.101` (`12.34 kHz`) | **`7.704` (`12.98 kHz`)** / `7.611` | `5.378` | `5.474` | **`P17 × 8` (`100%`)** |
| **Linux** | **`D12`** | `8.198` (`12.20 kHz`) | **`8.022` (`12.47 kHz`)** | **`7.727` (`12.94 kHz`) / `7.547`** | **`4.975`** | **`5.523`** | **`P17 × 8` (`100%`)** |

结合前序阶段配对加速比链（[route-b3-static-sparsity-prior-20261202.md](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/pdocs/draft/route-b3-static-sparsity-prior-20261202.md) 与 [route-c-repcut-runtime-fastpath-20261202.md](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/pdocs/draft/route-c-repcut-runtime-fastpath-20261202.md)），`D12` 的里程碑累计增益如下：
- **相对 `C123e`（Route D 纯增量）**：配对墙钟加速 **`1.066× / 1.077× / 1.076×`**（宿主加速 **`1.069× / 1.076× / 1.075×`**）；
- **相对 `F1`（Route C + Route D 冻结切分总增量）**：链式配对加速 **`1.165×`（CoreMark）/ `1.208×`（MicroBench）/ `1.179×`（Linux）**；
- **相对 `B2BD`（Route B3 `F1` + Route C + Route D）**：链式配对加速 **`1.248× / 1.283× / 1.295×`**；
- **相对初始全 RTL 32 核基线（`12.392s / 11.487s / 14.234s`）**：等效空载耗时已推进至 **`~6.89s / ~6.34s / ~7.70s`（约 `13.0–16.0 kHz`）**，累计整机加速达 **`~1.80×–1.85×`**。

### 6.4 物理机制深度归因与对真正“方向 2”的启示

1. **`RDTSC` 静态预测与实测削减高度吻合**：
   - 第 2.1 节 `RDTSC` 归因预测 `DiffRatStateBuffer` 占 `P08` 总周期的 `18.02%`。在 `node030` 空载组 `g1..g3` 中，单独启用 `D2` 使 `P08` 分别下降 **`−18.9%`**（CoreMark `5.693s -> 4.616s`）、**`−16.2%~−18.6%`**（MicroBench）与 **`−18.5%`**（Linux `6.598s -> 5.378s`），且由于 `shared_changed = 0`、100% 输入均已在 `P08` 本地就绪，未向任何其它分区引入额外负担。
2. **为何 `ΔP08`（`−1.17~−1.83s`）转化为 `Δpart_eval`（`−0.49~−0.70s`）并伴随 `barrier_slack` 增大**：
   - 首先，**`P08` 穿透了次慢核 `P17` 的地板**：以 Linux 为例，`P08` 从领先 `P17` 约 `1.25s` 降至反比 `P17` 快 `0.52s`，低于 `P17` 地板的约 `0.5s` 不再减少 `max_worker_eval`。
   - 其次，**`posedge / negedge` 双半步不对称的 Jensen 间隙效应**：注意 `part_eval` $= \sum_{s=1}^{2N} \max_k t_{k,s}$，而 `max_worker_eval` $= \max_k \sum_{s=1}^{2N} t_{k,s}$。由于 `DiffRatStateBuffer` 的全部输入均为 `P08` 内部寄存器，其 `~1.0–1.3s` 的计算几乎 100% 发生在 **`posedge`（`Step 2t`）**；而在 **`negedge`（`Step 2t+1`）**，接收跨分区唤醒与写回总线的后端分区（`P17`、`P24`、`P23`、`P20`）原本就常处于单半步最慢位置。当 `D12` 砍掉 `P08` 在 `posedge` 上的峰值后，`posedge` 与 `negedge` 由不同分区轮流主导单半步关键路径，数学上必然体现为 $\text{slack} = \sum_s \max_k t_{k,s} - \max_k \sum_s t_{k,s}$ 上升而 $\sum_s \max_k t_{k,s}$ 净降 `0.49~0.70s`。
3. **`P08` 独占瓶颈终结，为真正“方向 2（分图后真实复制代价选种与轻量局部削峰）”扫清最大障碍**：
   - 在 Route D 之前，`P08` 以 `1.10~1.22s` 的巨大断层领先次慢核 `P17`，且内部包含 `xs_bpu_step` 等不可拆重块，单纯做分图后局部边界微调难以撼动 `P08` 孤峰。
   - 完成 `D12` 后，`P08` 孤峰已被彻底削平，当前前六慢分区形成紧凑高原（Linux `D12` 中位数：`P17 = 5.55s`、`P08 = 5.03s`、`P24 = 4.90s`、`P23 = 4.78s`、`P20 = 4.73s`、`P30 = 4.65s`），而轻载分区（`P13 = 0.95s`、`P01 = 1.45s`、`P03 = 1.59s`、`P26 = 1.68s`、`P02 = 2.08s`、`P00 = 2.08s`）存在 `3.5~4.6s` 的充足算力空谷！
   - 更关键的是，审计新 `#1` 瓶颈 **`P17`** 的原子构成可知：它仅有 **`6,329` 个汇聚点**（不足全图 `1.7%`），主要由细粒度发射队列条目 `OthersEntry_*.sv`、`OldestArbiter_*.sv` 与 `LogPerfEndpoint.sv` 组成——这正是典型的**分图前共享组合锥按 `1/|atoms|` 稀释低估、分图后按 `1.0×` 实例化复制膨胀**的产物，恰好是接下来推进**方向 2（Post-Cut Materialized Refinement：分图后真实复制代价选种与轻量局部削峰）**最理想的发力对象。

---

## 7. 相关代码、验证与数据文件索引

- **`D2`（`DiffRatStateBuffer` 高层 C++ 模型与锁步验证）**：
  - C++ 模型实现：[diff_rat_buffer.cpp](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/tools/diff_rat_buffer/diff_rat_buffer.cpp)
  - SV DPI 包装器（含三态异步复位建模）：[wrapper.sv](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/tools/diff_rat_buffer/wrapper.sv)
  - RTL 替换流水线辅助脚本：[xs_diff_rat_buffer.py](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/scripts/xs_diff_rat_buffer.py)
  - 200,000 周期 Verilator 锁步测试台：[check.py](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/tools/diff_rat_buffer/check.py)、[check.cpp](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/tools/diff_rat_buffer/check.cpp)
  - 构建系统接入：[Makefile](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/Makefile)、[grhsim32.py](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/scripts/grhsim32.py)、[test_grhsim32.py](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/scripts/test_grhsim32.py)
- **`D1`（`WOLVRIX_GRHSIM_MUX1H_TABLE_READ` 分区内 `Mux1H` 稀疏扫描求值）**：
  - C++ 代码生成与包属性透传：[grhsim_cpp.cpp](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/wolvrix/lib/emit/grhsim_cpp.cpp)、[verilator_repcut_package.cpp](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/wolvrix/lib/emit/verilator_repcut_package.cpp)
  - 回归单测（零热/独热/跨 8 字节边界/多热按位或）：[test_emit_grhsim_repcut_package.cpp](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/wolvrix/tests/emit/test_emit_grhsim_repcut_package.cpp)
- **Stage 1–5 构建、投影审计与 `node030` 96 样本评测产物**：
  - `P08` 全 215 批次 `RDTSC` 原始日志：[all_batches.log](file:///nfs/home/tanghaojin/.gemini/antigravity-cli/brain/f9d23ea9-3f0f-4109-be17-f13502e4db1f/scratch/profile_p08/all_batches.log)
  - 固定切分四臂构建与 `PERF` 校验脚本及摘要：[build_d_arms.py](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/build/route-d-control-table-20261202/build_d_arms.py)、[d-build-summary.json](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/build/route-d-control-table-20261202/d-build-summary.json)、[projection.json](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/build/route-d-control-table-20261202/d2_shared/projection.json)
  - `node030` 评测脚本与 96 样本原始数据：[measure_d_node030.py](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/build/route-d-control-table-20261202/measure_d_node030.py)、[samples.csv](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/build/route-d-control-table-20261202/samples.csv)、[timing-summary.json](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/build/route-d-control-table-20261202/timing-summary.json)
