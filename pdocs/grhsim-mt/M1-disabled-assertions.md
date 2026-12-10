# M1 停用的仿真断言

M7 接回新后端时，可按下表恢复测试。M1-B2 登记 364 条，M1-B3 另登记 7 处仿真观察。M1-B2 的文件及行号以 Wolvrix 提交 `b2fdb5e8` 为准，例如 `git -C wolvrix show b2fdb5e8:tests/ingest/test_firrtl_comb.cpp`。每行标明断言的位置、原测试名、预期行为和输入。对由同一个断言模板执行的阶段、参数或端口，在对应行列出各变体。组合条件按原断言保留在同一行。内联 fixture 位于原测试函数中，FIRRTL 数据文件相对于 `tests/ingest/data/firrtl/`，变换数据文件相对于 `tests/transform/data/`。

执行检查包括普通 GRH 的测试解释器、共享 GrhSIM oracle，以及 C++ 发射后生成的驱动和退出检查。旧发射夹具 `tests/ingest/firrtl_emit_fixture.hpp` 先转换、分区、生成模型和驱动，由外层 Makefile 执行生成的 `run.mk`。下表同时记录随旧后端转换移除的验收检查。摄入、结构、语义树、源身份、JSON 和通用 pass 的独立断言仍在各测试中。

## FIRRTL 摄入与混合摄入

