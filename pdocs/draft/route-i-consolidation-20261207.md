# Route I 收口整理 · 编译耗时与 `node030` 仿真性能复测报告

## 1. 收口范围与保留清单

主仓库（`tools/grhsim32/`、`scripts/`）完整恢复至干净的 `I5` 切面，移除 Route J/K/L 中围绕全 `k = 32` 硬拆、8 种子 cluster 精化与 `storage_gate` 二次重放的约 3,500 行实验代码；`Makefile`（SHA-256 `bae15640...`）与 `config/grhsim32.json`（SHA-256 `306c14a6...`）保持原样。

保留的 5 项无害通用改进：
1. **`wolvrix/lib/core/ingest.cpp`**：4 处递归投影节点改为值拷贝，修复向量扩容悬垂引用 UB（Clang 19 CTest 崩溃修复）。
2. **`wolvrix/lib/emit/verilator_repcut_package.cpp`（含单测）**：`defer-negedge` 发布端脏位与字掩码短路 + 宽端口时钟低电平位级证明（`snapshot_pos_defer_baseline_` 由 `327 B` 降至 `95 B`）。
3. **`wolvrix/lib/transform/clock_gate_fold.cpp`（含单测）**：1-bit 常量值等价归一，避免漏折常开门控锁存器（`folded_latches: 99 → 102`，`rewritten_sinks: 4,042 → 6,167`，`single_eval_units: 28 → 30`）。
4. **`wolvrix/lib/transform/reg_to_mem.cpp`**：热循环改为 `graph.opOperands(opId)` 零拷贝遍历，并剔除不再使用的 `analyzeRegToMemCandidateGroups`（`reg-to-mem` pass 耗时由 `8,076 ms` 降至 `5,217 ms`，提速 `35.4%`；保留 `includeGroupSymbols` 选项）。
5. **`scripts/repcut_grhsim_partition.cpp`**：保留 `--postcut-reg-to-mem-report` 诊断开关（不启用时零开销）。

回归门禁全部通过：`build/grhsim32-tools` 原生 CTest `2/2`、`scripts/test_grhsim32.py` `34/34`、Wolvrix Clang 19.1.1 全量 CTest `134/134`。

---

## 2. 收口后各阶段编译耗时实测（`node029`，0 缓存冷编）

从共享 `d2_shared/memory.json` 到最终 `emu`（`384` 核主机，`128` 并发 C++ 编译，32 个本地 `/tmp` PCH）：

| 阶段 | 收口后实测耗时 | 对比 `L2`（固定 targets） | 说明 |
|---|---:|---:|---|
| 共享 Verilog 前端 + C-model 封装（历史参考） | `~1,077 s`（18.0 min） | `~1,077 s` | 两者共用 |
| `auto-mem-to-reg` + 应用 `mem-to-reg` | `0 s` | `90 s`（全自动 `+1,112 s`） | 已彻底移除 |
| `grhsim32_initial_graph`（同步导出 `0.559 GB` `postcut_model.bin`） | **`1,161.7 s`**（19.4 min） | `1,093.4 + 484.2 = 1,577.6 s` | 一次跑完，模型体积小 **6.9×** |
| `Mt-KaHyPar` 8 种子并行（`k=30`）+ `grhsim32_score` | **`25.5 s`**（`21.6 + 3.9`） | `~42 s` | 单种子 `11.0–15.0 s` |
| `postcut_refine` `select-seed`（8 种子）+ 单种子 `refine` | **`34.7 s`**（`5.8 + 28.9`） | `~229 s`（`132 + 97`） | 快 **6.6×** |
| `storage_gate` 二次 `replay` 验数组 | `0 s` | `~216 s` | 已彻底移除 |
| `grhsim32_partition replay --emit-package` | **`202.3 s`**（3.4 min） | `~250 s` | `reg-to-mem` 提速至 `5.22 s`，`7,800` 个 `.cpp` |
| C++ 冷编 + `ar`（128 并发，0 命中）+ Harness 冷编链接 | **`129.3 s`**（Clang 19：`123.5+5.8`）<br>`76.0 s`（LLVM 23：`70.4+5.6`） | `80.7 s`（Clang 19） | `P0` 孤立核含 `13.21 MB` 单文件长尾；Clang 19 启用 SLP 向量化导致编译慢 53 s，但运行快 5%–8% |
| **切分 → `emu` 实测小计（Clang 19）** | **`1,553.5 s`（25.9 min）** | **`2,485 s`（41.4 min）** | **省 `15.5 min`（相对全自动 `L2` 省 `34 min`）** |
| **端到端全冷启动总计（含前端）** | **`~2,631 s`（43.8 min）** | **`~3,562 s`（59.4 min）** | 全自动 `L2` 为 `77.9 min` |

