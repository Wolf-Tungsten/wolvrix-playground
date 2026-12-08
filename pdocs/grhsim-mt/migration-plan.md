# GRHSIM-MT 迁移任务规划

状态：第 7 节决策已于 2026-12-08 确认，可以从 M0 开工。日期：2026-12-08。

## 1. 目标与边界

把旧 GRH IR 上的多线程 GrhSIM 流程（P22D）迁移到新 Wolvrix IR 基础设施上，使用新 GRH IR（数组形状、合并后的寄存器定义）。

| 角色 | 位置 | 版本 |
| --- | --- | --- |
| 旧侧（迁移来源，行为与性能基准） | `ptmp/xs-grhsim32-p22d-20261208`，分支 `thj/xs-grhsim32-p22d-20261208` | 外层 `5c32e0c`，wolvrix `e3f7586` |
| 新侧（迁移目标） | 主检出，wolvrix 与外层均为 `grh/grhsim-mt` | 外层 `973eaf5`，wolvrix `adb91bb4` |
| wolvrix 合并基 | `84dbd2ca`（2026-07-14） | 旧侧 +78 提交，新侧 +249 提交 |

边界：

- 新侧现有的 grhsim 流程全部删除，只保留 FIRRTL 输入能力。
- 迁移前期输入仍是香山的 SV 输出（slang 前端），与旧流程一致，便于同输入对比。FIRRTL 输入在最后一个阶段才接入。
- 验收入口保持 `make xs_grhsim_p22d`（clang/clang++），32 线程、CoreMark、NEMU DiffTest。
- 不含 CModel（决策 D9）：五个可替换模型全部用 RTL。`tools/{bpu,rob_wb_meta,diff_rat_buffer}/` 与对应绑定脚本不迁移，Makefile 里 P22D 的模型默认值改为 rtl。
- 性能参考：本机（Ryzen 9 7950X3D，32 逻辑核）旧流程 8 次中位数 14.49 kcycles/s，见旧 worktree 的 `pdocs/xs_grhsim32_opt/TNO0027_p22d_local_benchmark_20261208.md`。该数字基于旧版香山 RTL；迁移使用主检出的新版香山（决策 D1），正式基线在 M0 用旧流程在新版香山上重测。

这不是一次 `git merge`。两侧都重写了同名文件（`activity_schedule.cpp`、`repcut.cpp`、`verilator_repcut_package.cpp`），核心头文件已换名换命名空间，文本合并没有意义。做法是按文件把旧侧实现移植到新 IR API 上。

## 2. 调研依据

三份 Codex 调研报告在 `ptmp/grhsim-mt-plan/`（未入库）：

- `report-A-old-flow.md`：旧流程从 `make xs_grhsim_p22d` 到 `emu` 的逐级追踪。
- `report-B-new-ir.md`：新 IR 移植指南，含旧 API 到新 API、旧 op 到新 op 的完整映射。
- `report-C-delete-and-overlap.md`：新侧 grhsim 删除边界，以及两侧都改过的文件清单。

本文中来自报告的事实没有逐条复核，M0 会核对其中影响方案的几条（第 6 节 M0）。

## 3. 旧流程概要

P22D 不走 pybind。`scripts/grhsim32.py` 编排一组直接链接 `wolvrix::lib` 的原生工具（`tools/grhsim32/`），分图用外部 Mt-KaHyPar CLI。

