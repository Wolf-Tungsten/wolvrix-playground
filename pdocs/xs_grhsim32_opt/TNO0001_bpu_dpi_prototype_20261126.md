# TNO0001：XiangShan BPU 的 DPI-C 对照实验（RTL 转译原型）

本页冻结的是早期 RTL 状态转移转译原型及其测量。当前 `XS_BPU_MODEL=cpp` 使用从 Chisel 设计手写的 C++ 行为模型。[手写 CModel 源码](../../tools/bpu/cmodel/README.md) · [手写模型的验证和测速](./TNO0002_bpu_handwritten_cmodel_v1_20261126.md)

使用单核 `DefaultConfig`、同一份冻结 RTL 和 `riscv64-nemu-interpreter-so`。
原生单线程从整机直接生成 `GrhSIM_SimTop`，正式测速使用 node030 的 CPU 96。32 分区故障复现和本报告的 RepCut 数据采自 node029。
实验产物、输入和可执行文件的 SHA-256 保存在 [build/bpu-investigation](../../build/bpu-investigation)。

11 月 25 日的逻辑锥记录按区域平摊共享操作，归属前端 BPU 的静态操作数为 363,945，占 7.3%。本实验按相同客体周期测量主机耗时。[逻辑锥归属原表](../../../wolvrix-playground-idea/pdocs/draft/logic-cone-shape-20261125.md)

## node030 原生单线程整机

三份冻结的可执行文件均由 `scripts/wolvrix_xs_grhsim.py` 直接从整机生成 `GrhSIM_SimTop`，使用 Clang 21.1.5 和 `-O3 -march=native -fno-slp-vectorize`。单线程测量入口校验模型符号；运行时另查实际线程数。原版 RTL 保留全部探针，`rtl-no-probes` 与 `cpp` 关闭相同的 2,040 处 BPU 私有探针。[冻结二进制、输入和 NEMU](../../build/bpu-investigation/node030-cpu96/configuration.json)

| 操作 | 具体做法 |
|---|---|
| 核与文件页 | node030 的 CPU96 属于 NUMA1，与 CPU288 共享物理核。每个负载、每份二进制各用专用目录。在 CPU96、`--membind=1` 下复制 ELF、NEMU、输入和六个依赖库，核对 SHA-256，逐页预触，读取 `numa_maps` 验证驻留节点。模拟器用私有 `LD_LIBRARY_PATH`，保留原生 ELF 加载器与 4 KiB 文件页。 |
| 运行与监控 | `taskset -c 96 numactl --membind=1 setarch x86_64 -R` 启动。CPU0 的监控程序核对实际 personality 的 `0x40000` 位，约每 0.5 秒查 TID、affinity 和实际 CPU，约每 5 秒保存并关联 `maps`、`numa_maps`。分别统计 ELF、NEMU、依赖库和匿名页。系统加载器、locale、vDSO/vvar 单列。 |
| 测量顺序 | 每个版本先跑 10k smoke；seed 0、1 各跑一次 `-C 100000` 并比较全部有效 DiffTest 字段和周期；再以无轨迹 100k 预热。三版本在同一核串行运行八组，奇数组顺序为原版、同探针 RTL、C++，偶数组反向。正式计时保留 NEMU DiffTest，关闭轨迹和诊断。 |
| 准入与统计 | 每次运行前采 3 秒 CPU96/288 空闲率，两者均至少 98%，运行中 CPU288 亦至少 98%。每组用 RTL 与 C++ 的内部 Host 耗时相除，报告八组中位数及范围；对各组的百分比耗时变化另按种子 20261102 做 10,000 次配对 bootstrap。外部 walltime 独立统计。 |

上述文件页检查来自 [TNO0387](../grhsim_opt_thj/TNO0387_native_single_thread_slp_local_numa_measurement_20261030.md)，此前曾在设置了本地内存策略的运行中发现远端代码页。[原始诊断 TNO0385](../grhsim_opt_thj/TNO0385_native_single_thread_code_page_locality_control_20261030.md)
双 seed 验证和配对统计沿用 [TNO0022](../kunminghu_v3_grhsim_merge_20261110/TNO0022_grhsim_cpu96_followup_20261111.md)；该次对照省略了外部空闲准入，本实验采用上表的 98% 门槛。

