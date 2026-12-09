# TNO0018：Wolvrix 32 分区向量累加 Bank 与 Chisel 高频空闲翻转消除实验（Route B）

本轮在路线 A 胜出基线（`Arm B`：逐条拆分 `LogPerfEndpoint` 打印、BPU v2 C++、稀疏 ROB C++、`XS_DISPATCH_MODEL=rtl`、发送端脏门控、2,048 位跨核分包、单位状态边权 + 六轴容量最小 `km1` 分图）之上，针对占整机 85% 以上的分区求值屏障（`part_eval`）与半步交替等待余量（`barrier_slack`）开展两阶段无损优化：

1. **B1（Wolvrix 编译器与发射流水线）**：在前端 `CombLanePackPass` 默认开启 `skipAccumulateSinks=true` 保留性能计数器独立写根，并在 `EmitGrhSimRepCutUnit` 的逐分区模型克隆上、活动调度（`ActivitySchedulePass`）前接入单图作用域的 `AccumulateSinkPass(Mode::Bank)` 与 `DeadCodeElimPass`，将 `LogPerfEndpoint` 的标量累加器收拢为无分支表驱动累加 bank（可通过 `WOLVRIX_GRHSIM_ACCUMULATE_BANK=0` 关闭）。
2. **B2（仿真不友好的 Chisel 写法等价改写）**：
   - **B2-1 `BloomFilter`（`FDP.scala`）**：将 4,096 位全展开逐位 Mux 与每拍无条件执行的双 4,096 输入组合 `PopCount` 树（29,715 行 SV）改写为 `64 × 64-bit` 按字写门控寄存器组与精确增量维护的 13 位 `validCnt`（881 行 SV，`-97.04%`；可通过 `XS_LEGACY_BLOOM_FILTER=1` 回退）。
   - **B2-2 `DecodeChannels`（`DecodeChannels.scala`）**：从 `vectorInsts`（剔除 `VecConfigInstPattern`）自动提取 15 位候选编码键 `rawInst[31:27] ## rawInst[14:12] ## rawInst[6:0]` 的精确 `BitPat` 集合，当 `!(in.mops(i).valid && mayBeVec)` 时将 8 路重型 `VectorDecodeChannel` 输入端口门控清零，依托 Wolvrix 输入脏位追踪阻断标量周期的无效组合激活（可通过 `XS_DISABLE_VEC_DECODE_GATE=1` 回退）。

---

## 一、100,000 客体周期端到端性能（node030 严格配对）

正式计时均在 `node030` 的 `CPU96–127`（`NUMA1`）执行，关闭 ASLR，开启实时 NEMU DiffTest，`trace=False`，审计主核与 SMT 同胞核（`CPU288–319`）空闲率 `>99%` 且远端私有 NUMA 页为 0。两轮共采集 **144 个正式审计样本**（B1 三臂 72 样本、B2 三臂 72 样本，每负载 8 组轮换顺序）。其中 B2 全部 **72/72** 个样本均达成 100% 2 MiB 代码大页覆盖（零启动退避毛刺）。

### 1. 第一阶段（B1）：`B0 → B1N → B1S` 三臂对照（72 样本）

- `B0`：路线 A 胜出基线（`skip_accumulate_sinks=0, accumulate_bank=0`，`0` 个入 bank 寄存器）。
- `B1N`：仅前端 `skip_accumulate_sinks=1` 解耦计数器写根，关闭发射端 bank（`accumulate_bank=0`，同 `seed=0` 分图）。
- `B1S`：前端解耦 + 32 分区发射端 `accumulate_bank=1`（**`32,070 / 32,598` [98.38%]** 计数器收拢入向量累加 bank）。