| 文件及原行号 | 测试 | 停用的行为检查 | Fixture |
| --- | --- | --- | --- |
| `tests/ingest/test_firrtl_comb.cpp:19` | `test / basicDriver` | 编译后穷举输入，`y=(a&b)+(sel?3:2)`，重复初始化三次 | `comb/basic.fir`，Simplify 与 JSON 往返后 |
| `tests/ingest/test_firrtl_comb.cpp:20` | `test / basicDriver` | 编译后的 `local=2*(a&b)` | `comb/basic.fir` |
| `tests/ingest/test_firrtl_comb.cpp:21` | `test / basicDriver` | 编译后的别名输出等于 `a`，常量输出为 42 | `comb/basic.fir` |
| `tests/ingest/test_firrtl_comb.cpp:53` | `checkAggregate`（移除函数） | 普通 GRH 解释器逐端口比较组合数组写入优先级、越界、聚合选择与打包、相等比较、单元素及静态和动态读取 | `comb/aggregate.fir`，原图、JSON 恢复、旧转换后 |
| `tests/ingest/test_firrtl_comb.cpp:54` | `checkAggregate` | 共享 oracle 对同一组端口和独立预期逐项校验 | `comb/aggregate.fir`，原图、JSON 恢复、旧转换后 |
| `tests/ingest/test_firrtl_comb.cpp:67` | `test / signedDriver` | 有符号加法保留低 6 位 | `comb/signed.fir` |
| `tests/ingest/test_firrtl_comb.cpp:68` | `test / signedDriver` | 有符号乘法保留低 8 位 | `comb/signed.fir` |
| `tests/ingest/test_firrtl_comb.cpp:69` | `test / signedDriver` | 有符号商保留低 6 位，输入覆盖两操作数全取值，除零输出 0 | `comb/signed.fir` |
| `tests/ingest/test_firrtl_comb.cpp:70` | `test / signedDriver` | 有符号余数保留低 3 位，除零输出 0 | `comb/signed.fir` |
| `tests/ingest/test_firrtl_comb.cpp:71` | `test / signedDriver` | 有符号小于比较与 5 位异或 | `comb/signed.fir` |
| `tests/ingest/test_firrtl_comb.cpp:72` | `test / signedDriver` | 动态左移低 8 位等于有符号值乘二的幂 | `comb/signed.fir` |
| `tests/ingest/test_firrtl_comb.cpp:75` | `test / signedDriver` | 负数算术右移向负无穷取整并保留低 5 位 | `comb/signed.fir` |
| `tests/ingest/test_firrtl_comb.cpp:76` | `test / signedDriver` | 取负保留低 6 位 | `comb/signed.fir` |
| `tests/ingest/test_firrtl_comb.cpp:161` | `symbolLookupSemantics`（移除函数） | 重复引用超出短字符串存储的符号时，`first.y` 始终为 255 | `comb/parallel_symbols.fir` |
| `tests/ingest/test_firrtl_comb.cpp:163` | `symbolLookupSemantics` | 同名声明与驱动限定在各模块，`second.y` 透传输入 | `comb/parallel_symbols.fir` |
| `tests/ingest/test_firrtl_comb.cpp:298` | `test` | 原始 GRH 的末次连接与节点引用，`y=(a&b)+(sel?3:2)` | `comb/basic.fir` |
| `tests/ingest/test_firrtl_comb.cpp:299` | `test` | 节点内部表达式 `local=2*(a&b)` | `comb/basic.fir`，原始 GRH |
| `tests/ingest/test_firrtl_comb.cpp:333` | `test` | 聚合图成功进入旧后端的 `converted` 阶段 | `comb/aggregate.fir`，JSON 恢复图 |
| `tests/ingest/test_firrtl_comb.cpp:335` | `test` | 转换保持 `grh.combArrayUpdate` 操作 ID 和顺序 | `comb/aggregate.fir`，JSON 恢复图 |
| `tests/ingest/test_firrtl_state.cpp:27` | `compare`（移除函数） | 每次求值 FIRRTL 与 SV 的所有输出一致，覆盖原图、JSON 往返、Simplify 后 | `state/{rename,priority}.{fir,sv}`，`state/workload.hpp` 的两组 trace |
| `tests/ingest/test_firrtl_state.cpp:30` | `compare` | 每个输出还要符合独立 scoreboard | 同上 |
| `tests/ingest/test_firrtl_state.cpp:75` | `constantStateIndexBounds` | 静态和混合索引的旧状态读取、越界读取为零、越界写入无效，原图和 JSON 恢复图都校验 | 内联 `constant-state-index-bounds.fir` |
| `tests/ingest/test_firrtl_state.cpp:124` | `typesAndPolicies` | 外层声明条件为假时仍执行合法寄存器写入，`r=9` | 内联 `state-scoped.fir` |
| `tests/ingest/test_firrtl_state.cpp:130` | `typesAndPolicies` | 用自身作同步复位值时采样旧状态 5 | 内联 `state-self-reset.fir` |
| `tests/ingest/test_firrtl_state.cpp:143` | `typesAndPolicies` | 写入 `SInt<3>` 的位型 7 时符号扩展至 6 位全 1 | 内联 `state-signed.fir` |
| `tests/ingest/test_firrtl_state.cpp:162` | `typesAndPolicies` | 无效写覆盖先前的 7，旧二态 oracle 投影为 0，摄入分别使用 Unknown 和 Zero 策略 | 内联 `state-invalid.fir` |
| `tests/ingest/test_firrtl_state.cpp:182` | `typesAndPolicies` | 常量线网聚合复位不等时钟边沿，立即输出 `0x0b07` | 内联 `state-constant-wire-reset.fir` |
| `tests/ingest/test_firrtl_state.cpp:203` | `typesAndPolicies` | 异步复位前先写入已知数据 `0x0b07` | 内联 `state-invalid-wire-reset.fir`（Unknown） |
| `tests/ingest/test_firrtl_state.cpp:206` | `typesAndPolicies` | 异步置复位，聚合的 valid 字段为 0，data 保持未知 | 同上 |
| `tests/ingest/test_firrtl_state.cpp:227` | `typesAndPolicies` | 常量字段复位前在时钟沿写入运行时数据 99 | 内联 `state-constant-field-reset.fir` |
| `tests/ingest/test_firrtl_state.cpp:229` | `typesAndPolicies` | 同一 bundle 或数组其他字段的动态输入不干扰常量异步复位值 7 | 同上 |
| `tests/ingest/test_firrtl_state.cpp:249` | `test / driver` | 编译的重命名表逐求值比较全表与索引输出，检查初始化、复制、同地址写优先级及读回 | `state/rename.{fir,sv}` 与 `state/workload.hpp::renameTrace`，FIRRTL 和 SV 分别运行三次 |
| `tests/ingest/test_firrtl_state.cpp:265–266` | `test / driver` | 编译模型的同步和异步复位、下一状态及聚合结果符合优先级 scoreboard | `state/priority.{fir,sv}` 与 `state/workload.hpp::priorityTrace`，两模型各三次 |
| `tests/ingest/test_firrtl_memory.cpp:29` | `aggregateAndClocks` | 对 scoreboard 的每个预期端口比较按宽度掩码的位型，覆盖聚合掩码、独立读写时钟和 CHIRRTL 端口 | `memory/{masked,multi-clock,chirrtl}.fir` 与 `memory/workload.hpp::{maskTrace,multiClockTrace,chirrtlTrace}` |
| `tests/ingest/test_firrtl_memory.cpp:47`（第一项） | `aggregateAndClocks` | 编译模型中两个 4 位数组元素的掩码更新和打包顺序 | `memory/masked.fir` 与 `maskTrace`，三次初始化 |
| `tests/ingest/test_firrtl_memory.cpp:47`（第二项） | `aggregateAndClocks` | 编译模型中带符号 5 位字段的掩码更新 | 同上 |
| `tests/ingest/test_firrtl_memory.cpp:48` | `aggregateAndClocks` | 编译模型输出 `y` 符合双时钟及 CHIRRTL scoreboard | `memory/{multi-clock,chirrtl}.fir` 与各自 trace，三次初始化 |
| `tests/ingest/test_firrtl_memory.cpp:84` | `matrix` | 深度 3 的存储器在共享、独立和别名读写时钟下按读写延迟、碰撞策略、掩码及地址返回预期值 | 生成的 `matrix-*`、`independent-*`、`alias-*`，`memory/workload.hpp::{standardTrace,independentTrace}`，调用矩阵见原 414–418 行 |
| `tests/ingest/test_firrtl_memory.cpp:93` | `matrix` | 编译模型复跑同一延迟和碰撞矩阵，与同一 scoreboard 比较，初始化三次 | 同上 |
| `tests/ingest/test_firrtl_memory.cpp:129` | `standard` | 地址 2 写入 53，延迟写与延迟读完成后返回 53 | 内联 `memory-standard.fir` |
| `tests/ingest/test_firrtl_memory.cpp:132` | `standard` | 编译模型在三次初始化后复现延迟写与读 | 同上 |
| `tests/ingest/test_firrtl_memory.cpp:190` | `fourState` | 四态存储器两阶段地址延迟后的读值为 91 | 内联 `memory-four-state.fir` |
| `tests/ingest/test_firrtl_memory.cpp:192` | `fourState` | `undefined` 策略在地址碰撞时采用写入的新值 37 | 同上 |
| `tests/ingest/test_firrtl_memory.cpp:193` | `fourState` | 地址延迟读观察到已提交的 37 | 同上 |
| `tests/ingest/test_firrtl_memory.cpp:194` | `fourState` | 后续读不改变写入值 37 | 同上 |
| `tests/ingest/test_firrtl_memory.cpp:196` | `fourState` | 禁用读在 `undefined` 策略下仍返回 37 | 同上 |
| `tests/ingest/test_firrtl_memory.cpp:225` | `depthOne` | 深度一、零位地址读写端口写入并读出 93 | 内联 `memory-depth-one.fir` |
| `tests/ingest/test_firrtl_memory.cpp:227` | `depthOne` | 掩码为零时写 17，保留旧值 93 | 同上 |
| `tests/ingest/test_firrtl_memory.cpp:230`（第一项） | `depthOne` | 编译模型写入后读取 93 | 同上 |
| `tests/ingest/test_firrtl_memory.cpp:230`（第二项） | `depthOne` | 编译模型掩码为零后读取仍为 93 | 同上 |
| `tests/ingest/test_firrtl_memory.cpp:267` | `chirrtlDepthOne` | 静态和动态地址两种深度一 CHIRRTL 端口都能写 93、禁用时保持、再写 17 | 内联 `memory-chirrtl-one-{dynamic,fixed}.fir` |
| `tests/ingest/test_firrtl_memory.cpp:300` | `bundleRdwr` | 每个 bundle 字段受独立写条件控制，共享读写端口与独立读端口返回预期值 | 内联 `memory-bundle-rdwr.fir`、`memory/workload.hpp::bundleRdwrTrace` |
| `tests/ingest/test_firrtl_memory.cpp:307` | `bundleRdwr` | 编译模型三次复跑同一 scoreboard，检查 `pa,pb,qa,qb` | 同上 |
| `tests/ingest/test_firrtl_memory.cpp:356` | `partialArrayPort` | 局部数组 mport 写入保留形状、掩码和未写元素，输出依次 `0xc3,0xc5,0xc5` | 内联 `memory-partial-array-port.fir` |
| `tests/ingest/test_firrtl_memory.cpp:363` | `partialArrayPort` | 编译模型按低位元素在前重组输出，复现同一局部写轨迹 | 同上 |
| `tests/ingest/test_firrtl_memory.cpp:393` | `synchronousLaneRdwr` | 同步读写切换、动态 lane 写、越界 lane 保持、切行和返回原行时两读口内容正确 | 内联 `memory-synchronous-lane-rdwr.fir`，原 397–402 行的六步 |
| `tests/ingest/test_firrtl_memory.cpp:436` | `test` | cmem 地址 2 上升沿写入 53 后可同址读回 | 内联 `memory-cmem.fir` |
| `tests/ingest/test_firrtl_memory.cpp:441` | `test` | 编译模型三次初始化后都能同址写读 53 | 同上 |
| `tests/ingest/test_firrtl_effects.cpp:143` | `probes` | 聚合 Probe 的 define 不受条件 en 限制，输出打包值 `0x41ba` | 内联 `probe-aggregate.fir` |
| `tests/ingest/test_firrtl_effects.cpp:146` | `probes` | 编译模型的聚合读值和两个索引探针均正确 | 同上 |
| `tests/ingest/test_firrtl_effects.cpp:188` | `layers` | 启用 `Verification.Assert` 后，单个上升沿打印一次 `layer:42\n`，探针为 42 | 内联 `effects-layers.fir` |
| `tests/ingest/test_firrtl_effects.cpp:242` | `ordered` | 无时钟上升沿时，改变数据和使能不得产生打印 | `effects/ordered.fir` |
| `tests/ingest/test_firrtl_effects.cpp:248` | `ordered` | 三次初始化分别验证事件采样、格式化、顺序、次数和文字转义，逐字对拍原 247 行四行输出 | `effects/ordered.fir` |
| `tests/ingest/test_firrtl_effects.cpp:291` | `terminal` | 终止退出码，`stop=7`、`stop-negative=255`、其余四例为 1 | 内联 `stop`、`stop-negative`、`assert`、`assume`、`intrinsic`、`intrinsic-args` |
| `tests/ingest/test_firrtl_effects.cpp:292`（stdout） | `terminal` | 六例仅打印终止前的 `before\n` | 同上 |
| `tests/ingest/test_firrtl_effects.cpp:292`（stderr） | `terminal` | 两种 stop 无错误输出，assert/assume 格式化数据 9，两个 intrinsic 分别报告 `intrinsic bad` 与 `intrinsic bad 42 0x2a`，都有 `[fatal]` 前缀 | 同上 |
| `tests/ingest/test_firrtl_target.cpp:36` | `test / queueTrace` | 普通 GRH oracle 对冻结队列的有效位、握手和数据逐端口比较 | 冻结 XiangShan FIRRTL 的 `Queue2_TLBundleA`，`memory/target_workload.hpp::queueTrace` |
| `tests/ingest/test_firrtl_target.cpp:43` | `test / queue`、`queue-capacity1` | 编译模型用默认分区和最大每超节点 1 项两套设置复跑队列 scoreboard，各三次初始化 | 同上 |
| `tests/ingest/test_firrtl_target.cpp:64` | `test / sram` | 编译的 138 位 SRAM 读值匹配两个 69 位掩码区段的 scoreboard | 冻结 `sram_array_1p128x138m69s1h0l1b_icache_meta`，`memory/target_workload.hpp::sramTrace` |
| `tests/ingest/test_firrtl_target.cpp:76` | `test / jtagTrace` | 合法 JTAG 请求不会触发断言 | 冻结 `JtagBypassChain`，`memory/target_workload.hpp::jtagTrace` |
| `tests/ingest/test_firrtl_target.cpp:78` | `test / jtagTrace` | 合法 JTAG 请求的逐端口输出符合 scoreboard | 同上 |
| `tests/ingest/test_firrtl_target.cpp:83` | `test / jtag` | 编译模型复现合法 JTAG 逐端口输出 | 同上 |
| `tests/ingest/test_firrtl_target.cpp:87`（退出码） | `test / jtag-failure` | capture 与 shift 同时为 1 时，失败退出码为 1 | 冻结 `JtagBypassChain`，驱动的 `fail` 路径 |
| `tests/ingest/test_firrtl_target.cpp:87`（stdout） | `test / jtag-failure` | 非法组合触发断言时 stdout 为空 | 同上 |
| `tests/ingest/test_firrtl_target.cpp:87`（stderr） | `test / jtag-failure` | 非法组合报 `[fatal] Assertion failed at JtagShifter.scala:72`，末尾两个换行 | 同上 |
| `tests/ingest/test_firrtl_target.cpp:109`（第一项） | `test / clockgate` | 低相位输出时钟恒为 0 | 冻结 `MbistClockGateCell` 及绑定 SV，128 组控制值 |
| `tests/ingest/test_firrtl_target.cpp:109`（第二项） | `test / clockgate` | 高相位输出取锁存使能，覆盖 DFT、MBIST、普通使能的选择 | 同上 |
| `tests/ingest/test_firrtl_target.cpp:111`（第一项） | `test / clockgate` | 高相位翻转使能和测试请求，输出仍保留已锁存值 | 同上 |
| `tests/ingest/test_firrtl_target.cpp:111`（第二项） | `test / clockgate` | 再次下降到低相位，输出回到 0 | 同上 |
| `tests/ingest/test_firrtl_array_update.cpp:80` | `mixedRanksAndFinalConnectivity` | 行级、元素级和整数组写入按顺序覆盖，越界写无效 | 内联 `array-update-mixed-ranks.fir`，原图和 JSON 恢复图 |
| `tests/ingest/test_firrtl_array_update.cpp:81` | `mixedRanksAndFinalConnectivity` | 文本中较早对线网的读取观察最终连接的 lane 0 | 同上 |
| `tests/ingest/test_firrtl_array_update.cpp:84` | `mixedRanksAndFinalConnectivity` | 共享 oracle 同样验证 `out` 与 `first` 的独立预期 | 同上 |
| `tests/ingest/test_firrtl_array_update.cpp:133` | `wideIndexAndSingleBatch` | 整数组后写覆盖已有动态更新，输出为 `0x43` | 内联 `array-update-whole-overwrite.fir` |
| `tests/ingest/test_firrtl_array_update.cpp:176` | `chirrtlLaneWriters` | 两个不同 lane 同时写，读回 `0x07b` | 内联 `array-update-mport-lane.fir` |
| `tests/ingest/test_firrtl_array_update.cpp:177` | `chirrtlLaneWriters` | 同一 lane 冲突时后写优先 | 同上 |
| `tests/ingest/test_firrtl_array_update.cpp:178` | `chirrtlLaneWriters` | 动态 lane 写 lane 2，读回 `0x67b` | 同上 |
| `tests/ingest/test_firrtl_array_update.cpp:179` | `chirrtlLaneWriters` | lane 3 越界，无写入 | 同上 |
| `tests/ingest/test_firrtl_array_update.cpp:180` | `chirrtlLaneWriters` | 较宽的 lane 5 未截短成有效地址 | 同上 |
| `tests/ingest/test_firrtl_array_update.cpp:181` | `chirrtlLaneWriters` | 动态写选对行，行 1 返回 `0x0c0` | 同上 |
| `tests/ingest/test_firrtl_array_update.cpp:182` | `chirrtlLaneWriters` | 禁用写时行 0 仍为 `0x67b` | 同上 |
| `tests/ingest/test_firrtl_array_update.cpp:222` | `simulationConversionPreservesArrayUpdate` | pass 工厂注册旧后端转换，并可执行转换 | 内联 `array-update-conversion-{tree,plain}.fir`，两种 Node 配置 |
| `tests/ingest/test_firrtl_array_update.cpp:224` | `simulationConversionPreservesArrayUpdate` | 转换保持普通 `combArrayUpdate` 操作身份 | 同上 |
| `tests/ingest/test_firrtl_array_update.cpp:256` | `sharedOraclePreservesKnownLanesWithUnknownWrites` | 向三元素 72 位数组动态写入 X 或 Z，仅改变命中元素，越界不变，精确保留其他元素 | 内联 `array-update-unknown-neighbors.fir`，原图及 JSON 恢复，Z 变体从 GRH 替换载荷 |
| `tests/ingest/test_firrtl_array_update.cpp:348` | `rawIngestStaticProjectionsAndStateRanges` | split-static-array 前后全输出逐周期等价，含语义追踪开关两种配置 | `f30-split-projections.fir`，16 周期，每周期低高两相 |
| `tests/ingest/test_firrtl_array_update.cpp:351` | `rawIngestStaticProjectionsAndStateRanges` | 静态前缀与标量 writer 的优先级及拼行正确 | 同上 |
| `tests/ingest/test_firrtl_array_update.cpp:356` | `rawIngestStaticProjectionsAndStateRanges` | 聚合输入快照及整组、前缀、标量写入的优先级正确 | 同上 |
| `tests/ingest/test_firrtl_array_update.cpp:361` | `rawIngestStaticProjectionsAndStateRanges` | 静态源快照为 5，动态更新按命中 lane 覆盖，越界保持 `0x654` | 同上 |
| `tests/ingest/test_firrtl_semantic_tree.cpp:482` | `checkMixedArrayReadsAfterDce` | 第四次 DCE 后动态读按索引选对 lane，越界输出 0 | 内联 `mixed-array-reads.fir`，穷举 first、flip、reset 和 index |
| `tests/ingest/test_firrtl_semantic_tree.cpp:483` | `checkMixedArrayReadsAfterDce` | 同一图的静态直接读恒等于 `(first ^ flip) ∣ reset` | 同上 |
| `tests/ingest/test_firrtl_node_attributes.cpp:483` | `executionClones` | 在两个重复根带不同 GrhSIM 阶段属性时验证节点检查允许它们 | 内联 `phase` 节点及两条 `bitNot` 根。通用重复根检查保留在 `duplicateRoots` |
| `tests/ingest/test_firrtl_node_attributes.cpp:487` | `executionClones` | 带旧阶段属性与 clone 标记的节点在 JSON 往返后有两个根；通用双根往返检查保留 | 同上 |
| `tests/ingest/test_ingest_mixed.cpp:298` | `hierarchicalReset` | 从上层传播的 AsyncReset 在时钟低相独立将 `q` 复位为 7 | 内联 `hierarchical-reset.fir` |
| `tests/ingest/test_ingest_mixed.cpp:378` | `externalReset` | 异步外部实现立刻复位为 9，同步实现同时保持 99 | 内联 `external-reset.{fir,sv}` |
| `tests/ingest/test_ingest_mixed.cpp:382` | `externalReset` | 同步外部实现只在下一上升沿复位至 7 | 同上 |
| `tests/ingest/test_ingest_mixed.cpp:426` | `hierarchicalWidths` | 8 位输入经层级推断及展平后输出 `a ^ 255` | 内联 `hierarchical-widths.fir` |
| `tests/ingest/test_ingest_mixed.cpp:427` | `hierarchicalWidths` | 同一子模块另一实例接受 12 位输入，输出 `b ^ 4095` | 同上 |
| `tests/ingest/test_ingest_mixed.cpp:462` | `hierarchicalArrayDependencies` | 消除伪组合环后保留跨层级握手和数组复制，`seen=1` 且 `y=0x0707` | 内联 `hierarchical-array-dependencies.fir` |
| `tests/ingest/test_ingest_mixed.cpp:491` | `conditionalInstance` | 条件实例保持内外层守卫，输出分别为 `(a+3)&255`、10、9 | 内联 `conditional-instance.fir` |
| `tests/ingest/test_ingest_mixed.cpp:634`（第一项） | `scalarizedArrayAbi` | 单元素标量化数据端口按使能返回异或后的数据或 255 | 内联 `scalarized-abi.{fir,sv}` |
| `tests/ingest/test_ingest_mixed.cpp:634`（第二项） | `scalarizedArrayAbi` | 单元素标量化异步端口输出使能的反值 | 同上 |
| `tests/ingest/test_ingest_mixed.cpp:637`（第一项） | `scalarizedArrayAbi` | 嵌套聚合的标量端口顺序、逐字段变换和打包值匹配 `nested` | 同上 |
| `tests/ingest/test_ingest_mixed.cpp:637`（第二项） | `scalarizedArrayAbi` | 普通数组端口按低元素在前的顺序匹配 `plain` | 同上 |
| `tests/ingest/test_ingest_mixed.cpp:20` | `test / driver` | 编译模型穷举 8 位输入并输出 `((a+3)&255)^85`，覆盖 FIRRTL 层级、跨 FIRRTL 源绑定、FIRRTL/SV 双向实例化、两种分区容量、黑盒源导入方式和宏参数 | 内联 `hierarchy.fir`、`mixed.fir + actual.fir`、`mixed.{fir,sv}`（`top`、`svtop` 及 `-max-supernode-nodes=4` 变体）、`source.fir` 加 inline/path/resource 注解、`macro.{fir,sv}` 加 `constants.svh` |
| `tests/ingest/test_ingest_mixed.cpp:1034`（第一项） | `test / parameters` | 专门化的 `Add3` 输出 `(a+3)&255` | 内联 `parameters.{fir,sv}` |
| `tests/ingest/test_ingest_mixed.cpp:1034`（第二项） | `test / parameters` | 专门化的 `Add9` 输出 `(a+9)&255` | 同上 |
| `tests/ingest/test_ingest_mixed.cpp:1101`（第一项） | `test / abi` | 展平的有符号端口保留低 8 位异或结果 | 内联 `abi.{fir,sv}` |
| `tests/ingest/test_ingest_mixed.cpp:1101`（第二项） | `test / abi` | 聚合端口按 `(a<<8) ∣ b` 收发 | 同上 |
| `tests/ingest/test_ingest_mixed.cpp:1101`（第三项） | `test / abi` | 数组端口返回相同的双字节布局 | 同上 |
| `tests/ingest/test_ingest_mixed.cpp:1212`（第一项） | `test / dpi` | 绑定外部实现中的 DPI-C 每个上升沿调用一次 | 内联 `dpi.{fir,sv}` 和 C++ stub `ingest_capture` |
| `tests/ingest/test_ingest_mixed.cpp:1212`（第二项） | `test / dpi` | DPI 输出拷回产生 `((a+3)&255)^85` | 同上 |
| `tests/ingest/test_ingest_mixed.cpp:1212`（第三项） | `test / dpi` | 同一高相重复求值不会再调用 DPI-C | 同上 |

