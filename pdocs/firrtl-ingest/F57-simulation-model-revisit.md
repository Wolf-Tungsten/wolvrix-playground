# F57 · 仿真模型与调度循环再讨论

状态：**2026-12-09 建立，持续讨论中。** 本文重新审视 GRHSIM-event（`event-staged`）仿真模型与调度循环的设计。第 2–6 节记录当前代码实际运行的调度循环基线；第 7 节记录已收敛的新模型定义（事件格 `∅ ⊂ G ⊂ ⊤`、`op_self_event` / `op_user_event` / `sn_event`、`sn_event(Q) ⊆ sn_event(P)` 出边约束及单遍 1 轮收敛机制）；第 8 节列出待继续讨论的调度循环问题。

## 1. 背景与讨论范围

从 [F50](F50-event-model-upgrade-plan.md) 确立“写口并入 Compute 就地写 + 事件门控 + `p_nba` 收窄”的事件仿真模型以来，[F51](F51-complete-model-surpass-gsim-plan.md)–[F56](F56-rule-guided-partition-alignment.md) 围绕该模型推进了静态指令压缩、流水线整理、规则表固化以及分图结构对齐。在持续压榨分图与发射规则的同时，若干源于**仿真模型与调度循环本身**的约束（轮次机制、读先于写反依赖方向、有事件超节点出边限制、活动位全图扫描、每轮全量 `p_event` 等）反复成为上层优化的硬边界。

本文回到仿真模型本身重新梳理：先固定现行代码事实（第 2–6 节），再逐项收敛简化后的新模型定义（第 7 节）并推进后续调度循环议题（第 8 节）。

---

## 2. 现阶段调度循环总览

### 2.1 对外入口与 `eval()` 主循环

生成的模型类（`GrhSIM_<Top>`）通过 `Impl` 持有全部状态池、边界存储池、活动位数组 `active_`、边沿历史 `grh_edge_history_*` 及 `grh_runtime::Runtime`。外部测试台在每个求值点（例如时钟高电平、低电平各一次）调用 `eval()`。

现行代码（`lib/transform/grhsim-emit/skeleton.cpp` · `addPublicApi`）发射的 `init()` 与 `eval()` 骨架如下：

```cpp
void Impl::init() {
    runtime_.reset();
    perf_ = {};                       // 未开启 -elide-perf-counters 时
    active_.fill(~std::uint64_t{0});  // 全部活动位置 1，首次 eval 全图初始化传播
    initialize_storage();             // 清零状态池并按 InitSpec 应用初值/readmem
    // 开启 -dynamic-counts 时另清零 grh_count_*
    // 开启 -sample-state 时另调用 grh_sample_.reset()
}

void Impl::eval() {
    // 若开启窗口采样（-sample-state=1），首行插入：
    // if (grh_sample_.begin()) return sampled_eval();

    runtime_.beginEval();             // evaluationCount_++，清空 strobe 队列
    ++perf_.evalCount;                // 未省略性能计数时
    p_input();                        // 每次 eval 仅采样一次公开输入

    for (std::size_t round = 0; round < maxEvalRounds; ++round) {  // 默认上限 256
        perf_.round1Count += round == 0;
        perf_.round2Count += round == 1;
        ++perf_.totalRoundCount;

        p_event();                                  // 每轮无条件计算 Event 锥并采样全部边沿检测器
        const bool computeChanged = p_compute();    // 单遍按拓扑序扫描活动字并执行符合门控的超节点
        const bool nbaChanged = p_nba();            // 执行被剥离到 NBA 的状态写口

        if (!computeChanged && !nbaChanged) {       // precise 模式下变量名为 computeAgain
            p_output();                             // activityDrivenOutputs 且 Output 锥为空时省略
            p_output_effects();                     // activityDrivenOutputs 且无延迟输出/效果时省略
            runtime_.endEval();                     // 先触发 monitor，再按入队顺序执行 strobe
            // 开启 -dynamic-counts 时调用 observeDynamicCounts()
            return;
        }
    }
    throw std::runtime_error("GRH event schedule did not converge");
}
```

### 2.2 嵌套的局部固定点循环

除顶层 `eval()` 的轮次循环外，若原图存在组合环并经化简封装为 `fixedPoint` 操作，发射器会为其生成独立的内部收敛循环（`lib/emit/grhsim-emit/runtime_text.hpp` · `fixedPoint`，`lib/transform/grhsim-emit/skeleton.cpp` · `addFixedPoints`）：

```cpp
grh_runtime::fixedPoint(maxFixedPointRounds, diagnostic, [this] {  // 默认上限 256
    bool changed = false;
    grh_fixed_c_N_iteration(changed);
    return changed;
});
```

该循环在所属超节点执行到该 `fixedPoint` 操作时同步运行至局部收敛，再把收敛后的子图输出发布回父图。

---

## 3. 五个阶段的执行机制

当前流水线在分图前通过 `classifyCones`（`lib/transform/grhsim-partition/cones.cpp`）把计算图划分为 **Event 锥**、**Output 锥**、**Compute 区域**及声明操作，各阶段在 `eval()` 中按如下方式执行。

### 3.1 `p_input()`：轮前单次输入采样

- 每次 `eval()` 仅在轮次循环之前执行一次，不随内部轮次重复采样。
- 对每个公开输入端口（及双向端口 `_in`）：
  - **标量输入**：按位宽掩码归一化得到 `next`，与持久化输入槽比较 `if (next != dst)`；仅在变化时写回持久槽，并向读该输入的 Compute 超节点置活动位（内联字 `active_[w] |= mask`，或经 `activateValue` 查表）。
  - **数组输入**：逐叶归一化并写回（按计划仅写变动叶或逐叶累积 `input_changed`），整数组采样结束后统一发一次活动通知。