1. **RTL 与 CModel**：香山 `sim-verilog` 生成拆分 SV；BPU、ROB 写回元数据、DiffRatStateBuffer 三个 CModel 替换对应 SV 并提供 DPI 静态库。
2. **前端**（`grhsim32_frontend`）：slang 摄入，然后依次 `xmr-resolve` → `memory-read-retime` → `multidriven-guard` → `blackbox-guard` → `latch-transparent-read` → `hier-flatten` → `comb-lane-pack` → `comb-loop-elim` → `simplify`（两态，8 轮）→ `memory-init-check` → 按名选择的 `mem-to-reg`（3 个存储器）。输出二进制检查点 `memory.grhb`（705 MB）。
3. **初始图**（`grhsim32_initial_graph`）：`accumulate-sink`（bank 模式）→ `activity-schedule` → `EmitGrhSimCpp::analyzeExecutionPlan`，导出六轴超图和 postcut 模型。
4. **第一阶段分图**：8 个种子的 Mt-KaHyPar 求解，`postcut_refine` 选种并细化。
5. **重放与打包**（`grhsim32_partition replay`）：`repcut`（assignment-replay，32 分区）→ `clock-gate-fold` → `memory-write-coalesce` → `reg-to-mem`，再由 `EmitGrhSimRepCutPackage` 对每个分区单元跑 `accumulate-sink` → `activity-schedule` → `EmitGrhSimCpp::emit`。
6. **PGO**：给第一阶段模型插桩，跑 16k 预热 + 84k 采样周期，校准 postcut 模型，重加权超图，重新求解并选种。这是分图代价的 PGO，不是编译器 PGO。
7. **最终模型**：按最终标签重放、打包、编译（约 7.7k 个翻译单元），与 DiffTest harness 链接成 `emu`。

线程运行时是生成代码，由 `verilator_repcut_package.cpp`（名字有误导）发射：常驻自旋 worker、receiver-pull 双 bank 边界发布、negedge 与下一个 posedge 融合求值。

## 4. 新旧 IR 的关键差异

| 主题 | 旧 IR | 新 IR | 对移植的影响 |
| --- | --- | --- | --- |
| 核心 | `core/grh.hpp`，`wolvrix::lib::grh`，`OperationKind::kXxx` 枚举 | `core/wolvrix.hpp`，`wolvrix::lib::core`，op 由 dialect 注册（`dialect::grh::op::xxx`） | 大部分 Graph 方法同名，可机械替换；`compact()/freeze()` 会重映射 ID |
| 状态声明 | `kRegister` 与 `kMemory`（`width` 为行宽，`row` 为行数）分开 | 统一为 `grh.registerDecl`，存储器是带 `shape` 的寄存器，`width` 为总宽 | emit 与调度里按 kind 区分寄存器/存储器的分支要改为按 shape 区分 |
| 状态读写 | `kRegisterReadPort`/`kMemoryReadPort`，`kRegisterWritePort`/`kMemoryWritePort`/`kMemoryFillPort` | `registerReadPort`/`registerReadArrayPort`，`registerWrite[Mask]Port`/`registerWriteArray[Mask]Port`/`registerFillPort` | 索引是可变个数的前缀索引，支持多维和子数组 |
| 写优先级 | 可选的 `memoryWrite.priority`，0 最优先；无组时不保证次序 | 每个写口必须有唯一 `writerOrder`，最大者胜 | 提交顺序必须按 `writerOrder` 实现，不能依赖 op 次序 |
| 组合数组 | `kSliceArray(flat,index){sliceWidth}` | 值带一等 `shape`；`sliceArray(base,i…)`、`arrayCreate`、`combArrayUpdate` | emit、调度、分图代价都要认识新 op |
| 初始化 | `initValue` 字符串、`initKind/...` 并行数组 | 类型化 `InitSpec`（const/fill/readmem/random） | 状态初始化与 readmem 发射要重写 |
| 持久化 | JSON，旧侧另有二进制 `.grhb` | 新 JSON（ID 引用、带 shape 与语义树），无二进制格式 | 旧检查点、分区标签、PGO 画像全部不可复用，必须重新生成 |
| pass 框架 | 工厂在 `core/transform.cpp` | 工厂拆到 `transform/pass_factory.cpp`，有图级并行与输入校验 | 新增 pass 都在新工厂注册 |