## GRH 核心与 XMR

| 文件及原行号 | 测试 | 停用的行为检查 | Fixture |
| --- | --- | --- | --- |
| `tests/grh/test_array_create.cpp:45` | `runPass`（移除辅助函数） | 两处直接调用旧转换 pass 均成功，诊断无错误 | `array_create` 宽度、符号和形状矩阵及 `fold_array` |
| `tests/grh/test_array_create.cpp:83` | `contractsAndRoundTrips` | `arrayCreate` 转换后通过 GRH verifier | 内联 `array_create`，宽 1、8、24、96，带符号或无符号，两态或四态 |
| `tests/grh/test_array_create.cpp:91` | `contractsAndRoundTrips` | 每个转换后的数组结果保留元素域及符号性 | 同上 |
| `tests/grh/test_array_create.cpp:92` | `contractsAndRoundTrips` | 转换后外轴长度与元素操作数数目一致 | 同上 |
| `tests/grh/test_array_create.cpp:94` | `contractsAndRoundTrips` | 平面、单元素和嵌套三个 `arrayCreate` 均保留 | 同上 |
| `tests/grh/test_array_create.cpp:96` | `contractsAndRoundTrips` | 转换后的图可存为 JSON | 同上 |
| `tests/grh/test_array_create.cpp:98` | `contractsAndRoundTrips` | 转换后的 JSON 恢复图通过 verifier | 同上 |
| `tests/grh/test_array_create.cpp:99` | `contractsAndRoundTrips` | 转换后的 JSON 往返保持几何、元素顺序和序列化一致性 | 同上 |
| `tests/grh/test_array_create.cpp:261–287` | `foldingAndRecovery`（移除未调用函数） | 转换折叠常量数组后可验证，保留域、形状和高低位元素顺序，四态时同时保留 X/Z 位 | 内联 `fold_array`，两态 `8'h11` 或四态 `8'hxz`，与 `8'h22` 拼成双元素及嵌套数组 |
| `tests/grh/test_op_definition.cpp:204` | `independentDialectRoundTrip` | 独立的 IR 核心库没有注册旧 `grhsim.edgeDetect`；自定义 dialect 与 GRH 隔离的检查仍保留 | 只链接 `wolvrix::grh-core` 的 op-definition 测试 |
| `tests/transform/test_xmr_resolve_storage.cpp:330–331` | `main` | XMR 写端口解析及展平后可进入旧后端转换 | 内联 GRH 层级存储图，含跨模块读写与掩码 |
| `tests/transform/test_xmr_resolve_storage.cpp:333–334` | `main` | 转换原位保留 XMR writer 的身份与掩码写端口类别 | 同上 |
| `tests/transform/test_xmr_resolve_storage.cpp:336–337` | `main` | 转换后的写口保留四个操作数和掩码，首操作数是显式 fire | 同上 |

## DCE、静态数组与单元素状态

| 文件及原行号 | 测试 | 停用的行为检查 | Fixture |
| --- | --- | --- | --- |
| `tests/transform/test_dce_array_update.cpp:150` | `compareAndIdempotent` | 第一次 DCE 后四态可见端口与原图等价 | 内联 `disabledOobDisjoint`、`reverseOverlapAndLocalRegion`、`lateWholeOverwrite`、`dynamicAndFourState`、`fullCoverageAndSnapshot`、`partialBaseAndRebasedSuffix`、`sizeOneAxes`、`zeroBaseOwnership`、`partialPackedOperands`、`sharedPlaceholderOwnership`、`placeholderDropsOnlyItsNativeReference`、`arrayUpdateRemapsNativeReferences`、`unusedStateReadLane`、`stateDemandAcrossCycles`，每例的 samples 及 Node/追踪变体见原调用处 |
| `tests/transform/test_dce_array_update.cpp:152` | `compareAndIdempotent` | 第二次 DCE 后仍保持同样的四态可见值 | 同上；原 151 行的 DCE 幂等性断言保留 |
| `tests/transform/test_f31_dce_helper_ownership.cpp:308` | `check` | 语义归属重绑或保守拒绝前后，16 次含时钟、使能、动态索引和数据的四态观测等价 | 内联 `Fixture(Case)`，所有 `Case` 和保留声明变体 |
| `tests/transform/test_f31_dce_singleton_index.cpp:231` | `provenZeroAndSharedPlaceholders` | 将 1 位和 65 位已知零索引替换为占位常量，四态输出一致 | 内联 `SingletonZero`，使能 0/1 |
| `tests/transform/test_f31_dce_singleton_index.cpp:234` | `provenZeroAndSharedPlaceholders` | 第二次 DCE 后输出仍一致 | 同上 |
| `tests/transform/test_f31_dce_singleton_index.cpp:254` | `unknownAndNonSingletonIndices` | 保守保留命名索引时，四态写入输出不变 | 内联 `SingletonUnknownX`、`SingletonUnknownZ`、`NonSingletonZero`、`NonSingletonOne` |
| `tests/transform/test_f31_dce_singleton_index.cpp:272` | `dynamicSingletonIndex` | 动态索引 0 和越界 1 的更新输出在 DCE 前后一致 | 内联 `SingletonDynamicIndex` |
| `tests/transform/test_f31_dce_singleton_index.cpp:288` | `outOfBoundsSingleton` | 越界索引与未知使能的写入不变成有效的零索引写入 | 内联 `SingletonOutOfBounds` |
| `tests/transform/test_f31_dce_singleton_index.cpp:306` | `zeroIndexUnknownEnable` | 零索引改写保留未知使能下的四态合并 | 内联 `SingletonUnknownEnable` |
| `tests/transform/test_f31_dce_singleton_state_index.cpp:181` | `check` | 命名单轴索引改写前后，读、写、掩码写与静态选取的四态结果一致 | 内联 `Access::{Read,Write,MaskedWrite,Slice}`，形状、字面量、位宽、冻结变体见原 main；未知 Slice 另有结构断言 |
| `tests/transform/test_remove_singleton_state_axis.cpp:67` | `singletonState / exerciseBehavior`（移除辅助函数） | 单元素寄存器轴移除前后，每步输出一致 | `remove-singleton-state-axis.fir`，Zero 和 Unknown 策略，原 77–86 行 trace |
| `tests/transform/test_remove_singleton_state_axis.cpp:69` | `singletonState / exerciseBehavior` | 整组读及静态索引读观察相同的寄存器值，覆盖复位和 writer 优先级 | 同上 |
| `tests/transform/test_remove_singleton_state_axis.cpp:74` | `singletonState / exerciseBehavior` | 动态读命中时返回寄存器值，越界按策略输出 0 或 X | 同上 |
| `tests/transform/test_split_array_update.cpp:369` | `namedDynamicBaseIsSnapshot` | 拆分源成员后动态更新、越界和四态未知使能的输出不变 | 内联 `DynamicBaseConsumer`，普通与未知使能两例 |
| `tests/transform/test_split_array_update.cpp:556` | `mixedDynamicBaseRemainsBlocked` | 混合归属下保留更新，索引写及越界结果一致 | 内联 `MixedOperationDynamicUpdate` 与 `MixedResultDynamicUpdate` |
| `tests/transform/test_split_array_update.cpp:669` | `shapedStateMaskSnapshot` | 原图索引 0、1 分别写入不同字节，索引 2、3 越界保持 | 内联 `StateMaskBoundary`，8 次低高相位 |
| `tests/transform/test_split_array_update.cpp:704` | `shapedStateMaskSnapshot` | 状态拆分后每步结果仍保留采样写、未更新字节和越界保持 | 同上 |
| `tests/transform/test_split_static_array_pass.cpp:604–605` | `main / register read` | 静态寄存器读与数组消费者拆开后输出不变 | 内联 `indexed_state_forwarder`，读是否可观测两例 |
| `tests/transform/test_split_static_array_pass.cpp:644–645` | `main / named_singleton_array` | 命名单元素数组标量化后，输入 27 的输出不变 | 内联 `named_singleton_array` |
| `tests/transform/test_split_static_array_pass.cpp:694–695` | `main / named_member_bit_slice` | 静态成员位切片在 split 和 DCE 后输出不变 | 内联 `named_member_bit_slice` |
| `tests/transform/test_split_static_array_pass.cpp:765–766` | `main / static_member_with_packed_consumer` | 混合消费者及投影 mux 重写前后，穷举数据与选择输入时观测一致 | 内联 `static_member_with_packed_consumer` |
| `tests/transform/test_split_static_array_pass.cpp:825–826` | `main / named_array_member_forwarding` | 命名数组 lane 重定向后观测不变 | 内联 `named_array_member_forwarding`，含重打包变体 |
| `tests/transform/test_split_static_array_pass.cpp:1109–1110` | `main / recursive_concat_arena_growth` | 递归拆分 128 输入 concat 的中段选择保持原输出 | 内联 `recursive_concat_arena_growth`，48 组输入，随机种子 417 |
| `tests/transform/test_split_static_array_pass.cpp:1145` | `main / partial_selection_cache` | 跳过不支持的直接选择后，缓存不污染递归选择，比对 DCE 前结果 | 内联 `partial_selection_cache`，穷举 4 位输入 |
| `tests/transform/test_split_static_array_pass.cpp:1147` | `main / partial_selection_cache` | 同一变换结果在 DCE 后仍等价 | 同上 |
| `tests/transform/test_split_static_array_pass.cpp:1414–1415` | `main / named mux projection` | 保留命名标量 mux 投影时两种选择结果都不改变 | 内联 `state_named_mux_slice` |
| `tests/transform/test_split_static_array_pass.cpp:1445–1446` | `main / scalar mux projection` | 状态数组成员读拆分及 DCE 后，标量 mux 两种选择结果都不改变 | 内联 `state_scalar_mux_slice` |
| `tests/transform/test_split_static_array_pass.cpp:2066–2067` | `main / whole payload projection` | 形状状态整体写入投影后，四态状态快照、掩码及 writer 优先级不变 | 内联 `state_retained_payload` 和 `state_dynamic_payload`，128 次求值、随机种子 417 |

