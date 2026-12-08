# TNO0002：XiangShan 手写 BPU CModel

此实验固定同一份单核 `DefaultConfig`。C++ 按 Chisel 的流水、预测器、训练与恢复语义编写。端口声明 SHA-256 为 `d36ee1f3a016776a0ede2322a87cba3e4109ec2e857f331c4804326fabf5c342`。默认构建为 RTL，`XS_BPU_MODEL=cpp` 选择手写模型。`rtl-no-probes` 和 `cpp` 关闭相同的 2,040 处 BPU 私有探针。[源码导读](../../tools/bpu/cmodel/README.md) · [Chisel 设计](../../testcase/xiangshan/src/main/scala/xiangshan/frontend/bpu/Bpu.scala) · [构建说明](../../docs/grhsim32.md)

原始逻辑锥统计按设计区域给前端 BPU 分摊了 363,945 个操作，占静态存活操作的 7.3%。下面单独测量 BPU 回放和开启 NEMU 的整机执行时间。[逻辑锥统计口径](../../../wolvrix-playground-idea/pdocs/draft/logic-cone-shape-20261125.md)

## 端口验证

黄金参考是 Verilator 的原始 BPU，各候选使用同样的两态初值。测试台驱动 2,113 个输入端口（6,011 位），在输入改变后、上升沿及下降沿比较 473 个输出端口的全部 3,043 位，包括无效载荷。三条真实输入轨迹从原始 RTL 整机采集，CoreMark、MicroBench 和 Linux 各 100,050 拍。[测试台](../../tools/bpu/check.cpp)

| 定向场景 | 实际激励 |
|---|---|
| 复位 | 上电、运行中低相位和高相位异步复位，以及 SRAM 重新初始化后的首拍 |
| FTQ 和预测级 | 翻转 prediction.ready，构造 train.valid 低时的训练 bank 冲突，重放训练元数据，覆盖 redirect 与 S2、S3 override 同拍 |
| 历史与栈 | 恢复靠近回绕点的 RAS 并重放调用，检查带回绕位的栈指针与 PHR 快照 |
| SRAM | 逐个访问 194 个间接测试端口和 16 个 SC bank，按掩码写入、读回，再通过 MBIST 安装主 BTB 跳转，从普通取指路径命中 |

种子 37251 在早期模型第 18,675 拍暴露过 SC 输出差异。第一次内部差异来自更早的高相位异步复位，复位撤销了 SC 的 SRAM 读旁路，S1 应看到此前已锁存的一行。模型现在显式保留该响应，同种子一百万拍已通过原生 GrhSIM DPI 对拍。[随机回归](../../build/bpu-hand/sc-reset-native.log) · [定向激励](../../tools/bpu/directed.hpp)

让纯 C++ 引脚接口、Verilator DPI、原生 GrhSIM DPI 分别与同一参考 RTL 对拍。三种接法都通过 90,000 拍定向序列，包括 4,281 次 train.valid 为低的冲突、14 次 redirect 与两级 override 同拍，以及跨越 RAS 和 PHR 回绕位的恢复。只有端口声明的 Bpu.sv 也能生成逐字节相同的 DPI 外壳和 C++ 位映射。[纯 C++ 验证](../../build/bpu-hand/direct-check.log) · [Verilator DPI 验证](../../build/bpu-hand/directed-sv.log) · [GrhSIM DPI 验证](../../build/bpu-hand/directed-native.log)

原生 DPI 的种子 42、608、9277 各通过 500,000 拍。在纯 C++ 路径启用 Clang undefined-behavior 和 bounds sanitizer，另跑种子 37251 的 120,000 拍和定向序列，均通过。[种子 42](../../build/bpu-hand/native-fuzz-42.log) · [种子 608](../../build/bpu-hand/native-fuzz-608.log) · [种子 9277](../../build/bpu-hand/native-fuzz-9277.log) · [Sanitizer 日志](../../build/bpu-hand/sanitize.log)

纯 C++ 调用方可按公开端口名驱动模型，超过 64 位的 SRAM 端口按低位优先读写。只用 BPU 模块端口声明就能复现全部公开端口映射。用 Clang 21 和 23 从当前源码重建，所得 CModel 静态库、DPI 外壳和内部引脚映射均与对应计时二进制所用的版本逐字节相同。[调用示例](../../tools/bpu/cmodel/README.md) · [重建与计时版本的哈希](../../build/bpu-hand/source-reproduction.json)

三个实际计时的 C++ 可执行文件各有一个 `xs_bpu_step` 调用点。单体在 `GrhSIM_Bpu` 内，原生整机在 `GrhSIM_SimTop` 内，32 分区整机在分区 22 内。外壳首次调用取得实例句柄，后续时钟沿和复位沿复用该句柄。[已链接的调用地址与二进制哈希](../../build/bpu-hand/dpi-call-sites.json)

早期 RTL 状态转移转译原型、当时两个 32 分区故障的复现及冻结计时保存在原实验记录。[历史实验](./TNO0001_bpu_dpi_prototype_20261126.md)

