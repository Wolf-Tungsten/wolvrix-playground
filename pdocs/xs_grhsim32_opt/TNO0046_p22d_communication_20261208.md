# TNO0046 · P22d 工程复测、通信校准与 16 个候选

**P22d 在 Make 入口扩到了 16 个 P2 候选。** 最初复测，Make 产物相对自己的 Stage 1 快 1.2218×，仍慢于早期冻结的 P22d。把编译器、模型版本和候选数拆开看，才能解释同名产物之间的差距。

| 同场对照（基线 → 候选） | CoreMark | MicroBench | Linux | 几何平均 | 胜场 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 同次 Make 的 Stage 1 → P22d | 1.2516× | 1.1651× | 1.2506× | 1.2218× | 18/18 |
| 早期冻结版 → 首次 Make 复测 | 0.9335× | 0.9094× | 0.9404× | 0.9277× | 0/18 |
| Clang 19，原版 → CB | 1.0289× | 1.0370× | 1.0598× | 1.0418× | 18/18 |
| CB，Clang 19 → LLVM 23 | 1.0236× | 1.0250× | 1.0297× | 1.0261× | 16/18 |

## 三个可回查的变化

1. `ac48497` 把 P22d 接到 [Makefile](../../Makefile)。合入期间测过打包的 ROB 写回版本，稀疏 DPI 路径修复后回到 `indexed-wb-v1`（`5c32e0c`）。早期参考二进制与 Make 重建既有编译参数差异，也有重新采样、求解的差异。
2. `01fdab5` 在 [校准器](../../tools/grhsim32/pgo_calibrate.cpp) 分开处理输入拉取、结果发布与求值。在 `POSTCUT3` 中保存两条通信斜率，保留全局切割约束。CB 同时把 P2 新候选从 8 个增到 16 个。复用同一份 `memory.grhb` 和 profile，以 Clang 19 加 `-mno-avx512f` 验证，18/18 胜。这个增益包含候选数量的影响。
3. [编译器检测](../../scripts/grhsim_compiler.py) 增加 SLP 与 masked gather 正确性检查（`0a91974`）。同场比较 CB 两个编译版本时，修复版 LLVM 23 可使用完整 AVX-512。较晚版本的工具链身份见 [TNO0066](./TNO0066_wall_j_reproduction_20261217.md)，目录同名不足以证明编译器相同。

## 实验范围

三场各 54 条 100k 样本，node030 CPU 96–127。每场三负载各 99,999 条 DiffTest 轨迹一致，CB 的 1T/32T 各 35,064 条 PERF 对齐。CB 复用输入后的重建约 306 s，其中求解与精调约 120.3 s。LLVM 23 重编约 186 s。两项均不含完整的前端和首次训练。

[随档样本](./data/TNO0046_make_cb_samples.csv) · [Make 复测](../../build/xs/grhsim32-p22d-perf/bench_node030/runs.csv) · [通信校准](../../build/xs/grhsim32-p22d-cb/bench_node030/runs.csv) · [编译器对照](../../build/xs/grhsim32-p22d-cb-llvm23/bench_node030/runs.csv) · [并行求解默认值](./TNO0058_parallel_solves_20261215.md)

---

[上一条 · TNO0045](./TNO0045_pgo_statement_dpi_20261208.md) · [总索引](./README.md) · [下一条 · TNO0047](./TNO0047_pgo_buckets_20261209.md)
