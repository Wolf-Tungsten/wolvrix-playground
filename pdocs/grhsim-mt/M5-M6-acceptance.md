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

### 固定分区的提交阶段排查

M0 和默认 seed 2 各采样两次，交替运行。按 `cycles:u` 采样周期加权，`part_0` 提交阶段从 M0 的 4.68–6.93 Gcycles 增至 seed 2 的 16.85–19.67 Gcycles，其中有序写口占 4.33–4.67 Gcycles。整机样本中 52.5%–58.7% 落在等待完成 epoch 的自旋指令，整机采样比例受分区间等待时间影响。两对采样的墙钟结果也未给出相同的快慢顺序。[采样数据](../../ptmp/grhsim-mt/M6-profile/)

相邻有序写口共享一次已采样的事件判断，保持 `writerOrder`、逐写口使能和读者激活。固定 seed 2 重放通过 `grh.verify`，`part_0` 的 1,152 个上升沿判断合并为一个。8,035 个翻译单元中有 7 个求值文件变化。交错事件和数组写序回归通过。首次 32 线程整机运行通过 100,000 周期 DiffTest，退休 238,535 条指令。[重放日志](../../ptmp/grhsim-mt/M6-profile/seed2-event-guard-replay.log) · [定向回归](../../ptmp/grhsim-mt/M6-reg-to-mem/ordered-event-focused.log) · [DiffTest](../../ptmp/grhsim-mt/M6-reg-to-mem/seed2-event-guard/runs/difftest.log)

三组模型在同一批内轮换运行，每组八次。24 次均使用 32 线程、关闭绑核、通过 100,000 周期 DiffTest，各退休 238,535 条指令。共享事件判断的吞吐在这一批内变化约 −1.0%。[交替测速](../../ptmp/grhsim-mt/M6-profile/event-guard-benchmark.log)

| 模型 | 墙钟中位数（秒） | 吞吐（kcycles/s） | `part_0` 求值中位数（µs） |
| --- | ---: | ---: | ---: |
| M0 重跑 | 13.33 | 7.50 | 51.16 |
| 默认 seed 2 | 16.20 | 6.17 | 66.63 |
| seed 2，共享有序写口事件判断 | 16.37 | 6.11 | 68.00 |

M0 和 seed 2 的 `part_0` 都使用融合求值，且原子分区固定。每轮扫描的八字节激活组由 70 增至 71。旧模型对 7,033 个标量写口生成了 1,737 个同读者提交组。迁移后普通 `grh.registerWritePort` 隐式使用全掩码，现有 matcher 只识别 `grh.registerWriteMaskPort`，`part_0` 的分组数为零。[原有分组逻辑](../../wolvrix/lib/emit/grhsim_cpp.cpp)

允许隐式全掩码的标量写口进入原有分组后，`part_0` 的 6,860 个写口形成 1,627 组。定向执行计划回归覆盖显式全掩码、隐式全掩码、部分掩码及提交时计算的数据。与共享事件判断的模型交替各跑八次，16 次 DiffTest 全过。墙钟中位数由 20.875 变为 21.28 秒，吞吐由 4.79 变为 4.70 kcycles/s，`part_0` 求值由 89.63 变为 93.25 µs。分组恢复了旧代码生成路径，实测吞吐没有提升。[重放日志](../../ptmp/grhsim-mt/M6-profile/seed2-same-reader-replay.log) · [交替测速](../../ptmp/grhsim-mt/M6-profile/same-reader-benchmark.log)

冷分支布局也接纳隐式全掩码的标量写口。另一个实验利用已采样的事件和读者活动位图决定是否继续求值，从 `part_0` 的六个常规提交批次省去 12,678 处标记写入。该实验的定向仿真覆盖派生时钟在同一次 `eval()` 内传播、边沿只消费一次，以及无事件锁存器触发下一轮求值。[冷分支 DiffTest](../../ptmp/grhsim-mt/M6-reg-to-mem/seed2-cold-guards/runs/difftest.log) · [活动位图 DiffTest](../../ptmp/grhsim-mt/M6-reg-to-mem/seed2-continuation/runs/difftest.log)

四个模型各运行八次，轮换运行顺序。32 次 100,000 周期 DiffTest 均通过，各退休 238,535 条指令。三个迁移模型均记录 100,058 次分派和 100,046 个融合对。[交替测速和逐轮计时](../../ptmp/grhsim-mt/M6-profile/cold-continuation-benchmark.log)

| 模型 | 墙钟中位数（秒） | 吞吐（kcycles/s） | `part_0` 求值中位数（µs） |
| --- | ---: | ---: | ---: |
| M0 重跑 | 13.300 | 7.52 | 51.86 |
| 同读者分组 | 15.980 | 6.26 | 66.87 |
| 同读者分组、冷分支提示 | 13.740 | **7.28** | 53.63 |
| 同读者分组、冷分支提示、活动位图实验 | 14.445 | 6.92 | 58.37 |

该轮冷分支版本的吞吐为 M0 的 96.8%，距正式 7.47 kcycles/s 验收线差 0.19 kcycles/s。活动位图实验结束后撤回。冷分支版本的 Wolvrix 全量回归通过 127/127。[全量回归](../../ptmp/grhsim-mt/M6-profile/test-wolvrix.log)

