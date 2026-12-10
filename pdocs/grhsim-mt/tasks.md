# GRHSIM-MT 任务拆分与进度

规划见 [migration-plan.md](migration-plan.md)。每个任务交给 Codex（gpt-6.2-sol，ultra）执行，单任务墙钟上限 1 小时（任务书要求 50 分钟内收尾，60 分钟强制终止）。超时或未过门的任务拆成后续任务继续，不延长单次时限。

- 任务书：`ptmp/grhsim-mt/briefs/<任务号>.md`
- 日志：`ptmp/grhsim-mt/logs/<任务号>.log`
- 结果：`ptmp/grhsim-mt/status/<任务号>.md`
- 派发：`ptmp/grhsim-mt/dispatch.sh <任务号>`

两条并行线：A 线在独立 worktree 里重建基线，B 线在主检出里做删除与移植。测速任务（M0-A5、M6）必须在机器空闲时单独跑。

状态：待办 / 进行中 / 完成 / 部分 / 阻塞。

## M0 准备与基线

| 任务 | 线 | 内容 | 门 | 依赖 | 状态 |
| --- | --- | --- | --- | --- | --- |
| M0-B1 | B | 把旧 wolvrix `e3f7586` 取进主 wolvrix 对象库并建本地引用；两仓库打删除前标签；核对旧提交是否在远端；提交 `pdocs/grhsim-mt/` | 引用与标签可解析，主 wolvrix 内可直接 `git diff` 两侧 | 无 | 完成 |
| M0-A1 | A | 新建基线 worktree `ptmp/grhsim-mt/baseline-newxs`（旧分支代码 + 新版香山/DiffTest/ready-to-run），复用已有对象与已编译的原生工具，生成新版香山 SV | SV 生成成功；给出三个被 CModel 替换的模块在新旧 RTL 间的端口差异 | 无 | 完成 |
| M0-A2a | A | 把旧 GrhSIM harness 胶水移到新版 DiffTest；三个模型全部用 RTL，跑到前端检查点 | DiffTest 移植已提交；产出 `memory.grhb` 与 op 统计 | M0-A1 | 完成 |
| M0-A2b | A | CModel 处理 | — | — | 取消（D9：暂不加入 CModel） |
| M0-A3 | A | 旧流程在新版香山上跑通 `make xs_grhsim_p22d`（全部模型用 RTL；第一阶段、PGO、最终模型） | 冒烟通过，产出 `emu` | M0-A2a | 完成 |
| M0-A4 | A | 若 M0-A3 超时：从断点续跑到最终 `emu` | 同上 | M0-A3 | 不需要 |
| M0-A5 | A | 8 次 100,000 周期 32 线程测速；检查点 op 统计；写基线记录 | 8 次 DiffTest 全过；`pdocs/grhsim-mt/M0-baseline.md` | M0-A3，机器空闲 | 完成 |

## M1 删除新侧 grhsim 流程

主检出内串行执行，每个任务结束时 wolvrix 能构建、保留的测试通过。

| 任务 | 内容 | 门 | 依赖 | 状态 |
| --- | --- | --- | --- | --- |
| M1-B1 | 切断通用代码对 grhsim 的依赖：`input_validation.hpp` 的两处检查、单时钟标记（`grh/ops.cpp`、`split_nodes.cpp`、`split_static_array.cpp`）、删除 `event-exemption` | 构建通过，ctest 无新增失败 | M0-B1 | 完成 |
| M1-B2 | 测试解耦：FIRRTL 与通用测试中依赖 CPU 发射器的仿真断言停用并列清单，移除 `firrtl_emit_fixture.hpp`、`grhsim_oracle.hpp` 的依赖 | 保留的摄入/通用测试不再链接 grhsim 发射器且通过；停用清单写入 `pdocs/grhsim-mt/M1-disabled-assertions.md` | M1-B1 | 完成 |
| M1-B3 | 删除 wolvrix 源码：grhsim dialect、`transform/grhsim*`、`emit/grhsim*`、运行时、sample replay、相关 app、工厂项、pybind 动作、CMake 登记、仅仿真的测试 | 构建通过，剩余 ctest 全绿 | M1-B2 | 完成 |
| M1-B4 | 删除 wolvrix 的 grhsim 文档；外层删除 `scripts/grhsim/`、`grhsim_flow.py`、规则检查与对应 Makefile 目标；外层 FIRRTL 脚本解耦；更新 `AGENTS.md` | `make` 目标表无悬空引用；FIRRTL 输入与摄入目标仍可用 | M1-B3 | 完成 |
| M1-B5 | 阶段验收：全量构建、全量 ctest、`test_ingest_*` 目标、`rg -i grhsim` 余项审计；写 `pdocs/grhsim-mt/M1-acceptance.md` | 规划 M1 的门；删除清单分类审计 | M1-B4 | 完成 |

