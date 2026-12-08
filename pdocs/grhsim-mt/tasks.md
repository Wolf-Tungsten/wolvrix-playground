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
| M0-B1 | B | 把旧 wolvrix `e3f7586` 取进主 wolvrix 对象库并建本地引用；两仓库打删除前标签；核对旧提交是否在远端；提交 `pdocs/grhsim-mt/` | 引用与标签可解析，主 wolvrix 内可直接 `git diff` 两侧 | 无 | 待办 |
| M0-A1 | A | 新建基线 worktree `ptmp/grhsim-mt/baseline-newxs`（旧分支代码 + 新版香山/DiffTest/ready-to-run），复用已有对象与已编译的原生工具，生成新版香山 SV | SV 生成成功；给出三个被 CModel 替换的模块在新旧 RTL 间的端口差异 | 无 | 待办 |
| M0-A2 | A | 按新版 SV 修正三个 CModel 绑定脚本；把旧 `grhsim.mk` 改动移到新版 DiffTest | 三个绑定步骤通过；前端产出 `memory.grhb` | M0-A1 | 待办 |
| M0-A3 | A | 旧流程在新版香山上跑通 `make xs_grhsim_p22d`（第一阶段、PGO、最终模型） | 冒烟通过，产出 `emu` | M0-A2 | 待办 |
| M0-A4 | A | 若 M0-A3 超时：从断点续跑到最终 `emu` | 同上 | M0-A3 | 备用 |
| M0-A5 | A | 8 次 100,000 周期 32 线程测速；检查点 op 统计；写基线记录 | 8 次 DiffTest 全过；`pdocs/grhsim-mt/M0-baseline.md` | M0-A3，机器空闲 | 待办 |

## M1 删除新侧 grhsim 流程

主检出内串行执行，每个任务结束时 wolvrix 能构建、保留的测试通过。

| 任务 | 内容 | 门 | 依赖 | 状态 |
| --- | --- | --- | --- | --- |
| M1-B1 | 切断通用代码对 grhsim 的依赖：`input_validation.hpp` 的两处检查、单时钟标记（`grh/ops.cpp`、`split_nodes.cpp`、`split_static_array.cpp`）、删除 `event-exemption` | 构建通过，ctest 无新增失败 | M0-B1 | 待办 |
| M1-B2 | 测试解耦：FIRRTL 与通用测试中依赖 CPU 发射器的仿真断言停用并列清单，移除 `firrtl_emit_fixture.hpp`、`grhsim_oracle.hpp` 的依赖 | 保留的摄入/通用测试不再链接 grhsim 发射器且通过；停用清单写入 `pdocs/grhsim-mt/M1-disabled-assertions.md` | M1-B1 | 待办 |
| M1-B3 | 删除 wolvrix 源码：grhsim dialect、`transform/grhsim*`、`emit/grhsim*`、运行时、sample replay、相关 app、工厂项、pybind 动作、CMake 登记、仅仿真的测试 | 构建通过，剩余 ctest 全绿 | M1-B2 | 待办 |
| M1-B4 | 删除 wolvrix 的 grhsim 文档；外层删除 `scripts/grhsim/`、`grhsim_flow.py`、规则检查与对应 Makefile 目标；外层 FIRRTL 脚本解耦；更新 `AGENTS.md` | `make` 目标表无悬空引用；FIRRTL 输入与摄入目标仍可用 | M1-B3 | 待办 |
| M1-B5 | 阶段验收：全量构建、全量 ctest、`test_ingest_*` 目标、`rg -i grhsim` 余项审计；写 `pdocs/grhsim-mt/M1-acceptance.md` | 规划 M1 的门 | M1-B4 | 待办 |

## M2 及以后

到达时再细拆到 1 小时粒度，届时依据 M0/M1 的实际发现。当前的粗分：

| 阶段 | 预计任务 |
| --- | --- |
| M2 | 新 SV 前端对新版香山的 op 分布普查（核对 `combArrayUpdate`、多维状态）；移植 `tools/grhsim32/frontend`；`comb-lane-pack`；`mem-to-reg`；SV 摄入修正逐条探针；通用 pass 功能缺口；二进制检查点；与 M0 基线检查点对账 |
| M3 | `accumulate-sink`；`activity-schedule`（按 6 段拆）；activity model 与 execution plan；`grhsim_cpp.cpp`（49k 行，按状态/组合/提交/调度/宽值/DPI 等约 12 段拆）；测试移植；HDLBits 回归 |
| M4 | `repcut` 及代价/分配模型；`clock-gate-fold`；`memory-write-coalesce`；`predicate-set`；`reg-to-mem` 重设计（设计、实现、测试各一）；打包与线程运行时；小设计多分区对拍 |
| M5 | 外层脚本与配置取入；`tools/grhsim32` 各工具移植；CModel 与 `grhsim.mk`；第一阶段跑通；PGO 全流程跑通 |
| M6 | 8 次测速与对账；清理与文档 |
| M7 | 语义树与 `combArrayUpdate` 支持；检查点扩展；恢复 FIRRTL 仿真断言；FIRRTL 输入跑通 |

## 进度记录

（每个任务结束后追加一行：日期、任务、结果、提交。）
