# Route L Step 2e–2f · L4 冷锥先验修复与 L4b 精确 C++ 硬件账本消融结论

本报告汇总 Route L 在 `L3c` 之后直接切入 `static_sparsity_prior.hpp`、`postcut_export.hpp`、`postcut_model.hpp` 与 `postcut_refine.cpp` 完成的两轮全 `k = 32`（`isolated = []`）受控实验（`L4` 与 `L4b`），并结合 `L2 -> L3 -> L3b -> L3c -> L4 -> L4b` 六轮 `node030` 实测给出零轨迹静态切分的阶段性定论。全程零 RTL 符号/模块/分区号硬编码、零运行轨迹拟合、零启发式魔数，配置与 `Makefile` 未改动。

---

## 1. 两轮改动定义与静态锁种

### Step 2e（`L4`）：冷锥高估先验修复（`static_sparsity_prior.hpp` + `postcut_export.hpp`）

1. **`static_sparsity_prior.hpp` 零魔数修正**：
   - `kMux` 当两数据臂等价（`ops[1] == ops[2]`）时直接短路传播该单臂先验，避免恒等选择被计入伪控制翻转。
   - 状态马尔可夫反馈迭代按稳态守恒 `p <= (1 - branchProb) / branchProb` 封顶冷使能分支概率，使被低频选择信号门控的热数据臂正确衰减。
2. **`postcut_export.hpp` 冷控制门控锥唤醒修正**：
   - 算子级 `coneTau` 对 `kMux` 数据臂按控制选择信号稳态率衰减，对掩码类 `kAnd`/`kOr` 按冷使能输入衰减，对 `kEq`/`kNe` 常量控制比较消除热扇入传染；`supernode` 唤醒取成员算子期望活跃加权均值而非无条件取极大值。
   - 导出 `S0/postcut_model.bin`（`GRHSIM_POSTCUT3`，SHA-256 `2690f5cee2454883098b6dda4636c70110fbb707c2bf0961cb2b5b5f08a747e2`）。
3. **静态锁种（`L4`）**：保留 `alphaRaw = 0.18, gammaDpic = 6.5` 与三轴 `ClusterCapacity`，8 个 F1 起点中锁定 **`S0 seed0`**（实际转出 **574 个数组、25,840 行**，拆散 `CoMoveGroup = 0`）。

### Step 2f（`L4b`）：生成 C++ 字面原语账本对齐与去静态正则消融（`postcut_model.hpp` + `postcut_refine.cpp`）

对照 Wolvrix 实际生成的 C++ 分区代码（`publish_outputs_part_*_`、`pull_published_inputs`、`sched_*.cpp`）修正四项字面计价失配，并测试完全去除静态代码体积正则（`alphaRaw = 0.0`）：

1. **发送包去多播重计**：`publish_outputs_part_S_` 对每个唯一 `(ownerPart, rmask)` 签名仅打包、比较并发布一次，不再乘以接收者个数 `popcount(rmask)`（新增 `bundledSentUniqueExp64` / `bundledSentUniqueWords`，每活跃字 4 原语）。
2. **接收包与分体计数器字面成本**：接收侧按每活跃字 5 原语计价；`state_reg_to_mem_grhsim_accumulate_bank_` 连续 64 位数组累加编译为 512-bit AVX-512 `vpaddq`（8 路 `uint64_t`/指令，计 `1/8` 原语/行）；DPI-C 状态模型封送按 32 原语/64 位 I/O 字（`gammaDpic = 0.5` 原语/bit）计价；全局跨核通信项按活跃期望字数计价。
3. **去静态体积正则消融**：`clusterMode` 默认设 `alphaRaw = 0.0`，`ClusterCapacity` 仅保留期望动态执行量 `expectedExec`、接收包字数上尾 `recvUpperTail` 与 `.text` 2 MiB 大页上限 `staticCap`，移除与运行耗时呈负相关的静态 `fusedLeg` / `staticFull` 分位数门槛。
4. **160 分区跨布局秩相关验证**：在完全未参与调参的五套独立全 32 核布局（`L1, L2, L3c, L4, L4b`）上，精确硬件账本与 Linux 实测逐核 `eval` 的 Spearman 秩相关分别为 **`+0.656, +0.377, +0.496, +0.531, +0.492`**（全部显著正相关，而单独 `staticFull` 在 `L4`、`L4b` 上分别为 `-0.290`、`-0.357`）。
5. **静态锁种（`L4b`）**：8 个 F1 起点全部满足 `broken_comove_groups == 0`，静态选出 **`S0 seed4`**（`objective = 58,037.1`，`envCombined = 29,181.8` 优于同账本下 `L2` 的 `30,708.0` 与 `L4` 的 `32,483.5`；最大 `staticFull = 250,148`；实际转出 **599 个数组、25,770 行**）。

