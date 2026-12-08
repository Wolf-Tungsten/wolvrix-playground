# Route L Step 2d · L3c 接收字计价与迁出资格

cluster 评分按每个活跃接收字 10 个原语计价，其中 pull 比较与拷贝占 5 个，eval 中的差分检测和基线回写占 5 个。发送仍计 4 个。两段的字面计数用于静态排序，未用机器码时间拟合。普通分区只要高于本轮均值即可作为迁出源，候选仍按源负载名次加权，接收上尾、全局容量及完整组门禁继续生效。

## 编译前锁种

冻结 POSTCUT3 的 SHA-256 为 `4e9c507ac596e93a30846bc8f1f49c433788c75b20e737bf3e8ebcb2548397e4`。沿用 F1 的八个可行起点和 32 个普通分区。按同一 objective 排序后重放存储门禁，锁定 seed6，分配 SHA-256 为 `d7657a8d0bda8de21b35be29b0206db4db375c1fb4d5ed2d8e30c090eba6889f`。

| 起点 | objective | 最大 staticFull |
| --- | --- | --- |
| seed6 | 193,216.9 | 283,087 |
| seed4 | 197,914.3 | 349,950 |
| seed5 | 199,463.6 | 326,468 |
| seed1 | 201,451.0 | 321,634 |
| seed7 | 201,938.0 | 310,733 |
| seed0 | 208,006.5 | 304,634 |
| seed3 | 210,679.3 | 321,955 |
| seed2 | 211,890.9 | 304,869 |

最大 scalarFootprint 为 183,466，最大物理接收字数 4,134。重聚 48 组，拆散 0 组。切后实际生成 625 个数组、29,122 行。

| 分区 | 最终迁出 / 迁入原子 | staticFull | scalarFootprint |
| --- | --- | --- | --- |
| P13 | 524 / 41 | 154768 | 111970.0 |
| P21 | 0 / 424 | 224922 | 160259.0 |
| P24 | 21 / 84 | 243352 | 181205.0 |
| P26 | 40 / 376 | 248962 | 182865.0 |
| P31 | 1027 / 2 | 267884 | 127668.0 |

## node030 正式计时

每个负载 100,000 周期。wall 为各臂六次外部进程秒数的中位数。配对列依次给出基线/L3c 比值、基线减 L3c 的秒数及胜场，比值与差值均先在同组计算。

| 负载 | I5 wall | L2 wall | L3c wall | 相对 I5 | 相对 L2 |
| --- | --- | --- | --- | --- | --- |
| coremark | 4.8250 | 5.0869 | 5.1355 | 0.9395× / -0.3105 / 0/6 | 0.9905× / -0.0486 / 1/6 |
| microbench | 4.3912 | 4.4676 | 4.4765 | 0.9824× / -0.0796 / 1/6 | 0.9926× / -0.0326 / 2/6 |
| linux | 5.7166 | 6.0260 | 5.9837 | 0.9593× / -0.2453 / 0/6 | 1.0013× / +0.0082 / 3/6 |

各阶段及分区 eval 单位为秒，每行是六次中位数。part_sum 是 32 核累计 eval，barrier_slack 是 part_eval 减去最慢 worker eval。

| 负载 | 臂 | host | part_eval | slack | part_sum | global_update | P13 | P21 | P24 | P26 | 最慢分区 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| coremark | I5 | 4.735 | 4.520 | 1.208 | 63.113 | 0.006 | 0.640 | 2.414 | 2.614 | 0.929 | P17×6 |
| coremark | L2 | 4.996 | 4.810 | 1.146 | 64.195 | 0.004 | 3.288 | 3.670 | 3.401 | 3.036 | P21×6 |
| coremark | L3c | 5.008 | 4.823 | 1.221 | 63.866 | 0.005 | 3.058 | 3.060 | 3.594 | 3.407 | P16×2, P24×4 |
| coremark | L3b（上轮） | 4.601 | 4.426 | 0.762 | 57.908 | 0.004 | 3.663 | 2.940 | 3.124 | 3.098 | P13×6 |
| microbench | I5 | 4.304 | 4.114 | 1.177 | 55.098 | 0.004 | 0.576 | 2.252 | 2.348 | 0.926 | P17×6 |
| microbench | L2 | 4.376 | 4.203 | 1.189 | 55.374 | 0.004 | 3.012 | 2.975 | 2.833 | 2.504 | P21×2, P13×4 |
| microbench | L3c | 4.393 | 4.227 | 1.224 | 54.982 | 0.009 | 2.756 | 2.410 | 2.977 | 2.812 | P24×4, P16×2 |
| microbench | L3b（上轮） | 4.120 | 3.960 | 0.658 | 50.662 | 0.005 | 3.308 | 2.317 | 2.622 | 2.599 | P13×6 |
| linux | I5 | 5.625 | 5.365 | 1.113 | 81.100 | 0.005 | 0.819 | 3.143 | 3.474 | 1.313 | P17×6 |
| linux | L2 | 5.938 | 5.714 | 1.192 | 81.123 | 0.004 | 4.061 | 4.540 | 4.404 | 3.882 | P21×5, P24×1 |
| linux | L3c | 5.890 | 5.665 | 1.049 | 80.512 | 0.013 | 3.743 | 3.844 | 4.604 | 4.465 | P24×6 |
| linux | L3b（上轮） | 5.539 | 5.320 | 0.830 | 75.045 | 0.004 | 4.485 | 3.776 | 4.115 | 4.135 | P13×6 |

