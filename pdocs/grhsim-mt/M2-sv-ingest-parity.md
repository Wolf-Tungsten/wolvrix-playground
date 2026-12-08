# M2-5 SystemVerilog 摄入行为对账

旧侧范围为合并基 `84dbd2ca` 到 `grhsim-mt/old-p22d`（`e3f7586e`），核对了 `lib/core/ingest.cpp`、`include/core/ingest.hpp` 和 `tests/ingest/` 的差异与历史。下表的 PASS / FAIL 指新侧修前结果。原 DPI 测试模块与两个位宽模块保留旧侧 SV 文本，断言放在已有的 CTest 测试中。递归和行访问在旧侧差异中没有新增摄入夹具，使用已有递归夹具与新增的成对实例连接夹具。

## 探针

| 旧提交 | SV 构造 | 合并基行为 → 旧尖端行为 | 旧断言或覆盖 | 新侧判定与实现 |
| --- | --- | --- | --- | --- |
| `2e52b134` | 一个 DPI 实参同时作为 input 和 output，`dpi_exchange(temp, temp)` | 合并基读取调用前的 `temp`，但没有在进程内更新副本。旧尖端把复制回写推迟到所有 input 降级之后，保留调用前取值，同时让后续语句看到输出 | `test_ingest_graph_assembly_dpi_display.cpp` 的 `dpi_exchange`，回归由 `e3f7586e` 增补 | **PASS（调用输入）**。`dpicCall` 输入来自调用前 `temp` 的 `registerReadPort`。新版实现在 [handleDpiCallExpr](../../wolvrix/lib/ingest/sv.cpp#L5001) |
| `2e52b134` | 独立 DPI 调用后执行 `sampled_y <= y` | 合并基生成写意图，后续 RHS 仍读旧 `y`。旧尖端在返回时更新过程值表，后续 RHS 读这次 output | 同一旧测试的 `dpi_capture` / `sampled_y` | **FAIL → PASS**。探针要求标量写口的数据来自该次调用的 output。独立调用在完成实参采样后执行 [applyDpiCopyOut](../../wolvrix/lib/ingest/sv.cpp#L5325) |
| `2e52b134` | 有返回值的 DPI 表达式，后续读取 output | 合并基用对的独立返回值，但后续 RHS 读旧 `temp`。旧尖端把返回值绑定到表达式，同时把 output 复制回 `temp` | 同一旧测试的 `exchange_result` / `sampled_temp` | **FAIL → PASS**。两个 NBA 的写数据分别引用 `dpicCall` 的 return 与 output。[handleDpiCallExpr](../../wolvrix/lib/ingest/sv.cpp#L5001) |
| `2e52b134` | DPI output 复制到窄整型后，在拼接或比较中读取 | 合并基用未按实际左值转换的结果建写意图，进程内仍读旧值。旧尖端按实际左值定宽后复制回写，调用结果维持形参宽度 | 同一旧测试的 `dpi_wide(narrow)` / `zero_extended`，由 `e3f7586e` 增补 | **FAIL → PASS**。16 位调用结果通过低 8 位切片进入拼接。补测窄 signed automatic local，切片后用同宽 `assign` 保留实参有符号性。[dpiCopyOutValue](../../wolvrix/lib/ingest/sv.cpp#L7942) |
| `2e52b134` | DPI input 中的解包数组索引，及同类调用条件和事件表达式 | 合并基的内存读收集跳过 DPI，调用输入不走显式索引读。旧尖端把输入、条件、事件中的索引作为当前行读取 | 同一旧测试的 `dpi_update(cells[b[1:0]], ...)`。旧侧未单测条件和事件 | **FAIL → PASS**。第一个夹具检验 `cells` 的 `shape=[4]`、总宽 32 和无事件的单下标读。补测 input、条件和上升沿各自来自一个数组读口。[MemoryPortLowererPass](../../wolvrix/lib/ingest/sv.cpp#L19060) |
| `2e52b134` | DPI return 与 output 驱动本过程中的稀疏索引 NBA | 合并基在组装内存口时还未建立 DPI 结果，同时地址和使能读取旧变量。旧尖端先建立调用结果，再组装物化的写口 | 同一旧测试的 `if (enables[0]) cells[addr] <= next_data`，由 `e3f7586e` 完成组合回归 | **FAIL → PASS**。同一 `posedge` 下写口为 `[enables[0], addr, return, clk]`，前三项追溯到本次 `dpicCall`，唯一写口的 `writerOrder=0`。[GraphAssemblyState::build](../../wolvrix/lib/ingest/sv.cpp#L19787) |
| `2e52b134` | packed 状态的动态位选择与 unpacked 数组的行选择，含实例连线 | 合并基用 packed aggregate 分类决定动态切片是否可作行地址。旧尖端显式记录 packed 行来源，把扁平位选择保留在 packed 值上，允许 unpacked 下标作行地址 | 旧差异无独立摄入测试。用冻结旧工具运行新增的 `graph_assembly_packed_and_unpacked_rows`，观测到 packed 路径先拼回整值再选 lane，unpacked 路径直接读行 | **PASS**。新探针确认两种状态均为 `shape=[4]`、总宽 32，写口 `writerOrder` 为 0 和 1。实例连接的 packed 路径为整值读 → `sliceArray` → 位选择，unpacked 为索引读 → 位选择。另有 `PackedAggregateBitSelectCase011` 覆盖过程外行读。[行地址区分](../../wolvrix/lib/ingest/sv.cpp#L18878) · [实例连接](../../wolvrix/lib/ingest/sv.cpp#L23513) |
| `aa672503` | 关系、相等、通配和 `&&`、`\|\|`，含一位 net 声明初始化 | 合并基把赋值结果宽度传进比较的移位操作数。旧尖端隔离布尔结果和操作数宽度，保留一热表达式的 64 位 | `test_ingest_stmt_lowerer.cpp` 的 `testBooleanOperandWidths` | **PASS**。新侧用 slang 为各操作数解析出的宽度起始降级。原夹具中的 12 类操作都接受 64 位值并生成 1 位结果。[布尔操作数降级](../../wolvrix/lib/ingest/sv.cpp#L11384) |
| `aa672503` | 拼接内的乘法与赋值上下文中的乘法 | 合并基无宽度上下文时取左右宽度之和。旧尖端取 elaboration 的乘积宽度。显式扩展能得到完整乘积，赋值上下文提供自己的宽度 | 同一旧测试的 `testMultiplyWidths` | **FAIL → PASS**。三个 `grh.mul` 输入和结果分别是 106、53、128 位。[乘法定宽](../../wolvrix/lib/ingest/sv.cpp#L11429) |
| `e3f7586e` | 组合写回递归投影，含同一信号静态切片及互依信号的静态切片 | 合并基的四处递归投影或替换持有 `lowering.values` 元素引用，追加表达式可能使它们失效。旧尖端在递归前按值复制 | 旧差异无新增夹具。复用 `write_back_slice.sv` 的标量、packed 和间接互依用例 | **PASS**。新侧四处已有按值复制。探针检查表达式写回和最终 GRH 输出锥，确认可追至原始输入且无环。[单目标投影](../../wolvrix/lib/ingest/sv.cpp#L15880) · [单目标替换](../../wolvrix/lib/ingest/sv.cpp#L16166) · [多目标投影](../../wolvrix/lib/ingest/sv.cpp#L16529) · [多目标替换](../../wolvrix/lib/ingest/sv.cpp#L16810) |

旧侧 `cedf6104` 的 DPI 变更属于 SV 发射器和 RepCut，摄入路径无改动。另有 `2e52b134` 的 activity-schedule 数据依赖修正，属于 M3。这一阶段的探针核查交给这些后续阶段的 GRH 数据依赖。报告 C G10 的 `6ea280d4` 对应本地历史 `6ea280dd`，它与 `66488774`、`023d150f`、`3314f85d` 属于 D5 排除的 intrinsic 路径。`aa672503` 的比较与乘法 hunk 属于本次范围，其 behavior group 工作归 D5。报告 C §2 G10 预测的对比、递归和行选择行为已由新侧实现覆盖。

## 调度与定宽依据

- IEEE 1800-2023 §4.9.3、§4.9.7、§13.4、§13.5 及附录 H.8 指定 subroutine 的 input 在调用进入时求值，DPI output 按赋值规则在返回时阻塞复制回写。`dpi_exchange(temp, temp)` 把原 `temp` 作为 input，之后的语句使用该次 output。§10.7 对应整型赋值转换，宽形参复制至窄实参时保留低位，后续表达式采用实参有符号性。[IEEE 1800-2023](https://standards.ieee.org/ieee/1800/7743/)
- §4.6 与 §4.9.4、§10.4.2 规定过程语句的执行顺序与 NBA 取值时机。执行 NBA 语句时求出 RHS 和索引，更新在 NBA 区执行。`grh.dpicCall(enable, prior, clk)` 产出 `[return, enables, addr]`。此例中的 `grh.registerWriteArrayPort(enable, index, data, event)` 对应 `[enables[0], addr, return, clk]`，依靠这些操作数表达同次调用求值依赖。同一状态同时有效的写按 `writerOrder` 升序应用。[新 IR 写口定义](../../wolvrix/docs/grh/grh-ir.md#grhregisterdecl) · [IEEE 1800-2023](https://standards.ieee.org/ieee/1800/7743/)
- §11.6.1 和 §11.8.2 规定乘法的求值宽度。拼接操作数自定宽，两个 53 位数在拼接内相乘得到 53 位，先分别补成 106 位则得到 106 位。`128-bit-dst = a * b` 在 128 位赋值上下文中计算。比较结果宽 1，比较操作数按自己的共同宽度计算，逻辑运算的两个操作数各自定宽。§7.4、§11.5.1 和 §11.5.2 区分 packed 位选和 unpacked 元素索引。[IEEE 1800-2023](https://standards.ieee.org/ieee/1800/7743/)

## 香山同输入验收

`make xs_grhsim_p22d` 以前端模式运行，使用 M0 冻结的 2,100 个 SV/V 文件。清单与 M0、M2-4a 逐字节相同。11 个前端 pass 和最终 `grh.verify` 均通过，前端耗时 166.504 秒。数量来自最终检查点。

| 指标 | M0 同 RTL 旧检查点 | M2-4a | M2-5 | M2-5 − M2-4a |
| --- | ---: | ---: | ---: | ---: |
| 操作 | 5,795,756 | 5,798,865 | 5,798,747 | −118 |
| 值 | 5,150,400 | 5,153,505 | 5,153,387 | −118 |
| 标量寄存器声明 | 311,342 | 311,342 | 311,342 | 0 |
| 带形状的寄存器声明 / 旧内存声明 | 4,806 | 4,806 | 4,806 | 0 |
| 标量寄存器写口 | 311,341 | 311,341 | 311,341 | 0 |
| 数组写口合计 | 4,181 | 4,181 | 4,181 | 0 |
| 新数组写口（带掩码 / 无掩码） | — | 3,448 / 733 | 3,448 / 733 | 0 / 0 |
| 数组读口 | 886 | 886 | 886 | 0 |
| DPI 调用 | 6,527 | 6,527 | 6,527 | 0 |
| DPI 导入 | 34 | 34 | 34 | 0 |
| 系统任务 | 7,236 | 7,237 | 7,237 | 0 |

乘法定宽贡献全部净差，`mul` +22，`concat` −26，`constant` −21，`sliceStatic` −93，每个操作对应一个值。M2-4a 的 71 个乘积输入与结果宽 12–30 位，最终的 93 个宽 6–15 位。旧摄入产生的扩展、截断和若干已合并的宽乘积由直接窄乘积替代。例如向量执行单元的 `Vfalu` 中，`_vlSetThisUop_T_2` 现在由 8 位乘法直接驱动。单独撤回乘法的实测控制组显示，DPI 修正起初仅省掉了 `SDCardHelper.v` 中 `sd_read` 的 32 位 signed → unsigned `assign`。最终版保留实参类型，恢复同一个转换边及它的值。最终 `assign` 数与 M2-4a 相同。[检查点普查](../../ptmp/grhsim-mt/logs/M2-5/census-final.log) · [控制组普查](../../ptmp/grhsim-mt/logs/M2-5/census-multiply-control.log) · [乘积类型](../../ptmp/grhsim-mt/logs/M2-5/width-and-assign-audit.log)

DPI 逐导入符号计数与 M0 一致，含 6,412 次 `xs_assert_v2`。M2-5 和 M2-4a 各有 7,236 次 `fwrite` 和一次 `finish`。M0 有 7,235 次 `fwrite` 和一次 `finish`。多出的一次是 `PrintCommitIDModule.v:10` 的 Commit SHA 打印。新前端对含 void 调用的 `initial` 块保留语句降级，产出 `procKind=initial` 的系统任务。这一行为在 M2-1 已记录。[M2-1 效果对账](M2-census.md#4-与旧-grhb-的对账) · [初始块降级](../../wolvrix/lib/ingest/sv.cpp#L12991)

`make test_wolvrix` 通过 104 项 CTest。四个相关目标为 `ingest-graph-assembly-dpi-display`、`ingest-expression-width`、`ingest-graph-assembly-memory` 和 `ingest-write-back-slice`。额外通过 5 个原生 ingest 包装目标，Python session 4 项及 ingest 9 项（后者包含 session）。[全量 CTest](../../ptmp/grhsim-mt/logs/M2-5/test-wolvrix-final.log) · [Python 摄入](../../ptmp/grhsim-mt/logs/M2-5/ingest-python-final.log) · [香山前端](../../ptmp/grhsim-mt/logs/M2-5/xs-gate/logs/frontend.log)