| 负载 | 指标 | `B0` 基线 | `B1N`（仅解耦） | `B1S`（解耦+Bank） | `B0 / B1S` 配对加速（胜组） | `B0 → B1S` 配对 ΔHost | `B0 → B1S` Δ32 核 eval 之和 |
|---|---|---:|---:|---:|---:|---:|---:|
| CoreMark | 全样本 wall / 全大页 wall（秒） | 11.524 / 10.979 | 11.071 / 10.545 | **10.452 / 10.602** | **1.0592×（7/8）** / 1.0329× | **-0.370 s（8/8）** | **-8.145 s**（104.35 → 94.26） |
| MicroBench | 全样本 wall / 全大页 wall（秒） | 13.075 / 10.314 | 15.279 / 9.736 | **9.811 / 9.482** | **1.0897×（8/8）** / 1.0877× | **-0.677 s（8/8）** | **-7.839 s**（95.12 → 86.64） |
| Linux 启动 | 全样本 wall / 全大页 wall（秒） | 13.053 / 12.190 | 12.015 / 11.758 | **12.223 / 11.989** | **1.0406×（5/8）** / 1.0329× | **-0.299 s（6/8）** | **-10.216 s**（123.15 → 114.09） |

[B1 全部样本](../../build/route-b1-accumulate-bank-20261201/samples.csv) · [B1 统计汇总](../../build/route-b1-accumulate-bank-20261201/timing-summary.json) · [B1 构建与计数器对拍](../../build/route-b1-accumulate-bank-20261201/b1-build-summary.json)

### 2. 第二阶段（B2）：`B1S → B2B → B2BD` 三臂对照（72 样本，24/24 组 100% 大页）

- `B1S`：第一阶段胜出基线（同 ELF 复测作为同组锚点）。
- `B2B`：`B1S` + `BloomFilter` 64×64 位字门控与增量 `validCnt`（`seed=2`，`31,680` 个入 bank 寄存器）。
- `B2BD`：`B2B` + `DecodeChannels` 15 位 `mayBeVec` 输入门控（`seed=0`，**`32,366 / 32,598` [99.29%]** 个入 bank 寄存器）。

| 负载 | `B1S` wall / Host（秒） | `B2B` wall / Host（秒） | `B2BD` wall / Host（秒） | `B1S / B2B`（胜组） | `B1S / B2BD`（胜组） | `B2B / B2BD`（胜组） | `B1S → B2BD` 配对 Δwall |
|---|---:|---:|---:|---:|---:|---:|---:|
| CoreMark | 10.161 / 10.070 | 9.120 / 9.024 | **8.983 / 8.887** | 1.1170×（8/8） | **1.1339×（8/8）** | **1.0127×（7/8）** | **-1.189 s** |
| MicroBench | 9.461 / 9.366 | 8.615 / 8.514 | **8.320 / 8.226** | 1.1093×（8/8） | **1.1398×（8/8）** | **1.0453×（7/8）** | **-1.162 s** |
| Linux 启动 | 11.661 / 11.568 | 10.269 / 10.177 | **10.263 / 10.171** | 1.1430×（8/8） | **1.1395×（8/8）** | 0.9983×（3/8） | **-1.445 s** |

`B2BD` 最佳单次外部 walltime（及内部 Host 时间）已达：CoreMark **8.910 s（8.815 s，11.34 kHz）**、MicroBench **8.093 s（8.000 s，12.50 kHz）**、Linux **10.036 s（9.947 s，10.05 kHz）**。[B2 全部样本](../../build/route-b2-chisel-gating-20261201/samples.csv) · [B2 统计汇总](../../build/route-b2-chisel-gating-20261201/timing-summary.json) · [B2 构建与计数器对拍](../../build/route-b2-chisel-gating-20261201/b2-build-summary.json)

### 3. 跨轮次累计演进（从路线 A 前基线到 `B2BD`）

| 100,000 周期负载 | 全 RTL（ROB+Dispatch RTL） | 初始稀疏 ROB | 路线 A 胜出 `Arm B`（全大页） | 路线 B 第一步 `B1S` | 路线 B 最终 `B2BD` | 路线 B 净提升（`Arm B → B2BD`） | 相对全 RTL 总加速 |
|---|---:|---:|---:|---:|---:|---:|---:|
| CoreMark | 12.526 s | 11.074 s | 10.979 s | 10.161 s | **8.983 s** | **1.222×（-1.996 s）** | **1.394×** |
| MicroBench | 11.444 s | 10.330 s | 10.314 s | 9.461 s | **8.320 s** | **1.240×（-1.994 s）** | **1.375×** |
| Linux 启动 | 14.155 s | 12.362 s | 12.190 s | 11.661 s | **10.263 s** | **1.188×（-1.927 s）** | **1.379×** |

