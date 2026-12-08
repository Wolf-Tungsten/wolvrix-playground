# 方向 2：分图后“真实复制代价”选种与轻量局部削峰（Post-Cut Materialized Refinement）完整记录（2026-12-02）

## 1. 背景、问题定义与编译时间硬约束

在完成 [route-d-p08-control-table-opt-20261202.md](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/pdocs/draft/route-d-p08-control-table-opt-20261202.md) 后，基线实验臂 `D12`（`F1` 幽灵计数权重剥离 + `C123e` 屏障融合/空更新快跳/零争用输入脏标志 + `D1` 分区内 `Mux1H` 稀疏表读 + `D2` `DiffRatStateBuffer` C++ 模型，`emu = 7b770824d3ae`）已将 `P08` 从独占关键路径削降至与 `P17` 并跑的多核前沿高原：
- **关键路径分布（`D12` 在 `node030` 空载实测）**：`P17`（Linux `5.25~5.55 s`、CoreMark `4.23~4.32 s`）成为 `#1` 慢核，与 `P08`（Linux `4.72~5.02 s`）、`P24`（`4.57~4.82 s`）、`P23`（`4.42~4.71 s`）、`P20`（`4.36~4.63 s`）、`P30`（`4.29~4.56 s`）、`P21`（`4.14~4.40 s`）、`P06`（`4.12~4.36 s`）构成密集顶峰；与此同时，轻载分区 `P13`（`0.88~0.94 s`）、`P03`（`1.48~1.57 s`）、`P26`（`1.56~1.65 s`）、`P02`（`1.96~2.06 s`）、`P25`（`2.03~2.17 s`）存在 **`3.0~4.4 s` 的深层算力空谷**。
- **分图前超图（Pre-Cut HGR）为何无法消除该落差**：
  1. **`1 / |A_d|` 均摊稀释 vs 分图后 `1.0×` 实体复制**：超图求解器只能接受可加顶点权重，多归属共享组合需求簇 $d$ 在 [initial_graph.hpp](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/tools/grhsim32/initial_graph.hpp) 中被迫按 $W_d / |A_d|$ 稀释；而分图后任一分区只要落入 $\ge 1$ 个消费者原子（如 `D12` 中仅 `140` 个与 `6` 个 `_decode_out_uop_*` 信号落入 `P17` 与 `P30`），整套 `8 × DecodeUnit` PLA 组合树即在该核完整复制 `1.0×`（分别生成 `12,627` 与 `7,496` 次 `grhsim_reduce_and_u64` 及上万次 `kSliceDynamic`）。
  2. **分图前不知同核/跨核状态归属**：无法区分 `posedge` 本地状态触发（Phase 0）与 `negedge` 跨分区状态到达（Phase 1），也未对有状态硬件 C 模型 `kDpicCall` 的上万比特端口编解码算力建模。

### 编译流程耗时硬约束（零额外重放 / 零二次编译）

旧版自动迁移路径（`Pipeline.search()`）在完整编译 `initial` 后还需插桩重链、跑两轮 100k 周期轨迹、重跑 `grhsim32_context`、再做第二轮完整 `replay + emit + clang++ -O3` 编译，单次流程额外拉长 `10~15 分钟`。本次实现严格的**分图后编译前（Post-Cut, Pre-Emit）单遍架构**：
1. **调度前直接基于 `Extractor` 原生无截断捕获（仅 `+15.27 s`）**：在 [fine_state_probe.cpp](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/tools/grhsim32/fine_state_probe.cpp) 与 [postcut_export.hpp](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/tools/grhsim32/postcut_export.hpp) 中，赶在单体 `ActivitySchedulePass` 克隆 `2.17M` 算子之前，直接基于 `Extractor` 的 `1,407,647` 个 **100% 无截断 `RepCut` 等价类 `piece`** 完成 5 轮拓扑静态稀疏度与单周期上游状态归属传播，写出二进制模型 `postcut_model.bin`（并提供 `--export-postcut-only` 独立快速模式，免除 15 分钟的单体调度等待）。
2. **十秒级原生 C++ 选种与增量局部削峰（`select-seed` `6.19 s` + `refine` `13.36 s`）**：在 `Mt-KaHyPar` 切分完成后、`replay/emit/compile` 之前，由 [postcut_refine.cpp](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/tools/grhsim32/postcut_refine.cpp) 直接在内存中完成选种（`M1`）与局部削峰（`M2`），生产构建全流程**仅执行唯一一次** `replay + emit + clang++`，且因凝聚删除重复组合锥反而使生成的调度 C++ 源码总体积净减 `10.0~26.4 MB`。
3. **内容寻址 `.o` 编译缓存（`--objcache` / `WOLVRIX_GRHSIM_OBJCACHE`）**：在 [grhsim32.py](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/scripts/grhsim32.py) 中按 `(compiler, flags, .cpp, 传递本地头文件)` SHA-256 缓存已对齐 `.o` 目标文件，使 `E2b` / `E12` 的全芯片 7,800+ 编译单元构建时间压缩至 **`88.3 s ~ 95.7 s`（`< 1.6 分钟`）**。

---

## 2. 核心发现与方法演进（全部基于静态 IR，零运行时轨迹 / 零符号硬编码）

推进过程中通过盲审与正交消融定位并解决了四项关键物理机制问题：

1. **修复单体 `ActivitySchedulePass` 克隆算子 `64-piece` 截断漏洞**：
   - 旧版 [fine_state_probe.cpp](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/tools/grhsim32/fine_state_probe.cpp) 的 `piecesFor(op)` 对克隆算子正向 BFS 硬编码了 `pieces.size() < 64` 截断，导致 `ibuffer`、`DecodeStage` 等高扇出共享锥漏计了排在第 64 个之后的下游分区（恰好令 `#1` 慢核 `P17` 丢失一半需求并误入 `Bot5`）。改为在 `ActivitySchedulePass` 之前直接读取 `Extractor` 的精确 `extract.model.pieces[p].atoms` 后，实现 **100% 无截断 `RepCut` 实体映射**。