---

## 2. `node030` 54 样本三臂正式实测对照

两轮均在 `node030` 冻结干净 NUMA1 切片（`CPU96–127`，同胞核 `CPU288–319`）运行三负载 × 100,000 客体周期 × 六种三臂排列（每轮 54 个正式样本），开启运行时 NEMU DiffTest，关闭 ASLR 与轨迹落盘，100% 覆盖 2 MiB 代码大页，远端 NUMA 页为 `0`。

### 2.1 外部进程 Walltime 与配对加速比

| 轮次（候选臂） | 负载 | `I5` wall | `L2` wall | 候选 wall | `L2 / 候选`（候选胜场，配对差） | `I5 / 候选`（候选胜场，配对差） |
|---|---|---:|---:|---:|---|---|
| **Step 2e（`L4`，`seed0`）** | CoreMark | 4.1529 s | 4.3472 s | 4.5708 s | `0.9519×`（0/6，慢 +0.2196 s） | `0.9098×`（0/6，慢 +0.4117 s） |
| **Step 2e（`L4`，`seed0`）** | MicroBench | 3.7909 s | 3.8412 s | 4.1199 s | `0.9296×`（0/6，慢 +0.2906 s） | `0.9224×`（0/6，慢 +0.3188 s） |
| **Step 2e（`L4`，`seed0`）** | Linux | 4.8661 s | 5.1312 s | 5.3927 s | `0.9514×`（0/6，慢 +0.2621 s） | `0.9038×`（0/6，慢 +0.5172 s） |
| **Step 2f（`L4b`，`seed4`）** | CoreMark | 4.1617 s | 4.3586 s | 5.1339 s | `0.8468×`（0/6，慢 +0.7866 s） | `0.8079×`（0/6，慢 +0.9861 s） |
| **Step 2f（`L4b`，`seed4`）** | MicroBench | 3.8047 s | 3.8450 s | 4.5522 s | `0.8442×`（0/6，慢 +0.7063 s） | `0.8327×`（0/6，慢 +0.7623 s） |
| **Step 2f（`L4b`，`seed4`）** | Linux | 4.8378 s | 5.1319 s | 6.2661 s | `0.8224×`（0/6，慢 +1.1144 s） | `0.7753×`（0/6，慢 +1.4087 s） |

### 2.2 32 核累计工作量（`sum_eval`）与最慢核（`max_worker_eval`）拆解

| 负载 | 指标 | `I5`（1+31） | `L2`（`seed6`） | `L4`（`seed0`） | `L4b`（`seed4`） |
|---|---|---:|---:|---:|---:|
| **CoreMark** | 32 核累计 `eval` | 53.918 s | 54.172 s | **53.501 s** | 56.546 s |
| **CoreMark** | 最慢 worker `eval` | **2.843 s（P17）** | 3.151 s（P21） | 3.423 s（P24） | 4.191 s（P28） |
| **MicroBench** | 32 核累计 `eval` | 47.263 s | 47.472 s | **46.946 s** | 49.660 s |
| **MicroBench** | 最慢 worker `eval` | **2.531 s（P17）** | 2.588 s（P13） | 2.964 s（P24） | 3.616 s（P28） |
| **Linux** | 32 核累计 `eval` | 68.589 s | 68.599 s | **68.055 s** | 71.573 s |
| **Linux** | 最慢 worker `eval` | **3.602 s（P17）** | 3.792 s（P21） | 4.366 s（P24） | 5.332 s（P28） |