P13 在上轮 L3b 的 18/18 组最慢，本轮 L3c 为 0/18。P24 接替了其中 14 组，P16 占另外 4 组。同场对比 L2，Linux 的 P13、P21 中位 eval 分别减少 0.318 s、0.696 s，但 P24 与 P26 分别增加 0.200 s、0.583 s。32 核累计 eval 的中位数在三负载均有所下降，屏障依次等待当拍仍在工作的分区，累计节省只能部分转化为 walltime。两项改动共同启用，本轮测得的是组合效果。

## 跨轮 L3b 对照

两轮共有冻结 L2。末列为两轮各自相对 L2 的同组加速比之比，超过 1 表示 L3c 方向更快。两版本分属不同测量轮次，仍有跨轮系统波动。

| 负载 | 上轮 L3b wall | 上轮 L2/L3b | 本轮 L2/L3c | 经 L2 归一化 |
| --- | --- | --- | --- | --- |
| coremark | 4.6854 | 1.0071 | 0.9905 | 0.9835 |
| microbench | 4.2101 | 0.9969 | 0.9926 | 0.9957 |
| linux | 5.6241 | 0.9972 | 1.0013 | 1.0041 |

## 验证与准入

54 个正式样本覆盖三负载各六种顺序。排除 26 次整组尝试。CPU96–127 和同胞 CPU288–319 启动前最低逐核空闲率分别为 99.505%、99.005%，运行中同胞核最低 99.336%。工作核运行时执行仿真。293 份 NUMA 快照受检私有远端页为零，2 MiB 代码大页覆盖 100%。正式计时开启 NEMU DiffTest，关闭 ASLR 与轨迹落盘。

Ubuntu Clang 19.1.1，54 个 harness 对象与 I5 逐字节一致。三负载各 99,999 条 DiffTest 记录的哈希和终点签名一致。CoreMark 串行和 atomic32 各 35,064 项计数器零差异。

Ubuntu Clang 19.1.1 全量 CTest 134/134，原生工具 4/4，Python 45/45。首次全量回归的 PATH 同时包含另一版本 clang++，导致编译器兼容性探针失败。固定 /usr/bin 优先后整套重新通过。非 cluster 冻结分配 JSON 与历史文件逐字节相同。配置、Makefile 和受保护头文件均已核验哈希。

## 复现与原始数据

[run.sh](../../build/route-l-step2d-unblock-20261206/run.sh) · [ledger-identity.json](../../build/route-l-step2d-unblock-20261206/ledger-identity.json) · [selection-lock.json](../../build/route-l-step2d-unblock-20261206/selection-lock.json) · [S0/ranking.json](../../build/route-l-step2d-unblock-20261206/S0/ranking.json) · [compatibility.json](../../build/route-l-step2d-unblock-20261206/compatibility.json) · [runs.csv](../../build/route-l-step2d-unblock-20261206/runs.csv) · [partitions.csv](../../build/route-l-step2d-unblock-20261206/partitions.csv) · [timing-summary.json](../../build/route-l-step2d-unblock-20261206/timing-summary.json) · [audit.json](../../build/route-l-step2d-unblock-20261206/audit.json) · [verify.json](../../build/route-l-step2d-unblock-20261206/verify.json) · [L3c-perf-parity.json](../../build/route-l-step2d-unblock-20261206/L3c-perf-parity.json) · [native.log](../../build/route-l-step2d-unblock-20261206/native.log) · [wolvrix-ctest.log](../../build/route-l-step2d-unblock-20261206/wolvrix-ctest.log) · [python.log](../../build/route-l-step2d-unblock-20261206/python.log) · [route-l3c.patch](../../build/route-l-step2d-unblock-20261206/route-l3c.patch) · [route-l3b-to-l3c.patch](../../build/route-l-step2d-unblock-20261206/route-l3b-to-l3c.patch)