2. **受门控锥顶棚 $\hat{\tau}$ 约束的 PLA 并集翻转率 + 宽缓存行次线性 SIMD 计权**：
   - 单个 6-bit 比较最小项真值概率为 $1/64$、单线翻转率上限 $1/32$，若在 `kOr / kConcat / kReduceOr` 树上只取 $\max_i \tau_i$ 会把 40 项互斥译码 PLA 误压低 `10×` 至 `0.0625`；[postcut_export.hpp](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/tools/grhsim32/postcut_export.hpp) 同时追踪仅受显式零门控衰减的活跃锥顶棚 $\hat{\tau}$，对或/拼接树恢复并集翻转率 $\min(\hat{\tau}, \sum_i \tau_i)$，并对宽数据总线（`std::array<uint64_t, 32>`）采用次线性 SIMD 字代价 `effWords`。
3. **跨越“单点移动零增益势垒”的共享锥小切片凝聚弹射（`Slice Coalescing Ejection`）**：
   - 当共享锥 $d$ 在热核 `src` 有 $m \in [2, 16]$ 个消费者原子且在较冷核 `dst` 已有副本时，传统单点 FM 移动无法令 $\text{occ}(d, \text{src}) \to 0$（单步收益恒为 0）。[postcut_refine.cpp](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/tools/grhsim32/postcut_refine.cpp) 直接将局部切片 $M = A_d \cap P_{\text{src}}$ 整体弹射凝聚至已共享该锥的较冷核（赋予 `3.0×` 优先级），一步彻底删除热核上的 `1.0×` 冗余锥且目标核零新增锥复制。
4. **`E2 -> E2b` 的三项关键物理护栏（消除 `P06` 误卸载与 `negedge` 跨核屏障倍增）**：
   - 在首版 `E2` 实测中发现两个精确反常：一是 `>24` 写者折叠为 `fixedMask=3` 造成双相 `2.0×` 重复计权及冷 `stateWrite` 虚增 `P13` 的 `raw0`，误将无门控流水级重核 `P06`（`hgr_axis0 = 83,420` vs `P13 = 28,763`）排入空谷并塞入 123 个原子；二是移动了 `negedge` 透明门控锁存相关原子，在 `negedge` 半步产生跨核端口翻转，击穿了 `C2`（`WOLVRIX_REPCUT_SKIP_EMPTY_UPDATE=1`），在三个负载上一致多出 **`+0.135 s`**（`100,000` 次额外 32 线程 `global_update` 屏障）。
   - 在修订版 **`E2b`** 中：（a）按 `static_full / (raw0 + raw1)` 归一化双相重复计权、扣除冷提交端口静默计数并引入无门控时钟下界 `0.55 * dilutedHgr[0]` 与分区内输入 XOR 掩码收发代价（`send=1.0, recv=1.8`）；（b）在 `IncrementalRefiner` 中**自动钉死 `negOwnerSet != 0`（`negedge` 锁存写者与读者）原子**，并施加**零未捆绑通信膨胀（`--comm-slack-pct 0.0`）**、非凝聚卸载仅限最冷 7 个空谷核及目标核负载上限 `<= 0.82 * maxCombined`。

---

## 3. Stage 1 盲预测相关性与 Stage 3/4 编译时间及代码体积实测

### 3.1 `D12` 30 个普通分区（`P02..P31`）零轨迹盲预测相关性演进

| 静态负载预测器 | CoreMark Spearman | Microbench Spearman | Linux Spearman | Linux Pearson | 关键物理改进 |
|---|---:|---:|---:|---:|---|
| 1. 分图前均摊稀释超图 `precut_diluted_hgr_F1` | `+0.1413` | `+0.1471` | `+0.1195` | `+0.2510` | 受 `1/|A_d|` 稀释，误将 `#2` 慢核 `P08` 排入倒数第 2 |
| 2. 分图后无截断实体计费 `postcut_legacy_work0` | `+0.3184` | `+0.3860` | `+0.3713` | `+0.3811` | 消除 `64-piece` 截断与 `1/|A_d|` 稀释，Spearman 跃升 `+0.25` |
| 3. + 完整降级原语代价 `postcut_raw_full_work` | `+0.3682` | `+0.4345` | `+0.4020` | `+0.3638` | 补齐 `kSliceDynamic / kReduceAnd` 与次线性宽字 SIMD 代价 |
| 4. + 门控稀疏度与 PLA 并集唤醒 `postcut_sparsity_exp` | `+0.4162` | `+0.5097` | `+0.4492` | `+0.3982` | 恢复多最小项 PLA 或树活跃度并压低冷阵列 |
| 5. 方向 2 `v1` 综合负载（用于 `E1/E2/E12`） | `+0.5426` | `+0.6271` | `+0.5760` | `+0.4956` | 计入 `kDpicCall` 端口位宽与双半步相位（尚含双相重复计权） |
| 6. **方向 2 `v2` 去重无门控校准负载（用于 `E2b`）** | **`+0.5640`** | **`+0.6205`** | **`+0.5956`** | **`+0.6270`** | **双相去重 + 无门控下界 + 端口差分计权，Pearson 跃升至 `+0.622~+0.656`，精准锁定 Top2 `[P08, P17]` 与最冷核 `P13`** |

### 3.2 各实验臂构建耗时、`.o` 缓存命中与生成 C++ 代码体积对比

