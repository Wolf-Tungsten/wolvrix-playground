# M7 FIRRTL 接入验收

`make xs_firrtl_inputs` 生成混合摄入清单。前端检查点的验收入口为 `make xs_grhsim_p22d XS_P22D_FIRRTL_MANIFEST=... XS_P22D_ARGS='--frontend-only --generated /path/to/generated-src'`。驱动存下规范化清单及冻结设计的 DiffTest 头文件目录，复跑时用它们核对输入。原生前端处理 FIRRTL 源、SV helper、外部模块端口及参数绑定，并在写 GRHB 前执行 `grh.verify`。[混合摄入与参数测试](../../ptmp/grhsim-mt/M7-frontend/mixed-final.log)

GRHB v3 保存语义树、值与操作的成员关系、语义边界和源绑定。读取保留路径及节点 ID。无语义树的图继续写 v2，冻结香山 SV v2 检查点重载输出与 M2 的 JSON 逐字节一致。小型 FIRRTL v3 检查点重载后通过 `grh.verify`，JSON 与原始读回一致。[v2 验证](../../ptmp/grhsim-mt/M7-grhb/xiangshan-v2.log) · [v3 验证](../../ptmp/grhsim-mt/M7-grhb/firrtl-v3.log)

## 香山整机

输入为 `d2018eb9a` 的 `SimTop.fir` 与对应 `SimJTAG.v` 和 DiffTest 头文件。FIRRTL 文件为 1,912,907,322 字节，SHA-256 为 `0ecdeeb40a3bb32b59e32bcc0c7c989107277aa1c481cfebc3424a4e2343ea13`。功能验证使用 `invalid_policy=unknown`，启用 Assert、Assume 和 Cover 层。原生初始图含 103,931 个 ASC 节点和 271,639 条超边，seed 0 求解的 32 路分配满足六轴容量，km1 为 27,134,919。[初始图日志](../../ptmp/grhsim-mt/M7-frontend/initial-graph.log) · [求解与计分](../../ptmp/grhsim-mt/M7-frontend/solve-whole.log)

冻结清单重建的 v3 检查点为 1,691,310,416 字节，SHA-256 与发送给初始图提取器的原始检查点一致，为 `c1b6c9cbd7a77eb410dd9b8de08bee634d80458580c97740754787877b097c85`。新一轮 `grh.verify` 通过。[前端日志](../../ptmp/grhsim-mt/M7-frontend/whole-chip/logs/frontend.log) · [检查点](../../ptmp/grhsim-mt/M7-frontend/whole-chip/memory.grhb)

分区包装器支持直接接到顶层输入和常量的输出。香山 FIRRTL 的 `difftest.exit` 直接接常量。2 路与 4 路的 push/pull 回归覆盖 73 位直通和常量输出。香山重放通过 `grh.verify`，生成 32 个分区和 10,287 个 C++ 翻译单元。[包装器回归](../../ptmp/grhsim-mt/M7-frontend/direct-top-outputs.log) · [重放日志](../../ptmp/grhsim-mt/M7-frontend/replay-whole-top-outputs.log)

香山 DiffTest 的启动过程先在时钟低电平采样 `reset=0`，再保持时钟低电平驱动 `reset=1`，随后执行原有复位脉冲。低相复位上升沿使异步同步器在首个时钟上升沿前更新。四次直接以 `reset=1` 求值仍触发断言，单次 `0→1` 复位通过启动检查。[对照日志](../../ptmp/grhsim-mt/M7-frontend/whole-chip-seed0/functional-build/reset-variants/diff-0-4-16.log) · [修正后启动日志](../../ptmp/grhsim-mt/M7-frontend/whole-chip-seed0/functional-build/reset-variants/diff-1-1-16.log)

DiffTest 提交 `e4708f8b0` 使用同一启动序列。静态 seed 0 的全 `-O3` 模型运行 32 个线程，通过 16,000 周期 CoreMark DiffTest。FIRRTL 与 SV 均退休 6,896 条指令，核内周期数均为 15,996，结束 PC 均为 `0x80000e76`。[FIRRTL 日志](../../ptmp/grhsim-mt/M7-frontend/whole-chip-seed0/source-reset/diff-16000-32.log) · [SV 日志](../../ptmp/grhsim-mt/M5-driver/logs/capacity-difftest.log)

同一 FIRRTL 模型以单线程通过 100,000 周期 CoreMark DiffTest。FIRRTL 与 SV 均退休 238,535 条指令，核内周期均为 99,996，结束 PC 均为 `0x80000cde`。[FIRRTL 长跑](../../ptmp/grhsim-mt/M7-frontend/whole-chip-seed0/source-reset/diff-100000-1.log) · [SV 长跑](../../ptmp/grhsim-mt/M6-reg-to-mem/seed2-disjoint/runs/difftest.log)