## F32 通用变换

| 文件及原行号 | 测试 | 停用的行为检查 | Fixture |
| --- | --- | --- | --- |
| `tests/transform/test_f32_foundation.cpp:161` | `constantLiteralSpelling` | ExprOpt 后二态/四态各自的选中常量位型不变，含等价/不等价的 X/Z 字面量 | 内联带两路常量的 mux，测试类型域、显式语义与直接构造/工厂两种调用 |
| `tests/transform/test_f32_observable_boundaries.cpp:348` | `pipeline / checkBehavior`（移除辅助函数） | 独立时序模型逐步匹配窄/宽计算结果、状态输出和 DPI 返回值 | 内联 128 位数据与 8 位时钟、复位、使能，141 步；无 pass 与每个 F32 pass 后，带 Node 和普通图 |
| `tests/transform/test_f32_observable_boundaries.cpp:349` | `pipeline / checkBehavior` | 完整 128 位 DPI 和任务参数、调用顺序和次数匹配，含时钟、复位同时触发 | 同上 |
| `tests/transform/test_f32_observable_boundaries.cpp:350` | `pipeline / checkBehavior` | 3 位内部状态匹配独立模型的更新与复位 | 同上 |
| `tests/transform/test_f32_observable_boundaries.cpp:352` | `pipeline / checkBehavior` | 每次求值有状态收敛轮次记录 | 同上 |
| `tests/transform/test_f32_observable_boundaries.cpp:354` | `pipeline / checkBehavior` | 每轮观察到的状态等于最终状态 | 同上 |
| `tests/transform/test_f32_pipeline.cpp:60` | `pipeline` | ExprOpt、UsedBits、SplitNodes、DCE 每阶段的输出与副作用等于 F32 前基线 | `f32-pipeline.fir`，带和不带 Node，256 组输入 |
| `tests/transform/test_f32_split_unknown_literals.cpp:101` | `splitUnknownLiteral / checkBits`（移除辅助函数） | P0、SplitNodes 后 P3 和 DCE 后 P4 逐位精确核对 X/Z 与已知位，三次求值不得掩盖坏初始化 | 内联 8 位两半拆分，`1z01x010`、`z01001x1`，四态常量和寄存器，另有无显式初始化的全 X 寄存器 |
| `tests/transform/test_f32_used_bits_array_state.cpp:186–218` | `oracleMaskTruthTable`（移除函数） | 穷举旧值、数据和 mask 各 0/1/X/Z，低相位取初始化值，仅 mask 为 1 时在上升沿采纳新值 | 内联 1 位标量与带索引掩码的状态写入 |
| `tests/transform/test_f32_used_bits_array_state.cpp:173` | `arrayState / checkOutputs` | P0 与 UsedBits 后 P2 都逐位符合每个单元的独立 3 位初始化和更新模型 | 内联 `bank` 数组，前缀/后缀、扁平载荷、fill、无基 fill 五变体，带和不带 Node，原 310–316 行 trace |
| `tests/transform/test_f32_used_bits_array_state.cpp:177` | `arrayState / checkOutputs` | 同一轨迹按完整动态索引读取低 3 位，越界返回零 | 同上 |
| `tests/transform/test_f32_used_bits_array_state.cpp:559` | `nativeSampledArrayAnchors` | UsedBits 重建数组 RHS 后状态、输出及副作用不变 | `f32-used-bits-sampled-array.fir`（`SyntheticArrayRhs`），16 种数据、两种使能与两个时钟电平 |
| `tests/transform/test_f32_used_bits.cpp:869` | `signedExtensionArrayRepacking` | 原图、UsedBits、SplitNodes 与 DCE 四图的输出及副作用一致 | 内联有符号 10 位源扩展到 16 位，再选支及数组重组，包含未知符号和未知选择 |
| `tests/transform/test_f32_used_bits.cpp:892` | `signedExtensionArrayRepacking` | 四图逐位符合独立模型，扩展位 9 后保留 [4:0] 和 [12:8]，未知条件逐位合并 | 同上 |
| `tests/transform/test_f32_used_bits.cpp:921` | `reshapedArrayLeafGeometry` | 遍历全部 16 位输入，重解释形状后仍选原打包位 8 起的 1 位或 3 位 | 内联不同叶宽的两种 reshape 方向 |
| `tests/transform/test_f32_used_bits.cpp:981` | `explicitTwoStateArithmetic` | 显式二态 UsedBits 收窄加、减、乘不改变结果 | 内联 8 位双操作数穷举 |
| `tests/transform/test_f32_used_bits.cpp:982` | `explicitTwoStateArithmetic` | 收窄结果等于独立模 8 算法 | 同上 |
| `tests/transform/test_f32_used_bits.cpp:1013` | `explicitTwoStateArrayControls` | UsedBits 后以及 SplitNodes/DCE 后的数组结果与原图一致 | 内联含 X/Z 控制、索引和载荷的显式二态更新，遍历 8 位输入 |
| `tests/transform/test_f32_used_bits.cpp:1014` | `explicitTwoStateArrayControls` | X/Z 逐位投影，`low0=input&7` 且 `low1=5`，两个阶段均检查 | 同上 |
| `tests/transform/test_f32_split_nodes.cpp:247` | `largeArrayLeafStride / checkIndependentOutputs` | UsedBits 后每个低 3 位端口等于 `raw&7`；低于预算的数组在 SplitNodes 及 DCE 后重复检查 | 内联把单字节重复到 4097、65536、65537 元素的数组；100000000 元素例未执行旧 oracle |
| `tests/transform/test_f32_split_nodes.cpp:352–375` | `fourStateMuxOracle`（移除函数） | 四态 mux 真值表，已知条件取一路，未知条件保留相同位和相同 Z，冲突合并为 X | 内联六组 1 位控制和 8 位常量 |
| `tests/transform/test_f32_split_nodes.cpp:397` | `unknownArrayUpdatePreservesEqualZ` | 更新前、SplitNodes 后及 DCE 后，未知使能时 bit0 变 X、bit1 保持 0、bit7 保持 Z | 内联二元素四态数组，静态索引 0 |
| `tests/transform/test_f32_split_nodes.cpp:609` | `namedArrayWrapperRetainsNativeUsers` | 最后写优先，未知使能逐位合并，静态输出为 `8'hc7` 或 `8'hxx` | 内联同一数组的早/晚写、命名包装与读，SplitNodes 后及 DCE 后 |
| `tests/transform/test_f32_split_nodes.cpp:615` | `namedArrayWrapperRetainsNativeUsers` | 在混合消费者情况下，整体数组和动态输出保留未触碰的 `8'haa` 单元 | 同上 |
| `tests/transform/test_f32_split_nodes.cpp:2293` | `sharedWideAliasPlanning` | 各别名的低高 128 位分别为全 0、全 1 | 内联共享 256 位常量及多个别名，含歧义和同一源多别名 |

UsedBits 的共享逐样本等价断言位于 `tests/transform/test_f32_used_bits.cpp:234`。下表按原调用位置列出。

| 文件及原行号 | 测试 | 停用的行为检查 | Fixture |
| --- | --- | --- | --- |
| `tests/transform/test_f32_used_bits.cpp:268` | `scalarGeometry` | UsedBits 后逐样本比对四态输出和副作用，覆盖标量切片、按位计算与不同宽度消费者 | 内联 GRH，原调用位置的输入样本 |
| `tests/transform/test_f32_used_bits.cpp:324` | `droppedCarry` | UsedBits 后逐样本比对四态输出和副作用，覆盖低位保留与高位进位丢弃，带窄/宽输入 | 内联 GRH，原调用位置的输入样本 |
| `tests/transform/test_f32_used_bits.cpp:366` | `narrowedConcat` | UsedBits 后逐样本比对四态输出和副作用，覆盖连接收窄后保留被观测的高位 | 内联 GRH，原调用位置的输入样本 |
| `tests/transform/test_f32_used_bits.cpp:395` | `unusedConsumersAfterNarrowing` | UsedBits 后逐样本比对四态输出和副作用，覆盖收窄后的死端及存活端结果 | 内联 GRH，原调用位置的输入样本 |
| `tests/transform/test_f32_used_bits.cpp:435` | `narrowedLeftShift` | UsedBits 后逐样本比对四态输出和副作用，覆盖静态、动态左移的低位与原移位量 | 内联 GRH，原调用位置的输入样本 |
| `tests/transform/test_f32_used_bits.cpp:483` | `constantLeftShiftDemand` | UsedBits 后逐样本比对四态输出和副作用，覆盖确定、动态、超宽和未知移位量的低位 | 内联 GRH，原调用位置的输入样本 |
| `tests/transform/test_f32_used_bits.cpp:520` | `narrowedSignedTail` | UsedBits 后逐样本比对四态输出和副作用，覆盖有符号截断尾部与扩展 | 内联 GRH，原调用位置的输入样本 |
| `tests/transform/test_f32_used_bits.cpp:546` | `overwrittenGroups` | UsedBits 后逐样本比对四态输出和副作用，覆盖先写后被覆盖及最终叶级数据 | 内联 GRH，原调用位置的输入样本 |
| `tests/transform/test_f32_used_bits.cpp:572` | `conditionalAndUnknown` | UsedBits 后逐样本比对四态输出和副作用，覆盖条件或未知使能下各 lane 的合并 | 内联 GRH，原调用位置的输入样本 |
| `tests/transform/test_f32_used_bits.cpp:598` | `dynamicAddress` | UsedBits 后逐样本比对四态输出和副作用，覆盖宽动态写地址的有效匹配与越界 | 内联 GRH，原调用位置的输入样本 |
| `tests/transform/test_f32_used_bits.cpp:621` | `partialAndWholeWrites` | UsedBits 后逐样本比对四态输出和副作用，覆盖多维的局部和整数组写入优先级 | 内联 GRH，原调用位置的输入样本 |
| `tests/transform/test_f32_used_bits.cpp:644` | `dynamicRead` | UsedBits 后逐样本比对四态输出和副作用，覆盖动态选取使用完整 4 位索引及越界 | 内联 GRH，原调用位置的输入样本 |
| `tests/transform/test_f32_used_bits.cpp:665` | `disabledOrOutOfBounds` | UsedBits 后逐样本比对四态输出和副作用，覆盖禁用写或静态索引越界的行为 | 内联 GRH，原调用位置的输入样本 |
| `tests/transform/test_f32_used_bits.cpp:693` | `unknownAddressLeafGeometry` | UsedBits 后逐样本比对四态输出和副作用，覆盖未知地址与已知越界的低位结果 | 内联 GRH，原调用位置的输入样本 |
| `tests/transform/test_f32_used_bits.cpp:732` | `nestedOrderedLeafGeometry` | UsedBits 后逐样本比对四态输出和副作用，覆盖整组、后缀、元素级有序写入 | 内联 GRH，原调用位置的输入样本 |
| `tests/transform/test_f32_used_bits.cpp:755` | `shapedAssignAndMux` | UsedBits 后逐样本比对四态输出和副作用，覆盖数组 Assign 及 Mux 在已知/未知选择下的逐叶结果 | 内联 GRH，原调用位置的输入样本 |
| `tests/transform/test_f32_used_bits.cpp:777` | `sharedWholeArrayConsumer` | UsedBits 后逐样本比对四态输出和副作用，覆盖共享数组的全宽和窄消费者 | 内联 GRH，原调用位置的输入样本 |
| `tests/transform/test_f32_used_bits.cpp:793` | `signedPackedArrayRepacking` | UsedBits 后逐样本比对四态输出和副作用，覆盖有符号值跨 packed/数组视图的重排 | 内联 GRH，原调用位置的输入样本 |
| `tests/transform/test_f32_used_bits.cpp:961` | `signedFourStateArithmetic` | UsedBits 后逐样本比对四态输出和副作用，覆盖四态有符号算术的位型 | 内联 GRH，原调用位置的输入样本 |
| `tests/transform/test_f32_used_bits.cpp:1087` | `stateEndpoints` | UsedBits 后逐样本比对四态输出和副作用，覆盖时钟驱动的多类状态端点及复位 | 内联 GRH，原调用位置的输入样本 |
| `tests/transform/test_f32_used_bits.cpp:1169` | `stateReferenceEligibility` | UsedBits 后逐样本比对四态输出和副作用，覆盖不同引用类型下收窄后的状态读值 | 内联 GRH，原调用位置的输入样本 |
| `tests/transform/test_f32_used_bits.cpp:1187` | `latchReferenceResolution` | UsedBits 后逐样本比对四态输出和副作用，覆盖锁存器引用及写使能解析 | 内联 GRH，原调用位置的输入样本 |

