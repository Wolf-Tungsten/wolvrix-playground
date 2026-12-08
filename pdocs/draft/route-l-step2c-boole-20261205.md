# Route L Step 2c · Boole 包唤醒计价与接收字上尾护栏

**node030 的 54 个正式样本中，L3b 相对 L2 在 CoreMark 的配对中位节省 34 ms，在 MicroBench、Linux 分别多用 13 ms、13 ms。I5 在全部 18 个同组比较中更快。**

**L3b 使用 F1 seed6 精化分配。** 全部八个起点通过六轴容量检查。切分保持 32 个普通分区、零隔离项。正式分配在编译前按静态目标排序并重放确认数组门槛，SHA-256 为 `63f80a697333ecd33e8cf6133c081284b4e2897a4aa708374af56b44ae9489ff`。

## 实现与实验边界

本轮修改 postcut_model.hpp 与 postcut_refine.cpp。复用 L3 的 21 项浅表和 POSTCUT3 原文件，SHA-256 为 `4e9c507ac596e93a30846bc8f1f49c433788c75b20e737bf3e8ebcb2548397e4`。状态侧源码、模型二进制格式、后端、构建与运行选项沿用上轮。

对同一发送者与接收集合的信号，按每个信号跨越的包数累计 1/64 定点翻转率，截断到整桶所有包均唤醒，再按桶的物理字数折算。实现使用 CLI 的实际分包上限，本轮为 2,048 位。单根多包宽信号保持原翻转率，多根窄信号共同唤醒时计价可饱和。该值是按签名与包跨度汇总的静态估算，包内排布及翻转相关性仍会使实际脏写不同。

增量试移按发送者和接收掩码分组，只保留位数与包活跃度两项差量。整组提交后与全量重算逐字段对比。初始普通分区的接收字数以总体均值加一个总体标准差限定谷底资格和普通迁移目的地。低边际归并继续使用原端点上限。

## 静态锁种

| 起点 | 统一 objective | 最大 staticFull | 最大 combined | 重聚 / 拆散 |
|---|---:|---:|---:|---:|
| seed6 | 181,186.6 | 267,690 | 110,949.8 | 31 / 0 |
| seed5 | 183,424.6 | 326,468 | 110,409.4 | 48 / 0 |
| seed7 | 184,708.3 | 308,318 | 111,943.3 | 0 / 0 |
| seed0 | 185,186.1 | 304,634 | 118,640.5 | 0 / 0 |
| seed2 | 192,094.6 | 295,122 | 125,800.3 | 6 / 0 |
| seed3 | 192,692.1 | 321,977 | 125,904.7 | 0 / 0 |
| seed1 | 195,007.2 | 321,091 | 126,374.2 | 0 / 0 |
| seed4 | 195,848.7 | 349,950 | 129,586.8 | 1 / 0 |

实际 RegToMem 转换 605 个数组，共 28,322 行。完整 CoMoveGroup 从 589 增至 620。L3b 最大 staticFull 为 267,690，低于 I5 的 292,504。

| 冻结分配投影 | 新 objective | max combined | env combined | 物理总字 | 最大接收字 |
|---|---:|---:|---:|---:|---:|
| seed6 起点 | 221,834.1 | 146,747.3 | 133,254.7 | 45,370 | 4,730 |
| L2 | 180,358.7 | 108,731.2 | 99,351.3 | 47,086 | 4,233 |
| L3 | 180,031.4 | 107,214.3 | 99,433.2 | 46,814 | 4,221 |
| L3b | 181,186.6 | 110,949.8 | 99,625.3 | 47,156 | 4,186 |

从冻结 seed6 的 evaluateFull 独立重算，接收上尾为 2,343.80 字，超出上尾的是 P08（4,709 字）、P13（4,136 字）、P23（2,737 字）。

| worker | seed6 原接收活跃率 | Boole 接收活跃率 | 初始 staticFull | L2 staticFull | L3 staticFull | L3b staticFull | 谷底迁入 / 归并迁入 |
|---|---:|---:|---:|---:|---:|---:|---:|
| P13 | 0.216 | 0.880 | 196,310 | 175,433 | 221,098 | 196,315 | 0 / 1 |
| P21 | 0.101 | 0.842 | 156,050 | 256,700 | 261,126 | 209,506 | 376 / 2 |