## 生产 PGO 流程

生产流程重用已核对 SHA-256 的 FIRRTL 检查点。六轴初始图重新提取出 103,931 个 ASC 节点和 271,639 条超边。Stage 1 选用满足容量约束的 seed 1，km1 为 25,641,946。[生产日志](../../ptmp/grhsim-mt/M7-pgo/logs/full.log) · [Stage 1 seed 选择](../../ptmp/grhsim-mt/M7-pgo/out/postcut-seed-selection.json)

在仓库根目录可用 `make -f ptmp/grhsim-mt/M7-pgo/Makefile full tools="$PWD/ptmp/grhsim-mt/M7-pgo/prebuilt-split"` 续跑同一冻结输入。该 Makefile 的 `verify` 目标核对采样、P2 容量和最终 DiffTest，使用相同的 `tools` 参数。[复现配方](../../ptmp/grhsim-mt/M7-pgo/Makefile)

Stage 1 的 `part_0` 原先把 132,068 个有序写口放在一个 137 MB 的翻译单元里。第二次 `-O3` 编译运行约 24 分钟后仍未生成对象文件。发射器现在为超过 16,384 个有序写口的模型生成每组最多 2,048 个写口的翻译单元，按原顺序调用各组，组内共享相邻写口的采样事件检查。`part_0` 生成 65 组，最大的翻译单元为 6,044,046 字节。拆分前后的 PGO 写口 ID、权重和活动位映射全部一致。Stage 1 的 10,147 个翻译单元完成编译和链接，定向写序和执行计划回归通过 2/2。[编译对比](../../ptmp/grhsim-mt/M7-pgo/logs/resume-compile-launch.log) · [映射对比](../../ptmp/grhsim-mt/M7-pgo/logs/split-emitted-mapping.log) · [缓存记录](../../ptmp/grhsim-mt/M7-pgo/out/stage1/objcache-stats.json) · [定向回归](../../ptmp/grhsim-mt/M7-pgo/logs/split-focused-serial.log)

16,385 个写口的定向夹具在两个翻译单元的交界处安排冲突写入，验证同一求值内两个事件的写序、写使能和读者激活。该夹具随最终发射器通过 Wolvrix 全量 127/127 测试。[全量回归](../../ptmp/grhsim-mt/M7-pgo/logs/test-wolvrix-split-final.log)

32 线程的 PGO 采样先预热 16,000 周期，再采样 84,000 周期，共映射 1,275,706 个操作。带探针与原始模型均通过 100,000 周期 DiffTest，退休 238,535 条指令，结束 PC `0x80000cde`。原始模型的 16,000 周期计时运行也通过，退休 6,896 条指令。校准使用两次原始运行的分区计时差值，直接校准 275,202 个计算操作和 330,133 个写操作。[采样摘要](../../ptmp/grhsim-mt/M7-pgo/out/pgo/probe-summary.json) · [采样 DiffTest](../../ptmp/grhsim-mt/M7-pgo/out/pgo/probe.log) · [校准报告](../../ptmp/grhsim-mt/M7-pgo/out/pgo/calibration-report.json)

P2 的八个重分配均完成，筛选后保留容量可行的 seed 4。最终 Initial 模型完成编译、链接、功能冒烟和完整验收。完整验收再次以 32 路运行 100,000 周期，退休 238,535 条指令，结束 PC `0x80000cde`，主机耗时 70,816 ms，未出现 abort、trap、mismatch 或断言失败。[P2 选择](../../ptmp/grhsim-mt/M7-pgo/out/pgo/p2-seed-selection.json) · [最终 DiffTest](../../ptmp/grhsim-mt/M7-pgo/logs/final-difftest.log) · [最终验收](../../ptmp/grhsim-mt/M7-pgo/logs/verify-final.log) · [检查点校验](../../ptmp/grhsim-mt/M7-pgo/logs/check-checkpoint-final.log)

## 16 分区与 16 线程

在 Ryzen 9 7950X3D 上，GrhSIM 运行香山 `d2018eb9a` 的 FIRRTL 6.0.0 模型，实测吞吐为 **1.336 kcycles/s**。沿用 M6 的 CoreMark 双迭代镜像和 NEMU 参考模型，每轮设置 100,000 个客体周期上限。只计最终仿真可执行文件从启动到退出的墙钟时间，三轮依次为 77.313、74.848 和 74.292 秒，吞吐按上限除以中位数 **74.848 秒**计算。[逐轮计时和签名](../../ptmp/grhsim-mt/legacy-a8-16/firrtl-16/d2018-comparison/summary.json) · [镜像与 NEMU 哈希](../../ptmp/grhsim-mt/legacy-a8-16/mainline-gsim/benchmark-repeat/settings.json)