SplitNodes 的共享逐样本等价断言位于 `tests/transform/test_f32_split_nodes.cpp:158`。下表按原调用位置列出。

| 文件及原行号 | 测试 | 停用的行为检查 | Fixture |
| --- | --- | --- | --- |
| `tests/transform/test_f32_split_nodes.cpp:239` | `largeArrayLeafStride` | UsedBits 后逐样本比对四态输出和副作用，覆盖三个远距离数组元素的低位 | 内联 GRH，原调用位置的输入样本 |
| `tests/transform/test_f32_split_nodes.cpp:309` | `anonymousConcatOccurrenceCosts` | 变换后逐样本比对四态输出和副作用，覆盖按真实操作数重复次数拆分后的整体 Concat 及局部投影 | 内联 GRH，原调用位置的输入样本 |
| `tests/transform/test_f32_split_nodes.cpp:311` | `anonymousConcatOccurrenceCosts` | DCE 后逐样本比对四态输出和副作用，覆盖按真实操作数重复次数拆分后的整体 Concat 及局部投影 | 内联 GRH，原调用位置的输入样本 |
| `tests/transform/test_f32_split_nodes.cpp:402` | `unknownArrayUpdatePreservesEqualZ` | 变换后逐样本比对四态输出和副作用，覆盖未知使能下逐位合并的数组更新 | 内联 GRH，原调用位置的输入样本 |
| `tests/transform/test_f32_split_nodes.cpp:405` | `unknownArrayUpdatePreservesEqualZ` | DCE 后逐样本比对四态输出和副作用，覆盖未知使能下逐位合并的数组更新 | 内联 GRH，原调用位置的输入样本 |
| `tests/transform/test_f32_split_nodes.cpp:446` | `scalarIdentity` | 变换后逐样本比对四态输出和副作用，覆盖标量表达式切分后原有低/高位 | 内联 GRH，原调用位置的输入样本 |
| `tests/transform/test_f32_split_nodes.cpp:448` | `scalarIdentity` | DCE 后逐样本比对四态输出和副作用，覆盖标量表达式切分后原有低/高位 | 内联 GRH，原调用位置的输入样本 |
| `tests/transform/test_f32_split_nodes.cpp:497` | `arrayProjection` | 变换后逐样本比对四态输出和副作用，覆盖更新和投影，包含未知使能、动态索引及越界 | 内联 GRH，原调用位置的输入样本 |
| `tests/transform/test_f32_split_nodes.cpp:499` | `arrayProjection` | DCE 后逐样本比对四态输出和副作用，覆盖更新和投影，包含未知使能、动态索引及越界 | 内联 GRH，原调用位置的输入样本 |
| `tests/transform/test_f32_split_nodes.cpp:625` | `namedArrayWrapperRetainsNativeUsers` | 变换后逐样本比对四态输出和副作用，覆盖保留命名数组包装时动态写、重叠写及混合消费者 | 内联 GRH，原调用位置的输入样本 |
| `tests/transform/test_f32_split_nodes.cpp:628` | `namedArrayWrapperRetainsNativeUsers` | DCE 后逐样本比对四态输出和副作用，覆盖保留命名数组包装时动态写、重叠写及混合消费者 | 内联 GRH，原调用位置的输入样本 |
| `tests/transform/test_f32_split_nodes.cpp:749` | `registerPair` | 变换后逐样本比对四态输出和副作用，覆盖寄存器拆分时写掩码、多个 writer、多个事件和复位 | 内联 GRH，原调用位置的输入样本 |
| `tests/transform/test_f32_split_nodes.cpp:751` | `registerPair` | DCE 后逐样本比对四态输出和副作用，覆盖寄存器拆分时写掩码、多个 writer、多个事件和复位 | 内联 GRH，原调用位置的输入样本 |
| `tests/transform/test_f32_split_nodes.cpp:788` | `overlappingRangesAndObserver` | 变换后逐样本比对四态输出和副作用，覆盖重叠读取范围的输出 | 内联 GRH，原调用位置的输入样本 |
| `tests/transform/test_f32_split_nodes.cpp:809` | `dynamicArrayBoundary` | 变换后逐样本比对四态输出和副作用，覆盖保留动态数组边界时的索引及数据 | 内联 GRH，原调用位置的输入样本 |
| `tests/transform/test_f32_split_nodes.cpp:858` | `arithmeticAndShift` | 变换后逐样本比对四态输出和副作用，覆盖算术与移位，含四态与二态模式 | 内联 GRH，原调用位置的输入样本 |
| `tests/transform/test_f32_split_nodes.cpp:860` | `arithmeticAndShift` | DCE 后逐样本比对四态输出和副作用，覆盖算术与移位，含四态与二态模式 | 内联 GRH，原调用位置的输入样本 |
| `tests/transform/test_f32_split_nodes.cpp:911` | `indirectStateCuts` | 变换后逐样本比对四态输出和副作用，覆盖间接状态切分、采样使能及数据 | 内联 GRH，原调用位置的输入样本 |
| `tests/transform/test_f32_split_nodes.cpp:913` | `indirectStateCuts` | DCE 后逐样本比对四态输出和副作用，覆盖间接状态切分、采样使能及数据 | 内联 GRH，原调用位置的输入样本 |
| `tests/transform/test_f32_split_nodes.cpp:939` | `retainedMultiAnchorNode` | 变换后逐样本比对四态输出和副作用，覆盖多 anchor 节点的切片输出 | 内联 GRH，原调用位置的输入样本 |
| `tests/transform/test_f32_split_nodes.cpp:941` | `retainedMultiAnchorNode` | DCE 后逐样本比对四态输出和副作用，覆盖多 anchor 节点的切片输出 | 内联 GRH，原调用位置的输入样本 |
| `tests/transform/test_f32_split_nodes.cpp:998` | `sharedSourceWitnesses` | 变换后逐样本比对四态输出和副作用，覆盖共享原始源、转发及显式引用后的消费者 | 内联 GRH，原调用位置的输入样本 |
| `tests/transform/test_f32_split_nodes.cpp:1000` | `sharedSourceWitnesses` | DCE 后逐样本比对四态输出和副作用，覆盖共享原始源、转发及显式引用后的消费者 | 内联 GRH，原调用位置的输入样本 |
| `tests/transform/test_f32_split_nodes.cpp:1046` | `namedAliasSourceDemand` | 变换后逐样本比对四态输出和副作用，覆盖命名别名源的需求与不同偏移投影 | 内联 GRH，原调用位置的输入样本 |
| `tests/transform/test_f32_split_nodes.cpp:1073` | `namedAliasDoesNotForceOpaqueSourceCuts` | 变换后逐样本比对四态输出和副作用，覆盖保留未透明源时下游别名结果 | 内联 GRH，原调用位置的输入样本 |
| `tests/transform/test_f32_split_nodes.cpp:1111` | `splitAliasReconsidersWideSliceSource` | 变换后逐样本比对四态输出和副作用，覆盖重新考虑宽切片源，含重建变体 | 内联 GRH，原调用位置的输入样本 |
| `tests/transform/test_f32_split_nodes.cpp:1151` | `nestedSliceUsesMatchingChild` | 变换后逐样本比对四态输出和副作用，覆盖嵌套投影选择正确的拆分成员 | 内联 GRH，原调用位置的输入样本 |
| `tests/transform/test_f32_split_nodes.cpp:1226` | `nestedRegisterSliceUsesMatchingChild` | 变换后逐样本比对四态输出和副作用，覆盖嵌套寄存器投影保持选中成员 | 内联 GRH，原调用位置的输入样本 |
| `tests/transform/test_f32_split_nodes.cpp:1300` | `anonymousRegisterReadsContributeCutCosts` | 变换后逐样本比对四态输出和副作用，覆盖匿名寄存器读仍保留打包状态与切片结果 | 内联 GRH，原调用位置的输入样本 |
| `tests/transform/test_f32_split_nodes.cpp:1411` | `stateWriterDemandRetry` | 首次 SplitNodes 后逐样本比对四态输出和副作用，覆盖含状态更新的真实 FIRRTL 设计在 DCE 及重新拆分过程中保持事件行为 | `reference/gsim/test/post-dce-semantic-nodes.fir` 及原调用位置的逐时钟输入 |
| `tests/transform/test_f32_split_nodes.cpp:1415` | `stateWriterDemandRetry` | DCE 后逐样本比对四态输出和副作用，覆盖含状态更新的真实 FIRRTL 设计在 DCE 及重新拆分过程中保持事件行为 | `reference/gsim/test/post-dce-semantic-nodes.fir` 及原调用位置的逐时钟输入 |
| `tests/transform/test_f32_split_nodes.cpp:1419` | `stateWriterDemandRetry` | 第二次 SplitNodes 后逐样本比对四态输出和副作用，覆盖含状态更新的真实 FIRRTL 设计在 DCE 及重新拆分过程中保持事件行为 | `reference/gsim/test/post-dce-semantic-nodes.fir` 及原调用位置的逐时钟输入 |
| `tests/transform/test_f32_split_nodes.cpp:1470` | `rewrittenSharedParentWitnesses` | 变换后逐样本比对四态输出和副作用，覆盖共享父节点在转发或重写后仍给出相同输出 | 内联 GRH，原调用位置的输入样本 |
| `tests/transform/test_f32_split_nodes.cpp:1472` | `rewrittenSharedParentWitnesses` | DCE 后逐样本比对四态输出和副作用，覆盖共享父节点在转发或重写后仍给出相同输出 | 内联 GRH，原调用位置的输入样本 |
| `tests/transform/test_f32_split_nodes.cpp:1550` | `parentOwnedWriterControlCone` | 变换后逐样本比对四态输出和副作用，覆盖父节点拥有的控制锥及状态 writer 事件 | 内联 GRH，原调用位置的输入样本 |
| `tests/transform/test_f32_split_nodes.cpp:1552` | `parentOwnedWriterControlCone` | DCE 后逐样本比对四态输出和副作用，覆盖父节点拥有的控制锥及状态 writer 事件 | 内联 GRH，原调用位置的输入样本 |
| `tests/transform/test_f32_split_nodes.cpp:1590` | `parentOwnedFullExpressionCone` | 变换后逐样本比对四态输出和副作用，覆盖父节点拥有的完整表达式锥 | 内联 GRH，原调用位置的输入样本 |
| `tests/transform/test_f32_split_nodes.cpp:1592` | `parentOwnedFullExpressionCone` | DCE 后逐样本比对四态输出和副作用，覆盖父节点拥有的完整表达式锥 | 内联 GRH，原调用位置的输入样本 |
| `tests/transform/test_f32_split_nodes.cpp:1659` | `forwardConsumerBoundaryTransport` | 变换后逐样本比对四态输出和副作用，覆盖转发消费者跨拆分边界取得相同位 | 内联 GRH，原调用位置的输入样本 |
| `tests/transform/test_f32_split_nodes.cpp:1661` | `forwardConsumerBoundaryTransport` | DCE 后逐样本比对四态输出和副作用，覆盖转发消费者跨拆分边界取得相同位 | 内联 GRH，原调用位置的输入样本 |
| `tests/transform/test_f32_split_nodes.cpp:1778` | `gsimScalarCutPolicy` | 变换后逐样本比对四态输出和副作用，覆盖沿用 GSIM 成本策略时的宽值拆分和整体重建 | 内联 GRH，原调用位置的输入样本 |
| `tests/transform/test_f32_split_nodes.cpp:1785` | `gsimScalarCutPolicy` | DCE 后逐样本比对四态输出和副作用，覆盖沿用 GSIM 成本策略时的宽值拆分和整体重建 | 内联 GRH，原调用位置的输入样本 |
| `tests/transform/test_f32_split_nodes.cpp:1930` | `repeatedConcatChildWitnesses` | 变换后逐样本比对四态输出和副作用，覆盖重复 concat 的切片消费者与状态消费者观测 | 内联 GRH，原调用位置的输入样本 |
| `tests/transform/test_f32_split_nodes.cpp:2010` | `coanchorArrayStaticAndDynamic` | 变换后逐样本比对四态输出和副作用，覆盖共用 anchor 的静态/动态数组读，含未知载荷 | 内联 GRH，原调用位置的输入样本 |
| `tests/transform/test_f32_split_nodes.cpp:2013` | `coanchorArrayStaticAndDynamic` | DCE 后逐样本比对四态输出和副作用，覆盖共用 anchor 的静态/动态数组读，含未知载荷 | 内联 GRH，原调用位置的输入样本 |
| `tests/transform/test_f32_split_nodes.cpp:2055` | `opaqueProducerDoesNotExpandFanIn` | 变换后逐样本比对四态输出和副作用，覆盖保留未透明源时高扇入输出 | 内联 GRH，原调用位置的输入样本 |
| `tests/transform/test_f32_split_nodes.cpp:2089` | `anonymousHelperKeepsAliasWitness` | 变换后逐样本比对四态输出和副作用，覆盖匿名辅助操作保留别名时的结果 | 内联 GRH，原调用位置的输入样本 |
| `tests/transform/test_f32_split_nodes.cpp:2169` | `projectedBoundarySelectsSharedAlias` | 变换后逐样本比对四态输出和副作用，覆盖投影边界经共享别名匹配预期位段 | 内联 GRH，原调用位置的输入样本 |
| `tests/transform/test_f32_split_nodes.cpp:2220` | `independentCoanchorCosts` | 变换后逐样本比对四态输出和副作用，覆盖独立共 anchor 的整体重建与切片 | 内联 GRH，原调用位置的输入样本 |
| `tests/transform/test_f32_split_nodes.cpp:2222` | `independentCoanchorCosts` | DCE 后逐样本比对四态输出和副作用，覆盖独立共 anchor 的整体重建与切片 | 内联 GRH，原调用位置的输入样本 |
| `tests/transform/test_f32_split_nodes.cpp:2287` | `sharedWideAliasPlanning` | 变换后逐样本比对四态输出和副作用，覆盖共享宽常量的所有别名输出 | 内联 GRH，原调用位置的输入样本 |
| `tests/transform/test_f32_split_nodes.cpp:2411` | `forwardedSplitChildKeepsIdentity` | 变换后逐样本比对四态输出和副作用，覆盖转发拆分子节点后的组合输出 | 内联 GRH，原调用位置的输入样本 |
| `tests/transform/test_f32_split_nodes.cpp:2414` | `forwardedSplitChildKeepsIdentity` | DCE 后逐样本比对四态输出和副作用，覆盖转发拆分子节点后的组合输出 | 内联 GRH，原调用位置的输入样本 |
| `tests/transform/test_f32_split_nodes.cpp:2501` | `forwardedStateChildKeepsIdentity` | 变换后逐样本比对四态输出和副作用，覆盖转发状态子节点后的逐沿写入与读出 | 内联 GRH，原调用位置的输入样本 |
| `tests/transform/test_f32_split_nodes.cpp:2504` | `forwardedStateChildKeepsIdentity` | DCE 后逐样本比对四态输出和副作用，覆盖转发状态子节点后的逐沿写入与读出 | 内联 GRH，原调用位置的输入样本 |
| `tests/transform/test_f32_split_nodes.cpp:2532` | `coanchorReferencesInOneConsumer` | 变换后逐样本比对四态输出和副作用，覆盖同一消费者中多个共 anchor 引用保留结果 | 内联 GRH，原调用位置的输入样本 |
| `tests/transform/test_f32_split_nodes.cpp:2581` | `highFaninConsumerUsesFocusedWitnesses` | 变换后逐样本比对四态输出和副作用，覆盖只扫描相关边界的高扇入消费者结果 | 内联 GRH，原调用位置的输入样本 |
| `tests/transform/test_f32_split_nodes.cpp:2583` | `highFaninConsumerUsesFocusedWitnesses` | DCE 后逐样本比对四态输出和副作用，覆盖只扫描相关边界的高扇入消费者结果 | 内联 GRH，原调用位置的输入样本 |
| `tests/transform/test_f32_split_nodes.cpp:2652` | `balancedConsumerPrunesIndependentSubtrees` | 变换后逐样本比对四态输出和副作用，覆盖裁剪独立分支时平衡消费者输出 | 内联 GRH，原调用位置的输入样本 |
| `tests/transform/test_f32_split_nodes.cpp:2654` | `balancedConsumerPrunesIndependentSubtrees` | DCE 后逐样本比对四态输出和副作用，覆盖裁剪独立分支时平衡消费者输出 | 内联 GRH，原调用位置的输入样本 |
| `tests/transform/test_f32_split_nodes.cpp:2691` | `focusedPruningFollowsUnownedResults` | 变换后逐样本比对四态输出和副作用，覆盖沿无 owner 结果修剪后消费者数据与填充 | 内联 GRH，原调用位置的输入样本 |
| `tests/transform/test_f32_split_nodes.cpp:2693` | `focusedPruningFollowsUnownedResults` | DCE 后逐样本比对四态输出和副作用，覆盖沿无 owner 结果修剪后消费者数据与填充 | 内联 GRH，原调用位置的输入样本 |
| `tests/transform/test_f32_split_nodes.cpp:2726` | `focusedPruningKeepsMuxSelectorIgnored` | 变换后逐样本比对四态输出和副作用，覆盖裁剪规则跳过 mux selector 时的结果 | 内联 GRH，原调用位置的输入样本 |
| `tests/transform/test_f32_split_nodes.cpp:2728` | `focusedPruningKeepsMuxSelectorIgnored` | DCE 后逐样本比对四态输出和副作用，覆盖裁剪规则跳过 mux selector 时的结果 | 内联 GRH，原调用位置的输入样本 |
| `tests/transform/test_f32_split_nodes.cpp:2758` | `focusedPruningKeepsSpaceReferenceDedup` | 变换后逐样本比对四态输出和副作用，覆盖空间引用去重后各输出一致 | 内联 GRH，原调用位置的输入样本 |
| `tests/transform/test_f32_split_nodes.cpp:2760` | `focusedPruningKeepsSpaceReferenceDedup` | DCE 后逐样本比对四态输出和副作用，覆盖空间引用去重后各输出一致 | 内联 GRH，原调用位置的输入样本 |
| `tests/transform/test_f32_split_nodes.cpp:2806` | `producerBoundarySkipsDiscardedExpansion` | 变换后逐样本比对四态输出和副作用，覆盖跳过丢弃分支的展开后输出一致 | 内联 GRH，原调用位置的输入样本 |
| `tests/transform/test_f32_split_nodes.cpp:2808` | `producerBoundarySkipsDiscardedExpansion` | DCE 后逐样本比对四态输出和副作用，覆盖跳过丢弃分支的展开后输出一致 | 内联 GRH，原调用位置的输入样本 |
| `tests/transform/test_f32_split_nodes.cpp:2850` | `producerMemoReusesValidNamedForwarding` | 变换后逐样本比对四态输出和副作用，覆盖复用命名转发结果时数据匹配 | 内联 GRH，原调用位置的输入样本 |
| `tests/transform/test_f32_split_nodes.cpp:2852` | `producerMemoReusesValidNamedForwarding` | DCE 后逐样本比对四态输出和副作用，覆盖复用命名转发结果时数据匹配 | 内联 GRH，原调用位置的输入样本 |
| `tests/transform/test_f32_split_nodes.cpp:2906` | `producerLocalMemoSharesDiamondOperands` | 变换后逐样本比对四态输出和副作用，覆盖菱形子图复用操作数时的结果 | 内联 GRH，原调用位置的输入样本 |
| `tests/transform/test_f32_split_nodes.cpp:2908` | `producerLocalMemoSharesDiamondOperands` | DCE 后逐样本比对四态输出和副作用，覆盖菱形子图复用操作数时的结果 | 内联 GRH，原调用位置的输入样本 |
| `tests/transform/test_f32_split_nodes.cpp:2973` | `anchorlessEffectCutCosts` | 变换后逐样本比对四态输出和副作用，覆盖无 anchor 的 effect 边界参与成本时保留输出和副作用 | 内联 GRH，原调用位置的输入样本 |
| `tests/transform/test_f32_split_nodes.cpp:3004` | `coanchorEffectsKeepSlotCosts` | 变换后逐样本比对四态输出和副作用，覆盖共 anchor effect 的操作数槽拆分前后结果一致 | 内联 GRH，原调用位置的输入样本 |
| `tests/transform/test_f32_split_nodes.cpp:3027` | `mismatchedProducerComponents` | 变换后逐样本比对四态输出和副作用，覆盖生产者分量不匹配时保持输出 | 内联 GRH，原调用位置的输入样本 |
| `tests/transform/test_f32_split_nodes.cpp:3116` | `synchronousResetPreservesUpdateCuts` | 变换后逐样本比对四态输出和副作用，覆盖同步复位时优先级、边沿及写入切分的输出 | 内联 GRH，原调用位置的输入样本 |
| `tests/transform/test_f32_split_nodes.cpp:3144` | `deepComponentDag` | 变换后逐样本比对四态输出和副作用，覆盖深层 Assign DAG 的拆分结果 | 内联 GRH，原调用位置的输入样本 |

