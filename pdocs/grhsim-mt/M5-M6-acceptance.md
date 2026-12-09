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

固定检查点、seed 2 分区标签、2,048 位边界上限及发射选项。关闭分区局部的声明符号保留，并允许 PGO 操作标识随声明改写，重放后恢复 3,880 组、92,094 行及 5,956 个直接索引。`part_0` 恢复 382 组、7,010 行，`part_26` 恢复 208 组、13,393 行。`grh.verify` 通过。补丁生效后，有无 PGO 标记的小型模型与原模型的 360 条采样轨迹逐字节一致。[固定重放](../../ptmp/grhsim-mt/M6-reg-to-mem/seed2-exact-replay.log) · [标记对拍](../../ptmp/grhsim-mt/M6-reg-to-mem/focused-verify.log)

八轮使用更新的 DiffTest 启动序列，复位时多一次时钟低电平求值。八轮均通过 100,000 周期 DiffTest，各退休 238,535 条指令。墙钟样本为 26.16、24.73、25.16、25.12、25.42、25.30、25.70、25.53 秒。墙钟中位数 25.36 秒，吞吐 **3.94 kcycles/s**。跨单元下降沿边仍为 0，单次求值单元仍为 30，翻译单元由 8,035 减至 8,011。[复测与汇总](../../ptmp/grhsim-mt/M6-reg-to-mem/seed2-exact-benchmark.log)

`part_0` 求值中位数由 78.23 增至 92.73 µs，`part_26` 由 54.08 增至 115.07 µs，后者在八轮中均为最慢分区。`part_26` 的 eval 翻译单元从 5,173 增至 173,874 行。合并把独立标量写口改成同一状态的行写口，当前后端将这些写口移入 `commit_ordered_writes` 并逐口检查事件、使能和行激活。需要验证可证明行区间不相交的写入走普通提交分组后，能否恢复耗时；动态下标、填充及重叠写入仍依赖 `writerOrder`。[复测日志](../../ptmp/grhsim-mt/M6-reg-to-mem/seed2-exact/benchmark/)