## node030 单线程 BPU 单体

两侧均从 Bpu 顶层直接生成原生 `GrhSIM_Bpu`。在同一个物理核 CPU96 上预热后交替运行八对。每个样本把同一份 100,050 拍输入读入内存，计时包括驱动端口、三次时钟相位求值、读取全部输出和滚动校验。吞吐量分别取八次中位数，加速比先在同组内相除再取中位数。[冻结的二进制与输入](../../build/bpu-hand/cpu96-unit/configuration.json) · [每对原始数据](../../build/bpu-hand/cpu96-unit/summary.json)

| 输入 | 原生 RTL 周期/秒 | 手写 C++ DPI 周期/秒 | 配对加速中位数 | 最小至最大 |
|---|---:|---:|---:|---:|
| CoreMark | 22,848 | 83,629 | 3.6590× | 3.6508–3.6614× |
| MicroBench | 22,223 | 83,885 | 3.7857× | 3.7610–3.8669× |
| Linux | 22,693 | 82,115 | 3.6287× | 3.5589–3.6617× |

48 个计时样本的校验值按负载一致。启动命令在 CPU96 绑定 NUMA1，并关闭 ASLR。293 份运行中快照逐份核对进程 personality、CPU、affinity、maps 和 numa_maps。私有可执行文件、依赖库、输入和匿名内存的受检远端页数为零，受检文件页为 4 KiB。单列的系统 ELF 加载器最多有 53 页在 N0，CPU288 在所有计时窗口内的空闲率均为 100%。MicroBench 的一次采样遇到进程退出，保留已完成的配对，对未完成的一组重新预热、交替运行并验收。[原始审计](../../build/bpu-hand/cpu96-unit/audit.json)

## node030 原生单线程整机

三个二进制都从单一 `GrhSIM_SimTop` 构建。每个负载先验证两组种子的 NEMU 轨迹，正式计时使用 `-C 100000`、关闭轨迹采集，按原版 RTL、同探针 RTL、C++ 及其逆序交替运行。用 `taskset -c 96 numactl --membind=1 setarch x86_64 -R` 启动，监控进程绑 CPU0。每个样本保留实际命令、personality、逐线程 CPU/亲和性、私有副本预触记录、运行中的 maps 与 numa_maps。[单线程构建](../../build/bpu-hand/single/configuration.json) · [二进制及负载](../../build/bpu-hand/cpu96-system/configuration.json) · [历史放置方法](../grhsim_opt_thj/TNO0387_native_single_thread_slp_local_numa_measurement_20261030.md) · [历史配对方法](../kunminghu_v3_grhsim_merge_20261110/TNO0022_grhsim_cpu96_followup_20261111.md)

共享主机补测先检查 CPU96 和同物理核的 CPU288，在两者连续空闲后启动。运行中每半秒读取仿真器的调度时间和两个 CPU 的计数器，在六秒窗口内区分仿真器执行、就绪等待和其他线程占用。若 CPU96 的争用超过 2% 或 CPU288 空闲低于 98%，退出本次模拟并保留该组原始记录。最初每次争用后重新制备、预热私有文件。观察到周期性负载后，改为等两核连续空闲一分钟，使用已预热的同一套私有文件重新计时整组，每次仍重新检查页位置。较早取得的完整组用每线程 CPU ticks 的六秒窗口复核。[空闲判定与采样](../../tools/bpu/quiet_cpu.py) · [未进入汇总的组](../../build/bpu-hand/cpu96-system/excluded)

MicroBench 和 Linux 的两个 RTL 对照已有同一台机器、同一二进制、同一 NEMU、负载、种子、命令和 DiffTest 字段布局下的原始轨迹。重新核验这些文件的哈希、采样命令及 NUMA 记录后，复用八份功能参考，与新运行的手写 C++ 逐条比较。所有正式计时使用本次试验的交替样本。[复用参考及其原始来源](../../build/bpu-hand/cpu96-system/reused-rtl-references.json)

CoreMark 的诊断预热多次在执行途中遇到短时负载。后续功能验证和预热子进程使用 Linux 的 `SCHED_IDLE` 调度策略，CPU96 上其他可运行任务可以抢先执行，功能序列保留进度。正式计时单独派生进程，核实 `SCHED_OTHER` 并执行相同的六秒窗口检查。[本次调度参数](../../build/bpu-hand/cpu96-system/wait-idle.json)

在一次回退等待中，独立记录了 36.07 秒的 CPU96/288 调度切换。这段时间没有运行本试验的仿真器，CPU96 的空闲率为 68.63%，短生命周期任务占用约 11.15 秒，CPU288 计数器显示空闲率为 100%。这次记录发生在相邻正式样本之间。另一次随 MicroBench 的 C++ 功能轨迹采集观察了 102.07 秒，CPU96 真正执行仿真器约 100.09 秒，最差六秒窗口的就绪等待为 0.68%。两次调度切换采集都在正式计时以外。[等待期间的核占用](../../build/bpu-hand/observed-idle/attribution.json) · [功能运行期间的调度记录](../../build/bpu-hand/observed-functional/attribution.json)

