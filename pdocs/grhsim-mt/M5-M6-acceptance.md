# GrhSIM-MT 香山 SV 验收

## M5 香山 SV 功能验收

使用 M0 的新版香山 `d2018eb9a`、同一份 CoreMark 镜像与 NEMU 参考模型，全部模型使用 RTL。原生工具的通信计分、postcut、PGO 校准、P2 超图生成和 code-page 加载测试通过。stage 1 的种子 0 模型完成 16,000 周期 DiffTest，退休 6,896 条指令。[原生工具与第一阶段记录](../../ptmp/grhsim-mt/briefs/M5-native-tools.md)

P22D 配置生成的六轴图含 302,261 个 ASC 节点和 598,543 条超边。静态选择保留 seed 4。PGO probe 在 16,000 周期预热后采样 84,000 周期，退出前退休 238,535 条指令。校准对 4,082,355 条操作记录中的 3,905,022 条建立直接或传播映射。[采样日志](../../ptmp/grhsim-mt/M5-driver/out/pgo/probe.log) · [校准记录](../../ptmp/grhsim-mt/M5-driver/out/pgo/calibration-report.json)

P2 的八个原始解均满足六轴容量，局部细化后的八个解均超容量。驱动保留可行的原始解 seed 2，km1 为 14,613,326。最终编译 8,035 个模型翻译单元，32 线程的 16,000 周期 DiffTest 退休 6,896 条指令。[P2 选择记录](../../ptmp/grhsim-mt/M5-driver/out-capacity/selection.json) · [最终 DiffTest](../../ptmp/grhsim-mt/M5-driver/logs/capacity-difftest.log)

## M6 等价与性能

最终 seed 2 模型以 32 线程、解绑核运行同一 CoreMark 镜像。八次均在 100,000 周期上限退出并通过 NEMU DiffTest，各退休 238,535 条指令。墙钟样本为 17.34、16.67、15.85、15.97、20.84、21.59、22.61、21.22 秒，区间为 15.85–22.61 秒。吞吐按 100,000 除以八次墙钟中位数计算。[运行日志](../../ptmp/grhsim-mt/M6-bench/pgo-seed2/) · [M0 对照](M0-baseline.md)

| 指标 | M0 基线 | M6 seed 2 |
| --- | ---: | ---: |
| 墙钟中位数（秒） | 12.985 | 19.09 |
| 吞吐（kcycles/s） | 7.70 | 5.24 |
| 模型翻译单元 | 7,976 | 8,035 |
| 执行单元 | 32 | 32 |
| 单次求值单元 | 20 | 30 |
| 跨单元下降沿边 | 0 | 0 |
| 其余由 guard 处理的跨单元边 | 4 | 1 |
| `part_0` 单步求值中位数（µs） | 51.04 | 78.23 |

M6 的 5.24 kcycles/s 为 M0 的约 68%，低于 7.47 kcycles/s 验收线。M0 `reg-to-mem` 合并 693 组、50,227 行。该 M6 模型合并 4 组、16 行，`part_0` 找到 426 个锚点，该分区的合并数为 0。[最终重放日志](../../ptmp/grhsim-mt/M5-driver/out-capacity/initial/replay.log)

### 恢复分区内 `reg-to-mem` 后复测

固定检查点、seed 2 分区标签、2,048 位边界上限及发射选项。关闭分区局部的声明符号保留。带 PGO 标记的状态声明可参加合并，活动读写口保留原操作标识。重放后恢复 3,880 组、92,094 行及 5,956 个直接索引。`part_0` 恢复 382 组、7,010 行，`part_26` 恢复 208 组、13,393 行。`grh.verify` 通过。补丁生效后，有无 PGO 标记的小型模型与原模型的 360 条采样轨迹逐字节一致。[固定重放](../../ptmp/grhsim-mt/M6-reg-to-mem/seed2-exact-replay.log) · [标记对拍](../../ptmp/grhsim-mt/M6-reg-to-mem/focused-verify.log)

