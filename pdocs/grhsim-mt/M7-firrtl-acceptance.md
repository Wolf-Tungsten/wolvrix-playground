# M7 FIRRTL 接入验收

`make xs_firrtl_inputs` 生成混合摄入清单。前端检查点的验收入口为 `make xs_grhsim_p22d XS_P22D_FIRRTL_MANIFEST=... XS_P22D_ARGS='--frontend-only --generated /path/to/generated-src'`。驱动存下规范化清单及冻结设计的 DiffTest 头文件目录，复跑时用它们核对输入。原生前端处理 FIRRTL 源、SV helper、外部模块端口及参数绑定，并在写 GRHB 前执行 `grh.verify`。[混合摄入与参数测试](../../ptmp/grhsim-mt/M7-frontend/mixed-final.log)

GRHB v3 保存语义树、值与操作的成员关系、语义边界和源绑定。读取保留路径及节点 ID。无语义树的图继续写 v2，冻结香山 SV v2 检查点重载输出与 M2 的 JSON 逐字节一致。小型 FIRRTL v3 检查点重载后通过 `grh.verify`，JSON 与原始读回一致。[v2 验证](../../ptmp/grhsim-mt/M7-grhb/xiangshan-v2.log) · [v3 验证](../../ptmp/grhsim-mt/M7-grhb/firrtl-v3.log)

## 香山整机

输入为 `d2018eb9a` 的 `SimTop.fir` 与对应 `SimJTAG.v` 和 DiffTest 头文件。FIRRTL 文件为 1,912,907,322 字节，SHA-256 为 `0ecdeeb40a3bb32b59e32bcc0c7c989107277aa1c481cfebc3424a4e2343ea13`。功能验证使用 `invalid_policy=unknown`，启用 Assert、Assume 和 Cover 层。原生初始图含 103,931 个 ASC 节点和 271,639 条超边，seed 0 求解的 32 路分配满足六轴容量，km1 为 27,134,919。[初始图日志](../../ptmp/grhsim-mt/M7-frontend/initial-graph.log) · [求解与计分](../../ptmp/grhsim-mt/M7-frontend/solve-whole.log)

冻结清单重建的 v3 检查点为 1,691,310,416 字节，SHA-256 与发送给初始图提取器的原始检查点一致，为 `c1b6c9cbd7a77eb410dd9b8de08bee634d80458580c97740754787877b097c85`。新一轮 `grh.verify` 通过。[前端日志](../../ptmp/grhsim-mt/M7-frontend/whole-chip/logs/frontend.log) · [检查点](../../ptmp/grhsim-mt/M7-frontend/whole-chip/memory.grhb)

分区包装器支持直接接到顶层输入和常量的输出。香山 FIRRTL 的 `difftest.exit` 直接接常量。2 路与 4 路的 push/pull 回归覆盖 73 位直通和常量输出。香山重放通过 `grh.verify`，生成 32 个分区和 10,287 个 C++ 翻译单元。[包装器回归](../../ptmp/grhsim-mt/M7-frontend/direct-top-outputs.log) · [重放日志](../../ptmp/grhsim-mt/M7-frontend/replay-whole-top-outputs.log)

香山 DiffTest 的启动过程先在时钟低电平采样 `reset=0`，再保持时钟低电平驱动 `reset=1`，随后执行原有复位脉冲。低相复位上升沿使异步同步器在首个时钟上升沿前更新。四次直接以 `reset=1` 求值仍触发断言，单次 `0→1` 复位通过启动检查。[对照日志](../../ptmp/grhsim-mt/M7-frontend/whole-chip-seed0/functional-build/reset-variants/diff-0-4-16.log) · [修正后启动日志](../../ptmp/grhsim-mt/M7-frontend/whole-chip-seed0/functional-build/reset-variants/diff-1-1-16.log)

DiffTest 提交 `e4708f8b0` 使用同一启动序列。全 `-O3` 模型运行 32 个线程，通过 16,000 周期 CoreMark DiffTest。FIRRTL 与 SV 均退休 6,896 条指令，核内周期数均为 15,996，结束 PC 均为 `0x80000e76`。FIRRTL 验收采用原生初始图、静态 seed 0 求解和分区重放。两阶段 PGO 整机验收覆盖 SV 输入。[FIRRTL 日志](../../ptmp/grhsim-mt/M7-frontend/whole-chip-seed0/source-reset/diff-16000-32.log) · [SV 日志](../../ptmp/grhsim-mt/M5-driver/logs/capacity-difftest.log)

同一 FIRRTL 模型以单线程通过 100,000 周期 CoreMark DiffTest。FIRRTL 与 SV 均退休 238,535 条指令，核内周期均为 99,996，结束 PC 均为 `0x80000cde`。[FIRRTL 长跑](../../ptmp/grhsim-mt/M7-frontend/whole-chip-seed0/source-reset/diff-100000-1.log) · [SV 长跑](../../ptmp/grhsim-mt/M6-reg-to-mem/seed2-disjoint/runs/difftest.log)

## 恢复的仿真检查

Wolvrix 全量通过 127/127，原生 P22D 工具通过 5/5。另行验收了补齐后的 `firrtl-array-update`、`firrtl-semantic-tree` 和 `ingest-mixed`。冻结 Queue2、SRAM、JTAG 和 ClockGate 的生成模型均通过 scoreboard，JTAG 同时核对非法请求的退出码及诊断。[全量日志](../../ptmp/grhsim-mt/M7-integrated/test-wolvrix.log) · [原生工具](../../ptmp/grhsim-mt/M7-integrated/native-tools.log) · [补充测试](../../ptmp/grhsim-mt/M7-firrtl-completion/final-focused.log) · [冻结模块](../../ptmp/grhsim-mt/M7-firrtl-completion/frozen-4.log)

数组的 X/Z 载荷在 GRH 上精确核对，生成模型检查其两态投影及未命中元素。冻结 SRAM 的 `smem` 按当前 FIRRTL lowering 的 `read-under-write=undefined` 规则核对，包括写后新值、掩码及关闭使能时的读取。M1 清单内依赖旧四态 oracle 的通用变换行为检查仍留待迁移。
