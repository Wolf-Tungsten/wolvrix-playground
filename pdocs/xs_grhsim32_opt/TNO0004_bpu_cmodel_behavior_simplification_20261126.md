# TNO0004：手写 BPU CModel 中可以简化的行为

在单核 `DefaultConfig` 的手写模型中，做了十个独立改写。它们涉及返回栈、BTB 查找和清理、历史折叠、训练、预测优先级、SC 存储与打分。每个原型从同一份备份出发。下文计数采用原生 GrhSIM 的 BPU DPI 接口，地址值按 BPU 端口的半字地址表示。[当前模型](../../tools/bpu/cmodel/README.md) · [实验基线](../../build/bpu-behavior-audit-20261126/baseline.json)

## micro-RAS 可以直接执行栈操作

现有代码按 S1、S2、S3 各自 push 或 pop 的组合决定转发哪个地址。实际上，主 RAS 提供一个已知栈顶，流水中最多还有三个待执行的栈操作。在原型里，把这个栈顶放入一个容量为 4 的临时栈，按程序顺序 push、pop。当已知地址全部被弹出时，结果标为未知，后来的 push 又能提供一个可用地址。redirect 与 override 决定哪些操作参与，最近一次 redirect 后无新操作的情形单独处理。正式模型中 micro-RAS 地址的唯一读者，在 `valid` 为真时才使用它。[Chisel 的前递分支](../../testcase/xiangshan/src/main/scala/xiangshan/frontend/bpu/ras/MicroRas.scala#L151) · [原 C++](../../tools/bpu/cmodel/micro_ras.hpp#L34) · [地址的消费者](../../tools/bpu/cmodel/prediction_stages.cpp#L35) · [小栈改写](../../build/bpu-behavior-audit-20261126/micro-ras-stack.patch)

枚举 262,144 组动作、握手、override、redirect 和复位输入，同时比较下一拍的待执行操作。有效性全部相同，46,976 个有效地址全部相同。有 3,840 组仅在 micro-RAS **私有无效地址**上不同。这个寄存器可以省去“失效时保留原地址”的行为。BPU 的公开无效载荷仍做逐位比较。[枚举测试](../../build/bpu-behavior-audit-20261126/micro-ras-corners.cpp) · [测试结果](../../build/bpu-behavior-audit-20261126/micro-ras-stack/micro-ras-corners.log)

## micro-BTB 可以按 tag 索引

原模型对预测和训练请求都顺查最多 32 个物理 way，又顺查一次寻找首个空 way。原型用低 22 位 PC tag 建 64 个桶，每个桶用一个 32 位掩码指出可能匹配的 way。只对桶中候选比较完整 tag。另一个位图给出首个空 way。表满时继续用同一棵 PLRU 决定替换，训练导致 useful 降到零、同拍读到正被替换的 way 和高位 PC 别名均维持原来的结果。[Chisel 的全相联查找](../../testcase/xiangshan/src/main/scala/xiangshan/frontend/bpu/ubtb/MicroBtb.scala#L65) · [原 C++](../../tools/bpu/cmodel/micro_btb.hpp#L82) · [实验改动](../../build/bpu-behavior-audit-20261126/micro-btb-index.patch)

CoreMark 的 125,938 次查找中，按原遍历顺序需要检查 2,157,949 个 way，索引实际检查 153,107 个候选，发生 1,146 次满表替换。索引让 `sizeof(MicroBtb)` 从 1,080 增到 1,344 字节。另用 64 个落入同一桶的不同 tag 做 384,000 次查询，覆盖高位别名，并触发 2,205 次预测所读 way 在同拍被替换。[轨迹计数](../../build/bpu-behavior-audit-20261126/micro-btb-index/native-coremark.log) · [冲突与别名测试](../../build/bpu-behavior-audit-20261126/micro-btb-index/micro-btb-corners.log)

## PHR 恢复可以共享相同长度或宽度的历史片段

现有 PHR 已用环形存储和增量折叠维护正常预测。恢复检查点时，代码仍针对 33 组“历史长度、折叠位宽”分别从头异或。宽度相同的两组中，短历史是长历史的前缀。原型为每种宽度维护一个已折叠的完整前缀，再处理各长度末尾的零头。增量更新需要的最老两位只由历史长度确定，同长度的多个宽度共读一次。训练、重定向、检查点低 13 位覆盖和指针回绕复用相同规则。[Chisel 的恢复与折叠](../../testcase/xiangshan/src/main/scala/xiangshan/frontend/bpu/history/phr/Phr.scala#L201) · [原 C++](../../tools/bpu/cmodel/path_history.cpp#L44) · [实验改动](../../build/bpu-behavior-audit-20261126/phr-prefix.patch)

每次完整恢复的历史分片读取从 248 减到 137，每次提取最老两位从 29 次减到 12 次。CoreMark 的原生 DPI 运行有 34,289 次完整恢复。独立测试在六种填充过的历史上遍历含回绕位的全部 2,048 个指针值，将 33 个折叠结果与逐位异或比对，405,504 项全部一致。纯 C++ 引脚接口在组合求值时还会调用恢复函数，两个接口的调用次数分别记录。[原生 DPI 计数](../../build/bpu-behavior-audit-20261126/phr-prefix/native-coremark.log) · [逐位对照结果](../../build/bpu-behavior-audit-20261126/phr-prefix/phr-corners.log)

## ITTAGE 可以只处理真正到达的训练和老化事件

原模型每个上升沿都进入训练函数，查目标地址的 region，用同一张表的更新为两个 bank 各组装一个写命令。原型只在收到有效间接跳转训练时进入 region 查找，只为有写或 sweep 的表组装更新。bank 时序、已有的写缓冲和 LFSR 继续正常推进。压力计数器饱和是独立的老化事件，即使本拍没有训练，也要发起一次 sweep。[原 C++ 的训练](../../tools/bpu/cmodel/ittage.cpp#L57) · [bank 访问](../../tools/bpu/cmodel/ittage.cpp#L141) · [实验改动](../../build/bpu-behavior-audit-20261126/ittage-events.patch)

同样是 100,050 拍，CoreMark、MicroBench、Linux 分别只有 177、2,158、847 次有效的间接跳转训练。还有一种看似自然的简化会改变目标地址。ITTAGE 表项可以引用一张共享的 region 表，一个项的目标高位会随这个槽位的替换而变。小测试通过训练填满 16 个 region，再分配第 17 个。预测表项的 38 位编码一直是 `0x2008000b80`，解码出的目标却从 `0x80017` 变为 `0x880017`。若用完整目标地址存每条记录，需要保留这种共享依赖。小测试也单独验证了没有训练时恰好发起一次老化。[Chisel 的目标解码](../../testcase/xiangshan/src/main/scala/xiangshan/frontend/bpu/ittage/Ittage.scala#L224) · [region 替换与独立老化测试](../../build/bpu-behavior-audit-20261126/ittage-events/ittage-regions.log)

## SC 的 SRAM 可以按实际可寻址的计数器存放

七张普通表每行 8 个计数器，一张 bias 表每行 32 个，各有两个 bank、每 bank 128 行。原 C++ 的通用 `Row` 给所有行分配了 32 字节。原型在一块连续存储里为普通行留 8 字节、bias 行留 32 字节。预测、训练和 MBIST 按同一物理行寻址，仍从同一份数据读写。读旁路、掩码写、零掩码读回以及复位初始化的拍数都保留。[Chisel 的两种行宽](../../testcase/xiangshan/src/main/scala/xiangshan/frontend/bpu/sc/Parameters.scala#L80) · [原 C++ 的行存储](../../tools/bpu/cmodel/statistical_corrector.hpp#L78) · [实验改动](../../build/bpu-behavior-audit-20261126/sc-table-storage.patch)

单项改写让 `sizeof(StatisticalCorrector)` 从 71,120 降到 28,112 字节，BPU 实例也减少 42 KiB。定向用例经过了 80 次测试读、16 次非全掩码测试写和 4 次 bias 表测试写。三个真实负载全程只走普通访问，测试口语义由定向用例覆盖。[结构大小](../../build/bpu-behavior-audit-20261126/sc-table-storage/sc-sizes.log) · [端口计数](../../build/bpu-behavior-audit-20261126/sc-table-storage/native-directed.log)

## TAGE 训练可以在接收拍算好，到第三拍再生效

FTQ 的训练元数据包含 provider、alternate、各自的计数器以及预测时是否采用 provider。Chisel 的 `t0_needRead` 判断本次训练是否需要重读预测表。现有 C++ 已按这个条件控制 SRAM 读取，但对只用元数据的请求，仍把同一个 516 字节的 `Training` 依次赋给 T1、T2，在中间收集八张表保留的读响应或零行，然后在 T2 求更新，同时算出本次用不到的分配候选。[Chisel 的重读条件和读端口](../../testcase/xiangshan/src/main/scala/xiangshan/frontend/bpu/tage/Tage.scala#L233) · [C++ 训练计算](../../tools/bpu/cmodel/tage.cpp#L36) · [C++ 流水传递](../../tools/bpu/cmodel/tage.cpp#L143)

对 `needRead=false` 的有效训练，所有参与更新的分支都可以从元数据得出写哪些表项、如何改计数器，以及 provider/alternate 选择计数器的增减量。这条路径不会触发新表项分配。原型在接收沿 `n` 算好这些更新，放入三个槽轮转的队列。在上升沿 `n+3`，把增减量加到**那时**的选择计数器并按原值域饱和，再把写请求交给原有的 bank 写缓冲。是否开始老化也在到期时判断，实际 SRAM 写入仍遵守端口冲突和缓冲排队。需要重读的请求使用 T2 的读响应，分配用的 LFSR 在原来的 T3 采样。[实验改动](../../build/bpu-behavior-audit-20261126/tage-training.patch)

| 真实输入 | 已接收的有效 TAGE 训练 | 仅用元数据 | 占比 | 其中含表项更新或选择计数器增减的请求 |
|---|---:|---:|---:|---:|
| CoreMark | 32,625 | 31,434 | 96.35% | 2,887 |
| MicroBench | 19,056 | 17,127 | 89.88% | 2,489 |
| Linux 启动前段 | 41,324 | 40,824 | 98.79% | 1,221 |

这几列按训练请求计数。额外的小测试让选择计数器第 5 项从 16 变为 15，原模型和原型都恰在 `n+3` 更新。在接收与到期之间施加异步复位，同一更新会被取消。原型用完整的 `Change` 保存每个槽位，Clang 21 下 `sizeof(Tage)` 从 159,440 增到 160,104 字节。若据此实现性能版，队列里实际需要保存多少数据值得单独衡量。[到期与复位测试](../../build/bpu-behavior-audit-20261126/training-deadline.cpp) · [原型测试结果](../../build/bpu-behavior-audit-20261126/tage-training/training-deadline.log) · [计数与结构大小](../../build/bpu-behavior-audit-20261126/results.json)

## 主 BTB 可以只传要清理的 way

每个 align bank 在 S1 同时看得见 4 个主 BTB way 和 16 个 victim way。现有 C++ 沿用 Chisel 的做法，把 16 个 victim 位置和命中位图带到 S2，之后只用它们判断哪些 victim 条目与命中的主 BTB 位置重复。原型在 S1 接收时生成 16 位 victim 清除掩码，并选好重复的主 BTB way。S2 真正 `fire` 时才执行清除，沿用对应的 bank、set 和原来的优先级。同拍 snapshot 插入仍可覆盖普通训练或清除。[Chisel 的位置寄存器与重复判断](../../testcase/xiangshan/src/main/scala/xiangshan/frontend/bpu/mbtb/VictimBtb.scala#L126) · [原 C++](../../tools/bpu/cmodel/main_btb.cpp#L80) · [实验改动](../../build/bpu-behavior-audit-20261126/btb-cleanup.patch)

定向用例中，S2 消费了 1,322 个非空主 BTB 重复选择、506 个非空 victim 清除掩码，按 align bank 分别计数。每个 `MainBtb::Align` 从 71,768 减到 71,704 字节。三条真实轨迹只遇到 2 个非空主 BTB 选择和 2 个非空 victim 掩码，单靠这三条轨迹很难检查清除优先级。[定向用例计数](../../build/bpu-behavior-audit-20261126/btb-cleanup/native-directed.log)

## S3 胜出槽位可以提前选，返回地址要用当拍栈顶

`Bpu::latch` 把候选 taken 掩码和 10 个位置传到 S3，`latePrediction` 再按位置找最早的 taken 分支。在 `S2.fire` 时这两项已经确定。原型在这个沿选好槽位，保留相同位置时的优先级和供 victim 替换逻辑使用的两个 taken 位。FTQ 和性能端口需要的各 way 元数据仍随请求传递。S3 用选中的分支、当拍 RAS 或 ITTAGE 的目标以及有效位决定输出和 override。`Stage3` 从 1,128 减到 1,096 字节。[Chisel 的 S3 选择与目标](../../testcase/xiangshan/src/main/scala/xiangshan/frontend/bpu/Bpu.scala#L437) · [原 C++](../../tools/bpu/cmodel/prediction_stages.cpp#L90) · [实验改动](../../build/bpu-behavior-audit-20261126/s3-winner.patch)

在通过对拍的槽位改写上再改一处，把 RAS 栈顶也在 S2→S3 沿**之前**取好。MicroBench 的首个差异出现在第 8,621 拍上升沿，`io_toFtq_perfMeta_s3Prediction_target_addr` 的 RTL 值为 `0x40001d3a`，提前取值得到上拍的 `0x40001898`。这一拍 `io_toFtq_meta_valid=0`，接口约定仍比较该载荷。CoreMark 在第 8,522 拍出现 `io_toFtq_prediction_bits_startPc_addr` 差异。在通过对拍的原型上单独观察 RTL，MicroBench 第 9,155 拍的 S3 元数据有效，RAS 选中的也是同沿更新后的栈顶（从 `0x40002429` 变为 `0x40001d34`）。三条真实轨迹各有 67、258、347 个有效 S3 返回预测在该沿用到了更新的栈顶。[RAS 更新](../../tools/bpu/cmodel/ras.cpp#L26) · [对照改动](../../build/bpu-behavior-audit-20261126/early-ras-control.patch) · [MicroBench 相邻两拍](../../build/bpu-behavior-audit-20261126/early-ras-control/witness.log) · [CoreMark 首个差异](../../build/bpu-behavior-audit-20261126/early-ras-control/native-coremark.log) · [MicroBench 有效返回](../../build/bpu-behavior-audit-20261126/early-ras-control/valid-microbench.log)

## TAGE 预测可以从表项反推出分支位置

现有 C++ 对 10 个候选位置各查一次 8 张表、每表 2 个 way。等式 `entry.tag == (rawTag ^ position)` 也可以从表项一侧求解。原型扫一遍这 16 个已读出的表项，由 `entry.tag ^ rawTag` 得到它能命中的位置，只收下有效且位置小于 32 的项，再给 10 个候选分别取 provider 和 alternate。原来的最长历史优先、同表低编号 way 优先、全 miss 时的默认计数器、只有表 0 命中时无效 alternate 的载荷均可保留。单独测试比较了 40,960 个查询的所有结果字段，其中包括 256 个刻意构造的同表双 way 命中。[Chisel 的比较矩阵](../../testcase/xiangshan/src/main/scala/xiangshan/frontend/bpu/tage/Tage.scala#L97) · [原 C++](../../tools/bpu/cmodel/tage.cpp#L12) · [实验改动](../../build/bpu-behavior-audit-20261126/tage-match.patch) · [边界测试](../../build/bpu-behavior-audit-20261126/tage-match/match-corners.log)

## SC 可以按候选分支打分

Chisel 展开了 8 个位置索引 × 4 种 TAGE bias，每种组合同时和三档阈值比较。现有 C++ 的 `score()` 以相同方式填出四个 32 位掩码，再由预测路径和元数据路径分别选择所需位。原型用每个候选已知的位置和 TAGE 计数器直接选 bias，计算一次总分，按该候选的置信度取一档阈值。方向选择与 FTQ 元数据共用这次结果。10 个候选槽都计算，包括无效槽位可观察的方向和分项预测。[Chisel 的预展开与选择](../../testcase/xiangshan/src/main/scala/xiangshan/frontend/bpu/sc/Sc.scala#L261) · [原 C++ 的打分](../../tools/bpu/cmodel/statistical_corrector.cpp#L105) · [原 C++ 的取位](../../tools/bpu/cmodel/prediction_stages.cpp#L67) · [实验改动](../../build/bpu-behavior-audit-20261126/sc-candidates.patch)

CoreMark 轨迹触发原打分条件 68,465 次，对应 2,190,880 个位置与 bias 组合。原型共求值 1,000,520 个候选。两种计数对应的 CPU 工作量不同，原实现的四个 bias 共享一个基础和，候选也可能命中同一位置。这些数值只描述求值次数。[CoreMark 计数](../../build/bpu-behavior-audit-20261126/sc-candidates/native-coremark.log)

## 取指和训练事务的边界

把一次取指写成一个请求时，可以先算确定的候选、命中次序和元数据，按各级真正的 `fire` 交给 FTQ。若请求在交付前仍依赖会变化的数据，例如 S3 的 RAS 栈顶，推迟那一次取值就够了。训练也可以记录延后生效的表项写入、选择计数器增量或老化请求。一个写请求最终何时被 SRAM 看见，仍由当拍读写竞争决定。主 BTB 的 eviction 在取得 round-robin grant 前可能等待多拍，FTQ 的 `train.ready` 还会在时钟沿之间随输入 bank 冲突实时改变。这两个地方都需要显式的等待或组合响应。[主 BTB 仲裁](../../tools/bpu/cmodel/main_btb.cpp#L163) · [eviction 等待条件](../../tools/bpu/cmodel/main_btb_bank.cpp#L55) · [FTQ 的组合握手](../../tools/bpu/cmodel/ready.sv#L46)

## 验证口径

十种独立改写，以及合入全部十项并移除计数器的实验版本，各自与 Verilator 的原始 RTL 做两轮对拍，一轮直接调用手写 C++ 引脚接口，一轮经过原生 GrhSIM 的 BPU DPI 包装层。每轮使用 CoreMark、MicroBench、Linux 三条各 100,050 拍的真实输入，加上 90,000 拍定向和 50,000 拍随机激励，共 440,150 拍。110 组比较全部通过。比较包含 473 个端口的全部 3,043 个输出位，覆盖低相位、上升沿后、下降沿后，以及定向激励中的高相位组合变化和异步复位。各版本和两种接法复用相同序列。这次测的是端口一致性、结构大小和操作次数，单线程及 32 分区的整机速度需要另行计时。[对拍台](../../tools/bpu/check.cpp#L83) · [序列、哈希及逐项结果](../../build/bpu-behavior-audit-20261126/results.json) · [结果校验脚本](../../build/bpu-behavior-audit-20261126/collect.py)

当前实验在 `build/bpu-behavior-audit-20261126/` 中保留各独立改动、输入轨迹哈希、逐项日志与失败对照。合并版补丁可直接应用于基线备份的 `overlay/`。正式模型的 40 个文件与该备份逐文件一致。[无计数器的合并改动](../../build/bpu-behavior-audit-20261126/combined.patch) · [实验补丁和记录归档](../../backups/bpu-cmodel-behavior-audit-20261126.tar.gz) · [备份校验信息](../../build/bpu-behavior-audit-20261126/baseline.json)

后续检查从这份合并版出发，将 CommonHR 队列简化为两份历史，并用新引脚用例复现了原始手写版和十项版共有的 RAS 前驱指针差异。单独修正和六项新原型均已对拍。[基于端口语义的检查与反例](./TNO0003_bpu_cmodel_semantic_audit_20261126.md)