旧流程依赖但新侧已删除的 pass：`comb-lane-pack`、`mem-to-reg`、`reg-to-mem`。旧侧独有、新侧没有对应物的 pass：`accumulate-sink`、`clock-gate-fold`、`memory-write-coalesce`、`predicate-set`、`slice-demand`（新侧 `used-bits` 角色相近）。

## 5. 移植量

P22D 路径上按行数排序的主要文件（旧侧行数）：

| 文件 | 行数 | 说明 |
| --- | ---: | --- |
| `lib/emit/grhsim_cpp.cpp` | 49,295 | 模型发射，旧 IR 调用点最多（约 2.5k 行命中） |
| `lib/transform/activity_schedule.cpp` | 18,615 | 新侧有合并基版本的移植（5,450 行），旧侧在其上加了约 12k 行 |
| `lib/transform/repcut.cpp` | 8,891 | 新侧有合并基版本的移植（6,567 行） |
| `lib/emit/verilator_repcut_package.cpp` | 7,591 | 含 GrhSIM 打包与线程运行时文本 |
| `lib/transform/reg_to_mem.cpp` | 5,914 | 新侧已删，需在带形状的状态上重做 |
| `tools/grhsim32/postcut_export.hpp` 等原生工具 | 约 10k | 外层仓库，直接用 IR API |
| `accumulate_sink` / `clock_gate_fold` / `comb_lane_pack` / `memory_write_coalesce` / `mem_to_reg` | 约 5.6k | 纯移植 |
| `repcut_{cost,assignment}_model`、`grhsim_activity_model`、`grhsim_repcut_unit` 等 | 约 3k | 纯移植 |
| `lib/core/grh_binary.cpp` | 1,063 | 需针对新 IR 重写编码 |

可利用的参照：新侧对 `repcut.cpp`（+465/−462）和 `activity_schedule.cpp`（+252/−1084）相对合并基的 diff，正是同一份代码从旧 IR 改到新 IR 的现成样例，移植旧侧版本时照此替换。

建议不迁移（旧侧存在但不在 P22D 路径上）：

- `kDecodeTable`、`kBehaviorStateGroup`、`kBehaviorComputeGroup` 及其 Python 降低辅助：`memory.grhb` 中三种 op 实例数为 0。连带的 ctz/popcount/gray-decode 内建函数也推迟。
- Verilator RepCut 打包分支（per-unit SV 导出与 verilate）。
- `tools/grhsim32` 中未被驱动脚本调用的可执行文件、`topo-graph-partition-harness/`、内嵌 mt-kahypar 后端、`grhsim-terminal-*` 初始分配、event-region 等默认关闭的探针。
- `WOLVRIX_GRHSIM_*` 中 P22D 配置为 0 的选项对应的代码路径，移植时保留开关但不作为验收对象。

## 6. 阶段划分

每个阶段一个验收门，过门后提交。所有构建、测试、安装都通过 Makefile 目标（缺目标先加目标），日志与临时产物放 `ptmp/`。

### M0 准备与基线冻结

- 把旧 wolvrix `e3f7586` 取进主 wolvrix 对象库并打本地引用（现在只能靠 `GIT_ALTERNATE_OBJECT_DIRECTORIES` 访问）。
- 给新侧删除前的状态打标签（wolvrix `adb91bb4`，外层 `973eaf5`），作为被删流程的唯一存档点。
- 保留旧 worktree 及其 `build/xs/grhsim32-p22d` 作为对照，不清理。
- 重建基线（决策 D1 的后果）：在旧 worktree 的副本里把香山、DiffTest、ready-to-run 切到主检出的版本（`d2018eb9a` / `6063fcf8` / `912f9212`），用旧流程重跑 `make xs_grhsim_p22d`。全部模型用 RTL（决策 D9，CModel 在新版 RTL 上绑不上），旧 `difftest/grhsim.mk` 的改动（`-pthread`、模型静态库链接方式）移到新版 DiffTest 上。这些修正 M5 原样复用。产出新版香山上的旧流程检查点与 8 次测速，作为 M2 对账和 M6 性能对比的同输入基线。
- 核对报告中影响方案的事实：新 SV 前端对香山是否产生 `combArrayUpdate` 和多维状态；`validateRtlInputWithoutSemanticPartitions` 是否会拒绝 SV 路径的图；旧侧 `e3f7586` 是否已推送到远端。
- 确认第 7 节决策项。

