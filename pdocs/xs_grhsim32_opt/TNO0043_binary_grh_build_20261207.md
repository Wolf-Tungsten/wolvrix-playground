# TNO0043 · 前端、建图与二进制 GRH 检查点

**对同一轮改进后的建图工具，读取 JSON 用时 270.05 s，读取二进制 GRH 用时 199.55 s。** 两条路径的初始图、缩减图、隔离表与后切成本模型四项 SHA-256 逐一相同。前一轮建图耗时 1,161.68 s，期间还改进了算法与数据结构。

| 环节 | 历史 I5 清理版 | 第一阶段 | 第二阶段 |
| --- | ---: | ---: | ---: |
| 前端及写图 | 约 1,077 s | 444.85 s | 419.64 s |
| 建图及模型导出 | 1,161.68 s | 710.55 / 878.36 s | 199.55 s |
| 固定 I5 清理版重放与发射 | 202.26 s | 未单测 | 105.18 s |

历史前端取共用流程的估算，第一阶段取程序内部计时，第二阶段取外部墙钟。负载和计时区间不同，不把不同时段的最优单项相加当作一次冷编成绩。

## 影响哪些环节

1. [图操作](../../wolvrix/lib/core/grh.cpp) 维护高扇出使用者位置，减少全量回扫和重复扩容。简化、常量折叠和状态溯源使用只读视图。前端、建图与重放分别记录各 pass 的耗时。
2. [二进制读写](../../wolvrix/lib/core/grh_binary.cpp) 按文件头识别 GRH。约 706 MB 的 `memory.grhb` 避免重复解析多 GB JSON，旧 JSON 路径仍可读。
3. [事件活动分析](../../tools/grhsim32/trigger_context_activity.hpp) 缓存时钟锥和事件值，切分导出减少重复构造读者集合。[调度](../../wolvrix/lib/transform/activity_schedule.cpp) 用紧凑邻接表和增量成员跟踪降低遍历成本。

重放内部计时 103.00 s，其中读取图 6.84 s、RepCut 65.15 s、RegToMem 5.14 s、发射包 19.91 s。生成 7,800 个 C++ 文件和 65 个头文件，核对可执行代码差异为零。此项是构建等价性检查，未将其换算为仿真吞吐收益。

[随档哈希和分段时间](./data/TNO0043_grhb.json) · [前端计时](../../build/phase1-compile-bench-20261207/frontend_v2/run.log) · [建图首轮](../../build/phase1-compile-bench-20261207/initial_graph/run.log) · [建图复核](../../build/phase1-compile-bench-20261207/initial_graph_v2/run.log) · [第二阶段汇总](../../build/phase2-compile-bench-20261207/summary.json)

---

[上一条 · TNO0042](./TNO0042_route_i_consolidation_20261207.md) · [总索引](./README.md) · [下一条 · TNO0044](./TNO0044_pgo_local_and_global_20261208.md)
