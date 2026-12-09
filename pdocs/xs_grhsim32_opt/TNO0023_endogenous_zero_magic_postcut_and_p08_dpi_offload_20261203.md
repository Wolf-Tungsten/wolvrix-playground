# TNO0023：后切物化代价去魔数化闭环与 `P08` 有状态 DPI 分流（`E2c -> E2d -> E2e -> E2f`）

本篇承接 [`TNO0022`](./TNO0022_postcut_materialized_seed_and_local_refinement_20261202.md) 的 `E2b` 实验，在完全保留分图后编译前单遍架构（`< 20 s` 静态求解 + `.o` 内容寻址缓存）的前提下，系统清除后切模型中的全部经验常数，建立纯内生统计与代码原语计费的零魔数基线 **`E2f`**（随档样本见 [TNO0023_e2f_samples.csv](./data/TNO0023_e2f_samples.csv)，后续全片逐半步诊断见 [`TNO0024`](./TNO0024_post_e2f_bottleneck_audit_and_p012_roadmap_20261203.md)）。

## 1. 去魔数化消融实验：`E2b -> E2c` 三路线实测验证与因果诊断

针对 `E2b` 中三处手工常数（`- 3.0 * nonBankSinks`、`0.55 * dilutedHgr[0]`、`0.82` / `topHot=8` / `valleyPool=7`），我们在同一冻结 `D12` 起点上构造了完全移除上述常数的新实验臂 **`E2c`**（`compile_s = 77.2 s`, `link_s = 3.8 s`, `emu = 95b4638dda85`，100% 通过 `serial` 与 `atomic32` 的 `35,064` 条 `PERF` 校验及 `node030` 三负载各 `99,999` 条 DiffTest 轨迹校验），并在 `node030` 上完成 `D12` vs `E2b` vs `E2c` 三臂 6 组 Williams 均衡拉丁方成对实测（54 样本，`6/6` 全 `2MB` 代码大页，见 [samples-e2c.csv](../../build/dir2-postcut-refinement-20261202/samples-e2c.csv) 与 [timing-summary-e2c.json](../../build/dir2-postcut-refinement-20261202/timing-summary-e2c.json)）：

### 1.1 三条去魔数路线的逐项检验发现

