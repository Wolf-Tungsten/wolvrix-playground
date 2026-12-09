# TNO0008：修复 Wolvrix 后的 ROB 三字段稀疏写回性能

同一组修复版二进制在 node030 上的固定核复测已另行记录。[node030 CPU96 单线程与 CPU96–127 32 线程八对复测](./TNO0009_rob_sparse_wb_node030_retest_20261129.md)

两版固定使用手写 BPU v2。RTL 版保留原始 ROB，稀疏 C++ 版切换 `debug_lqIdx`、`debug_sqIdx`、`debug_exuData` 的写回仲裁。两版都用同一份修复后的 Wolvrix 从 SV 重新生成整机。两个后台各有 2,146 个 SV 输入，只有 `Rob.sv` 的内容不同。同一后台两版的 BPU 库与已发布 v2 的哈希均相同。[单线程输入指纹](../../build/rob-sparse-perf-20261129/single-inputs.json) · [32 分区输入指纹](../../build/rob-sparse-perf-20261129/parts32-inputs.json)

稀疏版每拍向 DPI 送入 37 个请求的 592 位描述，返回一个 64 位掩码。8 个 LSQ 分配端口和 29 个执行写回端口据此驱动 95 个数组写口，原 RTL 读路径继续从三个数组取值。C++ 调用的输入和输出都只传递本拍仲裁所需的数据。[扁平化后的 95 个写口](../../build/rob-sparse-perf-20261129/parts32-graph.json) · [实验构建入口](../../build/rob-sparse-perf-20261129/build.py) · [稀疏仲裁实现](../../build/rob-wb-meta-20261129/failed-ingest/writeback.cpp)

## 整机计时

CoreMark、MicroBench 和 Linux 启动各跑前 100,000 拍，NEMU DiffTest 开启。每种负载做四组配对，先后顺序按 RTL/C++、C++/RTL 交替。吞吐量是四次中位数，加速比是每组 RTL 耗时除以该组 C++ 耗时后再取中位数。大于 1 表示稀疏 C++ 版更快。[全部计时样本](../../build/rob-sparse-perf-20261129/timing.csv) · [配对比与轨迹](../../build/rob-sparse-perf-20261129/results.json)

| 后台 | 负载 | ROB RTL → 稀疏 C++（客体周期/秒） | 配对加速比 | 配对范围 | C++ 更快组数 |
|---|---|---:|---:|---:|---:|
| 原生单线程 | CoreMark | 990 → 990 | 0.9898× | 0.8915–1.0179× | 1/4 |
| 原生单线程 | MicroBench | 1,175 → 1,144 | 0.9505× | 0.9317–1.0019× | 1/4 |
| 原生单线程 | Linux 启动 | 845 → 823 | 1.0008× | 0.8419–1.1500× | 2/4 |
| 32 分区 | CoreMark | 7,352 → 7,177 | 0.9809× | 0.7879–1.1553× | 2/4 |
| 32 分区 | MicroBench | 7,209 → 8,294 | 1.0962× | 1.0347–1.2494× | 4/4 |
| 32 分区 | Linux 启动 | 6,632 → 7,367 | 1.1297× | 1.0788–1.1469× | 4/4 |

原生单线程三种负载的配对范围都跨过 1，MicroBench 的配对中位数对应 −4.95%。32 分区在 MicroBench、Linux 启动的四组中分别全部加速，配对中位数对应 +9.62%、+12.97%。CoreMark 在两个后台均有较大的组间波动。

## 调度与运行环境

原生单线程的生成模型从 230,338 个写口变为 229,473 个，调度超节点从 69,810 个变为 68,656 个。前端统计的内存读口从 102 个增至 1,062 个，三个数组的 960 个固定地址读别名供原 RTL 消费。两版均按相同条件计入这些读写成本。单线程及 32 分区的稀疏版各有一个 ROB 写回 DPI 调用点。32 分区实验中该调用在分区 30，两版按相同的建图与分区流程分别划分，分区布局和通信开销都计入整机耗时。[生成代码与分区记录](../../build/rob-sparse-perf-20261129/emission.json)

| 32 分区负载 | RTL 最慢分区（次数） | 稀疏 C++ 最慢分区（次数） | 两版同胞核平均空闲率的四次中位数（RTL → C++） |
|---|---|---|---:|
| CoreMark | 31（4） | 20（2）、25（2） | 93.5% → 93.9% |
| MicroBench | 31（4） | 25（4） | 95.7% → 95.7% |
| Linux 启动 | 31（4） | 25（4） | 98.8% → 97.9% |

单线程固定在 node030 CPU96，同时监测同一物理核的 CPU288。本轮正式单线程计时组均通过争用检查。32 分区最初试用 node029 CPU96–127，开跑前已有八个核空闲率为 0%，该次功能预跑未计入样本。两版共同改用 node029 的 32 个 NUMA 1 物理核，CPU 集合为 `98,103,104,105,106,107,108,111,113,114,115,116,118,119,125,135,139,143,148,149,150,151,152,153,158,163,164,171,188,189,190,191`。所有 48 个正式样本均关闭 ASLR，私有二进制、库及匿名状态在 NUMA 节点 1。共核对 1,166 份运行中页快照。[单线程放置与功能核对](../../build/rob-sparse-perf-20261129/cpu96-system-verified.json) · [32 分区放置与功能核对](../../build/rob-sparse-perf-20261129/local32-verified.json)

改绑后的 24 个 32 分区样本中，有 10 个样本在启动前的三秒窗口内仍有核心空闲率低于 80%，每次最多 32 个核心。各组范围包含共享节点上的负载波动。[核选择与三次空闲采样](../../build/rob-sparse-perf-20261129/quiet32/admission.json)

## 功能一致性

两版重新生成了功能轨迹。单线程每个负载使用种子 0 和 1，32 分区使用种子 0。九次配对各有 99,999 条记录，均已检查周期及有效的 DiffTest 字段，其中 9 对的原始轨迹文件也逐字节一致。CoreMark、MicroBench、Linux 分别提交 250,838、138,514、432,827 条指令。每份新 RTL 参考也对照过上一轮的 BPU v2 与 ROB RTL 轨迹。

ROB 单元与原始写回锥的 Verilator 对拍通过 63,209 拍，每拍核对 960 个写使能和 24,640 位存储。单线程和 32 分区生产构建的 ROB 静态库也分别通过 20,000 拍原生读写检查。[两份静态库与单元验证](../../build/rob-sparse-perf-20261129/unit/pass.json)

## Wolvrix 稀疏数组写口 DPI 依赖修复记录

在 [TNO0007](./TNO0007_rob_wb_meta_dense_cmodel_20261129.md) 初次尝试窄端口稀疏写回时，发现 Wolvrix 前端与调度器在处理消费 DPI 返回掩码的同边沿稀疏数组写口时存在两处缺陷，已在 Wolvrix 提交 `2e52b13`（`fix(grhsim): preserve DPI results used by sparse memory writes`）修复：
1. [ingest.cpp](../../wolvrix/lib/core/ingest.cpp)：在将带类型 DPI 输出写回调用者前先完整采样全部输入实参，按索引内存读降级 DPI 输入，并保证 DPI 调用组装在消费其返回值的内存写口之前；
2. [activity_schedule.cpp](../../wolvrix/lib/transform/activity_schedule.cpp)：跨计算节点追踪操作数依赖时显式纳入不可内联的 DPI 生产者节点，并补充回归单测 [test_ingest_graph_assembly_dpi_display.cpp](../../wolvrix/tests/ingest/test_ingest_graph_assembly_dpi_display.cpp)。