## M2 前端与检查点对齐（SV 输入）

主检出内串行执行（共用一个 wolvrix 构建目录）。M2-3 起的拆分会根据 M2-1 的普查结果调整。

| 任务 | 内容 | 门 | 依赖 | 状态 |
| --- | --- | --- | --- | --- |
| M2-1 | 普查：新 SV 前端 + 现有 pass 链跑新版香山 SV，逐阶段统计 op/形状/状态，对照旧流程检查点，列出失败项 | `pdocs/grhsim-mt/M2-census.md` | M1 | 完成 |
| M2-2 | 取入 `tools/grhsim32/` 的构建骨架与 `frontend.cpp`、`scripts/grhsim32.py`、`config/grhsim32.json`、P22D Makefile 目标（模型默认 rtl），前端移植到新 API，支持 `--frontend-only`（暂输出 JSON） | `make xs_grhsim_p22d` 的前端阶段在主检出跑通 | M2-1 | 完成 |
| M2-3 | `mem-to-reg`：在带形状的 `registerDecl` 上按名选择拆行，含测试 | 测试通过；3 个选中存储器在香山图上转换成功；另先查清 FIRRTL 前缀 `mux-tree-fold` 失败是否 M1 引入 | M2-1 | 完成 |
| M2-4a | `comb-lane-pack`：分析核心与标量根改写，含测试，前端启用 | 测试通过；香山图上 `grh.verify` 通过；打包统计对照旧基线（2,254 组、25,811 根、815,123 bit） | M2-3 | 完成 |
| M2-4b | `comb-lane-pack`：补齐与旧基线的差距（若有） | 统计与旧基线一致或差异有解释 | M2-4a | 不需要（差异已分类解释） |
| M2-5 | SV 摄入修正：把旧侧新增的摄入测试移植为探针，逐条确认并补缺口 | 探针全绿 | M2-1 | 完成 |
| M2-6a | `xmr-resolve` 性能（新 241–247 秒，旧 1.6 秒），先做，后续每次前端验证都受它拖累 | <10 秒，检查点逐字节不变，102/102 | M2-2 | 完成 |
| M2-6b | 相邻同源切片合并等通用 pass 功能缺口 | 对应测试通过 | M2-1 | 完成 |
| M2-7 | 针对新 IR 的二进制检查点编解码，含往返与截断测试，前端改为输出二进制 | 与 JSON 往返一致；香山检查点读写时间有记录 | M2-2 | 完成 |
| M2-8 | 阶段验收：完整前端链跑香山，op 统计与 M0 基线检查点对账，写 `M2-acceptance.md` | 规划 M2 的门 | M2-2…M2-7 | 完成 |

## M3 单分区模型发射

调度任务书见 `ptmp/grhsim-mt/briefs/M3-activity-schedule.md`。

| 任务 | 内容 | 门 | 状态 |
| --- | --- | --- | --- |
| M3-1 | 移植 `accumulate-sink` 的 Audit、Drop、Bank 和 pass 工厂 | 旧用例移植通过，Bank 保留写口掩码、事件、初始化和 `writerOrder` | 完成 |
| M3-2a | 恢复跨计算节点传值的纯运算调度 | DPI、纯系统函数和下游组合运算按依赖顺序各执行一次 | 完成 |
| M3-2b | 恢复提交布局分组和同事件合并 | 4,096 布局分组保留，8,192 上限能够合并同事件组，组内按 `writerOrder` 排序 | 完成 |
| M3-2c | 移植 P22D 默认路径的单前驱与单后继计算节点合并评分 | 计算节点归属、扇出和拓扑顺序通过回归，冻结香山的调度普查和合并记录与前次一致 | 完成 |
| M3-2d | 移植共享事件区组件并核对其余旧侧计算调度差异 | 共享组件和循环细化回归通过，记录其余默认路径差异 | 完成 |
| M3-3a | 移植 activity model 和 execution plan 数据结构 | 带形状状态的写事件和读激活正确，场景位范围及非法 ID 回归通过 | 完成 |
| M3-3b | 从实际发射计划构建 `analyzeExecutionPlan` | 移植的执行计划测试通过，香山 GRHB 检查点可生成执行计划 | 完成 |
| M3-4a | 移植状态布局、布尔 lane 规划和编译器兼容 helper | 多维布局和写口解码、布尔规划、编译器探针通过回归 | 完成 |
| M3-4b | 将辅助代码接入单分区 C++ 发射，移植宽值 helper、DPI、Bank 和状态提交 | 发射测试及新 IR 的多维状态、数组操作与冲突写序回归通过 | 完成 |
| M3-5 | 恢复 HDLBits GrhSIM 入口并验收 | 全量 GrhSIM HDLBits 通过，香山执行计划通过 | 完成 |