1. **路线 1（导出端剥离受门控 `stateWrite`，删除 `3.0`）—— 100% 等价且零副作用**：
   - 在 [postcut_export.hpp](../../tools/grhsim32/postcut_export.hpp#L1395-L1401) 中仅将组合算子（`!stateWrite(kind)`）计入 `staticFull` 与 `rawWork` 后，冷阵列核 `P13` 的 `staticFull` 自动从 `174,066` 降至 `129,709`（`-44,357`，与原 `3.0 * (15,105 - 64) = 45,123` 精确对应），彻底消除了消费端手写 `3.0` 常数。
2. **路线 2（消除 `0.55`）—— 揭示“门级线翻转率衰减”与“超节点整块调度”的尺度差异**：
   - **纯门级源头下界尝试**：在 `PreScheduleSparsity` 中精确识别全芯片 `87,301` 个无门控全掩码寄存器（`en == 1`、全 1 常量 `mask` 且递归无 `kMux / kOr-kAnd` 自保持回路）并将 `stateTau` 下界钉在默认先验 `0.35`，发现门级 `valTau` 经过 `P06` 内部 2~3 层 `kAnd / kLogicAnd` 后仍衰减至 `0.06`（使 `P06` 排第 `24/30` 名），因为 C++ 后端按粗粒度超节点（均值 28 算子、最大 2,906 算子）整块顺序执行，不会在超节点内部按单线 `0.06` 跳过指令。
   - **Phase-0 `1:1` 无系数超节点下界（`e0 = max(e0_dedup, 1.0 * dilutedHgr[0])`）**：将 `dilutedHgr[0]` 放回其所属的 `Phase 0` 作 `1:1` 算子下界（完全移除 `0.55` 系数）后，盲测 Pearson 跃升至 **`+0.657 ~ +0.690`**（精确将 `P17` 排第 1、`P13` 排第 30、`P06` 排第 20）；但它同时把 `dilutedHgr[0] = 83.4k` 的真山谷 `P03/P26/P12/P25` 抬高了 `+38k` 挤出山谷池，反而使 `dilutedHgr[0]` 仅 `66.0k`（但 `bundled_recv = 2,772` 全芯片第 3 高）的中游核 **`P27`（实测 `3.79 s`）** 暴露在山谷第 3 位。
3. **路线 3（用均值与四分位数 + `mean + 1*sigma` 替代 `0.82 / topHot=8 / valleyPool=7`）—— 凝聚删锥与通信缩减更强，但暴露单山谷代码量过载**：
   - 令 `isHot = (load > curMean)`、`isValley` 取下四分位数 `<= Q1`、目标上限取 `initMean + initStd` 后，`E2c` 仅用 `14.45 s` 完成 **`105` 次共享锥凝聚**，跨核捆绑通信字降至 **`41,936`（`-1,115` words，缩减幅度为 `E2b` 的 7.4 倍）**，32 核累计求值 `part_sum` 降至全场最低；
   - 但因缺少单核静态代码量上限，被低估的 `P27` 单核承接了 `225` 个原子（`static_full +57,001`，从 `146.8k` 推高至超过全芯片中位数 `189.0k` 的 `203.8k`），实测从 `3.785 s` 升至 **`4.894 s`（`+1.109 s`）**，在全部 `18/18` 组采样中成为唯一新慢核（`slow = [27, 27, 27, 27, 27, 27]`）。

### 1.2 `node030` 三臂同场成对实测对比（`D12` vs `E2b` vs `E2c`，54 样本中位数）

| 负载 | `D12` Wall / `eval` / `sum` | **`E2b` Wall / `eval` / `sum`** | `E2c` Wall / `eval` / `sum` | `D12 / E2b` 成对提速 | `D12 / E2c` 成对提速 | 关键分区对比（Linux：`P17` / `P24` / `P06` / **`P27`**） |
|---|---:|---:|---:|---|---|---|
| **CoreMark** | `6.785 s` / `6.055 s` / `83.33 s` | **`6.424 s` / `5.681 s`** / `81.98 s` | `6.700 s` / `5.945 s` / **`81.68 s`** | **`1.053×` (`6/6`)** | `1.009×` (`5/6`) | — |
| **Microbench** | `6.335 s` / `5.678 s` / `75.80 s` | **`6.023 s` / `5.359 s`** / `74.57 s` | `6.271 s` / `5.605 s` / **`74.39 s`** | **`1.052×` (`6/6`)** | `1.008×` (`6/6`) | — |
| **Linux** | `7.668 s` / `6.841 s` / `100.06 s` | **`7.337 s` / `6.503 s`** / `98.20 s` | `7.646 s` / `6.817 s` / **`98.00 s`** | **`1.041×` (`6/6`)** | `0.997×` (`2/6`) | `P17`: `5.25 -> 4.84 ->` **`4.71 s`**；`P24`: `4.57 -> 4.50 ->` **`4.39 s`**；`P06`: `4.12 -> 4.14 ->` **`4.07 s`**；唯独 **`P27`: `3.79 -> 4.27 -> 4.89 s`** |

> **消融结论（`E2c`）**：`E2c` 实测证明 `3.0` 可在导出端无损根除，内生统计量在原热核削峰（`P17 -0.54 s`、`P24 -0.18 s`、`P23 -0.91 s`）、`P06` 保护（`4.07 s`）、`global_update` 零退化（`+0.000~0.010 s`）及 32 核总功缩减上甚至全面超越 `E2b`；唯独因 `1.0 * dilutedHgr[0]` 挤压了高 `ax0` 空谷并漏计 `P27` 的捆绑接收开销，使 `P27` 单核静态体积突破全核中位数成为新顶峰。

### 1.3 补齐捆绑端口原语计数与中位数代码上限后的零魔数闭环：`E2d`（`D12` vs `E2b` vs `E2d`，54 样本）

针对 `E2c` 暴露出的唯一单核过冲口（`P27`），我们在 [postcut_model.hpp](../../tools/grhsim32/postcut_model.hpp#L464-L505) 与 [postcut_refine.cpp](../../tools/grhsim32/postcut_refine.cpp#L110-L128) 中进一步消除了剩余浮点经验权重（`betaBank = 1.2`、`recvWordCost = 1.8`），补齐两项**完全零魔数**的结构项构造 **`E2d`**（`refine = 15.20 s`, `compile_s = 79.4 s`, `link_s = 3.9 s`, `emu = acbbcba0f7bf`，全量通过 `35,064` 条 `PERF` 与三负载各 `99,999` 条 DiffTest 轨迹校验）：
1. **捆绑端口 `O(1)` 增量追踪与代码生成原语整数计费**：按 `estimateOpUnits` 同一整数原语表计入实际生成的 C++ 端口操作——每个 `Bank` 计数器累加行计 `kAdd(1) + stateWrite(3) = 4` ops；Phase 0 发送端计 `1 * unbundledSentWords + 4 * bundledSentWords`（`kNe(1) + stateWrite(3)`）；Phase 1 接收端计 `1 * unbundledRecvWords + 5 * bundledRecvWords`（`kXor(1) + load(1) + stateWrite(3)`）。零轨迹盲测相关性跃升至**全项目最高纪录**：**Spearman `+0.677`（CM）/ `+0.729`（MB）/ `+0.684`（LX），Pearson `+0.718 / +0.741 / +0.723`**！
2. **中位数端口度与中位数代码体积山谷护栏**：非合并山谷池要求同时满足 `combined <= Q1` 且 `bundledSent + bundledRecv <= 初始普通核中位数`（自动排除通信枢纽 `P27`），且非合并迁谷后目标核 `staticFull <= 初始普通核中位数（189,024）`、捆绑通信总字数单调不增（`43,051 -> 42,144`，净减 `-907` words）。审计确认 **`P27` 迁入原子数从 `225` 精确归零（`+0` 算子）**，所有卸载负载 100% 落入 `< 2.7 s` 的真山谷核。

`node030` 三臂 6 组 Williams 均衡拉丁方成对实测结果（见 [samples-e2d.csv](../../build/dir2-postcut-refinement-20261202/samples-e2d.csv) 与 [timing-summary-e2d.json](../../build/dir2-postcut-refinement-20261202/timing-summary-e2d.json)）：

| 负载 | `D12` Host / `maxW` | **`E2b` Host / `maxW`** | **`E2d`（零魔数闭环）Host / `maxW`** | **`D12 / E2d` 成对提速（胜场）** | `E2b` vs `E2d` 关键分区对比（Linux） |
|---|---:|---:|---:|---|---|
| **CoreMark** | `6.681 s` / `4.224 s` | **`6.314 s`** / `3.926 s` | `6.494 s` / **`3.917 s`（全场最低）** | **`1.028×` (`6/6` 全胜, `-0.180 s`)** | — |
| **Microbench** | `6.223 s` / `3.785 s` | **`5.984 s`** / `3.633 s` | `6.062 s` / **`3.499 s`（全场最低）** | **`1.022×` (`6/6` 全胜, `-0.133 s`)** | — |
| **Linux** | `7.539 s` / `5.241 s` | **`7.339 s`** / `4.881 s` | **`7.342 s`** / **`4.768 s`（全场最低）** | **`1.028×` (`6/6` 全胜, `-0.182 s`)** | **`P27`: `3.735 s`（封死过冲，比 `E2b` 快 `-0.625 s`）**；**`P17`: `4.768 s`**（比 `E2b` 快 `-0.112 s`）；`P24 / P30 / P06` 全线快于 `E2b`；仅 `P08`（`4.067 s` vs `E2b` `3.570 s`）因 `atom 78720` 受单步捆绑字与 `P02` 中位数上限拦截留守 `P08`，解释了 CoreMark/Microbench 上 `0.08~0.17 s` 的周期级 `barrier_slack` 尾差 |

> **去魔数闭环总结（`E2d`）**：`E2d` 在彻底清除 `3.0 / 0.55 / 0.82 / 1.2 / 1.8 / topHot=8 / valleyPool=7` 全部手工魔数后，对 `D12` 取得 **`18/18`（100%）配对全胜**，在 Linux 上与 `E2b` 几乎完全打平（`7.342 s` vs `7.339 s`），并在全部三个负载上创下低单核峰值 `max_worker_eval`（`3.917 s / 3.499 s / 4.768 s`）与最高静态盲测相关性（`r = 0.72~0.74`）。

### 1.4 攻克 `P08` 最后 `0.5 s`（`xs_diff_rat_step`）与双收益叠加：`E2e -> E2f`

为进一步吃下 `E2d` 中留守 `P08` 的有状态 DPI 原子 `atom 78720`（`xs_diff_rat_step`，`2,258` DPI bits，实测约 `0.43~0.49 s`）并保持**严格零魔数**，我们继续完成了 `E2e -> E2f` 两步闭环剖析与验证：

1. **解除旁观者一票否决与 DPI 合拢搭便车封堵（`E2e`，`emu = 49daa8506c2b`）**：
   - **根因诊断**：在 `E2d` 中，`atom 78720` 迁出 `P08`（削减 `-14,677` Phase-0 DPI 单位）时会使旁观顶峰核 `P30`（`maxCombined = 220,344`）多广播 `22` 根 1-bit 线（`+22` 单位，`+0.01%`），被 `candPs.maxCombined <= curPs.maxCombined + 1e-6` 一票否决；同时，`78720` 与 `P27` 共享一个仅 `705` ops 的下游小组合锥，若按 `demOcc > 0` 赋予非山谷合拢特权，会把 `+27,147` 未共享算子与 `2,258` DPI bits 搭便车塞进 `P27`。
   - **零魔数修正（`E2e`）**：将全局峰值一票否决替换为全局 Schur 凸包络单调不增 `(candPs.env0 + candPs.env1) <= (curPs.env0 + curPs.env1)` 加目标核不越顶；同时根据硬件语义规定**有状态 `kDpicCall`（`sliceDpicBits > 0`）无法跨分区去重，绝不享受非山谷合拢特权**（`isCoalesce = (demOcc > 0) && (sliceDpicBits == 0)`）。
   - **`E2e` 实测与关键发现**（见 [samples-e2e.csv](../../build/dir2-postcut-refinement-20261202/samples-e2e.csv) 与 [timing-summary-e2e.json](../../build/dir2-postcut-refinement-20261202/timing-summary-e2e.json)）：`E2e` 对 `D12` 取得 `18/18` Host 全胜，`P27` 完全受保护（`3.214 s / 2.770 s / 3.726 s`），且 `atom 78720` 确实迁入 `P16`（`P16` 精确上涨 `+0.43~0.49 s` 至 `2.789 s / 2.447 s / 3.334 s`）；但因中位数 `initMedianStatic`（`189,447`）过早卡死了真山谷 `P13 / P02 / P03 / P18`，迫使 `78720` 挤入 `P16` 并将 `P16` 负载推高至 `P08` 之上，反而**挤占了原本 `E2d` 中 `162` 个 RAT/Rename 共享原子向 `P16` 的合拢**（使 `P08` 的 `unbundled_recv_words` 卡在 `15,671` 而非 `E2d` 的 `9,268`，甚至有 `8` 个原子从 `P16` 倒灌回 `P08`），导致两项各约 `0.45 s` 的收益发生互斥抵消（`E2e` Host 中位数 `6.498 s / 6.095 s / 7.400 s`）。

2. **热核禁入与对称四分位容量上界实现双收益叠加（`E2f`，`emu = eb313dc10f0c`）**：
   - 在 [postcut_refine.cpp](../../tools/grhsim32/postcut_refine.cpp#L961-L1200) 中补上两条纯集合/分位数公理：（a）**热核禁入**（`if (isHot[t]) return;`，高于均值或单相前八分位的热核永不接收迁入负载，杜绝向 `P08` 倒灌）；（b）**与下四分位 `Q1` 选谷对称的上四分位 `initQ3Static`（`Q3`）山谷静态容量上界**（同时保留 `isValley` 的 `<= Q1` 与 `bPort <= initMedianBundledPort` 端口护栏）。
   - **静态切分审计**：`atom 78720` 直接从 `P08` 迁入全芯片最空的真山谷 **`P13`（`D12` Linux 仅 `0.884 s`）**，彻底腾出 `P16` 继续承接 RAT/Rename 共享锥合拢！`P08` 迁出 `345` 个原子，`comb` 直降 **`-48,863`**（让出 `max0` 顶峰），`unbundled_recv_words` 同步从 `15,868` 削减至 **`9,908`（`-5,960` words）**；`P27` 几近零变动（`sf +10`），`P17` 与 `P06` 分别削减 `-25,704` 与 `-22,879` `static_full`。
   - **`node030` 三臂同场成对实测（`D12` vs `E2b` vs `E2f`，54 样本，`6/6` 全 `2MB` 代码大页）**（见 [samples-e2f.csv](../../build/dir2-postcut-refinement-20261202/samples-e2f.csv) 与 [timing-summary-e2f.json](../../build/dir2-postcut-refinement-20261202/timing-summary-e2f.json)）：

| 负载 | `D12` Host / `maxW` / `P08` | `E2b`（含魔数参考）Host / `maxW` / `P08` | **`E2f`（完全零魔数）Host / `maxW` / `P08`** | **`D12 / E2f` 成对提速（较 `E2d` 增益）** | `E2f` 关键分区实测亮点 |
|---|---:|---:|---:|---|---|
| **CoreMark** | `6.688 s` / `4.233 s` / `4.221 s` | `6.330 s` / `3.955 s` / `3.162 s` | **`6.395 s`** / **`3.844 s`（新纪录）** / **`3.328 s`** | **`1.048×` (`6/6` 全胜, `-0.307 s`，提速较 `E2d` 扩大 `+71%`)** | `P08` 较 `D12` 暴降 **`-0.893 s`**（较 `E2d` 再降 `-0.326 s`，跌出前 6）；`E2f` 在 `2/6` 组正面击败 `E2b`，与 `E2b` 仅差 `0.7%` |
| **Microbench** | `6.249 s` / `3.813 s` / `3.807 s` | `5.920 s` / `3.521 s` / `2.910 s` | **`6.019 s`** / **`3.501 s`（最低）** / **`3.052 s`** | **`1.042×` (`6/6` 全胜, `-0.251 s`，提速较 `E2d` 扩大 `+90%`)** | `P08` 较 `D12` 降 **`-0.755 s`**（较 `E2d` 再降 `-0.338 s`）；`P13` 承接 `78720` 后仅 `1.505 s` |
| **Linux** | `7.627 s` / `5.242 s` / `4.731 s` | `7.277 s` / `4.885 s` / `3.578 s` | **`7.321 s`** / **`4.783 s`（最低）** / **`3.726 s`** | **`1.044×` (`6/6` 全胜, `-0.324 s`，提速较 `E2d` 扩大 `+58%`)** | `P08` 较 `D12` 暴降 **`-1.005 s`**（跌出前 6）；`P27` 稳守 **`3.788 s`**（比 `E2b` 快 `-0.511 s`）；`P13` 仅 `1.835 s`；与 `E2b` 达 `99.3%` 同级水平 |

---

## 2. 结论、代码产物清单与后续演进建议

### 2.1 关键代码与实验产物索引
- **分图后二进制模型与无截断提取器**：[postcut_model.hpp](../../tools/grhsim32/postcut_model.hpp)、[postcut_export.hpp](../../tools/grhsim32/postcut_export.hpp)、[fine_state_probe.cpp](../../tools/grhsim32/fine_state_probe.cpp)
- **原生 C++ 选种器与微秒级可逆局部削峰器**：[postcut_refine.cpp](../../tools/grhsim32/postcut_refine.cpp)
- **流水线集成与 SHA-256 `.o` 内容寻址编译缓存**：[grhsim32.py](../../scripts/grhsim32.py)、[test_grhsim32.py](../../scripts/test_grhsim32.py)（`ctest` 2/2 与 `unittest` 27/27 全部通过）
- **最优实验臂与 `node030` 实测证据**：
  - **推荐零魔数主力产物 `E2f`**：[arms/E2f](../../build/dir2-postcut-refinement-20261202/arms/E2f)（`emu = eb313dc10f0c...`，完全零魔数，对 `D12` 取得 `18/18` 全胜与 `1.042×~1.048×` 稳定提速，三负载全线创最低 `max_worker_eval` 且将 `P08` 压下 `-0.76~-1.01 s`）；含魔数参考上限 **`E2b`**：[arms/E2b](../../build/dir2-postcut-refinement-20261202/arms/E2b)（`emu = 75aba72f87105a8e...`）；早期演进对照 [arms/E2c](../../build/dir2-postcut-refinement-20261202/arms/E2c)、[arms/E2d](../../build/dir2-postcut-refinement-20261202/arms/E2d)、[arms/E2e](../../build/dir2-postcut-refinement-20261202/arms/E2e)
  - 构建与 `PERF` 校验汇总：[dir2-build-summary.json](../../build/dir2-postcut-refinement-20261202/dir2-build-summary.json)
  - `node030` 原始样本与成对统计：[samples.csv](../../build/dir2-postcut-refinement-20261202/samples.csv)、[timing-summary.json](../../build/dir2-postcut-refinement-20261202/timing-summary.json)、[samples-e2b.csv](../../build/dir2-postcut-refinement-20261202/samples-e2b.csv)、[timing-summary-e2b.json](../../build/dir2-postcut-refinement-20261202/timing-summary-e2b.json)、[samples-e2c.csv](../../build/dir2-postcut-refinement-20261202/samples-e2c.csv)、[timing-summary-e2c.json](../../build/dir2-postcut-refinement-20261202/timing-summary-e2c.json)、[samples-e2d.csv](../../build/dir2-postcut-refinement-20261202/samples-e2d.csv)、[timing-summary-e2d.json](../../build/dir2-postcut-refinement-20261202/timing-summary-e2d.json)、[samples-e2e.csv](../../build/dir2-postcut-refinement-20261202/samples-e2e.csv)、[timing-summary-e2e.json](../../build/dir2-postcut-refinement-20261202/timing-summary-e2e.json)、[samples-e2f.csv](../../build/dir2-postcut-refinement-20261202/samples-e2f.csv)、[timing-summary-e2f.json](../../build/dir2-postcut-refinement-20261202/timing-summary-e2f.json)

### 2.2 下一步自然方向
在零魔数 `E2f` 将单核 `max_worker_eval` 进一步压低至 **`3.501 s`（Microbench）/ `3.844 s`（CoreMark）/ `4.783 s`（Linux）** 并把 `P08` 彻底削出慢核前列后，观察 [timing-summary-e2f.json](../../build/dir2-postcut-refinement-20261202/timing-summary-e2f.json) 可见当前主矛盾已完全集中在 **`barrier_slack = part_eval - max_worker_eval`（高达 `1.80 ~ 1.92 s`，占 `part_eval` 的 `27%~35%`！）**：
- 这意味着虽然 32 核在 100k 周期上的累计平均时间已高度均衡，但**逐周期瞬态慢核漂移**（某几拍前端取指/译码集中爆发使 `P17/P30` 领跑，另几拍后端发射/访存爆发使 `P24/P06/P20` 领跑）在每半步全屏障同步下仍产生显著的周期级瞬态长尾；
- 后续最具潜力的两个正交切入点是：（1）针对 `P17 / P30 / P04` 中仍重复实例化的 `DecodeStage`（8 路 `DecodeUnit` 纯无状态 32-bit 指令 -> 微操作查表）做紧凑查表/高层 C 模型收口（同时削去 `P17/P30` 顶峰与 `.text` 体积）；（2）分区内求值生成器的指令级轻量化（如 `eval_with_input_changes` 入口处宽端口 XOR 掩码分发精简与热超节点内联布局）。
