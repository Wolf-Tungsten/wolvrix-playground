# TNO0051 · 四个 CCX、隔离项与可切内存读口

**只改四个 CCX 上的放置有小幅收益。** 解除隔离、疏散隔离分区和直接切内存读口的三次尝试，分别对各自同场的 CCX 映射版 0/18 胜。得到更多可用分区没有自动解决长尾。

| 同场对照（基线 → 候选） | CoreMark | MicroBench | Linux | 几何平均 | 胜场 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 稀疏累加 → 仅 CCX 映射 | 1.0142× | 0.9994× | 1.0035× | 1.0057× | 12/18 |
| 仅映射 → Full32 | 0.8990× | 0.9237× | 0.9178× | 0.9135× | 0/18 |
| 仅映射 → Drain32 | 0.9409× | 0.9833× | 0.9727× | 0.9654× | 0/18 |
| 仅映射 → CutMemRead V1 | 0.9280× | 0.9507× | 0.9530× | 0.9438× | 0/18 |

## 物理放置与逻辑切分

`99dac75` / `0684d65` 按 [Linux 共享 L3 域](../../wolvrix/lib/emit/verilator_repcut_package.cpp) 排列工作线程，将通信密集的分区聚到同一组。主线程也承担 DiffTest，选取主线程所在位置时要考虑额外工作。CCX 映射可以只置换标签。先前的分区编号在置换后不再代表同一片逻辑。

Full32 在求解时释放隔离限制，Drain32 试图疏散负载。二者都改变了原子分布。更直接的做法是减少强制同区的依赖。`6f8bcdd` / `db3e0f6` 在 [RepCut](../../wolvrix/lib/transform/repcut.cpp) 中增加 `--repcut-cut-registered-memory-reads`，对能证明地址为常量或同域寄存器输出的合格读口放宽闭包。V1 共切开 1,605 个读口。相同端点的超边合并权重，保持给定标签下的 km1 不变。

## 图规模的代价

V1 的初始建图和求解 414.22 s，Stage 1 发射及探针 300.96 s，P2 和 CCX 440.02 s，Stage 2 为 197.51 s。原表总计 1,352.72 s。读口的可切性会同时增加求解空间、共享读者集合与远端访问，后续 [TNO0052](./TNO0052_cutmemread_v22_20261211.md) 同时处理这三项。

三场均在 node030 CPU 96–127，200k 各 54 次，每负载 199,999 条 DiffTest 一致。首行只使用 Full32 同场的两臂。

[随档样本](./data/TNO0051_ccx_read_samples.csv) · [Full32](../../build/xs/grhsim32-full32-ccx-pgo-llvm23/build-timings.json) · [Drain32](../../build/xs/grhsim32-drain32-ccx-pgo-llvm23/build-timings.json) · [读口 V1](../../build/xs/grhsim32-cutmemread-ccx-pgo-llvm23/build-timings.json) · [后切工具](../../tools/grhsim32/postcut_refine.cpp)

---

[上一条 · TNO0050](./TNO0050_cold_commit_accumulate_20261211.md) · [总索引](./README.md) · [下一条 · TNO0052](./TNO0052_cutmemread_v22_20261211.md)