以下直接比较冻结 seed6 与各最终分配的原子归属。combined 排名以同一 Boole 账本计算，1 为最高。

| 布局 | P13 最终迁出 / 迁入 | P13 combined 排名 | P21 最终迁出 / 迁入 | P21 combined 排名 |
|---|---:|---:|---:|---:|
| L2 | 153 / 104 | 29 | 0 / 497 | 3 |
| L3 | 0 / 187 | 4 | 0 / 266 | 3 |
| L3b | 0 / 1 | 12 | 0 / 378 | 31 |

P13 在 seed6 起点的 combined 排第 16，L3b 结束时排第 12。上尾门禁使它退出谷底候选，但成为迁出源还要求达到负载热点门槛。冻结分配显示 L2 从 P13 搬出过 153 个原有原子，L3b 则保留了全部原有原子。因此，修掉 L3 给 P13 增添负载的问题，仍可能留下原有的计算与接收瓶颈。

## node030 三臂同组实测

每条负载运行 100,000 周期，三臂六种顺序各一次。外部 walltime 为各臂六次中位数。配对比和节省秒均先按相同组相除或作差，再取中位数，节省为正表示 L3b 更快。

| 负载 | I5 wall (s) | L2 wall (s) | L3b wall (s) | L2/L3b · 节省秒 · L3b 胜场 | I5/L3b · 节省秒 · L3b 胜场 |
|---|---:|---:|---:|---|---|
| coremark | 4.5187 | 4.6840 | 4.6854 | 1.0071× · +0.0344 · 5/6 | 0.9683× · -0.1535 · 0/6 |
| microbench | 4.1288 | 4.2127 | 4.2101 | 0.9969× · -0.0126 · 1/6 | 0.9777× · -0.0880 · 0/6 |
| linux | 5.2824 | 5.5846 | 5.6241 | 0.9972× · -0.0134 · 3/6 | 0.9427× · -0.3191 · 0/6 |

L3b 的 P13 在 18/18 组中都是最慢核。相对 L2，三负载 P21 均减负，32 核累计 eval 也分别少用 0.838、0.837、0.688 秒，但 P13 的 eval 分别增加 0.643、0.494、0.681 秒。最大 worker 耗时的上升与屏障余量的缩小近乎抵消，最终外部 walltime 差异在几十毫秒量级。barrier_slack 定义为 part_eval 减去最慢 worker eval，是时差指标。

| 负载 | 臂 | host | part_eval | max worker eval | barrier_slack | part_sum | global_update | 最慢分区（组数） |
|---|---|---:|---:|---:|---:|---:|---:|---|
| coremark | I5 | 4.4350 | 4.2318 | 3.0970 | 1.1348 | 58.7498 | 0.0044 | P17 (6) |
| coremark | L2 | 4.6005 | 4.4206 | 3.3983 | 1.0327 | 58.3322 | 0.0039 | P21 (6) |
| coremark | L3b | 4.6015 | 4.4260 | 3.6634 | 0.7619 | 57.9081 | 0.0042 | P13 (6) |
| microbench | I5 | 4.0460 | 3.8670 | 2.7417 | 1.1252 | 51.5514 | 0.0042 | P17 (6) |
| microbench | L2 | 4.1245 | 3.9635 | 2.8768 | 1.0867 | 51.8602 | 0.0050 | P13 (4), P21 (2) |
| microbench | L3b | 4.1195 | 3.9596 | 3.3081 | 0.6576 | 50.6618 | 0.0052 | P13 (6) |
| linux | I5 | 5.1935 | 4.9454 | 3.9094 | 1.0375 | 74.8811 | 0.0057 | P17 (6) |
| linux | L2 | 5.4990 | 5.2804 | 4.1377 | 1.1239 | 74.6283 | 0.0040 | P21 (6) |
| linux | L3b | 5.5390 | 5.3203 | 4.4850 | 0.8304 | 75.0452 | 0.0042 | P13 (6) |

## 同组阶段归因

