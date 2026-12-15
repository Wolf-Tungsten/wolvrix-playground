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

**主线 gsim 单线程对照。** 在同一份完整 XiangShan `a8e7e386d` 和 DiffTest `f399285f` 上，`sim-chirrtl` 按 `DefaultConfig`、`GSIM=1` 生成 FIRRTL 7.0.0 的 `SimTop.fir`。OpenXiangShan/gsim 主线 `50b371c` 直接读取该文件，按默认 `--supernode-max-size=15` 生成 C++ 模型。下表的 16 线程 GrhSIM 使用 SystemVerilog 输入。计时从启动各自的仿真可执行文件开始。[gsim 模型生成命令](../../ptmp/grhsim-mt/legacy-a8-16/mainline-gsim/model.log)

gsim 每次运行一条仿真线程，固定在 CPU 2 或 CPU 10。两核分别处于 96 MiB 和 32 MiB L3 域。每种设置交替运行三次，使用与修复测试相同的 CoreMark 镜像、NEMU 和 100,000 客体周期上限。吞吐按客体周期上限除以墙钟中位数计算。[版本、输入和哈希](../../ptmp/grhsim-mt/legacy-a8-16/mainline-gsim/benchmark-repeat/settings.json) · [逐次结果及 DiffTest 签名](../../ptmp/grhsim-mt/legacy-a8-16/mainline-gsim/benchmark-repeat/summary.json)

| 模型与绑核 | 墙钟中位数及范围（s） | 吞吐（kcycles/s） |
| --- | ---: | ---: |
| 主线 gsim，单线程，CPU 2，96 MiB L3 | 67.982（67.821–68.081） | 1.471 |
| 主线 gsim，单线程，CPU 10，32 MiB L3 | 98.054（97.248–98.871） | 1.020 |
| 修复后的 GrhSIM，16 线程，CPU 0–15 | 6.429（6.345–6.443） | 15.554 |

此负载下修复后的 16 线程 GrhSIM 吞吐是主线 gsim 在 CPU 2 上的 **10.6 倍**，是 CPU 10 上的 **15.3 倍**。所有这些运行均通过 NEMU DiffTest。100,000 周期上限处，主线 gsim 重复得到 PC `0x80000c10`、250,845 条退休指令和 99,997 个核内周期；GrhSIM 得到 PC `0x80000c1a`、250,838 条指令和 99,995 个核内周期。因此吞吐比较基于相同周期上限和输入，停止边界的退休签名有少量差异。