---

## 3. `node030` 仿真性能与冻结 `I5` 对比（54 正式样本）

在 `node030` 冻结干净 NUMA1 切片（`CPU96–127`，同胞核 `CPU288–319`）运行三负载 × 100,000 客体周期 × 6 种三臂排列（54 样本），开启 NEMU DiffTest、关闭 ASLR 与轨迹落盘。三臂均通过 `3 × 99,999` DiffTest 哈希/终点签名对齐与 `1T/32T 35,064` 项 `[PERF]` 零差异对齐，54 样本 `remote_pages = 0`、`min_pre_worker = 99.5%`、`min_pre_sibling = 99.5%`、`min_live_sibling = 99.33%`、2 MiB 代码大页覆盖 `100%`。

> 注：经 `readelf -p .comment` 核查，冻结 `I5` 的模型归档 `libgrhsim_SimTop.a` 与 harness 均使用 **Ubuntu Clang 19.1.1** 编译（仅 `libxs_bpu.a` 使用 LLVM 23），故 **`I5c_clang19` 为严格同编译器对照**，`I5c_llvm23` 反映默认 `PATH` 下 LLVM 23（触发 `-fno-slp-vectorize`）的影响。

| 负载 | 冻结 `I5` wall | `I5c_clang19` wall | `I5 / I5c_clang19`（范围，配对差，胜场） | `I5c_llvm23` wall | `I5 / I5c_llvm23`（配对差） |
|---|---:|---:|---|---:|---|
| CoreMark | 4.6528 s | 4.6616 s | `0.9950×`（`0.9674–1.0099`，`+23 ms`，2/6） | 4.9577 s | `0.9417×`（`+292 ms`，0/6） |
| MicroBench | 4.2434 s | 4.2757 s | `0.9936×`（`0.9874–1.0159`，`+28 ms`，2/6） | 4.6309 s | `0.9225×`（`+356 ms`，0/6） |
| Linux | 5.5505 s | **5.4905 s** | **`1.0012×`**（`0.9791–1.0357`，**`-6 ms`**，3/6） | 5.8046 s | `0.9527×`（`+276 ms`，0/6） |

32 核逐分区中位拆解（`I5` vs `I5c_clang19`）：
- **CoreMark**：`sum_eval 60.276 → 60.583 s`，`sum_in 4.305 → 4.299 s`，最慢核 `P17: 3.227 → 3.233 s`。
- **MicroBench**：`sum_eval 53.092 → 53.288 s`，`sum_in 4.118 → 3.975 s`（`-143 ms`），最慢核 `P17: 2.852 → 2.865 s`。
- **Linux**：`sum_eval 78.018 → 77.797 s`（`-221 ms`），`sum_in 4.938 → 4.774 s`（`-164 ms`），最慢核 **`P17: 4.155 → 4.088 s`（`-67 ms`）**。

## 4. 结论与证据索引

- **收口验收通过**：移除 3,500 行 Route J/K/L 实验代码并保留 4 项 `wolvrix` 修复 + `--postcut-reg-to-mem-report` 后，**仿真性能与冻结 `I5` 完全持平（Linux 略优），编译时间回到 `~25.9 min`（切分到 `emu`），且全套 170 项单元与 CTest 回归零失败**。
- **构建注意事项**：正式编译模型时务必固定使用 `/usr/bin/clang++`（Ubuntu Clang 19.1.1），避免默认 `PATH` 命中 LLVM 23.1.2 触发 `-fno-slp-vectorize` 带来 `5%–8%` 运行退化。
- 原始证据：[compile-timings.json](../../build/route-i-clean-20261207/compile-timings.json) · [timing-summary.json](../../build/route-i-clean-20261207/timing-summary.json) · [audit.json](../../build/route-i-clean-20261207/audit.json) · [runs.csv](../../build/route-i-clean-20261207/runs.csv) · [partitions.csv](../../build/route-i-clean-20261207/partitions.csv) · [wolvrix-ctest.log](../../build/route-i-clean-20261207/wolvrix-ctest.log) · [python-tests.log](../../build/route-i-clean-20261207/python-tests.log) · [tools-ctest.log](../../build/route-i-clean-20261207/tools-ctest.log)