对共享同一事件的有序数组写口沿用冷分支提示，保持 `writerOrder` 和逐口读者激活。固定 seed 2 的重放只需重新编译 8,035 个翻译单元中的一个，`part_0` 产生 1,152 处数组使能提示。M0、原冷分支版本和增加数组提示的版本各运行八次，24 次均通过 100,000 周期 DiffTest。三个版本的吞吐中位数分别为 7.22、6.83 和 7.04 kcycles/s。数组版本相对同轮原冷分支版本提升 3.1%，达到同轮 M0 的 97.5%。该批次的绝对吞吐仍低于 7.47 kcycles/s。[重放日志](../../ptmp/grhsim-mt/M6-profile/seed2-ordered-cold-replay.log) · [交替测速](../../ptmp/grhsim-mt/M6-profile/ordered-cold-benchmark.log)

第二轮对照验证了按连续 4 或 8 个同事件布尔使能跳过全禁用的写口块。`part_0` 生成 145 个块，覆盖 1,036 个写口；定向测试覆盖混合边沿、全禁用和部分启用的重叠写入。M0、数组提示版本和使能块版本各运行八次，24 次 DiffTest 均通过，吞吐分别为 7.23、7.28 和 7.13 kcycles/s。数组提示版本的 `part_0` 求值为 52.81 µs，使能块版本为 53.79 µs。工作区保留数组提示，撤回使能块实验。[定向回归](../../ptmp/grhsim-mt/M6-profile/ordered-array-block-fixture/candidate-fixture.log) · [交替测速](../../ptmp/grhsim-mt/M6-profile/ordered-blocks-benchmark.log)

保留冷分支提示，单独关闭标量同读者分组再测。M0、当前 seed 2 和关闭分组的模型各运行八次，24 次 100,000 周期 DiffTest 全部通过。吞吐中位数分别为 7.40、7.19 和 7.19 kcycles/s，维持 P22D 的同读者分组设置。[交替测速](../../ptmp/grhsim-mt/M6-profile/cold-no-same-reader-benchmark.log)

### 正式吞吐验收

最终 seed 2 保留标量分组、相邻有序写口共用事件判断和冷分支提示。M0、最终 seed 2 和仅在冻结生成源码中试验的宽写口扫描原型各运行八次。24 次均使用 32 线程、关闭绑核，通过 100,000 周期 NEMU DiffTest。每次退休 238,535 条指令，核内周期为 99,996，结束 PC 为 `0x80000cde`。[交替测速及逐轮计时](../../ptmp/grhsim-mt/M6-profile/ordered-affine/benchmark.log)

| 模型 | 墙钟中位数（秒） | 吞吐（kcycles/s） | `part_0` 求值中位数（µs） |
| --- | ---: | ---: | ---: |
| M0 重跑 | 12.915 | 7.743 | 51.276 |
| 最终 seed 2 | 13.155 | **7.602** | 55.650 |
| 宽写口扫描原型 | 13.055 | 7.660 | 53.656 |

最终 seed 2 高于 7.47 kcycles/s 的正式验收线，达到同轮 M0 的 98.18%。八次墙钟分别为 17.07、12.79、13.23、13.16、13.01、13.01、13.15、13.55 秒。宽写口扫描原型只改动一个生成的翻译单元，吞吐提高 0.77%，保留为实验产物。[原型记录](../../ptmp/grhsim-mt/M6-profile/agent-analysis.md)

用包含 M7 有序写口拆分的最终发射器重新重放 seed 2，`grh.verify` 通过。将新旧生成包按文件逐字节比较，8,134 个生成文件全部一致，包括 8,035 个 C++ 翻译单元和构建清单。仍有 32 个单元，其中 30 个单次求值，跨单元下降沿边为零。测速包与最终发射器在同一冻结输入和配置下产出相同源码。[最终重放](../../ptmp/grhsim-mt/M6-profile/seed2-final-replay.log)

### a8e7e386d 的 16 线程与 16 分区对照