## M4 及以后

到达时再按实际发现拆分。

| 阶段 | 验收 | 状态 |
| --- | --- | --- |
| M4 | `repcut`、局部 pass 和打包运行时；小设计多分区对拍；[形状状态合并](M4-reg-to-mem.md) | 小设计对拍通过，香山分区内恢复 3,880 组形状状态 |
| M5 | 原生工具、DiffTest harness、第一阶段及两阶段 PGO；[验收记录](M5-M6-acceptance.md) | SV 第一阶段及最终模型均通过 16,000 周期 DiffTest |
| M6 | 8 次 100,000 周期 DiffTest；同 M0 对比，并清理文档 | 最终 seed 2 通过 8/8，7.602 kcycles/s，超过 7.47 kcycles/s |
| M7 | 语义树与 `combArrayUpdate` 支持；GRHB 扩展；FIRRTL 仿真断言及[香山整机对拍](M7-firrtl-acceptance.md) | FIRRTL 两阶段 PGO 和最终 32 线程 100,000 周期 DiffTest 通过；FIRRTL 输入夹具的行为检查已恢复 |

## 进度记录

（每个任务结束后追加一行：日期、任务、结果、提交。）

- 2026-12-08 M0-B1 完成（4 分钟）。wolvrix 本地分支 `grhsim-mt/old-p22d` 指向 `e3f7586`；两仓库本地标签 `grhsim-mt/pre-delete`（wolvrix `adb91bb4`，外层 `973eaf5`）；四个提交都已在远端。外层提交 `446d0bd`。静态核对：新 SV 前端不产生语义树和 `combArrayUpdate`，校验器不会拒绝 SV 路径；但会产生带形状的值、`arrayCreate`、多索引 `sliceArray`、多维 `registerDecl`，M3 发射器必须支持这些。

- 2026-12-08 M0-A1 完成（19 分钟）。基线 worktree `ptmp/grhsim-mt/baseline-newxs`（分支 `grhsim-mt/baseline-newxs`，提交 `46f8e4c`），新版香山 SV 已生成。**三个 CModel 在新版香山上都触发停止条件，不是改端口能解决的**：BPU 端口 2,586→1,913，`VictimBtb` 被删，预测器行为变了；ROB 行数 160×2 槽→352 行单记录，写回 29→24 路，`robIdx` 8→9 位；`DiffRatStateBuffer` 模块整个不存在了。另：新版 `DefaultConfig` 是 `TLConfig` 的别名（16 MB TileLink L3、1 MB L2），旧版同名配置是 32 MB OpenLLC、2 MB L2。M0-A2 拆为 A2a（与 CModel 无关的部分，先做）和 A2b（等用户决定）。

- 2026-12-08 M1-B1 完成（25 分钟）。wolvrix 提交 `b2fdb5e8`。通用校验不再依赖 grhsim，`event-exemption` 与单时钟路径已删。全量 ctest 改动前后均为 117 通过 0 失败；随单时钟路径删掉了 5 个测试目标中的约 19 个测试函数（清单见 `ptmp/grhsim-mt/status/M1-B1.md`）。遗留：外层单时钟流程与 `test_grhsim_cpu_st_cpp_single_clock` 目标现已失效，M1-B4 清理。

- 2026-12-08 M0-A2a 完成（13 分钟）。DiffTest 移植提交 `c53962d`（分支 `grhsim-mt/m0-a2a-difftest`），基线驱动提交 `40f2878`（新增 `--frontend-only`、`--frontend-tool`；两个选中存储器路径 `nocMisc`→`socMisc`）。全 RTL 模型的旧流程前端在新版香山上跑通（160 秒）。检查点对比（旧版香山+三个 CModel → 新版香山全 RTL）：寄存器声明 329,501→311,342，存储器声明 4,345→4,806，存储器读 1,683→886，存储器写 4,752→4,181，锁存器 88→410，数组切片 6,872→11,403，DPI 调用 10,091→6,527，总 op 5,945,971→5,795,756。这组新数字是 M2 对账的参照。

- 2026-12-08 用户决定（D9）：暂不加入 CModel。基线与迁移后的流程都用全 RTL 模型（BPU、ROB 写回元数据、DiffRat、SSIT、Dispatch 均为 rtl）。M0-A2b 取消，M0-A3 的全 RTL 构建即正式基线。

