# TNO0049 · 静态先验、PGO 与三个 CModel 的交叉对照

**同场从纯 RTL 的结构权重方案到三 CModel 加分桶 PGO，加速 1.5381×，12/12 胜。** 三次相邻比较都改变了可选布局，适合回答整套配置如何影响运行时间。单个模型的净贡献仍需固定公共逻辑与切分后验证。

## 四臂墙钟中位数（秒）

| 方案 | CoreMark | MicroBench | Linux |
| --- | ---: | ---: | ---: |
| 单维结构权重 | 13.0634 | 11.1270 | 15.7145 |
| 静态六维 | 11.6833 | 10.3105 | 13.6890 |
| 分桶 PGO | 10.7599 | 9.6316 | 12.5769 |
| 分桶 PGO + 三个 CModel | 8.4580 | 7.5194 | 9.6007 |

| 同场对照（基线 → 候选） | CoreMark | MicroBench | Linux | 几何平均 | 胜场 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 单维结构权重 → 静态六维 | 1.1148× | 1.0723× | 1.1650× | 1.1168× | 12/12 |
| 静态六维 → 分桶 PGO | 1.0817× | 1.0710× | 1.0676× | 1.0734× | 12/12 |
| 分桶 PGO → 分桶 PGO + 三个 CModel | 1.2721× | 1.2739× | 1.3046× | 1.2835× | 12/12 |
| 单维结构权重 → 分桶 PGO + 三个 CModel | 1.5299× | 1.4664× | 1.6220× | 1.5381× | 12/12 |

## 各臂的边界

1. `NoAct_NoCModel` 以单维均匀结构权重切图，去掉活动先验和 PGO。该名字不代表运行时停止事件调度。
2. `StaticAct_NoCModel` 启用静态六维权重和 `POSTCUT1`。
3. `P1Slack_NoCModel` 启用原生分桶探针和重划。
4. `P1Slack_Native_3CModel` 使用 BPU、ROB 写回元数据与 DiffRat 三个 CModel 并重新切图。与第三臂的 1.2835× 同时反映模型替换和布局改变。

## 成本与校验

前三臂复用耗时 272.769 s 的 RTL 前端结果，分别记录后端 497.746、426.044、881.131 s。第四臂的原生构建见 [TNO0048](./TNO0048_native_pgol_refine_20261209.md)。本次为四臂 × 四组 × 三负载共 48 条 200k 样本，node030 CPU 96–127。四臂各负载 199,999 条轨迹一致，PERF 按多重集核对。这里的每个比较只有 12 对，不能按三臂的 18 对计算胜率。

[随档样本](./data/TNO0049_cmodels_samples.csv) · [四臂原表](../../build/xs/grhsim32-nocmodel-p1slack-llvm23/bench_node030_ppt20261210/runs-200k.csv) · [结构权重](../../build/xs/grhsim32-nocmodel-noact-llvm23/build_timings.json) · [静态六维](../../build/xs/grhsim32-nocmodel-static-llvm23/build_timings.json) · [分桶 PGO](../../build/xs/grhsim32-nocmodel-p1slack-llvm23/build_timings.json)

---

[上一条 · TNO0048](./TNO0048_native_pgol_refine_20261209.md) · [总索引](./README.md) · [下一条 · TNO0050](./TNO0050_cold_commit_accumulate_20261211.md)