门：旧流程（全 RTL 模型）在新版香山上跑通并有测速数据。

### M1 删除新侧 grhsim 流程

wolvrix 内删除：

- `include|lib/dialect/grhsim`、`include|lib/transform/grhsim*`（含 `grhsim-{simplify,guide,partition,emit}`、`grhsim-event-session.hpp`、`grhsim-stats.hpp`）、`include|lib/emit/grhsim*`、`grhsim_runtime.*`、`emit/readmem.hpp`。
- `core/sample_replay.*`、`transform/replay_eval.hpp`、`app/grhsim_sample_replay.cpp`、`app/grhsim_guide_size.cpp`、孤儿头 `transform/hrbcut.hpp`、`event_exemption.*`。
- 对应的 pass 工厂项、pybind 动作（`emit_grhsim_cpu_st_cpp`、`emit_grhsim_single_clock_cpu_st_cpp`、`store_text`）、CMake 源与测试登记、`docs/grhsim.md`、`docs/grhsim-rules/`、`docs/history/grhsim-ir/`。
- 新侧的 `activity_schedule.*`、`repcut*.{hpp,cpp}`、`verilator_repcut_package.*` 及其适配器先留到 M3/M4，由旧侧移植版整体替换。

外层删除：`scripts/grhsim/`（118 个文件）、`scripts/grhsim_flow.py`、`scripts/check_grhsim_rules.py`、Makefile 中对应目标与 include，`pdocs/grhsim.md` 等记录归档不删。

必须先处理的耦合点：

1. `lib/transform/input_validation.hpp` 包含 `transform/grhsim/validation.hpp` 并检查 `grhsim::kPartition` 与 `grhsim.logicDomain`。通用 pass 都经过它，要把这两处检查挪走或删掉。
2. 单时钟标记：`grh/ops.cpp:277`、`split_nodes.cpp:1958`、`split_static_array.cpp:3251` 读 `grhsim.model`，随 `event-exemption` 一起清掉。
3. FIRRTL 测试的仿真预言：`tests/ingest/firrtl_emit_fixture.hpp` 和 `tests/transform/grhsim_oracle.hpp` 用被删的 CPU 发射器做等价检查，涉及 `test_firrtl_{comb,state,memory,effects,array_update,target}.cpp`、`test_ingest_mixed.cpp` 及若干通用 DCE 测试。本阶段保留解析、链接、类型、语义树断言，仿真断言先停用并列清单，M7 用新后端恢复。
4. 外层 FIRRTL 脚本 `xs_firrtl_compare.py`、`xs_firrtl_replacer.py`、`xs_firrtl_rob_source.py` 从 `scripts/grhsim` 导入辅助函数，保留输入采集与摄入部分，模型生成部分停用。
5. 保留不动：`grhsim.firrtl.provenance*` 属性名与 `GRHSIM_TRACK_PROVENANCE`（改名会影响检查点与外层工具）、`node_attributes`、`semantic_tree`、`node_evolution`、`semantic_exchange`、`grh-pre-flatten` 前缀的全部 8 个阶段、`load.cpp` 对旧仿真检查点的显式拒绝。
6. `AGENTS.md` 中事件流水线、规则表、`make check_grhsim_rules` 的条目同步删除。

门：wolvrix 全量构建通过；保留的 ctest 全绿；FIRRTL 摄入基准与 `test_ingest_*` 目标通过；`rg -i grhsim` 的剩余命中都在上面第 5 条的保留清单内。

### M2 前端与检查点对齐（SV 输入）