---

## 二、机制拆解：总算力（`sum_32_eval`）、最慢单核（`max_worker_eval`）与屏障余量（`barrier_slack`）

在每个样本中，`part_eval` 严格等于 `max_worker_eval + barrier_slack`（其中 `barrier_slack` 度量 200,000 个半步屏障中“逐半步最慢分区轮换 + 线程同步”带来的超出单一最慢累计核的等待时间）。

| 负载 | 阶段对照 | Δ`part_eval`（秒） | Δ`max_worker_eval`（秒） | Δ`barrier_slack`（秒） | Δ`global_update`（秒） | Δ32 核 `eval` 之和（秒） |
|---|---|---:|---:|---:|---:|---:|
| CoreMark | `B0 → B1S` | -0.403 | -0.949 | +0.408 | +0.008 | -8.145 |
| CoreMark | `B1S → B2B` | -1.028 | -0.667 | -0.371 | -0.021 | -1.245 |
| CoreMark | `B2B → B2BD` | -0.185 | +0.386 | **-0.529** | +0.048 | **-3.344** |
| CoreMark | **`B1S → B2BD` 合计** | **-1.208** | **-0.290** | **-0.931** | +0.013 | **-4.588** |
| MicroBench | `B0 → B1S` | -0.657 | -0.583 | -0.089 | -0.025 | -7.839 |
| MicroBench | `B1S → B2B` | -0.859 | -0.922 | +0.070 | -0.035 | -1.333 |
| MicroBench | `B2B → B2BD` | **-0.459** | +0.196 | **-0.626** | +0.049 | **-3.400** |
| MicroBench | **`B1S → B2BD` 合计** | **-1.188** | **-0.717** | **-0.438** | +0.018 | **-4.608** |
| Linux 启动 | `B0 → B1S` | -0.296 | -0.936 | +0.651 | -0.044 | -10.216 |
| Linux 启动 | `B1S → B2B` | -1.408 | -1.201 | -0.087 | -0.018 | -1.001 |
| Linux 启动 | `B2B → B2BD` | **-0.133** | +0.691 | **-0.814** | +0.079 | **-4.668** |
| Linux 启动 | **`B1S → B2BD` 合计** | **-1.513** | **-0.562** | **-0.927** | +0.065 | **-5.500** |

### 三层关键因果链

1. **为什么 B1（`skip_accumulate_sinks=1` + `accumulate_bank=1`）同时缩减了代码体积、跨核流量与全核总耗时？**
   - 路线 A 拆分 `35,064` 条独立打印后，默认 `CombLanePackPass` 仍把同条件下的多条 64 位性能计数器打包成宽寄存器，形成两重阻碍：① `1,094` 处跨模块计数器因共享打包写根被捆绑进同一 ASC（`323,114` vs 解耦后 `324,208` 个 ASC）；② 分区内的宽打包寄存器无法被 `AccumulateSinkPass` 识别为独立单自增叶子状态机（`B0` 入 bank 数为 `0`）。
   - 开启 `skipAccumulateSinks=1` 后，分图 `km1` 从 `31,017,115` 降至 `27,756,334`（`-10.5%`），跨区 64 位边界总槽数从 `47,665` 降至 `42,385`（`-11.1%`）；再启用逐分区 `AccumulateSinkPass(Mode::Bank)` 后，**`32,070` 个计数器被替换为紧凑表驱动累加并在单图 `DeadCodeElimPass` 中消去死写锥**，最终 `emu` 的 `.text` 段直接从 **`107.90 MB` 缩至 `98.29 MB`（`-9.61 MB` / `-8.91%`）**，32 核累计 `eval` 减少 **`7.84–10.22 秒`**。
   - 但 `B1N` 与 `B1S` 对照揭示：当普通分区的计数器负担被削掉后，未改写的 `BloomFilter` 与 `VectorDecodeChannel` 成为刚性天花板，`B1S` 的 `barrier_slack` 反而升至 `2.96–3.36 秒`，单靠缩减背景工作已无法继续压低屏障高度。