以同组 L3b 减 L2，单位为秒。各列单独取六组差值中位数。part_sum 是并行累计耗时，wall 受最慢核和屏障约束，两者不能直接相加。

| 负载 | Δwall | Δpart_eval | Δ最慢核 eval | Δbarrier_slack | Δpart_sum | ΔP13 eval | ΔP21 eval |
|---|---:|---:|---:|---:|---:|---:|---:|
| coremark | -0.0344 | -0.0351 | +0.2277 | -0.2681 | -0.8383 | +0.6430 | -0.4768 |
| microbench | +0.0126 | +0.0199 | +0.4500 | -0.4393 | -0.8365 | +0.4939 | -0.4606 |
| linux | +0.0134 | +0.0129 | +0.3142 | -0.2995 | -0.6884 | +0.6808 | -0.4041 |

同一 POSTCUT3 账本回评，冻结 L2 的 objective 为 180,358.7，低于本轮胜者 181,186.6。seed6 的第一名针对本轮八个可行起点及其精化结果。组重聚数和静态峰值分别衡量存储结构与单核工作量，均不能直接替代同组 walltime。

## 正确性与测量审计

Wolvrix 的 Clang 19 CTest 通过 134/134，原生 grhsim32 CTest 通过 4/4，Python 回归通过 45/45。沿用非 cluster 选种流程的冻结结果与 L2、L3 逐字节一致。两份交付补丁均在独立临时目录验证还原。

Ubuntu Clang 19.1.1，与 I5 逐字节一致的 harness 对象 54 个。三负载各 99,999 条 DiffTest 记录的 SHA-256 和 NEMU 终点签名一致。CoreMark 串行与 atomic32 各 35,064 条计数器记录与参考多重集零差异。

54 个正式样本，排除 5 次整组尝试。工作核 CPU96–127、同胞 CPU288–319，运行前逐核空闲率最低 99.005% / 99.502%，运行中同胞最低 99.234%。NUMA1，276 份快照受检私有远端页数为 0。正式样本均开启在线 DiffTest、关闭 ASLR 与 difftrace 写盘，2 MiB 代码大页覆盖率 100%。

历史 L3 的计时来自另一轮次，正式配对只包含 I5、L2、L3b。L2 与 L3b 的配对包含状态估计、通信计价及接收上尾三项的合计影响。固定布局投影可单独比较通信评分，无法从该投影推算 walltime。


## 复现产物

[README.md](../../build/route-l-step2c-boole-20261205/README.md) · [paired.json](../../build/route-l-step2c-boole-20261205/paired.json) · [ledger-identity.json](../../build/route-l-step2c-boole-20261205/ledger-identity.json) · [compatibility.json](../../build/route-l-step2c-boole-20261205/compatibility.json) · [selection-lock.json](../../build/route-l-step2c-boole-20261205/selection-lock.json) · [S0/ranking.json](../../build/route-l-step2c-boole-20261205/S0/ranking.json) · [pricing.json](../../build/route-l-step2c-boole-20261205/pricing.json) · [capacity-ledger.json](../../build/route-l-step2c-boole-20261205/capacity-ledger.json) · [samples.csv](../../build/route-l-step2c-boole-20261205/samples.csv) · [partitions.csv](../../build/route-l-step2c-boole-20261205/partitions.csv) · [timing-summary.json](../../build/route-l-step2c-boole-20261205/timing-summary.json) · [audit.json](../../build/route-l-step2c-boole-20261205/audit.json) · [verify.json](../../build/route-l-step2c-boole-20261205/verify.json) · [L3b-perf-parity.json](../../build/route-l-step2c-boole-20261205/L3b-perf-parity.json) · [route-l3b.patch](../../build/route-l-step2c-boole-20261205/route-l3b.patch) · [route-l3-to-l3b.patch](../../build/route-l-step2c-boole-20261205/route-l3-to-l3b.patch) · [wolvrix-ctest.log](../../build/route-l-step2c-boole-20261205/wolvrix-ctest.log) · [native.log](../../build/route-l-step2c-boole-20261205/native.log) · [native-clang19.log](../../build/route-l-step2c-boole-20261205/native-clang19.log) · [python.log](../../build/route-l-step2c-boole-20261205/python.log)