- 把 `tools/grhsim32/frontend.cpp` 与 `selected_mem_to_reg.hpp` 移到新 API，前端 pass 链沿用旧顺序。
- 重新实现三个新侧缺失的前端 pass：`comb-lane-pack`（针对新的数组类型与索引约定）、`mem-to-reg`（在带形状的 `registerDecl` 上按名选择并拆行），`accumulate-sink` 需要的 `skipAccumulateSinks` 配合项。
- 把旧侧对 SV 摄入的修正补到 `lib/ingest/sv.cpp`：DPI 输入采样与阻塞 copy-out、稀疏/索引存储器写消费 DPI 结果、比较与拼接乘法的表达式定宽。用旧侧新增的摄入测试当探针，逐条确认新侧是否已有等价行为。
- 通用 pass 的旧侧增量（`const_fold`、`redundant_elim`、`dead_code_elim`、`hier_flatten`、`comb_loop_elim`、`xmr_resolve`、`memory_read_retime`）多为编译期性能优化，新侧大多已有等价实现。只补功能性缺口（如相邻同源切片合并），性能项在香山前端耗时明显劣化时再补。
- 二进制检查点：针对新 IR 重写 `grh_binary`（新版本号，不兼容旧文件），覆盖 shape、domain、类型化属性。语义树在 SV 路径为空，M7 再扩展。

门：新前端对同一份香山 SV 产出检查点；`grh.verify` 通过；op 统计与 M0 在新版香山上重建的旧流程检查点对账，差异逐项有解释（旧版香山上的参考量级：寄存器声明 329,501、存储器声明 4,345、存储器读 1,683、存储器写 4,752、锁存器 88、DPI 调用 10,091）；二进制检查点与 JSON 往返一致。

### M3 单分区模型发射

- 移植 `accumulate_sink`、旧侧 `activity_schedule`（替换新侧同名文件）及其共享组件头、`grhsim_activity_model`、`grhsim_execution_plan`、`grhsim_cpp.cpp`、`grhsim_bool_lane_pack.hpp`、`grhsim_compiler_compat.hpp`。
- 发射器按新 IR 改造的要点：带 shape 的 `registerDecl` 走旧存储器路径，标量走旧寄存器路径；多维状态按行主序线性化；写口按 `writerOrder` 提交；`InitSpec` 驱动初始化；`sliceArray` 多索引、`arrayCreate`、`combArrayUpdate` 原生支持。
- 宽值运行时沿用旧流程的指针式、调用方提供缓冲的 helper 路线。`AGENTS.md` 中 `_BitInt` 例外属于被删流程，随 M1 一并撤销（见决策 D6）。
- 移植旧侧 `tests/emit/test_emit_grhsim_*` 与 `tests/transform/test_activity_*`、`test_accumulate_sink_pass`。
- 重新接上 `run_hdlbits_grhsim`，改为调用移植后的单线程发射。

门：移植的 emit/transform 测试全绿；HDLBits 全量 grhsim 回归通过；`analyzeExecutionPlan` 在香山检查点上跑通。

### M4 RepCut、打包与线程运行时

- 移植旧侧 `repcut.cpp`（替换新侧同名文件）、`repcut_{cost_model,assignment_model,initial_assignment,grhsim_scenarios}`、`grhsim_assignment_proposal`、`clock_gate_fold`、`memory_write_coalesce`、`predicate_set`、`reg_to_mem`（含 `reg_to_mem_bdd.hpp`）。
- `reg_to_mem` 的目标形态变为“把标量 `registerDecl` 族合并成带 shape 的 `registerDecl`”，行冲突优先级改用 `writerOrder` 表达。新侧 `register-write-normalize` 只覆盖守卫/保持归一化，不能替代。
- 移植 `verilator_repcut_package.cpp` 的 GrhSIM 分支与 `grhsim_repcut_unit`、`grhsim_partition_work`、`grhsim_repcut_package.hpp`。生成的运行时文本（worker、receiver-pull、融合求值）原样保留。
- 工厂补齐旧 `repcut` 选项：`-max-boundary-bundle-bits`、`-cost-model`、`-weight-mode`、`-initial-assignment` 与通信权重系列。
- 移植对应测试（`test_repcut_*`、`test_emit_grhsim_repcut_package`、`test_reg_to_mem_pass`、`test_memory_write_coalesce`、`test_predicate_set`）。