- 2026-12-08 M1-B2 完成（24 分钟）。wolvrix 提交 `e8a1d251`，外层提交 `266056b`。32 个保留的测试源文件与仿真预言解耦，ctest 仍为 117 通过 0 失败。停用的仿真断言共 364 条，登记在 [M1-disabled-assertions.md](M1-disabled-assertions.md)，M7 据此恢复。遗留：外层 Makefile 中 FIRRTL comb/state/memory/effects/target/mixed 的包装目标仍期望生成的仿真 `run.mk`，M1-B4 处理。

- 2026-12-08 M0-A3 完成（25 分钟）。基线驱动提交 `9acaad1`（新增 `--resume`、`--prebuilt-tools`、`--stage-deadline`）。旧流程全 RTL 模型在新版香山上完整跑通：两阶段 PGO、最终 `emu`、100 周期冒烟通过；另跑 16,000 周期，DiffTest 开启，退休 6,896 条指令无失配。完整构建约 17.5 分钟；初始图 302,260 节点、598,792 边；第一阶段选种子 6，最终选种子 4；最终包 7,976 个翻译单元。M0-A5（测速）等 M1-B3 结束、机器空闲后再跑。

- 2026-12-08 M1-B3 完成（16 分钟）。wolvrix 提交 `4a22294a`：141 个文件，删除 58,290 行。ctest 登记 117→102（删 16 个仿真专用目标，新增 `transform-grh-passes` 承接原 `grhsim-transform-tests` 里的通用回归），102 通过 0 失败；Python 模块构建与 9 个摄入测试通过。另停用 7 处仿真观察断言（清单在 `ptmp/grhsim-mt/status/M1-B3.md`，M7 恢复时并入停用清单）。FIRRTL inspector 原先无条件调用被删的 pass，已改为报告语义树统计。非文档的 `grhsim` 余项 8 个文件，均为保留的兼容名（provenance 键、环境变量、旧检查点拒绝、trace 标签）。

- 2026-12-08 M0-A5 完成（9 分钟），**M0 全部完成**。外层提交 `4be3a66`，记录在 [M0-baseline.md](M0-baseline.md)。**正式基线：7.70 kcycles/s**（墙钟中位数 12.985 秒，范围 12.43–14.61 秒；8 次全部通过 DiffTest，各退休 238,535 条指令）。M6 的 97% 线为 7.47 kcycles/s。结构数据：32 分区、20 个 single-eval 单元、0 条跨单元 negedge 边、7,976 个翻译单元。

- 2026-12-09 M1-B4 完成（33 分钟）。wolvrix 提交 `3403d5b1`，外层提交 `34ab477`（480 个文件，删除 98,658 行，范围比预期的 `scripts/grhsim/` 118 个文件大得多：还包括事件/CPU/单时钟的回归与性能配方、30 个 workload Makefile 中的退役规则等共 414 个路径）。`test_wolvrix` 102 通过；摄入目标全过；45 个保留的根目标与 28 个 workload 目标 `make -n` 通过。若干保留脚本被改写而非裁剪（FIRRTL inspector、compare/replacer、ROB trace 配方、pipeline manifest）。可选的 `test_firrtl_target`（1.6 GB 冻结输入）失败：`latch-transparent-read` 拒绝 ClockGate 夹具中的语义树成员关系，是否由 M1 引起待 M1-B5 查明。M1-B5 增加一项：对全部删除内容做分类审计，防止误删。

- 2026-12-09 M1-B5 完成（21 分钟），**M1 全部完成**。外层提交 `2a006d3`，验收记录在 [M1-acceptance.md](M1-acceptance.md)。删除内容分 21 组全部有结论：外层实际删除 407 个文件 92,882 行，wolvrix 删除 176 个文件 68,816 行。审计恢复了两项误删的通用能力：独立的 ROB FIRRTL 输入准备脚本（`scripts/prepare_xs_rob_firrtl.py`）和两个产物身份回归测试。香山整芯片 FIRRTL 摄入：删除后 139.85 秒，删除前（标签处隔离构建）140.14 秒，无退化。`test_firrtl_target` 的 ClockGate 失败在标签处同样出现，属既有问题，与 M1 无关。停用断言清单现为 364 + 7 条。