## F33 常量分析与状态

| 文件及原行号 | 测试 | 停用的行为检查 | Fixture |
| --- | --- | --- | --- |
| `tests/transform/test_f33_constant_analysis.cpp:273` | `partialFactsAndSources` | 已知 mux 选择值接通动态臂，`out` 仍等于输入样本 | 内联标量部分常量，样本 0、1、128、255 |
| `tests/transform/test_f33_constant_analysis.cpp:322` | `orderedPartialArrays` | 分析前后所有有界数组输出一致 | 内联 2×3 字节数组、两个 base、四个索引、两种可选使能 |
| `tests/transform/test_f33_constant_analysis.cpp:333` | `orderedPartialArrays` | 整数组 `updated` 等于独立模型按序覆盖的打包值 | 同上 |
| `tests/transform/test_f33_constant_analysis.cpp:335` | `orderedPartialArrays` | 动态保留元素 `dynamicElement` 匹配独立模型的 cell 1 | 同上 |
| `tests/transform/test_f33_constant_analysis.cpp:338` | `orderedPartialArrays` | `uncertain` 只在使能时用 7 覆盖指定元素 | 同上 |
| `tests/transform/test_f33_constant_analysis.cpp:489` | `binaryIdentities` | 左、右和全掩码按位恒等式输出等于输入位型 | 内联标量 AND/OR 及 mux，三种输入位型、两种选择、二态与四态 |
| `tests/transform/test_f33_constant_analysis.cpp:491` | `binaryIdentities` | 恒等 mux 的输出等于选择位 | 同上 |
| `tests/transform/test_f33_constant_analysis.cpp:536` | `loweredBooleanMux` | 布尔 mux 改写前后穷举两控制位的输出等价 | 内联各布尔化简形式，两态/四态变体 |
| `tests/transform/test_f33_constant_analysis.cpp:596` | `equalMuxDce` | 常量 mux 等臂及 DCE 之后，完整观测不变且 `out=0` | 内联命名与等值常量臂，`control=0/1` |
| `tests/transform/test_f33_constant_analysis.cpp:684` | `partialFourStateArray` | 部分四态数组常量折叠前后，各 base 样本的输出等价 | 内联四态聚合更新及读取，三组 base |
| `tests/transform/test_f33_constant_analysis.cpp:686` | `partialFourStateArray` | 逐位保留 `8'b1x0z0011` 的 X/Z 和已知位 | 同上 |
| `tests/transform/test_f33_constant_analysis.cpp:753` | `constantNamedAssignment` | 按常量分类再做 AliasAnalysis 时，三组输入的输出不变 | 内联带命名赋值和值分类的图 |
| `tests/transform/test_f33_constant_analysis.cpp:841` | `constantNamedNarrowedSliceChain` | 常量分析及别名改写后的窄切片转发结果不变 | 内联命名切片链，0、53、255 |
| `tests/transform/test_f33_constant_state.cpp:185` | `compareTrace` | 恒定状态改写前后每步输出、状态、副作用及规约后的收敛序列等价 | 内联 `scalarHoldReset`、`changingState`、`memoryUniform`、`memorySuffixInit`、`memoryFillAndMask`、`dynamicReadBounds`、`uncertainInitialization`、`latchAndDisabledWriter`、`dependentCandidates`、`stateAfterCombinationalPropagation`、`stateBoundaryNegatives`、`readLatency`、`sampledEffect`、`memoryMultipleWriters`、`changingResetPriority`，轨迹见各调用 |
| `tests/transform/test_f33_constant_state.cpp:187` | `compareTrace` | 每组轨迹的原始输出还要匹配独立预期，不含未知位 | 同上；无隐式 DCE 的操作数目断言保留在 `runWithoutDce` |
| `tests/transform/test_f33_constant_state.cpp:373` | `narrowedFeedbackTail` | UsedBits、常量分析、DCE、AliasAnalysis 后保留计数器与日志；变化例输出 1,2,2,3,3,1,1，常量例一直为 0 | 内联反馈尾部，带和不带实际变化的状态 |
| `tests/transform/test_f33_constant_state.cpp:646` | `wideState` | 130 位含掩码的保持状态在变换前后观测一致 | 内联 130 位状态，`mask=0xffff`，四次时钟电平 |
| `tests/transform/test_f33_constant_state.cpp:647` | `wideState` | 每步完整位型等于 `130'h200000000000000010000000000000003` | 同上 |
| `tests/transform/test_f33_constant_state.cpp:687` | `muxArmExtension` | 上升沿前，输出精确等于相应的 16 位状态初始化值 | 内联 8/16 位不同符号属性的 mux 臂和状态，两态/四态 |
| `tests/transform/test_f33_constant_state.cpp:690` | `muxArmExtension` | 上升沿写回扩展后的位型，mode 3 为 `ffff`，其余为 `00ff` | 同上 |
| `tests/transform/test_f33_pipeline.cpp:186` | `qualifiedWriteAndSignReplication` | 条件同钟写入及宽符号复制折叠后输出等价，包含不同事件时钟的对照 | 内联寄存器与宽符号 mux，8 次时钟及输入组合 |
| `tests/transform/test_f33_pipeline.cpp:330` | `pipeline` | F33 常量分析及 DCE 之后的输出和副作用逐步等于基线 | `f33-state-memory.fir`，带和不带 Node，10 步 clock/reset/enable/address/data |
| `tests/transform/test_f33_pipeline.cpp:334` | `pipeline` | `scalar`、`arrayValue`、`asyncValue`、`delayedValue` 全部保持已知零 | 同上 |
| `tests/transform/test_f33_pipeline.cpp:338` | `pipeline` | `changingValue` 保持初始化、写入使能和事件时序，末步等于 255 | 同上 |