八轮使用更新的 DiffTest 启动序列，复位时多一次时钟低电平求值。八轮均通过 100,000 周期 DiffTest，各退休 238,535 条指令。墙钟样本为 26.16、24.73、25.16、25.12、25.42、25.30、25.70、25.53 秒。墙钟中位数 25.36 秒，吞吐 **3.94 kcycles/s**。跨单元下降沿边仍为 0，单次求值单元仍为 30，翻译单元由 8,035 减至 8,011。[复测与汇总](../../ptmp/grhsim-mt/M6-reg-to-mem/seed2-exact-benchmark.log)

`part_0` 求值中位数由 78.23 增至 92.73 µs，`part_26` 由 54.08 增至 115.07 µs，后者在八轮中均为最慢分区。`part_26` 的 eval 翻译单元从 5,173 增至 173,874 行。合并把独立标量写口改成同一状态的行写口，当前后端将这些写口移入 `commit_ordered_writes` 并逐口检查事件、使能和行激活。需要验证可证明行区间不相交的写入走普通提交分组后，能否恢复耗时；动态下标、填充及重叠写入仍依赖 `writerOrder`。[复测日志](../../ptmp/grhsim-mt/M6-reg-to-mem/seed2-exact/benchmark/)

### 静态非重叠行写入

若状态的所有写口均选中不同的固定叶行，发射器沿用普通提交调度。其余多写口状态按 `writerOrder` 提交。固定 seed 2 再次重放时，`part_26` 的 13,393 个写口回到五个按事件分派的提交批次，161 个计算翻译单元逐字节一致，eval 翻译单元降至 4,961 行。全部行写口保留相同的读者激活逻辑。追加的定向用例核对固定行写入和重叠写入，更新后的 `make test_wolvrix` 通过 127/127。[固定重放](../../ptmp/grhsim-mt/M6-reg-to-mem/seed2-disjoint-replay.log) · [全量回归](../../ptmp/grhsim-mt/M6-reg-to-mem/disjoint-all-wolvrix.log)

八次 100,000 周期 DiffTest 均通过。墙钟中位数 23.885 秒，吞吐 **4.19 kcycles/s**。`part_26` 单步求值中位数从 115.07 降至 59.49 µs。`part_0` 再次成为最慢分区，求值中位数为 98.01 µs。三组都低于 M0 的验收线。[八次复测](../../ptmp/grhsim-mt/M6-reg-to-mem/seed2-disjoint-benchmark.log)

P22D 默认保留声明符号，仍允许合并未受保护的状态。冻结香山默认重放通过 `grh.verify`，合并 4 组、16 行，保留 30 个单次求值单元。原模型与重建模型的 8,133 个 C++ 源、头文件和 Makefile 中，8,125 个逐字节一致。差异集中在 `part_1`、`part_3`、`part_25` 的四组合并状态。重建后 32 线程再次通过 100,000 周期 DiffTest。[默认重放](../../ptmp/grhsim-mt/M6-reg-to-mem/seed2-default-replay.log) · [默认模型 DiffTest](../../ptmp/grhsim-mt/M6-reg-to-mem/seed2-default/runs/difftest.log)

默认模型单独复测八次，均通过 100,000 周期 DiffTest。墙钟中位数 21.32 秒，吞吐 **4.69 kcycles/s**，`part_0` 在八次均为最慢分区，求值中位数 95.36 µs。早先 5.24 kcycles/s 模型的 `part_0` 生成源码相同，因此跨批耗时差还需用同轮交替对照确认。[默认模型复测](../../ptmp/grhsim-mt/M6-reg-to-mem/seed2-default-benchmark.log)

分区局部的扩大合并可用 `XS_P22D_ARGS='--model-option WOLVRIX_REPCUT_REG_TO_MEM_MERGE_DECLARED=1'` 重现。小型原生重放分别验证了默认保留和带 PGO 标识的显式合并。原生执行计划检查接受固定行写入，并能处理带语义树的 FIRRTL 检查点。[选项回归](../../ptmp/grhsim-mt/M6-reg-to-mem/test-declared-mode-final.log) · [执行计划回归](../../ptmp/grhsim-mt/M6-reg-to-mem/test-schedule-plan.log)