- 2026-12-09 M2-1 完成（31 分钟）。外层提交 `c555650`，结果在 [M2-census.md](M2-census.md)。新 SV 前端 + 现有 9 个 pass 在新版香山上全部通过，`grh.verify` 11/11，无阻断问题。要点：
  - 最终图 5,763,566 个 op（旧流程同 RTL 为 5,795,756），标量寄存器 311,336，rank 1 寄存器 4,809。旧的 4,806 个存储器与新的带形状声明按符号、深度、总宽一一对应。**没有**发现旧标量寄存器族在新前端下已合并为带形状状态，所以 `reg-to-mem` 的工作量不会因新 IR 而减少。
  - 香山图上全部形状都是 rank 1、单索引；语义树与 `combArrayUpdate` 为 0。M3 发射器可先按 rank 1 验收，多维等另带小夹具。
  - M3 发射器要支持的量：889 个索引读、4,184 个索引写（3,448 个带掩码）、11,407 个 `sliceArray`、5,008 个 `arrayCreate`（最多 1,024 个元素）、140 个多写口状态（最多 514 个写口）。
  - `xmr-resolve` 明显变慢：两次运行 47.9 秒与 176.0 秒，旧流程 1.6 秒。并入 M2-6。
  - JSON 检查点 1.65 GB，写 3.2 秒，读 36.3 秒，峰值内存约 20 GiB（旧二进制 690 MB）。支持 D3 保留二进制检查点。
  - `comb-lane-pack` 旧基线实测 2,254 组、815,123 个打包 bit，建议移植。

- 2026-12-09 M2-2 完成（29 分钟）。外层提交 `60ff0c2`。P22D 驱动、配置、Makefile 目标和原生前端已在主检出，前端移植到新 IR API。`make xs_grhsim_p22d --frontend-only` 在主检出跑通，产出的检查点与 M2-1 普查的最终图逐字节相同（1.65 GB）。前端耗时 378 秒，旧前端 160 秒，其中 `xmr-resolve` 占 247 秒（旧 1.6 秒）。`comb-lane-pack` 与 `mem-to-reg` 的槽位已留好，注册 pass 即可启用。前端之后的阶段会报“尚未迁移”。DiffTest 移植 `c53962d` 可无冲突套到主检出的 DiffTest 上，留到 M5。

- 2026-12-09 M2-6a 完成（47 分钟）。wolvrix 提交 `59e9615f`，外层提交 `8107e29`。`xmr-resolve` 在香山 SV 上 247 秒 → **1.36 秒**（旧实现 1.63 秒）；前端总耗时 378 秒 → **139 秒**（旧前端 160 秒）。检查点逐字节不变，102/102 通过。两处原因：逐次线性查找实例并整份复制端口名属性（修后 9.4 秒）；核心 `bindOutputPort` 每次追加端口都全量重算端口标志（修后 1.36 秒）。运行间的大幅波动与分配器历史有关，未完全查清，修复后不再相关。**待查**：整芯片 FIRRTL 走 `grh-pre-flatten` 前缀时，`xmr-resolve` 之后的 `mux-tree-fold` 拒绝语义树成员关系；此失败在 M2-6a 改动前就存在，是否在删除前标签处也存在由 M2-3 的第一步确认。

- 2026-12-09 M2-3 完成（17 分钟）。wolvrix 提交 `fbe6d309`，外层提交 `fd05924`。
  - **FIRRTL 前缀失败不是 M1 引入的**：删除前标签的隔离构建在同一份整芯片清单上以完全相同的诊断失败（`mux-tree-fold` 不支持语义树成员关系，守卫来自更早的 `b9b61d64`）。FIRRTL 输入能力未因删除而退化；该限制留给 M7。
  - `mem-to-reg` 已在带形状的 `registerDecl` 上实现并在前端启用。香山上 3 个存储器转为 6 个标量寄存器，统计差额与预期完全一致（标量声明 +6、带形状声明 −3、索引读写各 −3），6 个新寄存器的名字和位宽与 M0 基线检查点完全相同。`test_wolvrix` 103/103。前端 132 秒。
  - 现在寄存器声明 311,342、带形状声明 4,806、索引读 886、索引写 4,181，与旧流程同 RTL 的检查点（311,342 / 4,806 / 886 / 4,181）逐项相等。

- 2026-12-09 M2-4a 完成（34 分钟）。wolvrix 提交 `21f508ed`，外层提交 `c3700a2`。`comb-lane-pack` 已移植并在前端启用，`test_wolvrix` 104/104，香山上 `grh.verify` 通过。
  - 打包量略多于旧基线：2,338 组 / 26,313 根 / 831,503 bit，旧为 2,254 / 25,811 / 815,123。25,600 个根两侧共有；新增 713 个，其中 168 个是旧实现选中后在构建打包锥时失败的（旧构建器遇到前一组留下的切片），305 个是旧侧邻域内候选不足 4 个；旧侧独有 211 个，多为生成符号名对不上。差异已分类，不再做 M2-4b。
  - mux 改写成掩码选择只在两态下成立，新增显式 `-semantics` 选项，前端传 `2state`（与旧流程的隐含假设一致，现在是显式的）。
  - 最终图 5,798,865 个 op，旧流程同 RTL 为 5,795,756（差 0.05%）。前端 166 秒（旧 160 秒），其中 lane pack 16.7 秒（旧 7.6 秒）。
  - `accumulate-sink` 的识别谓词已随 `skipAccumulateSinks` 一并移植，两侧各排除 30,729 个累加更新；bank 降低留给 M3。

