# XiangShan 16 分区、16 线程的移植性能归因

同一份香山全 RTL 在默认逐线程绑核下，移植前后从 **14.959 降到 13.569 kcycles/s（−9.29%）**。每次分派都要等最后一个分区完成求值。新分区把几组重的组合计算放到了 `part_10/11/13`，它们在不同轮次成为最后完成者，且都落在这台 7950X3D 的同一侧 CCD。P13 的生成代码还把低活动的 DTLB 地址选择与频繁求值的 DiffTest 信号编进同一个活动位。固定 ELF 换核和固定发射器换分区标签，都量到了整机吞吐变化。

## 对照口径

使用 XiangShan `a8e7e386d`、DiffTest `f399285f`、同一 CoreMark 镜像和 NEMU、32 MB OpenLLC、2 MB L2。旧工具链为 `5c32e0c/e3f7586e`，新工具链为 `bc8969f/901356ec`。各自做 16 路 PGO 分区，编译器同为 Clang 22.1.2，模型编译参数同为 `-std=c++20 -O3 -march=native -fno-slp-vectorize`。所有吞吐均按 100,000 客体周期除以各组墙钟中位数计算。[冻结输入、原始 ELF 和运行参数](../../ptmp/grhsim-mt/legacy-a8-16/four-arm-pinned/settings.json) · [构建说明](M5-M6-acceptance.md#a8e7e386d-的-16-线程与-16-分区对照)

| 同轮交替，每组 8 次 | 旧墙钟 → 新墙钟 | 旧吞吐 → 新吞吐（kcycles/s） | 吞吐变化 |
| --- | ---: | ---: | ---: |
| 全 RTL | 6.685 → 7.370 s | 14.959 → 13.569 | −9.29% |
| BPU、ROB 写回元数据、DiffRat 均用相同 CModel | 5.015 → 5.425 s | 19.940 → 18.433 | −7.56% |

进程和各线程绑定在 CPU 0–15，16 个物理核各用一个逻辑 CPU，主线程参与，另外 15 个 worker。32 次原始测量全部通过 DiffTest，各退休 250,838 条指令，核内周期 99,995，结束 PC 为 `0x80000c1a`。移植后使用低相位复位补丁，全程多两个半步。下文另列新做的对照，批内进行比较。[原始八轮结果](../../ptmp/grhsim-mt/legacy-a8-16/four-arm-pinned/summary.json)

## 0.685 秒花在哪里

| 全 RTL，每次运行的统计量再取八轮中位数 | 旧 | 新 |
| --- | ---: | ---: |
| 主线程 `part_eval` 窗口（含分派、求值、等待），s | 6.512 | 7.164 |
| 每个半步的 16 分区本地 `eval` 时间之和，µs | 300.870 | 315.752 |
| 每个半步的 16 分区输入拉取 / 输出发布用时之和，µs | 6.652 / 1.948 | 5.392 / 1.776 |
| 整轮平均本地总时间最大的分区，µs/半步 | 26.983 | 28.310 |
| 上述分区中单独的 `eval`，µs/半步 | 26.463 | 27.366 |
| 全程分派次数 / 融合的半步对数 | 100,175 / 99,927 | 100,176 / 99,928 |

墙钟增加的 0.685 秒中，`part_eval` 窗口增加 **0.652 秒，约 95%**。拉取、求值和发布在各核并行执行，16 个分区的用时之和衡量整机工作量，不能直接加到墙钟上。旧、新都使用 receiver-pull、每 lane 一个分区、epoch 广播与自旋等待，单次求值分区为 15 → 14，生成包中双求值的分区由 P0 变为 P0、P2。新 P2 整轮本地用时排在 P10/P11/P13 之后。[逐模块统计](../../ptmp/grhsim-mt/legacy-a8-16/attribution/timing-by-model.tsv) · [16 个分区明细](../../ptmp/grhsim-mt/legacy-a8-16/attribution/timing-by-part.tsv) · [生成的调度器](../../ptmp/grhsim-mt/legacy-a8-16/migrated/all-rtl/initial/package/wolvi_repcut_grhsim_sim_common.cpp)

按分区先算全程均值会掩盖每次分派的长尾。诊断版本保留原模型对象和 harness，仅在生成的 wrapper 记录既有的 pull、eval、publish 和 host TSC 边界，退出时对齐约十万次分派。旧、新各交替跑三次，约 60 万次分派中剔除两次跨核时间戳次序异常。**最后完成者的本地 eval 窗口**占各轮并行阶段的 96.6%–97.2%（旧）和 97.4%–97.7%（新）。旧模型三次均由 P4 最常最后完成，占 27.8%–30.5%。新模型三次分别由 P10、P11、P13 最常最后完成，占对应运行的 48.5%、27.3%、39.3%。worker 在其余核上空转消耗的周期会随长尾放大。插桩运行的绝对墙钟有扰动，9.29% 取自原 ELF。[逐分派测量方法](../../ptmp/grhsim-mt/legacy-a8-16/attribution/epoch/README.md) · [六次测量](../../ptmp/grhsim-mt/legacy-a8-16/attribution/epoch/trials.log)

## 生成 C++ 与香山模块

对原 ELF 再做 `perf record -e cycles:u -F 499`，每个模型两次，旧、新反序交替，均核验 100,000 周期 DiffTest。下表按样本的 `period` 汇总函数自身用户态 CPU 周期，单位为 Gcycles。它衡量 16 核合计的执行成本，包含各核频率、访存及停顿的影响。表中函数族是互斥子集。[分类采样](../../ptmp/grhsim-mt/legacy-a8-16/attribution/profiles.tsv) · [逐分区、逐批次采样](../../ptmp/grhsim-mt/legacy-a8-16/attribution/batches.tsv)

| 全 RTL 的生成函数 | 旧，两次范围 | 新，两次范围 | 与生成包的对应关系 |
| --- | ---: | ---: | --- |
| `eval_compute_batch_*` | 235.5–237.3 | **253.4–256.0** | 整机组合计算增加约 7.7%（两次均值之比）。这些函数在 ELF 中的总长度却从 74.82 降到 74.00 MB。 |
| `eval_commit_batch_*` 与 `commit_ordered_writes` | 48.1–48.5 | 47.9–48.7 | 提交机器码从 12.92 增到 15.90 MB。静态体积增大，整机执行周期接近。 |
| `eval_with_fused_posedge` / `eval_with_input_changes` 自身 | 21.0–21.1 | 20.4–20.8 | 两类求值入口自身的分派和扫描。 |
| `run_pull_part_*` / `publish_outputs_part_*` | 8.73–8.82 | 7.36–7.46 | 与原始 TSC 记录的拉取和发布总用时同向下降。 |
| `phase_worker_loop_` 自身 | 228–251 | 267–361 | 该循环包含等待下一轮 epoch 的自旋，样本间波动大。 |

两次全 RTL 分区解独立产生，编号随解变化。以下通过生成代码的实例路径、读写操作和链接到 ELF 的实际批次对应硬件逻辑。表中静态站点表示生成处数，同一分区往往包含多个 RTL 模块。[逐实例计数](../../ptmp/grhsim-mt/legacy-a8-16/analysis-codegen/migrated-rtl-instances.json) · [同名信号逐项对照](../../ptmp/grhsim-mt/legacy-a8-16/analysis-codegen/rtl-new13-batch419-matches.tsv)

| 热分区 | 生成 C++ 中的逻辑与运行时证据 |
| --- | --- |
| **旧 P4**，原始八轮中 6 次整轮平均最慢 | 集中 BPU、取指前端和 DCache。P4 的 `eval_commit_batch_350` 单独占 5.89–6.55 Gcycles，含 614 行性能计数器累加及 DCache 数据阵列掩码写。 |
| **新 P10** | 包含后端整数执行区和 OpenLLC，分别有 17,261 和 7,189 个具名计算结果站点。原始计时为 27.32 µs/半步（本分区总时间中位数），在逐分派诊断中也实际成为长尾。 |
| **新 P11** | 集中整数、向量及浮点执行区。`eval_commit_batch_583` 占 1.82–2.08 Gcycles，含向量 issue queue 条目的比较、写回和读者激活。相同的 `fastEntries_10_bits_payload_opcode` 在旧 P3 的批次 559 中提交。 |
| **新 P13** | 集中 PTW、load/store DTLB、DCache 和一部分后端控制。`eval_compute_batch_419` 占 **3.25–4.08 Gcycles**。其中 supernode 3362 共用同一个活动位，包含 DiffTest 的 1,079 个 64 位字的 `endpoint$in`、DTLB 的 PMP 地址和 ROB 提交信号。旧模型的同名 DTLB 和 ROB 输出分布在 P14 的多个 supernode。旧 P14 的 endpoint 所在批次 353 仅占 0.91–1.08 Gcycles。两边批次的内容不同，不能把整批周期差全记到 endpoint。 |

热点行也做了核对。为 P4/350、P11/583、P13/419 重建带行号的对象，分别与冻结对象的 `.text` 逐字节相等，再按采样 IP 的函数内偏移映射回 C++。P13/419 的样本命中内联的 `grhsim_mux_u64`、逐字拼接和 `inner_dtlb_st_tlb_st$io_pmp_1_bits_addr_0` 的地址选择。旧版也有同样的标量 mux 实现。宽数据的重新组合及它落在哪个活动位，值得和 helper 的实现分开看。[新 P13 组合批次](../../ptmp/grhsim-mt/legacy-a8-16/migrated/all-rtl/initial/package/grhsim_Gpart_13_model_sched_419.cpp) · [旧 P14 组合批次](../../ptmp/grhsim-mt/legacy-a8-16/history/all-rtl/initial/package/grhsim_Gpart_14_model_sched_353.cpp) · [映射到源码的采样](../../ptmp/grhsim-mt/legacy-a8-16/attribution/hot-lines.tsv)

状态表示也确实改变。相同的 DCache `errorArray` 一路、256 行的 `tl_denied` 从旧 P9 的一个索引写口变成 256 个标量写口，其中 242 个落在新 P13。PTW 的同一组 tag 从旧 P14 的 8 个索引写口变成新 P13 的 48 个标量写口。这能解释局部提交代码的增长与集中。上表提交类的实测周期给出了它在整机归因中的分量。[旧写口统计](../../ptmp/grhsim-mt/legacy-a8-16/analysis-codegen/historical-rtl-write-shapes.json) · [新写口统计](../../ptmp/grhsim-mt/legacy-a8-16/analysis-codegen/migrated-rtl-write-shapes.json) · [旧 P4 提交源码](../../ptmp/grhsim-mt/legacy-a8-16/history/all-rtl/initial/package/grhsim_Gpart_4_model_sched_350.cpp) · [新 P11 提交源码](../../ptmp/grhsim-mt/legacy-a8-16/migrated/all-rtl/initial/package/grhsim_Gpart_11_model_sched_583.cpp)

### P13 的同名信号实际执行了多少次

在旧 P14 和新 P13 的生成 C++ 中，分别在同名结果的赋值前计数，并记录原有 `grhsim_changed_*` 判断为真的次数。旧模型替换 9 个翻译单元，新模型替换 1 个，复用其余原模型对象和各自的 DiffTest harness。按旧、新、新、旧的顺序各跑两次 100,000 客体周期。四次均通过 DiffTest，结束 PC、退休指令数和核内周期与原 ELF 一致。各版本两次的 11 组计数逐项相同。表中变化次数为旧、新共同的数值。[诊断构建入口](../../ptmp/grhsim-mt/legacy-a8-16/attribution/node-counts/Makefile) · [完整计数及对应分区、批次、活动位](../../ptmp/grhsim-mt/legacy-a8-16/attribution/node-counts/counts.tsv)

| RTL 结果 | 旧求值次数 | 新求值次数 | 值变化次数 |
| --- | ---: | ---: | ---: |
| DiffTest 的 `endpoint$in` 最终拼接 | 157,039 | 167,271 | 未采集 |
| store DTLB 的 PMP 地址，端口 1 | 10,701 | 167,271 | 5,332 |
| prefetch DTLB 的 PMP 地址，端口 1、2，各自 | 2 | 167,271 | 0 |
| load DTLB 的返回物理地址，请求方 0 | 29,393 | 167,271 | 29,203 |
| load DTLB 的返回物理地址，请求方 3 | 1 | 167,271 | 0 |
| ROB 的 `instrSizeCommit_5` | 41,777 | 167,271 | 23,776 |

新模型的 supernode 3362 每激活一次，表中各项都执行一次。相对旧模型，宽总线的最终拼接增加 6.5%，store DTLB 端口 1 的地址选择执行了旧版的 **15.6 倍**，ROB 这一输出执行了 **4.0 倍**。十个有变化谓词的同名标量结果，旧新的变化次数逐项相等。这个例子直接量出了活动分组变粗带来的重复求值。[新 P13 的活动判断与计算](../../ptmp/grhsim-mt/legacy-a8-16/migrated/all-rtl/initial/package/grhsim_Gpart_13_model_sched_419.cpp) · [旧 P14 的 store DTLB](../../ptmp/grhsim-mt/legacy-a8-16/history/all-rtl/initial/package/grhsim_Gpart_14_model_sched_144.cpp)

用未插桩 ELF 的两轮采样回查批次 419。按内联调用位置映射，六个 DTLB 地址表达式及其引用的局部标量、Mux1H 归约占 **1.22–1.42 Gcycles**，即该批次样本周期的 **34.8%–37.6%**。1,079 字宽总线的最终逐字拼接占 **0.53–0.85 Gcycles（16.2%–20.9%）**，旧 P14 批次 353 中对应拼接为 0.40–0.45 Gcycles。新批次仍有 21.3%–23.0% 的样本周期缺少可归属的源码行。这里衡量一个热点批次内的 CPU 成本。下文的修复复测固定分区并拆分活动位，记录了整机墙钟的变化。[逐区域采样](../../ptmp/grhsim-mt/legacy-a8-16/attribution/node-counts/source-periods.tsv) · [逐行样本](../../ptmp/grhsim-mt/legacy-a8-16/attribution/node-counts/sample-sites.tsv)

P10 和 P11 的组合计算更分散。两次采样中，最大单个组合批次各占本分区组合周期的 **1.5%–1.6%** 和 **1.2%–1.3%**，P13 的批次 419 则占 **12.2%–14.3%**。因此 P13 可以从单个活动位入手，评估 P10/P11 更适合看整组批次在分区间的分配。[各分区组合批次](../../ptmp/grhsim-mt/legacy-a8-16/attribution/batches.tsv)

## 两个单因素实验

**改变分区到物理核的映射。** 7950X3D 上 CPU 0–7 共享 96 MiB L3，8–15 共享 32 MiB L3。默认 P10/P11/P13 以及参与求值的主线程 P9 都在后者。让原始两个 ELF 均加载同一个绑核 shim，仅在启动的单 CPU 绑核调用中选择原映射或 `cpu ^ 8`。两种模式均使用 CPU 0–15，16 个逻辑 CPU、物理核、线程数、模型函数、DiffTest、分派次数和超线程兄弟的使用情况完全相同。每次从内核回读并核验 16 条实际映射。四组交替各跑 6 次，24 次均通过。[设置、ELF 与镜像摘要、CPU 拓扑](../../ptmp/grhsim-mt/legacy-a8-16/attribution/exact-placement/runs/settings.json) · [逐次核验和墙钟结果](../../ptmp/grhsim-mt/legacy-a8-16/attribution/exact-placement/runs/summary.json)

| 同批全 RTL，原始 ELF | 旧墙钟 / 吞吐（kcycles/s） | 新墙钟 / 吞吐（kcycles/s） | 迁移吞吐变化 |
| --- | ---: | ---: | ---: |
| P0–7 在 96 MiB 侧，P8–15 在 32 MiB 侧 | 6.675 s / 14.981 | 7.255 s / 13.784 | **−7.99%** |
| 交换两组 8 个分区所在的 CCD | 6.317 s / 15.829 | 6.420 s / 15.576 | **−1.60%** |

交换后新模型提速 13.00%，旧模型提速 5.66%。在新模型中，P10、P11、P13 的本地总时间中位数分别从 **27.16、27.58、27.50** 降至 **24.95、25.49、23.22 µs/半步**。这项实验锁定了**分区与核映射的交互**，在这批数据中改变了 6.39 个百分点的迁移差距。映射同时改变所用 CCD 的缓存、频率特性、主线程位置和跨 CCD 的生产者/消费者关系，单独归给 L3 容量所需的硬件计数仍缺失。[旧新 ELF 的各分区计时](../../ptmp/grhsim-mt/legacy-a8-16/attribution/exact-placement/runs/)

**固定发射器、checkpoint、seed 和绑核，只改变分区标签。** 旧全 RTL 的 P2 保留 seed 7 的局部细化解，六轴容量检查为 false。新全 RTL 的八个原始解均满足容量，八个细化解均超容量，最终选 seed 1 原始解。旧新图的 ASC 数分别为 343,377 和 343,354。按各自最终解的模型，非隔离 P1–15 预测组合负载的最大值 / 均值由 1.038 升至 1.327，新解预测最重者也是 P13。预测负载的数值尺度随 PGO 校准变化，这里只比较各自解内部的离散程度。[旧 P2](../../ptmp/grhsim-mt/legacy-a8-16/history/all-rtl/pgo/p2-seed-selection.json) · [新 P2](../../ptmp/grhsim-mt/legacy-a8-16/migrated/all-rtl/pgo/p2-seed-selection.json) · [新 P2 细化解](../../ptmp/grhsim-mt/legacy-a8-16/migrated/all-rtl/pgo/p2-refined-seed-selection.json)

用迁移后冻结工具重放**同一 seed 1** 的现成细化解，仅改变 343,354 个 ASC 中的 927 个标签。P11 预测组合负载减少约 9.6%，P13 的 ASC 没有迁入或迁出。默认绑核的三组与另外两组放置对照同轮轮换，各 8 次，40 次 DiffTest 通过。

| 默认 CPU 0–15，同批全 RTL | 旧正式模型 | 新 seed 1 原始解 | 新 seed 1 细化解 |
| --- | ---: | ---: | ---: |
| 墙钟中位数（s） | 6.745 | 7.360 | **7.005** |
| 吞吐（kcycles/s） | 14.826 | 13.587 | **14.276** |
| 新模型 P11 / P13 本地总时间（µs/半步） | — | 27.89 / 27.91 | **23.53 / 26.94** |

细化使本批迁移版吞吐提高 **5.07%**，分派次数和融合对数保持相同。这个解适合量化分区的影响，正式采用仍受六轴容量约束。换标签与换 CCD 都作用在关键分区，两项收益不能相加。原始新旧流程也分别进行了前端摄入、PGO 校准和分区，交换后的剩余差距仍包含这些因素。[固定标签重放入口](../../ptmp/grhsim-mt/legacy-a8-16/attribution/Refined.mk) · [seed 1 移动记录](../../ptmp/grhsim-mt/legacy-a8-16/migrated/all-rtl/pgo/p2_solves/seed1/refine-report.json) · [同批结果](../../ptmp/grhsim-mt/legacy-a8-16/attribution/assignment-and-placement/summary.json)

## CModel 交叉检查

保留相同三个 CModel 后，原始八轮中 16 个分区的 `eval` 总和从 **238.742 降到 231.290 µs/半步**，最慢分区的 `eval` 从 **18.752 增至 20.816 µs/半步**。新 P9 八轮均为平均总时间最慢的分区，含后端整数区、控制块和 LSQ，其总时间中位数 21.181 µs/半步，新 P13 为 20.907。此时总工作量下降也会出现 7.56% 的吞吐回退。上面的换核、换标签收益均针对全 RTL。[CModel 与全 RTL 的逐分区计时](../../ptmp/grhsim-mt/legacy-a8-16/attribution/timing-by-part.tsv) · [新 CModel 的 RTL 实例分布](../../ptmp/grhsim-mt/legacy-a8-16/analysis-codegen/migrated-cmodel-instances.json)

## 全 RTL 修复与同轮复测

在同一台 7950X3D 上，每个版本交替跑 8 次，每次 100,000 个客体周期。40 次 DiffTest 全部通过，均退休 250,838 条指令，核内周期 99,995，结束 PC 为 `0x80000c1a`。各组使用相同的 CPU 0–15、镜像、NEMU 和编译参数。修复模型从迁移后的同一全 RTL checkpoint 重新发射，复用原始 PGO 校准和八组求解标签。[五组 ELF 和输入的 SHA-256](../../ptmp/grhsim-mt/legacy-a8-16/repair/interleaved/settings.json) · [逐次墙钟、分区映射与 DiffTest 签名](../../ptmp/grhsim-mt/legacy-a8-16/repair/interleaved/summary.json)

| 版本 | 墙钟中位数（s） | 吞吐（kcycles/s） |
| --- | ---: | ---: |
| 移植前 | 6.708 | 14.908 |
| 移植后、修复前 | 7.308 | 13.683 |
| 拆分宽拼接的输入计算，原 seed 1 标签、原绑核 | 7.051 | 14.182 |
| 加上满足容量的 seed 1 细化，原绑核 | 7.143 | 13.999 |
| 完整修复，按 PGO 热分区和 L3 拓扑绑核 | **6.420** | **15.576** |

完整修复相对修复前墙钟下降 **12.15%**，吞吐提高 **13.83%**，比同批移植前吞吐高 **4.48%**。四组迁移模型均分派 100,176 次，融合 99,928 对半步。[五组计时](../../ptmp/grhsim-mt/legacy-a8-16/repair/interleaved/summary.json)

**活动调度。** 对结果宽度至少 4,096 位的多输入 `grh.concat`，活动调度器在拼接与各输入的组合计算之间建立计算节点边界。固定原标签和原绑核，吞吐提高 **3.65%**。用相同标签对 P13 插桩，store DTLB、ROB 和 DiffTest 的最终拼接分别落在活动节点 1572、989 和 3449。两个诊断进程都通过 DiffTest，各信号计数逐项相同。[活动调度实现](../../wolvrix/lib/transform/activity_schedule.cpp) · [完整计数对照](../../ptmp/grhsim-mt/legacy-a8-16/repair/counts/summary.tsv)

| 同一分区内的 RTL 结果 | 修复前求值次数 | 拆分后求值次数 | 两版各自的值变化次数 |
| --- | ---: | ---: | ---: |
| store DTLB 的 PMP 地址，端口 1 | 167,271 | 10,701 | 5,332 |
| prefetch DTLB 的 PMP 地址，端口 1、2，各自 | 167,271 | 1 | 0 |
| load DTLB 的返回物理地址，请求方 0 | 167,271 | 29,239 | 29,203 |
| ROB 的 `instrSizeCommit_5` | 167,271 | 41,805 | 23,776 |
| DiffTest 的 `endpoint$in` 最终拼接 | 167,271 | 157,277 | 未采集 |

原先跟踪的 11 个结果中，10 个在修复后的 P13 仍有同名赋值，其中 9 个保留变化谓词，变化次数与修复前逐项一致。`io_requestor_3_resp_bits_miss_0` 在新生成的 P13 中没有同名赋值，其计数记作缺失。[插桩点清单](../../ptmp/grhsim-mt/legacy-a8-16/repair/counts/gather/manifest.json)

**PGO 分区细化。** 每次移动一组原子前，细化器检查目标分区在六个 HGR 维度上的容量。八组原始解和八组新细化解都满足容量。选中的 seed 1 接受 24 次移动，改变了 343,354 个原子中的 49 个，预测组合负载峰值由 149,553 降至 148,267。实测保留原绑核时，细化组比仅拆分活动位的组吞吐低 1.29%。[细化实现](../../tools/grhsim32/postcut_refine.cpp) · [八个候选解](../../ptmp/grhsim-mt/legacy-a8-16/repair/feasible/selection.json) · [seed 1 移动报告](../../ptmp/grhsim-mt/legacy-a8-16/repair/feasible/seed1/report.json)

另做 16 次交替 DiffTest，两组都使用新绑核和新活动调度。原始标签与容量可行的细化标签各跑 8 次，墙钟中位数为 6.392 s 与 6.405 s，细化组吞吐低 0.20%。两组运行全部通过，这个工作负载上可归给细化的独立吞吐收益接近零。[固定新绑核的标签对照](../../ptmp/grhsim-mt/legacy-a8-16/repair/interleaved-placement/summary.json)

**绑核。** 驱动将最终选中解的预测峰值分区传给发射器。采用全分区绑核且无早期阶段时，生成的 Linux 运行时读取这些物理核的 L3 拓扑。若这些核位于同一插槽、均分在两个容量不同的 L3 域，且峰值 lane 原本位于小 L3 域，则成组交换两域的 CPU 分配。此例中 P13 连同 P10、P11 被分配到 96 MiB 一侧。对同一细化解启用该映射后，吞吐提高 **11.26%**。两次发射的 7,819 个翻译单元中只有线程初始化所在的公共源文件有差异。各组直接使用生成的 ELF。[运行时实现](../../wolvrix/lib/emit/grhsim_repcut_package.cpp) · [包差异](../../ptmp/grhsim-mt/legacy-a8-16/repair/package-diff.txt) · [完整修复运行日志](../../ptmp/grhsim-mt/legacy-a8-16/repair/interleaved/01-final/run.log)

沿用原 16 分区驱动适配，从冻结的 PGO 校准和八组原始标签恢复构建，驱动自行细化、选中 seed 1 并传递 P13。重建包与测速包的分区标签、全部生成源码和模型静态库逐字节一致。旧版选择文件缺少峰值字段时，重新发射也从原 P2 评分报告读出 P13。[驱动选择记录](../../ptmp/grhsim-mt/legacy-a8-16/repair/verified/selection.json) · [重建包对照](../../ptmp/grhsim-mt/legacy-a8-16/repair/package-rebuild.log)

全量 `make test_wolvrix` 的 127 项测试通过，新增用例覆盖 64 位和 4,096 位拼接的活动边界。`make test_grhsim32_native_tools` 的 5 项测试通过。[Wolvrix 回归日志](../../ptmp/grhsim-mt/legacy-a8-16/repair/test-wolvrix-final.log) · [原生工具回归日志](../../ptmp/grhsim-mt/legacy-a8-16/repair/test-native.log)

已有这些 ELF 时，在仓库根目录执行下列命令可重跑五组交替对照。`run_dir` 应指定新的输出目录。性能数字的适用范围为上述全 RTL、16 个物理核和这份 CoreMark 工作负载。

```sh
D=ptmp/grhsim-mt/legacy-a8-16/repair
make -f "$D/Makefile" benchmark run_dir="$PWD/$D/interleaved-repeat"
```