- **采样类系统函数激活**：若某个 Compute 超节点包含 `effect=sample` 的系统函数（`$time` / `$realtime` / `$random` / `$urandom`），`p_input()` 每次 `eval()` 无条件置位该超节点，节点内再凭每操作独立的 `epoch != runtime_.evaluationCount()` 保证同一 `eval()` 内至多采样一次。
- 若启用活动驱动输出且某公开输出直接绑定到输入值，同步在此处镜像或置脏位。

### 3.2 `p_event()`：每轮无条件边沿检测

- **每一轮都无条件全量执行**，不受活动位控制。
- 计算 `Event` 锥（所有 `edgeDetect` 及其 `fire` 组合逻辑、时钟门控/派生时钟逻辑；在轮首读取当前状态值），按块拆为 `p_event_scope_0..K` 并经 `p_event_batch_*` 分批调用。
- 对每个 `edgeDetect(signal)`，计算 `current = (signal != 0)`，按 `posedge` / `negedge` / `both` 发布 1-bit 边沿脉冲（如 `!grh_edge_history_X && current`），随后**无条件**更新 `grh_edge_history_X = current`。
- 重要语义推论：对于外部时钟上升沿，第 0 轮 `p_event()` 产生 `pulse = 1` 并把历史更新为 `1`；若进入第 1 轮，时钟输入未变，`p_event()` 再次运行后产生 `pulse = 0`（脉冲自然归零）。若内部派生时钟在上一轮被写变，则在下一轮 `p_event()` 检测到新边沿。

### 3.3 `p_compute()`：单遍拓扑序活动字分派与就地写入

`p_compute()` 是整个仿真模型的核心，按静态确定的唯一全局拓扑序 `schedule.compute` 从槽 `0` 扫描到槽 `N - 1`。

#### （1）超节点门控规则（现行代码）

现行代码将 Compute 超节点分为组合 / 写 / 调用三类（第 7 节已将其统一为以 `sn_event(N)` 是否为全事件 `⊤` 区分的两类），每超节点占用 `active_` 位图中的 **1 bit**：

| 超节点类别 | 活动位 | 事件条件（`eligible` 对应位） | 动作 |
| --- | :---: | :---: | --- |
| 全事件（`sn_event(N) = ⊤`） | 1 | 恒为 1（`"true"`） | 清位，执行 |
| 边沿事件（`sn_event(N) = G ⊂ ⊤`） | 1 | 本轮有效（任一边沿脉冲非 0） | 清位，执行 |
| 边沿事件（`sn_event(N) = G ⊂ ⊤`） | 1 | 本轮无效（全部边沿脉冲为 0） | **跳过，保留活动位** |
| 任意 | 0 | 任意 | 跳过 |

关键语义：
- **事件只做门控，不做激活。** 边沿命中本身不会置位任何超节点。
- **执行前先清位。** 因此超节点执行过程中对自身或更早槽位的置位会保留在 `active_` 中，供后续轮次或下一次事件门有效时消费。
- **门控通过后再判使能。** 写超节点或调用超节点内部，每个写口/调用仍检查各自的使能条件、掩码与数组下标上界。

#### （2）64-bit 活动字布局与分派方式

- `active_` 为 `std::array<std::uint64_t, ceil(N / 64)>`，槽 `i` 对应 `active_[i / 64]` 的 `bit (i % 64)`。
- `p_compute()` 按字号 `0, 1, …, W-1` 升序逐字检查（超过 `maxFunctionOps` 时分批为 `p_compute_batch_*`）。
- 每个字入口把该字 64 个槽按事件门分组求或，构造 64-bit 掩码 `eligible`：
  ```cpp
  if (const auto eligible = (((gateA) ? maskA : 0ULL) | ((gateB) ? maskB : 0ULL) | ...);
      active_[w] & eligible)
      compute_word_w(eligible, changed);
  ```
- 字内分派支持四种代码形态（`lib/transform/grhsim-emit/skeleton.cpp`）：

| 模式 | 触发条件 / 开关 | 字内分派机制 |
| --- | --- | --- |
| **LegacySwitch（默认）** | `-dispatch=switch`，`activityWordRegisters=0`，`GRHSIM_ACTIVITY_WORD_DIRECT_DISPATCH=0` | `while (const auto pending = active_[w] & remaining)`：取 `__builtin_ctzll(pending)`，清 `active_[w]` 对应位，收窄 `remaining &= ~(selected \| (selected - 1))`，`switch (bit)` 执行内联体或 `[[gnu::noinline]] compute_node_k(changed)` |
| **LocalSwitch** | `-dispatch=switch` 且 `-activity-word-registers=1`（动态计数关） | 将 `active_[w]` 缓存到局部变量 `activeWord`，全无门满字省 `eligible`；`do { switch (__builtin_ctzll(pending)) { ... pending = activeWord & later [& eligible]; } } while (pending != 0);`；字尾写回 `active_[w] = activeWord`；节点若走共享活动表则调用前后与 `active_[w]` 同步 |
| **Direct / SetBits** | `-dispatch=switch` 且 `GRHSIM_ACTIVITY_WORD_DIRECT_DISPATCH=1` 或 `2` | `1`：按槽 `0..63` 顺序逐位 `if (active & ... & selected)` 直接分支，无循环和 `switch`；`2`：仍用 `ctzll` 循环，用平衡二分 `if (bit < mid)` 代替 `switch` |
| **Straight** | `-dispatch=straight` | 按 8 槽一组做组守卫，组内逐位 `if (active_[w] & [eligible &] selected)`；超过 24 KiB 字节预算时切分为 `compute_word_w_part_k` |