- 2026-12-09 M2-5 完成。wolvrix 提交 `1ed183f6`，外层提交 `5ad59db`。10 项摄入探针通过，`test_wolvrix` 104/104。新版香山的冻结 SV 清单与 M0 相同，11 个前端 pass 和 `grh.verify` 均通过。最终检查点有 5,798,747 个 op，定宽修正使 op 较 M2-4a 减少 118，DPI 调用和状态写口统计与 M0 一致。[M2-5 行为与验收记录](M2-sv-ingest-parity.md)

- 2026-12-09 M2-6b 完成。wolvrix 提交 `7598ae3d`。`redundant-elim` 合并同源、从高位到低位连续的静态切片，保留拼接结果的类型和符号。`transform-redundant-elim` 回归通过，覆盖整宽与部分合并、数组形状、两态和四态取值，以及 `simplify` 收敛。

- 2026-12-09 M2-7 完成。wolvrix 提交 `3dba3b65`，外层提交 `5e55af1`。GRHB v2 保留新 IR 的 shape、逻辑域、类型化属性、图顺序、别名、初始化、源位置和端口。回归覆盖损坏、截断、旧版本、尾随数据及语义树输入。香山检查点为 921,155,015 字节，写入 1.785 秒，独立进程读取 4.932 秒。重载通过 `grh.verify`，重载 JSON 与直接输出的 JSON 逐字节一致。数据见 [M2-acceptance.md](M2-acceptance.md)。

- 2026-12-09 M2-8 完成，**M2 全部完成**。香山最终图有 5,798,363 个 op，状态声明、读写口和 DPI 调用及导入计数与 M2-5 相同。相比 M2-5，arrayCreate −48、assign −6、concat −21、sliceStatic −309，总计 −384。相比 M0 同 RTL 检查点，总计 +2,607 个 op。`make test_wolvrix` 105/105，完整前端、二进制及 JSON 重载和 `grh.verify` 均通过。[对账记录](M2-acceptance.md)

- 2026-12-09 M3-1、M3-2a、M3-3a 完成。wolvrix 提交 `2e37e401`、`707d3660`，`make test_wolvrix` 107/107。`accumulate-sink` 已移植 Audit、Drop 和标量 Bank，按图清理，重复执行保留已改写的写口。调度回归覆盖 DPI 调用→纯系统函数→拼接的跨节点依赖。Activity model 支持带形状的寄存器读写活动和 `arrayCreate` 的位范围传播。执行计划与实际 C++ 发射器的连接由 M3-3b 完成。

- 2026-12-09 M3-2b 完成。wolvrix 提交 `11400edf`。调度导出供发射器布局使用的提交分组及顺序，显式设为 8,192 时合并同事件的基础分组。跨组冲突写序由 M3-4b 的发射器实现。香山整图首次调度暴露了旧新 IR 适配遗漏：克隆数组源值时丢失 shape，造成 263 个 `sliceArray` 校验失败。改用完整 LogicalType 后，`make grhsim32_schedule` 在 M2 冻结 GRHB 上转换 30,729 个累加器，调度得 52,024 个计算组和 477 个提交组，`grh.verify` 通过。整图日志见 `ptmp/grhsim-mt/M3-schedule-agent/xiangshan-schedule-final.log`。

- 2026-12-09 M3-4a 完成。wolvrix 提交 `34e184d3`，全量 CTest 110/110。状态布局和端口解码覆盖 73 位叶、多维前缀读写、掩码、填充、初始化和混合事件 `writerOrder`。布尔 lane 规划已改用新 GRH 操作类型。当前 Clang 22.1.2 的 native change-reduction 原始探针重现错码，按 P22D 已有的 `-fno-slp-vectorize` 路径复跑后 262,144 个转换全部通过。单分区 C++ 发射及逐周期验证仍待完成。