2026-12-10 用冻结的 XiangShan `a8e7e386d`、DiffTest `f399285f` 和 ready-to-run `4cf99835` 交叉比较迁移与 CModel 对吞吐的影响。旧 P22D 为外层 `5c32e0c`、Wolvrix `e3f7586e`，迁移后为外层 `bc8969f`、Wolvrix `901356ec`。四组都使用该香山版本的 32 MB OpenLLC 和 2 MB L2，并用 Clang 22.1.2 编译。带 CModel 的两组使用相同的 BPU、ROB 写回元数据和 DiffRat 替换模型。[冻结输入说明](M0-baseline.md#1-固定版本与配置)

四组分别重新提取初始图，以八个种子求解 16 个分区，再用 16,000 周期预热及 84,000 周期采样做 PGO 重加权和第二轮求解。两组迁移前产物保留旧流程的局部细化结果，选中解的六轴容量检查为 false。两组迁移后产物选用容量可行的原始 P2 求解结果。迁移后使用低相位复位采样补丁，迁移前使用历史 DiffTest 启动序列。[复位补丁](../../ptmp/grhsim-mt/legacy-a8-build/reset-baseline.patch) · [构建记录](../../ptmp/grhsim-mt/legacy-a8-16/results.md)

Ryzen 9 7950X3D 上将 16 个仿真线程分别固定到 CPU 0–15，每个物理核一个逻辑 CPU。每组交替运行 8 次，每次 100,000 客体周期。32 次均通过 DiffTest，核内周期 99,995，退休 250,838 条指令，结束 PC `0x80000c1a`。吞吐按 100,000 除以墙钟中位数换算。[四组逐轮结果](../../ptmp/grhsim-mt/legacy-a8-16/four-arm-pinned/summary.json) · [运行日志](../../ptmp/grhsim-mt/legacy-a8-16/logs/benchmark-four.log)

| 模型 | 迁移前墙钟中位数与范围（秒） | 迁移后墙钟中位数与范围（秒） | 迁移前吞吐（kcycles/s） | 迁移后吞吐（kcycles/s） | 吞吐变化 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 全 RTL | 6.685（6.64–7.11） | 7.370（7.26–10.10） | 14.959 | 13.569 | −9.29% |
| 三个 CModel | 5.015（4.95–5.99） | 5.425（5.39–7.25） | 19.940 | 18.433 | −7.56% |

在同一轮中，三个 CModel 在迁移前提高吞吐 33.30%，迁移后提高 35.85%。同一香山输入下，先前 32 线程、32 分区测得迁移前 CModel 14.903、迁移后 CModel 13.870、迁移后全 RTL 11.357 kcycles/s，保留 CModel 时迁移降幅为 6.93%。仅限制进程使用 CPU 0–15 的 16 路三组实验分别测得 19.900、18.622、15.244 kcycles/s。两轮之间同时变化了分区数、线程数和 SMT 使用范围。[32 路记录](../../ptmp/grhsim-mt/legacy-a8-bench/results.md) · [16 路进程亲和性对照](../../ptmp/grhsim-mt/legacy-a8-16/three-arm/summary.json)

四组同轮计时中，全 RTL 的最慢分区求值由 26.463 增至 27.366 µs/半步。保留 CModel 时，各分区平均求值时间之和的中位数由 238.742 降至 231.290 µs/半步，最慢分区求值由 18.752 增至 20.816 µs/半步，同步分派次数由 100,224 变为 100,176。[分区计时](../../ptmp/grhsim-mt/legacy-a8-16/four-arm-pinned)

对相同 ELF 交换两侧 CCD 的分区放置，以及固定迁移后 seed 1 重放另一组标签后，分别量到了绑核和分区的影响。完整修复后，同批全 RTL 吞吐由 13.683 提高到 15.576 kcycles/s，移植前为 14.908 kcycles/s。组合计算、状态提交和关键 RTL 实例的逐项结果见[16 分区、16 线程移植性能归因](M6-a8-16x16-performance.md)。

最初的 14.49 与 7.602 kcycles/s 跨越了 `a8e7e386d` 带 CModel 与 `d2018eb9a` 全 RTL 两套输入，同时涉及缓存配置变化。原 `d2018eb9a` 全 RTL 验收中，旧流程为 7.743、迁移后为 7.602 kcycles/s。同输入的迁移测量包含独立分区和生成代码的影响。[基线配置](M0-baseline.md#1-固定版本与配置) · [正式吞吐验收](#正式吞吐验收)

最终构建一次运行一组，同时最多运行两个求解种子，模型编译限制为 8 个作业。补测旧版全 RTL 到四组测速结束期间，每 5 秒采样的系统可用内存最低为 141.9 GiB，监控的会话 cgroup 无新增 OOM kill。16 路驱动适配、冻结输入、ELF 与测量日志存放在本机 `ptmp/`。已有四个 ELF 时，可用以下入口重跑。[构建入口](../../ptmp/grhsim-mt/legacy-a8-16/Makefile) · [内存记录](../../ptmp/grhsim-mt/legacy-a8-16/logs/history-rtl-memory.tsv)

```sh
make -f ptmp/grhsim-mt/legacy-a8-16/Makefile benchmark-four \
  run_dir="$PWD/ptmp/grhsim-mt/legacy-a8-16/four-arm-pinned-repeat"
```

### HDLBits 原生入口

`make run_hdlbits_grhsim` 通过 `hdlbits-grhsim` 原生程序执行摄入、调度和发射。移除了 Python 的 `Session.emit_grhsim_cpp`。全部 162 项 HDLBits GrhSIM 用例与 9 项 Python 摄入用例通过。DUT 119 开启波形与求值 profiling 后，生成的 C++、头文件、Makefile 和 GRH JSON 与原流程逐字节一致。[完整回归](../../ptmp/grhsim-mt/M6-hdlbits-native/all.log) · [Python 回归](../../ptmp/grhsim-mt/M6-hdlbits-native/python-bindings.log) · [波形与 profiling](../../ptmp/grhsim-mt/M6-hdlbits-native/wave-perf.log)