| 负载 | 原版 RTL 周期/秒 | 同探针 RTL 周期/秒 | C++ 周期/秒 | C++ 对同探针 RTL，配对中位数（范围） | C++ 对原版 RTL，配对中位数（范围） |
|---|---:|---:|---:|---:|---:|
| CoreMark | 1,179 | 1,194 | 1,214 | 1.0114×（1.0037–1.0326） | 1.0174×（0.9851–1.0523） |
| MicroBench | 1,297 | 1,309 | 1,321 | 1.0080×（0.9298–1.0172） | 1.0156×（0.9240–1.0455） |
| Linux 启动前 100k | 983 | 1,000 | 1,009 | 1.0045×（0.8864–1.0215） | 1.0196×（1.0134–1.7541） |

吞吐量以模拟器报告的 100,001 个客体周期除以内计时，各版本独立取中位数。下表负号表示 C++ 耗时下降，区间是同探针对照八组平均耗时变化的配对 bootstrap 95% 区间。

| 负载 | Host 中位数，原版 / 同探针 / C++，秒 | 外部中位数，原版 / 同探针 / C++，秒 | 内部平均耗时变化（95% 区间） | 外部平均耗时变化（95% 区间） |
|---|---|---|---:|---:|
| CoreMark | 84.862 / 83.761 / 82.388 | 84.905 / 83.805 / 82.433 | −1.365%（−2.002%，−0.821%） | −1.362%（−1.997%，−0.819%） |
| MicroBench | 77.103 / 76.401 / 75.704 | 77.145 / 76.445 / 75.746 | +0.306%（−1.196%，+2.560%） | +0.305%（−1.195%，+2.562%） |
| Linux 启动前 100k | 101.725 / 100.021 / 99.092 | 101.766 / 100.062 / 99.133 | +0.897%（−1.269%，+4.483%） | +0.896%（−1.270%，+4.483%） |

C++ 相对同探针 RTL 在 CoreMark 的 8/8 组、MicroBench 的 6/8 组和 Linux 的 6/8 组中更快。后两个负载的平均耗时变化区间跨零。三个负载的两个 seed 各做两次跨版本比较，共 12 次，每次的 99,999 条 DiffTest 记录逐项一致，含周期和所有有效字段。终点均为核心周期 99,995，分别提交 250,838、138,514 和 432,827 条指令。[整机八组原始数据及统计](../../build/bpu-investigation/node030-cpu96/summary.json)

全部 72 份正式样本均记录到实际加载的 NEMU 和关闭 ASLR 的进程。12,780 次线程采样均为一个线程、CPU96。1,314 份 NUMA 快照中，模型 ELF、NEMU、私有库和匿名内存的远端页计数均为零，文件页为 4 KiB。系统 ELF 加载器和 locale 文件分别观测到最多 53 和 107 个 N0 页。CPU288 最低空闲率为 99.827%。[逐样本审计及原始文件索引](../../build/bpu-investigation/node030-cpu96/audit.json)

Linux 第八组在 CPU96 上遇到调度争用。C++、同探针 RTL、原版 RTL 的内部耗时依次为 115.115、102.036、201.922 秒。取各进程首末线程采样点，用经过时间减去用户态及内核态 CPU 时间，差值依次为 11.729、0.022、75.220 秒，非自愿切换依次为 4,188、278、25,171 次。同探针 RTL 启动前还等了 25 个三秒空闲检查窗口。上表保留八组全部数据。同探针 RTL 对照的前七组中位数为 1.0045×。[第八组原始监控和准入记录](../../build/bpu-investigation/node030-cpu96/linux)

