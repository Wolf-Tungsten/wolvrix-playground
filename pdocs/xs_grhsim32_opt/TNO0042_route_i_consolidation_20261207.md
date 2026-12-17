# TNO0042 · 回到 I5 并保留通用修复

**静态路线回到 I5。** 在同一版本的 Clang 19.1.1 下，清理版相对冻结 I5 为 0.9966×，三负载配对墙钟差为 +23、+28、−6 ms。为恢复较短的构建周期，撤掉 Route J/K/L 的成组搜索、自动浅表拆分和实际数组二次重放。

| 负载 | I5 秒 | 清理版 Clang 19 秒 | 清理版 Clang 19 加速 | 清理版 Clang 19 胜场 | 清理版 LLVM 23.1.2 秒 | 清理版 LLVM 23.1.2 加速 | 清理版 LLVM 23.1.2 胜场 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| CoreMark | 4.6528 | 4.6616 | 0.9950× | 2/6 | 4.9577 | 0.9417× | 0/6 |
| MicroBench | 4.2434 | 4.2757 | 0.9936× | 2/6 | 4.6309 | 0.9225× | 0/6 |
| Linux | 5.5505 | 5.4905 | 1.0012× | 3/6 | 5.8046 | 0.9527× | 0/6 |

## 保留的通用改进

- 修复递归写回时节点引用失效，详见 [TNO0036](./TNO0036_route_l1_guard_masks_20261205.md)。
- 保留接收端拉取时的脏标志短路和宽端口时钟低电平证明，减少下降沿检查成本。
- 在 [clock_gate_fold.cpp](../../wolvrix/lib/transform/clock_gate_fold.cpp) 统一等价的一位常量。折叠锁存器从 99 增至 102 个，可单次求值的分区从 28 增至 30 个。
- [reg_to_mem.cpp](../../wolvrix/lib/transform/reg_to_mem.cpp) 使用只读操作数视图，实测该 pass 从 8.08 降至 5.22 s。保留 [重放工具](../../scripts/repcut_grhsim_partition.cpp) 的 `--postcut-reg-to-mem-report`，按需导出切后结果。

## 构建口径和工具链

node029 从共享 `memory.json` 至可执行文件，Clang 19、128 路并发、对象缓存零命中。建图及导出 1,161.68 s，八候选求解与打分 25.53 s，选种和精调 34.70 s，重放发射 202.26 s，编译链接 129.27 s，合计约 **1,553.5 s**。L2 固定选表的对应阶段约 2,485 s。两者均不含 RTL 前端。

这一轮的 LLVM 23.1.2 触发禁用 SLP 的编译保护。其耗时差包含编译器及优化选项的影响。后续 [TNO0046](./TNO0046_p22d_communication_20261208.md) 和 [TNO0066](./TNO0066_wall_j_reproduction_20261217.md) 改用修复版 LLVM 23.1.7。历史草稿的工具链建议仅适用于本场。

node030 CPU 96–127，100k 三负载共 54 次。三臂每负载 99,999 条 DiffTest 一致，1T/32T 的 35,064 条 PERF 无差异。当轮子仓 CTest 134/134、工具 CTest 2/2、Python 34/34。

[随档样本](./data/TNO0042_i5_clean_samples.csv) · [原始草稿](../draft/route-i-consolidation-20261207.md) · [构建记录](../../build/route-i-clean-20261207/compile-timings.json) · [审计](../../build/route-i-clean-20261207/audit.json) · [功能核验](../../build/route-i-clean-20261207/verify.json)

---

[上一条 · TNO0041](./TNO0041_route_l4_cold_prior_20261206.md) · [总索引](./README.md) · [下一条 · TNO0043](./TNO0043_binary_grh_build_20261207.md)