## F34 别名分析、模式识别与公共表达式

| 文件及原行号 | 测试 | 停用的行为检查 | Fixture |
| --- | --- | --- | --- |
| `tests/transform/f34_alias_analysis.cpp:172` | `aliasChain` | 原图、别名消除、DCE 各阶段的加法、反相、端口、全宽、部分和带符号视图输出匹配常数预期 | 内联标量别名链，`data=0xa5` |
| `tests/transform/f34_alias_analysis.cpp:244` | `multiResultSource` | 只改写选中返回值，DPI 效果记录 `call:` 保持一次，输出 17/237 | 内联多返回值外部调用 |
| `tests/transform/f34_alias_analysis.cpp:324` | `stateAndOrderedUpdates` | 顺序更新和状态写入边沿保持，行 0x23→0xb4，状态 0x12→0xb4 | 内联事件、数据视图及有序数组更新 |
| `tests/transform/f34_alias_analysis.cpp:408` | `multipleNamedSources` | 保留多个命名前驱时，输出为输入 `0x5a` 的反码 | 内联多源别名 |
| `tests/transform/f34_alias_analysis.cpp:623` | `decoderArrayAliases` | 存入 3、8、14 后，未覆盖异常位保留，仅索引 0 把非法位并入 bit 2 | `f35-decoder-array-alias.fir`，数组拆分后与别名分析/DCE 后 |
| `tests/transform/f34_alias_analysis.cpp:677` | `sharedAliasChain` | 多 anchor 共享别名链仍计算 `0x5a → 0xa4` | 内联共享别名链 |
| `tests/transform/f34_alias_analysis.cpp:742` | `indexedAliasChain` | `bits=0x12345678` 时静态反码为 0xed，动态读随索引为 0xcb/0xed | 内联命名多维数组投影与动态读 |
| `tests/transform/f34_alias_analysis.cpp:816` | `stateArraySource` | 整数组别名保留状态源，初始化输出 0x12/0xed，写入后输出 0xfe/1 | 内联 shaped register、数组引用及标量结果 |
| `tests/transform/f34_alias_analysis.cpp:889` | `directRegisterReadAliases` | 直接阵列和标量寄存器读的初始化输出分别为 0xed 和 0xa5 | 内联直接状态读、共享消费者，索引 0 |
| `tests/transform/f34_alias_analysis.cpp:934` | `assignmentFromSharedRegisterRead` | 共享寄存器读的赋值别名在 DCE 后仍输出 0xa5 | 内联可退役、未解析、保护三种端口别名 |
| `tests/transform/f34_alias_analysis.cpp:978` | `assignmentOwningRegisterRead` | 转移寄存器读归属后输出仍为 0xa5 | 内联赋值是否拥有声明的两种变体 |
| `tests/transform/f34_alias_analysis.cpp:1029` | `packedMuxElementAliases` | 两个 packed mux 分支的高低位投影分别为 0x7e/0xf9 和 0x5a/0xb6 | 内联打包 mux 与两类元素别名 |
| `tests/transform/f34_alias_analysis.cpp:1101` | `wrappedRegisterArrayReadAliases` | 包装后的静态读恒为 0xed，动态读返回 0xcb/0xed | 内联数组寄存器静态与动态读别名 |
| `tests/transform/f34_alias_analysis.cpp:1156` | `packedRegisterArrayElementAlias` | 寄存器成员及跨元素位窗口的输出为 0xed/0xdc | 内联 packed 寄存器数组及位选择 |
| `tests/transform/f34_alias_analysis.cpp:1200` | `combinationalArrayWithRegisterRead` | 组合数组整体别名选中成员保持对应寄存器读，0x12→0x3c | 内联组合数组和寄存器读 |
| `tests/transform/f34_alias_analysis.cpp:1249` | `signedConsumerType` | 负值与正值经别名后的算术右移各为 0xc0/0x38 | 内联数组元素和标量的符号视图 |
| `tests/transform/f34_pattern_detect.cpp:183` | `concatEquality` | 改写后 concat 匹配逻辑仍等价于原始 5 位相等比较 `0x0d` | 内联 2 位 high 与 3 位 low，穷举 |
| `tests/transform/f34_pattern_detect.cpp:251` | `oneHot` | `hit`、`wide`、`combined` 和不可能匹配位符合按结果宽度截断的左移 | 内联 one-hot shift 变体，8 个移位量 |
| `tests/transform/f34_common_expr.cpp:144` | `retainedBindings` | CSE 后每个消费者保持 `(~input)&0x5a` | 内联保留绑定的标量表达式，0、19、255 |
| `tests/transform/f34_common_expr.cpp:237` | `namedExpressionRetirement` | 共享等值表达式后所有输出仍等于 `index==0` | 内联命名重复比较，0、19、511 |
| `tests/transform/f34_common_expr.cpp:296` | `namedConsumerCount` | 对 data、valid、gate 穷举，两命名消费者的不同计算结果保持正确 | 内联二值 `left`、`right` |
| `tests/transform/f34_common_expr.cpp:394` | `namedComparisonWithOneConsumer` | 两个比较消费者保持各自与 gate 的逻辑结果 | 内联 index 比较，整型和浮点路径命名输出 |
| `tests/transform/f34_common_expr.cpp:449` | `namedWrappedLogic` | 包装后的 OR、AND、EQ 等效逻辑输出正确 | 内联 match/enable 两位穷举 |
| `tests/transform/f34_common_expr.cpp:497` | `namedTwoAssignmentNodes` | 两名赋值合并后 `out` 保持为 0 | 内联两赋值节点与二值输入 |
| `tests/transform/f34_common_expr.cpp:551` | `namedSliceThroughLocalCopies` | 局部切片副本各保留 tag 低两位并按预期拼高位 | 内联 3 位 tag，是否收窄两变体 |
| `tests/transform/f34_common_expr.cpp:596` | `sharedAssignmentCanRepresentDuplicate` | 用共享赋值代表重复节点后，输出透传输入位 | 内联共享 Assign |
| `tests/transform/f34_common_expr.cpp:647` | `sharedAssignmentWithSamePhysicalInput` | 同一物理输入的共享结果仍等于 `1 ^ data`，包含独立输入对照 | 内联两种归属和物理输入关系 |
| `tests/transform/f34_common_expr.cpp:709` | `sharedMuxRetiresDuplicateLanes` | 共享 mux lane 仍逐项符合 gate 和 select 的组合选择 | 内联多 lane mux，四个控制/数据位穷举 |
| `tests/transform/f34_common_expr.cpp:760` | `namedCrossInstanceExpressions` | 跨实例共享后各输出仍等于 valid | 内联跨实例的重复条件表达式 |
| `tests/transform/f34_common_expr.cpp:803` | `representativeUsesEarlierDependencyOrder` | 选择依赖顺序较早的代表后，输入 0 的所有输出仍为 1 | 内联两个依赖顺序不同的表达式 |
| `tests/transform/f34_common_expr.cpp:901` | `representativeRetiresDuplicateRegisterDataName` | 寄存器在低相保持 0，上升沿采样 1，高相改变数据时保持状态 1、组合输出 0 | 内联命名写数据别名和寄存器 |
| `tests/transform/f34_common_expr.cpp:962` | `equivalentScalarRegisterReads` | 共享标量寄存器读后，各消费者仍与正确的 0x12 或 0x34 比较 | 内联两个标量状态及重复读 |
| `tests/transform/f34_common_expr.cpp:1024` | `equivalentStaticRegisterArrayReads` | 静态数组读共享保持左右两组输出的独立比较结果 | `f34-common-expr-array-read.fir`，tag 18/52/86 与 index 0/1 |
| `tests/transform/f34_common_expr.cpp:1092` | `equivalentDynamicRegisterArrayReads` | 动态读保持状态身份、两维索引顺序和越界结果 | 内联不同 2×2 状态与索引交换对照，行列各 0–3 |
| `tests/transform/f34_common_expr.cpp:1160` | `representativeRetiresDuplicateRegisterReadIndex` | 等价索引共享后，输出按 selector 低两位取 0x29、0x63、0xa7、0 | 内联同址寄存器读，selector 0–7 |
| `tests/transform/f34_common_expr.cpp:1218` | `namedArrayBoundariesKeepIndependentRepresentatives` | 两数组实例各自的索引结果仍符合独立输入位和 gate 的计算 | `f35-common-expr-array-boundary.fir`，穷举 source/index/gate |
| `tests/transform/f34_common_expr.cpp:1328` | `namedConsumersAfterArrayDependencyCycle` | 语义依赖环之后的三个下游结果保持 `(index?gate:data)^gate` | 内联数组及 lane 依赖环，三位穷举 |
| `tests/transform/f34_common_expr.cpp:1387` | `namedEquivalentPredecessors` | 共享等价前驱后各输出等于输入反值 | 内联两个命名等价前驱 |
| `tests/transform/f34_common_expr.cpp:1452` | `namedPredecessorsShareUnownedValueWithOwnedBoundaries` | 归并等价边界值后两个输出仍为 `1-data` | 内联无 owner 的值与有 owner 的边界 |
| `tests/transform/f34_common_expr.cpp:1498` | `namedConsumersUseEquivalentInputValues` | 通过等价输入分组后各输出仍为 `1-data` | 内联同一输入的多个命名消费者 |
| `tests/transform/f34_common_expr.cpp:1538` | `namedSharedConcatPredecessors` | 保留 concat 打包方向，输出 2、2、1 | 内联共享 concat，hi=1、lo=0 |
| `tests/transform/f34_common_expr.cpp:1603` | `namedAssignmentsWithSharedIntermediate` | 左、右保持相同打包值，反相输出与 3 异或 | 内联共享打包中间值，穷举 2 位 |
| `tests/transform/f34_common_expr.cpp:1693` | `namedProjectionPredecessors` | 直接输入副本保持 0 | 内联拆分节点及等价投影 |
| `tests/transform/f34_common_expr.cpp:1698` | `namedProjectionPredecessors` | 共享前驱后各消费者仍取正确源位 | 同上，2 位数据全组合 |
| `tests/transform/f34_common_expr.cpp:1790` | `splitArrayNormalizesIdentityConcatAnchors` | split 规范化后各相同顺序 concat 输出保留位值 | 内联四 lane，穷举 16 组 |
| `tests/transform/f34_common_expr.cpp:1793` | `splitArrayNormalizesIdentityConcatAnchors` | 不同顺序的 concat 保留反向位序 | 同上 |
| `tests/transform/f34_common_expr.cpp:1795` | `splitArrayNormalizesIdentityConcatAnchors` | 反相输出仍为原拼接值与 15 异或 | 同上 |
| `tests/transform/f34_common_expr.cpp:1822` | `projectionWrapperCannotShareWithItsConsumer` | 投影包装与消费者各自计算，data=2 时输出 1 | 内联命名投影和消费者 |
| `tests/transform/f34_common_expr.cpp:1865` | `packedArrayConsumers` | 数组两 lane 均为 3 位反码，标量也为同一反码 | 内联数组和标量消费者，输入 0、3、7 |
| `tests/transform/f34_common_expr.cpp:1902` | `arrayValueIdentity` | 两个独立更新身份的重复读，更新启用时选中 0x39，禁用时回读 base 的对应元素 | 内联双元素数组、两个更新、十个读输出 |
| `tests/transform/f34_common_expr.cpp:1948` | `equivalentConstantSpellings` | 等值和非等值字面量的比较输出仍正确，最后一组比较常数 2，其余比较 1 | 内联不同进制/位型的比较，request 0–7 |
| `tests/transform/f34_common_expr.cpp:1989` | `constantForwardingKeepsIndependentSources` | 独立命名源的常量转发值保持为 1 | 内联两个独立常量和对应的副本 |
| `tests/transform/f34_common_expr.cpp:2066` | `equivalentArrayCoordinates` | 不同位宽但同值的索引共享，另一个元素、动态坐标和越界输出保持区分 | 内联 `array=0xa715`，index 0–3 |
| `tests/transform/f34_common_expr.cpp:2134` | `namedAssignmentsWithResolvedInputs` | 已解析/不同/未解析/数组输入变体的 concat 输出保持 `((data&1)<<1) ∣ extra` | 内联四种输入绑定情况 |