另取相同的三个二进制，重新准备本地副本，各预热一次，按第八组相同顺序独立复核一次。C++ 用时 98.089 秒，同探针 RTL 为 98.897 秒，原版 RTL 为 103.709 秒，对应 C++ 加速比为 1.0082× 和 1.0573×。采样窗口的经过时间与实际 CPU 时间差依次为 16、3、5 毫秒，三次的 CPU288 空闲率均为 100%，61 份快照中的受检远端页均为零。这组只用于复核，主表的统计样本数仍为八组。[复核时间与功能签名](../../build/bpu-investigation/node030-cpu96-linux-recheck/summary.json) · [复核放置审计](../../build/bpu-investigation/node030-cpu96-linux-recheck/audit.json)

## node030 原生单线程 BPU 单体

单体使用 `GrhSIM_Bpu::eval()`，C++ 版链接 DPI 函数 `xs_bpu_step`。每条输入轨迹先完整读入内存。计时窗口内，每拍驱动输入，依次在低电平、上升沿和下降沿求值，并在上升沿后对全部输出计算滚动校验。两侧使用相同轨迹，10k smoke 和 100,050 拍预热之后按 AB/BA 交替运行八组。单体计时与整机计时在 CPU96 上串行进行。[冻结的单体与输入哈希](../../build/bpu-investigation/node030-cpu96-unit/configuration.json) · [实际使用的单体驱动](../../build/bpu-investigation/node030-cpu96-unit/driver.py)

| 输入轨迹 | RTL 周期/秒 | C++ 周期/秒 | 配对加速比中位数 | 配对最小至最大 |
|---|---:|---:|---:|---:|
| CoreMark | 22,744.5 | 23,145.5 | 1.0178× | 0.9847–1.0304× |
| MicroBench | 22,594.5 | 23,739.5 | 1.0508× | 1.0393–1.0630× |
| Linux | 22,864.5 | 22,655.0 | 0.9894× | 0.9744–1.0088× |

48 次正式回放的输出校验值按负载与 RTL 及历史回放一致。单体每约 0.5 秒同时核对 TID、实际 CPU、ASLR 位和内存映射，437 份快照中受检远端页为零，CPU288 最低空闲率为 100%。一次前置尝试中，已预触副本在稍后运行 smoke 时有 18 个 ELF 页驻留在 N0，监控发现后停止；该尝试产生零份正式样本。表中所有样本使用重新在 CPU96/N1 创建的私有副本。[单体八组原始计时](../../build/bpu-investigation/node030-cpu96-unit/summary.json) · [单体审计](../../build/bpu-investigation/node030-cpu96-unit/audit.json) · [被拒 smoke 的原始页记录](../../build/bpu-investigation/node030-cpu96-unit-rejected-smoke/coremark/rtl/smoke/000.numa_maps)

这份 C++ 实现直接索引软件 SRAM 数组并合并重复表达式，流水控制与元数据仍由 RTL 的状态转移生成。表中数值针对这份实现。MicroBench 单体的配对中位数约提升 5.1%，整机约提升 0.8%，整机平均耗时变化区间跨零。Linux 的单体配对中位数稍慢。[状态转移提取](../../tools/bpu/equations.py) · [C++ 生成](../../tools/bpu/native.py)

## 两个失败的复现与修复

| 32 分区失败 | 受控实验 | 原因与修复 |
|---|---|---|
| C++ BPU，第 1,160 个客体周期，FTQ 报 `pnrPtr runs ahead of bpuPtr` | 保留原分区、库和编译器，只把 `handle`、`snapshot` 的写入改为读取当拍 DPI 返回值，CoreMark 从提交 1 条变为 250,838 条。只换编译器仍在原处失败。 | Wolvrix 前端把 DPI `output` 写成了时序状态，遗漏同一过程后续语句应立即可见的阻塞赋值。现在先求全部输入实参，再将输出更新到过程值，NBA 的右侧取到本拍结果。 |
| RTL 关闭探针，第 41,441 个客体周期，PC `0x800001e2`，`a2` 期望 15、实际 4 | 在 9,187 个目标文件中二分。只把分区 21 的 `grhsim_Gpart_21_model_sched_10.o` 换成 Clang 23 就复现，反向只换回 Clang 19 就通过。在同一份优化后 LLVM IR 上，LLVM `3cedbfc0715a` 通过，单独撤回 `dcf27893d836` 再次得到相同的寄存器差异。 | x86 `combineKSHIFT` 在右移前错误地扩大窄掩码，未使用的高位进入有效结果。构建时在目标主机运行掩码小算例，探测到错误时为生成的模型使用 `-fno-slp-vectorize`。 |

