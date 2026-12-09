# TNO0006：BPU v2 整机后的 RTL 模块热点归因与下一批 CModel 候选筛选

在 `node029` 上用 11 月 27 日发布的两个 BPU v2 整机二进制（原生单线程与 32 分区 RepCut）重放 CoreMark、MicroBench 和 Linux 启动前段。每条负载运行到 100,001 个 guest 周期，开启 NEMU DiffTest，三者的提交指令数分别为 250,838、138,514、432,827。每种配置、每条负载做一次硬件周期采样，用于定位 BPU 替换为手写 CModel v2 之后的剩余宿主执行成本，并确定后续局部 CModel 的实现优先级。[BPU v2 二进制与配对计时](./TNO0005_bpu_cmodel_v2_performance_20261127.md)

## 原生单线程模块归属

下表分母是每条负载全部 `cycles:u` 样本（包含整机模型、运行时与 NEMU）；分子是可沿生成 C++ 源码行直接回溯到对应 RTL 源文件的样本。三个候选模块在成功归属子集中均排前三：

| 负载 | 总样本 | 可直接归属到 RTL 文件 | `Rob.sv` | `VectorDecodeChannel.sv` | `Ftq.sv` |
|---|---:|---:|---:|---:|---:|
| CoreMark | 188,185 | 24,744（13.15%） | 7,652（4.07%） | 3,648（1.94%） | 1,599（0.85%） |
| MicroBench | 127,587 | 15,122（11.85%） | 4,127（3.23%） | 2,243（1.76%） | 851（0.67%） |
| Linux 启动前段 | 221,926 | 30,044（13.54%） | 9,206（4.15%） | 4,316（1.94%） | 1,741（0.78%） |

使用 `perf record -e cycles:u -c 2000000` 采集发布二进制。原生单线程的三个诊断进程分别绑定 CPU181、185、178。挑选 24 个单线程热生成函数补编调试行号（样本覆盖各负载总周期的 42.17%–42.94%），另补编 32 分区中最慢分区 29 的 15 个生成函数；全部 39 个重编目标文件的 `.text` 段与原始发布目标文件逐字节一致。以符号内指令偏移定位生成源码行，仅接受能唯一对应到单个运算或寄存器写入的语句，并在该构建的 GRH 检查点中查询 RTL 源位置（既有操作归属又有值归属时要求二者一致，其余保留在未知分母中）。[单线程模块分项](../../build/bpu-v2-module-profile-20261129/single-modules.json) · [目标文件 `.text` 核对](../../build/bpu-v2-module-profile-20261129/lines/build.json) · [归属统计脚本](../../build/bpu-v2-module-profile-20261129/summarize.py)

## 候选模块的边界与实现范围评估

- **ROB 写回元数据（首选推进，见 [TNO0007](./TNO0007_rob_wb_meta_dense_cmodel_20261129.md)）**：
  从 `debug_lqIdx`、`debug_sqIdx`、`debug_exuData` 三个字段切入。按本拍有效写回端口的 ROB 行和前后半项归并，同一字段按原端口优先级更新，保留 LSQ 分配路径写入与提交阶段 DiffTest 读取。完整 `Rob` 拥有 31,416 位输入与 10,277 位输出，跨模块耦合过重，因此优先采用内部局部三字段替换。[Rob 写回源码](../../testcase/xiangshan/src/main/scala/xiangshan/backend/rob/Rob.scala#L701) · [单模型历史索引写回原型](../armor_grhsim/TNO0029_xiangshan_rob_indexed_writeback_20261122.md)
- **`VectorDecodeChannel`**：
  模块包含 53 位输入（含时钟与复位）、1,046 位输出，在 `DefaultConfig` 中实例化 8 次。上一代通用拼接归约掩码优化已默认启用，因此独立 CModel 的增量收益需扣除已有通用掩码收益后单独评估。[VectorDecodeChannel.scala](../../testcase/xiangshan/src/main/scala/xiangshan/backend/vector/Decoder/DecodeChannel/VectorDecodeChannel.scala#L53) · [八路实例](../../testcase/xiangshan/src/main/scala/xiangshan/backend/vector/Decoder/DecodeChannels.scala#L104) · [早期掩码实验](../kunminghu_v3_grhsim_merge_20261110/TNO0043_vector_decode_masks_walltime_20261111.md)
- **FTQ 分支解析与性能元数据**：
  用 FTQ 项号索引记录，先处理 S3 元数据，再按端口顺序处理有效 resolve，保留同一项上较早误预测对后续槽位的屏蔽。[Ftq.scala](../../testcase/xiangshan/src/main/scala/xiangshan/frontend/ftq/Ftq.scala#L455) · [单模型值路径分析](../armor_grhsim/TNO0028_xiangshan_value_paths.md)

## 32 分区慢核特征

沿用 CoreMark 换核复测的 `CPU96–119, 160–167`。在 BPU v2 的八组 CoreMark 配对计时中，最慢线程均为分区 29。本轮在该线程上采到 21,842 个样本，其中 **2,118 个（9.70%）落在分区入口函数 `eval_with_input_changes` 自身**（负责跨分区输入差分扫描与初始超节点激活）。检查的 15 个计算或提交函数中，仅 304 个样本能单点归属到单一 RTL 文件，分散在性能计数、寄存器缓存、发射队列与 MSHR 等逻辑。这表明在 32 分区模式下，除了继续剥离高翻转存储型模块（如 ROB 写回元数据）外，后续还必须正视**分图边界通信、性能计数器扇入与运行时调度入口**的系统级开销。[32 分区采样明细](../../build/bpu-v2-module-profile-20261129/parts32-modules.json)