所有分派变体严格遵守同一扫描不变量：
- **前向激活（目标槽号 `> 当前槽号`）**：同字内重新读 `active_[w]`（或更新 `activeWord`），跨字则将在后续字被扫到——因此**同轮可见并可在同轮执行**（若其事件门有效）。
- **自激活与后向激活（目标槽号 `<= 当前槽号`）**：当前槽已被 `remaining` 排除或已越过——因此**不会在同轮再次执行，保留到下一轮（或下一次事件门有效）**。

#### （3）超节点内变化发布、状态写入与通知

- **边界值发布**（`lib/transform/grhsim-emit/shape.cpp` · `Lowering::publish`）：
  - ≤64 位无形状且未被公开输出直接观察的 Logic 边界值：采用无分支掩码 `change_mask = -static_cast<std::uint64_t>(next != dst)`，无条件写 `dst = next`，再对目标字执行 `active_[w] |= change_mask & readerMask`（或在节点内先累积到局部 `grh_active_mask_N_W`，尾序一次性写回 `active_`）。
  - 宽值（>64 位）、数组或带公开输出镜像的边界值：走 `if (next != dst)` 分支，仅在变化时写回并通知。
  - 若单个值或状态影响超过 8 个活动字（`inlineActivityWords = 8`），退化到常量活动表调用 `activateValue` / `activateBackwardValue` 或 `activateState` / `activateBackwardState`。
  - 解码器家族超节点（`decodeFamily`）：维护上次命中槽号，仅在槽号变化时清除旧槽并置位新槽，只触发对应行的活动通知。
- **就地状态写入**（`Lowering::write`）：
  - 检查使能、掩码非零及数组下标上界；标量/窄叶用 `next != old`，>64 位 Logic 用 `grh_runtime::stateDiffers` 逐 64-bit 字比较。
  - 仅在状态实际发生改变时写入，并按 `readers | (writers & ~self)` 唤醒该状态的全部读者超节点及同状态其他写超节点（若写者本身也是读者，则保留自身位）。
- **副作用调用重新激活（reactivate）**：
  - 带事件门的系统任务或 DPI 调用在使能成立并实际执行后，重新将所在超节点的自身活动位置 1（`initial` 一次性任务除外），以保证“使能持续为真时每个有效事件沿都按 Verilog 语义执行”。

### 3.4 `p_nba()`：被剥离状态的推迟写

- 仅针对在定序阶段被剥离到 NBA 的状态生成 `nba_state_S(bool& changed)`，按状态编号升序调用。
- 被剥离的写口不归属任何 Compute 超节点、**不占活动位**；它们的使能、数据、索引、掩码已由组合超节点在 `p_compute()` 中发布为轮首计算结果。
- `p_nba()` 中每个写口依次检查自身 `fire` 脉冲（锁存写除外）与使能，实际改变状态时就地写回、唤醒全部读者与仍在 Compute 中的写者（当前实现按整状态剥离，故写者集合为空），并置 `changed = true` 强制续轮。
- 若全模型无状态被剥离，`p_nba()` 直接返回 `false`（空函数）。

### 3.5 `p_output()`、`p_output_effects()` 与 `runtime_.endEval()`

- **常规模式（`activityDrivenOutputs = 0`）**：循环收敛后运行 `p_output()` 计算 Output 锥并写回公开输出端口，再运行 `p_output_effects()`，最后 `runtime_.endEval()`。
- **活动驱动输出模式（`activityDrivenOutputs = 1`，GRHSIM 驱动默认）**：`Output` 锥并入 `Compute` 区域，公开输出端口按计划在值发布点直接写/即时镜像，或标记 64-bit 脏位 `grh_output_dirty_[]`；收敛后 `p_output()` 被省略，`p_output_effects()` 仅用 `std::exchange` + `std::countr_zero` 刷新被置脏的输出端口。
- `runtime_.endEval()` 最后运行已登记的 `monitor`（比较收敛后快照变化）并按入队顺序执行本 `eval()` 注册的 `strobe` / `fstrobe` 回调。

---

## 4. 续轮判定机制：`legacy` 与 `precise`

`eval()` 是否进入下一轮取决于 `p_compute() || p_nba()` 的返回值。当前代码实现了两套续轮规则（开关 `-round-continuation=legacy|precise`，默认 `legacy`）：

| 维度 | `legacy`（默认） | `precise`（可选） |
| --- | --- | --- |
| 就地状态写实际改值 | **无条件置 `changed = true`** | 仅在以下任一条件成立时置 `changed = true`：① 唤醒目标中存在**后向位**（目标槽 `<= 写者槽`）且发生 **0→1 跳变**（`(mask & backward & ~previous) != 0`）；② 该状态被 `Event` 锥读取（`eventResample`）；③ 存在被数据逻辑直接读取的边沿检测信号（`observableEventPulses`） |
| 组合/调用边界值变化 | 不直接置 `changed`（组合节点仅前向传播；若有后向边在无环约束下仅来自固定点或状态写） | 若该边界值被 `Event` 锥读取且定义在 `Event` 锥外（`value.eventResample`），或存在后向目标 0→1 跳变，置 `changed = true` |
| 带门副作用调用重新激活 | 仅 `setActive(self)`，不直接置 `changed` | 当 `!observableEventPulses` 时，自身位视作后向位经 `activateBackward` 判定（因执行前刚清位，0→1 跳变为真，会触发续轮；若 `observableEventPulses` 为真则仅置位） |
| NBA 写实际改值 | **无条件置 `changed = true`** | **无条件置 `changed = true`** |
| 典型单时钟上升沿轮数 | 有任一状态更新即至少 **2 轮**（第 0 轮执行写，第 1 轮清空脉冲并重算被唤醒的组合读者，无新写后收敛） | 由于“读先于写”使写口对组合读者的唤醒几乎全为**后向边**（读者槽 `< 写者槽`），只要有读者从 0→1 被唤醒，通常仍需第 1 轮重算组合读者 |

