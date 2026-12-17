# TNO0048 · 原生 PGOL 与增量精调

**16 个候选的精调从 220.60 s 降到 18.52 s，16 份最终分配逐字节一致。** 11.91× 是该步骤的加速。同期上线的原生探针简化了构建，重新采样和选种后，仿真速度相对旧探针略有回退。

## 哪些计算可以省掉

- `21566e3` 让 [精调器](../../tools/grhsim32/postcut_refine.cpp) 在试探同一切片的多个目的地时共享预处理结果。读写方与掩码不变的值直接跳过，仅更新变化的接收位。试探后恢复受影响的计数，接受后才提交。自测对比全量重算，并关闭浮点收缩避免代价排序漂移。
- 分桶精调累计 CPU 时间由 2,474.6 降至 209.0 核秒。纯静态 `POSTCUT1` 同样受益，32.67 → 13.40 s，分配相同。
- `640a4e9` / `9eeecda` 改由 [发射器](../../wolvrix/lib/emit/grhsim_cpp.cpp) 直接输出 `pgo_layout_manifest.json` 和 `GRHSIM_PGOL_1`。Stage 1 生成探针钩子，[探针脚本](../../scripts/grhsim32_pgo_probe.py) 用 `-O1 -DWOLVRIX_PGO_PROBE` 单独编译。消除 15 处源码正则解析与覆写，布局读取从约 2.0 s 降到 0.33 s。Stage 2 不含探针。

## 重新训练后的 200k 实测

| 同场对照（基线 → 候选） | CoreMark | MicroBench | Linux | 几何平均 | 胜场 |
| --- | ---: | ---: | ---: | ---: | ---: |
| CB → 旧版 P1Slack | 1.0367× | 1.0475× | 1.0085× | 1.0308× | 16/18 |
| 旧版 → 原生 P1Slack | 0.9821× | 0.9881× | 0.9959× | 0.9887× | 5/18 |
| CB → 原生 P1Slack | 1.0258× | 1.0378× | 0.9996× | 1.0209× | 15/18 |

此场没有冻结两种探针的最终分区，无法把差异单独归给钩子。该次后端合计 875.74 s，Stage 1 和探针 646.82 s、校准及 16 候选 70.95 s、Stage 2 发射编译 157.97 s。node030 CPU 96–127，共 54 次，三负载各 199,999 条 DiffTest 一致，1T/32T 各 35,064 条 PERF 通过。

[随档样本](./data/TNO0048_native_samples.csv) · [构建分段](../../build/xs/grhsim32-native-p1slack-llvm23/build-timings.json) · [原始结果](../../build/xs/grhsim32-native-p1slack-llvm23/bench_node030_200k/runs.csv) · [原生布局解析](../../tools/grhsim32/postcut_pgo.hpp)

---

[上一条 · TNO0047](./TNO0047_pgo_buckets_20261209.md) · [总索引](./README.md) · [下一条 · TNO0049](./TNO0049_cmodel_activity_controls_20261210.md)