## M1-B3 通用 GRH 变换观察

以下行号对应 Wolvrix `e8a1d251` 中的 `tests/transform/test_grhsim_transforms.cpp`。其余通用检查保留在 `test_grh_passes.cpp`，由 CTest `transform-grh-passes` 执行。

| 原行号 | 测试 | 停用的行为检查 |
| --- | --- | --- |
| 330、341 | `testF24UsedBitsIndexedReadKeepsFullIndex` | 遍历 16 个地址，UsedBits 及后续 DCE 前后均选择同一行。 |
| 363、365 | `testF24UsedBitsPreservesFourStateArithmetic` | 四态加、减、乘的低 4 位仍全为 X，分别在 DCE 前和 DCE 后校验。 |
| 391 | `testF24UsedBitsPreservesFourStateArithmetic` | 常量分析后，旧两态转换把低 4 位 X 投影为 `4'h0`，原图与重写图结果一致。 |
| 415 | `testF24UsedBitsPreservesFourStateArithmetic` | 加、减、乘收窄为低 4 位时结果保持一致，输入为 `lhs=0..255` 和 `rhs=255-lhs`。 |
| 480–484 | `testGrhToGrhsimSemanticTree` | 转换普通 SV 风格的图时，图仍无 SemanticTree，所有 op 和 value 的 SemanticId 列表为空。 |
| 551 | `testF24SplitNodesShapedInputView` | 有符号和无符号形状为 `{3}` 的输入均保持相同切片位值，输入为 `bits * 0x010101`，其中 `bits=0..255`。 |
| 594 | `testF24SplitNodesRecursiveOperandsAndAttributes` | 递归切片保持 mux 表达式的两个输出，在 512 组输入上比较。 |

## 后续衔接

- `firrtl-widths` 和 `firrtl-aggregate` 的小型 GRH 解释器没有 GrhSIM 依赖，继续覆盖原有算术与聚合语义。
- `transform-grh-passes` 恢复了 M1-B3 清单中的完整数组地址、四态加减乘、两态收窄、形状切片和递归 mux 观察。原四态算术的后端投影项现核对常量分析后的原图和改写图仍精确保留 X。旧转换后的 SemanticTree 不变量与已经删除的转换绑定。[通用变换回归](../../ptmp/grhsim-mt/M6-profile/test-m1-b3-transform-grh-passes.log)
- `transform-f32-split-unknown-literals` 在 SplitNodes 前、SplitNodes 后和 DCE 后逐位核对 X、Z、0、1，覆盖组合常量、显式状态初值和默认全 X 初值。[四态拆分回归](../../ptmp/grhsim-mt/M7-four-state/f32-split-unknown-literals/tests/test.log)
- `transform-f33-constant-analysis` 恢复该文件登记的 13 条观察，包括数组写序、越界保持、四态字面量、DCE 和别名改写。[覆盖记录](../../ptmp/grhsim-mt/M7-four-state/f33-agent.md) · [定向回归](../../ptmp/grhsim-mt/M7-four-state/f33-constant-analysis/tests/test.log)
- FIRRTL 和混合摄入清单中的端口与副作用已逐项核对。带时钟的存储器碰撞用例在新生成模型、原始 GRH 和 JSON 重载图上验证相同读值，GRH 检查还要求精确四态位型。[覆盖审计](../../ptmp/grhsim-mt/M7-four-state/firrtl-coverage.md) · [定向回归](../../ptmp/grhsim-mt/M7-four-state/memory-four-state-final.log)
- F33 和 F34 中直接摄入 FIRRTL 的四项变换用例通过新后端。内联 GRH 夹具中尚缺的行为观察见源文件对照表。[F33 定向回归](../../ptmp/grhsim-mt/M7-four-state/f33-pipeline/tests/test.log) · [F34 定向回归](../../ptmp/grhsim-mt/M7-four-state/f34-firrtl/tests/test.log) · [剩余覆盖](../../ptmp/grhsim-mt/M7-four-state/f33-f34-audit.md)
- F32 和单元素状态轴中直接摄入 FIRRTL 的四项用例已恢复行为检查。GRH、XMR、DCE 和其余 F32 条目逐测试族记录了现有覆盖、待补的输出和状态轨迹，以及已退役的转换接口。[F32 和单元素轴](../../ptmp/grhsim-mt/M7-four-state/f32-source-fixtures/tests/test.log) · [SplitNodes 轨迹](../../ptmp/grhsim-mt/M7-four-state/f32-state-writer-demand-retry/split-nodes/tests/test.log) · [审计记录](../../ptmp/grhsim-mt/M7-four-state/remaining-generic-audit.md)
- M1-B3 删除了仍供纯仿真目标使用的 `grhsim_oracle.hpp` 与旧仿真库源文件。M1-B4 将 `test_firrtl_comb`、`test_firrtl_state`、`test_firrtl_memory`、`test_firrtl_effects`、`test_firrtl_target` 和 `test_ingest_mixed` 改为执行本地检查；原来的 `run.mk` 驱动可从上列原版本恢复。

尚待补齐的通用 GRH 行为回归包括四态数组折叠和 DCE、广义 UsedBits 与 SplitNodes 的原输入矩阵、F33 的状态和分时钟轨迹，以及 F34 的内联别名、模式和公共表达式用例。这些测试保留图结构和变换检查。旧 oracle 的收敛轮次、旧 `converted` 阶段和私有 execution-clone 属性对应已退役接口。[GRH 和 F32 审计](../../ptmp/grhsim-mt/M7-four-state/remaining-generic-audit.md) · [F33/F34 审计](../../ptmp/grhsim-mt/M7-four-state/f33-f34-audit.md)