> 注：在默认 `legacy` 模式下，一个上升沿 `eval()` 的典型两轮行为是：
> - **第 0 轮**：`p_event()` 采样到 `posedge clk` 脉冲；`p_compute()` 中已有活动位的写超节点和调用超节点放行执行，就地更新状态并把状态读者的活动位置 1，同时置 `changed = true`；
> - **第 1 轮**：`p_event()` 重算，`posedge clk` 脉冲归零；`p_compute()` 执行第 0 轮被唤醒的组合超节点（把新状态传播到下一拍寄存器的输入并置位那些写超节点，但此时事件门为 0，写超节点保留活动位并跳过），无状态变化，`changed = false`，收敛退出；
> - **下一个低电平 `eval()`**：`p_input()` 采样到 `clk = 0`，第 0 轮 `p_event()` 更新边沿历史为 `0`（无上升沿脉冲），写超节点继续被事件门挡住保留活动位，若无下降沿逻辑则 **1 轮**即收敛。

---

## 5. 现行代码静态校验现状

现行校验器（`lib/transform/grhsim-partition/verify.cpp`）仍按 [F50](F50-event-model-upgrade-plan.md) 的旧 7 条款校验：要求同状态同事件门写口不拆开、写超节点与无结果调用节点无出边、单事件门且恒真不与带边沿混放、带结果调用不与写口同处、同状态事件门交错或读先于写成环时按**整个状态**剥离到 `p_nba`。

相比 [scheduling-model.md](../../wolvrix/docs/grhsim-rules/scheduling-model.md)（v1）规划的“同状态写口可拆开并按 `writerOrder` 加顺序边”和“按写口最小剥离到 NBA”，这两处改动在现行代码中均尚未落地。第 7 节给出了进一步简化后的统一模型定义，后续以第 7 节为准推进。

---

## 6. 香山 `SimTop` 现行生成模型的具体形态

以 F56 基线模型（`ptmp/firrtl-ingest/F56/rounds/R07/generation-baseline/model/`，采用默认 `event-staged` 选项：`legacy` 续轮、`LegacySwitch` 分派、`activityDrivenOutputs = 1`、关闭 `activityWordRegisters`）为例，调度循环的实测规模为：

| 调度结构 | 实测形态与规模 |
| --- | --- |
| `eval()` 主循环 | `maxEvalRounds = 256`，每轮依次调用 `p_event()` → `p_compute()` → `p_nba()`，收敛后调用 `p_output_effects()` + `runtime_.endEval()` |
| `p_input()` | 1 个入口函数，逐端口差分写槽并置位读者活动字 |
| `p_event()` | **13 个 batch、780 个 `p_event_scope_*`**，包含 **8,645 个 `grh_edge_history_*`** 边沿检测器，**每轮无条件全量执行** |
| `p_compute()` | **63 个 batch、3,982 个 64-bit 活动字**（`active_[0..3981]`，共 **254,806 个 Compute 超节点**）；每轮逐字计算 `eligible` 并判断 `active_[w] & eligible` |
| `p_nba()` | **空函数**（直接返回 `false`，无状态被剥离到 NBA） |
| `p_output()` / `p_output_effects()` | 开启活动驱动输出，无 `p_output()`；`p_output_effects()` 仅扫描 `grh_output_dirty_[0]`（1 个 64-bit 字）刷新变化端口 |

---

## 7. 新模型收敛结论（2026-12-09）

### 7.1 事件格 `∅ ⊂ G ⊂ ⊤` 与 `op_self_event` / `op_user_event` / `sn_event`

不再以 `Combinational / Write / Call` 三类划分超节点，也不使用容易与电路逻辑门/门控时钟混淆的“门（gate）”术语，而是直接以**事件集合**统一刻画全部 op 与超节点。

**事件格 `∅ ⊂ G ⊂ ⊤`：**
所有事件构成一个带顶元与底元的偏序格（序关系 `⊆`，并运算 `∪`）：
- **`⊤`（全事件 / 恒真）**：所有轮次均放行（包括无任何边沿命中的纯组合或下降沿轮次；严格大于全部边沿检测器的并集 `E`，满足 `∀G, G ⊂ ⊤` 且 `G ∪ ⊤ = ⊤`，是 `∪` 的吸收元）。
- **`G`（非空边沿集合）**：规范化边沿检测器集合（如 `{posedge clk}`），仅在 `G` 中任一边沿本轮命中（记作 `fired(G) == 1`）时放行。
- **`∅`（空事件）**：永不触发（是 `∪` 的单位元，满足 `∅ ∪ X = X`；下游无任何消费者时即死代码）。

**1. op 自身事件 `op_self_event(o)`：**
给 Compute 区域的每一个 op 都定义其固有属性 `op_self_event(o)`（不考虑下游时，该 op 自身要求何时触发）：

| op 类型 | `op_self_event(o)` | 性质 |
| --- | :---: | --- |
| **纯组合 op、纯系统函数（`$clog2` / `$onehot` / `$bits` 等）、状态读** | **`∅`** | 无副作用，自身不触发、仅服务下游，**可自由复制** |
| **带边沿写口、带边沿 `dpicCall` / `systemTask`** | **`G`**（非空边沿集） | 仅在 `fired(G) == 1` 时生效，**不可复制** |
| **`latchWritePort`、无边沿 `dpicCall` / `systemTask`、`sample` / `external` 系统函数** | **`⊤`** | 任意轮次均需生效，**不可复制** |
| **外部汇点**（Output 锥、Event 锥、延迟显示参数） | **`⊤`** | 每次 `eval()` / 每轮均需外部可见 |