对同版香山的 GrhSIM FIRRTL 路径，取生成上述 SystemVerilog 时一并导出的 `SimTop.fir`。原生前端只接受 FIRRTL 6.0.0，直接读取 7.0.0 时停在版本检查。仅将副本的首行改为 6.0.0 后，firtool 1.149.0 分别解析两份输入，输出的 FIRRTL dialect IR 哈希一致。修复前，GrhSIM 读取副本时匿名常驻内存达到 175 GiB，被本机 OOM 终止。限制前端地址空间为 172 GiB 后重试，仍未生成检查点。该次重试的驱动在启动前端时清除了 `LD_PRELOAD`。修复后的整机前端峰值 RSS 为 61.64 GiB，已生成检查点。基于该检查点，16 分区、16 线程的整机吞吐实测为 1.731 kcycles/s。[版本诊断](../../ptmp/grhsim-mt/legacy-a8-16/firrtl-16/model/logs/frontend.log) · [IR 核对](../../ptmp/grhsim-mt/legacy-a8-16/firrtl-16/compare-input.log) · [内核 OOM 记录](../../ptmp/grhsim-mt/legacy-a8-16/firrtl-16/kernel-oom.log) · [重试记录](../../ptmp/grhsim-mt/legacy-a8-16/firrtl-16/retry.log) · [M7 FIRRTL 16 分区测速](M7-firrtl-acceptance.md#16-分区与-16-线程)

沿用原 16 分区驱动适配，从冻结的 PGO 校准和八组原始标签恢复构建，驱动自行细化、选中 seed 1 并传递 P13。重建包与测速包的分区标签、全部生成源码和模型静态库逐字节一致。旧版选择文件缺少峰值字段时，重新发射也从原 P2 评分报告读出 P13。[驱动选择记录](../../ptmp/grhsim-mt/legacy-a8-16/repair/verified/selection.json) · [重建包对照](../../ptmp/grhsim-mt/legacy-a8-16/repair/package-rebuild.log)

全量 `make test_wolvrix` 的 127 项测试通过，新增用例覆盖 64 位和 4,096 位拼接的活动边界。`make test_grhsim32_native_tools` 的 5 项测试通过。[Wolvrix 回归日志](../../ptmp/grhsim-mt/legacy-a8-16/repair/test-wolvrix-final.log) · [原生工具回归日志](../../ptmp/grhsim-mt/legacy-a8-16/repair/test-native.log)

已有这些 ELF 时，在仓库根目录执行下列命令可重跑五组交替对照。`run_dir` 应指定新的输出目录。性能数字的适用范围为上述全 RTL、16 个物理核和这份 CoreMark 工作负载。

```sh
D=ptmp/grhsim-mt/legacy-a8-16/repair
make -f "$D/Makefile" benchmark run_dir="$PWD/$D/interleaved-repeat"
```

## a8e7e386d 的 FIRRTL 前端内存增长

原始运行在约 175 GiB 匿名 RSS 处被内核终止。用同一前端和改过版本头的输入做整机诊断，单线程在三轮接口推断后开始把模块转成 GRH。开始处理 `TLToAXI4` 时 RSS 为 16.79 GiB，到下一个模块时为 49.14 GiB。后续进入 `TLToAXI4_1` 时为 55.86 GiB，在本次 96 GiB 地址空间限制下触发 `std::bad_alloc`。首条错误位置是 FIRRTL 第 1,076,221 行，对应 `TLToAXI4_1` 的声明。此时尚未生成分区检查点。[内核 OOM](../../ptmp/grhsim-mt/legacy-a8-16/firrtl-16/kernel-oom.log) · [模块和阶段日志](../../ptmp/grhsim-mt/legacy-a8-16/firrtl-16/oom/full/frontend.log)

Rocket Chip 的 `ToAXI4.scala` 按 TileLink 的 `endSourceId` 初始化 `sourceStall` 和 `sourceTable`。在 `a8e7e386d` 的 `TLToAXI4_1` 中，两张表各有 65,540 项，FIRRTL 为初值逐项生成静态下标的 `connect`。在 `d2018eb9a` 的同名模块中，两张表各有 17 项。分别只提取该模块及其两个 Queue 子模块，使用相同前端单独运行。小表版本生成了 GRHB，大表版本进入该模块时 RSS 为 0.39 GiB，到 4.50 GiB 时按诊断阈值抓取堆快照并主动停止。[Rocket Chip 表定义](../../ptmp/xs-grhsim32-p22d-20261208/testcase/xiangshan/rocket-chip/src/main/scala/tilelink/ToAXI4.scala) · [提取脚本](../../ptmp/grhsim-mt/legacy-a8-16/firrtl-16/oom/fixtures.py) · [大表日志](../../ptmp/grhsim-mt/legacy-a8-16/firrtl-16/oom/iso-a8/frontend.log) · [小表日志](../../ptmp/grhsim-mt/legacy-a8-16/firrtl-16/oom/iso-d2/frontend.log)

修复前，`Lowerer::connect` 处理一次静态下标写入时，`replacePieceRange` 先替换对应片段，再调用 `materializePieces`。后者遍历当前全部片段，生成完整的 `grh.concat`。每次写入都留下一个中间拼接。GRH 为每个拼接输入保存操作数和反向使用记录。大表模块的堆采样显示主要分配栈经过 `Lowerer::connect → Lowerer::op → GraphStore::addOperand → addValueUser`。[FIRRTL 下标写入和拼接](../../wolvrix/lib/ingest/firrtl/lower.cpp) · [GRH 操作数与使用记录](../../wolvrix/lib/core/wolvrix.cpp) · [大表模块堆采样](../../ptmp/grhsim-mt/legacy-a8-16/firrtl-16/oom/iso-a8/profile.txt)

用单模块夹具向一个 N 项的一位输出向量按下标顺序写 N 次，只改变 N。在 lowering 完成、优化开始前直接统计所有拼接的输入数。五档都生成了检查点。N 从 512 增至 1,024 和 2,048 时，输入边数从 131,839 增至 525,823 和 2,100,223。五档计数均满足 `N(N+1)/2 + N − 1`。按此形态推算，单个 65,540 项向量仅顺序初始化就会产生约 21.48 亿条拼接输入边。[五档实测](../../ptmp/grhsim-mt/legacy-a8-16/firrtl-16/oom/scale.tsv) · [图计数探针](../../ptmp/grhsim-mt/legacy-a8-16/firrtl-16/oom/probe.cpp)

### 静态下标写入修复与复测

同一驱动的连续静态写入现在只替换被写区间。拆分区间时保留原值及其位偏移。需要整表旧值的条件覆盖、首次动态写入和最终发布驱动值时，前端才读取尚有效的区间并按高位到低位拼接。无条件整表覆盖直接丢弃先前区间。回归用例同时检查连续写入产生的拼接数，以及静态写入、条件覆盖和动态写入交错时的仿真输出。[实现](../../wolvrix/lib/ingest/firrtl/lower.cpp) · [回归用例](../../wolvrix/tests/ingest/test_firrtl_array_update.cpp)

沿用上文的夹具和同一个优化前计数探针，修复后五档均只生成一次拼接。[原始计数](../../ptmp/grhsim-mt/legacy-a8-16/firrtl-16/oom/scale.tsv) · [复测日志与检查点](../../ptmp/grhsim-mt/legacy-a8-16/firrtl-16/fixed)

| 向量项数 | 修复前拼接输入数 | 修复后拼接输入数 |
| ---: | ---: | ---: |
| 64 | 2,143 | 64 |
| 256 | 33,151 | 256 |
| 512 | 131,839 | 512 |
| 1,024 | 525,823 | 1,024 |
| 2,048 | 2,100,223 | 2,048 |

原设计提取的 `TLToAXI4_1` 及其两个 Queue 子模块通过全部前端优化和 `grh.verify`，生成 11,258,264 字节检查点。该次诊断沿用 jemalloc 和图计数探针，整个进程峰值 RSS 为 686,596 KiB（0.65 GiB）。单独统计 `TLToAXI4_1` 的原始 GRH，共 30 个拼接、262,218 条拼接输入，单次最多 65,540 条输入。[模块日志](../../ptmp/grhsim-mt/legacy-a8-16/firrtl-16/fixed/isolated/frontend.log) · [峰值 RSS](../../ptmp/grhsim-mt/legacy-a8-16/firrtl-16/fixed/isolated.time)

首次整机复测通过摄入后，在 `constant-analysis` 遇到另一处限制。设计中有四处 `smem array : UInt<512>[1][131072]`，每块总宽 67,108,864 位。常量状态证明尝试把整块初值装进一个 `slang::SVInt`，超过该类型的 16,777,215 位上限。保留相同几何形状以及各一个读端口和写端口即可复现。现在证明器在分配初值前检查表示范围，对超限状态保留原有存储及读写操作。该夹具已生成检查点。[整机首次复测](../../ptmp/grhsim-mt/legacy-a8-16/firrtl-16/fixed/model/logs/frontend.log) · [SRAM 复现输入](../../ptmp/grhsim-mt/legacy-a8-16/firrtl-16/fixed/diagnostic/sram.fir) · [修复前](../../ptmp/grhsim-mt/legacy-a8-16/firrtl-16/fixed/diagnostic/sram-before/frontend.log) · [修复后](../../ptmp/grhsim-mt/legacy-a8-16/firrtl-16/fixed/diagnostic/sram-after/frontend.log)

最终复测通过 `make xs_grhsim_p22d` 的 `--frontend-only` 入口，使用同一份只改过版本头的 2,287,171,253 字节 FIRRTL、同一份 SV helper 清单及单线程 lowering。原生前端加载当前修复后的 Wolvrix 库，完成全部优化并通过最终 `grh.verify`，生成 1,938,795,437 字节的 `memory.grhb`（SHA-256 `02208946013a009e4a4cd258636070c4f0624b9a99be279d5105927f09ab8f13`）。前端摄入耗时 170.80 秒，由 Make 启动至退出共 17 分 41.87 秒，峰值 RSS 为 64,638,420 KiB（61.64 GiB）。该墙钟包含与诊断任务并行的时段。两处修复合入工作树后，`make test_wolvrix` 的 127 项测试全部通过。[整机日志](../../ptmp/grhsim-mt/legacy-a8-16/firrtl-16/fixed/run-final/model/logs/frontend.log) · [资源计时](../../ptmp/grhsim-mt/legacy-a8-16/firrtl-16/fixed/run-final/frontend.time) · [检查点](../../ptmp/grhsim-mt/legacy-a8-16/firrtl-16/fixed/run-final/model/memory.grhb) · [回归日志](../../ptmp/grhsim-mt/legacy-a8-16/firrtl-16/fixed/run-final/test-wolvrix.log)

### FIRRTL 16 分区与 16 线程吞吐

在 Ryzen 9 7950X3D 上用 GrhSIM 运行完整香山 `a8e7e386d`。CPU 0–15 各执行一个分区，主线程参与仿真，另有 15 个工作线程。使用与上文相同的双迭代 CoreMark 镜像、NEMU 和 100,000 客体周期上限。三轮从最终 ELF 启动到退出的墙钟时间依次为 **58.438、56.936、57.769 秒**。按 100,000 除以中位数 **57.769 秒**计算，吞吐为 **1.731 kcycles/s**。三轮均通过 NEMU DiffTest，退休 250,838 条指令，核内周期数为 99,995，停止 PC 为 `0x80000c1a`，与同版 SV 的停止签名一致。[逐轮计时与签名](../../ptmp/grhsim-mt/legacy-a8-16/firrtl-16/a8-16x16-comparison/summary.json) · [模型、镜像与 NEMU 哈希](../../ptmp/grhsim-mt/legacy-a8-16/firrtl-16/a8-16x16-comparison/settings.json)

与上文同机、同负载的历史实测相比，SV 输入的 16 线程 GrhSIM 为 15.554 kcycles/s，是本次 FIRRTL 路径的 **8.99 倍**。FIRRTL 输入的主线 gsim 单线程固定在 CPU 2 时为 1.471 kcycles/s，本次 GrhSIM 为其 **1.18 倍**。[同机对照原始数据](../../ptmp/grhsim-mt/legacy-a8-16/mainline-gsim/benchmark-repeat/summary.json)

PGO 预热 16,000 周期，采样 84,000 周期，最终选择满足容量约束的 seed 5。三轮最慢分区均为 P0。在墙钟时间居中的第三轮，P0 每半步本地求值耗时 284.018 µs，其次是 P5 的 100.008 µs。[PGO 采样](../../ptmp/grhsim-mt/legacy-a8-16/firrtl-16/a8-16x16/pgo/probe-summary.json) · [分区选择](../../ptmp/grhsim-mt/legacy-a8-16/firrtl-16/a8-16x16/pgo/p2-seed-selection.json) · [第三轮分区计时与绑核](../../ptmp/grhsim-mt/legacy-a8-16/firrtl-16/a8-16x16-comparison/03-firrtl/run.log)

沿用上述整机检查点，初始图提取器在默认 8 MiB 进程栈下退出（SIGSEGV）。将构建栈上限调到 256 MiB 后完成依赖锥遍历和活动调度，随后在生成执行计划时报告 OpenLLC SRAM 的 `invalid packed initializer`。原检查点中每块 SRAM 的初值为 `67108864'bx`，超过单个 `slang::SVInt` 的位宽上限。[首次退出](../../ptmp/grhsim-mt/legacy-a8-16/firrtl-16/a8-16x16/build.log) · [执行计划诊断](../../ptmp/grhsim-mt/legacy-a8-16/firrtl-16/a8-16x16/logs/initial-graph-packed-init.log)

两态 GrhSIM 发射器现在直接使用数组的零初始化来表示 FIRRTL 生成的整块二进制零或 X 初值。原尺寸 SRAM 夹具完成初始图导出。生成模型在末行写入 512 位数据的最高 64 位，再读回首行和末行，分别得到零和写入值。`firrtl-memory` 回归通过。[发射器](../../wolvrix/lib/emit/grhsim_cpp.cpp) · [初始图日志](../../ptmp/grhsim-mt/legacy-a8-16/firrtl-16/a8-16x16/sram-graph.log) · [定向回归](../../ptmp/grhsim-mt/legacy-a8-16/firrtl-16/a8-16x16/test-memory.log)

链接历史版 DiffTest 驱动时，复用了仓库已有的 FIRRTL 端口名访问器，使其可以访问生成模型上的 `difftest__DOT__step` 等字段。最终计时使用默认进程栈。发射器修改后的 Wolvrix 全量回归通过 127/127。[驱动改动](../../ptmp/grhsim-mt/legacy-a8-16/firrtl-16/a8-16x16/grhsim-difftest-ports.patch) · [全量回归](../../ptmp/grhsim-mt/legacy-a8-16/firrtl-16/a8-16x16/test-wolvrix.log)

### FIRRTL 与 SV 吞吐差距的根因

同一份香山设计经过两条输入路径后，寄存器数组的分区边界和寄存器的写口数量发生了变化。FIRRTL 路径将大量计算合在一个无法继续切分的分区，同时在每个时钟边沿检查大量有优先顺序的写口。两者都能在最终 ELF 上直接测到。

将同两份 16 分区 ELF 都固定在 CPU 2 上以一个线程串行执行。每组两轮，各跑 100,000 个客体周期，均通过 NEMU DiffTest，结束 PC、退休数、核内周期数与 16 线程结果完全相同。部分单线程测量时段与只读图分析重叠。FIRRTL 的两轮墙钟为 173.25 和 174.01 秒，SV 为 83.67 和 83.63 秒。在一个线程上 FIRRTL 已需 **2.08 倍**墙钟。用单线程中位数和上文 16 线程中位数计算，FIRRTL 从 1 到 16 线程加速 **3.01 倍**，SV 加速 **13.01 倍**。两种模型的串行工作量差异和并行加速差异共同形成了 16 线程下的 **8.99 倍**墙钟差。[线程数对照](../../ptmp/grhsim-mt/legacy-a8-16/firrtl-16/throughput-cause/thread-control.json) · [运行配方](../../ptmp/grhsim-mt/legacy-a8-16/firrtl-16/throughput-cause/Makefile)

两组原始三轮测试各取墙钟居中的一轮，都是 200,104 个半步。FIRRTL 用时 57.769 秒，SV 用时 6.429 秒，差 51.340 秒。其中主线程分派分区并等待完成的 `part_eval` 窗口分别为 57.499 和 6.251 秒，差 **51.248 秒**。FIRRTL P0 本地求值占 284.018 µs/半步，加上输入和发布为 286.830 µs，整个并行窗口为 287.348 µs。SV 最慢的是 P11，本地总时间为 25.451 µs/半步。两次的绑核映射相同。[FIRRTL 中位轮](../../ptmp/grhsim-mt/legacy-a8-16/firrtl-16/a8-16x16-comparison/03-firrtl/run.log) · [SV 中位轮](../../ptmp/grhsim-mt/legacy-a8-16/mainline-gsim/benchmark-repeat/01-grhsim-16/run.log)

| 从实际检查点和最终模型取得的指标 | FIRRTL | SV |
| --- | ---: | ---: |
| 最大组合逻辑锥内的组合操作数 | 3,372,736 | 417,821 |
| 该计算锥包含的终点数 | 107,127 | 43,856 |
| 有多个写口的标量寄存器数 | 93,963 | 0 |
| 16 个分区生成的有序提交写口站点数 | 268,969 | 5,420 |
| 16 个分区在有序提交函数自身花费的 CPU 周期，按 perf 采样估计 | 378.18 Gcycles | 1.31 Gcycles |

硬件采样直接运行两份正式 ELF，固定 CPU 0–15，各执行 100,000 客体周期，均通过 NEMU DiffTest。表中 CPU 周期跨线程相加，用于比较执行工作量。分区临界路径另用上面的墙钟和分区计时衡量。[检查点、发射代码和硬件采样统计](../../ptmp/grhsim-mt/legacy-a8-16/firrtl-16/throughput-cause/evidence.json) · [FIRRTL 采样运行](../../ptmp/grhsim-mt/legacy-a8-16/firrtl-16/throughput-cause/fir/run.log) · [SV 采样运行](../../ptmp/grhsim-mt/legacy-a8-16/firrtl-16/throughput-cause/sv/run.log)

**数组读如何把工作集中到 P0。** 例如 `LoadQueueReplay.allocated` 和 `cause` 在 FIRRTL 中分别是 120 项的 1 位和 13 位寄存器数组。FIRRTL 读带下标的寄存器时生成 `registerReadArrayPort`。同一设计的 SV 已将它们展开为 240 个标量寄存器，每个寄存器在 SV 检查点中只有一个写口。RepCut 遇到标量寄存器读会停止向上追踪。遇到数组读时，它把所有读到该数组的组合锥终点与同一数组的写者合并。一个终点可以读取多个数组，这种合并可以跨数组传递。仅 `cause` 和 `allocated` 就分别出现在最大组的 9,717 和 8,644 个终点的读依赖中，二者可重叠。[FIRRTL 原声明](../../ptmp/grhsim-mt/legacy-a8-16/firrtl-16/fir6/SimTop.fir#L7502880) · [生成的 SV 标量](../../ptmp/xs-grhsim32-p22d-20261208/build/xs/grhsim32-p22d/rtl/rtl/LoadQueueReplay.sv#L849) · [FIRRTL 寄存器读](../../wolvrix/lib/ingest/firrtl/lower.cpp#L606) · [RepCut 合并规则](../../wolvrix/lib/transform/repcut.cpp#L2291)

对实际检查点按 RepCut 的三个合并阶段重放。在 FIRRTL 图上，仅按写目标归组，最大组有 3,073 个终点。合并数组读依赖后增至 **107,127**，再加入带返回值的外部调用依赖后仍为 107,127。该组的读依赖涉及 **1,604 个寄存器数组和 974 个 FIRRTL memory**。保持相同的写者分组，离线只加入带 `firrtl.memory` 标记的数组读依赖时，最大组为 17,717；只加入其余寄存器数组的读依赖时为 76,263。这两个数是图结构对照。正式运行中，整个 107,127 终点的组为原子 1071，超过容量后被单独分配给 P0。最终 P0 的分配清单只有这一个原子。PGO 将 seed 5 的普通分区峰值报为 P9，P0 的 `combined` 记为 0，孤立分区排除在这一评分之外。[FIRRTL 分阶段回放](../../ptmp/grhsim-mt/legacy-a8-16/firrtl-16/throughput-cause/fir/graph.log) · [SV 分阶段回放](../../ptmp/grhsim-mt/legacy-a8-16/firrtl-16/throughput-cause/sv/graph.log) · [按数组类别回放](../../ptmp/grhsim-mt/legacy-a8-16/firrtl-16/throughput-cause/fir/cones.json) · [孤立原子](../../ptmp/grhsim-mt/legacy-a8-16/firrtl-16/a8-16x16/initial_graph/isolation.json) · [最终 PGO 评分](../../ptmp/grhsim-mt/legacy-a8-16/firrtl-16/a8-16x16/pgo/p2-seed-selection.json)

这两张表在最终 FIRRTL 检查点中既有常数下标也有动态下标。`allocated` 有 2,640 个静态读口、12 个动态读口和 6 个动态写口，`cause` 有 2,400 个静态读口、133 个动态读口和 3 个动态写口。前端已运行 `split-static-array`，这类含动态访问的寄存器数组保留整张表。对整机数组读的归组条件再做离线对照，仅让全静态下标读口触发同组约束时，最大组有 52,389 个终点；仅让动态下标读口触发时为 49,815。正式规则将两类读口都按存储符号连接后，才出现 107,127 个终点的最大组。[两张表逐类端口](../../ptmp/grhsim-mt/legacy-a8-16/firrtl-16/throughput-cause/fir/indices.tsv) · [静态数组拆分条件](../../wolvrix/docs/transform/split-static-array.md) · [仅静态读口合并](../../ptmp/grhsim-mt/legacy-a8-16/firrtl-16/throughput-cause/static-only/graph.log) · [仅动态读口合并](../../ptmp/grhsim-mt/legacy-a8-16/firrtl-16/throughput-cause/dynamic-only/graph.log)

**有序写如何增加每拍成本。** FIRRTL lowering 为寄存器的受控连接生成写口，并为带复位的状态另建复位写口。整机 93,963 个多写口标量寄存器中，90,861 个有独立复位写口。例如 `mmioDiverger.receiptQueue.maybe_full` 在 FIRRTL 检查点有一个普通写口和一个异步复位写口；对应的 SV 把复位和更新放在同一 `always` 内，SV 检查点只有一个写口。GrhSIM 对同一标量的多个写口保留 `writerOrder`，在提交阶段按序检查事件和使能。仅 FIRRTL P0 就有 83,543 个有序写口，生成 41 个提交函数块。在 P0 线程采到的 307.25 Gcycles 中，**122.52 Gcycles（39.9%）**落在有序提交函数自身，**131.40 Gcycles（42.8%）**落在 1,782 个不同的组合求值批次自身。占比最高的单个组合批次仅 2.24 Gcycles。两项开销合计占 P0 线程采样周期的 **82.6%**。[FIRRTL 写口生成](../../wolvrix/lib/ingest/firrtl/lower.cpp#L877) · [独立复位写口](../../wolvrix/lib/ingest/firrtl/lower.cpp#L1719) · [对应的 SV 更新](../../ptmp/xs-grhsim32-p22d-20261208/build/xs/grhsim32-p22d/rtl/rtl/Queue1_CHIRSP_1.sv#L75) · [有序写口判定](../../wolvrix/lib/emit/grhsim_cpp.cpp#L14129) · [P0 周期采样](../../ptmp/grhsim-mt/legacy-a8-16/firrtl-16/throughput-cause/fir/profile.json)

### 在 FIRRTL 前端整理 RepCut 的输入

P22D 的 FIRRTL 前端在现有 `split-static-array` 中开启有限的一维寄存器数组拆分。常量下标直接读对应的标量寄存器，动态读沿用原下标和越界保护，动态写逐行生成地址匹配使能。对于同一 FIRRTL 标量寄存器，`register-write-normalize` 再将事件相同的全宽写按 `writerOrder` 合成一个写口。两项均在写入前端检查点前完成。[原生前端](../../tools/grhsim32/frontend.cpp) · [数组拆分条件](../../wolvrix/docs/transform/split-static-array.md) · [标量写口合并条件](../../wolvrix/docs/transform/register-write-normalize.md)

从同一份 `a8e7e386d` FIRRTL 提取了 `LoadQueueReplay` 及其依赖的四个模块。新选项在拆分阶段处理了 142 个混合下标状态族。最终检查点中，`allocated` 和 `cause` 各有 120 个独立寄存器。模块内写口合并阶段共处理 16,553 个标量寄存器，删除 33,601 个写口。由于拆分也会产生新的逐行写口，整个模块从 9,596 个写口变为 18,407 个，有多个写口的状态从 3,029 个降至 21 个。两份检查点均通过 `grh.verify`。[原始模块统计](../../ptmp/grhsim-mt/legacy-a8-16/firrtl-16/precut-validation/module-before/writers.tsv) · [优化后模块统计](../../ptmp/grhsim-mt/legacy-a8-16/firrtl-16/precut-validation/module-after/writers.tsv) · [前端日志](../../ptmp/grhsim-mt/legacy-a8-16/firrtl-16/precut-validation/module-after/frontend.log)

同版 `LoadQueueReplay.sv`、两个子模块和断言 helper 走 SV 的 P22D 前端。12 月 9 日保留的原生前端与本次前端均通过 `grh.verify`，输出的两个 GRHB 逐字节相同，均为 24,441,580 字节，SHA-256 为 `9e717f817a1bd35202490032637cb0740c2ea207c57cd95e6f90e74394b5819d`。[检查点哈希](../../ptmp/grhsim-mt/legacy-a8-16/firrtl-16/precut-validation/sv-control/checkpoints.sha256) · [输入哈希](../../ptmp/grhsim-mt/legacy-a8-16/firrtl-16/precut-validation/sv-control/inputs.sha256)

再用本次前端从同版香山的 2,146 个 SV 文件重新生成整机检查点，并应用基线中的三项定向 memory 转换。新检查点与产生 15.554 kcycles/s 基线的冻结检查点逐字节相同，均为 1,014,254,296 字节，SHA-256 为 `4c9915ac10975d49f53fd49080451e84e41197b79c18e4a15a20c675b1636dd4`。[整机哈希对照](../../ptmp/grhsim-mt/legacy-a8-16/firrtl-16/precut-validation/sv-control/whole-a8-rss/checkpoints.sha256) · [SV 前端日志](../../ptmp/grhsim-mt/legacy-a8-16/firrtl-16/precut-validation/sv-control/whole-a8-rss/logs/frontend.log)

同一香山整机通过前端 `grh.verify`。数组拆分阶段处理 2,040 个混合下标状态族，写口合并阶段处理 111,636 个标量寄存器、删除 184,142 个写口。下面的计数取自最终检查点及其 RepCut 初始图。前端从摄入到存盘耗时从 1,060.6 秒增至 1,112.4 秒，两次均与其他验证任务部分重叠。[前端日志](../../ptmp/grhsim-mt/legacy-a8-16/firrtl-16/a8-precut-16x16/logs/frontend.log) · [整机结构统计](../../ptmp/grhsim-mt/legacy-a8-16/firrtl-16/precut-validation/structural-metrics.json)

| 整机指标 | 修改前 | 修改后 |
| --- | ---: | ---: |
| 同时保留常量和动态下标访问的普通寄存器数组 | 1,290 | 285 |
| 显式 FIRRTL memory 声明 | 2,066 | 2,066 |
| 多写口标量寄存器 | 93,963 | 91 |
| 最大组合逻辑锥的终点数 | 107,127 | 38,610 |
| 最大组合逻辑锥的组合操作数 | 3,372,736 | 1,724,735 |
| 最终 16 分区模型的有序提交写点 | 268,969 | 21,793 |
| P0 的有序提交写点 | 83,543 | 9,976 |

**16 分区／16 线程实测吞吐由 1.731 提升至 5.536 kcycles/s，达到原来的 3.20 倍。** 在同一台 Ryzen 9 7950X3D 上，将最终 ELF 绑定到 CPU 0–15，运行相同的 CoreMark 镜像、NEMU 和 100,000 客体周期上限。PGO 预热 16,000 周期、采样 84,000 周期，最终选中 seed 6。三轮墙钟依次为 18.071、17.788、18.065 秒，中位数由原先的 57.769 秒降至 18.065 秒。三轮均通过 NEMU DiffTest，结束 PC 为 `0x80000c1a`，退休 250,838 条指令，核内周期数为 99,995。[逐轮计时和签名](../../ptmp/grhsim-mt/legacy-a8-16/firrtl-16/a8-precut-16x16-comparison/summary.json) · [输入及 ELF 哈希](../../ptmp/grhsim-mt/legacy-a8-16/firrtl-16/a8-precut-16x16-comparison/settings.json) · [PGO 分区选择](../../ptmp/grhsim-mt/legacy-a8-16/firrtl-16/a8-precut-16x16/selection.json)

三轮最慢分区仍是 P0，最大逻辑锥仍被单独分配。墙钟居中的第三轮里，P0 的本地求值耗时从原来的 284.018 降至 86.389 µs/半步，其次是 P5 的 51.558 µs/半步。同版 SV 历史吞吐为 15.554 kcycles/s，是本次 FIRRTL 的 2.81 倍。Wolvrix 全量回归 127/127 通过。[中位轮分区计时](../../ptmp/grhsim-mt/legacy-a8-16/firrtl-16/a8-precut-16x16-comparison/03-firrtl/run.log) · [超容量逻辑锥](../../ptmp/grhsim-mt/legacy-a8-16/firrtl-16/a8-precut-16x16/initial_graph/isolation.json) · [回归日志](../../ptmp/grhsim-mt/legacy-a8-16/firrtl-16/precut-validation/test-wolvrix-final.log)

### 修复后 FIRRTL 与 SV 的剩余吞吐差距

沿用上节两个最终 GrhSIM ELF、16 个分区和同一份 100,000 周期 CoreMark。把两个 ELF 都固定在 CPU 2 上，用一个线程顺序执行全部分区，按 FIRRTL、SV、SV、FIRRTL 的顺序重跑。FIRRTL 的两轮墙钟为 120.28、121.29 秒，SV 为 83.65、83.98 秒。恢复各自的原生 16 线程布局后，FIRRTL 从 120.785 秒降至 18.065 秒（6.69 倍加速），SV 从 83.815 秒降至 6.429 秒（13.04 倍加速）。因此 16 线程的 2.81 倍差距中，单线程已相差 1.44 倍，并行加速比又相差 1.95 倍。四轮单线程运行均核验了与上节一致的 NEMU 停止签名。[单线程与 16 线程对照](../../ptmp/grhsim-mt/legacy-a8-16/firrtl-16/residual-gap/balance/native-scaling.json)

两种原生布局对调了两个 CCD。下面把两个 ELF 强制到相同的物理核映射，每格交错运行三次，取进程墙钟中位数。每次均核验 16 个线程的实际 CPU 掩码及 NEMU 签名。顺排让 FIRRTL 的 P0 落在 96 MiB L3 一侧，交换布局让 SV 的 P11 落在这一侧。两种共同布局下，FIRRTL 的最慢分区均为 P0，SV 的最慢分区均为 P11。[逐轮绑核和原始计时](../../ptmp/grhsim-mt/legacy-a8-16/firrtl-16/residual-gap/placement/runs/summary.json)

| 两个模型使用的布局 | FIRRTL，kcycles/s | SV，kcycles/s | SV / FIRRTL |
| --- | ---: | ---: | ---: |
| 分区 i → CPU i | 5.553 | 13.868 | 2.50× |
| 分区 i → CPU (i XOR 8) | 5.209 | 15.626 | 3.00× |

原生布局墙钟相差 11.636 秒，其中 11.595 秒落在并行求值窗口（17.847 对 6.251 秒）。FIRRTL P0 独占 PGO 后的超容量逻辑锥 1358，其本地时间合计 17.718 秒，每半步 88.545 µs，SV 最慢的 P11 为 25.451 µs。全体分区本地时间之和为 105.510 对 59.024 分区·秒，其中包含分区间的等待，多个分区在同一时段的计时会重叠。[计时分解与分配](../../ptmp/grhsim-mt/legacy-a8-16/firrtl-16/residual-gap/balance/findings.md)

**P5 的高计时有一半以上在等 P0。** FIRRTL 和 SV 分别融合了 99,929 和 99,928 对时钟边沿。一次融合调度内可以只调用一次求值的分区分别有 3 个和 14 个。FIRRTL 的 P0 先处理下降沿，再发布页表遍历器缓存（PtwCache）的 L0、L1 SRAM 门控时钟使能，P5 读取这两个值后才能继续上升沿求值。在生成的包装代码中分段计时，复用原有模型对象和 DiffTest harness。两轮中，P0 的下降沿求值耗时 7.45–7.49 秒，上升沿耗时 9.57–9.73 秒。P5 在两次求值之间等待及应用输入用了 5.63–5.65 秒，自身两次求值合计 4.54–4.64 秒。再对该通路加变化计数，99,929 对融合边沿中，下降沿发布的变化次数及 P5 实际更新次数均为零。其他输入或时段仍需保留锁存器的时序语义。这段等待与 P0 的工作重叠，不能直接从墙钟扣除。[两轮分段计时之一](../../ptmp/grhsim-mt/legacy-a8-16/firrtl-16/residual-gap/edges/run-1/timing.jsonl) · [第二轮](../../ptmp/grhsim-mt/legacy-a8-16/firrtl-16/residual-gap/edges/run-2/timing.jsonl) · [通路变化计数](../../ptmp/grhsim-mt/legacy-a8-16/firrtl-16/residual-gap/edges/run-4/timing.jsonl) · [门控信号在 FIRRTL 与 SV 中的来源](../../ptmp/grhsim-mt/legacy-a8-16/firrtl-16/residual-gap/edges/source.md)

**三个普通寄存器数组把不同的读锥连在了一起。** 从最终检查点保留全部终点、写口组和副作用组，重放分组，得到与原图相同的 170,661 组和相同的前五大组。下表每行累计移去指定符号的数组读锥同组约束。三个符号在同版 SV 检查点中分别是 6、160、384 个标量寄存器，各有一个写口。[重放方法、单项对照与读写端口统计](../../ptmp/grhsim-mt/legacy-a8-16/firrtl-16/residual-gap/arrays/report.md)

| 固定原终点的重放 | 全图最大组终点数 | FIRRTL 中对应的形态 |
| --- | ---: | --- |
| 原图 | 38,610 | 最大组含 1,724,735 个组合操作 |
| 移去 LQR freeList.allocateWindow | 31,693 | 6 × 7 位，3 个动态读、6 个静态写 |
| 再移去 ROB entryPairType | 22,828 | 160 × 2 位，320 个静态索引写、1 个整写 |
| 再移去 load DTLB entries.ppn_low | 12,116 | 48 × 8 × 3 位，按动态 way 整行写 |

最后一行中，原最大组的两个最大碎片为 11,627 和 9,105 个终点，原先的第二大组成为最大组。适合先在 FIRRTL 的 `split-static-array` 处理前两个族：前者因没有静态读被排除，后者因超过 128 个成员被排除，但两者所有索引写均能直接定位目标成员。ROB 的整写需要保留原优先级。多维 DTLB 的动态整行写可另行验证。该重放测量读锥之间的连接关系，吞吐增益仍需重建模型后测量。

**带语义标注的 FIRRTL 图跳过了两项已在 SV 生效的优化。** 分区重放对带语义树的图跳过 `clock-gate-fold`，代码注释说明要保留语义端点。SV 这一步折叠了 305 个锁存器，重写了 8,349 个使用点。最终的累加器成组优化 `accumulate-sink` 也检查同一条件：SV 建立了 32,391 项累加器表，FIRRTL 为 0。进入 RepCut 前，两条路径的 `logEndpoint` 标量写口相近（32,496 对 32,598）。最终常规提交代码里分别有 32,496 和 222 个。表项总数为整机统计，未逐项对应到 `logEndpoint`。这一差异值得在 FIRRTL 路径上用能保留语义端点的变换单独做 A/B。[分区重放条件](../../tools/grhsim32/partition.cpp#L163) · [累加器优化条件](../../wolvrix/lib/emit/grhsim_repcut_unit.cpp#L197) · [SV 重放日志](../../ptmp/grhsim-mt/legacy-a8-16/repair/final/initial/replay.log) · [生成代码对照](../../ptmp/grhsim-mt/legacy-a8-16/firrtl-16/residual-gap/work/report.md)

**当前 P0 的热点已经转到组合求值与常规提交。** 对原生 FIRRTL ELF 的 P0 按 `perf` 样本周期加权，总计 89.34 Gcycles，组合批次占 40.12，常规提交批次占 28.45，有序写提交降至 3.89（4.4%）。SV 的最慢分区 P11 对应的组合批次和常规提交批次分别为 19.49 和 2.95 Gcycles。按指令地址追踪 FIRRTL 最热的三个常规提交批次，三个带行号对象的机器码均与原对象一致。三个批次共 18.16 Gcycles，其中 11.47 落在 `LoadQueueReplay` 三个年龄矩阵的写使能检查及新值取用、比较，2.92 落在 `logEndpoint` 的标量写。两种输入的年龄矩阵都包含 2,460 个单比特状态。FIRRTL 的模块检查点中，2,460 个写使能均为两态恒真的 `!reset | reset`，数据端还带有复位选择和保持旧值的路径。SV 生成代码可共用条件。可在现有 FIRRTL `register-write-normalize` 中验证复位与自保持写的规范化，并用这三个批次的采样和整机吞吐核对收益。[FIRRTL 采样](../../ptmp/grhsim-mt/legacy-a8-16/firrtl-16/residual-gap/profile/profile.json) · [SV 采样](../../ptmp/grhsim-mt/legacy-a8-16/firrtl-16/throughput-cause/sv/profile.json) · [指令归属](../../ptmp/grhsim-mt/legacy-a8-16/firrtl-16/residual-gap/work/line-samples.tsv) · [模块写使能](../../ptmp/grhsim-mt/legacy-a8-16/firrtl-16/residual-gap/work/module-enables.tsv)

### FIRRTL 写使能与静态索引写数组的独立对照

在同一份 `a8e7e386d` FIRRTL 上分两次改前端。写口组在现有 `register-write-normalize` 合并 FIRRTL 标量写口时识别两态互补使能。对于胜出的数据选择，如果有一支直接读回同一寄存器，就把对应的保持条件移到写使能上，保留写口优先级和时钟事件。使用独立提取的 `LoadQueueReplay` 复测，三个年龄矩阵共 2,460 个写口的使能均从 `!reset | reset` 变为常量真，三个矩阵的样例数据端均保留复位选择。两份模块检查点均通过 `grh.verify`。[修改前](../../ptmp/grhsim-mt/legacy-a8-16/firrtl-16/residual-gap/work/module-enables.tsv) · [仅改写口](../../ptmp/grhsim-mt/legacy-a8-16/firrtl-16/upstream-ab/write-only/module/enables.tsv) · [写口变换](../../wolvrix/docs/transform/register-write-normalize.md)

组合组再扩展 `split-static-array` 的 FIRRTL 普通寄存器数组规则。对于索引写目标全已知的小表，允许读索引全部动态。对于 129–256 行且静态访问足够多的表，允许拆分静态写与整写。仍按总位宽、动态读口数和预计展开写口数限制转换。在同版 FIRRTL 的独立模块中，LQR 的 `allocateWindow` 从一个 42 位寄存器变为 6 个 7 位标量，各有一个写口。ROB 的 `entryPairType` 从一个 320 位寄存器（320 个索引写、1 个整写）变为 160 个 2 位标量，各有一个写口。两个模块的两组检查点都通过 `grh.verify`。[模块统计](../../ptmp/grhsim-mt/legacy-a8-16/firrtl-16/residual-gap/arrays-next/module-report.json) · [拆分规则](../../wolvrix/docs/transform/split-static-array.md)

两组整机检查点分别从原始 FIRRTL 重新生成，均通过 `grh.verify`。仅改写口时，最大逻辑锥有 38,610 个终点、1,711,625 个组合操作。组合组在整机额外拆分了 19 个混合索引状态族，实际重建的最大锥降至 19,090 个终点、968,779 个组合操作。另用当前前端重读 2,146 个 SV 文件，输出整机 GRHB 与此前 SV 性能基线逐字节相同。Wolvrix 全量回归通过 127/127。[写口组整机图](../../ptmp/grhsim-mt/legacy-a8-16/firrtl-16/upstream-ab/write-only/model/logs/initial-graph.log) · [组合组整机图](../../ptmp/grhsim-mt/legacy-a8-16/firrtl-16/upstream-ab/combined/model/logs/initial-graph.log) · [SV 检查点哈希](../../ptmp/grhsim-mt/legacy-a8-16/firrtl-16/upstream-ab/sv-control/checkpoints.sha256) · [回归日志](../../ptmp/grhsim-mt/legacy-a8-16/firrtl-16/upstream-ab/test-wolvrix.log)
