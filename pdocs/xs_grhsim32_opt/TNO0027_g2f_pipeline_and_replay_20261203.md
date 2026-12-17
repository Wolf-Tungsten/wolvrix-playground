# TNO0027 · G2f 的正式入口、线程安全与构建路径

G2f 之后先解决了两个影响实验可信度的问题。构建命令要能明确记录究竟启用了哪些优化，32 个工作线程并发输出的 PERF 行也要能逐条比对。本轮把实验选项接入独立的 Make 目标，保留原始五个模型选项均为 RTL 的普通入口。

## 如何读旧实验

- [Makefile](../../Makefile) 中 `xs_grhsim` 走功能路径。`xs_grhsim_g2f` 选择 BPU、ROB 写回元数据和 DiffRat 三个 CModel，启用银行化、单屏障目标与后切精调。`grhsim32_g2f_perf_plan` 只打印计划。后续新增的接收端拉取和时钟复制也已进入今天的 G2f 目标，重跑这个名字不能还原 [TNO0026](./TNO0026_emitter_coopt_parallel_emit_and_fused_postcut_20261203.md) 的二进制。
- [grhsim32.py](../../scripts/grhsim32.py) 清理环境中的发射选项，再应用配置和显式参数。选种与局部迁移使用同一融合目标。复用模型时应核对 `configuration.json` 和实际二进制哈希。
- [grhsim_cpp.cpp](../../wolvrix/lib/emit/grhsim_cpp.cpp) 的 `grhsim_shared_stdio_mutex` 保护共享输出。整条记录的完整性和多个分区打印的先后顺序是两件事。验收比较 PERF 记录多重集，保留同键重复项。
- [RepCut 包](../../wolvrix/lib/emit/verilator_repcut_package.cpp) 的延迟下降沿分析也检查无返回值的副作用。宿主在观测状态前调用 `flush_deferred_step()`，LightSSS 子进程通过 `atClone()` 重建工作线程，见 [emu.cpp](../../testcase/xiangshan/difftest/src/test/csrc/emu/emu.cpp) 和 [包测试](../../wolvrix/tests/emit/test_emit_grhsim_repcut_package.cpp)。

## 编译路径

[重放程序](../../scripts/repcut_grhsim_partition.cpp) 用 `--emit-package` 和 `--no-store-json` 将切后图直接交给发射器，省去中间约 4.61 GB 的 `partitioned.json` 写出和重读。前端与选定的 MemToReg 可以串联，缩减图由原生工具直接写出。编译按文件规模调度，多个分区并行建立预编译头。

| 早期 G2f 工程对照 | 旧路径 | 改造后 |
| --- | ---: | ---: |
| RepCut 物化，不含输入解析 | 170.00 s | 68.90 s |
| 重放和发射合计，含读取 | 331.47 s | 190.50 s |
| 编译与归档 | 74.91 s | 25.31 s |

表中是 12 月 3 日构建记录的不同计时区间，前两行重叠。旧编译有约 8% 对象命中，新编译为 7,841 个单元全冷编。缓存、临时盘和并发条件有差异，不能把这些数字相加或与后来的完整后端构建直接相比。旧包可查 [G2f 构建摘要](../../build/route-g-emitter-and-postcut-20261203/route-g-build-summary.json)。此处无新增整机加速结论。

最终默认把临时 PCH 和对象放到本机 `/tmp`，编译完成后清理。`XS_TMP_SCRATCH=0` 或 `--no-tmp-scratch` 可关闭，`--compile-scratch-dir` 可指定另一目录。后续二进制 IR 见 [TNO0043](./TNO0043_binary_grh_build_20261207.md)。

---

[上一条 · TNO0026](./TNO0026_emitter_coopt_parallel_emit_and_fused_postcut_20261203.md) · [总索引](./README.md) · [下一条 · TNO0028](./TNO0028_route_h_receiver_pull_20261204.md)