- 2026-12-09 M3-2c 完成。已移植旧 P22D 默认路径的单前驱和单后继合并评分，预先记录跨计算节点的值与生产节点。`transform-activity-schedule` 定向回归 1/1 通过，汇合与分叉用例核对了按不同边界值计权、计算节点归属、扇出和拓扑顺序。`make grhsim32_schedule` 用同一份冻结香山 GRHB 完成 Bank 和调度，`grh.verify` 通过，Bank 仍改写 30,729 个累加器。两次调度摘要 JSON 逐字节一致，15 轮合并记录去掉耗时后逐字节一致。计算组 52,024 个、提交组 477 个、DAG 边 552,578 条、边界激活边 2,184,760 条。前后各一次实测，计算合并耗时分别为 47.138 和 10.746 秒，调度为 90.799 和 54.386 秒。`time -v` 对包含构建的完整命令记录的最大 RSS 分别为 12,223,900 和 12,139,000 KiB。共享事件区组件及其余旧侧差异留给 M3-2d。[M3-2c 验收记录](../../ptmp/grhsim-mt/status/M3-2c.md)

- 2026-12-09 M3-3b 完成。`make grhsim32_schedule GRHSIM32_SCHEDULE_PLAN=1` 在冻结香山 GRHB 上完成 Bank、调度、`grh.verify` 和实际发射计划构建。规划耗时 12.567 秒。计划核对了 52,024 个计算组、477 个提交组、6,527 个 DPI 调用、402 个 latch 写口和 4,113 个数组写口。132 个多写口状态的 3,416 个写口按 `writerOrder` 提交。移植的计划测试还检查调用规划前后的生成源码逐字节一致。[整图日志](../../ptmp/grhsim-mt/M3-3b/xiangshan-plan-v4.log)

- 2026-12-09 M3-4b 与 M3-5 完成，wolvrix 提交 `4c68bd91`。状态和数组测试覆盖 73 位叶元素的整数组、前缀和叶读写、越界、广播、掩码及不同边沿的写序。Bank 回归对拍 3,000 周期，DPI 回归覆盖同边沿返回值和输出参数。恢复 `make run_hdlbits_grhsim` 后，`make run_all_hdlbits_grhsim_tests` 在 P22D 基线使用的 HDLBits `c129edc` 上通过 162/162。三级触发器回归确认首次求值能消费 `init()` 后的输入边沿。带参数的顶层通过固定头文件名连接原有测试。共享组件和 SCC 细化辅助代码的两项回归通过，显式事件区调度接入仍待完成。[HDLBits 日志](../../ptmp/grhsim-mt/M3-hdlbits/all-3.log) [发射测试日志](../../ptmp/grhsim-mt/M4-predicate/test-2.log)

- 2026-12-09 M3-2d 完成，wolvrix 提交 `94e77af6`。单终点和共享事件区、共享组件及 SCC 细化回归 3/3 通过。冻结香山检查点通过 `grh.verify`，默认调度摘要与 M3-2c 逐字节一致。[事件区验收记录](../../ptmp/grhsim-mt/status/M3-2d.md)

- 2026-12-09 M4 的 RepCut 显式分区重放、代价模型、初始分配、时钟折叠、`predicate-set`、`memory-write-coalesce` 和线程打包通过集成回归，`make test_wolvrix` 126/126。两分区和四分区分别以 push 和 receiver-pull 模式与单分区对拍，各 192 个半周期。四 lane 融合冒烟的轨迹逐字节一致，记录 95 对融合边沿。`reg-to-mem` 重新设计仍在进行。[集成回归](../../ptmp/grhsim-mt/M4-package/integrated-wolvrix.log) [融合冒烟](../../ptmp/grhsim-mt/M4-package/fused-smoke.log)

- 2026-12-09 M5 原生初始图已接通。小型 SV 检查点与冻结香山 GRHB 均完成六轴 HGR 导出，香山得到 302,261 个节点和 598,543 条超边。香山这次显式允许对 963 个共享相等解码组采用工作量上界。旧读回工具核对了 postcut 模型与 PGO 操作表。实际分区求解、模型构建和 DiffTest 仍待验收。[香山日志](../../ptmp/grhsim-mt/M5-initial-graph/xiangshan-v3.log) [二进制读回](../../ptmp/grhsim-mt/M5-initial-graph/verify-xiangshan.log)

- 2026-12-09 完成 `reg-to-mem` 的形状状态改写及行为回归，wolvrix 提交 `a88a3b52`。切分前的香山图可恢复 4,117 个组和 107,707 个标量寄存器，改写后 `grh.verify` 通过。[M4 验收](M4-reg-to-mem.md)