2. **为什么 B2-1（`BloomFilter` 字门控 + 增量 `validCnt`）仅减少约 `1.0–1.3 秒` 全核总算力，却使 `part_eval` 暴跌 `0.86–1.41 秒`？**
   - 实体 IR 统计显示，`BloomFilter.sv` 在 `B0` 中占 `113,958` 个操作（`B1S` 中占 `65,194` 个操作，独占 `P24` 的大量六轴容量预算），且其 `XSPerfHistogram("valid_nums", PopCount(data), true.B, ...)` 与断言 `PopCount(data ^ data_next)` 在**每个时钟沿无条件求值两棵 4,096 输入加法树**。
   - 改写为 `64 × 64-bit` 字门控数组与增量 `validCnt` 后，`BloomFilter.sv` 在 `B2B` / `B2BD` 中的实体 IR 操作骤降至 **`931` 个（相对 `B0` 减少 `-99.18%`，相对 `B1S` 减少 `-98.57%`）**。这不仅直接省去每拍无条件 `PopCount` 的约 `1.0–1.3 秒` CPU 时间，还**释放了整整一个分区的六轴静态容量**（全图实体操作 `6,369,064 → 6,220,635`，`km1` 降至 `27,063,589`，最大单核接收槽从 `5,071` 降至 `4,199`），使求解器得以拆散原本在 `B1S P15/P16` 中堆积的重载锥，令 `max_worker_eval` 在三个负载上直接下降 **`0.667、0.922、1.201 秒`**。

3. **为什么 B2-2（`DecodeChannels` 15 位 `mayBeVec` 输入门控）专门击穿了 `barrier_slack`？**
   - 在 `B2B` 中，`VectorDecodeChannel.sv` 仍有 `164,339` 个操作（例如 `B2B P14` 含 `62,061` 个操作，Linux 下耗时 `5.431 s`）。由于 `in.mops(i).bits.info.rawInst` 在标量流水线每个取指/译码周期都会变化，8 路宽向量译码器在纯标量负载下每拍被虚假唤醒，与标量/访存分区在奇偶或不同阶段交替成为半步最慢核，维持了高达 `2.86–3.10 秒` 的 `barrier_slack`。
   - `B2BD` 在 `DecodeChannels` 入口插入 15 位精确候选掩码后，非向量周期 `vectorDecodeChannels(i).in` 恒保持全 `0`，Wolvrix 输入脏位追踪直接跳过下游 `159,596` 个向量译码操作。实测 `B2B → B2BD` 的 **32 核累计 `eval` 再降 `3.34、3.40、4.67 秒`**，而 **`barrier_slack` 在三个负载上大幅回落 `0.529、0.626、0.814 秒`（从 `2.86–3.10 s` 统一收窄至 `2.31–2.36 s`）**。
   - Linux 下 `B2BD` 与 `B2B` 墙钟持平（`10.263 s` vs `10.269 s`）的原因同样清晰：静态分图器按静态操作数平衡（不知晓向量译码器运行时已休眠），`seed=0` 将活跃标量模块 `Ftq.sv`（`P08`）与 `Sbuffer/IssueQueue/IntFile`（`P20`）切得略重（`max_worker_eval` `+0.691 s`），加上跨区更新 `+0.079 s`，恰好抵消了 `barrier_slack` 缩减 `-0.814 s` 带来的 `-0.133 s` `part_eval` 净收益；而在 CoreMark 与 MicroBench 上，`part_eval` 净减 `-0.185 s` 与 `-0.459 s`，整机均稳定胜出（各 `7/8` 组）。

---

## 三、结构规模与剩余瓶颈画像（`B2BD`）

### 1. 四臂静态规模与二进制体积对比

