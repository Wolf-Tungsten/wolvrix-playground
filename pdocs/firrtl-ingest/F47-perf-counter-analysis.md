# F47 · GRH 与 GSIM 的硬件计数器对照

F47 使用 F46 第 13 轮 GRH 模拟器和 F43 保留的 GSIM 模拟器，固定 XiangShan CoreMark 50k、NEMU、CPU 2 和单线程运行。两份新日志的 72,349 条提交跟踪记录和 35 个 UART 观测完全一致，提交轨迹分别复现各自已接受的记录。两端均止于模拟器周期 50,001。GRH 的 TrapEvent 为 73,583 条指令、第 49,997 拍、PC `0x8000131c`，GSIM 为 73,584 条指令、第 49,998 拍、PC `0x8000131e`。 [正确性记录](../../ptmp/firrtl-ingest/F47/results/correctness/comparison.json) · [GRH 日志](../../ptmp/firrtl-ingest/F47/results/correctness/xs_grhsim_f47-grh.log) · [GSIM 日志](../../ptmp/firrtl-ingest/F47/results/correctness/xs_gsim_f47-gsim.log)

F46 的全图审计在容量 15 下记录 GRH R13 有 79,435 个超节点、573,186 条跨组数据边，GSIM 有 84,553 个超节点、645,010 条跨组数据边。静态图计数按 F46 审计口径取值。 [F46 全图对账](F46-single-clock-partition-alignment-plan.md#171-整机回溯与候选复验)

在 AMD Ryzen 9 7950X3D 的 CPU 2 上，基础计数、前端和 I-cache 各批按 GSIM、GRH、GRH、GSIM 顺序串行采集。12 次运行均通过各自的 NEMU 终点检查，所有用户态事件的计数运行比例均为 100%。计时关闭波形、提交跟踪及进度输出。 [采样注册](../../ptmp/firrtl-ingest/F47/results/runs/registration.json) · [基础计数](../../ptmp/firrtl-ingest/F47/results/runs/base/results.json) · [前端计数](../../ptmp/firrtl-ingest/F47/results/runs/frontend/results.json) · [I-cache 计数](../../ptmp/firrtl-ingest/F47/results/runs/icache/results.json)

## 核心计数

| 指标 | GRH R13 | GSIM | GRH / GSIM |
| --- | ---: | ---: | ---: |
| 用户态 CPU cycles | 184.90 G | 110.02 G | 1.681× |
| 用户态 instructions | 93.76 G | 72.35 G | 1.296× |
| cycles / instruction | 1.972 | 1.521 | 1.297× |
| 用户态 branches | 9.370 G | 4.378 G | 2.140× |
| 用户态 branch misses | 4.071 G | 2.144 G | 1.898× |
| branch miss rate | 43.45% | 48.98% | 0.887× |
| 模拟器记录的 host time | 36.48 s | 22.05 s | 1.654× |

三批独立测得的 GRH/GSIM 周期比为 1.681、1.680、1.676。GRH 多退休 29.6% 的主机指令，平均每条指令多消耗 29.7% 的主机周期，两项相乘得到约 68% 的周期差。GRH 每千条指令退休约 100 条分支，GSIM 约 61 条。结合 43.45% 和 48.98% 的预测失败率，GRH 每千条指令约有 43.4 次预测失败，GSIM 约 29.6 次。分支密度更高与分支失败次数增加同时出现，这批计数尚未量化预测失败占去的周期。 [基础计数汇总](../../ptmp/firrtl-ingest/F47/results/runs/base/summary.json)

前端与 I-cache 两批的墙钟均值分别为 GRH 35.845／35.700 秒、GSIM 21.515／21.505 秒，GRH 耗时约 1.66 倍。基础批第一个 GSIM 样本的外层墙钟为 26.47 秒，程序内 Host time 为 22.296 秒，另一笔为 21.84／21.803 秒。这两笔的主机周期相差约 0.07%，均计入基础表。 [逐次运行](../../ptmp/firrtl-ingest/F47/results/runs/base/results.json)

## 前端与指令缓存

前端未能供给微操作造成的空派发槽为 GRH 816.82 G、GSIM 488.44 G。每条退休指令分别对应 8.71 和 6.75 个空槽，每主机周期分别为 4.48 和 4.50 个空槽。两侧每周期的空槽数接近，GRH 每条指令对应更多周期和更多空槽。 [前端计数汇总](../../ptmp/firrtl-ingest/F47/results/runs/frontend/summary.json)

I-cache 从系统内存或其他缓存取得的 64 字节行分别为 14.25 G 和 11.35 G，按每千条退休指令归一后分别为 152.0 和 156.9 次。从 L2 取得的行分别为 0.354 G 和 0.654 G，归一后分别为 3.78 和 9.04 次。两份 ELF 的 `.text` 分别为 99.38 MB 和 46.31 MB，相差 2.15 倍。这批事件计量填充次数，额外 CPI 在分支重定向、取指等待与后端等待之间的分布仍待定位。 [I-cache 计数汇总](../../ptmp/firrtl-ingest/F47/results/runs/icache/summary.json)

## 热点证据

按 F47 两份二进制的哈希匹配各自的历史 `perf record`，GRH 约 92.5% 的周期权重、88.1% 的分支权重落在 Compute 符号内，Commit 占约 5.9% 的周期权重。GSIM 约 98.7% 的周期权重落在 `SSimTop::subStep*`，该路径同时包含派发、计算与发布。GRH 的 Compute 样本覆盖活动位检查、分派、边界值发布及实际逻辑，现有符号粒度尚无法分摊各项开销。 [GRH 符号采样](../../ptmp/firrtl-ingest/F46/r13/benchmark/perf-profile/summary.json) · [GSIM 符号采样](../../ptmp/firrtl-ingest/F43/commit-share/line-build-profile/summary.json) · [GSIM 样本哈希](../../ptmp/firrtl-ingest/F43/commit-share/line-build-profile/registration.json)

## 复现

F47 复用 F46 第 13 轮容量 15 的 GRH 构建，以及 F43 用 F39 容量 15 生成模型编译的 GSIM 构建。两侧均使用 Clang 22、`-O3 -march=native -fno-strict-aliasing`、关闭 PGO，GSIM 另外保留 `-gline-tables-only`。GRH 和 GSIM 的二进制 SHA-256 分别为 `29796b9c144e7ad74a299427c5907cf41701919e847c49bba49045a4a7132113` 和 `9af3d4e086ea46c2a337689a8e60e3d02a45b772983dd381693aced9c399927d`。GSIM 生成模型缺少完整源码提交清单。当前 GSIM `63f60a3` 相对 `0d19852` 的修改集中在图快照导出。 [GRH 构建身份](../../ptmp/firrtl-ingest/F46/r13/benchmark/model/generation-identity.json) · [GSIM 构建命令](../../ptmp/firrtl-ingest/F43/commit-share/build.log) · [采样注册与哈希](../../ptmp/firrtl-ingest/F47/results/runs/registration.json)

从仓库根目录，用归档构建和新的输出目录运行。每笔试验保留 Make 命令、模拟器日志、外层计时和原始 `perf stat` CSV。

```sh
make --no-print-directory -f scripts/f47/Makefile perf \
  OUTPUT="$PWD/ptmp/firrtl-ingest/F47/recheck"
```