门：测试全绿；小设计上 2/4 分区多线程模型与单分区模型逐周期一致。

### M5 外层工具链与香山跑通

- 从旧分支按路径取入：`scripts/grhsim32.py`、`grhsim32_pgo_probe.py`、`grhsim_compiler.py`、`repcut_grhsim_*`、`config/grhsim32.json`、`tools/grhsim32/`（只取在用的）、旧 Makefile 的 P22D 目标段（模型默认值改为 rtl）。CModel 目录与绑定脚本不取（D9）。
- `tools/grhsim32` 中 `fine_state_probe.cpp`、`initial_graph.hpp`、`postcut_export.hpp`、`repcut_grhsim_assignment_extract.hpp` 直接操作 IR，按新 API 移植；postcut 模型二进制格式保持不变，使 `postcut_refine`、`pgo_calibrate`、`score` 不必改。
- PGO 探针脚本解析发射出的 C++ 与注解，发射格式保持不变即可沿用。
- 香山、DiffTest、ready-to-run 用主检出的版本，DiffTest 的 harness 改动取 M0-A2a 的移植（分支 `grhsim-mt/m0-a2a-difftest`，`c53962d`）；选中存储器路径用 `socMisc`。主检出 `grhsim.mk` 里属于被删流程的模型编译选项与 perf/supernode 计时 ABI 宏随之清理。

门：`make xs_grhsim_p22d` 先关 PGO 跑通第一阶段并通过 100 周期冒烟，再开两阶段 PGO 全流程跑通。

### M6 等价与性能验收

- CoreMark 100,000 周期、NEMU DiffTest、32 线程，连续 8 次全部通过。
- 性能与 M0 重建的基线（旧流程、新版香山、全 RTL 模型，7.70 kcycles/s，见 [M0-baseline.md](M0-baseline.md)）同机同条件对比，目标不低于其 97%，即 7.47 kcycles/s。低于此线时按阶段对账：分区统计（单元数、single-eval 单元数、跨分区 negedge 边）、每分区 TSC 计时、生成代码规模（翻译单元数）。
- 清理：pybind 的 `emit_grhsim_cpp`、`emit_grhsim_repcut_package` 及旧 `tests/pybind`；`wolvrix/docs` 中流程文档；`AGENTS.md` 更新为新的文件布局与命令；在本目录记录验收数据。

### M7 接入 FIRRTL 输入

- 让 `activity-schedule` 与 `repcut` 接受带语义树的图，并处理 FIRRTL 摄入产生的 `combArrayUpdate` 与多维状态。
- 检查点编码扩展到语义树与语义绑定。
- 用新后端恢复 M1 停用的 FIRRTL 仿真断言。
- 香山 FIRRTL 输入跑通 P22D 并与 SV 输入对比。CModel 目前是替换 SV 文件，FIRRTL 输入下的绑定方式需要另行设计（新侧 `external_bindings` 可用）。

## 7. 决策记录

D1、D2 由用户指定，D3–D8 按建议采纳（2026-12-08）。