所有构建与校验汇总见 [dir2-build-summary.json](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/build/dir2-postcut-refinement-20261202/dir2-build-summary.json)，四组新构建实验臂（`E1`、`E2`、`E12`、`E2b`）**100% 通过 `serial`（1T）与 `atomic32`（32T）下的 `35,064` 条 `PERF` 计数器逐条一致性校验**（`8,512` 条非零，`0` 缺失，`0` 多余）：

| 实验臂 | 初始切分来源 | 方向 2 选种/削峰耗时 | C++ 编译耗时 (`compile_s`) | 链接 (`link_s`) | 生成调度 `.cpp` 总体积 | 相对 `D12` 源码增减 | `emu` SHA-256 前缀 |
|---|---|---:|---:|---:|---:|---:|---|
| **`D12`** | 冻结未预消元 `F1` (`seed1`) | `0.00 s` | 基线已编译（预热 `7,810` `.o`） | — | `1,543.63 MB` | `0.00 MB` | `7b770824d3ae` |
| **`E1`** (`M1` on pre-banked HGR) | 预消元 HGR 8 种子 + `M1` (`seed3`) | **`6.19 s`** | `312.92 s`（半机核组冷编） | `5.66 s` | `1,530.86 MB` | **`-12.78 MB`** | `20bb9e651b27` |
| **`E12`** (`E1 + M2 v1`) | `E1` (`seed3`) + `M2` 局部削峰 | **`6.19 + 17.67 s`** | **`95.66 s`**（命中 `E1` 缓存 `629` `.o`） | `5.42 s` | **`1,517.19 MB`** | **`-26.44 MB`** | `739eec3583e4` |
| **`E2`** (`D12 + M2 v1`) | **100% 冻结 `D12` 初始切分** + `M2 v1` | **`20.78 s`** | `170.07 s`（半机核组，命中 `629` `.o`） | `5.54 s` | `1,528.05 MB` | **`-15.59 MB`** | `1fb62413aba7` |
| **`E2b`** (**`D12 + M2 v2` 护栏版**) | **100% 冻结 `D12` 初始切分** + **`M2 v2`** | **`13.36 s`** | **`88.34 s`**（256 核 + 命中 `629` `.o`） | **`4.74 s`** | **`1,533.69 MB`** | **`-9.94 MB`** | `75aba72f8710` |