| 负载 | 原版 RTL 周期/秒 | 同探针 RTL 周期/秒 | 手写 C++ 周期/秒 | 相对同探针对照，配对中位数（范围） | 相对原版，配对中位数（范围） |
|---|---:|---:|---:|---|---|
| CoreMark | 1,156 | 1,106 | 1,241 | 1.0771×（1.0556–1.3129） | 1.0920×（1.0232–1.2645） |
| MicroBench | 1,301 | 1,297 | 1,404 | 1.0794×（1.0318–1.1840） | 1.0787×（1.0421–1.1404） |
| Linux 启动前 100k | 980 | 982 | 1,055 | 1.0742×（1.0632–1.0837） | 1.0763×（1.0705–1.0825） |

72 个正式样本均为单线程。1,291 份运行中 NUMA 快照通过检查，受检可执行文件、私有依赖库、NEMU 及匿名状态在远端的页数为零，受检文件页为 4 KiB。系统共享映射中，ELF 加载器在 N0 最多 53 页，locale-archive 最多 107 页。[逐样本放置与页审计](../../build/bpu-hand/cpu96-system/audit.json) · [吞吐量与配对原始数据](../../build/bpu-hand/cpu96-system/summary.json)

12 个早期样本使用逐线程 CPU ticks 复核，其余 60 个使用 schedstat。正式样本的六秒 schedstat 窗口内，就绪等待最高 0.26%，CPU96 的其他负载最高 0.27%，CPU288 空闲率最低 99.16%。另有 26 次不完整或遇到争用的计时组留在排除目录中。[调度时间与排除原因](../../build/bpu-hand/cpu96-system/run-queue-audit.json)

三个负载的两个种子均通过原版、同探针 RTL 与 C++ 的逐周期 NEMU 轨迹比较。另把原生单线程 C++ 的种子 0 与 32 分区 C++ 交叉比较，三个负载各 99,999 条记录均一致。三者提交数分别为 250,838、138,514、432,827。[CoreMark 跨后端](../../build/bpu-hand/cross-backend/coremark.json) · [MicroBench 跨后端](../../build/bpu-hand/cross-backend/microbench.json) · [Linux 跨后端](../../build/bpu-hand/cross-backend/linux.json)

## node029 的 32 分区整机

两侧在 CPU96–127 的同一组 32 个物理核上运行。每个二进制用 Clang 23.1.2 和相同的优化选项构建，各自从同一分区策略的八个种子中选解。同探针 RTL 选中 seed 1，手写 CModel 选中 seed 7。每个负载分别复制、预触相应的 ELF、NEMU、输入与依赖库，关闭 ASLR，绑定 NUMA1。固定 100,000 拍，NEMU 报告 100,001 个客体周期、99,995 个核心周期。[CPU 拓扑](../../build/bpu-hand/system32/cpu-topology.json) · [模型与分区设置](../../build/bpu-hand/parts32/configuration.json) · [放置审计](../../build/bpu-hand/local32/audit.json)

| 负载 | 同探针 RTL 周期/秒 | 手写 C++ 周期/秒 | 配对加速中位数（范围） | 最慢分区累计耗时中位数，RTL / C++ |
|---|---:|---:|---|---|
| CoreMark | 4,296 | 4,543 | 1.0301×（0.7107–1.2910） | 13.626 s / 15.705 s |
| MicroBench | 4,543 | 5,251 | 1.1786×（1.0176–1.3342） | 17.823 s / 14.789 s |
| Linux 启动前 100k | 5,074 | 4,421 | 0.9878×（0.7275–1.8626） | 13.772 s / 18.274 s |

每次先找出 200,102 次半周期求值累计耗时最长的分区，再取八个时长的中位数。最常成为瓶颈的分区，RTL / C++ 分别为 CoreMark 的 22 / 30、MicroBench 的 17 / 26、Linux 的 19 / 10。吞吐量中位数和同组成对比值独立计算。[各样本、分区与终态](../../build/bpu-hand/local32/summary.json)

48 次计时均观察到 32 个线程绑定在各自的物理核上。2,029 份运行中快照全部通过 ASLR、线程和 NUMA 检查，受检私有映射与匿名页的远端页数为零。该节点同时运行着其他负载。对每个样本取 32 个 SMT 同胞的平均空闲率，再按负载取中位数，分别为 76.6%、74.0%、76.9%，个别同胞的空闲率为零。Linux 的配对范围跨过 1。此前仅绑核的首轮也保留了八组原始记录。[带页审计的计时](../../build/bpu-hand/local32/summary.json) · [首轮计时](../../build/bpu-hand/system32/summary.json)

每个负载另做一次带轨迹的比较，每次 99,999 条记录的周期和有效字段均逐项一致。提交数分别为 250,838、138,514、432,827。[CoreMark](../../build/bpu-hand/local32/coremark/cpp-trace.json) · [MicroBench](../../build/bpu-hand/local32/microbench/cpp-trace.json) · [Linux](../../build/bpu-hand/local32/linux/cpp-trace.json)