| 臂 | 选定 seed | `km1` | 实体 IR 操作总数 | 边界合成操作数 | `BloomFilter.sv` 操作 | `VectorDecodeChannel.sv` 操作 | 物理包数 / 64 位总槽数 | 入 Bank 计数器数 | `emu` `.text` 字节数 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `B0` | 3 | 31,017,115 | 6,523,014 | 238,644 | 113,958 | 166,834 | 2,547 / 47,665 | 0 | 107,900,082 |
| `B1S` | 0 | 27,756,334 | 6,369,064 | 222,801 | 65,194 | 195,318 | 2,329 / 42,385 | 32,070 | 98,288,818 |
| `B2B` | 2 | 27,063,589 | 6,220,635 | 217,437 | **931** | 164,339 | 2,200 / 40,999 | 31,680 | 96,896,434 |
| `B2BD` | 0 | **26,995,299** | **6,215,219** | **209,995** | **931** | 159,596（门控休眠） | **2,198 / 38,983** | **32,366** | **96,564,770** |

[四臂结构、传输与 `.text` 详表](../../build/route-b2-chisel-gating-20261201/post-b2-diagnostics.json)

### 2. `B2BD` 当前最慢的 6 个分区及主要 RTL 组成

| 分区 | CoreMark `eval` | MicroBench `eval` | Linux `eval` | 实体操作数 | 分区内前四大 RTL 模块（实体操作数） |
|---|---:|---:|---:|---:|---|
| `P20` | 4.897 s | 4.217 s | **6.284 s** | 240,822 | `IssueQueueFaluFmulFdiv_1.sv`（26,116）、`Sbuffer.sv`（16,434）、`array_256x88.sv`（15,266）、`ForwardModule.sv`（14,055） |
| `P08` | **5.177 s** | 4.411 s | 6.244 s | 163,255 | `Ftq.sv`（62,547）、`BlockCipherModule.sv`（5,267）、`VectorDecodeChannel.sv`（3,639）、`IntRegFile.sv`（3,564） |
| `P24` | 4.901 s | **4.523 s** | 5.956 s | 207,028 | `BusyTable.sv`（28,842）、`VectorDecodeChannel.sv`（16,232）、`LoadQueueRAW.sv`（14,161）、`SSIT.sv`（12,639） |
| `P31` | 4.501 s | 4.090 s | 5.250 s | 220,475 | `MSHR.sv`（35,563）、`LogPerfEndpoint.sv`（27,307，已入 bank 2,484）、`PrefetchController.sv`（14,396）、`OthersEntry_72.sv`（13,557） |
| `P30` | 4.318 s | 3.857 s | 5.081 s | 208,700 | `LogPerfEndpoint.sv`（43,881，已入 bank 3,829）、`MSHR.sv`（16,093）、`EntriesAluDivBrhNjmp.sv`（15,284）、`EntriesAluI2fBrhNjmp.sv`（14,920） |
| `P23` | 3.606 s | 3.433 s | 4.627 s | 196,595 | `VectorDecodeChannel.sv`（55,514，门控后已降至第 6 位）、`OthersEntry_72.sv`（12,231）、`UopSelectModule`（10,186）、`BufferSelectModule`（9,357） |

**全局诊断结论**：
- 经过 B1 与 B2，全芯片三大“非架构或空转仿真税”（3.26 万个标量累加计数器、4,096 位展开 `BloomFilter`、标量周期空转的 8 路宽向量译码器）已被全部清除。
- 当前位于顶部的 `P20`（`Sbuffer` / `ForwardModule` / `IntFile`）、`P08`（64 项 `Ftq` 队列）、`P24`（`BusyTable` / `LoadQueueRAW` / `SSIT`）全部是**每拍真实高频翻转的核心标量取指、记分牌与访存转发结构**，且前五大分区的耗时已高度收敛在 `4.3–5.2 s`（CoreMark）、`3.9–4.5 s`（MicroBench）、`5.1–6.3 s`（Linux）的窄带内，不再存在单一离群热点模块。
- 继续做局部 Chisel 改写的边际收益已显著收敛。若后续还要进一步深挖，最具全局潜力的方向不再是单模块手工改写，而是**在分图阶段引入基于真实轨迹翻转率（activity-weighted compute）的顶点权重**：目前静态分图器视 `P08`（`163k` 静态操作，但含高翻转 `Ftq.sv`，实测 `6.24 s`）与冷门向量发射队列分区（`200k` 静态操作，实测仅 `1.5–2.5 s`）为近似等重，使得 `B2BD` 的 32 核求值占用率 `sum_32_eval / (32 × part_eval)` 约为 `36.0%–38.1%`。若用轻量预剖析的活动度修正六轴算力权重，将高活跃标量锥分散、冷门向量/浮点锥合并，无需新增 CModel 即可同时再压低 `max_worker_eval` 与 `barrier_slack`。