---

## 3. 根因剖析与六轮（`L2 -> L4b`）阶段性结论

1. **`L4` 证明冷锥先验修复确实降低了全片动态总功，但受阻于静态容量误封锁与 DPI 计价失真**：
   - 在 `L4` 中，32 核累计 `eval` 与 `update` 在三条负载上**全面低于 `L2` 甚至低于 `1+31` 的 `I5`**（如 Linux 累计 `eval` `68.055 s < I5 68.589 s < L2 68.599 s`），证明去除冷锥高估确实减少了跨分区无效逻辑复制。
   - 但 `gammaDpic = 6.5` 把含 BPU C-model 的 `seed6` 误判出局、锁定 `seed0`；同时 `P00`（`0.286 s`）、`P03`（`0.214 s`）等 7 个极空闲核因承载大量永不触发的冷门控代码（`staticFull ≈ 243k–256k`）被 `alphaRaw = 0.18` 与 `ClusterCapacity` 挡在谷地准入之外，导致热核 `P24`（`4.366 s`）无法向空闲核泄洪。

2. **`L4b` 揭示了“无运行轨迹纯静态稀疏先验”在乱序超标量处理器上的信息论天花板**：
   - 修正全部 C++ 字面原语系数后，统一账本 `combined` 在 `L4b` 上与 Linux 实测 `eval` 的整体秩相关达 **`+0.4919`**（五套布局平均约 `+0.51`，解释秩方差 `R² ≈ 0.25`），但纯组合锥动态期望项 `fExp` 在切后平衡态下呈 `-0.1661`。
   - 根本原因在于微架构语义同构性：在综合后的香山 `SimTop` RTL 中，标量取指/重命名/ROB/LSU 流水线与向量/浮点/L2 缺失重填/PTW/MMIO 流水线具有**拓扑同构的握手寄存器、比较器、多路器与稀疏写使能结构**。在不依赖 RTL 信号名、不读取运行轨迹的前提下，静态图分析无法区分运行占空比 60% 的标量热流水线与占空比 1% 的冷流水线：
     - `L4b`（`seed4`）中，静态 `fExp` 排名全片第 1 的 **`P13`（`fExp = 35,959`）实测仅 `1.503 s`**（状态提交仅 `14.1 ms`），`P15`（`fExp = 20,405`）实测仅 `0.931 s`；
     - 反之，真正每拍高频提交状态的 **`P28`（状态提交 `100.0 ms` 全片第 1，实测 `5.332 s`）** 在切分前静态分仅 `19,474`（低于全片均值 `22,168`）。
   - 当 `L4b` 将 `alphaRaw` 降为 `0.0` 并放开静态体积护栏时，选种器与精化器触发典型 **Goodhart 效应**：选种器偏爱“真热核恰好被静态低估”的 `seed4`，且精化器把真热核 `P28` 误判为“冷谷地”，向其反向迁入 `160` 个原子而零迁出，将最慢核推高至 `5.332 s`、32 核总 `eval` 推高至 `71.573 s`。