- 2026-12-09 M5 的全 RTL 香山 SV 第一阶段和两阶段 PGO 流程通过功能验收。最终采用六轴容量可行的 seed 2，16,000 周期 DiffTest 退休 6,896 条指令。[M5 记录](M5-M6-acceptance.md#m5-香山-sv-功能验收)

- 2026-12-09 M6 的八次 100,000 周期 DiffTest 均通过，吞吐中位数 5.24 kcycles/s。最慢分区 `part_0` 的求值中位数由 51.04 µs 增至 78.23 µs。该版本的分区重放仅合并 4 组标量状态，优化后的重放及测速待验证。[M6 记录](M5-M6-acceptance.md#m6-等价与性能)

- 2026-12-09 M7 的 GRHB v3、语义树分区及 FIRRTL 输入已合入外层提交 `1315d99`。优化编译的香山 FIRRTL 模型使用 32 线程跑完 16,000 周期 CoreMark DiffTest，与 SV 的退休指令、核内周期和结束 PC 一致。[M7 验收](M7-firrtl-acceptance.md)

- 2026-12-09 恢复 FIRRTL 数组、语义树、混合输入和冻结模块的运行时断言，wolvrix 提交 `ce569251`。`reg-to-mem` 保留 PGO 标识的改动为 `bc167f62`。相同 seed 2 恢复形状合并后八次 DiffTest 全过，最慢分区转为 `part_26`，性能门仍待完成。[固定 seed 复测](M5-M6-acceptance.md#恢复分区内-reg-to-mem-后复测)

- 2026-12-09 固定非重叠行写入改回普通提交批次，wolvrix 提交 `0adee922`。八次 DiffTest 全过，`part_26` 求值降至 59.49 µs，`part_0` 成为最慢分区。扩大合并的吞吐为 4.19 kcycles/s，低于默认声明保留的 5.24 kcycles/s，默认继续保留声明。[静态行复测](M5-M6-acceptance.md#静态非重叠行写入)

- 2026-12-09 重建默认 seed 2 后八次 DiffTest 全过，吞吐中位数为 4.69 kcycles/s。原始香山 FIRRTL 检查点也已按相同 SHA-256 重建，32 线程 16,000 周期及单线程 100,000 周期结果与 SV 一致。[默认模型测速](../../ptmp/grhsim-mt/M6-reg-to-mem/seed2-default-benchmark.log) · [FIRRTL 验收](M7-firrtl-acceptance.md)

- 2026-12-09 固定 seed 2 复测将 `part_0` 的性能差距定位到提交阶段。恢复隐式全掩码写口的冷分支布局后，吞吐由同轮的 6.26 增至 7.28 kcycles/s，`part_0` 求值由 66.87 降至 53.63 µs。四组交替测试的 32 次 DiffTest 全过。HDLBits 已切换到原生入口，通过 162/162。[M6 验收记录](M5-M6-acceptance.md#固定分区的提交阶段排查)

- 2026-12-10 香山 FIRRTL 的生产 P22D 完成 Stage 1、16,000 周期预热与 84,000 周期 PGO 采样、八组 P2 求解和最终编译。发射器把 `part_0` 的 132,068 个有序写口拆成 65 个翻译单元，拆分前后 PGO 映射一致。最终选择容量可行的 seed 4，32 线程通过 100,000 周期 DiffTest，退休 238,535 条指令，结束 PC `0x80000cde`。[M7 验收记录](M7-firrtl-acceptance.md#生产-pgo-流程)

- 2026-12-10 M6 正式测速通过。最终 seed 2 八次均通过 100,000 周期 DiffTest，吞吐为 7.602 kcycles/s，同轮 M0 为 7.743 kcycles/s。宽写口扫描只保留在实验产物中。Wolvrix 有序写口发射与跨文件写序回归提交 `0aab4ad6`，HDLBits 原生入口提交 `87351b1e`。[M6 验收记录](M5-M6-acceptance.md#正式吞吐验收)

- 2026-12-10 恢复 FIRRTL 四态存储器、F32/F33/F34 变换及单元素状态轴的输入夹具。Wolvrix 提交 `f5c131d3`、`46a7eecd`、`901356ec`。内联 GRH 夹具中尚未恢复的通用行为观察已在 M1 清单登记，作为后续回归工作。[FIRRTL 断言及验证](M7-firrtl-acceptance.md#恢复的仿真检查) · [M1 清单](M1-disabled-assertions.md#后续衔接)

- 2026-12-10 完成 `a8e7e386d` 的 16 线程、16 分区四组交替测速，32 次 DiffTest 全部通过。全 RTL 迁移后吞吐由 14.959 降至 13.569 kcycles/s（−9.29%），保留三个 CModel 时由 19.940 降至 18.433 kcycles/s（−7.56%）。[16 路对照](M5-M6-acceptance.md#a8e7e386d-的-16-线程与-16-分区对照)