*(无需再单独引入其他 op 分类标签：`op_self_event(o) = ∅` 即无副作用 op，`op_self_event(o) ≠ ∅` 即有副作用 op。)*

**2. op 需求事件 `op_user_event(o)`（分图前消费者事件继承）：**
通过一次反拓扑扫描，直接由 `op_self_event(o)` 算出每个 op 的最小需求事件 `op_user_event(o)`：

$$\text{op\_user\_event}(o) = \begin{cases} \text{op\_self\_event}(o), & \text{if } \text{op\_self\_event}(o) \neq \varnothing \\ \bigcup\limits_{u \in \text{users}(o)} \text{op\_user\_event}(u), & \text{if } \text{op\_self\_event}(o) = \varnothing \end{cases}$$

由于 `∅` 是 `∪` 的单位元、`⊤` 是 `∪` 的吸收元，该定义零特例地覆盖全部情形：
- `op_self_event(o) ≠ ∅` 的 op（写口、`systemTask`、`dpicCall`、锁存器、全事件调用）→ `op_user_event(o) = op_self_event(o)`，不从下游继承事件；
- 组合 op 无下游 → `op_user_event(o) = ∅`（天然识别死代码，可由 DCE 删除）；
- 组合 op 全部下游都在 `{posedge clk}` 域内 → `op_user_event(o) = {posedge clk}`；
- 组合 op 跨 `{posedge clk}` 与 `{posedge rst}` → `op_user_event(o) = {posedge clk, posedge rst}`；
- 组合 op 任一下游流向 Output 锥、Event 锥、锁存器或无边沿调用（`⊤`）→ `G ∪ ⊤ = ⊤`。

**3. 超节点调度事件 `sn_event(N)` 及其计算方法：**
分图完成后，对每个超节点 `N`，记其内部成员的自身事件并集为 $S(N) = \bigcup_{o \in N} \text{op\_self\_event}(o)$（按 §7.3 规则 1，当 $S(N) \neq \varnothing$ 时，`N` 内所有 `op_self_event(o) ≠ ∅` 的成员必须都等于同一个值，该值即为 $S(N)$）。在超节点的数据依赖 DAG 上按**反拓扑序**一遍扫描，即得每个超节点的最小合法调度事件 **`sn_event(N)`**：

$$\text{sn\_event}(N) = \begin{cases} S(N), & \text{if } S(N) \neq \varnothing \\ \bigcup\limits_{Q \in \text{out\_users}(N)} \text{sn\_event}(Q), & \text{if } S(N) = \varnothing \end{cases}$$

其中 `out_users(N)` 是所有读取 `N` 中 `op_self_event = ∅` 成员结果的下游消费者（包括其他超节点 `Q`，以及 `sn_event = ⊤` 的 Output 锥、Event 锥和延迟任务显示参数）。
- 若某超节点 `S(N) = ∅` 且算得 `sn_event(N) = ∅`，说明它无任何有效下游，可直接作为死节点消除；
- 若某超节点 `S(N) ≠ ∅`，则由 §7.3 规则 1 核对成员一致、由规则 2 核对其所有 `op_self_event = ∅` 出边满足 `sn_event(Q) ⊆ sn_event(N)`；
- `op_user_event(o)` 与 `sn_event(N)` 的关系：`op_user_event(o)` 是分图前 op 级下界（合法分图必满足 `op_user_event(o) ⊆ sn_event(N)`）；当分图未放宽任何下游超节点的 `sn_event` 时，对 `S(N) = ∅` 超节点有 $\text{sn\_event}(N) = \bigcup_{o \in N} \text{op\_user\_event}(o)$。

每个存活超节点 `N` 仅区分 **`sn_event(N) = ⊤`** 与 **`sn_event(N) = G ⊂ ⊤`** 两类：

| `sn_event(N)` | 超节点类别 | 成员构成（`op_self_event(o)`） | `op_self_event = ∅` 的出边要求 | 外层执行条件 | 跳过时 `active` |
| :---: | --- | --- | --- | :---: | --- |
| **`⊤`** | **全事件超节点** | 只能含 `∅` 或 `⊤` | 可流向任意下游超节点 | `active`（等价 `true & active`） | — |
| **`G ⊂ ⊤`** | **边沿事件超节点** | 只能含 `∅` 或 `G` | 只能流向 `sn_event ⊆ G` 的下游超节点 | **`fired(G) & active`** | `fired(G) == 0` 时跳过并**保留 `active`** |

一旦纯组合逻辑通过 `op_user_event` 继承了边沿事件 `G`，它就与同事件写口/调用处于同一事件域：不仅在 `fired(G) == 0` 时被自然跳过，而且**可以与同事件写口自由合并进同一个超节点**，不再被迫按“组合 vs 写”硬拆分（直接缓解 F56 的超节点数与跨超节点传值瓶颈）。

### 7.2 生效通知与重新激活（reactivate）的统一逻辑

写口状态通知与带事件调用的重新激活（reactivate）在底层是同一条规则：

> **一个操作只有在真正改变了某个状态（RTL 状态 `S` 或外部世界 `World`）时，才把所有“因此下次执行结果可能不同”的超节点置回 `active`。**