> **关于 `E1` 重切分超图的因果归因发现（复现并印证 Route B2 物理规律）**：构建 `dir2/initial_graph/initial.hgr` 时开启了 `--pre-bank-accumulate`，导致 `32,454` 个计数器权重在 `Mt-KaHyPar` 求解前被移除；虽然 `M1` 选出的 `seed3` 在该图 8 个种子中实现了最低跨核捆绑通信（`37,704` words，`-12.4%`）与最低 32 核总求值时间 `part_sum`（CoreMark `82.87 s` vs `D12` `85.47 s`，净省 `-2.60 s` 总核时），但因缺少计数器容量护栏被 `Mt-KaHyPar` 将 `16,700` 个调度簇与 `2,084` 个计数器挤入 `P02`（单核 `6.67 s`）。即便如此，在此不利起点上叠加 `M2`（`E1 -> E12`）仍直接把 `P02` 削去 `-1.14 s`！我们已同步在 [grhsim32.py](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/scripts/grhsim32.py#L385-L386) 中确保 `--postcut-refine` 严格保持未预消元的 `F1` 超图不变量。

---

## 4. Stage 5：`node030` 严格成对基准评测结果（`CPU96–127`, `NUMA1`）

所有实验臂均在 `node030` 上通过 `coremark`、`microbench`、`linux` 三个负载各 **`99,999` 条实时 NEMU DiffTest 提交轨迹 SHA-256 一致性校验**，所有采样组 `100%` 满足全 `2MB` 代码大页映射（`8/8 full_huge`）与 SMT 兄弟核空闲率 `>99%`。

### 4.1 第一轮四臂正交消融（`D12` vs `E1` vs `E2` vs `E12`，8 组 × 4 臂 × 3 负载 = 96 样本）

完整数据见 [samples.csv](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/build/dir2-postcut-refinement-20261202/samples.csv) 与 [timing-summary.json](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/build/dir2-postcut-refinement-20261202/timing-summary.json)：

| 负载 | `D12` Wall / `part_eval` / `upd` | `E1` Wall / `part_eval` | `E12` Wall / `part_eval` | **`E1 / E12` 成对提速（胜场）** | `E2` Wall / `part_eval` / `upd` | `D12 / E2` `part_eval` 比值（胜场） |
|---|---|---|---|---|---|---|
| **CoreMark** | `6.997 s` / `6.191 s` / `0.530 s` | `8.041 s` / `7.227 s` | `7.531 s` / `6.713 s` | **`1.071×` (`8/8`, `-0.533 s`)** | `7.033 s` / **`6.094 s`** / `0.665 s` | **`1.018×` (`6/8`, `-0.107 s`)** |
| **Microbench** | `6.670 s` / `5.943 s` / `0.474 s` | `7.320 s` / `6.595 s` | `6.952 s` / `6.226 s` | **`1.048×` (`8/8`, `-0.328 s`)** | **`6.648 s`** / **`5.787 s`** / `0.605 s` | **`1.018×` (`8/8`, `-0.113 s`)** |
| **Linux** | `8.165 s` / `7.235 s` / `0.603 s` | `9.217 s` / `8.237 s` | `8.905 s` / `7.923 s` | **`1.038×` (`8/8`, `-0.352 s`)** | `8.286 s` / **`7.223 s`** / `0.739 s` | `0.996×`（`max_worker` `-0.257 s`，但 `upd +0.136 s`） |

- **消融诊断结论**：
  1. `M2` 局部削峰在 `E1 -> E12` 上取得 **`24/24` 全胜（`+3.8% ~ +7.1%` 端到端提速，`max_worker_eval` 削降 `-0.94 s ~ -1.25 s`）**；
  2. 在 `D12 -> E2` 上，`part_eval` 在 CoreMark（`6/8`）与 Microbench（`8/8`）上均已快约 `-0.11 s`、Linux `max_worker_eval` 下降 `-0.257 s`，仅因 `negedge` 锁存跨核割边引发的 **`+0.136 s` 恒定 `global_update` 惩罚**与 `P06` 误塞入 `123` 个原子（`P06: 4.36 s -> 5.25 s`）抵消了墙钟净收益。

### 4.2 施加物理护栏后的主成果：`D12` vs `E2b`（`D12 + M2 v2`，8 组 × 2 臂 × 3 负载 = 48 样本）

完整数据见 [samples-e2b.csv](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/build/dir2-postcut-refinement-20261202/samples-e2b.csv) 与 [timing-summary-e2b.json](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/build/dir2-postcut-refinement-20261202/timing-summary-e2b.json)。`E2b` 仅用 **`13.36 s`** 完成 91 次共享锥凝聚弹射 + 206 次空谷卸载（跨核捆绑通信字 `43,051 -> 42,901` 净减 `150` words，未捆绑通信零增长，`negedge` 锁存 100% 钉死），在 **`node030` 全部 `24 / 24` 组配对实测中 100% 击败 `D12`**，确立全新最优基线：

| 负载 | `D12` Wall 中位数 | **`E2b` Wall 中位数** | **成对 Wall 加速比（胜场 / $\Delta$）** | `D12 -> E2b` Host 中位数（加速比） | `D12 -> E2b` `part_eval`（加速比） | `global_update` $\Delta$ | 32 核总工作量 `part_sum` $\Delta$ | `E2b` 等效仿真主频（含实时 NEMU DiffTest） |
|---|---:|---:|---|---:|---:|---:|---:|---:|
| **CoreMark** | `6.823 s` | **`6.456 s`** | **`1.059×` (`8/8`, `-0.381 s`)** | `6.718 s -> 6.362 s` (**`1.060×`**) | `6.076 s -> 5.724 s` (**`1.067×`**) | **`+0.002 s`** | **`-1.366 s`** | **`15.72 kHz`** (`6.36 s / 100k cycles`) |
| **Microbench** | `6.393 s` | **`6.049 s`** | **`1.055×` (`8/8`, `-0.333 s`)** | `6.290 s -> 5.944 s` (**`1.055×`**) | `5.709 s -> 5.370 s` (**`1.063×`**) | **`+0.014 s`** | **`-1.151 s`** | **`16.82 kHz`**（首次突破 `< 6.0 s` Host 大关！） |
| **Linux** | `7.669 s` | **`7.454 s`** | **`1.034×` (`8/8`, `-0.257 s`)** | `7.580 s -> 7.350 s` (**`1.034×`**) | `6.841 s -> 6.592 s` (**`1.041×`**) | **`+0.012 s`** | **`-1.558 s`** | **`13.61 kHz`** |

### 4.3 `D12 -> E2b` 分区级关键路径削峰与空谷填平明细（Linux 8 组中位数）

| 分区角色 | 分区号 | `D12` `eval_s` | **`E2b` `eval_s`** | 实测变化 $\Delta$ | 物理机制解释 |
|---|---|---:|---:|---:|---|
| **原 `#1` 慢核** | **`P17`** | `5.250 s` | **`4.893 s`** | **`-0.358 s` (`-6.8%`)** | 共享组合锥凝聚弹射消除 `19,092` 静态单位冗余副本 |
| **原 `#2` 慢核** | **`P08`** | `4.723 s` | **`3.563 s`** | **`-1.160 s` (`-24.6%`)** | 将 `xs_diff_rat_step`（`2,258` DPI bits）及 `44,554` 外围算子迁往空谷 `P02`，保留 `xs_bpu_step` 同核零新割边 |
| **原 `#4` 慢核** | **`P23`** | `4.418 s` | **`3.575 s`** | **`-0.843 s` (`-19.1%`)** | 凝聚与空谷卸载消除 `60,807` 静态算子 |
| **原 `#5` 慢核** | **`P20`** | `4.361 s` | **`4.208 s`** | **`-0.153 s` (`-3.5%`)** | 共享锥凝聚消除 `45,588` 静态算子 |
| **次热核** | **`P15`** | `3.496 s` | **`2.323 s`** | **`-1.173 s` (`-33.6%`)** | 共享锥凝聚回流消除跨核重复求值 |
| **受保护重核** | **`P06`** | `4.121 s` | **`4.149 s`** | **`+0.028 s`** | 无门控下界 `0.55 * hgr_axis0` 精准保护 `P06` 零误卸载（对比 `E2` `+0.893 s`） |
| **承接空谷核** | `P13 / P02 / P03 / P18` | `0.88 / 1.96 / 1.48 / 2.65 s` | `1.25 / 2.58 / 1.68 / 2.96 s` | `+0.20 ~ +0.63 s` | 安全吸收热核卸载工作量，全部远低于前沿水位线（`4.89 s`） |

至此，全芯片 32 个分区的求值时间被压平至极其均衡的 `4.15~4.89 s` 多核高原，同时**32 核累计求值总功 `part_sum` 反而净减 `1.15~1.56 s`**（证明提速不仅来自负载均衡搬移，更直接来自 91 次跨核重复组合锥的物理消除）。

---

## 5. 去魔数化消融实验：`E2b -> E2c` 三路线实测验证与因果诊断

针对 `E2b` 中三处手工常数（`- 3.0 * nonBankSinks`、`0.55 * dilutedHgr[0]`、`0.82` / `topHot=8` / `valleyPool=7`），我们在同一冻结 `D12` 起点上构造了完全移除上述常数的新实验臂 **`E2c`**（`compile_s = 77.2 s`, `link_s = 3.8 s`, `emu = 95b4638dda85`，100% 通过 `serial` 与 `atomic32` 的 `35,064` 条 `PERF` 校验及 `node030` 三负载各 `99,999` 条 DiffTest 轨迹校验），并在 `node030` 上完成 `D12` vs `E2b` vs `E2c` 三臂 6 组 Williams 均衡拉丁方成对实测（54 样本，`6/6` 全 `2MB` 代码大页，见 [samples-e2c.csv](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/build/dir2-postcut-refinement-20261202/samples-e2c.csv) 与 [timing-summary-e2c.json](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/build/dir2-postcut-refinement-20261202/timing-summary-e2c.json)）：

### 5.1 三条去魔数路线的逐项检验发现

1. **路线 1（导出端剥离受门控 `stateWrite`，删除 `3.0`）—— 100% 等价且零副作用**：
   - 在 [postcut_export.hpp](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/tools/grhsim32/postcut_export.hpp#L1395-L1401) 中仅将组合算子（`!stateWrite(kind)`）计入 `staticFull` 与 `rawWork` 后，冷阵列核 `P13` 的 `staticFull` 自动从 `174,066` 降至 `129,709`（`-44,357`，与原 `3.0 * (15,105 - 64) = 45,123` 精确对应），彻底消除了消费端手写 `3.0` 常数。
2. **路线 2（消除 `0.55`）—— 揭示“门级线翻转率衰减”与“超节点整块调度”的尺度差异**：
   - **纯门级源头下界尝试**：在 `PreScheduleSparsity` 中精确识别全芯片 `87,301` 个无门控全掩码寄存器（`en == 1`、全 1 常量 `mask` 且递归无 `kMux / kOr-kAnd` 自保持回路）并将 `stateTau` 下界钉在默认先验 `0.35`，发现门级 `valTau` 经过 `P06` 内部 2~3 层 `kAnd / kLogicAnd` 后仍衰减至 `0.06`（使 `P06` 排第 `24/30` 名），因为 C++ 后端按粗粒度超节点（均值 28 算子、最大 2,906 算子）整块顺序执行，不会在超节点内部按单线 `0.06` 跳过指令。
   - **Phase-0 `1:1` 无系数超节点下界（`e0 = max(e0_dedup, 1.0 * dilutedHgr[0])`）**：将 `dilutedHgr[0]` 放回其所属的 `Phase 0` 作 `1:1` 算子下界（完全移除 `0.55` 系数）后，盲测 Pearson 跃升至 **`+0.657 ~ +0.690`**（精确将 `P17` 排第 1、`P13` 排第 30、`P06` 排第 20）；但它同时把 `dilutedHgr[0] = 83.4k` 的真山谷 `P03/P26/P12/P25` 抬高了 `+38k` 挤出山谷池，反而使 `dilutedHgr[0]` 仅 `66.0k`（但 `bundled_recv = 2,772` 全芯片第 3 高）的中游核 **`P27`（实测 `3.79 s`）** 暴露在山谷第 3 位。
3. **路线 3（用均值与四分位数 + `mean + 1*sigma` 替代 `0.82 / topHot=8 / valleyPool=7`）—— 凝聚删锥与通信缩减更强，但暴露单山谷代码量过载**：
   - 令 `isHot = (load > curMean)`、`isValley` 取下四分位数 `<= Q1`、目标上限取 `initMean + initStd` 后，`E2c` 仅用 `14.45 s` 完成 **`105` 次共享锥凝聚**，跨核捆绑通信字降至 **`41,936`（`-1,115` words，缩减幅度为 `E2b` 的 7.4 倍）**，32 核累计求值 `part_sum` 降至全场最低；
   - 但因缺少单核静态代码量上限，被低估的 `P27` 单核承接了 `225` 个原子（`static_full +57,001`，从 `146.8k` 推高至超过全芯片中位数 `189.0k` 的 `203.8k`），实测从 `3.785 s` 升至 **`4.894 s`（`+1.109 s`）**，在全部 `18/18` 组采样中成为唯一新慢核（`slow = [27, 27, 27, 27, 27, 27]`）。

### 5.2 `node030` 三臂同场成对实测对比（`D12` vs `E2b` vs `E2c`，54 样本中位数）

| 负载 | `D12` Wall / `eval` / `sum` | **`E2b` Wall / `eval` / `sum`** | `E2c` Wall / `eval` / `sum` | `D12 / E2b` 成对提速 | `D12 / E2c` 成对提速 | 关键分区对比（Linux：`P17` / `P24` / `P06` / **`P27`**） |
|---|---:|---:|---:|---|---|---|
| **CoreMark** | `6.785 s` / `6.055 s` / `83.33 s` | **`6.424 s` / `5.681 s`** / `81.98 s` | `6.700 s` / `5.945 s` / **`81.68 s`** | **`1.053×` (`6/6`)** | `1.009×` (`5/6`) | — |
| **Microbench** | `6.335 s` / `5.678 s` / `75.80 s` | **`6.023 s` / `5.359 s`** / `74.57 s` | `6.271 s` / `5.605 s` / **`74.39 s`** | **`1.052×` (`6/6`)** | `1.008×` (`6/6`) | — |
| **Linux** | `7.668 s` / `6.841 s` / `100.06 s` | **`7.337 s` / `6.503 s`** / `98.20 s` | `7.646 s` / `6.817 s` / **`98.00 s`** | **`1.041×` (`6/6`)** | `0.997×` (`2/6`) | `P17`: `5.25 -> 4.84 ->` **`4.71 s`**；`P24`: `4.57 -> 4.50 ->` **`4.39 s`**；`P06`: `4.12 -> 4.14 ->` **`4.07 s`**；唯独 **`P27`: `3.79 -> 4.27 -> 4.89 s`** |

> **消融结论（`E2c`）**：`E2c` 实测证明 `3.0` 可在导出端无损根除，内生统计量在原热核削峰（`P17 -0.54 s`、`P24 -0.18 s`、`P23 -0.91 s`）、`P06` 保护（`4.07 s`）、`global_update` 零退化（`+0.000~0.010 s`）及 32 核总功缩减上甚至全面超越 `E2b`；唯独因 `1.0 * dilutedHgr[0]` 挤压了高 `ax0` 空谷并漏计 `P27` 的捆绑接收开销，使 `P27` 单核静态体积突破全核中位数成为新顶峰。

### 5.3 补齐捆绑端口原语计数与中位数代码上限后的零魔数闭环：`E2d`（`D12` vs `E2b` vs `E2d`，54 样本）

针对 `E2c` 暴露出的唯一单核过冲口（`P27`），我们在 [postcut_model.hpp](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/tools/grhsim32/postcut_model.hpp#L464-L505) 与 [postcut_refine.cpp](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/tools/grhsim32/postcut_refine.cpp#L110-L128) 中进一步消除了剩余浮点经验权重（`betaBank = 1.2`、`recvWordCost = 1.8`），补齐两项**完全零魔数**的结构项构造 **`E2d`**（`refine = 15.20 s`, `compile_s = 79.4 s`, `link_s = 3.9 s`, `emu = acbbcba0f7bf`，全量通过 `35,064` 条 `PERF` 与三负载各 `99,999` 条 DiffTest 轨迹校验）：
1. **捆绑端口 `O(1)` 增量追踪与代码生成原语整数计费**：按 `estimateOpUnits` 同一整数原语表计入实际生成的 C++ 端口操作——每个 `Bank` 计数器累加行计 `kAdd(1) + stateWrite(3) = 4` ops；Phase 0 发送端计 `1 * unbundledSentWords + 4 * bundledSentWords`（`kNe(1) + stateWrite(3)`）；Phase 1 接收端计 `1 * unbundledRecvWords + 5 * bundledRecvWords`（`kXor(1) + load(1) + stateWrite(3)`）。零轨迹盲测相关性跃升至**全项目最高纪录**：**Spearman `+0.677`（CM）/ `+0.729`（MB）/ `+0.684`（LX），Pearson `+0.718 / +0.741 / +0.723`**！
2. **中位数端口度与中位数代码体积山谷护栏**：非合并山谷池要求同时满足 `combined <= Q1` 且 `bundledSent + bundledRecv <= 初始普通核中位数`（自动排除通信枢纽 `P27`），且非合并迁谷后目标核 `staticFull <= 初始普通核中位数（189,024）`、捆绑通信总字数单调不增（`43,051 -> 42,144`，净减 `-907` words）。审计确认 **`P27` 迁入原子数从 `225` 精确归零（`+0` 算子）**，所有卸载负载 100% 落入 `< 2.7 s` 的真山谷核。

`node030` 三臂 6 组 Williams 均衡拉丁方成对实测结果（见 [samples-e2d.csv](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/build/dir2-postcut-refinement-20261202/samples-e2d.csv) 与 [timing-summary-e2d.json](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/build/dir2-postcut-refinement-20261202/timing-summary-e2d.json)）：

| 负载 | `D12` Host / `maxW` | **`E2b` Host / `maxW`** | **`E2d`（零魔数闭环）Host / `maxW`** | **`D12 / E2d` 成对提速（胜场）** | `E2b` vs `E2d` 关键分区对比（Linux） |
|---|---:|---:|---:|---|---|
| **CoreMark** | `6.681 s` / `4.224 s` | **`6.314 s`** / `3.926 s` | `6.494 s` / **`3.917 s`（全场最低）** | **`1.028×` (`6/6` 全胜, `-0.180 s`)** | — |
| **Microbench** | `6.223 s` / `3.785 s` | **`5.984 s`** / `3.633 s` | `6.062 s` / **`3.499 s`（全场最低）** | **`1.022×` (`6/6` 全胜, `-0.133 s`)** | — |
| **Linux** | `7.539 s` / `5.241 s` | **`7.339 s`** / `4.881 s` | **`7.342 s`** / **`4.768 s`（全场最低）** | **`1.028×` (`6/6` 全胜, `-0.182 s`)** | **`P27`: `3.735 s`（封死过冲，比 `E2b` 快 `-0.625 s`）**；**`P17`: `4.768 s`**（比 `E2b` 快 `-0.112 s`）；`P24 / P30 / P06` 全线快于 `E2b`；仅 `P08`（`4.067 s` vs `E2b` `3.570 s`）因 `atom 78720` 受单步捆绑字与 `P02` 中位数上限拦截留守 `P08`，解释了 CoreMark/Microbench 上 `0.08~0.17 s` 的周期级 `barrier_slack` 尾差 |

> **去魔数闭环总结（`E2d`）**：`E2d` 在彻底清除 `3.0 / 0.55 / 0.82 / 1.2 / 1.8 / topHot=8 / valleyPool=7` 全部手工魔数后，对 `D12` 取得 **`18/18`（100%）配对全胜**，在 Linux 上与 `E2b` 几乎完全打平（`7.342 s` vs `7.339 s`），并在全部三个负载上创下低单核峰值 `max_worker_eval`（`3.917 s / 3.499 s / 4.768 s`）与最高静态盲测相关性（`r = 0.72~0.74`）。

### 5.4 攻克 `P08` 最后 `0.5 s`（`xs_diff_rat_step`）与双收益叠加：`E2e -> E2f`

为进一步吃下 `E2d` 中留守 `P08` 的有状态 DPI 原子 `atom 78720`（`xs_diff_rat_step`，`2,258` DPI bits，实测约 `0.43~0.49 s`）并保持**严格零魔数**，我们继续完成了 `E2e -> E2f` 两步闭环剖析与验证：

1. **解除旁观者一票否决与 DPI 合拢搭便车封堵（`E2e`，`emu = 49daa8506c2b`）**：
   - **根因诊断**：在 `E2d` 中，`atom 78720` 迁出 `P08`（削减 `-14,677` Phase-0 DPI 单位）时会使旁观顶峰核 `P30`（`maxCombined = 220,344`）多广播 `22` 根 1-bit 线（`+22` 单位，`+0.01%`），被 `candPs.maxCombined <= curPs.maxCombined + 1e-6` 一票否决；同时，`78720` 与 `P27` 共享一个仅 `705` ops 的下游小组合锥，若按 `demOcc > 0` 赋予非山谷合拢特权，会把 `+27,147` 未共享算子与 `2,258` DPI bits 搭便车塞进 `P27`。
   - **零魔数修正（`E2e`）**：将全局峰值一票否决替换为全局 Schur 凸包络单调不增 `(candPs.env0 + candPs.env1) <= (curPs.env0 + curPs.env1)` 加目标核不越顶；同时根据硬件语义规定**有状态 `kDpicCall`（`sliceDpicBits > 0`）无法跨分区去重，绝不享受非山谷合拢特权**（`isCoalesce = (demOcc > 0) && (sliceDpicBits == 0)`）。
   - **`E2e` 实测与关键发现**（见 [samples-e2e.csv](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/build/dir2-postcut-refinement-20261202/samples-e2e.csv) 与 [timing-summary-e2e.json](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/build/dir2-postcut-refinement-20261202/timing-summary-e2e.json)）：`E2e` 对 `D12` 取得 `18/18` Host 全胜，`P27` 完全受保护（`3.214 s / 2.770 s / 3.726 s`），且 `atom 78720` 确实迁入 `P16`（`P16` 精确上涨 `+0.43~0.49 s` 至 `2.789 s / 2.447 s / 3.334 s`）；但因中位数 `initMedianStatic`（`189,447`）过早卡死了真山谷 `P13 / P02 / P03 / P18`，迫使 `78720` 挤入 `P16` 并将 `P16` 负载推高至 `P08` 之上，反而**挤占了原本 `E2d` 中 `162` 个 RAT/Rename 共享原子向 `P16` 的合拢**（使 `P08` 的 `unbundled_recv_words` 卡在 `15,671` 而非 `E2d` 的 `9,268`，甚至有 `8` 个原子从 `P16` 倒灌回 `P08`），导致两项各约 `0.45 s` 的收益发生互斥抵消（`E2e` Host 中位数 `6.498 s / 6.095 s / 7.400 s`）。

2. **热核禁入与对称四分位容量上界实现双收益叠加（`E2f`，`emu = eb313dc10f0c`）**：
   - 在 [postcut_refine.cpp](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/tools/grhsim32/postcut_refine.cpp#L961-L1200) 中补上两条纯集合/分位数公理：（a）**热核禁入**（`if (isHot[t]) return;`，高于均值或单相前八分位的热核永不接收迁入负载，杜绝向 `P08` 倒灌）；（b）**与下四分位 `Q1` 选谷对称的上四分位 `initQ3Static`（`Q3`）山谷静态容量上界**（同时保留 `isValley` 的 `<= Q1` 与 `bPort <= initMedianBundledPort` 端口护栏）。
   - **静态切分审计**：`atom 78720` 直接从 `P08` 迁入全芯片最空的真山谷 **`P13`（`D12` Linux 仅 `0.884 s`）**，彻底腾出 `P16` 继续承接 RAT/Rename 共享锥合拢！`P08` 迁出 `345` 个原子，`comb` 直降 **`-48,863`**（让出 `max0` 顶峰），`unbundled_recv_words` 同步从 `15,868` 削减至 **`9,908`（`-5,960` words）**；`P27` 几近零变动（`sf +10`），`P17` 与 `P06` 分别削减 `-25,704` 与 `-22,879` `static_full`。
   - **`node030` 三臂同场成对实测（`D12` vs `E2b` vs `E2f`，54 样本，`6/6` 全 `2MB` 代码大页）**（见 [samples-e2f.csv](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/build/dir2-postcut-refinement-20261202/samples-e2f.csv) 与 [timing-summary-e2f.json](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/build/dir2-postcut-refinement-20261202/timing-summary-e2f.json)）：

| 负载 | `D12` Host / `maxW` / `P08` | `E2b`（含魔数参考）Host / `maxW` / `P08` | **`E2f`（完全零魔数）Host / `maxW` / `P08`** | **`D12 / E2f` 成对提速（较 `E2d` 增益）** | `E2f` 关键分区实测亮点 |
|---|---:|---:|---:|---|---|
| **CoreMark** | `6.688 s` / `4.233 s` / `4.221 s` | `6.330 s` / `3.955 s` / `3.162 s` | **`6.395 s`** / **`3.844 s`（新纪录）** / **`3.328 s`** | **`1.048×` (`6/6` 全胜, `-0.307 s`，提速较 `E2d` 扩大 `+71%`)** | `P08` 较 `D12` 暴降 **`-0.893 s`**（较 `E2d` 再降 `-0.326 s`，跌出前 6）；`E2f` 在 `2/6` 组正面击败 `E2b`，与 `E2b` 仅差 `0.7%` |
| **Microbench** | `6.249 s` / `3.813 s` / `3.807 s` | `5.920 s` / `3.521 s` / `2.910 s` | **`6.019 s`** / **`3.501 s`（最低）** / **`3.052 s`** | **`1.042×` (`6/6` 全胜, `-0.251 s`，提速较 `E2d` 扩大 `+90%`)** | `P08` 较 `D12` 降 **`-0.755 s`**（较 `E2d` 再降 `-0.338 s`）；`P13` 承接 `78720` 后仅 `1.505 s` |
| **Linux** | `7.627 s` / `5.242 s` / `4.731 s` | `7.277 s` / `4.885 s` / `3.578 s` | **`7.321 s`** / **`4.783 s`（最低）** / **`3.726 s`** | **`1.044×` (`6/6` 全胜, `-0.324 s`，提速较 `E2d` 扩大 `+58%`)** | `P08` 较 `D12` 暴降 **`-1.005 s`**（跌出前 6）；`P27` 稳守 **`3.788 s`**（比 `E2b` 快 `-0.511 s`）；`P13` 仅 `1.835 s`；与 `E2b` 达 `99.3%` 同级水平 |

---

## 6. 结论、代码产物清单与后续演进建议

### 6.1 关键代码与实验产物索引
- **分图后二进制模型与无截断提取器**：[postcut_model.hpp](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/tools/grhsim32/postcut_model.hpp)、[postcut_export.hpp](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/tools/grhsim32/postcut_export.hpp)、[fine_state_probe.cpp](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/tools/grhsim32/fine_state_probe.cpp)
- **原生 C++ 选种器与微秒级可逆局部削峰器**：[postcut_refine.cpp](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/tools/grhsim32/postcut_refine.cpp)
- **流水线集成与 SHA-256 `.o` 内容寻址编译缓存**：[grhsim32.py](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/scripts/grhsim32.py)、[test_grhsim32.py](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/scripts/test_grhsim32.py)（`ctest` 2/2 与 `unittest` 27/27 全部通过）
- **最优实验臂与 `node030` 实测证据**：
  - **推荐零魔数主力产物 `E2f`**：[arms/E2f](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/build/dir2-postcut-refinement-20261202/arms/E2f)（`emu = eb313dc10f0c...`，完全零魔数，对 `D12` 取得 `18/18` 全胜与 `1.042×~1.048×` 稳定提速，三负载全线创最低 `max_worker_eval` 且将 `P08` 压下 `-0.76~-1.01 s`）；含魔数参考上限 **`E2b`**：[arms/E2b](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/build/dir2-postcut-refinement-20261202/arms/E2b)（`emu = 75aba72f87105a8e...`）；早期演进对照 [arms/E2c](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/build/dir2-postcut-refinement-20261202/arms/E2c)、[arms/E2d](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/build/dir2-postcut-refinement-20261202/arms/E2d)、[arms/E2e](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/build/dir2-postcut-refinement-20261202/arms/E2e)
  - 构建与 `PERF` 校验汇总：[dir2-build-summary.json](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/build/dir2-postcut-refinement-20261202/dir2-build-summary.json)
  - `node030` 原始样本与成对统计：[samples.csv](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/build/dir2-postcut-refinement-20261202/samples.csv)、[timing-summary.json](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/build/dir2-postcut-refinement-20261202/timing-summary.json)、[samples-e2b.csv](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/build/dir2-postcut-refinement-20261202/samples-e2b.csv)、[timing-summary-e2b.json](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/build/dir2-postcut-refinement-20261202/timing-summary-e2b.json)、[samples-e2c.csv](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/build/dir2-postcut-refinement-20261202/samples-e2c.csv)、[timing-summary-e2c.json](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/build/dir2-postcut-refinement-20261202/timing-summary-e2c.json)、[samples-e2d.csv](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/build/dir2-postcut-refinement-20261202/samples-e2d.csv)、[timing-summary-e2d.json](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/build/dir2-postcut-refinement-20261202/timing-summary-e2d.json)、[samples-e2e.csv](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/build/dir2-postcut-refinement-20261202/samples-e2e.csv)、[timing-summary-e2e.json](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/build/dir2-postcut-refinement-20261202/timing-summary-e2e.json)、[samples-e2f.csv](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/build/dir2-postcut-refinement-20261202/samples-e2f.csv)、[timing-summary-e2f.json](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/build/dir2-postcut-refinement-20261202/timing-summary-e2f.json)

### 6.2 下一步自然方向
在零魔数 `E2f` 将单核 `max_worker_eval` 进一步压低至 **`3.501 s`（Microbench）/ `3.844 s`（CoreMark）/ `4.783 s`（Linux）** 并把 `P08` 彻底削出慢核前列后，观察 [timing-summary-e2f.json](file:///nfs/home/tanghaojin/wolvrix-SimpleTES-workspace-5/wolvrix-playground-model/build/dir2-postcut-refinement-20261202/timing-summary-e2f.json) 可见当前主矛盾已完全集中在 **`barrier_slack = part_eval - max_worker_eval`（高达 `1.80 ~ 1.92 s`，占 `part_eval` 的 `27%~35%`！）**：
- 这意味着虽然 32 核在 100k 周期上的累计平均时间已高度均衡，但**逐周期瞬态慢核漂移**（某几拍前端取指/译码集中爆发使 `P17/P30` 领跑，另几拍后端发射/访存爆发使 `P24/P06/P20` 领跑）在每半步全屏障同步下仍产生显著的周期级瞬态长尾；
- 后续最具潜力的两个正交切入点是：（1）针对 `P17 / P30 / P04` 中仍重复实例化的 `DecodeStage`（8 路 `DecodeUnit` 纯无状态 32-bit 指令 -> 微操作查表）做紧凑查表/高层 C 模型收口（同时削去 `P17/P30` 顶峰与 `.text` 体积）；（2）分区内求值生成器的指令级轻量化（如 `eval_with_input_changes` 入口处宽端口 XOR 掩码分发精简与热超节点内联布局）。