历史二进制的编译器为 Ubuntu Clang 19.1.1。在本机重跑其 CoreMark，用 `-C 100000` 得到 100,001 个客体周期、99,995 个核心周期、250,838 条提交。
两个失败包使用 Clang 23.1.2。Clang 21.1.5 在上述分区也复现掩码错误。
同一调度批次用未经修改的较新 LLVM 后端与本地带额外 store/load 修复的后端均通过。此次正反实验把问题限定到了掩码移位修复。

[历史对照日志](../../build/bpu-investigation/historical-32.log) · [单文件正反替换](../../build/bpu-investigation/bisect) · [同 IR 后端对照](../../build/bpu-investigation/compiler-variants) · [DPI 返回值对照](../../build/bpu-investigation/32-forward)

## BPU 端口

GrhSIM 对时钟沿执行 DPI。原包装层还有一个低电平输入变化时的 DPI 调用，GrhSIM 的前端会忽略它。
单独去掉低电平采样时，CoreMark 的 100,050 拍回放仍然通过，随机种子 19 在第 644 拍出现
`io_toFtq_meta_bits_redirectMeta_commonHRMeta_attribute_3_branchType` 的分歧，原版为 2、模型为 0。
修复后，包装层在低电平锁存 SRAM 时钟门控依赖的 787 个输入位。上升沿一次 DPI 调用依次使用低电平采样值和当拍输入，发布新快照。
事件回放也恢复每条上升沿记录之前的低电平。

Verilator RTL 分别与 Verilator DPI、原生 GrhSIM DPI 对拍。三条真实负载各回放 100,050 拍，另跑种子 19 的 50,000 拍，比较全部 473 个输出端口、3,043 位，包括无效时的载荷。
node029 上的 Verilator 诊断在同一输入下交替计时两次 `eval`，CoreMark、MicroBench 和 Linux 的单体 RTL/C++ 耗时比分别为 2.976、2.986 和 2.825。该诊断包含 DPI 包装层，使用时需注明其后端和放置条件。

[原生 GrhSIM 端口对拍](../../build/bpu-investigation/native-check-cli.log) · [CoreMark 单体计时](../../build/bpu-investigation/gated-coremark.log) · [MicroBench 单体计时](../../build/bpu-investigation/gated-microbench.log) · [Linux 单体计时](../../build/bpu-investigation/gated-linux.log)

两个 BPU 也分别用原生 GrhSIM 生成单体。下表保留 node029 CPU 136 的初测。两侧重放相同的 100,050 拍输入，包括低电平、上升沿和下降沿求值，以及各输出的滚动校验。原版和 C++ 版每个负载交替运行八组。吞吐量取八次中位数，加速比取同组 RTL 和 C++ 主机耗时比的中位数。所有输出校验值匹配。

| 原生 BPU 单体 | RTL 周期/秒 | C++ 周期/秒 | 配对加速比 | 最小至最大 |
|---|---:|---:|---:|---:|
| CoreMark | 22,387 | 22,648 | 1.011× | 1.001–1.061× |
| MicroBench | 22,261 | 22,885 | 1.042× | 0.994–1.569× |
| Linux | 22,376 | 22,253 | 0.990× | 0.934–1.037× |

MicroBench 的最大值来自一次 RTL 耗时偏长的配对，统计保留了全部八组。[原生 BPU 单体原始样本](../../build/bpu-investigation/native-unit)

## 32 分区整机

Clang 23.1.2、`-O3 -march=native -fno-slp-vectorize`、CPU 96–127、每个负载八组。
两份设计都转换了相同的三个配置 SRAM，分别求解八个候选并选取满足六维约束的最小 km1。
RTL 对照选中 seed 1，C++ 选中 seed 0。记录分区时间的设置相同。
三个负载各比较了 99,999 条 DiffTest 记录，全部有效字段及周期一致。
吞吐量使用模拟器报告的 100,001 个客体周期和主机耗时。额外的轨迹校验运行不参与测速。