- **边界值变化**：唤醒值读者超节点。
- **状态写口 `W`**（幂等）：仅在 `en == 1 && next != S` 实际改变 `S` 时，唤醒 **`S` 的全部读者超节点（含包含 `S` 读口的任何超节点）** 以及 **`S` 的其他写超节点**（`readers(S) | (writers(S) \ {self})`）。所有写口（包括标量全写、掩码写、数组部分写）在自身操作数不变且无其他写口改 `S` 时均严格幂等，因此**写口本身从不 self-reactivate**；若 `q <= q + 1` 的读口与写口恰在同一超节点内，该节点被置位是因为它属于 `readers(S)`（通过读口）。
- **带事件调用 `C`**（非幂等）：在 `en == 1` 实际执行时视作改变了外部世界 `World`，因此唤醒 `C` 自己（`setActive(self)`，reactivate；若带返回值且返回值变化，额外唤醒返回值读者）。当上次执行发现 `en == 0` 且此后输入未变时，`active` 保持 `0` 精确跳过——香山基线共有 7,950 个带事件调用（6,920 条断言终止任务 + 880 条打印任务 + ~150 个 DPI），此机制可零开销跳过其中约 7,800 个常年 `en == 0` 的断言与打印。
- **采样类系统函数**（`$time` / `$random` 等）：视作读取隐式输入“当前 `eval()` 步数”，每次 `eval()` 由 `p_input()` 唤醒 `active`（节点内凭 `epoch` 防同次 `eval()` 多轮重复采样）。

### 7.3 三条极简合法性约束

全部 op 分组与调度合法性收束为以下 **3 条规则**（外加基本归属：`op_self_event(o) ≠ ∅` 的 op 不可复制、恰好归属一处；`op_self_event(o) = ∅` 的 op 可复制、每份归属一处）：

1. **同事件约束**：对超节点 `N` 内的任意 op `o`，满足：
   $$\text{op\_self\_event}(o) \in \{\varnothing,\; \text{sn\_event}(N)\}$$
   也就是说，`N` 里可以放 `op_self_event = ∅` 的纯组合/状态读，以及 `op_self_event` 恰好等于 `sn_event(N)` 的有副作用 op；不能混入其他事件的 op（`⊤` 与任意 `G ⊂ ⊤` 同样不可混放）。
2. **出边约束**：对超节点 `P` 中任意 **`op_self_event(o) = ∅`** 的 op，若其结果被下游超节点 `Q`（或 Output 锥、Event 锥、延迟任务显示参数，三者视作 `sn_event(Q) = ⊤`）读取，必须满足：
   $$\text{sn\_event}(Q) \subseteq \text{sn\_event}(P)$$
   该条件无任何特例（`P` 为 `⊤` 时恒成立；`Q` 为 `⊤` 时迫使 `P` 为 `⊤`；两者均为边沿集合时即集合包含），保证只要 `Q` 在本轮可执行，`P` 一定不会被事件条件挡住，精确守住 P1（事件过滤不可观察）。特别地，同在主时钟域 `{posedge clk}` 的两个边沿事件超节点之间，**允许自由导出 `op_self_event = ∅` 的组合结果**。
   - **原理说明（为什么 `op_self_event(o) ≠ ∅` 的 op 无需受规则 2 约束）**：对于 `op_self_event(o) ≠ ∅` 的 op，其结果的更新时机已由 `op_self_event(o)` 本身唯一定义，且规则 1 保证了 `sn_event(P) = op_self_event(o)`，因此 `fired(sn_event(P)) == 0` 跳过节点时其结果按语义本来就不应更新、不会过期。在当前 IR 中，具备边沿事件且带图结果的 op 特指 `eventDriven = true` 且带返回值或 `output`/`inout` 参数的 **`grhsim.dpicCall`**（其直接 SSA 结果分配持久化保持槽，仅在 `fired(G) == 1 && en == 1` 时更新、其余时刻保持上次调用的值，沿普通前向数据边供给下游，以便同拍语句如 `always @(posedge clk) if (en) r <= dpi_read(addr);` 同轮可见新值；其后拼接的纯组合 op 的 `op_self_event` 仍为 `∅`，继续服从规则 2）。
3. **无环定序约束**：节点内所有状态读排在写口之前、写口按 `writerOrder` 排；节点间四类边——**数据边、读先于写边、同状态写口 `writerOrder` 边、外部效果顺序边**——合在一起构成 DAG。成环时，按写口最小剥离（被剥离写口及其更高优先级尾部写口）移入 `p_nba` 直至无环。

与旧 7 条款的化简对应：
- 旧“写超节点无出边”与“事件调用出边限制”合并并泛化为**规则 2**（`sn_event(Q) ⊆ sn_event(P)`）；不再一刀切禁止边沿事件超节点导出组合结果，也不再需要单独禁止“带结果事件调用与同事件写口同处”或“锁存器所在全事件节点带出边”——若造成读写循环，由**规则 3** 的成环剥离自动兜底。
- 旧“单事件门”“恒真不与带边沿混处”“类别由成员唯一确定”合并为**规则 1**。
- 旧“同状态同事件门写口不拆开”与“事件门交错整状态剥离”取消，统一归入**规则 3**。

### 7.4 单遍 1 轮收敛机制与执行轨迹

通过 `op_user_event` / `sn_event` 的消费者事件继承，模型保持单一的读先于写拓扑序（计算与状态读在前、状态写在后，单遍扫描完成），同时把单时钟同步电路的上升沿压为**真正的 1 轮收敛**。

**调度循环伪代码：**

