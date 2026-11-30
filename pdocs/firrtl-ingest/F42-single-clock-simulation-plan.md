# F42 · GRHSIM 单时钟简化仿真模型

**F42 已接入，默认整机生成预算仍未达标。** F42 是仅供 FIRRTL 输入显式选择的单时钟仿真路线。所有寄存器共享一个根时钟步进，包括原设计中由门控时钟或寄存器派生时钟驱动的寄存器；所有带复位的寄存器共享一个外部复位源，复位统一同步采样。在拍内组合依赖无环时，每次步进只遍历一次活动分区，执行一次 NBA 提交。本模式沿用 GSIM cycle backend 的派生时钟折叠近似。通用事件模型继续作为默认路线，调用方在生成模型时选择 pass 序列和 CPU 发射器。

## 1. 两条生成流程

F42 的主流程交付包括两个新增 pass（`event-exemption`、`event-free-activity-partition`）、对既有 `grh-to-grhsim` 的修改、一个独立注册的单时钟 CPU C++ emit，以及香山单时钟 TB 适配。生成入口按模型类型选择 emit。 [当前 CPU emit 调用入口](../../scripts/grhsim_flow.py#L306)

| 边界 | 通用事件模型 | F42 单时钟模型 |
| --- | --- | --- |
| 输入 | 现有前端 | FIRRTL ingest 在生成每个事件型写口时标注事件操作数的角色，`extmodule` 显式绑定外部模型 |
| 普通 GRH | `hier-flatten` → 现有 GRH 优化 | `hier-flatten` → **`event-exemption`** → 现有 GRH 优化 |
| 方言转换 | `grh-to-grhsim` 将事件尾转换为边沿脉冲 | `grh-to-grhsim` 识别已剥离的 GRH，直接为逐沿操作绑定一位常量 `fire=1` |
| GRHSIM IR | `split-event-output` → `activity-partition` → `split-compute-commit` | 从转换后的整图直接运行 **`event-free-activity-partition`** |
| CPU emit | 现有 `grhsim-cpu-st-cpp` 使用 Commit schedule 生成定点调度 | 专用单时钟 emit 消费新分图结果和 NEXT 布局，生成每次执行一次 `p_input()`、Compute、Commit 和输出发布的 `step()`；reset 复用普通输入端口 |
| 香山 TB | 保持显式时钟电平和现有 GRHSIM 调用序列 | `set_clock()` 为空，`set_reset()` 写普通 reset 端口，`step()` 调用模型的 `step()`；复位和 `single_cycle()` 调用序列复用 GSIM |

FIRRTL 顶层通过端口连接外部模型。展平时内联的 SystemVerilog 实现若含只有一个事件的寄存器写口，由混合摄取入口标注时钟槽。写口随展平图一起接受 `event-exemption` 校验。香山 CoreMark 的 `SimJTAG` 通过 DPI 包装绑定 GSIM 使用的 C++ 模型。 [SimJTAG 外部模型](../../testcase/xiangshan/difftest/src/test/csrc/gsim/unimpl-blackbox.cpp#L3)

香山 FIRRTL canonical 流程当前在 flatten 后插入 `remove-singleton-state-axis`。F42 把 `event-exemption` 插到它前面，随后照常运行 `comb-loop-elim`、静态数组拆分及后续优化。事件剥离发生在可追溯时钟、复位来源的展平图上。两条路线可以共享 Node 聚合、表达式发射、类型和普通数据端口 ABI，reset 也复用该普通输入 ABI；单时钟生成模型只通过 `step()` 提供专用周期入口，不公开根时钟或电平式求值接口，其周期控制 ABI 与通用事件模型不同。模型类型、外部端口绑定和完成的分图阶段随 checkpoint 保存，恢复时按模型类型选择后续 pass 和 emit。已有 F41 checkpoint 按通用路线解释。 [香山 GRH 流程](../../scripts/wolvrix_xs_grhsim.py#L86) · [当前 GRHSIM 流程与恢复入口](../../scripts/grhsim_flow.py#L202) · [当前 emit 的 Commit schedule 依赖](../../wolvrix/lib/emit/grhsim/cpu-st-cpp.cpp#L4413)

## 2. 根时钟步进、同步复位与可见性

**单时钟生成模型只增加 `step()` 作为专用周期入口，外部看不到根时钟。** 每次 `step()` 表示一个完整根时钟周期，恰好执行一次 `p_input()`、一次 Compute、一次 Commit 和一次输出发布。模型不公开 `clock`、`grhsim_gen_clock()`、`grhsim_gen_reset()` 或电平式 `eval()`，也不保存 `previous_clock`、不执行边沿检测。根时钟仅是生成期分析和内部调度概念，不是生成模型的公开 ABI。

**reset 复用普通输入采样和活动传播。** reset 与其他普通输入一样通过既有端口接口写入。每次 `step()` 的 `p_input()` 统一建立快照、检测变化并激活数据依赖读者。采样值供首拍状态初始化和各拍的写口使能使用。两次 `step()` 之间完整出现又消失的复位脉冲没有状态效果，TB 必须保证需要生效的复位覆盖至少一次 `step()`。带复位的状态按各自的复位值和有效极性更新，无复位状态仍执行自己的写入条件。

**香山 TB 按 GSIM 的周期方式适配。** `GrhSIMDiffTestSim::set_clock(unsigned)` 仅为满足 `Simulator` 基类接口而保留为空操作，不得访问模型时钟；`set_reset(unsigned)` 通过普通端口接口写 `dut->reset`，`Simulator::step()` 调用 `dut->step()`。香山 `single_cycle()` 对单时钟模型复用 GSIM 的调用序列，只在 `step_uart()` 前步进一次，不得再按通用 GRHSIM 的高、低电平各步进一次，否则一次逻辑周期会错误推进两拍。`reset_ncycles()` 同样复用 GSIM 的复位和释放步进序列，不执行通用 GRHSIM 的低电平预热。通用事件模型的 TB 接口和调用序列保持不变。 [GSIM 适配](../../testcase/xiangshan/difftest/src/test/csrc/gsim/gsim.h#L43) · [香山周期与复位驱动](../../testcase/xiangshan/difftest/src/test/csrc/emu/emu.cpp#L373)

**单一外部复位源允许不同的局部释放拍。** 保留从根复位到各寄存器的复位逻辑和流水级。每次 `step()` 按拍前状态求出各写口的局部复位条件。例如顶层 reset 已释放，而 `ResetGen.pipe_reset` 在本拍到来时仍有效，则下游寄存器本拍继续写入复位值。 [香山 ResetGen](../../testcase/xiangshan/utility/src/main/scala/utility/ResetGen.scala#L28)

模型首次 `step()` 在普通输入采样后建立启动状态。若本拍根 reset 有效，直接由根 reset 驱动且有常量复位值的 FIRRTL 异步复位标量寄存器，从其声明的复位值开始 Compute。这使复位流水的下游在首拍就能看到有效的局部复位。随后仍按同一套写入、提交和局部释放规则运行。首次采样未见有效 reset 时使用声明的初始状态。 [首拍复位回归](../../wolvrix/tests/emit/test_grhsim_cpu_st_cpp.cpp)

```cpp
// 单时钟生成模型：无公开 clock、电平 setter 或时钟历史
void step() {
    p_input();            // 普通输入统一采样和激活，包括 reset
    p_compute();          // 拍前状态 → 组合值、效果参数、NEXT
    p_commit();           // 发布本拍 NEXT，为下一拍登记受影响的读者
    p_output();           // 本拍返回前发布端口
}

// 香山 TB 适配
void set_clock(unsigned) {}                          // 基类兼容空操作
void set_reset(unsigned value) { dut->reset = value; } // 或既有通用 port_write
void step() { dut->step(); }                         // 一次调用推进一拍
```

**每拍的 DPI 采样拍前状态，该次 `step()` 返回时的顶层组合输出反映本拍输入和已提交的新状态。** 例如两位寄存器 `q` 从 0 更新为 1，`out=q+1`。本拍的 DPI 读到 `q=0`，外部在返回后读到 `out=2`。分图时可安排纯输出表达式在提交边界取最终值，或在最后一次 NEXT 合并后用等价的最终值求出。逐拍调用在 Compute 按原使能和顺序执行一次。共享表达式须区分拍前和拍后取值，有副作用的调用禁止为发布输出而重放。整个活动图仍只遍历一次。香山驱动在 `step()` 返回后处理 UART，这一观察点应直接测试。 [香山单周期驱动](../../testcase/xiangshan/difftest/src/test/csrc/emu/emu.cpp#L418)

## 3. 普通 GRH 的 `event-exemption`

pass 接收展平顶层和指定的 clock/reset 端口，识别逐沿操作的事件槽，断开其真实时钟与复位事件连接。普通数据用途仍引用原信号，例如复位写口的使能和把 clock 作为数据读取的表达式。所有原本需要该沿的操作，包括标量、数组、掩码、填充写口，以及带时钟的系统任务和 DPI，都获得同一拍触发语义。

以带异步复位的 FIRRTL 标量寄存器 `q` 为例，现有 lowering 已生成两条有序写口。下表中 `en` 是普通写使能，`r` 是复位有效条件，`d` 和 `init` 分别是普通数据和该寄存器的复位值。两条写口指向同一个 `regSymbol=q`。

| 写口 | flatten 后的 GRH 操作数 | 剥离后转换得到的 GRHSIM 操作数 |
| --- | --- | --- |
| 普通写 | `[en && !r, d, clk, r]`，尾部为两个上升沿事件 | `[fire=1, en && !r, d]` |
| 复位写 | `[r, init, clk, r]`，尾部为两个上升沿事件 | `[fire=1, r, init]` |

**写口的事件角色由 FIRRTL ingest 标注。** lowering 在创建写口时就知道时钟和异步复位分别来自哪个 FIRRTL 操作数。字段方案拟沿用 `firrtl.clockOperand` 并增加可选的 `firrtl.asyncResetOperand`，两者均为完整操作数列表的零基下标。上表两条写口均标为 clock 槽 2、async reset 槽 3。同步复位和无复位的写口只标 clock 槽。现有 `firrtl.resetWriter` 标识写回复位值的那条写口，保留其原义。标注覆盖 ingest 创建的全部事件型写口，包括为内存读延迟合成的流水寄存器写口，并经 `hier-flatten` 传到展平图。 [现有时钟槽标注](../../wolvrix/lib/ingest/firrtl/lower.cpp#L626) · [合成流水写口](../../wolvrix/lib/ingest/firrtl/lower.cpp#L1073)

`event-exemption` 先按 attr 校验全图写口。每个写口须有一个 clock 槽，若有异步复位事件，再有一个 reset 槽。下标必须属于该写口的事件尾，各槽互异且覆盖整个事件尾。缺失标注、下标冲突或任何无法处理的标注均使 pass 报错，诊断定位到写口、attr 和事件槽。校验通过后统一剥离。两个 `posedge` 由槽位标注直接区分，无需遍历信号来源猜测角色。

**DPI、系统任务等事件型非写口统一视作根时钟步进触发。** 这些操作无需 clock/reset 角色 attr。`event-exemption` 直接剥离原事件尾，转换时绑定 `fire=1`。每次根时钟步进按原调用使能、参数和顺序执行，复位本身不会额外触发调用。纯组合操作继续按数据依赖调度。

**可识别的门控时钟属于单时钟模型。** 将 `gclk = clock & gate` 的有效门控条件并入原来由 `gclk` 触发的写入。以表中的独立异步复位入口为例，在每个根时钟步进，`r=1` 优先写 `init`，包括 `gate=0` 的情况。其余情况下，仅 `gate && en` 时写 `d`，否则保持 CUR。原本仅随门控时钟采样的同步复位仍受门控约束。数组下标、边界条件、掩码及 `writerOrder` 一并保留。 [FIRRTL 复位写口](../../wolvrix/lib/ingest/firrtl/lower.cpp#L1691) · [GSIM 门控写口](../../reference/gsim/src/clockOptimize.cpp#L180)

**寄存器派生时钟及其他无法归约的时钟来源也统一折叠到根时钟。** 只要写口的事件角色标注合法、时钟事件为 `posedge`，`event-exemption` 就不得再因其来源不是根时钟或普通门控而报错。此类写口不构造边沿使能，也不把派生时钟的高电平当作门控条件；剥离事件后直接绑定 `fire=1`，保留原写使能、数据、复位优先级、掩码和 `writerOrder`。缺少或冲突的事件角色标注、非 `posedge` 时钟、电平敏感写口等结构性错误仍然报错。

以香山为例，`rtcCounter` 和 `rtcClock` 自身仍作为根时钟寄存器更新，其分频逻辑和普通数据用途均保留；但 `rtcClock` 不再限制 `SYSCNT` 下游寄存器的更新时机。`update_sync_chain` 等同步链在每次 `step()` 移动一级，`SYSCNT.time` 也随每次 `step()` 更新，而不是等待每 100 个根周期一次的真实 RTC 上升沿。这正是本模式有意采用的 GSIM 近似：GSIM 对非门控时钟仅整理别名，cycle backend 随后不再消费 `Node::clock`。功能验收不得再要求单时钟模型与通用事件模型或 Verilator 保持真实 RTC/多时钟逐周期一致。 [GSIM 非门控时钟处理](../../reference/gsim/src/clockOptimize.cpp#L199) · [GSIM 后端能力说明](../../reference/gsim/test/dce-semantic-node-exchange.cpp#L175)

**拟定 GRH 编码。** 在标记为 F42 的图中，逐沿操作把原事件尾规范化为一个一位常量 `1` 槽，并显式标记该槽已豁免边沿检测。GRH 验证器、操作数布局查询和后续会重建写口的优化都须识别、保留该约定，剥离时消费 `firrtl.clockOperand` 和 `firrtl.asyncResetOperand`，同步更新受影响的 `eventEdge`、`clkPolarity` 和 SemanticTree 边界引用。转换器把该常量直接接到 GRHSIM 的 `fire`，绕过 `edgeDetect` 构造。对常量求 `posedge(1)` 至多触发一次，会漏掉后续拍。GRHSIM 验证器按模型身份准许时钟写口和逐沿调用使用常量 fire，调用点保留“每上升沿检查使能”的属性。原先无事件的组合调用和一次性初始化仍按各自执行条件处理。 [GRH 写口验证](../../wolvrix/lib/dialect/grh/ops.cpp#L272) · [当前 fire 的构造](../../wolvrix/lib/transform/grhsim/grh-to-grhsim.cpp#L767) · [GRHSIM 写口及任务验证](../../wolvrix/lib/dialect/grhsim/ops.cpp#L62)

## 4. GRHSIM IR 的 `event-free-activity-partition`

输入为完成上述转换、尚未分图的 GRHSIM IR。pass 一次建立计算分区、写口的 NEXT 归属、提交目标及输出发布所需的依赖。新调度直接消费这些结果，跳过事件锥提取和 `split-compute-commit`。运行期函数 `p_commit` 由 NEXT 布局发射。现有 `activity-partition` 的入口要求前置 split，其 Semantic Node 聚合、数据依赖和副作用顺序可作为共用构件。 [现有活动分图实现](../../wolvrix/lib/transform/grhsim/activity-partition.cpp#L324) · [现有分图入口](../../wolvrix/lib/transform/grhsim/activity-partition.cpp#L745)

| 依赖 | 单拍调度规则 |
| --- | --- |
| 本拍输入、拍前状态 → 组合操作 → 写口及效果 | 按真实数据和顺序依赖排序。首个有效沿建立初始活动，随后输入变化和上一拍提交的状态变化激活需要重算的分区。本拍组合值变化可激活拓扑序中靠后的分区。每个活动分区每沿至多执行一次。 |
| 写口 → NEXT → 同一状态的读者 | NEXT 是写入目的地。所有设计读口在本次 Compute 中读取拍前状态。Commit 后的状态传播进入下一拍活动集合。计数器的跨拍自反馈合法。 |
| 常量 fire、稳定使能与逐拍效果 | 常量没有逐拍的值变化。分图需给逐沿执行的写口或调用安排执行机会，或复用已缓存且仍然有效的候选写值。参数不变的使能 DPI 连续两拍仍需调用两次。稳定的有效写口也须参与同目标多写仲裁。 |
| 拍内组合环 | 切开状态读写的跨拍边后检查组合图。若仍有真实组合环（含单节点自环），直接报错，列出相关 SCC 的成员与回边，终止本次 F42 生成。无环图按一次拓扑遍历发射。 |

## 5. 新增单时钟 CPU C++ emit

该 emit 接收 `event-free-activity-partition` 产出的有序活动分区、NEXT 布局和输出发布依赖，直接生成第 2 节的 `step()` 作为唯一专用周期入口。生成类不公开根时钟、`grhsim_gen_clock()`、`grhsim_gen_reset()` 或电平式 `eval()`，也不生成 `previous_clock` 和边沿检测逻辑。每次 `step()` 依次调用一次 `p_input()`、`p_compute()`、`p_commit()` 和 `p_output()`，不得要求 TB 通过电平变化制造有效沿。`p_input()` 将 reset 与其他普通输入统一采样、检测变化并激活读者，不生成 reset 专用激活代码。通用模型由既有 `grhsim-cpu-st-cpp` 消费 Commit schedule 并发射定点调度。 [通用 emit 入口](../../wolvrix/lib/emit/grhsim/cpu-st-cpp.cpp#L4414)

每个状态在逻辑上有拍前值 CUR 和本拍候选值 NEXT。NEXT 的初始含义是保持 CUR。使能成立的操作在 Compute 中用本拍输入和 CUR 求出数据、地址及掩码，按目标的 `writerOrder` 合并进 NEXT。后写覆盖重叠位，未写位保持，复位写沿用其优先级。同一拍内的内存读写依现有 lowering 编码的延迟、读写冲突和显式旁路取得值。Commit 只发布本拍有效的最终写入，记录哪些状态的读者应在下一沿激活，并消费本拍的待提交记录。标量可用候选槽，数组和内存可按已写地址、掩码记录，避免逐拍复制整块存储。

例如拍前 `a=1, b=2`，同一沿执行 `a <= b`、`b <= a`。Compute 后 `CUR=(1,2)`、`NEXT=(2,1)`，Commit 后 `CUR=(2,1)`。若组合输出为 `out=a`，本沿返回时 `out=2`。若下一拍两个写使能都为零，则两个状态保持。实现应同时用该例检查 NBA 旧值采样、输出可见性和跨拍清除。

GSIM 在建图时为寄存器绑定 `NODE_REG_SRC` 和名为 `$NEXT` 的 `NODE_REG_DST`。其生成的 `step()` 调用 `resetAll()` 后按顺序执行各 `subStep`。F42 对齐的是每拍旧值采样和下一值发布的效果，显式的 `p_compute/p_commit` 是 GRHSIM 的实现接口。 [GSIM 寄存器建图](../../reference/gsim/src/AST2Graph.cpp#L678) · [GSIM step 发射](../../reference/gsim/src/cppEmitter.cpp#L1107)

## 6. 实施顺序与验收

| 步骤 | 交付与可观察结果 |
| --- | --- |
| F42.1　前端标注与展平后剥离 | 验证 FIRRTL ingest 对同步复位、异步复位、无复位及合成流水写口的 attr，确认标注经过展平，随后立即执行 `event-exemption`。在香山展平图清点写口标注覆盖率。用缺标、越界、重叠和未覆盖事件槽验证错误诊断。用无需角色标注的 DPI 验证每次 `step()` 按使能执行，单独改变 reset 时调用计数保持。增加寄存器分频时钟用例，确认派生时钟来源不再报错、下游写口绑定常量 fire 且不增加电平门控，同时分频寄存器自身逻辑保留。检查点往返后模型身份和写口顺序一致。 |
| F42.2　直接分图 | 检查转换后所有逐沿操作使用常量 fire，事件检测器数为零，包括由寄存器派生时钟驱动的写口。核对写口、效果、输出与 NEXT 的归属，逐条检查跨分区依赖。reset 与其他普通输入共用输入到计算分区的依赖关系，逐拍写口和效果由 `step()` 统一调度。真实组合环应报错并终止，跨拍寄存器反馈应正常生成。在同一输入上分别生成通用和简化模型，验证阶段与 emit 正确配对。 |
| F42.3　实现并验证单时钟 CPU C++ emit 与 TB 适配 | 从 FIRRTL 工作流调用新 emit，编译生成的模型，用小模型逐拍对账。检查生成类只增加 `step()` 作为专用周期入口，不公开根时钟、`grhsim_gen_clock()`、`grhsim_gen_reset()`、电平式 `eval()` 或 `previous_clock`。reset 通过普通端口写入，每次 `step()` 的 `p_input()` 必须像其他普通输入一样对 reset 采样、检测变化并激活读者。除寄存器交换外，覆盖两写口同址掩码重叠、无写保持、稳定写使能跨拍、复位跨步进、两次步进之间的复位脉冲、连续两拍相同 DPI 参数及输出采样。派生时钟用例按折叠语义在每次 `step()` 更新，不得等待真实分频沿。计数应满足 TB `step()` 次数 = `p_input()` 次数 = Compute 次数 = Commit 次数，每个分区每拍至多一次；TB `set_clock(0/1)` 不得触发计算或改变活动位，香山 `single_cycle()` 必须只在 UART 前步进一次。 |
| F42.4　香山正确性 | 在同一 CoreMark 50k、NEMU 和输入下记录有效复位步进、首次提交、提交序列、UART/DPI 可见时点及结束周期。单时钟 TB 复用 GSIM 的复位和 `single_cycle()` 调用序列，每周期只在 UART 前步进一次，不执行通用 GRHSIM 的低电平预热或下降沿步进。若起步或终点有偏移，定位到具体复位拍或首条分歧提交。`SYSCNT` 等派生时钟域按本文的折叠语义验收，不要求真实 div100 时序；用通用模型回归检查原有事件调度。 |
| F42.5　性能 | 在正确性对照成立后，同机串行交错测 F42、F41 保留配置和 GSIM，三者关闭 PGO，固定 CPU、输入、编译参数及端点，记录分区容量。实际墙钟决定收益，CPU 周期交叉核验，分支、预测失败和每拍活动分区数用于归因。构建与跑分分开，通过 Makefile 启动，限编译并发并记录峰值内存，产物放在 `ptmp/firrtl-ingest/F42/`。 |

F42.3 用门控关闭的两次 `step()` 分别验证无复位时保持、独立复位有效时写入 `init`。另用局部复位比顶层晚一拍释放的用例核对下游的实际释放拍，用第 2 节的 `q` 和 `out` 同时核对 DPI 旧值与端口新值。F42.4 记录实际绑定的 `SimJTAG` 外部模型，并核对其输出与 GSIM CoreMark 配置一致。

F41 的历史同批参考为 GRHSIM 容量 64 **34.36 秒**、GSIM 容量 15 **21.31 秒**。历史数据只提供起点。F42 的正确性依据将是有效步进上的可观察结果和 NEMU 对账，其性能结论来自新的同批测量。 [F41 收尾基线](F41-branch-optimization-plan.md#L9) · [香山复位驱动](../../testcase/xiangshan/difftest/src/test/csrc/emu/emu.cpp#L373) · [GSIM 外部适配](../../testcase/xiangshan/difftest/src/test/csrc/gsim/gsim.h#L43)

## 7. 实施记录

- 2026-11-29。已接入 FIRRTL 写口标注、`event-exemption`、常量 fire 转换、`event-free-activity-partition` 和独立的 `grhsim-single-clock-cpu-st-cpp`。5 项原生回归通过。生成的 `single-clock-next` 模型已编译运行，覆盖同址掩码写入、DPI 拍前取值和端口拍后取值。 [原生回归](../../ptmp/firrtl-ingest/F42/native-test.log) · [生成模型运行](../../ptmp/firrtl-ingest/F42/generated-test.log)
- FIRRTL 生成入口使用 `XS_FIRRTL_SIMULATION_MODEL=single-clock` 选择此路线。86 项 FIRRTL 工作流测试和 6 项共享 GRHSIM 工作流测试通过，其中包含单时钟分图检查点往返和 emit 选择。香山外部模型接入、整机 NEMU 对账和无 PGO 跑分仍在实施。 [FIRRTL 工作流](../../ptmp/firrtl-ingest/F42/python-workflow-retry.log) · [共享工作流](../../ptmp/firrtl-ingest/F42/shared-flow-tests.log)
- 两次香山生成的 cgroup 峰值为 80.52 GiB 和 76.26 GiB，均在 `event-exemption` 校验时退出。第二轮展平期间，用户 slice 的内存压力持续超过系统阈值，`systemd-oomd` 于 16:47:52 终止了 tmux scope 内的 12 个进程。F42 服务设过 `ManagedOOMPreference=omit`，继续运行至 16:48:07。服务自身的 OOM 计数为零，事故以用户 slice 的日志为准。 [系统日志](../../ptmp/firrtl-ingest/F42/oomd-20261129.log) · [第二轮资源记录](../../ptmp/firrtl-ingest/F42/xiangshan-clock-path/resource-xs-firrtl-grhsim.json.stop.json)
- 后续香山整机实验串行从 `xs_firrtl_resource_capped` 启动。单时钟默认内存硬上限为 96 GiB，禁用 swap，编译并行度为 2，恢复默认的 `ManagedOOMPreference`。宿主或用户 slice 的内存 PSI 达到 15% 并持续 3 秒时，守卫停止本次实验。19 项资源测试通过，真实 systemd 轻量试运行验证了服务隔离和守卫接线。 [资源测试](../../ptmp/firrtl-ingest/F42/resource-guard-test.log) · [Make 入口实测](../../ptmp/firrtl-ingest/F42/resource-pressure-workflow-smoke/resources.json)
- 第二轮的首个校验失败位于 `SYSCNT` 的同步链。其时钟来自顶层寄存器 `rtcClock`，每 100 个根时钟周期产生一个上升沿。决策前的 `event-exemption` 只能处理根时钟和普通门控，不能处理该寄存器产生的时钟。 [生成日志](../../ptmp/firrtl-ingest/F42/xiangshan-clock-path-generate.log#L20119) · [RTC 分频](../../testcase/xiangshan/src/test/scala/top/SimTop.scala#L134)
- 2026-11-29。需求决策（最终接口方案）：单时钟模式不再以保留真实派生时钟时序为目标，按 GSIM 当前 cycle backend 的近似将所有寄存器折叠到根时钟。生成模型只增加 `step()` 作为专用周期入口，每次调用执行一次 `p_input()`、Compute、Commit 和输出发布；不公开根时钟、`grhsim_gen_clock()`、`grhsim_gen_reset()`、电平式 `eval()` 或 `previous_clock`。reset 是普通输入，不使用任何专用激活路径；每次 `step()` 对 reset 与其他普通输入统一采样、检测变化并激活读者，复位因此全部表现为同步复位。香山 TB 复用 GSIM 的复位和 `single_cycle()` 调用序列，`set_clock()` 为基类兼容空操作，`set_reset()` 写普通 reset 端口，每周期只在 UART 前调用一次 `step()`。上述 RTC 校验失败应通过折叠解除，而不是新增 div100 边沿归约。相关 pass、emit、TB 改造以及香山整机功能和性能验收仍待实施。
- 派生时钟折叠和 `step()` ABI 已接入。根时钟作为设计数据时，在步进中取高电平。5 项原生测试和 4 个生成模型用例通过，覆盖派生时钟、门控与异步复位采样、局部复位释放、掩码写入、DPI 与输出的可见时点以及分区执行次数。生成模型用例中有 2 个通用事件模型。 [原生测试](../../ptmp/firrtl-ingest/F42/components/native-test.log) · [生成模型测试](../../ptmp/firrtl-ingest/F42/components/generated-with-general.log)
- 香山适配器按 `step()` ABI 选择周期调度。SimJTAG 包装调用 GSIM 的 C++ 实现，CoreMark 的 `TICK_DELAY=3` 配置下遍历了 32 种输入组合，四个输出均一致。87 项 FIRRTL 工作流测试、3 项周期适配测试和 19 项资源守卫测试通过。 [工作流与适配测试](../../ptmp/firrtl-ingest/F42/step-workflow-tests.log) · [CoreMark 50k 对账入口](../../ptmp/firrtl-ingest/F42/correctness/Makefile) · [跑分入口](../../ptmp/firrtl-ingest/F42/benchmark/README.md)
- 容量 64 的首次整机生成在 `hier-flatten` 阶段被宿主内存压力守卫停止，峰值 71.48 GiB。将摄取和展平各限制为 2 线程并采用 F41 对照的 `invalid_policy=zero` 后，展平在 54.87 秒内完成，峰值 66.36 GiB。进入 `event-exemption` 后发现混合输入中的 SV 写口缺少时钟槽。已在混合摄取入口补充单事件写口标注，混合模型编译运行通过。 [首次资源记录](../../ptmp/firrtl-ingest/F42/xiangshan-step/resource-xs-firrtl-grhsim.json) · [低并发资源记录](../../ptmp/firrtl-ingest/F42/xiangshan-step-missing-clock/resource-xs-firrtl-grhsim.json) · [混合模型回归](../../ptmp/firrtl-ingest/F42/components/generated-mixed.log)
- 修复时钟槽后，三次整机重试在 FIRRTL 摄取期间触发宿主内存压力守卫。释放已结束的 F40 和 F41 实验文件缓存后，整机再次通过展平，诊断定位到 `SDCardHelper` 的下降沿写口。F42 给该外部模块绑定周期模型，同拍使能时按 GSIM 的顺序先读后设址。88 项 FIRRTL 工作流测试通过，包含该模型逐拍运行。 [资源记录](../../ptmp/firrtl-ingest/F42/xiangshan-step-host-pressure-third/resource-xs-firrtl-grhsim.json) · [缓存释放](../../ptmp/firrtl-ingest/F42/archive-cache-advice.log) · [外部模型回归](../../ptmp/firrtl-ingest/F42/sd-workflow-run.log)
- 整机的 `event-exemption` 校验通过，处理 455,277 个逐沿操作，包括 447,327 个写口，其中 44 个写口使用派生时钟折叠。14 分钟生成时限在 `constant-analysis` 阶段到期，峰值 66.41 GiB。后续诊断运行设置 30 分钟时限并保存检查点。 [14 分钟运行日志](../../ptmp/firrtl-ingest/F42/xiangshan-step-serial-generate.log) · [诊断运行日志](../../ptmp/firrtl-ingest/F42/xiangshan-step-checkpoint-generate.log)
- GSIM 对照按双作业、无 PGO 配置重新编译，用时 714.42 秒，最大进程 RSS 为 939,248 KiB。重新编译后的 CoreMark 50k NEMU 跟踪与留存 GSIM 对照的提交序列、提交时点和 UART 一致，结束于模拟器周期 50,001，共提交 73,584 条指令。F42 整机对账和同批性能测量待完成。 [编译资源](../../ptmp/firrtl-ingest/F42/benchmark/gsim-matched/compile-resources.log) · [GSIM 跟踪对账](../../ptmp/firrtl-ingest/F42/correctness/gsim-matched-coremark50k/comparison.json)
- 容量 64 的 30 分钟诊断生成在 1,450.64 秒完成，峰值 79.71 GiB，生成 34,445 个活动分区。双作业无 PGO 编译用时 680.57 秒。此次生成包含两个检查点，超过默认的 14 分钟限额。 [生成阶段记录](../../ptmp/firrtl-ingest/F42/xiangshan-step-checkpoint/logs/xs_firrtl_stage_f42-step-b64-checkpoint.jsonl) · [生成资源](../../ptmp/firrtl-ingest/F42/xiangshan-step-checkpoint/resource-xs-firrtl-grhsim.json) · [编译日志](../../ptmp/firrtl-ingest/F42/xiangshan-step-checkpoint-compile.log)
- 2026-11-30。未修改的整机在首次复位步进触发 ROB RAB 断言。GDB 定位到断言读取的局部复位流水为零，GSIM 在检查前已经将该流水置为 `0x7`。在首次 `step()` 前临时设置三个 `ResetGen.pipe_reset` 后，F42 与 GSIM 均在第 568 拍首次提交，在模拟器周期 50,001 结束。72,349 条跟踪记录的提交内容、时点以及 UART 均一致。F42 结束时 DiffTest 报告 73,583 条指令和第 49,997 拍，GSIM 为 73,584 条和第 49,998 拍。此诊断使用了调试器写入，正式修复和结束状态对账仍待验证。 [首拍诊断](../../ptmp/firrtl-ingest/F42/components/reset-fatal-gdb-escalated.log) · [50k 对账](../../ptmp/firrtl-ingest/F42/correctness/reset-seed-coremark50k/comparison.json)
- 首拍初始化已接入单时钟发射器。5 项原生测试和生成模型的首拍复位、延迟释放回归均通过。整机从分图后检查点重发射耗时 224.79 秒，其中原生发射 112.70 秒。关闭可读图和代码映射后保存模型的选项为 `XS_GRHSIM_INSPECTION_ARTIFACTS=0`。这次重发射复用了 IR 检查点。 [原生回归](../../ptmp/firrtl-ingest/F42/startup-test/native-test.log) · [生成模型回归](../../ptmp/firrtl-ingest/F42/startup-generated.log) · [重发射日志](../../ptmp/firrtl-ingest/F42/xiangshan-step-reset/logs/reemit.log)
- 正式复位修复后的整机使用相同 CoreMark 输入和 NEMU 完成 50k 对账。F42 和 GSIM 均在模型第 568 拍首次提交，72,349 条跟踪记录的完整字段和提交拍号一致，35 个 UART 字节及其后紧随的提交拍号一致。两端在模拟器周期 50,001 结束，F42 的 `TrapEvent` 结束快照为 73,583 条指令、第 49,997 拍、PC `0x8000131c`，GSIM 对应为 73,584、第 49,998 拍、PC `0x8000131e`。独立的 1k 运行记录了 1,101 次模型步进，其中 100 次用于 50 轮复位断言和释放。 [正式 50k 对账](../../ptmp/firrtl-ingest/F42/xiangshan-step-reset/logs/coremark50k/comparison.json) · [复位步进计数](../../ptmp/firrtl-ingest/F42/startup-phase-check.log)
- 在 16k 复跑中逐一比较 16,000 个模拟器周期的进度快照。首个 `TrapEvent` 分歧发生于模拟器第 568 拍，GSIM 的 `instrCnt` 已为 1，F42 在第 569 拍报告 1。两端在第 570 拍处理同一条首次提交，DiffTest 记录的模型拍号均为 568。GSIM 的 `subStep19` 发布上一拍计算的 `endpoint.step_REG$NEXT`，`subStep294` 按当拍的 `sink_enable` 调用 Trap DPI。F42 的 Trap DPI 在 Compute 取拍前状态，`difftest.step` 在 Commit 后从 `step_REG` 发布。这两个观察时点解释了首次进度分歧和 50k 端点的快照差异。 [逐拍对账](../../ptmp/firrtl-ingest/F42/correctness/progress-per-cycle/comparison.json) · [GSIM step 发布](../../ptmp/firrtl-ingest/F42/benchmark/gsim-matched/gsim-compile/model/SimTop21.cpp#L37784) · [GSIM Trap DPI](../../ptmp/firrtl-ingest/F42/benchmark/gsim-matched/gsim-compile/model/SimTop296.cpp#L5455) · [F42 Trap DPI](../../ptmp/firrtl-ingest/F42/xiangshan-step-reset/model/grhsim_SimTop_tu270.cpp#L41580) · [F42 step 发布](../../ptmp/firrtl-ingest/F42/xiangshan-step-reset/model/grhsim_SimTop_tu279.cpp#L1163)
- F41 容量 64 的无 PGO 对照用双作业编译，耗时 646.74 秒，峰值进程 RSS 为 1,428,452 KiB。CoreMark 50k NEMU 验证复现该配置的留存终点，模拟器周期 50,001、73,580 条指令。 [编译资源](../../ptmp/firrtl-ingest/F42/benchmark/f41-matched/compile-resources.log) · [验证日志](../../ptmp/firrtl-ingest/F42/benchmark/f41-matched/run-check.log)
- 首拍修复后的 F42 整机用双作业无 PGO 编译，耗时 646.57 秒，cgroup 内存峰值 1.83 GiB，低于 785 秒编译限额。 [编译资源](../../ptmp/firrtl-ingest/F42/xiangshan-step-reset/resource-xs_firrtl_grhsim_build_emu.json)
- CPU 2 上完成九次串行交错无 PGO 运行。F42 容量 64 平均 **43.78 秒**，F41 容量 64 **34.16 秒**，GSIM 容量 15 **20.92 秒**。三者均由 NEMU 检查并在模拟器周期 50,001 结束，计时保留各模型自身的 DiffTest 摘要。相对 F41，F42 的主机硬件指令数减少 0.17%，主机周期增加 29.68%，分支增加 61.08%，分支预测失败达到 2.03 倍。 [计时及硬件计数](../../ptmp/firrtl-ingest/F42/benchmark/coremark50k-reset/summary.json) · [模型配置与身份](../../ptmp/firrtl-ingest/F42/benchmark/coremark50k-reset/registration.json)
- F42 计数版的 50,101 次模型步进均执行一次 Compute，包括 100 次复位步进。34,445 个 Compute 分区共执行 404,206,135 次，平均每拍 8,067.83 次，较 F41 留存普查增加 5.50%。GSIM 的计数包含状态发布组，每拍共执行 15,323.27 组。 [活动计数](../../ptmp/firrtl-ingest/F42/benchmark/coremark50k-reset-activity/activity.json)
- 关闭检查点、往返验证及检查文件后，以 4 个摄取和展平线程从原始 FIRRTL 复测 14 分钟限额。摄取、展平、`split-nodes`、`constant-analysis` 分别耗时 144.32、41.87、184.10、167.37 秒。任务在 `common-expr` 阶段运行到 793.03 秒时被宿主内存压力守卫终止，cgroup 峰值 81.82 GiB，swap 与 OOM 计数均为零。此次复测未进入 C++ 发射。 [阶段日志](../../ptmp/firrtl-ingest/F42/generation-budget-launch.log) · [资源记录](../../ptmp/firrtl-ingest/F42/xiangshan-step-budget/resource-xs-firrtl-grhsim.json)
- 将首拍写入放进生成器识别的 `if` 块，使大函数拆分时仍保留复位条件。5 项原生测试、两个生成模型用例、88 项 FIRRTL 工作流测试、3 项复位适配测试和 19 项资源守卫测试均已通过。三轮交错跑分使用调整前的首拍写入。 [原生及生成模型](../../ptmp/firrtl-ingest/F42/startup-guard-regression.log) · [工作流、适配及守卫](../../ptmp/firrtl-ingest/F42/final-workflow-regression.log) · [生成源码差异](../../ptmp/firrtl-ingest/F42/components/final-startup-generated-source.diff)
- 最终版本从检查点重发射耗时 226.34 秒，cgroup 峰值 26.70 GiB。双作业无 PGO 编译阶段耗时 644.25 秒，计入资源守卫开销为 646.36 秒，cgroup 峰值 1.83 GiB，低于 785 秒编译限额。CoreMark 50k NEMU 复验与上一版的对账结果一致：72,349 条提交记录的完整字段和拍号一致，35 个 UART 字节及其后紧随的提交拍号一致，结束 `TrapEvent` 快照仍相差一拍和一条指令。 [最终 50k 对账](../../ptmp/firrtl-ingest/F42/xiangshan-step-final/logs/coremark50k/comparison.json) · [重发射资源](../../ptmp/firrtl-ingest/F42/xiangshan-step-final/resource-reemit_grhsim.json) · [编译阶段](../../ptmp/firrtl-ingest/F42/xiangshan-step-final/logs/xs_firrtl_stage_20261130_080455.jsonl) · [编译资源](../../ptmp/firrtl-ingest/F42/xiangshan-step-final/resource-xs_firrtl_grhsim_build_emu.json)
- 最终 F42 与同批 F41 各完成一次 CoreMark 50k NEMU 硬件事件采样。按采样周期权重估算，F42 的 Compute 比 F41 多约 604 亿个主机周期，Commit 少约 196 亿个主机周期。Compute 的分支预测失败约为 F41 的 2.87 倍。F42 的独立调用链采样将约 14.6 亿条分配器分支归到两条路径，即 Compute 向 NEXT 哈希表插入稀疏行，以及 Commit 提交后清空哈希表。 [阶段采样](../../ptmp/firrtl-ingest/F42/benchmark/coremark50k-final-phases/summary.json) · [调用链统计](../../ptmp/firrtl-ingest/F42/benchmark/coremark50k-final-callers/allocator-callers.tsv) · [采样方法](../../ptmp/firrtl-ingest/F42/benchmark/README.md)

## 8. 整机复验入口

从仓库根目录运行，复用 30 分钟诊断生成保存的 GRHSIM 检查点和重新编译的 GSIM 对照。每次完整复验将 `BUILD` 设为新的输出目录。编译使用双作业并关闭 PGO，CoreMark 50k 跟踪固定在 CPU 2。

```sh
make --no-print-directory -f ptmp/firrtl-ingest/F42/Makefile \
    reemit compile trace compare \
    BUILD="$PWD/ptmp/firrtl-ingest/F42/xiangshan-step-recheck"
```

对账结果写入 `logs/coremark50k/comparison.json`。检查提交的完整字段与拍号、UART 字节及紧随其后的提交拍号，以及两端在模拟器周期 50,001 停止时记录的 `TrapEvent`。原始 FIRRTL 生成预算由同一个 Makefile 的 `generate` 目标测量，使用独立的 `BUILD` 目录。 [复验 Makefile](../../ptmp/firrtl-ingest/F42/Makefile) · [对账脚本](../../ptmp/firrtl-ingest/F42/correctness/compare.py)