---

## 四、严格等价性与回归验证汇总

1. **硬件模块独立 C++ Miter 对拍（0 差异）**：
   - `BloomFilter` Miter：新旧 RTL 经同一 Wolvrix 管线编译对拍 **`1,008,196` 拍**（含 `0 → 4096 → 0` 满扫、同址 `set+clr` 冲突优先级、同字异位并发 `set+clr`、3 路 `bypass` 同拍读写及 100 万拍随机激励），`io_resp_0..2` 与 `valid_nums` 逐拍 **0 差异**。
   - `DecodeChannels` Miter：新旧 RTL 对拍 **`250,004` 拍（共 `2,000,032` 条 mop 通道样本）**，覆盖 RVV、Zvbb、Zvknha、Zacas（`amocas`）、`vsetvli`、标量整数/浮点/AMO/RVC、下游反压、重定向冲刷与全随机 32 位非法指令编码，所有有效输出与握手信号逐拍 **0 差异**（门控成功拦截了 `244,747` 拍无消费的内部翻转）。[RTL 差异与 Miter 证明](../../build/route-b2-chisel-gating-20261201/b2-rtl-proof-summary.json)
2. **全芯片 `35,064` 条性能计数器导出一致性（0 缺失 / 0 多余）**：
   - `B1N`、`B1S`、`B2B`、`B2BD` 在 CoreMark 第 100,000 拍触发 `perfCtrl_dump` 时，单线程 `serial` 与 32 线程 `atomic32` 两种模式导出的 `(time, moduleTag, counterName, value)` 多重集（`35,064` 条总记录、`8,512` 条非零记录）与路线 A `Arm B` 黄金基线 **100% 逐项一致**。
3. **全芯片架构轨迹与 RVV 端到端实测一致性**：
   - `B1N`、`B1S`、`B2B`、`B2BD` 在 `node030` 上运行 CoreMark（提交 `250,838` 条）、MicroBench（`138,514` 条）、Linux（`432,827` 条）生成的各 `99,999` 条 DiffTest 轨迹与冻结参考轨迹 **100% 逐字节一致**。
   - 另构造裸机 `RV64GCBV` 端到端自检测试（开启 `mstatus.VS/FS`，执行 `vsetvli`、`vle64.v`、`vadd.vv`、`vsll.vi`、`vxor.vi`、`vse64.v`、`vle32.v`、`vadd.vi`、`vsub.vv`、`vse32.v`、`fld`、`fmadd.d`、`fsd`、`amoadd.d`、`amoswap.d` 与 RVC 压缩指令），`B0`、`B1S`、`B2BD` 在 32 线程实时 NEMU `--diff` 下全部于同一 `pc = 0x800000ca`、`instrCnt = 58` 命中 `HIT GOOD TRAP` 且 0 报错。[端到端 RVV 验证记录](../../build/route-b2-chisel-gating-20261201/post-b2-diagnostics.json)
4. **工程测试与补丁归档**：
   - Wolvrix 新增 `runAccumulateBankCase` 3 分区端到端单测，相关 CTest（`emit-grhsim-repcut-package`、`emit-grhsim-accumulate-bank`、`transform-accumulate-sink`、`transform-dead-code-elim`）及 `scripts/test_grhsim32.py`（25/25）全部通过。
   - 独立补丁已归档至 `build/route-b2-chisel-gating-20261201/patches/`（`wolvrix-accumulate-bank.patch`、`grhsim32-accumulate-bank.patch`、`xiangshan-bloom-vecdecode.patch`）。