```text
init():
    reset_runtime_and_state()
    active[*] = 1
    need_event = true                     // 首次求值必须采样全部边沿检测器

eval():
    p_input()                             // 轮前采样一次输入；变化时置读者 active，
                                          // 若输入供 Event 锥读取则置 need_event = true

    repeat (at most max_rounds):
        if need_event:
            need_event = false
            has_event = p_event()         // 采样边沿检测器，返回本轮是否有边沿命中
        else:
            has_event = false             // 无新事件源变化，跳过 p_event

        again = false

        // p_compute：按拓扑序（数据边 + 读先于写 + writerOrder）单遍扫描全部超节点
        for N in supernodes:
            if active[N] == 0:
                continue
            if sn_event(N) != ⊤ and not (has_event and is_fired(sn_event(N))):
                continue                  // 事件未命中，跳过并保留 active[N]

            active[N] = 0                 // 执行前清位
            run(N):
                - 边界值变化     → 置值读者 active
                - 状态写改值     → 置状态读者与同状态其他写超节点 active
                - 带边沿调用执行 → 置自身 active（reactivate）
                - 若已越过的 sn_event = ⊤ 超节点的 active 从 0 变 1 → again = true
                - 若写变了 Event 锥读取的状态或边界值               → need_event = true

        // p_nba：执行剥离写（has_event == false 时跳过带边沿写）
        // 改值时置读者/写者 active；触及 Event 锥置 need_event = true；
        // 若有 sn_event = ⊤ 超节点的 active 从 0 变 1，则置 again = true
        p_nba(has_event)

        if not again and not need_event:
            break

    p_output()                            // 收敛后基于最新状态发布顶层输出
    p_delayed_effects()                   // 执行延迟副作用（monitor 与 strobe）
```

*(注：若手工检查点把边沿检测信号直接当作普通数据读取，即 `observableEventPulses`，则在 `p_nba` 后追加 `if has_event: need_event = true` 以在下一轮归零边沿信号。)*

**精确续轮条件说明：**
由上述循环可见，本轮结束时**仅当以下任一条件成立才进入下一轮**：
1. **`need_event == true`**：被 `Event` 锥读取的状态或边界值发生改变，需要下一轮重跑 `p_event()` 以捕获派生时钟或内部复位边沿；
2. **`again == true`**：存在 **`sn_event(N) = ⊤`** 的超节点其 `active` 发生后向 0→1 置位（或被 `p_nba()` 置位）。因为数据边与效果序边均为前向，这只能由状态写口改值唤醒更早的 `sn_event = ⊤` 读者/写者引起，具体只对应三类 RTL 场景：① 寄存器驱动电平锁存器（`latchWritePort`）；② 寄存器驱动无边沿副作用调用（如 `always_comb` 的 `$display`/DPI）；③ 寄存器经 Compute 中保留的组合节点喂给 `Event` 锥；
3. **`observableEventPulses`（仅手工检查点）**：存在被数据逻辑直接当作普通值读取的边沿检测信号，需要下一轮归零。

> **为什么普通同步状态写与带边沿调用的 reactivate 都不再触发 Round 1？**
> - 在 `sn_event` 继承下，读状态 `q` 的组合超节点带着 `sn_event = {posedge clk}`。当写口在 Round 0 写完 `q_new` 并后向置位其读者 `active = 1` 时，若没有 `Event` 锥变化，下一轮 `has_event == false`，这些读者根本不会执行。因此轮尾直接收敛退出，`active = 1` 保留到下一个上升沿消费；顶层组合输出由收敛后的 `p_output()` 基于 `q_new` 发布，对外 100% 保持 Verilog `eval()` 时序。
> - 同理，带边沿的副作用调用（如香山里每拍执行的 `v_difftest_*` DPI）其 `sn_event(N) = {posedge clk} ≠ ⊤`，执行完 reactivate 置位自己只是为了在**下一个上升沿**再次运行，同样**不会**置 `again = true`，不会把单轮收敛破坏成两轮。

**各场景运行轨迹：**

| 场景 | 轮数 | 执行过程 |
| --- | :---: | --- |
| **主时钟上升沿 `eval()`** | **1 轮** | `p_event()` 测得 `posedge clk = 1` → 单遍拓扑序跑完：上游组合消费上拍保留的 `active` 算出写数据并前向唤醒写口，写口同轮就地写 `q_new` 并后向置位读者 `active = 1` → `need_event` 与 `again` 均为假，**直接收敛** → `p_output()` 发布顶层输出 |
| **主时钟下降沿 `eval()`**（无 negedge 逻辑） | **1 轮（主时钟域 0 计算）** | `p_event()` 更新边沿历史、`has_event = false` → 主时钟域全部超节点跳过并保留 `active` → 立即收敛 |
| **带输入变化的上升沿 `eval()`** | **1 轮** | `p_input()` 写新输入并置位读者 → Round 0 单遍拓扑序中上游组合排在写口前，同轮用新输入算出数据并由写口锁存 |
| **派生时钟 / 内部异步复位** | 按级数续轮 | 状态或组合写变 `Event` 锥读的值，置 `need_event = true` → 自动进入下一轮重跑 `p_event()` 捕获次级边沿 |
| **纯组合 `eval()`**（改输入、不翻时钟） | **1 轮** | `need_event == false` 跳过 `p_event()`；仅 `sn_event = ⊤` 路径（输出锥/锁存器/无边沿调用）运行；仅服务于时钟域的组合超节点保留 `active = 1` 推迟到下次时钟沿（不浪费中间计算） |

**与历史方案及 GSIM 对照：**

| 方案 | 阶段形态 | 上升沿轮数 | 下降沿主时钟域 Compute | 同主时钟域组合与写口能否合箱 | 通用事件语义 |
| --- | --- | :---: | :---: | :---: | :---: |
| 旧方案（F40） | Compute + 影子 Commit 两段 | 1 轮（两段） | 空扫 | 否（全剥到 Commit） | 完整 |
| 现行 F50 | 单遍拓扑序，组合全 `sn_event = ⊤` | **2 轮** | 空扫 | 否（写节点禁出边） | 完整 |
| GSIM（参照） | 单遍拓扑序 | 1 拍 | 无下降沿 | 是 | 仅单时钟 |
| **F57 新模型** | **单遍拓扑序，组合继承 `sn_event`** | **1 轮** | **事件跳过（保留 `active`）** | **是（`sn_event(Q) ⊆ sn_event(P)`）** | **完整** |

