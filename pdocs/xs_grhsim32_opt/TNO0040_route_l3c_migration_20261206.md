# TNO0040 · L3c · 接收计价与迁出资格

**L3c 让 P13 脱离长尾，但没有普遍缩短墙钟。** 对 L2 为 0.9948×，6/18 胜。CoreMark 和 MicroBench 分别多用约 49、33 ms，Linux 少约 8 ms。

| 负载 | I5 秒 | L2 秒 | L2 加速 | L2 胜场 | L3c 秒 | L3c 加速 | L3c 胜场 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| CoreMark | 4.8250 | 5.0869 | 0.9521× | 0/6 | 5.1355 | 0.9395× | 0/6 |
| MicroBench | 4.3912 | 4.4676 | 0.9912× | 0/6 | 4.4765 | 0.9824× | 1/6 |
| Linux | 5.7166 | 6.0260 | 0.9530× | 0/6 | 5.9837 | 0.9593× | 0/6 |

## 改变迁出资格后的负载转移

用拉取比较、拷贝、求值差分和基线回写的静态原语数估算每个活跃接收字。高于当轮均值的普通分区均可作为迁出源，保留接收上限和成组要求。仍选 seed 6，重聚 48 组，实际转换 625 个数组、29,122 行。

L3b 上 P13 是全部 18 组的累计最慢核。L3c 上 P24 占 14 组，P16 占 4 组。以同场 L2 为基准，Linux 的 P13、P21 中位分别减少 0.318、0.696 s，P24、P26 增加 0.200、0.583 s。不同轮次的 L3b 和 L3c 仅可通过共同对照比较趋势。

[分区数据](../../build/route-l-step2d-unblock-20261206/partitions.csv) · [模型一致性](../../build/route-l-step2d-unblock-20261206/ledger-identity.json)

## 核验与成本

模型冷编 78.73 s，链接 2.06 s。

node030，NUMA 1，每个负载 100,000 周期、六组三臂排列。三负载每臂 99,999 条 DiffTest 轨迹一致，新增方案的单线程和 32 线程各 35,064 条 PERF 记录通过核对。

[随档样本](./data/TNO0040_route_l3c_samples.csv) · [原始草稿](../draft/route-l-step2d-unblock-20261206.md) · [计时审计](../../build/route-l-step2d-unblock-20261206/audit.json) · [轨迹摘要](../../build/route-l-step2d-unblock-20261206/verify.json) · [本地实验目录](../../build/route-l-step2d-unblock-20261206)

---

[上一条 · TNO0039](./TNO0039_route_l3b_wakeup_20261205.md) · [总索引](./README.md) · [下一条 · TNO0041](./TNO0041_route_l4_cold_prior_20261206.md)