| 编号 | 问题 | 结论 |
| --- | --- | --- |
| D1 | 用哪组香山/DiffTest 版本？旧侧是 XiangShan `a8e7e386d` / DiffTest `f399285f`，主检出是 `d2018eb9a` / `6063fcf8` | **已定：用主检出的新版本。** 为保住同输入对比，M0 先让旧流程在新版本上跑通并重测基线 |
| D2 | 先删后迁，还是迁完再删？ | **已定：先删（M1）。**两侧同名文件和 `grhsim` 命名大量冲突，先删才能干净落地。代价是 FIRRTL 仿真断言在 M1–M6 期间停用，存档靠 M0 的标签 |
| D3 | 二进制检查点是否保留？ | 保留并针对新 IR 重写。原生工具是多个独立进程，旧检查点 705 MB，JSON 会明显更大更慢 |
| D4 | Verilator RepCut 打包分支去留？新侧目前有 `scripts/wolvrix_xs_repcut.py` 在用 | 文件随 GrhSIM 分支一起移植，Verilator 分支保留编译但不作为验收对象。如果确认不再需要，M6 删除 |
| D5 | decode-table、behavior group 与内建函数 | 不迁移，P22D 检查点中实例数为 0 |
| D6 | `AGENTS.md` 中宽值 `_BitInt` 例外 | 随被删流程撤销，迁移后的后端回到指针式 helper 路线。之后要不要在新后端上重做该优化另议 |
| D7 | 外层仓库如何带入旧分支内容？两侧相对合并基分别 +239 与 +460 提交 | 按路径从旧分支取文件，不做分支合并。提交信息注明来源提交 |
| D9 | 新版香山上三个 CModel（BPU、ROB 写回元数据、DiffRat）都无法绑定：BPU 删了 `VictimBtb` 且端口大改，ROB 结构改为 352 行单记录，`DiffRatStateBuffer` 模块已不存在 | **已定：暂不加入 CModel。** 基线与迁移后的流程都用全 RTL 模型。CModel 的重做不在本次迁移范围内 |
| D8 | 旧 `pdocs/xs_grhsim32_opt/`（34 篇）与 `docs/grhsim32.md` | 一并取入主检出，作为流程与优化的设计记录 |

## 8. 风险

- **基线性能不再是 14.49 kcycles/s。** 新版香山配置不同（`DefaultConfig` 现为 16 MB TileLink L3、1 MB L2），且不含 CModel（D9）。M6 只和 M0 重建的全 RTL 基线比。

- **数组语义改变触及发射器的假设。** 旧发射器处处假定值是扁平位向量。SV 前端在新 IR 下会产生带形状的值与多索引读，发射、调度代价、位需求分析都受影响。M0 先摸清香山图里新 op 的实际分布，再定 M3 的工作面。
- **`reg-to-mem` 是重新设计而非移植。** 它决定大量寄存器阵列能否走存储器路径，直接影响性能。新 SV 前端可能已经把一部分阵列直接保留为带形状的状态，M2 的 op 对账会给出还剩多少要恢复。
- **写优先级语义相反。** 旧 `priority` 0 胜，新 `writerOrder` 大者胜，且旧无组写口没有次序保证。移植 `reg-to-mem`、`memory-write-coalesce`、提交发射时每处都要显式换算并有冲突用例。
- **分区标签与 PGO 画像绑定在图的 ASC 顺序与符号哈希上。** 新图必须整套重新生成，无法用旧标签做中间对拍。等价性只能在仿真结果层面比。
- **图规模与耗时。** 旧流程一次完整构建约 25 分钟，单次验证贵。M3、M4 的门尽量放在 HDLBits 和小设计上，香山只在 M2、M5、M6 跑。
- **性能回退难定位。** 生成代码风格任何变化都会影响 7k+ 翻译单元的编译结果。M6 的对账指标要在 M5 就开始采集。

## 9. 执行方式

- 具体的代码移植、构建、测试、测速由 Codex 执行，每个阶段拆成带明确验收门的任务书，任务书与日志放 `ptmp/grhsim-mt/<阶段>/`。
- 每个阶段结束在本目录追加一份验收记录（做了什么、门的结果、遗留项）。
- wolvrix 与外层仓库都在 `grh/grhsim-mt` 上提交，按 `feat`/`refactor`/`chore` 前缀保持原子提交。