从上述 FIRRTL 检查点重新求解 16 个分区，PGO 预热 16,000 周期、采样 84,000 周期，最终选用满足容量约束的 seed 1。每个分区绑定一个物理核，使用 CPU 0–15，主线程与 15 个工作线程共同执行。三轮均通过 NEMU DiffTest，结束 PC 均为 `0x80000cde`，退休 238,535 条指令，核内周期数为 99,996。三轮耗时最长的分区均为 P0。墙钟居中的一轮里，P0 每半步本地求值耗时 368.624 µs，其次是 P10 的 145.972 µs。[分区选择](../../ptmp/grhsim-mt/legacy-a8-16/firrtl-16/d2018/selection.json) · [绑核、DiffTest 和逐分区计时](../../ptmp/grhsim-mt/legacy-a8-16/firrtl-16/d2018-comparison/02-firrtl/run.log)

同机另测香山 `a8e7e386d`，在相同的 CoreMark 和 NEMU 下，16 分区、16 线程的 GrhSIM 经 FIRRTL 前端形态优化后达到 **5.536 kcycles/s**，优化前为 1.731 kcycles/s。同版 SV 的历史实测为 15.554 kcycles/s，本次 SV 整机重建得到相同的前端检查点。[M6 同版 FIRRTL 与 SV 对照](M6-a8-16x16-performance.md#在-firrtl-前端整理-repcut-的输入)

## 恢复的仿真检查

最终 Wolvrix 提交 `901356ec` 的 `make test_wolvrix` 通过 127/127。原生 P22D 工具通过 5/5。冻结 Queue2、SRAM、JTAG 和 ClockGate 的生成模型均通过 scoreboard，JTAG 同时核对非法请求的退出码及诊断。[全量日志](../../ptmp/grhsim-mt/M7-four-state/test-wolvrix-901356ec.log) · [原生工具](../../ptmp/grhsim-mt/M7-integrated/native-tools.log) · [冻结模块](../../ptmp/grhsim-mt/M7-firrtl-completion/frozen-4.log)

数组回归对原始 GRH 和 JSON 重载后的 72 位输出逐 lane 核对。命中元素保留 X 或 Z，其他元素保留原值，越界写入保留整组。异步复位回归沿原始 GRH 的写口事件和 `writerOrder` 核对输出。时钟上升沿写入确定数据，复位独立上升后数据为 X、有效位为 0。生成模型覆盖同一输入序列的两态投影。`firrtl-array-update` 与 `firrtl-state` 均通过。[定向日志](../../ptmp/grhsim-mt/M7-four-state/focused-final.log) · [数组回归](../../wolvrix/tests/ingest/test_firrtl_array_update.cpp) · [异步复位回归](../../wolvrix/tests/ingest/test_firrtl_state.cpp)

四态存储器用例用同一上升沿推进逻辑验证原始和 JSON 重载 GRH。两级延迟读取为 91，碰撞后读取为 37，禁用读取仍为 37。三项 FIRRTL 数组、状态和存储器定向回归通过。[四态回归](../../ptmp/grhsim-mt/M7-four-state/memory-four-state-final.log) · [存储器用例](../../wolvrix/tests/ingest/test_firrtl_memory.cpp)

F33 的 FIRRTL 状态和存储器用例在常量分析前后及 DCE 后运行同一十步轨迹，覆盖有无语义节点、五个输出和动态断言。F34 的三个 FIRRTL 用例核对数组别名、静态状态数组读取共享，以及不同实例的动态索引结果。[F33 回归](../../ptmp/grhsim-mt/M7-four-state/f33-pipeline/tests/test.log) · [F34 回归](../../ptmp/grhsim-mt/M7-four-state/f34-firrtl/tests/test.log)

F32 的 FIRRTL 组合用例在原图及四个变换阶段分别核对 256 组输入。采样数组覆盖使能、边沿、八个 lane 和初值 X。冻结语义节点用例在 SplitNodes 前后、DCE 后及第二次拆分后比较五个端口，包括两路 128 位状态。单元素轴用例核对标量化前后的异步复位和有序写入，以及越界时按策略返回 X 或零。[F32 源夹具及单元素轴](../../ptmp/grhsim-mt/M7-four-state/f32-source-fixtures/tests/test.log) · [SplitNodes 轨迹](../../ptmp/grhsim-mt/M7-four-state/f32-state-writer-demand-retry/split-nodes/tests/test.log)

冻结 SRAM 的 `smem` 按当前 FIRRTL lowering 的 `read-under-write=undefined` 规则核对，包括写后新值、掩码及关闭使能时的读取。[停用清单](M1-disabled-assertions.md)