| 负载 | RTL 对照周期/秒 | C++ 周期/秒 | 配对加速比 | 最小至最大 | 最慢分区累计耗时中位数，RTL / C++ |
|---|---:|---:|---:|---:|---|
| CoreMark | 7,372 | 7,110 | 0.960× | 0.886–0.985× | #19 10.785 s / #16 7.916 s |
| MicroBench | 8,058 | 7,524 | 0.931× | 0.914–0.947× | #19 9.714 s / #16 7.424 s |
| Linux | 6,744 | 6,594 | 0.980× | 0.969–0.984× | #19 12.123 s / #18 9.121 s |

分区累计耗时取同一分区 200,102 次半周期求值的合计。三个负载中，C++ 版单个最慢分区的累计耗时均下降，整机主机耗时在全部 24 组中均上升。此处的分区统计没有单独量出每拍等待其他分区和全局调度的开销。

[八组原始样本和各分区耗时](../../build/bpu-investigation/final32/summary.json) · [32 分区 C++ 对原生单线程 RTL 的跨后端轨迹比较](../../build/bpu-investigation/gates32-native-cpp-cross-backend.json)

## node029 单线程预跑

使用独立的 `scripts/wolvrix_xs_grhsim.py` 从 `SimTop` 直接生成活动调度模型。
三个二进制均检查了 `GrhSIM_SimTop::eval()` 符号和分区符号，运行期间按 250 ms 间隔采样，每次均只观察到一个线程。
编译器为 Clang 21.1.5，掩码探测同样检测到误编译，三种模式均使用 `-O3 -march=native -fno-slp-vectorize`。
每种模式、每个负载运行八次，运行时绑定同一物理核，各负载占用不同的末级缓存组。按 AB/BA 顺序交替 C++ 和关闭探针的 RTL，保留探针的原版在每组首尾轮换。
在额外的验证运行中，三种模式每个负载导出的 99,999 条 DiffTest 记录均一致。

| 负载、CPU | 原版 RTL 周期/秒 | 同探针对照周期/秒 | C++ 周期/秒 | C++ 相对同探针对照 | 配对范围 | C++ 相对原版 |
|---|---:|---:|---:|---:|---:|---:|
| CoreMark，165 | 1,040 | 1,026 | 1,043 | 1.025× | 0.813–1.199× | 1.025× |
| MicroBench，176 | 777 | 922 | 917 | 1.061× | 0.512–1.321× | 1.232× |
| MicroBench 补测，134 | 未测 | 1,131 | 1,174 | 1.038× | 0.860–1.174× | 未测 |
| Linux，152 | 858 | 859 | 884 | 1.022× | 0.911–1.059× | 1.041× |

CPU 176 的运行队列发生争用，一次现场采样中进程经过 22.42 s，得到 11.56 s 的 CPU 执行时间，等待调度 10.98 s。补测选择同时观察到本核和 SMT 同胞空闲的 CPU 134，八组各次最后采到的运行队列等待为 2.4–23.3 ms。两组样本均完整保留。表中各版本的吞吐量分别取中位数，加速比先在每组内相除再取中位数。

这些 node029 单线程样本未验收进程 ASLR 和映射页位置，也使用了不同的核，单列为预跑。当前 C++ 实现保留了从 RTL 提取的周期精确控制和元数据计算。

[CoreMark 原始样本](../../build/bpu-investigation/native-coremark/summary.json) · [MicroBench 原始样本](../../build/bpu-investigation/native-microbench/summary.json) · [MicroBench 补测](../../build/bpu-investigation/native-microbench-cpu134/summary.json) · [Linux 原始样本](../../build/bpu-investigation/native-linux/summary.json)

构建及复跑参数见 [GrhSIM 构建说明](../../docs/grhsim32.md)。生成器、端口对拍台和配对驱动位于 [tools/bpu](../../tools/bpu)。DPI 拷出、调用实参别名和目标截断回归已通过。本次合并运行构建、放置、统计与断点恢复的 Python 测试，共通过 63 项。[测试日志](../../build/bpu-investigation/node030-final-tests.log)