### 7.5 顶层输出策略：不并入 Compute，收敛后由 `p_output()` 发布

- **决定**：新模型**不将顶层输出锥并入 Compute**（关闭 `activityDrivenOutputs`），顶层输出端口与延迟显示参数统一在循环收敛后由 `p_output()` 基于最新状态与输入求值发布。
- **原因**：若把 Output 锥并入 Compute，输出路径上的组合超节点将被迫保持 `sn_event = ⊤`；由于“读先于写”把它们排在寄存器写口之前，每次与顶层输出相关的寄存器（如香山每拍递增的 `difftest_step`）更新时，都会后向置位这些 `sn_event = ⊤` 节点并触发 `again = true`，直接把上升沿 1 轮收敛破坏为 2 轮。
- **附带收益**：在 `cones.cpp` 的独立 Output 锥划分下，`p_output()` 自行计算输出组合逻辑、直接读取收敛后的状态和输入（不读取 Compute 中 `op_self_event = ∅` 的值），不会把任何 Compute 组合逻辑拉升到 `sn_event = ⊤`。
- **前提：剥离要复制状态读口，不能只复制值。** 上一条收益只在 Output 侧拥有**自己的状态读口**时成立。把顶层输出端口、乃至延迟显示等输出效果的实参从 Compute 剥离出去，必须把它们用到的**状态读运算本身**（寄存器读、数组读口连同地址锥）及读口到使用点之间的组合锥复制进 Output 相位，由 `p_output()` 在收敛后重新读状态求值；Compute 一侧保留原读口。只剥离输出根、或只复制读口下游的值，Output 使用点仍引用 Compute 中同一个读口的 `ValueId`，被记为该 Compute 值的外部读者，生产箱照样升为 `⊤`，又因读先于写排在写口前，写口一改值就后向置位并触发 `again`，1 轮退化为 2 轮。
  - 例：寄存器 `cnt` 的读口 `r = read(cnt)` 同时供 `cnt` 的写口（`cnt <= r + 1`）和顶层输出 `io_cnt = r`。只剥离 `io_cnt` 时，`r` 仍属 Compute 且有 Output 读者 → `r` 所在箱为 `⊤`、排在 `cnt` 写口之前 → 每个上升沿写 `cnt` 后置位该箱、`again = true`。正确做法是 Output 相位另建 `r' = read(cnt)`、`io_cnt = r'`，Compute 中的 `r` 只剩写口一个读者，`sn_event(r) = {posedge clk}`，且 `io_cnt` 读到写后状态。
  - 实测（F58 R08）：`activityDrivenOutputs=0` 的 F58 整机检查点上，仍有 170 个 Output 与 Compute 共用的状态读（116 个寄存器读、54 个数组读），对应 170 个箱仅因 Output 升为 `⊤` 且都有后置写箱；全部种类中仅因 Output 升为 `⊤` 的箱 2,114 个。修正排在 F58 R10。

---

## 8. 待继续讨论的调度循环议题

在 §7 收敛了超节点事件模型、单遍 1 轮收敛机制及独立 `p_output()` 策略后，下一步待继续讨论的调度循环议题收束为：

1. **`p_event()` 的开销与增量触发**
   - 上升沿压到 1 轮后，每周期 `p_event()` 从 3 次降为 2 次（上升沿 + 下降沿），但香山 `p_event()` 仍有 780 个 scope、8,645 个 `edgeDetect`。需要讨论：① 门控时钟（`ClockGate` / ICG）在香山中的建模是否会在上升沿触发多余的 `need_event` 轮次；② 能否让 `p_event()` 本身按域或按变化增量执行，避免每轮全量扫描 8,645 个检测器。
2. **活动字扫描与按 `sn_event(N)` 分桶**
   - 香山基线有 3,982 个活动字，现行每轮逐字读 `active_[w]` 并重算 `eligible`。在新模型下，大部分超节点共享 `sn_event(N) = {posedge clk}`，可以按 `sn_event(N)` 分桶连续排布活动字——每个事件集合仅在桶入口判 1 次 `if (is_fired(G))`（无边沿命中整桶零开销跳过，下降沿完全不碰活动字），桶内无需再构造 `eligible` 掩码，并可评估二级汇总位图跳过空字。
3. **工程落地与增量验证计划**
   - 确认上述所有调度循环议题后，规划对 `cones.cpp`、`order.cpp`、`partition.cpp`、`verify.cpp`、`skeleton.cpp` 的改动边界与回归验证口径。

---

## 9. 代码与文档参考索引

- 调度模型规范：[scheduling-model.md](../../wolvrix/docs/grhsim-rules/scheduling-model.md)
- 发射规则表：[emit-rules.md](../../wolvrix/docs/grhsim-rules/emit-rules.md)（E-05、E-06、E-08、E-14、E-18、E-19、E-20、E-22）
- 骨架与 `eval()` / `p_compute()` / `p_nba()` 生成：[skeleton.cpp](../../wolvrix/lib/transform/grhsim-emit/skeleton.cpp)
- 活动表与续轮规划：[partition/skeleton.cpp](../../wolvrix/lib/transform/grhsim-partition/skeleton.cpp)
- 变化发布与就地写发射：[shape.cpp](../../wolvrix/lib/transform/grhsim-emit/shape.cpp)
- 锥体划分：[cones.cpp](../../wolvrix/lib/transform/grhsim-partition/cones.cpp)
- 定序、破环与 NBA 剥离：[order.cpp](../../wolvrix/lib/transform/grhsim-partition/order.cpp)
- 调度合法性校验：[verify.cpp](../../wolvrix/lib/transform/grhsim-partition/verify.cpp)
- 历史模型升级记录：[F50-event-model-upgrade-plan.md](F50-event-model-upgrade-plan.md)