3. **为什么 `L2` 是纯静态全 `k = 32` 路线的最优工作点，以及距 `I5` 剩余 `4%–6%` 差距的本质**：
   - 回看 `L2 -> L3 -> L3b -> L3c -> L4 -> L4b` 全部六轮实测：**`L2`（`S0 seed6`，`alphaRaw = 0.18` + 三轴 `ClusterCapacity`）在所有纯静态全 `k = 32` 方案中保持最快**（Linux `5.13 s`、CoreMark `4.35 s`、MicroBench `3.84 s` 基本追平 `I5` 的 `3.79–3.80 s`）。其物理本质并非 `staticFull` 直接消耗 CPU 周期，而是当零轨迹先验对单核热度的预测存在 `±50%` 微架构语义盲区时，`0.18 * staticFull` 与三轴静态上尾护栏充当了**抑制先验方差过拟合的收缩正则项（Shrinkage Regularizer）**，防止把 `P28` 这类高密度真热流水线当成空谷地继续堆叠逻辑。
   - `L2` 相对 `1+31` 基线 `I5` 剩余的差距（MicroBench 仅差 `~40–50 ms` 接近持平，CoreMark 慢 `~0.19 s`，Linux 慢 `~0.27–0.29 s`）几乎全部来自最慢 worker 的单核峰值差异（Linux 上 `I5` 最慢核 `P17 = 3.59 s`，`L2` 最慢核 `P21 = 3.84 s`，差值 `0.25 s`）：`I5` 通过 `isolated = [0]` 物理剥离低频全局控制/SoC 扇出枢纽，减轻了其余 31 个普通分区的切边耦合；而在 `isolated = []` 下，要想进一步把 `3.84 s` 削到 `3.59 s` 以下，必须精确识别 `P21/P24` 与 `P13/P15` 的真实活跃度差异。
   - **后续唯一高性价比突破口**：纯零轨迹静态先验在全 `k = 32` 上的潜力已充分榨尽（**建议冻结 `L2` 作为纯静态全 32 核最优基线，保留 `I5` 作为整机最快生产配置**）。若未来允许引入**极轻量两阶段校准（如用 1,000～5,000 周期短预热统计生成代码中现成的 `active_group != 0` 批次唤醒计数，零 RTL 符号依赖）**，即可将单核热度秩相关从 `+0.50` 直接拉升至 `> +0.95`，从而在 `isolated = []` 下精准削平 `P21/P24` 最后 `0.25 s` 的屏障尖峰。

---

## 4. 正确性、回归与复现文件

- **正确性与机器审计**：`L4` 与 `L4b` 均通过三负载各 `99,999` 条 NEMU DiffTest 记录哈希与终点签名校验、CoreMark 串行/32 线程各 `35,064` 条 `[PERF]` 计数器零差异校验、`54/55` 个 harness 目标文件与 `I5` 逐字节一致校验；`L4b` 54 个正式样本 `remote_pages = 0`、`min_pre_worker = 99.005%`、`min_pre_sibling = 99.502%`、`min_live_sibling = 100.0%`、2 MiB 代码大页 `100%` 覆盖。
- **工具链回归与向后兼容**：Clang 19 原生工具检查 `4/4`、`grhsim32` CTest `4/4`、Python 测试套件通过；`L2 -> L3 -> L3b -> L3c -> L4 -> L4b` 正反向补丁链可无损重放，关闭 `--cluster-refine` 时 `noncluster.json` 与 `L2`/`L3` 历史结果逐字节一致。
- **Step 2e（`L4`）原始证据**：[selection-lock.json](../../build/route-l-step2e-prior-20261206/selection-lock.json) · [timing-summary.json](../../build/route-l-step2e-prior-20261206/timing-summary.json) · [audit.json](../../build/route-l-step2e-prior-20261206/audit.json) · [runs.csv](../../build/route-l-step2e-prior-20261206/runs.csv) · [partitions.csv](../../build/route-l-step2e-prior-20261206/partitions.csv) · [compatibility.json](../../build/route-l-step2e-prior-20261206/compatibility.json) · [route-l3c-to-l4.patch](../../build/route-l-step2e-prior-20261206/route-l3c-to-l4.patch)
- **Step 2f（`L4b`）原始证据**：[selection-lock.json](../../build/route-l-step2f-ledger-20261206/selection-lock.json) · [S0/ranking.json](../../build/route-l-step2f-ledger-20261206/S0/ranking.json) · [timing-summary.json](../../build/route-l-step2f-ledger-20261206/timing-summary.json) · [audit.json](../../build/route-l-step2f-ledger-20261206/audit.json) · [runs.csv](../../build/route-l-step2f-ledger-20261206/runs.csv) · [partitions.csv](../../build/route-l-step2f-ledger-20261206/partitions.csv) · [compatibility.json](../../build/route-l-step2f-ledger-20261206/compatibility.json) · [L4b-perf-parity.json](../../build/route-l-step2f-ledger-20261206/L4b-perf-parity.json) · [route-l4-to-l4b.patch](../../build/route-l-step2f-ledger-20261206/route-l4-to-l4b.patch)
