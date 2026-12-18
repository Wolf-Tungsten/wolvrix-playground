# FIRRTL ingest 分阶段实施

阶段总览见 [index.md](index.md)，接口、属性及语义合约见
[architecture.md](architecture.md)。以下 Make target 以“现有”或“待新增”标明；
待新增入口必须先写入项目 Makefile，之后才能运行对应构建、测试或脚本。
所有临时工作目录使用 `ptmp/firrtl-ingest/Fxx/`。
2026-10-31 最新决定将 node 定位为不阻碍 simplify 的 op 级软提示。
F01–F08 的实施/验收记录保留历史含义；其中 source-node 优化屏障及
严格根保留合约已由 F09 修正；实际实现见本页 F09 记录与验收文档。

## 推进顺序与共同退出条件

主线顺序为 F00 → F01 → F02 → F03 → F04 → F05 → F06 → F07 → F08 →
F09 → F10 → F12 → F13 → F14 → F15 → F16 → F11。属性与 node 作用域检查从 F02 开始伴随实现，F08 实现
完整 node CSE 并验收全流程。混合模块注册表从 F01 设计，F07 完成端到端
绑定；F09 可在 F02 后使用人工标注 fixture 做独立准备，不能据此宣称真实
FIRRTL 路线完成。

每阶段共同交付为原子实现、必要回归、相应正式文档、实际命令及证据。发现
前阶段缺失语义时回到对应阶段修正；不通过移除输入构造来让目标模型通过。
机械迁移、语言支持、属性/作用域传递、完整 node CSE 与分图策略分别提交。

## F00：固定目标输入和测量口径

交付：

- 固定一份 XiangShan FIRRTL、它对应的 SV 基线、必要的 SV 实现/include/宏、
  Chisel/生成配置、workload、NEMU 和工具链身份。大文件只记录 manifest/hash。
- 以自有轻量扫描建立特性清单：版本、module/extmodule、defname/参数、原语、
  node、Bundle/Vector、reg/regreset、memory/mport、layer/intrinsic、Probe、
  annotation 和未初始化行为；检查伴随 annotation JSON 中的 SV 路径、资源
  及内嵌实现。特性统计不代替正式 parser。
- 分离“原始 FIRRTL 中保留的结构”和“已在 Chisel 中展开的结构”。保留
  RenameTable 动态写、ROB 字段与一个 memory 模块作为小范围验证候选。
- 冻结 SV 路线的 correctness、各构建阶段 wall/RSS、分图统计及运行对照。
  既有 NO00012/13 记录只用于调查，不把历史耗时当作本轮正式样本。
- 固定 FIRRTL 规范和 ABI 修订版本，建立支持/待支持/明确拒绝矩阵，并列出
  达到整机目标所需的构造。记录预计资源预算及 1.6 GiB 输入的解析策略。
- 固定本地 GSIM `a3ecb26` 的 commonExpr、treeOpt 和 pass 顺序作为参照，
  记录整体判等、实际共享门槛、后继计数及数组/状态排除规则。

验证入口：现有 `make xs_grhsim_emu`、`make run_xs_grhsim_emu`；需要扫描或
manifest 检查时新增 `make inspect_firrtl_inputs`，避免直接调用 Python 工作流。

退出条件：输入能互相追溯到同一设计配置，SV 基线正确运行，必要 SV 外部
实现无遗漏，每个目标 FIRRTL 构造有明确的实现阶段或阻塞原因。

实施记录（2026-10-30）：F03 所需的语法输入身份和目标构造矩阵已提前交付，
见 [inputs.json](inputs.json) 和 [F03-acceptance.md](F03-acceptance.md)。
生成日志固定 TLConfig、issue E.b、单核、`--dump-fir` 及 aggregate SV 配置；
FIRRTL、SV、生成日志、fixture 和规范均有内容校验。F00 仍为进行中，尚需
完整外部 SV/annotation 依赖核对、workload/NEMU/工具链身份、SV 正确性与
本轮性能基线等其余交付。F03 的 parser 验收没有代替这些整机验收。

## F01：迁移 ingest 目录并建立公共读取层

交付：

- 将 `wolvrix/lib/core/ingest.cpp` 原样迁移为 `lib/ingest/sv.cpp`；公共 SV
  声明移至 `include/ingest/sv.hpp`，删除旧 `include/core/ingest.hpp`，更新
  CMake 及全部调用方、测试、Python 绑定和文档示例的 include 路径。
- 新建 `lib/ingest/firrtl.cpp`、`driver.cpp` 和对应入口头，形成明确的模块
  扫描、语言前端、specialization 和统一链接边界，空入口返回未支持诊断。
- 共享 `IngestRequest`、模块/叶子端口签名、带类型参数和诊断结构；与 SV AST
  类型隔离。保留旧命名空间/API，不能为了迁移就改动 SV lowering。
- 设计持有全部 source owner 的读取结果，保证 session 替换及失败原子性。

验证入口：现有 `make build`、`make test_wolvrix`、`make py_install`、
`make test_grhsim_flow`；小样例执行现有 HDLBits Make target。

退出条件：旧 `read_sv` 调用兼容，既有 SV 回归通过，构建只编译新的 sv.cpp
路径，原 core/ingest.cpp 不再注册；旧 `include/core/ingest.hpp` 已删除，
无调用方引用旧头路径；不宣称此时已支持 FIRRTL 行为。

实施记录（2026-10-30）：已完成。

- wolvrix 实现提交为 `db11f0d`（`grh/firrtl-ingest`）；实施基点为主仓
  `20989f59615121b78205340c507d2704e57e50c2`、wolvrix
  `1101c77c2606a8160e24879be4ceefe5e7077120`。F00 仍待实施；本阶段只验证
  独立的目录/接口迁移，不引用未冻结的香山输入作验收。
- `lib/ingest/sv.cpp`、`include/ingest/sv.hpp` 已接替旧路径；SV lowering
  本体与基点逐字节一致。构建源列表及全部调用方 include 已迁移，旧头已删除。
- `include/ingest/ingest.hpp` 提供请求、类型化参数、模块/叶子签名、绑定请求、
  独立源位置诊断及 source owner 集合；driver 保持 SV 读取可用，其余扫描、
  FIRRTL lowering、显式 specialization、混合链接入口返回未支持错误。
- Python `read_sv` 使用公共 driver，读取结果和 session clone/copy 持有全部
  source owner。SV owner 同时保留 compilation 与拥有 SourceManager 的
  slang driver。失败读取不覆盖旧 design 或其他种类的 session 值。
- 新增 `ingest-driver` CTest 和 `make test_ingest_session`（3 项 Python 测试）；
  覆盖指定输入根/顶层、slang 参数文件、源生命周期、独立错误位置、未支持
  入口、失败替换、重复 key、clone/copy 及同 key 克隆。
- 正式接口文档见 [reading.md](../../wolvrix/docs/ingest/reading.md)。node attrs、
  FIRRTL parser 和真实混合绑定仍属 F02 及后续阶段。

实际验证均经项目 Makefile，日志在 `ptmp/firrtl-ingest/F01/`：

| Make 命令 | 结果 | 日志 |
| --- | --- | --- |
| `make test_wolvrix`（依赖 `build`） | 完整构建成功；66/66 CTest 通过 | `test_wolvrix.log` |
| `make py_install PYTHON="$PWD/.venv/bin/python"` | Python 扩展构建与安装成功 | `py_install.log` |
| `make test_ingest_session SKIP_PY_INSTALL=1 PYTHON="$PWD/.venv/bin/python"` | 3/3 通过 | `test_ingest_session.log` |
| `make test_grhsim_flow SKIP_PY_INSTALL=1 PYTHON="$PWD/.venv/bin/python" GRHSIM_FLOW_TEST_WORK="$PWD/ptmp/firrtl-ingest/F01/grhsim-flow"` | 2/2 Python 测试及全部 checkpoint 模型编译/运行通过 | `test_grhsim_flow.log` |
| `make run_hdlbits_test DUT=001 SKIP_PY_INSTALL=1 PYTHON="$PWD/.venv/bin/python"` | 经新前端读取、SV 输出及仿真通过 | `hdlbits_001.log` |

上述命令带 `WOLF_ENV_SOURCED=1`，TMPDIR 和 CCACHE_DIR 分别为
`$PWD/ptmp/firrtl-ingest/F01/tmp` 与 `.../ccache`；完整构建和 Python 安装
使用 `CMAKE_BUILD_PARALLEL_LEVEL=8`。测试 fixture 沿用
`wolvrix/tests/ingest/data/`，CMake 测试产物位于 `wolvrix/build/artifacts/`，
session/flow 临时产物位于 F01 证据目录，HDLBits 产物位于 `build/hdlbits/001/`。

## F02：定义 node 属性和 CSE 作用域

历史阶段合约：下述 source-node CSE/inline 隔离已实现；按最新决定在
F09.0 撤除，属性改为不阻碍普通 simplify 的软关联。实施记录保留原义。

交付：

- 实现 architecture §7 的 schema v1，以及 node key 构造、属性读取/规范化、
  union、root result remap、实例路径限定和 verifier。
- 区分 members、roots 与诊断 origins；多个成员身份须有整体 node 合并或
  显式变换依据。aliases/constants/dead node 按合约处理，不新增可执行 node op。
- 检查 JSON 已有属性类型能无损往返，clone/rename/ID 重排不依赖裸实体 ID。
  单独检查两个同模块实例的 key 不碰撞。
- 普通 simplify/CSE 和 GrhSIM `cseKey` 分开处理功能判等与合法作用域：
  node 内可简化/CSE；跨 node 不提取公共内部 op。常量/纯别名可以消除，
  无注解 SV 保持原规则，但不能与受保护 node 内部 op 跨边界合并。
- 提供整体 node 合并时的成员与根重定向工具；实际判等和门槛在 F08 实现。
- 新增属性验证和观察报告，报告真正根映射而非只搜索属性字符串。

复用现有 `make test_transform_simplify`、`make test_grhsim_transforms`，并为 store/load
必要定向检查先添加 Make target。

退出条件：node 内局部简化正常，两个不同 node 的相同内部 and/add 保持独立，
纯常量/别名不被过度保护；属性损坏被拒绝，作用域及根映射 JSON 往返通过。

实施记录（2026-10-30）：已完成，wolvrix 实现提交为 `d60f522`
（`grh/firrtl-ingest`）。

- `ingest/node_attributes.hpp` 和 `lib/ingest/node_attributes.cpp` 提供 schema
  v1、canonical key、规范化、实例限定、结果映射、合法共享 union、根重定向、
  verifier 和 inspection report。未知 schema/属性类型、无根活跃成员、重复根、
  非法 result 序号和损坏 key 均诊断；缺失 members 的片段保留独立作用域并报告。
- 普通 `simplify` 的 primitive CSE 将功能签名与 node 作用域分开；完整 key
  只在本轮作用域表内保存，primitive 签名持有瞬时整数作用域。无 schema 的
  SV 图跳过 node scope 计算。常量、纯别名和 DCE 继续工作。
- GrhSIM `cseKey` 排除来源 attrs，同时匹配 node 作用域；新 op 复制 members，
  原地重写保留属性。slice/concat/arrayCreate、NOT/XOR、mux chain 和 masked-OR
  融合不进入另一个 node 的计算。完整执行 leaf 内可共享，跨 leaf 仍隔离。
- 根折叠到同作用域结果或常量时迁移 result 映射；转成输入或其他 node 的
  结果时保留透明 `kAssign`，不把归属写到不相关 producer。真实多结果端口
  置换核对到实际输出 value；同 op 不同 result 的根重定向及自合并均有
  定向验证。
- 持久化回归先制造稀疏 ID，再断言 clone 确实改变 op/value 索引；重命名
  op/value 后，源 key 与根映射保持一致，inspection 使用新符号定位真实
  结果。freeze/JSON 重载后报告一致；同模块两份实例限定后的 key 不碰撞。
- 新增 `firrtl-node-attributes`、`firrtl-cse-scope` CTest 及相应 Make 入口；
  scope suite 用独立组合求值器检查 normal/GrhSIM 优化和 JSON 重载前后的
  512 组输入。覆盖局部共享、跨 node/SV 隔离、常量/别名/死节点、根到输入、
  数组 shape、部分属性丢失、融合边界及同/不同执行 leaf。
- 真实 parser、混合链接、hier-flatten/phase clone 的全流程属性传递、GSIM
  完整 node 判等门槛及 nonsink 利用仍属 F03–F09，未将人工标注回归视为
  FIRRTL 读取完成。正式合约见
  [node-attributes.md](../../wolvrix/docs/ingest/node-attributes.md)。

实际验证通过项目 Makefile，日志在 `ptmp/firrtl-ingest/F02/`：

| Make 命令 | 结果 | 日志 |
| --- | --- | --- |
| `make test_firrtl_node_attributes` | 通过；身份、属性错误、实例限定、实际 ID 重排/重命名、多结果输出映射与 JSON 往返 | `node_attributes.log` |
| `make test_wolvrix` | 完整构建和 68/68 CTest 通过（含上述新增回归） | `test_wolvrix.log` |

命令带 `WOLF_ENV_SOURCED=1`；全量构建使用 `CMAKE_BUILD_PARALLEL_LEVEL=8`，
构建 TMPDIR、CCACHE_DIR 指向本阶段 `tmp/`、`ccache/`。定向 Make 入口内
设置同样目录，全量 CTest 沿用 Makefile 的 `ptmp/ctest_tmp/`、
`ptmp/ctest_ccache/`；测试工作产物遵循 `wolvrix/build/artifacts/`。F00 输入冻结仍待完成，
本阶段未声称整机 FIRRTL 正确性或性能提升。

## F03：自有 parser 和接口索引

交付：

- 在 `firrtl.cpp` 后按需拆分私有 lexer/parser。使用缩进 token 和递归下降
  表达式解析，支持目标版本的文件头、模块、类型、声明、语句及 source info。
- 做模块级扫描/解析接口，支持先建立模块符号再解析主体，模块及声明的
  引用规则服从 FIRRTL，不沿用 SV 文本顺序假设。
- 版本门控与错误恢复：能识别但尚未 lowering 的构造保留类型化表示并报错，
  不用静默跳过未知行接受文件。
- 控制大文件资源：文件文本不多次复制；名称/类型 intern，模块按需解析与
  lowering，避免同时持有全文件文本副本、完整 AST 和全设计中间图。
- 报告行列、原始 FIRRTL source info 及当前模块；扫描结果供混合 driver 使用。

验证入口：新增 `make test_firrtl_parser`、`make inspect_firrtl_inputs`。
fixture 包括缩进/注释/引号、嵌套语句、版本差异、截断文件和错误语法。

退出条件：F00 冻结输入可完成语法和接口扫描，目标构造没有被跳过；资源与
诊断记录可审查。该阶段通过只说明 parse 成功，不代表行为 lowering 完成。

实施记录（2026-10-30）：已完成。parser 和接口索引实现提交为 `501360f`
（`grh/firrtl-ingest`）；资源与源位置边界回归提交为 `c798118`，并补齐冻结
输入复验。F03 所需的
输入身份已冻结，全模块语法与接口验收通过；F00 其余整机交付仍为进行中。
逐项验收和目标构造矩阵见 [F03-acceptance.md](F03-acceptance.md)。

- 新增自有 source owner、lexer 和递归下降 parser，不链接或调用 CIRCT。
  接受版本头 `FIRRTL version 6.0.0`，支持精确 `expectedVersion` 检查；
  旧版本、未知语句/表达式及截断文件明确诊断。
- 接口索引保留模块范围、类型、别名、layer、formal 和 annotation 原文；
  模块主体按需解析为 arena。Unix 文件使用单个只读映射，名称/类型 intern，
  全量验证逐模块释放 AST。模块实例可引用后定义模块，普通声明遵循词法作用域。
- Bundle 递归拆字段，Vector 保留外到内 shape，flip 决定叶子方向。
  位宽推导、Reset、Probe、Analog 和属性类型的待解析状态显式保留，
  原始字符串参数与带引号字符串区分，大整数参数不截断。
- CHIRRTL mport 数据继承 memory 的作用域，访问语句保留原条件嵌套，供 F06
  推导使能。共享 `scanInterfaces` 完整验证主体后返回接口；`readFirrtl`
  在验证后明确拒绝尚未实现的 lowering，不生成部分可执行设计。
- 回归覆盖嵌套 node 表达式、属性类型、enum、class/formal、参数、source info、
  缩进/字符串/注释、版本差异、错误恢复、引用/别名错误、接口 shape、
  名称碰撞和 source owner 生命周期。语法与 API 合约见
  [firrtl-parser.md](../../wolvrix/docs/ingest/firrtl-parser.md)。

实际验证通过项目 Makefile，日志在 `ptmp/firrtl-ingest/F03/`：

| Make 命令 | 结果 | 日志 |
| --- | --- | --- |
| `make test_firrtl_parser` | 定向 parser 回归通过；后续补充用例由最终全量回归覆盖 | `parser_and_xs_after_mport.log` |
| `make test_wolvrix` | 最终完整构建和 69/69 CTest 通过，含 parser 与公共 driver 回归 | `final_checks.log` |
| `make inspect_firrtl_inputs` | 本地 SimTop 所有 10,008 个模块及共享接口签名验证通过，退出码 0 | `final_checks.log` |
| `make freeze_firrtl_inputs` | 首次冻结输入及全模块统计；2,146 份生成 SV/头文件纳入内容清单 | `freeze_inputs.log` |
| `make test_firrtl_parser_inputs verify_firrtl_inputs test_wolvrix` | 4/4 输入校验回归、冻结清单复验和最终 69/69 CTest 通过，含新增宽值/换行/错误数量与嵌套边界回归 | `acceptance.log` |

本地输入为 `ptmp/xs/rtl/rtl/SimTop.fir`，FIRRTL 6.0.0、circuit `SimTop`，
大小 1,671,325,062 字节，SHA-256 为
`cc46aae1a379d9e62132b76b0702685ba67761c87815067f770b0743d7dc754a`。
共 10,008 个模块（含 521 个 extmodule）、164,537 个源端口、649,436 个
共享叶子端口，其中 121,756 个标记为仍需类型解析。全模块验证统计
8,297,452 条语句、45,897,965 个表达式、5,476,900 个 node；最大模块有
1,225,389 条语句。最终检查耗时 12.24 秒，峰值 RSS 4,694,468 KiB；
最大模块 AST 仍决定主要额外内存，未声称固定内存上限或仿真性能提升。
冻结后复验保留全部语法/接口计数，并在解析前后检查内容身份；验收证据位于
`ptmp/firrtl-ingest/F03/input-verify/`，逐文件 SV hash 清单为
`sv-inventory.json`。检查明确要求 `validation=all-module-bodies`，不能以
`--index-only` 结果通过验收；原冻结清单不会被 capture 自动覆盖。

命令带 `WOLF_ENV_SOURCED=1`，构建临时目录和 ccache 使用本阶段 `tmp/`、
`ccache/`；全量 CTest 沿用 Makefile 的 `ptmp/ctest_tmp/`、
`ptmp/ctest_ccache/`。生成的 FIRRTL、参考材料与日志留在 `ptmp/`。
类型/行为 lowering、混合链接、完整 node CSE 和 nonsink 利用仍属 F04–F09。

## F04：类型、组合语义和聚合 lowering

交付：

- 类型/位宽/Reset/flow 解析，以及目标原语、connect、when 和最后连接语义。
  将 FIRRTL 的定宽和符号规则明确映射到 GRH，不复用 SV 表达式定宽规则。
- Bundle 递归拆字段、Vector 保留 shape；实现字段/动态索引、整体连接、mux、
  相等、构造及位布局转换，处理 flip、零宽、extent=1 和名称碰撞。
- 每个源 node 及拆分叶子产生 schema v1 标注，引用 node 不复制定义；内部
  primitive op、结果边界、别名与常量可在导出报告中定位，第一次 simplify
  即执行 F02 的 node 作用域约束。
- 纯 FIRRTL 组合设计到普通 GRH，再通过既有 GrhSIM emitter 运行；形成早期
  端到端样例，避免直到整机阶段才发现前后端类型不兼容。

验证入口：新增 `make test_firrtl_comb`、`make test_firrtl_aggregate`、
`make test_firrtl_widths`；复用 `make test_array_create`、
`make test_transform_shape_mapping`、`make test_grhsim_cpu_st_cpp`。

退出条件：独立预期结果/参考解释器覆盖组合运算和聚合几何；node attrs 可
从输入追到优化前 GRH；数组访问没有变成逐槽译码；错误类型有准确诊断。

实施记录（2026-10-31）：已完成，wolvrix 实现提交为 `5be5cb9`，
分支为 `grh/firrtl-ingest`。逐项证据和阶段边界见
[F04-acceptance.md](F04-acceptance.md)，正式合约见
[firrtl-combinational.md](../../wolvrix/docs/ingest/firrtl-combinational.md)。

- 新增独立类型/位宽/Reset 推导和组合 lowering，连接先汇总再按条件与文本
  顺序生成最终驱动。Bundle 递归展平、Vector 保留 shape，动态访问直接使用
  多索引 kSliceArray；组合部分写用 O(rank) 偏移/mask 合并，未逐槽译码。
- 真实 node 的内部计算和每个物化叶子结果根生成 schema v1 attrs；node
  引用复用定义，首次 simplify 通过 F02 作用域隔离。FourState 初始图与
  invalid 策略均显式保留，零宽/空 Vector 不物化非法 GRH value。
- 三项 FIRRTL 回归、三份 GrhSIM 模型实际编译/运行及完整 72/72 CTest
  通过；复用 array/create verify 2/2、shape 3/3 和 CPU 生成回归通过。
  旧 CPU 批量编译中两个用例因验证目录被并行重建而失败，单独重跑通过；
  失败及重跑日志均保留，没有将首次批量命令记为成功。
- 冻结输入身份和香山 10,008 个 module body 再验证通过，输入门禁 4/4
  通过。新 fixture 放在 comb 子目录，原 F03 fixture/manifest 未修改。
- 证据目录为 `ptmp/firrtl-ingest/F04/`。寄存器、memory/effects、混合
  FIRRTL/SV 链接及 node 级 CSE/nonsink 消费继续按 F05–F09 推进。

## F05：时序状态与有序数组写

交付：

- reg/regreset、同步与异步复位、clock/reset 类型解析，生成既有状态/读写族。
- 条件、部分/整体和动态索引写先建立有序连接意图，再归一化为 writer，
  保留同目标优先级、复位屏障及采样旧值规则。
- 为目标初始化/invalid 语义提供显式配置；混合时不能悄悄改变 SV 逻辑域。
- RenameTable 小用例保留动态索引写，覆盖两端口同地址、不同地址、无写、
  复位和写数据读旧状态。不是把数组整体复制后逐元素提交作为最终实现。

验证入口：新增 `make test_firrtl_state`；复用现有
`make test_grh_register_write`、`make test_grh_to_grhsim`、
`make test_grhsim_cpu_st_cpp`。

退出条件：多周期独立记分板和等价 SV 对照通过；动态写顺序及 old-value
行为正确；保留 node 的计算不越过状态/事件边界。

实施记录（2026-10-31）：已完成。wolvrix 状态实现提交为 `f38084a`；
执行复制的 node 根保真修复单独提交为 `a77e6c6`，分支均为
`grh/firrtl-ingest`。逐项验收见 [F05-acceptance.md](F05-acceptance.md)，
正式合约见 [firrtl-state.md](../../wolvrix/docs/ingest/firrtl-state.md)。

- reg/regreset 映射到既有 kRegister 和 whole/indexed 读写端口；Bundle
  拆字段、Vector 保留 shape。每条 connect 生成有序 writer，保留整体/部分
  覆盖优先级；数据、索引、使能和同步 reset data 均观察旧状态。
- 同步/异步复位使用最终 whole-state writer 屏障，普通写带 !reset；
  异步状态的全部 writer 共用 clock/reset posedge 事件域。初始化与 invalid
  配置独立，初始 FourState 保留至既有显式投影；条件声明按 interleaving
  条件处理，不把硬件声明本身当作条件执行。
- 真实时序 node 覆盖 General/Output 双需求；合法执行 owner 间的复制
  使用 grhsim.nodeClone 保留 source key/roots，同 owner 或无标记重复仍拒绝。
  该补齐不代表 F08 完整审计或 F09 node-aware nonsink 已完成。
- RenameTable 和 priority 的多周期独立记分板对照普通 GRH、JSON 重载、
  simplify 及等价 SV；四份 state 模型实际编译运行，各重复 3 个初始化周期。
  RenameTable 保留 1 个数组状态和 2 个动态索引写端口，没有逐槽译码。
- SV 参考输出显式拼接数组槽作观察，规避既有 aggregate state forwarding
  无驱动问题；参考状态/动态写仍为数组，该限制和检查见正式合约。

实际验证全部通过项目 Makefile，日志在 `ptmp/firrtl-ingest/F05/`：

| Make 命令 | 结果 | 日志 |
| --- | --- | --- |
| `make test_wolvrix test_firrtl_state test_firrtl_comb test_grh_register_write test_grh_to_grhsim` | 最终 73/73 CTest、四份 state 及三份组合模型、register-write 1/1、GRH→GrhSIM 3/3 全部通过 | `final-checks.log` |
| `make test_grhsim_cpu_st_cpp` | 生成 CTest 1/1 和 154 项模型用例编译运行通过 | `cpu_st_cpp.log` |
| `make run_grhsim_cpu_st_cpp GRHSIM_CPU_ST_CPP_JOBS=8` | 完整 CTest 重生成后，最终 154 项模型用例再次通过，退出码 0 | `cpu-final.log` |

命令带 `WOLF_ENV_SOURCED=1`；完整构建使用
`CMAKE_BUILD_PARALLEL_LEVEL=8`，TMPDIR/CCACHE_DIR 指向本阶段 tmp/ccache，
定向入口沿用各模块 Makefile 约定。生成与消费同一模型目录顺序执行，
产物沿用 `wolvrix/build/artifacts/`。F03 冻结输入及 manifest 未修改；
memory/effects、混合链接、完整 node CSE/nonsink 利用继续按 F06–F09 推进。

## F06：memory、效果及目标版本构造

交付：

- 实现标准 mem 和目标使用的 cmem/smem/mport，明确 clock/enable 推导、
  latency、mask、read-under-write、冲突及越界语义，复用数组状态和流水寄存器。
- printf/stop/assert 及所需 intrinsic 映射到现有效果机制，保留触发条件、
  参数采样、顺序与终止行为。初始化和随机化纳入输入身份。
- 按清单处理 layer、Probe/引用与 annotations。未知且影响功能/观察的构造
  明确失败；验证层启用配置可追溯，不做无条件删层或展开。
- 完成不含外部模块的目标 FIRRTL 模块运行；外部引用保留明确绑定请求，
  不通过 blackbox-guard 伪装成完整可执行设计。

验证入口：新增 `make test_firrtl_memory`、`make test_firrtl_effects`；
复用 `make test_transform_memory_read_retime`、`make test_grhsim_cpu_st_cpp`。

退出条件：memory 时序与 mask 记分板通过，effects 的次数/顺序可核验；F00
目标矩阵里除跨语言链接外的必要构造完成，并且没有静默语义降级。

实施记录（2026-10-31）：已完成。memory、效果与冻结目标模块运行及最终
全量复验通过。
逐项证据与执行支持边界见 [F06-acceptance.md](F06-acceptance.md)。
实现提交为 wolvrix `60ee737`，node provenance 修复为 `8f4a4a4`，均位于
`grh/firrtl-ingest`。

- 标准 mem 与 CHIRRTL cmem/smem/mport 使用统一的 Memory/MemoryPort
  描述；Bundle 拆字段，Vector 保留 shape，depth 是最外层。复用普通
  kRegister、数组读写端口及流水状态，不引入后端专用 memory opcode。
- 延迟/read-under-write、独立时钟重叠、同钟别名、并发写冲突、mask、
  越界、depth-one 零宽地址与 Bundle rdwr 统一模式均有独立记分板。
  FourState 回归直接观察 X，TwoState 投影仍由既有转换显式选择。
- printf/stop/assert/assume/cover 和目标 ifelsefatal 使用既有 SystemTask；
  compiled driver 对照旧值采样、效果顺序/次数、精确输出及终止状态。
- layer 显式选择并记录 metadata；Probe 使用无条件且唯一完整的 define，
  忽略 invalidate 并拒绝聚合 connect 绕过。接口保留待解析的 Probe ABI。
- 五类冻结 annotation 使用严格 schema，DontTouch 保留符号，inline SV
  payload 保留到 F07；未知可观察语义失败，实例具名请求外部实现/模块绑定。
- 原始 SimTop 文件中的 Queue2、138-bit SRAM 和 JTAG 三个无外部依赖
  模块通过完整后端运行；JTAG 启用 Verification.Assert 并校验 fatal。
- node verifier 允许死 node 留在共享字面量上的 provenance；非字面量
  无 root 的活计算仍拒绝，直接回归及 JSON 往返覆盖这一区别。

新增工作流入口为 `make test_firrtl_memory`、`make test_firrtl_effects` 和
`make test_firrtl_target`；证据日志位于 `ptmp/firrtl-ingest/F06/`。
定向最终命令 `make test_firrtl_memory test_firrtl_effects
test_firrtl_node_attributes test_firrtl_target` 退出 0，日志为
`final-boundaries-target.log`；全量最终命令 `make test_wolvrix
test_transform_memory_read_retime run_grhsim_cpu_st_cpp test_firrtl_memory
test_firrtl_effects test_firrtl_parser_inputs verify_firrtl_inputs` 退出 0，
日志为 `final-acceptance.log`。结果为 75/75 CTest、154 个 CPU 模型、
37 个 memory 模型、8 个 effects 模型、输入校验 4/4 和冻结身份复验通过。
F07 混合链接、F08 完整 node CSE 和 F09 node-aware nonsink 仍待实施。

## F07：混合 SV/FIRRTL 读取与链接

交付：

- 完成 `read_sources` 和 `read_firrtl` 及 Python native 注册，旧 `read_sv`
  继续有效；请求一次性覆盖两种语言并事务式发布。
- 实现 FIRRTL extmodule → SV 的 defname/类型化参数 specialization，和
  SV → FIRRTL 的接口签名声明，支持交替实例化依赖的去重与递归检测。
- 两类源端口通过显式 ABI adapter 对接；测试扁平端口、聚合端口、flip、
  嵌套数组、signedness、位布局、宏/include 和参数派生端口宽度。
- 收集目标使用的 blackbox 路径/资源/内嵌 SV annotation，将内容作为真实
  SV 源交给 slang，并保留依赖身份；签名声明不进入普通空模块 lowering。
- 提供非标准外部绑定清单及具名诊断；DPI/host 实现走真实效果调用机制。
  原型签名声明最后必须全部被绑定或作为错误报告。
- 完成多 source owner 生命周期、依赖清单、session 失败不变性和重复读取。

验证入口：新增 `make test_ingest_mixed`、`make test_ingest_python`；
复用 `make py_install`、`make test_grhsim_flow`、`make test_wolvrix`。

退出条件：FIRRTL top → SV → FIRRTL 和 SV top → FIRRTL → SV 均可仿真；
两组参数生成不同正确实现，未解析/重复模块和端口错误不发布半成品 design。
这里不能仅以“两个 parser 都执行过”作为混合支持证据。

### 实施记录（2026-10-31）

实现和完整证据见 [F07-acceptance.md](F07-acceptance.md)；公开合约见
[mixed.md](../../wolvrix/docs/ingest/mixed.md)。本阶段已落实：

- 请求级模块注册表与依赖遍历，FIRRTL实例直接落GRH，SV保持slang elaboration；
  接口声明不作为空行为实现，参数wrapper在导入真实实现后删除。
- 两向交替层次、跨FIRRTL源的显式绑定、类型化参数及等价specialization去重；
  端口名/方向/位宽/逻辑域/shape检查，等宽布局和符号差异采用显式view。
- 路径/资源/内嵌SV annotation按可达extmodule收集；所有schema仍验证，
  依赖保留内容身份，未使用payload保留pending，读入失败不发布design。
- 多owner诊断使用自有坐标，clone保留owner；层次展开为node身份逐级追加
  instance path。F08完整node CSE与F09 nonsink消费没有提前纳入支持声明。
- 11个编译混合模型及负例通过；最新Python包8/8、全量CTest76/76、
  checkpoint流程2/2和生成模型通过。原始香山ClockGate混合路径、Queue、
  SRAM和JTAG四个目标以及冻结输入身份通过；CPU154模型最终顺序回归通过。

工作流和日志位于 `ptmp/firrtl-ingest/F07/`，验证均通过Makefile入口。
Wolvrix 实现提交：`ad4d9a2`（feat(ingest): link mixed FIRRTL and SystemVerilog sources）。

## F08：GSIM 模式完整 node CSE 和属性保真

历史阶段合约：下述强隔离、根保留及 GSIM 门槛已实现并验收；F09.0
修订其默认行为和配置，不能据此继续限制普通 primitive CSE/重写。

交付：

- 审计 XMR、mux-tree-fold、write normalize、memory retime、hier-flatten、
  普通 simplify/CSE/DCE、grh-to-grhsim、全局仿真优化、phase/sink split 的
  重写入口，传播根映射和 node 作用域；禁用分图前的跨 node 内部 op 共享。
  再精确比较功能、完整类型及依赖。等价类分析与实际物理合并分开，上游
  等价但未合并时，下游仍可利用其等价事实。
- 首版合并门槛固定为等价组规模 ≥5、结果位宽 >256 或某成员后继数 >1；
  统计命中和保留原因。数组/状态/效果及无法证明完整的区域不进入整体合并。
- 将 pass 放在 converted 阶段的局部优化之后、phase/sink split 之前；
- 明确整体合并后的多源身份、根指向输入、多结果、packing、alias 和 DCE
  规则；origins 不授予跨 node 融合权限。优化策略和执行配置随 checkpoint
  保存，旧的全局 primitive CSE 图不能补标签后冒充新策略输入。
- 建立每 checkpoint 的 source node 可用性报告，区分合法简化与信息丢失。
  store/load、clone、rename/ID 重排后可以重建同样的候选区域。
- 对大模型检查 attrs 的存储/分配成本：intern 可复用身份，持久化仍是标准
  attrs；禁止每个 pass 复制完整上游来源闭包。统计 key 重复量及报告大小。

`make inspect_firrtl_node_retention`；复用现有 `make test_grhsim_transforms`、
`make test_grhsim_flow`、`make test_grhsim_readable_store`。

退出条件：真实 FIRRTL 的完整 node 和作用域可追溯；4/5 个等价 node、
256/257 bit、1/2 个不同后继的门槛边界通过，等价未合并的下游判等正确。
公共内部子树不会提前被抽取，hash 碰撞和功能差异不误合并；同模块两实例
的不同输入不误判。JSON 往返、幂等与配置检查通过，SV 原有语义回归通过。

### F08 实施记录（2026-10-31）

Wolvrix 实现提交：`5f31043`。

已完成完整node signature/hash精确判等、独立等价分析/门槛合并、多源根/成员
传播和 source-node policy/inventory/retention。普通生产重写及全局仿真优化
按源作用域保守保留；XMR和ROM/RAM retime补齐结果根/output重绑专项。
converted局部优化后执行，off/gsim配置、revision和generation identity随
checkpoint保存；所有stage恢复、旧policy/改配置拒绝及幂等通过。

inspect_firrtl_node_retention` 通过，完整 CTest 78/78；组合/时序/memory/
effects/11个混合编译模型、8个选定CPU模型、Python 3+8+3、HDLBits001
普通SV/GrhSIM均通过。RenameTable自包含层次2230源nodes，gsim合并8个，
所有checkpoint missing=0；JSON节点信息增加约1.46MB，报告2504bytes。
该测量不代表整机或仿真提速。详细审计、命令、成本和边界见
[F08-acceptance.md](F08-acceptance.md)，日志位于 `ptmp/firrtl-ingest/F08/`。
该历史节点尚未实施 F09；当前软提示实现见下一阶段。

## F09：统一 node 构建与 nonsink 分图

状态：2026-10-31 已完成 F09.0–F09.5。详细规则及例子见
[F09-plan.md](F09-plan.md)，实际验收见 [F09-acceptance.md](F09-acceptance.md)。
已撤除 F02/F08 的 node 优化屏障，以 op 软关联参考统一 nonsink 分图。
当前 F09.6 设计：有 FIRRTL 提示按提示、无提示按 MFFC 形成统一 node；
supernode 在 Node DAG 上按 node 数分组，不感知内部 op 数/work。它取代
前次“单 node 超 work 预算豁免”的方案。已实现并验收，见
[F09.6-acceptance.md](F09.6-acceptance.md)。以下 F09.0–F09.5 表及记录是旧 v2 的历史行为，
不用于验收新的两层分图。

node 表示 op 上可选、多对多的来源关联。普通 simplify 不因该关联限制
CSE、inline、重关联、折叠、mux/bit packing/写归一化和 DCE；维护不了的
提示可以降级/清除，不能靠 kAssign 载体或保活根阻止优化。新流程以优化后
真实 op 图为准，按提示/MFFC 形成统一 node，再按 node 数组合完整 node
为 supernode。共享和结构冲突在 node 构建层解决，不交给上层按 op 切片。

F09.0–F09.5 的历史交付：

| 子步骤 | 交付 | 退出条件 |
| --- | --- | --- |
| F09.0 撤除提示屏障 | 修订 schema/policy、根/retention、多成员合并；审计普通和 GrhSIM 的 CSE/inline/annotated 短路，明确旧 node CSE 配置迁移 | 关闭独立提示消费者时，有/无标注的普通优化图一致；无额外 kAssign，无 node 保活/源作用域限制 |
| F09.1 关联索引 | 从当前 ops 建立允许相交、不完整和无根的有界提示集合 | 共享 op/phase copies/不同实例/Vector 正确，不按相交关联传递 union；正常提示消失不报语义错误 |
| F09.2 软提示分图 | 同一 op 引擎以提示生成候选及确定性 tie-break，固定旧 cost | 同 node 拆分、跨 node/语言合并和忽略提示均通过；真实预算相同，off 复现基线 |
| F09.3 独立成本改进 | 两条路线共用 bytes/重算代理，必要时试验独立有界亲和度 | 提示/成本/亲和度分别消融，不凭来源猜活动率，发布与额外求值可计数 |
| F09.4 owner 与 clone | 最终 leaf、合法融合、bounded clone、叶内 simplify 和调度依赖重建 | source key 不新增屏障、不授权跨实际 owner 共享；effects、旧值、writer prerequisite 和预算一致 |
| F09.5 配置与验收 | Make/Python、版本/恢复迁移、报告与真实代表模块 | 0%/部分/完整提示覆盖和 SV/mixed 回归通过；采用/忽略/降级与元数据成本可审计 |

已实现的 firrtl-nodes=off|prefer|auto 只控制分图是否参考提示，原型默认 off。
它不改变普通 simplify，也不删除来源或关闭既有语义检查。现有
不完整候选跳过。GSIM 门槛不再控制 primitive CSE；旧 schema/policy 拒绝恢复。

验证入口：复用现有 make test_grhsim_virtual_partitions、
make test_grhsim_transforms、make test_grhsim_flow、node pipeline 和
CPU/mixed 检查；已新增 make test_grhsim_firrtl_nodes、
make inspect_firrtl_partitions。全部入口通过项目 Makefile 运行。

历史退出条件（F09.0–F09.5）：首先在测试中移除一份图的 node 非功能信息，
关闭独立提示消费者，验证普通优化结构一致且行为正确；然后固定同一份
已 simplify checkpoint 的 attrs、cost、clone、leaf 和 trace，只切
分图 off/prefer。覆盖跨 node 公共子表达式共享、重关联、根消失且无载体、
DCE、重叠/非凸提示、超预算 node 切分、交错语言、Vector、phase/sink 和
效果。每 op 唯一 owner、quotient 无环、真实激活/发布正确；不以源 node
完整率或节点变少作为退出标准。SV/FIRRTL 前端性能另行比较。

### F09 实施记录（2026-10-31）

F09.0–F09.5 已完成；详细矩阵、命令、报告口径及限制见
[F09-acceptance.md](F09-acceptance.md)，日志位于 `ptmp/firrtl-ingest/F09/`。
Wolvrix 实现提交：`7e51d14`。

- node schema 2 / soft-node-v2，普通 CSE 不带源作用域；根可丢失、不加
  carrier、不保活。普通及完整生产流水的有/无标注规范化结构对照通过。
- 现存 op 的多对多 members 进入有界索引；off/prefer/auto 共用 op DAG，
  prefer 只排等权 coarsening/同成本 segment，非凸/重叠/无根/超预算可拆。
- legacy/bytes、leaf fusion、单轮 bounded clone 独立开关；clone 包含所有
  支持常量的 work，要求 varying input 已到达目的执行 owner。实际 owner、
  phase/effects、writer prerequisite 和 SinkSchedule 约束保持。
- Python/Make/XS/reemit 接入选项、v2 恢复检查和 snapshot 报告。旧 source-node
  checkpoint 要求 re-ingest，旧 nonsink 八字段配置要求从 split 重启。
- 全量 79/79、Python flow 4 项及 10 份 SV restart 编译模型、FIRRTL 组合/
  状态/memory/effects/mixed 编译执行、冻结目标 Queue2/SRAM/JTAG/ClockGate
  和 HDLBits001 通过。新增非凸提示、幂等报告重放、正向 clone 回归通过。
- RenameTable 六组均使用完全相同 split checkpoint，nonsink 639 ops，
  提示覆盖 270 ops。prefer/legacy 与 off/legacy 都为 13 SN，提示被切分
  数 420→416，但 consumer bytes 5044→5071。bytes 为 109 SN；Queue2
  compute 调用 356→551。未宣称加速，默认维持 off/legacy/unfused。

### F09.6 当前实施记录（已完成）

2026-10-31 已完成；wolvrix 提交 007c097。完整 CTest 79/79、Python
4+16+1、10 个阶段恢复编译模型、FIRRTL/mixed 编译执行与 HDLBits001
均通过。RenameTable 在相同 split checkpoint 下为 off 359 nodes /
prefer 382 nodes，两者均 4 SN；Queue2 默认容量 compute 均为 356。
完整命令、日志与限制见 [F09.6-acceptance.md](F09.6-acceptance.md)。

| 步骤 | 交付 | 退出条件 |
| --- | --- | --- |
| F09.6a | 提示区域构建 node，剩余区域按 MFFC；解决共享与真实语义冲突 | 实际 op 归属唯一、node 边界不受 op 数/work 限制，两前端同一合约 |
| F09.6b | 统一 Node DAG 上按 node 数分组，max-supernode-nodes | 每 node 权重为 1；大小 node 等价计数，K/K+1 容量正确 |
| F09.6c | 新配置/恢复身份，移除旧 work-cap/fusion 耦合；依赖与 SinkSchedule | 旧阈值不静默换单位，新恢复/调度及行为正确 |
| F09.6d | Make/Python/mixed、透明性、RenameTable/Queue2 及可选 clone 验证 | 两层统计清楚、普通 simplify 不回退，实际性能如实记录 |

F09 是分图机制和代表模块验证，不替代 F00/F10 的整机依赖/差分、F12 的
ingest 性能专项或 F11
的正式吞吐、compile wall/RSS 消融。当前默认 auto/legacy/128 nodes，
直接落实有提示按提示、无提示按 MFFC；不据此宣称性能收益。

## F10：香山集成和差分正确性

交付：

- 将混合读取接入 `scripts/wolvrix_xs_grhsim.py` 和共享 flow，输入清单只包含
  FIRRTL 及真正需要的 SV 辅助实现，避免重新读取重复的 FIRRTL 生成 SV。
- 新增独立香山 Make 入口及输出目录，复用现有 harness/NEMU/workload，
  纯 SV 入口继续可用。构建 FIRRTL 仿真器本身不依赖生成 SV。
- 新增 FIRRTL-only 输入生成/检查入口，只需 Chisel 输出和必要 SV 资源；
  审计 Make 传递依赖，不沿用强制检查 `XS_SIM_TOP_V` 或
  `check_xs_aggregate_rtl` 的 SV 路线，避免间接调用 firtool。
- 先做 RenameTable、ROB 和 memory 代表模块的两路线比较，再做整机初始化、
  短前缀和 CoreMark100k，逐步启用 node prefer 模式。
- 核对 DPI、assert、初始化和观察配置，记录效果调用差异；新前端不自动
  继承旧迁移过程中针对特定版本批准的例外。
- 验证实际 FIRRTL/SV 跨语言调用都完成绑定，node 信息在 flatten 后仍可用。

验证入口：新增 `make xs_firrtl_inputs`、`make xs_firrtl_grhsim_emu`、
`make run_xs_firrtl_grhsim_emu`；复用现有 `make run_xs_ref_emu`、
`make run_xs_grhsim_emu` 和必要的 XS 组件 Make target。

退出条件：相同设计配置下混合路线可完成无 CIRCT 的读取至 emu 构建，固定
100k/NEMU 及必要模块差分通过；所有未解释行为差异解决后再进入性能结论。

实施中（2026-11-01）：独立 mixed/Chisel-only、harness 快照及 build-only
入口已接入；全量 native 79/79 和相关生成模型回归通过。full16 在
1332.641 秒完成冻结整机输入的 mixed ingest，后在 flatten 长时间未返回，
验证批量 inventory 修复后主动中止并启动 full17。full17 读取/配置及此前
共享 pass 通过，flatten 时因持续内存增长、swap 近耗尽主动中止，退出 130；
未观察到 OOM kill。源图存储修复通过定向、79/79 及 mixed 编译执行回归，
已安装并在 full18 重试；该次已完成 mixed ingest、flatten 及 flatten 后
52 个假环的全部修复，GRH 验证通过，随后因 checkpoint 保存时的内存增长
主动中止，退出 130；正在修复 JSON 文件存读的内存峰值，尚未构建/执行整机 emu。
JSON 文件存读修复后，全量 80/80、Session/工作流及各阶段 checkpoint 重载的
生成模型编译执行通过；已安装并在独立 full19 重试，整机退出条件仍待完成。
full19 mixed ingest 在 1289.608 秒完成，423 个候选环全部为假环且修复；
严格配置 44/44、输入/harness/flow 一致性 50/50 和 143 项 provider 源码
检查通过，当前进入共享 GRH 优化，最终模型/emu/两路线运行仍待验证。
随后整机 flatten 在 2727.420 秒完成，flatten 后 52 个假环全部修复，
GRH 验证通过；pre-simplify checkpoint 在 159.493 秒成功发布，共
56,437,233,305 bytes。随后按用户新要求立即终止超出 20 分钟的生成进程，
原 session 退出 130，停止位置为 simplify；尚无最终模型、emu 或运行结果。
后续 FIRRTL→C++ 总生成时限为 20 分钟，超时强制杀死；不通过阶段恢复
重置总计时，也不原样重跑仅 ingest 就超过上限的配置。
随后独立的 full20 连续实测中，mixed ingest 为 896.914 秒，xmr-resolve
为 34.554 秒，第一轮 mux-tree-fold 为 191.367 秒，
register-write-normalize 为 50.230 秒；第二轮 mux-tree-fold 在硬超时边界
被 SIGKILL，Make 返回 137。没有发布 flat/final GRH、整机 C++、emu 或
运行产物。默认两轮 mux 顺序保持不变，F10 继续实施中。
后续显式 bringup 的 full26、full27、full28 也均在完整 producer 的
20 分钟硬截止处被 SIGKILL，停止位置为 hier-flatten。full28 的 mixed
ingest 为 895.472 秒；仍无整机 C++/emu/运行产物。随后修正 dense map
共享端口的首次映射语义，并减少静态 bounds scaffold、未使用 wire mask、
不必要的 flatten 名称映射及重复节点 key qualification；验证和下一轮
整机结果见 F10-plan，未将这些改动视为整机完成证据。
full29 mixed ingest 已降为 588.498 秒，Rob lowering 操作数降到 5,830,973，
仍在 flatten 触发同一个 20 分钟 SIGKILL。随后先验证显式关闭可选 node
注解的功能 bringup：81/81、shared flow、on/off 各 4608 次实际 C++ scoreboard
及 56 项工作流检查通过。full30 的 mixed ingest、flatten、comb-loop-elim、
flat store 和转换分别为 388057、218300、37757、97076、38041 ms；
完成 7 轮仍均 `changed=1`，七轮合计 381786 ms，该 pass 未完成，
完整 producer 在 2026-11-01 07:04:29 UTC 到达 20 分钟硬截止并被
SIGKILL，Make 报 Error 137。无整机 C++、emu 或整机运行结果，F10 未跑通；
详细阶段计时及停止证据见 `full30-stop-reason.txt` 和 F10-plan。
分图后 simplify 和 clone，保留转换验证、拆分、分图/SinkSchedule 和 emit；
emit 后额外 JSON roundtrip 关闭。shared flow 5 项和 workflow 56 项通过；
backend optimized/bringup × annotations on/off 四组均实际编译执行，
每组 4608 次独立 scoreboard，四个输出 trace 逐字节相同。四组共同使用
GRH 七阶段 bringup，不能称作默认 full/prefer 对照通过。
full31 于 2026-11-01 07:06:55 UTC 从原始冻结 FIRRTL 在新目录开始，
在约 07:26:56 UTC 达到完整 producer 的 20 分钟 SIGKILL 硬截止；
输入、full27 harness、源码及加载库冻结已独立核对。两个拆分分别完成于
151669 和 147814 ms，在 nonsink 分区终止，Make 报 Error 137；仍无整机
C++、emu 或运行结果。后续显式省略非必要自动 JSON/text 导出，并仅合并
输入完全相同的重复分区 DAG 检查；必要验证和功能语义保留。不续跑
checkpoint 或用阶段恢复重置总预算；最终 full/prefer 与正式性能对照继续未完成。
随后 full32 关闭自动 flat/final JSON、整图文本和 source comments，保留
readable names/frames、identity 和所有必要验证；81/81 native、shared flow
5 项、workflow 57 项及四组 rename 模型各 4608 次执行检查通过后，从同一
冻结 FIRRTL/full27 harness 于 07:33:11 UTC 完整重跑。mixed ingest
389656 ms、flatten 251875 ms、comb-loop-elim 37792 ms、memory-init-check
7373 ms、转换 39590 ms，两个拆分分别为 149841 和 108937 ms；52 个
flatten 假环全部修复，无真环。nonsink 分区运行约 205 秒以上仍未完成，
约 07:53:12 UTC 被完整 producer 的 20 分钟 SIGKILL 终止；内部 Error 137，
外层于 07:53:14 UTC 返回 2。本轮没有自动 flat/final/text 输出，也没有
整机 C++、emu 或运行结果。完整计时见 F10-plan 和 `full32-stop-reason.txt`。
full33 只在显式 bringup 的 comb-loop 后、memory-init 前增加单次既有
`dead-code-elim`，保持声明锚点和必要 guard，不启用全 simplify，不改变
默认 full，无原生代码改动或新安装。shared flow 5 项、workflow 57 项及
四组状态模型各 4608 次实际执行检查已通过，输出 trace 一致；随后于
07:54:34 UTC 从原始冻结 FIRRTL/full27 harness 在新目录启动单次 20 分钟
完整生成，硬截止约 08:14:35 UTC。其余 flags 与 full32 相同，启动前
已冻结生产源码/库。实际 mixed ingest 389466 ms、flatten 224039 ms、
comb-loop-elim 37602 ms、raw DCE 126359 ms、memory-init-check 24460 ms、
转换 37413 ms，两个拆分分别为 134398 和 100509 ms；转换计数为
401484 operations、169336 states，并非全图 op 数。52 个 flatten 假环
全部修复。nonsink 分区仍未完成即被单次 20 分钟 SIGKILL 终止，内部
Error 137，外层于 08:14:36 UTC 返回 2；无自动 flat/final/text、整机
C++、emu 或运行结果。完整计时和证据见 `full33-stop-reason.txt`。
raw DCE 未改善总进度，bringup 撤回为七阶段。full34 的 shared flow 5 项、
workflow 57 项及 backend default/skip/one-round × annotations on/off 六组
状态模型编译执行通过，各 4608 次检查，五次 trace 比较全部一致；六组均
使用 raw GRH 七阶段 bringup，不替代默认 full/prefer 验收。原生库未改变。
full34 于 08:16:37 UTC 从原始冻结 FIRRTL/full27 harness 在新目录完整
recover/phase/clone 保持关闭，其余 flags 同 full33；硬截止约 08:36:38 UTC。
本轮实际 mixed ingest 385066 ms、flatten 217892 ms、comb-loop-elim
37667 ms、memory-init-check 18687 ms、转换 48030 ms；单轮 simplify 总计
233906 ms（round 213082 ms、fold/share 181695 ms，`changed=1` 按限制
尚未收敛）。两个拆分为 48482 和 36201 ms，nonsink 分区完成 108280 ms，
随后 sink 分区未完成即到达 20 分钟 SIGKILL；内部 Error 137，外层
08:36:39 UTC 返回 2。52 个 flatten 假环全部修复，无真环。无自动
flat/final/text、整机 C++、emu 或运行结果；完整记录见 `full34-stop-reason.txt`。
full35 只切现有 bytes 成本模型和 `readable_names=False`，沿用 raw GRH
七阶段、converted 单轮 simplify，其它 flags 同 full34，不新增原生优化。
readable frames 保持 True，生产原生实现/库均未改变。shared flow 5 项、
workflow 57 项，以及 default/skip/one-round/one-round-bytes × annotations
on/off 八组实际编译状态模型已通过，各 4608 次检查、七次 trace 比较一致；
bytes/short-names CLI 无自动 checkpoint 也完成编译执行 256 个输入值。
这些组件结果不构成默认 full/prefer 或整机通过。full35 外层于
08:39:21 UTC 启动，在用户拒绝缩减优化后于 08:57:33 UTC 主动 SIGINT
中断，退出 130，停于 sink 分区；不是超时。该路线已撤回，后续保留
完整默认 pass、simplify 轮次、packing/masked-OR/phase/clone 和校验，
只优化实现。仍从原始 FIRRTL 完整开始，共用一个 20 分钟 SIGKILL
截止，不恢复 checkpoint 或分段重置预算，F10 仍未跑通。
完整默认配置的 full36 于 09:43:49–10:03:49 UTC 按时 SIGKILL，退出
137；flatten 396.894 秒，已完成阶段合计 1171.053 秒，停在 grh.verify，
尚未进入 simplify 或 emit。实现优化已有严格 fixture A/B 和 native/编译
执行回归，但不构成整机完成，详见
[pass-optimization-20261101.md](pass-optimization-20261101.md)。
代表模块差分、原始 SV 的独立 100k/NEMU 及真实
LoadUnit lowering 的机器码成本证据见 [F10-plan.md](F10-plan.md)、
[F10-components.md](F10-components.md) 和 [F10-replacer.md](F10-replacer.md)。
这些结果不替代 native 整机退出条件，F10 保持实施中。

## F12：FIRRTL ingest 性能专项

2026-11-02 用户决定：以保留完整语义的 ingest 优化初版收尾，检查明显的
重复工作后移除临时插桩并提交。20 分钟整机目标不再作为本次初版提交门槛，
下文阶段实验记录保留历史上下文；收尾版 ingest 293.761 s，完整图 hash/诊断对照与 Make 门禁通过，
最终收尾证据见专项计划。


F12 先于 F11 执行，专门修复 FIRRTL/mixed ingest 的输入成本。当前完整路线
约 514–517 秒，纯 SV 对照约 45–49 秒；两者差异必须拆成 parser、类型和
语义 lowering、GRH 构建以及 mixed link，不能把整段时间笼统归因于 SV。

计划与验收详见 [F12-ingest-performance-plan.md](F12-ingest-performance-plan.md)。
该专项固定原始 FIRRTL、辅助 SV、harness 和库身份，建立按阶段和 module 的
低开销 profile，先解释至少 95% 的 ingest wall time，再逐项优化解析/索引、
lowering/GRH 构建和 mixed link。所有优化必须保持完整语义、annotations、
诊断、确定性顺序、roundtrip 和现有回归；不允许关闭 pass、减少 simplify、
恢复 checkpoint 或把阶段测量当作整机通过。

已实施 F12.0/F12.1 的第一版：`WOLVRIX_FIRRTL_INGEST_PROFILE=1` 输出
index/validate/parse、接口推导、lowering、事务和 top-20 module 计时；
`make benchmark_xs_firrtl_ingest` 保存固定 manifest、RSS、diagnostics 和
profile 日志。已实施的首个候选在接口推导到 lowering 之间复用 ModuleBody，
每个 module lowering 后释放；设置 `WOLVRIX_FIRRTL_PARSE_CACHE=0` 可运行严格
无缓存 A/B。小型 fixture 的 parse 调用从每 module 3 次降为 2 次，GRH/JSON
阶段 hash 保持一致；香山整机 profile 已完成：缓存开启 486.2 s、关闭
514.6 s，主要成本为 interface resolve 86.0 s、lowering 321.3 s 和 linked
design verify 51.8 s；重新安装扩展后的 self-time 复跑为 484.0 s，阶段为
resolve 85.2 s、lowering 320.3 s、verify 51.2 s。首轮香山数据还显示
`resolve_module_calls=28,461`，即
9,487 个 module 在固定点推导中完整重跑 3 轮；top-20 的 resolve 时间是递归
包含子模块的 inclusive time，不能直接相加。profile 现已增加 `resolve_self_us`；
width/Reset 依赖 worklist 已验证能减少无关重跑，lowering 继续拆分 source
location、expression/access、leaves、GRH 建立和 annotation 成本。该结果仍需
F12.5 正确性验收。已完成的 SrcLoc 单扫描候选
将同一 `Range` 的两次 `Source::position()` 合并，整机 profile 降到 452.8 s，
其中 lowering 为 290.1 s；随后完成的 width/Reset 依赖 worklist 将 profile 降到
409.2 s，resolve 调用从 28,461 降到 9,818；`make test_wolvrix` 81/81 和
`make test_xs_firrtl_workflow` 59/59 通过，图/属性/诊断未见变化。加入
Semantics 内部 leaf cache 后，历史 profile 为 378.8 s（resolve 46.7 s、
lowering 254.4 s、verify 49.6 s），同一 manifest 的无 profile 复测为 381.4 s，
峰值 RSS 72,129,188 KiB。随后对 source line map 和 schema-ready 做了单因素
A/B：source line map profile 为 329.499 s，schema-ready profile/no-profile 为
327.163/329.988 s，均未保留。当前保留的 operation operand reserve 候选 profile
为 324.235 s（resolve 47.490 s、lowering 199.633 s、verify 49.403 s），无
profile 三次为 319.421 s、324.111 s 和最终清理后二进制的 322.146 s；峰值 RSS
分别为 72,105,260、71,269,820、72,098,572 和 72,117,672 KiB。证据位于
`ptmp/firrtl-ingest/F12/operand-reserve-profile/`、
`operand-reserve-noprofile/`、`operand-reserve-noprofile-repeat/` 和 `final-noprofile/`；撤回证据位于
`source-line-index-profile/` 与 `schema-ready-*`。SrcLoc、Lowerer leaf cache、
canonical node write、worklist 和容量预留均保留完整检查与 annotation；comb/state/
memory/effects 局部回归及 81/81 CTest 通过。上述为历史记录；最新实际安装库
身份校正和单因素测量见专项计划，不能从未刷新 Python 安装库的历史候选推断
性能收益。最新无分配 canonical key 校验候选三次无 profile 为
297.350/298.779/297.960 s；完整 41,790,354,702 字节 JSON roundtrip 的
SHA-256 一致，81/81 CTest 和指定 Make 功能门禁已通过。但后续全图对照发现
source-info 缓存悬空，旧图自洽 roundtrip 不能证明原文正确；上述性能仅保留为
历史记录。缓存已改为拥有字符串，并修复生成 SV 事务路径的非确定性。
最新直接提取 source-info 的固定 CPU 0 单因素 A/B 为 **305.431→290.600 s**，
完整 40,947,736,294 字节图 SHA-256、6,007 条诊断、依赖和 metadata keys
一致。81/81 CTest、指定 Make 门禁和 64/64 workflow 通过；候选重复计时、
最终 profile/no-profile roundtrip 和完整 20 分钟端到端验收仍待完成。

F12 的第一门槛是 FIRRTL/mixed ingest 降至 300 秒以内，伸展目标为 180 秒；
完整 FIRRTL→C++ 仍使用单个 20 分钟 SIGKILL 预算，最终是否通过以整机试跑为准。
证据目录统一为 `ptmp/firrtl-ingest/F12/`，构建和测试全部经 Makefile。

退出条件：阶段计时能解释至少 95% 的 ingest；baseline/candidate 的 GRH
identity、diagnostics、JSON roundtrip、mixed binding 和代表模块执行一致；
无 profile 正式测量可复现；完整整机试跑的停止阶段、RSS 和预算消耗有记录。

## F13：层次展平、GRH 化简与 core 数据搬运优化

状态：2026-11-02 已完成。五项实现、代码审查和指定正确性回归均通过；
未新增性能测量。
详细位置、实施边界和正确性要求见
[F13-grh-performance-plan.md](F13-grh-performance-plan.md)。

交付顺序：

1. F13.1：redundant-elim 改用仅校验错误的入口，避免无用的完整 node census。
2. F13.2：CF/DCE 使用借用接口，消除筛选前完整 Operation 快照和中间副本。
3. F13.3：常量清理直接查询端口标记和 users，避免逐端口扫描与 fanout 复制。
4. F13.4：展平直接构造并移动最终限定的 node attributes。
5. F13.5：增加 Graph 自用的 consuming freeze，避免复制后立即销毁 builder。

退出条件：五项实现经代码审查和相应 Make 正确性回归，功能、node 属性、
诊断、SrcLoc、借用生命周期和 freeze 失败契约保持一致；逐项登记实际提交
和验证结果。本阶段不要求新增性能测量，也不承诺量化加速或整机时间目标。
临时产物目录为 `ptmp/firrtl-ingest/F13/`。

实施记录：wolvrix `c134542659e46bc029d5485c82171d2c5304cb7a` 完成以上
五项及必要回归；同时保留跨 mutation 的邻接/value IDs/端口快照，修复
frozen view 首次 thaw 的借用生命周期。`make test_wolvrix` 为 81/81；
通过；最终 `make py_install` 后 `make test_ingest_python` 9/9、
`make test_grhsim_flow` 5/5 及全部生成模型编译执行/八组 annotations trace
比较通过。完整命令、逐项证据和 freeze 所有权边界见专项计划文末。
F10 整机和 F11 性能消融仍按各自退出条件推进。

完成后按用户新要求执行完整默认的单次 40 分钟整机测量：实际 2400.008 秒
已完成两轮，但该阶段仍未完成，仍未生成 C++。flatten 381.999 秒、普通 simplify 全阶段 1060.191 秒；
首轮由历史样本 999.972 秒降为 603.358 秒。完整配置/输入/库身份和测量边界
见 F13 计划末节，证据目录 `ptmp/firrtl-ingest/F13/full40m/`；不构成 F10 完成。

## F14：GSIM FIRRTL→C++ 性能基线

状态：2026-11-02 已完成。使用 `reference/gsim` 的现有 `compile` Make
目标，直接读取冻结 `SimTop.fir`，配置为 `dutName=default-xiangshan`，
默认 `--supernode-max-size=2`、`--cpp-max-size-KB=8192`。外层 Make/监督器
墙钟为 **778.590 秒（12 分 58.6 秒）**，GSIM 内部 `Timer.main().total`
为 758.455 秒，退出码 0。

成功生成 244 个 C++ 文件，C++ 字节数为 2,456,873,139，模型目录总大小
为 2,565,377,923 bytes；最大 RSS 为 106,753,048 KiB（约 101.8 GiB）。
本次只覆盖 FIRRTL→C++ 生成，没有编译生成的 C++ 或运行 emu。输入、工具
身份、完整命令和日志见 [F14-gsim-performance.md](F14-gsim-performance.md)，
证据目录为 `ptmp/gsim-firrtl/full40m/`。

## F11：性能消融、默认策略和正式交付

交付：

- 按 architecture §10 固定 A（SV + 普通 simplify + 提示 off）、
  B（FIRRTL/mixed + 普通 simplify + 提示 off）、C（同 B + 提示 prefer）。
  B/C 从同一优化后 checkpoint 分叉，保留相同 attrs/cost/clone/leaf 设置；
  不以旧 source-node 隔离的图充当 B。若独立整体 node 优化保留，再增加
  D 对照其开关；它不能通过阻止 primitive CSE 制造收益。
- 记录完整构建和各阶段 wall/RSS、属性成本、图规模、超节点/边界、生成代码
  与 text 大小，区分输入路线、完整 node CSE 和 node 分图带来的变化。
  A/B 含输入及分图前优化差异，不能全算成 FIRRTL 解析收益。
- 在正确性通过后，固定 CPU、单线程、无 PGO、seed、CoreMark100k 和 NEMU，
  A/B/C 及适用的 D 各测三次，轮换顺序。按耗时总和报告分图收益 B/C 和
  总收益 A/C；额外整体优化、共同成本改进、亲和度、leaf/clone 分别消融，
  保存完整配置及身份，不混入提示收益。
- 诊断结果用于解释边界与重算变化，正式计时不启用波形、profile 或额外计数。
  对重复测量噪声、资源回退和不同模块/活动的适用范围据实记录。
- 根据可重复的吞吐与构建结果决定 auto 默认，不能以 node 数下降替代运行
  提升；必要时保留 opt-in，并具体说明仍需改进的成本。
- 同步 `wolvrix/docs/ingest/`、`wolvrix/docs/transform/`、Python API、Make
  用法和本目录；保留源码、回归及可重放 manifest，不提交生成模型。

验证入口：新增 `make benchmark_xs_firrtl_ingest`、
`make test_firrtl_ingest` 汇总前述必要检查；最终复用 `make test_wolvrix`、
`make test_grhsim_flow`、`make test_grhsim_cpu_st_cpp` 和相关 HDLBits/XS 检查。

退出条件：原始需求的目录组织、无 CIRCT 读取、混合语言、聚合类型、属性
全流程传递、nonsink 实际利用及正确性全部有证据。性能结果可重放，并能
明确区分输入路线、完整 node CSE 和 node 分图收益；未测或未改善的项不能
写成已实现加速。

## 完成阶段时的记录模板

```text
阶段：Fxx
状态：进行中 / 已完成 / 阻塞（具体原因）
源码提交：主仓库 / wolvrix
输入与基线 manifest：
实际 Make 命令：
结果与退出条件：
日志及产物：ptmp/firrtl-ingest/Fxx/...
node 信息变化与正确性：
资源或性能变化（如已测）：
尚未完成的事项及下一阶段：
```

## F15：GrhSIM 性能路径实现

F15 的差距分析和实现记录见 [F15-grhsim-performance-plan.md](F15-grhsim-performance-plan.md)。普通 simplify 已加入逐图 dirty worklist；GrhSIM 分图维护 deterministic dirty-owner 传播并记录逐轮计数；node 属性验证使用 graph revision cache，flatten qualification 与 GrhSIM CSE 字符串使用 transient node-key IDs；FIRRTL transaction 通过 `FirrtlOptions::lowerThreads` 支持固定线程池，各 worker 直接写最终 owner 的 unpublished graph，并按原依赖顺序移动发布，不复制整图。`test_ingest_driver` 检查串行/并行完整 JSON 和诊断顺序，冻结香山输入已有同库 1T/2T 与 10T 到展平终点的实测。完整 FIRRTL→C++ A/B 仍待测。

2026-11-03 的 [ingest→hier-flatten perf 分析](F15-ingest-flatten-perf.md) 定位到
flatten 的 mimalloc 周期性全堆扫描，两项 collect 叶函数占 58.90% 用户 CPU；
另记录 ingest 字符串/符号表查找与前置 pass 的完整 Operation 快照复制。
本轮只新增诊断与报告，未修改 native 性能实现。

## F16：ingest 到 hier-flatten 的三项性能修复

状态：2026-11-03 已完成实现与验收。详细范围、源码落点和验收见
[F16-ingest-flatten-performance-plan.md](F16-ingest-flatten-performance-plan.md)，
完整结果见 [F16-ingest-flatten-results.md](F16-ingest-flatten-results.md)。

交付顺序：

1. F16.1：对照默认 mimalloc、提高周期扫描间隔和关闭 slang 全局 new/delete
   替换，选择适合大图构建的分配器策略；保留 slang arena 机制。
2. F16.2：前置 pass 先筛 kind、按需借用字段，消除完整 Operation 只读快照；
   保持跨 mutation 的数据生命周期和来源信息。
3. F16.3：减少 ingest/flatten 的重复字符串查找、hash 和临时分配，
   使用图内 ID 与显式跨图映射，保留符号、annotation 和诊断契约。

退出条件：三项逐项记录实现/实验处置、完整图及有序诊断对照、阶段耗时与
峰值 RSS；最终完成同配置重复计时和 perf 复核。范围截止于展平返回，包含
八个默认前置 pass，沿用 10T direct-publish 基线，不以 simplify 或仿真运行时
收益代替本阶段结果。构建、测试和测量均经 Make，证据目录为
`ptmp/firrtl-ingest/F16/`。

验收结果：基线和最终版各三轮连续前缀中位数 **513.804→308.525 s**，
缩短 **39.95%**，峰值 RSS 基本持平；三个变体的 ingest/flatten 完整图、
metadata、来源和有序诊断均与基线一致。C++ **81/81**、工作流 **71/71**
及相关生成模型门禁通过，最终 perf 完成。主要收益由分配器策略和只读快照
消除支撑；F16.3 额外整体提速未证实。最终前缀仍为 F14 GSIM 的 **4.033×**。


## F21：comb-loop-elim 后独立 DCE 与 SemanticTree 回收

状态：已完成（2026-11-07）。计划及最终实测见 [F21-dead-code-elim-plan.md](F21-dead-code-elim-plan.md)。

交付边界：

1. 复用现有 op/value 反向可达性 DCE，不引入 GSIM Node/ENode 活跃性分析；
   FIRRTL/mixed full 与 bringup 在 `comb-loop-elim` 后先做静态数组拆分，随后由共享
   仿真流程在 `grh-to-grhsim` 前执行一次 DCE，纯 SV 序列不增加该调用。
2. DCE 后按存活 op/value 的直接 SemanticId 回收无引用来源分支，保留祖先和实例结构；
   无定义 op 的存活 input 等边界不误删。批量重编号保持路径、列表顺序和重复项，
   SemanticId 不反向保活电路。
3. 独立 checkpoint benchmark 与 GSIM 首次 `RemoveDeadNodes` 对照；另以共同起始 K 的
   删除矩阵和共同存活 Node DAG 衡量删除能力，不以原始节点数单独判优。

验证入口：`make test_transform_dead_code_elim`、`make test_grh_semantic_tree`、
`make test_f19_semantic_json`、`make test_f21_dce_asan`、`make test_wolvrix`、
`make test_transform_comb_loop_elim test_firrtl_state test_firrtl_memory`、
`make test_xs_firrtl_workflow`、`make test_grhsim_flow`、`make benchmark_f21_dce`、
`make f21_gsim_collect` 和 `make f21_dce_compare`。新增工作流均先加入 Makefile 后执行。

实施记录（2026-11-06，持续更新）：

- SemanticTree 非破坏式批量压缩、Graph 来源池及长列表哈希重映射已完成；
  无回收时不改变 Graph revision。op operands/results 改为删除前借用只读 span，
  保持同一活跃性算法并减少临时分配。
- `test_transform_dead_code_elim`、`test_grh_semantic_tree`、`test_f19_semantic_json`
  和 `test_transform_simplify` 通过；ASAN 下 DCE/SemanticTree/JSON/FIRRTL 4/4 通过。
- 完整 CTest 修改前后均为 76/84，失败名单不变：`grhsim-sink-schedule-tests`、
  `transform-hier-flatten`、`transform-origin-attribution`、`firrtl-node-attributes`、
  `firrtl-comb`、`firrtl-aggregate`、`ingest-mixed` 和 `firrtl-node-pipeline`。
  其中 sink 项对应工作树已有修改，其余为旧 provenance/node 表示问题，无 F21 新增失败。
- FIRRTL workflow 为 67/73；仍只有旧 node 属性断言 2 项和中文 locale 断言 4 项失败。
  shared flow 的旧 policy/CSE 元数据断言单独记录，不混入 F21 的删除或性能结论。
- 消环及 FIRRTL state/memory 实际执行回归通过。原始 FIRRTL 连续入口 `f21_grh_dce`
  也已跑通，454 个 false loop 全部修复，独立 DCE 为 19.066 s（非正式计时样本）。
  全量 `post-dce` 的 op SemanticId 缺失为 0，
  8,391,980,862 字节 JSON 的 store→load→store 字节数和 SHA-256 完全一致。
- 最终 F21 native 三轮 DCE 墙钟为 16.348/17.090/16.354 s，中位数 **16.354 s**；
  analysis/op-value 删除/SemanticTree 回收中位数分别为 12.996/2.546/0.484 s。
  三轮删除集合与 2,414 个声明寄存器符号检查一致，RSS 增量中位数为 988,616 KiB。
- GSIM 三轮首次 `RemoveDeadNodes` 为 35.805/36.252/33.802 s，中位数 **35.805 s**；
  F21 中位数为其 **0.457×**，达到性能门槛。共同可解析的 7,242,278 个 K 中，
  双方删除 1,386,911、仅 GrhSIM 删除 681、仅 GSIM 删除 1,149,622、双方保留 4,705,064；
  本实验不支持 op 级粒度必然带来更多 Node 删除。共同存活 DAG 共同边 6,877,133，
  精确率 **99.9272%**、召回率 **99.9639%**，残余 SCC 为 0；最终数据见 F21 文档附录。
  证据统一放在 `ptmp/firrtl-ingest/F21/`。

后续审查修订（2026-11-07）：

- 新增独立 `split-static-array`，在 `comb-loop-elim` 后、独立 DCE 前对静态组合数组读按需成员化；
  支持 assign、arrayCreate、边界内 concat、静态位切片和 shaped mux，不复制 GSIM Node/ENode 活跃性分析，
  也不把 DCE 混入 simplify。
- 拆分与独立 DCE 默认 `keep_declared_symbols=False`，声明数组不再天然保活；显式 True 可恢复保护，
  其他 pass 的默认声明策略不变。端口、状态和外部效果边界仍按各自规则处理。
- 新小图覆盖声明数组默认删除/显式保护、多维索引、MUX、动态读拒绝、SemanticTree 和图并行；
  ASAN 5/5 通过。全量 CTest 为 77/85，新增测试通过，失败名单与修改前基线一致。
- 最终 post-DCE 为 19,250,843 op；split+DCE 单轮合计 76.172 s，GSIM 同阶段 87.332 s。
  GSIM 净多删 82,252 个共同 K；共同存活 DAG 精确率 90.2274%、召回率 93.2698%，收缩后无环。
  RSS 增量仍约 8.0 GiB，DAG 独有边和内存峰值均属未闭合项。
- §13 的组合数组初版 SimTop 删除矩阵、DAG、耗时及内存保留为历史结果；§9–§12 保留开启声明保护时的历史结果和归因。

拆分闭环复核（2026-11-08）：

- split 后直接保存 checkpoint，并与 GSIM 首次 DCE 前对照：4,832/4,832 状态族、58,255 个元素全对齐，
  双向多留/少留均为 0，映射问题为 0。增量 fallback 工作队列及回滚取消已加入实现和小图回归。
- 最终 post-DCE 为 18,242,935 op、7,137,638 个 SemanticTree 节点，自赋值为 0；4,771/4,832 状态族精确一致，
  仍有 332 个 GrhSIM 多留、16 个少留元素，所有差异族均已成员化，不再存在未拆聚合表示导致的差异。
- 共同 K 中双方删除 2,504,751、仅 GrhSIM 删除 46,623、仅 GSIM 删除 31,782、双方保留 4,659,122；
  GrhSIM 净多删 14,841。DAG 精确率 88.1968%、召回率 91.9049%，仍未完全对齐。
- 将顶点扩大为双方任一端保留的 4,737,527 个可映射 Node 后，收缩 DAG 总边为 GrhSIM 6,858,586、GSIM 6,880,937，
  GrhSIM 少 22,351 条（0.3248%）；共同边 6,012,126，两端独有边合计 1,715,271，净差不代表结构已经对齐。
- ROB 的 113,226 条 GrhSIM 独有边已逐条闭合：109,677 条 split 父数组两跳、7 条普通两跳、206 条长路径、
  3,319 条 split 语义归属、16 条动态数组索引及 1 条层次时钟边；没有发现 GSIM 删除活跃依赖而 GrhSIM 漏删的证据。
  该结论仅限 ROB，且不替代动态等价验证；新增路径工具回归 7/7，通过全有效节点分析排除了中间节点过滤造成的误判。
- 全部 1,715,271 条不重合边已按形成原因闭合：单边端点 381,133、split 父数组相关 938,942、其他中转/别名路径 289,650、
  非 split 父节点无路径 105,546。GSIM 无路径边中 516,153 条在两端 split 前均存在，GrhSIM 的 88,209 条无路径边在
  GSIM split 前均不存在；结果见 F21 §16 和 `ptmp/firrtl-ingest/F21/global-edge-differences/`，不将无路径直接判为语义错误。
- 全部 array-typed value 已对比：GrhSIM/GSIM 记录在 split 后为 629,573/16,063，post-DCE 为 128,636/7,858；
  DCE 回收 79.57% 的 GRH array value、81.29% 的 split 父数组相关记录。post-DCE 的 81 个形状差异均为退化维度或外层成员化，
  split 前 259 个宽度差异均为 GSIM 未知宽度。剩余主要是常量和赋值/mux 视图，不能直接按记录数推断动态成本，详见 F21 §16.3。
- 连续生产入口与冻结 checkpoint 的 post-elim/post-dce SHA-256 均一致。专项及 ASAN 5/5、工具 5/5 通过；
  CTest 77/85、workflow 67/73，失败名单与既有基线一致。没有新增整机 C++/emu 动态等价证明。
- CPU 2 无并行干扰的三轮中位数为 split 45.867 s、独立 DCE 57.075 s、合计 102.900 s；
  GSIM 同阶段合计 84.656 s，GrhSIM 慢约 21.6%。采样峰值 RSS 中位数约 38.7 GiB，第一轮约 34.0 GiB，
  不能把后续轮的 RSS delta 当成真实内存需求，也不能宣称性能优于 GSIM。
- 最新证据与性能见 F21 文档 §15，目录为 `ptmp/firrtl-ingest/F21/state-split-v13*`。

## F23：普通 GRH 后续优化 pass

状态：F23.1–F23.3 已完成当前安全子集；未运行 XiangShan 全图性能测试。

F23 的全部 pass 位于 `grh-to-grhsim` 之前，运行在普通、未分区 GRH 上。每个
优化 pass 都保留 operation/value 行，DCE 由流程在明确边界单独调用：

```text
dead-code-elim
→ expr-opt → used-bits → split-nodes
→ dead-code-elim
→ constant-analysis
→ dead-code-elim
→ alias-analysis → pattern-detect → common-expr
→ dead-code-elim
→ grh-to-grhsim
```

F23.1 的 `split-nodes` 只覆盖无符号 scalar 纯表达式的静态位段；寄存器、数组、
有符号和算术节点仍保持原表示。F23.2 的 `constant-analysis` 按拓扑顺序折叠
可证明常量的纯逻辑操作。F23.3 的三个 pass 分工如下：

- `alias-analysis` 重定向类型一致的 scalar `assign` 和完整静态 slice，并
  保留 node roots/SemanticTree provenance；
- `pattern-detect` 将 `(concat(high, low) == constant)` 展开为两个窄 equality
  与 `and`；
- `common-expr` 按 GSIM 的计数、宽度和 fanout 门槛共享重复纯 scalar
  expression tree，并合并代表的 provenance。

F23.3 的设计、参数、保守边界和测试命令见
[F23-alias-pattern-common.md](F23-alias-pattern-common.md)。F23 pass 的默认
声明策略是不把 `declaredSymbols` 作为保活根；需要保留声明时由外层 DCE/流程
显式传入策略。

## F24：XiangShan FIRRTL → GrhSIM 系统联调

状态：已完成（按用户2026-11-11最终验收口径）。正式顺序、阶段日志和门禁见
[F24-xs-firrtl-grhsim.md](F24-xs-firrtl-grhsim.md)，提交与清理边界见
[F24-correctness-checkpoint.md](F24-correctness-checkpoint.md)。

已完成的阶段准备：

- `xs_firrtl_pipeline_manifest` 生成合法的 22 阶段 manifest；`xs-firrtl-grhsim`
  目标依赖该 manifest，并通过 `XS_FIRRTL_STAGE_LOG` 写入每个阶段的 JSONL
  `start`/`done`/`failed` 事件。
- native/Python pass factory 接受 `grhsim-dialect-translate`、
  `split-event-and-output`、`split-nonsink-and-sink`、`partition-nonsink`、
  `partition-sink` 和 `comm-expr`，旧名称保留回放兼容。
- `partition-nonsink -firrtl-nodes=auto|prefer` 按 SemanticTree 的
  Declaration/Expression family 分组，Field/Element 归入所属 family，实例
  子树使用独立 SemanticId。`semantic-nodes=1` 额外保留声明结果值边界，
  不会把携带声明 provenance 的每个表达式 primitive 都切成独立 node。
  clone 保留 operation/value SemanticIds，v3 checkpoint 拒绝沿用，当前配置为 v4。
  `test_grhsim_firrtl_nodes`、四项 GrhSIM transform CTest 和
  `firrtl-semantic-tree` 均通过。
- JSONL 区分 `pipeline`、`verification` 和 Make 父进程的 `run` 事件；
  真实 mixed 模型及 flat resume 的工作流测试 78/78 通过，恢复后完整执行
  256 个输入的独立记分板验证。
- 已重新冻结默认 SV/默认单线程 Verilator CoreMark 100k difftest 基线：Host **152.190 s**，
  端点 `238535/99996/100001/0x80000cde`；实际 binary `threads()` 返回 1，
  binary/workload/NEMU 前后哈希一致，见 F24 的 `verilator-default` 证据。
  提交 trace 与 FST 独立采集通过，二者的 231568 条提交记录逐字节一致。
- v7 已通过 dialect conversion（14.140 s；422 detectors/46 joins），在 sink
  partition 阶段触发 systemd-oomd（scope 160.2 GiB），没有正常退出记录。
  后续全图生成/编译经 `xs_firrtl_resource_capped` 独立 cgroup，默认128 GiB、
  swap0，并继续保留 generation840 s/complete compile330 s 强制截止。

v14最终结果：显式ingest请求`invalid_policy=zero`、通用默认unknown，未改XiangShan
RTL；canonical22阶段pipeline825.050s、service826.294s<840s，fresh完整编译
payload305.71s、service305.837s<330s，activation含pulse保守上界965144≤2193888。
同一原始exe以NEMU通过100k窗口，231568条提交及周期/ROB/队列/写回与默认Verilator
逐字节一致。独立补充校验区分原trace postflight误报，原始失败状态保留。
性能运行在152.190s硬截止立即停止，最后报告70k，未达到100k；用户明确决定
停止继续性能优化、以正确性通过判定F24完成，故保留失败事实但移出完成门。
旧迁移/phase probe/M0脚本及Make入口已删除，临时大产物清理后保留本轮证据；
清理后小回归不冒充全图重跑，具体身份和日志见正确性提交记录。

## F27：从数组拆分建立逐 pass 原生演化证据

本节保留 F28 前模型的历史记录。旧 source-SID 离线采集、重放、审计和
benchmark 脚本及 Make 入口已退役；当前新树和 pass 支持边界见 F28。

正式实现、测量和剩余边界统一记录在
[F27-node-evolution.md](F27-node-evolution.md)。首个接入点为普通 GRH 的
`split-static-array` 和 GSIM 的 `splitArray`（含 optional split），不将后续
DCE 或 GrhSIM 分区称为已接入。

最新验收进一步要求：从 **pass 前全部物理节点 + 原生 trace 载荷**独立重放
完整后态，再逐字段与 actual after 核对；两端比较 trace 与最终节点，覆盖
标量、状态、memory、辅助节点及数组。新增 `native-field-delta.v1`，after
仅作 oracle；旧 source-endpoints／fingerprint-only 全量证据不满足此标准。
原生载荷及原因由正常 C++ pass 记录，外部消费者只重放／审计，不生成对应。

- 两端 pass 现场输出统一 JSONL：前后物理库存、源身份与 projection、实际
  split／rewrite／retain 等步骤、稳定原因及唯一边界事件。删除／替换／合并
  通过显式前后关系表达；归并后保留原始 steps，不用名称后缀推断。
- GRH 正常流程自动维护状态成员 current／next 与静态数组读的 source binding；
  trace 默认关闭也执行这些修复。动态 indexed writer 单列实际写贡献，不伪装成
  整数组值或静态成员。GSIM 修复共享 memory 地址表达式的多个 owner 漏事件。
- 独立消费者只核验原生证据，不参与对应关系生成。Make 入口为
  `capture_semantic_evolution`、`audit_native_semantic_evolution`、
  `audit_semantic_evolution`；回归入口为 `test_native_semantic_evolution`、
  `test_semantic_evolution_audit`、`test_semantic_evolution_integration`，以及 GSIM
  既有 `test-node-evolution`。
- 小图数组具体成员对应从 4/8 提升到 8/8；整机结果按正式文档的全量 trace、
  独立库存核验、来源守恒与跨端指标分别记录，不把小图比例外推到整机。
- 此前 SimTop 两端来源覆盖审计与 8,105,337 个来源组的跨端比较已完成，库存／
  事件闭合及各自来源守恒违例均为 0。2,100,649 个 GSIM 数组具体成员中，
  1,324,236 个有 GRH 同坐标投影，774,494 个仍有 wildcard 几何覆盖，剩余
  1,919 个按零宽、memory-next 与普通 next 模型差异单列；不把几何范围存在
  说成类型或行为等价。精确分类、失败证据和原生修复见唯一 F27 文档。
- 新版完整重放已通过 35 个原生 trace 及四个跨端普通流程用例；两端整机
  `all-live` trace 已重新采集，GRH 为 68,044,130→69,644,738 实体、GSIM 为
  7,829,556→9,635,014 Node，未解释变化为 0。两端整机独立完整字段重放均已
  complete／valid，共核对 79,279,752 个 after；整机跨端联合比较也已 complete／valid。
  独立重放、真实 before 差异归因、
  `unaligned-nodes.tsv` 及最终整机完成状态统一记录在 F27 第 9 节；不把旧覆盖
  审计的完成状态替代新版完整 oracle／闭包核验。
- 全节点比较新增 `trace-groups.tsv`：按事件前后来源并集覆盖 delete-only，
  无来源事件逐端列为 unanchored；事件基数与成员关系分别闭合。reader 37 项、
  comparison 后续扩展到 55 项回归通过，完整已记录 steps／geometry／引用进入
  独立比较，`full_comparison_status` 联合终态与 trace 结果；旧摘要不能替代它。
  更新后的普通 producer 重新采集四个真实用例，914 before＋162 mutations
  精确重建 956 after，54 个原生事件全部纳入。正常 pass 修复整数组 writer
  直接复用 data／mask 叶子时遗漏成员来源的问题；GSIM 来源 counterpart 从
  106/112 增至 108/112，但联合完整相等仍为 0/956。精确重放通过与跨端
  字段对齐分别记录，尚未核实的字段不计作相等，证据见 F27 第 9.5 节。
  同源别名的 delete-only 事件也纳入存活节点的联合判定；单侧删除负控与
  双侧匹配正控通过。四图 cached-v6 复核结果不变；旧整机跨端运行已中断，
  修复后的 `replay-full-cross-v2/` 已 exit0、complete／valid：全部 79,279,752 个
  后态、75,873,686 个前态及 2,321,461 条唯一事件均计入。GSIM 原生来源
  counterpart 为 8,854,534/9,635,014（91.90%），完整 trace＋终态联合通过
  仍为 0/79,279,752；全部未通过 node／op 在 `unaligned-nodes.tsv`，真实
  before 差异归因及解释边界见 F27 第 9.6 节，不能把未核实说成功能错误。

## F28：SemanticTree 重构，先接通 ingest→flatten

状态：首阶段完成（2026-11-13）。唯一规划及实施记录为
[F28-semantic-tree-refactor-plan.md](F28-semantic-tree-refactor-plan.md)。

用户确定的新合约：树内部只表示路径；叶子只有一种具名 Node，显式包含实际
GRH op 集合；`hier-flatten` 同时展平 IR 与树，最终根直接连接全部 Node。
旧来源树六类 kind、来源投影覆盖和物理 op 总数都不能代替当前 Node 库存。

实施顺序为核心结构与不变量 → Graph 生命周期／JSON v5 → FIRRTL ingest →
xmr-resolve／hier-flatten → Python inspect 与消费者边界 → GSIM Init 对照及
冻结整机验收。成员关系在正常生产流程维护；共享 op、空 op 输入端点、真实
state/memory/effect 边界、端口别名与实例搬迁全部进入验收。

退出条件：flatten 后中间路径数为 0；Node-op 关系及边界引用完整、有效；
相关生命周期／往返／普通与全局 flatten 路径回归通过；以 Node 叶子对照 GSIM
Init 的实际 Node，输出全量库存、成员覆盖和双方差异。split 等后续 pass
不在首阶段完成范围。仅通过项目 Make 入口实施与验证，日志放在
`ptmp/firrtl-ingest/F28/`。

新 Path／Node 核心、正常 ingest／xmr／flatten、JSON v5、Python 统计与后续
pass 支持边界已实施；`make test_f28_semantic_tree` 最终回归 **22/22 通过**。
首轮六小图、最终混合 ABI 专项、GSIM Init 与最终 GRH ingest→flatten 全量
dump 均已完成；整机 7,671,189 个 Node 全部直属根，原生结构校验通过。
900 个 ABI helper 的成员归属在生产现场补齐；最终整机跨端库存核验及差异
清单完成，比较器回归 **20/20 通过**。GRH 99.967032% 有唯一 GSIM 候选，
66.247136% 在已配对 anchor 边界下类型／连接正规形相符；32.116247% 未核实、
1.603650% 存在表示差异、0.032968% 未配对。最终剩余 4,182 个无成员 op 均有
SV body／实际 DPI 引用证据，FIRRTL／ABI 范围未发现漏归属。
名称候选、结构相符和行为证明分别统计，不声称 Node 全部行为对齐。

提交前清理旧 schema 的离线脚本及失效入口，保留 F28 原生采集／只读比较，
共用 typed normalizer 改名 `semantic_bitvector.py`。原生联合回归22/22，
比较器20项及normalizer20项均通过；GSIM五组原生库存／trace回归通过。
生产计时模式三轮中位数99.063秒，排除外部校验、统计和JSON导出，见F28第9.8节。

## F29：Node 编辑、原生演化与公共交换格式

2026-11-14 提交的双端实现为 wolvrix **`fc92724`**、GSIM **`c2535b3`**，
与下述 F30 一同形成完整依赖链。设计及历史验收统一见
[F29-node-changes.md](F29-node-changes.md)。

正常 comb／split pass 自动维护 Node 的增加、删除、替换和成员归属；公共交换
包含静态 Node、connection 库存和 pass 现场 evolution。一次变换用两套库存加
一个演化文件表达，前后各自独立采集；消费工具只验证和比较，不替 producer
补造演化。GSIM 同样支持原生五文件导出、重建校验及静态插桩。

相关 Make 入口为 `test_f29_gsim`、`test_f29_exchange_gsim`、
`test_f29_exchange_pipeline` 和 `verify_f29_exchange`；双端原生回归、
真实 ingest/pass 的七个 fixture 及 trace 开关一致性已通过。完整香山原生
轨迹和库存已采集，旧 F29 数字保留在阶段文档，最新 F30 名称结果见下节。
各侧重建成功与跨端演化等价分别记录，不以名称候选替代身份或功能证明。

## F30：多维有序数组更新与 split 身份维护

实现与最新验收统一见 [F30-array-update.md](F30-array-update.md)。新增
`ArrayUpdate` 通过 `indexCounts` 描述多次、多维局部更新，接通正常 FIRRTL
ingest → xmr-resolve → hier-flatten → comb-loop-elim → split-static-array，
同步更新 GRH 定义、accessor/builder、验证器、持久化及原生 Node 演化。

本批提交统一两端公开名称规则：原始及已生成 Node 保持名字，冲突仅给新成员
追加后缀并立即预留，本 pass 已退休父名也不可重用。完整原始香山对照确认
GRH／GSIM **7,451,358 / 7,583,519** 个存活原始 Node 均无改名，前态名字和
后态 ID 集合均无漂移；五例已知原始身份误配全部消除，208 个公共路径重名
Node 降为 0。后态库存仍为 **9,328,200 / 9,635,014**，唯一名称候选为
**9,298,160 对，占 GRH 99.67796574%**；跨端演化及功能等价仍未证明。

本次 `make test_f30_array_update` **27/27**、`make test_f30_split_naming`
**10/10** 通过；通过 `make export_f30_gsim_split`、
`make benchmark_f30_pipeline` 从原始完整 FIRRTL 重新导出，GRH 原生 trace、
SemanticTree 校验及 `grh.verify` 成功，随后 `make check_f30_split_naming`
得到 `complete=true、passed=true、issues=[]`。本轮 evidence 保存在
`ptmp/firrtl-ingest/F30/naming-fix-20261114/`，数据与构建产物不入库。

用户已接受 v11 实测性能，原自动性能门失败记录保留；本轮带 guard、trace 和
校验的单次正确性诊断 comb＋split 为 **52.168 s**，split 硬上限仍按既有
GSIM 参考派生为 **91.808 s**，不替代正式性能验收。旧名称映射下连接差异
仍作为基线保留，本轮未重新计算更新映射的跨端连接差集，后端仿真性能未验收。

## F31：独立 DCE 与新 Node 库存对齐

状态：**已完成（2026-11-16）**。按用户要求在 v51 当前实现收尾，不再继续
逐项消除剩余差异。实现、历史过程和最终接受范围统一见
[F31-dce-alignment-plan.md §10.41](F31-dce-alignment-plan.md#1041-f31-完成最终-v51-库存与-dce-后对应占比)。

实现提交为 wolvrix **`e09a982`**、GSIM **`bb4ddb7`**，主仓库同步子模块版本、
公共交换 reader、持续复现工具和本节完成记录。

最终完整原始 FIRRTL 流程中，GRH before/after 为 **9,476,863 / 5,635,937** 个
Node；DCE 后 **5,617,898 / 5,635,937 = 99.67992900%** 在 GSIM DCE-after
库存中存在唯一规范名称对应。分母包含全部 GRH after Node；剩余 18,039 项中，
14,770 是 GSIM 已删而 GRH 保留，3,269 在原始 GSIM 库存中即无对应。此为静态
同名对应率，结构和功能等价不由该比例证明。GSIM after 为 6,020,694 个 Node。

13/13 套原生回归及冻结包 snapshot API 回归通过。通过
`ptmp/firrtl-ingest/F31/v51-helper-static-closure/Makefile` 的 test、install、
freeze、test-api、capture-grh、inventory 完成末次捕获与核验；最终指标复算入口为
`make -f ptmp/firrtl-ingest/F31/closeout/Makefile metrics`。未启 trace、未做 trace
校验，before 身份逐行相同、after 存活 ID/名字保持不变。

收尾保留完整原始双端基线、最终 v51 快照/冻结包/测试和小型历史报告，删除旧
大型 trace、快照、派生缓存、临时包及一次性脚本；清理约 **719.4 GiB**，F31
目录由约 736 GiB 降至约 17 GiB。三组历史诊断工具、专项测试和 Make 入口同步
移除，持续复现/回归基础保留。剩余别名和来源维护缺口以已知差异冻结。

## F32：两次 DCE 间四个 pass 的语义与性能对齐

状态：**2026-11-18按用户初步接受当前对齐结果及性能收尾**。保留package-v31，
联合20/20通过，停止本轮性能优化与差异追查；P4唯一同名率99.62505091%，
第二DCE删除GRH21,717 / GSIM121,487个Node，差额99,770尚未逐项归因。
严格全图语义证明与原定正式性能门未通过的记录保留，不改记为通过。

F32 的计划、退出条件、完整进展、前驱审核项和工具说明统一维护在
[F32-post-dce-pass-alignment-plan.md](F32-post-dce-pass-alignment-plan.md)。
本页仅保留入口，不再复制 F32 的计划和进展；最终接受范围、实现身份、数据与
保留限制见该文档 §9.36，支持矩阵见 §9.35。

范围为第一次 DCE（不含）后的 ExprOpt、UsedBits、SplitNodes 与第二次 DCE（含）。
前驱及 ingest 的语义修复仍须明确人工批准。
本轮按用户要求严格使用二值解释，集中修改后统一测试；历史四态证据不重标。

## F33：ConstantAnalysis 与第三次 DCE 对齐

状态 **F33.1–3 已通过有界功能验证，F33.4 首轮全图对照与 F33.5 首轮正式采样已完成（2026-11-18）**。
范围为第二次DCE（不含）→ConstantAnalysis→第三次DCE（含），仅两个pass、
Q0/Q1/Q2三界；AliasAnalysis、PatternDetect、CommonExpr与后端不在本轮范围。

分7步：冻结Q0与身份→GSIM参考/两倍守卫→组合常量和Node维护→状态/memory/效果
→第三DCE及全图功能对照→正式性能优化与验收→文档收尾。
功能测试先行，但任一对应pass运行达到GSIM同pass两倍预算仍未完成，立即终止
该轮并转该pass性能优化；回归并回到两倍内后恢复原功能步骤，不原地等待或加宽预算。
正式性能验收仍独立使用原定GSIM对齐门，不以两倍门代替。

F33.1–3 已交付显式二值组合常量、有序组合数组、新 Node 维护、初始化状态和
memory 归纳证明及实时守卫。原生3/3（含真实FIRRTL十步
状态oracle）、既有20/20、guard21/21、capture12/12通过。组合及状态/memory两个
fixture各完成三次GSIM独立新图batch16参考，GRH两pass均在2倍内并完整到Q2。
历史第三DCE超限触发native批次调用优化，失败产物保留；最终安装API6/6、flow2/2及
既有回归20/20通过，已完成本轮有界实施范围。
香山第三次 DCE 共回收 1,009,108 个 GRH Node。正式采样中，第三次 DCE 与连续
窗口通过，ConstantAnalysis 超出正式上限 0.956 秒。逐项功能归因与最终验收待完成。

唯一计划与后续进展入口为
[F33-constant-analysis-dce-alignment-plan.md](F33-constant-analysis-dce-alignment-plan.md)。
继承F32已接受结果及未证事项；前驱修复仍需独立明确批准。

## F34 第三次 DCE 后至第四次 DCE 对齐

**F34.0–F34.4 已完成。** 香山 R0 和 GSIM 功能预算已冻结，三个 pass 的专项回归通过。
以第三次 DCE 返回后的图为输入，依次执行 AliasAnalysis、
PatternDetect、CommonExpr 和第四次 DCE。香山全图报告五界双端 Node 总数、
唯一同名候选率和第四次 DCE 单独删除量。功能期执行逐 pass 两倍守卫，正式性能
分别核对四个 pass 和连续窗口。
[F34 计划](F34-post-third-dce-alignment-plan.md)

## F47 硬件计数器对照

2026-12-02 完成首轮分析。以主仓 `5ca1587` 下的 F46 R13 GRH 归档和
F43 GSIM 归档为起点，通过 `make --no-print-directory -f ptmp/firrtl-ingest/F47/Makefile perf`
复验完整提交轨迹与 UART，再对基础计数、前端及 I-cache 分别做两次配对采样。
三批用户态周期比均约为 1.68×，归一化指标及热点评估见报告。
[F47 报告](F47-perf-counter-analysis.md) · [采样证据](../../ptmp/firrtl-ingest/F47/results/runs/summary.json)

随后在同一 CoreMark 50k 上逐超节点记录运行次数，按唯一层级名配对
2,585,367 个 Node。GRH 超节点执行总次数比 GSIM 少 24.27%，同名 Node
继承所在组的次数后，投影总数少 18.38%。逐 Node 数据保留完整计数和
扣除启动对照的计数，经 `make --no-print-directory -f scripts/f47/Makefile node-activity` 复算。
[运行时汇总](../../ptmp/firrtl-ingest/F47/node-activity/comparison/summary.json)

随后按报告顺序累积实施五项发射优化。冻结分图上的最终版本以 26.15 秒完成
CoreMark 50k，相比同批 R13 的 34.485 秒减少 24.17%，主机周期减少 24.94%。
五轮完整提交轨迹和 UART 观测均复现已接受记录。 [逐轮结果](F47-perf-counter-analysis.md#累积实施与整机实测)

撤回同条件 Mux 合并，保留第 1、3、4、5 项。四项版 CoreMark 50k 的墙钟均值为
27.080 秒，同批五项版为 26.665 秒，R13 为 34.535 秒。四项版较五项版多退休
4.20% 的指令，分支预测失败少 1.74%，完整提交记录与 UART 校验通过。 [复测结果](F47-perf-counter-analysis.md#撤回同条件-mux-合并后的复测)

完成数组写入即激活及同条件 Mux 的成组准入修正。两版均通过 CoreMark 50k 提交轨迹和 UART 校验。数组修正版墙钟较原四项版增加 6.67%，加上修正的 Mux 合并后退休指令减少 1.76%，墙钟变化 −0.11%。 [实现与验证](F47-perf-counter-analysis.md#两项修正的实现与验证)

完成数组提交分档、同下标写口优先链、按表项切块及 64 位置位分派。关闭同条件 Mux 合并的 512 字节分档版复测为 26.785 秒，比同批数组修正版快 6.48%，接近原四项版的 26.695 秒。优先链、按表项切块和 64 位分派在逐项配对中均增加整机周期。七个整机版本均通过提交轨迹和 UART 校验。 [实施与配对结果](F47-perf-counter-analysis.md#巨型超节点数组提交分档与分派实测)

## F59 R05：两层直接条件派发与整机性能上限

2026-12-13，R05 将事件模式的非空活动字和字内槽位改为升序条件派发。12 项回归、规则表、事件/local/shape 检查和 SimTop CoreMark 50k NEMU Difftest 全部通过，72,349 条提交与 35 条 UART 观测匹配。相关 Compute 派发函数的间接跳转审计由控制版 4,348 个字级和 161 个槽级降为零，但候选 `.text` 增长 12.49%，整机墙钟比 switch 对照慢 29.1%，性能判定未通过，默认保留 switch。此前该批对 GSIM、控制版和候选各采样三次，共九次；这一做法被纠正。

从本记录起，整机性能对照每项试验最多三次运行，所有版本合计计数。先做一次基线与候选比较，确认明确回退后立即停止，不再为凑中位数重复运行。仅在结论仍不明确且额外样本可能改变判断时使用剩余次数，任何情况下不超过三次。完整结果与证据见 [F59 R05](F59-zero-sample-scheduling.md#85-r05-两层直接条件派发)。

R05 字节派发复测采用同一份冻结分图。`gsim-byte` 使用 8 位活动字节、局部快照和升序直接条件分支，候选通过完整 CoreMark 50k 提交和 UART 比对。单次配对 `switch` 为 129.85 秒，`gsim-byte` 为 125.91 秒，耗时下降 3.03%。加入正确性运行后共三次整机运行。[字节派发复测](F59-zero-sample-scheduling.md#86-r05-gsim-字节派发复测)

## F60 R00：宿主指令和分支差距

2026-12-13，核对 F49 冻结 GSIM 和 F59 R05 `gsim-byte` 的 ELF。`make -f ptmp/firrtl-ingest/F60/rounds/R00/work.mk static` 显示静态指令和分支分别为 GSIM 的 2.35、4.71 倍。同文件的 `measure` 目标复跑同批 CoreMark 50k，各一次，两个冻结终点、UART 和五项计数覆盖均通过。退休指令和分支分别为 GSIM 的 1.83、3.04 倍，66.229 G 的退休指令差额中 13.59% 来自分支。复用现有二进制，未改动模拟器。[报告](F60-instruction-count-gap.md) · [证据目录](../../ptmp/firrtl-ingest/F60/rounds/R00/)

R01 用同一编译器比较五个同源模块，并复核 R00 冻结 ELF 的符号归属。整机 80.5% 的静态指令差额落在计算和派发函数；RAT 复核跨箱通知，ROB 复核跨段帧，LogPerfEndpoint 复核运行统计。固定整机分图省略统计，冷编译及发码校验通过，静态指令减 1,259,752 条，分支减 2,602 条。消融版未测动态性能。[静态归因](F60-instruction-count-gap.md#r01--代表模块的静态归因) · [证据目录](../../ptmp/firrtl-ingest/F60/rounds/R01/)

R05 完成四项静态／动态指令收敛：恢复 `registerReadArrayPort` 全图 `shareGraph` CSE 并在 Stage-2 优先本地化二读窄定址读口（`RAT` 保持 0 跨箱旧值槽，`ROB` 箱数 `−32.34%`）、窄叶标量 `mux` 单次条件 `__builtin_unpredictable` 提示、非统计构建默认省略 `perf_` 计数器以及静态描述符表驱动 `dumpState`（`init_dump` 静态指令 `−95.95%`）。CTest 7/7、生成模型比对 47/47、规则检查 84 条及 `dumpState` 逐字节校验通过。SimTop 从源清单生成 `368.48 s`、冷编译 `72.64 s`，72,349 条提交与 35 条 UART 零差异；静态总指令由 `22,996,245` 降至 `18,943,342`（`−17.62%`），同批配对 CoreMark 50k 动态退休指令 `145.547 G → 140.560 G`（`−3.43%`，较 R04 `151.835 G` 下降 `7.43%`），墙钟 `123.24 → 108.38 s`（`−12.06%`）。[R05 记录](F60-instruction-count-gap.md#r05--读口共享修复窄叶选择提示默认省略统计与表驱动转储) · [证据目录](../../ptmp/firrtl-ingest/F60/rounds/R05/)

R06（`outer`）优化 `gsim-byte` 扫描、内联布局与同字通知：`active_` 置于 `Impl` 偏移 0、零字节路径免栈写并上移单字整批门控与 8 B 空字快跳；`≤4 KiB` 未分段计算箱内联进字对齐 `~32 KiB` 批函数，剩余 `43,598` 个外提箱改用零引用值返回签名并紧邻调用批排放（`.text` 调用中位位移 `31.96 MB → 12.47 KiB`）；同字通知按编译期上界逐字节更新，跨字保持 8 B 写入以避免 Zen 5 STLI 转发冲突。CTest 125/125、生成模型比对 47/47、规则检查 84 条、RAT 动态计数快照及 ROB 20,049 拍回放全部通过。SimTop 复用冻结分图重发码 `19.63 s`、冷编译 `60.21 s`，Difftest 72,349 条提交与 35 条 UART 零差异；静态总指令由 `18,943,342` 降至 `17,326,325`（`−8.54%`，直接 `call` `−52.61%`、`ret` `−58.21%`），同批配对 CoreMark 50k 动态退休指令 `140.561 G → 130.064 G`（`−7.47%`）、退休分支 `−9.99%`、CPI `−12.56%`、墙钟 `116.06 → 93.95 s`（`−19.05%`）。[R06 记录](F60-instruction-count-gap.md#r06--gsim-byte-扫描快跳受限内联就近布局与同字字节通知) · [证据目录](../../ptmp/firrtl-ingest/F60/rounds/R06/)

R07（`abc`）在不变动 Stage-2 分图（`279,527` 箱）的前提下实现三项跨箱／箱内写路径收敛：跨箱标量逻辑常量传播与恒真写使能／全 1 掩码消除（整机 `select_logic` `463 → 522,766`、`38,528` 处恒真 `enable_1991` 清零）、`planGuardedWrites` 普通写不推进外部效果区间并向独立单写推广私有数据锥下沉（整机 `guarded_values` `+89.44%`，ROB 动态退休指令 `13.386 G → 10.067 G`、`−24.80%`，回放墙钟 `−26.18%`）、同箱多有序标量状态写归并单次判变提交（整机 `scalar_change_checked_writes` `−35.78%`，LogPerfEndpoint 分支失误 `−82.04%`、回放墙钟 `−48.53%`）。CTest 125/125、生成模型比对 47/47、规则检查 84 条及计数／溯源诊断全部通过；五模块合计静态指令降至 `3,038,080`（GSIM 的 `0.941×`）。SimTop 全流程生成 `368.56 s`、28 路冷编译降至 `54.87 s`，Difftest 72,349 条提交与 35 条 UART 零差异；静态总指令由 `17,326,325` 降至 `15,685,532`（`−9.47%`，静态分支 `−17.18%`），同批配对 CoreMark 50k 动态退休指令 `130.064 G → 114.885 G`（`−11.67%`）、退休分支 `−13.95%`、分支失误 `−14.33%`、墙钟 `93.89 → 91.76 s`（`−2.27%`）。[R07 记录](F60-instruction-count-gap.md#r07--跨箱编译期逻辑常量传播写守卫私有锥下沉与同箱多有序标量写归并) · [证据目录](../../ptmp/firrtl-ingest/F60/rounds/R07/)

R08（`abc32`）新增纯定址寄存器数组拆分与死读口清理（`S-26`，SimTop 拆 `4,912` 数组／`38,117` 叶，联动 `S-20` 删除约 `14.6 k` 冗余叶，分段箱 `329 → 303`、叶段 `1,588 → 1,422`）、窄标量状态读 A1 本地化（`P-06`）与跨状态 `same_guard` 32 根有界分组（`P-28`）、以及 `gsim-byte` `32 KiB / 64 KiB` 内联与批预算（`P-25`/`E-08`，外提 `compute_node` `35,590 → 1,898`）。CTest 125/125、生成模型比对 47/47、规则检查 85 条及 RAT 512 拍计数／溯源／位重组校验全部通过；五模块合计静态指令降至 `2,974,141`（`0.921×` GSIM），LogPerfEndpoint 回放非条件分支 `−55.73%`、墙钟 `−9.99%`。SimTop 生成 `395.86 s`、28 路冷编译 `55.56 s`，Difftest 72,349 条提交与 35 条 UART 零差异；静态总指令降至 `15,325,557`（`−2.29%`）、静态分支 `−4.91%`（直接 `call` `−42.26%`、`ret` `−70.71%`）、同批动态非条件分支 `−14.58%`；但新拆标量数组叶因 Stage-2 尚未对同唤醒源兄弟聚类（总超节点 `279,527 → 287,220`）使动态条件分支 `+5.96%`、同批 CoreMark 50k 墙钟 `73.69 → 74.87 s`（`+1.60%`，退休指令 `114.884 G → 116.810 G`），动态性能前沿继续保留冻结 R07（`61be3d67…`）供 R09 配对核验。[R08 记录](F60-instruction-count-gap.md#r08--纯定址寄存器数组拆分窄标量状态读本地化同守卫有界分组与-gsim-byte-32-kib-深度内联) · [证据目录](../../ptmp/firrtl-ingest/F60/rounds/R08/)

R09（`abc`）落地跨状态有序条件守卫元组聚合（`P-28`，覆盖 `1..8` 项全非常量条件守卫元组并排除自由运行状态）、`B1` 同唤醒源兄弟收缩 `mergeSiblings` 与 `B2` 唤醒指纹就绪定序（`P-31`/`P-32`，SimTop 接受 `168,946 / 168,949` 次兄弟合并）、多守卫共享写数据锥联合守卫下沉（`P-13`/`P-19`/`E-18`，`2..8` 写拥有者共享锥在最早目标前按 `1..4` 项规范使能析取惰性求值），并将 `S-26` 纯定址数组拆分上限收紧至 `64` 叶（SimTop 拆 `4,884` 数组／`32,889` 叶）。CTest 125/125、生成模型比对 47/47、规则检查 85 条及 RAT 512 拍计数／溯源／811 叶重组校验全部通过；五模块静态指令合计降至 `2,743,791`（`0.850×` GSIM，较 R07 `−9.69%`、较 R08 `−7.75%`），ROB 20,050 拍回放退休指令降至 `9.277 G`（较 R07 `−7.84%`）、分支失误 `−69.70%`、循环墙钟 `1.786 → 1.355 s`（`−24.14%`）。SimTop 生成 `424.88 s`（超节点 `279,527 → 210,070`、`−24.85%`，批函数 `4,331 → 2,910`）、28 路冷编译 `54.79 s`，Difftest 72,349 条提交与 35 条 UART 零差异；静态总指令降至 `14,353,666`（较 R07 `−8.49%`、较 R08 `−6.34%`、较 F59-R05 `−37.58%`，`1.466×` GSIM），静态分支 `1,116,971`（较 R07 `−17.16%`）；同批配对 CoreMark 50k 较冻结 R07 退休指令 `114.885 G → 104.906 G`（`−8.69%`，`1.323×` GSIM）、条件分支 `−14.22%`、其他分支 `−34.14%`、CPI `3.686 → 2.926`（`−20.62%`）、墙钟 `74.34 → 53.90 s`（`−27.50%`，较 F59-R05 `123.24 s` 累计下降 `56.26%`），`F60-R09`（`4bbfe195…`）成为新的冻结静态与动态性能基线。[R09 记录](F60-instruction-count-gap.md#r09--跨状态有序条件守卫元组聚合同唤醒源兄弟收缩定序多守卫共享写数据锥下沉与-64-叶拆分边界) · [证据目录](../../ptmp/firrtl-ingest/F60/rounds/R09/)

R10（`abc`）在冻结 R09 分图（`210,070` 箱）上完成四项纯 Stage-3 降级与分派优化：`2..64` 位标量常量臂 `mux` 无分支位掩码化（`P-13`/`E-12`）、窄标量 `replicate` 掩码／乘子化与含重复 1-bit 折叠的 `≤8` 项窄 `concat` 单表达式内联（`P-16`/`E-11`，SimTop `grh_c_assembly_` 行数 `1,452,478 → 437,601`、`−69.87%`）、`event-two-layer` `segmentMaxOps=4096` 与按有效非空白发射语句切段＋空段清零（分段箱 `338 → 196`、叶段 `1,572 → 916`、空段 `164 → 0`）＋不规则数组写取消 `noinline` lambda（`3,421 → 0`）＋`GRHFrame& __restrict__` 与段级 `grh_seg_active_mask_*` 局部累加（帧掩码内存按位或 `96,610 → 2,008`、`−97.92%`）＋大写组调用侧门控提升与段内守卫合并（`P-19`/`P-20`/`P-23`/`E-06`/`E-18`），以及 `gsim-byte` `p_compute` 多字批 `hasActivity<Words>` 调用侧预筛（`P-25`/`E-08`，`608` 处无预筛批调用清零）。CTest 125/125、生成模型比对 47/47、规则检查 85 条及 RAT 512 拍四模式逐字节校验全部通过；五模块静态指令合计降至 `2,584,876`（`0.801×` GSIM，较 R09 `−5.79%`，`RAT` `142,170 → 76,230`、`−46.38%`），ROB 20,050 拍回放退休指令降至 `8.977 G`（`−3.23%`）、分支失误降至 `16.96 M`（`−22.85%`，低于 GSIM `15.75%`）、循环墙钟 `1.358 → 1.247 s`（`−8.20%`）。SimTop 生成 `437.95 s`、28 路冷编译 `53.52 s`，Difftest 72,349 条提交与 35 B UART 零差异；静态总指令降至 `13,817,266`（较 R09 `−3.74%`、较 F59-R05 `−39.92%`，`1.411×` GSIM，`compute_segment` `−24.93%`、`ret` `−28.55%`）；纯净 16 GiB scope（`memory.events: max = 0`）同批配对 CoreMark 50k 较冻结 R09 退休指令 `104.906 G → 98.991 G`（`−5.64%`，`1.248×` GSIM）、退休分支 `−4.04%`（其他分支 `−12.43%`）、宿主周期 `−7.16%`、同批墙钟 `60.65 → 56.30 s`（`−7.17%`，闲置 L3 同批 `51.12 s`），`F60-R10`（`032e1acc…`）成为新的冻结静态与动态性能基线。[R10 记录](F60-instruction-count-gap.md#r10--多位常量臂-mux-无分支掩码化窄位组装单表达式内联分段与跨段帧治理及-gsim-byte-多字活动预筛) · [证据目录](../../ptmp/firrtl-ingest/F60/rounds/R10/)

R11（`abc`）在冻结 `210,070` 箱分图上落地 `Event`/`Output` 标量逻辑常量内联与值级 64 位字 `event_dirty_` 增量扫描（`P-15`/`E-06`/`E-14`/`E-19`/`E-22`）、值与状态驱动的增量 `output_dirty_`／`output_port_dirty_` 调度（`E-05`/`E-19`/`E-22`）以及 `gsim-byte` `p_compute` 对齐多字同门批／无 `⊤` 混门批调用侧事件门外提（`P-25`/`E-08`，跨 TU `has_event` 形参批 `638 → 2`、无事件轮外露批 `689 → 53`）。CTest 125/125、生成模型比对 47/47、规则检查 85 条及 RAT 512 拍四模式逐字节校验全部通过；`R11-A` 单独使五模块静态指令再降 `1.38%`（`2,549,099`）、ROB 20,050 拍墙钟降 `4.91%`（`1.241 → 1.180 s`），叠加 `R11-B/C` 后 ROB 退休指令骤降 `43.62%`（`8.977 G → 5.062 G`）、墙钟 `1.181 s`（`−4.85%`）。SimTop 生成 `439.01 s`、28 路冷编译 `53.39 s`，Difftest 72,349 条提交与 35 B UART 零差异；闲置 L3（`< 0.90%`）、纯净 16 GiB scope（`memory.events: max = 0`）同批配对冻结 R10，动态退休指令由 `98.991 G` 骤降至 **`88.884 G`（`−10.21%`／`−10.107 G`，仅 GSIM 的 `1.121×`）**、非条件分支 `−14.05%`（`−164.7 M`），但因 `Phase::Event`/`Output` 跨块标量 `if (next != destination)` 有分支脏位更新（`event_nba_eval` 静态分支 `2,981 → 38,721`）在 Stage-1 保护 `edgeDetect` 残留的 `8,224` 个重复检测器与子模块时钟复制链上每半拍翻转，导致动态条件分支 `+1.144 G`（`+17.02%`）、分支失误 `+609.9 M`（`+20.27%`），同批墙钟 `51.12 → 53.44 s`（`+4.54%`）；整机墙钟对照前沿继续保留冻结 `F60-R10`（`032e1acc…`）供 R12 同批核验。[R11 记录](F60-instruction-count-gap.md#r11--增量-event_dirty_output_dirty_-字位图调度相位逻辑常量内联与-p_compute-多字全门控批调用侧门控外提) · [证据目录](../../ptmp/firrtl-ingest/F60/rounds/R11/)

R12（`abc`）完成三项协同收敛：`Event`/`Output`/`Compute` 标量脏位无分支 `change_mask` 掩码化＋`has_event` `__restrict__`＋叶作用域局部脏字寄存器汇聚（`P-15`/`E-06`/`E-19`/`E-22`，整机 `23,940` 处原生标量脏位分支清零、`event_nba_eval` 静态指令 `−32.44%`、静态分支 `−42.37%` 至 `1,718`）、Stage-1 `sim::op::edgeDetect` 跨 1-bit `assign` 复制链及 CSE 规范化去重与有序左折叠 `bitOr` `fire` 门重建（`S-02`/`S-13`/`S-16`，整机 `edgeDetect` `8,645 → 421`、`−95.13%`，顶层 `726` 条主时钟复制清零，并联动多合并 `7,693` 个重复状态使状态槽降至 `171,301`、`StoreQueue` 标量状态槽 `8,412 → 2,862`）、以及 `Event`/`Output` `1..64` 位常量臂 `mux` 无分支位掩码化（`ROB` `Output` 三目提示 `7,274 → 622`）与 `p_compute` `≥4` 批 8 字缓存行级 `hasActivity<W>` 粗筛（`P-25`/`E-08`/`E-12`，整机 `2,430 / 2,910` 批纳入 `355` 组粗筛）。CTest 125/125、生成模型比对 47/47、规则检查 85 条及 RAT 512 拍四模式（41 端口逐字节一致、257 状态逐位重组、`missing=0`）全部通过；五模块合计静态分支降至 `247,475`（较 R10 `−2.61%`、较 R11 `−24.50%`），F54 ROB 20,050 拍回放退休指令 `5.253 G`（较 R10 `−41.49%`）、总分支 `322.22 M`（低于 GSIM `17.70%`）、分支失误由 R11 `65.53 M` 压回 `24.19 M`、循环墙钟 **`0.9290 s`（较 R10 `−25.33%`、较同批 GSIM `0.9664 s` 快 `3.86%`！）**。SimTop 生成 `431.70 s`、28 路冷编译降至 `51.93 s`，Difftest 72,349 条提交与 35 B UART 零差异；静态总指令降至 **`13,690,392`（较 R10 `−0.92%`、`1.398×` GSIM）**、静态分支 `1,104,069`（`−1.63%`）；闲置 L3（`< 0.93%`）、纯净 16 GiB scope（`memory.events: max = 0`）同批配对冻结 R10，**CoreMark 50k 动态退休指令降至 `75.883 G`（较 R10 `−23.34%`／`−23.108 G`，首次反超 GSIM `79.318 G` 低 `4.33%`！）**、退休分支 `7.193 G`（`−8.90%`、非条件分支 `−21.91%`）、分支失误 `2.907 G`（`−3.55%`）、同批墙钟 **`47.25 → 43.90 s`（`−7.09%`／`−3.35 s`）**，`F60-R12`（`ac910c45…`）成为新的冻结静态与动态性能基线。[R12 记录](F60-instruction-count-gap.md#r12--全相位无分支标量脏位掩码作用域局部寄存器汇聚stage-1-edgedetect-规范化去重与-eventoutput-常量臂-mux-掩码化p_compute-缓存行粗粒度快跳) · [证据目录](../../ptmp/firrtl-ingest/F60/rounds/R12/)

R13（`abc`）落地三项跨阶段深度收敛：Stage-1 死状态写口／读口逆向操作数回收＋同状态标量读端口别名转移判等＋`state` 内部 16 趟与驱动 8 轮不动点收敛（`S-20`/`S-21`，SimTop 第 6 轮以 `fixed-point` 收敛，净减 `175,130` 运算、`3,293` 状态、`3,609` 写口）、Stage-2 `1`-op 状态读 A1 免预算本地化＋`B1` 兄弟收缩后二次 `mergeDegreeOne`＋全内化纯状态读零装载成本（`P-06`/`P-31`，SimTop `A1` 副本 `71,973 → 225,981`、跨箱发布值 `−11.71%`、**超节点 `209,395 → 170,129` `−18.75%`**、单运算碎箱 `−69.01%`、单运算状态读镜像 `42,233 → 9,299` `−77.98%`、单读者窄直接镜像 `21,665 → 35` `−99.84%`）、以及 Stage-2/3 窄二态标量与单叶数组写无分支直存／`change_mask` 局部脏掩码化并保留 64 位纯自唤醒常使能标量判变例外（`P-17`/`P-18`/`E-18`/`E-19`，SimTop 命中 `163,152` 处掩码写＋`20,557` 处空通知直存，`if (next != grh_state_...)` `−73.32%`、`if (next != cell)` `−97.83%`）。CTest 125/125、生成模型比对 47/47、规则检查 85 条、分区槽位核对及 RAT 512 拍四模式逐字节／257 状态重组校验全部通过；五模块合计静态分支骤降 `15.83%`（`247,475 → 208,300`，`ROB` `−33.20%`、`StoreQueue` `−35.79%`）、读镜像 `−71.29%`，F54 ROB 20,050 拍回放分支失误较 `ab` `−11.29%`、循环墙钟刷新最低至 **`0.9257 s`（较同批 GSIM `0.9666 s` 快 `4.24%`）**，LogPerfEndpoint 回放墙钟降至 `1.1410 s`（`−2.69%`）。SimTop 生成 `462.21 s`、28 路冷编译刷新新低至 **`50.50 s`**（`2,224` C++ 文件），Difftest 72,349 条提交与 35 B UART 零差异；**`.text` 骤降 `9.06%` 至 `62,677,136 B`（`−6.24 MB`、`1.292×` GSIM）、静态总指令骤降 `7.81%` 至 `12,621,002`（`−1,069,390`、`1.289×` GSIM）、静态分支骤降 `30.85%` 至 `763,469`（`−340,600`）**；闲置 L3（`< 1.33%`）、纯净 16 GiB scope（`memory.events: max = 0`）同批配对冻结 R12，CoreMark 50k 动态退休指令 `76.207 G`（继续低于 GSIM `3.92%`／`0.961×`）、**动态退休分支骤降 `13.26%`（`7.193 G → 6.239 G`、`−954.0 M`）、分支失误骤降 `16.40%`（`2.906 G → 2.429 G`、`−476.6 M`）、宿主周期 `−14.05%`（CPI `3.671 → 3.142`）、同批墙钟 `49.06 → 41.92 s`（`−14.55%`／`−7.14 s`）**，`F60-R13`（`b2a63d42…`）成为新的冻结静态与动态性能基线。[R13 记录](F60-instruction-count-gap.md#r13--死状态锥级联回收与定点收敛状态读镜像箱零预算本地化二次度一收缩与窄状态写无分支-change_mask-掩码化) · [证据目录](../../ptmp/firrtl-ingest/F60/rounds/R13/)

R14（`abc`）完成三项跨阶段突破：staged 展平切至 `-sym-protect=stateful` 并在非检查点二态流水线向 `grhsim-simplify`/`grhsim-partition` 传入 `keepDeclaredSymbols=false`（`S-01`/`S-02`/`S-20`/`S-21`/`S-26`，独立化简与 JSON 检查点保留默认保护；SimTop C++ 无直接读死标量槽 **`11,476 → 2` `−99.98%`**、化简运算 **`5,168,286 → 3,982,846` `−22.94%`**、状态 **`168,008 → 134,133` `−20.16%`**、写口 **`356,988 → 312,432` `−12.48%`**）、Stage-2 全写槽／`Top` 窄状态读免预算本地化与受守卫私有写数据锥 `0.5×` 结构计价（`P-06`/`P-31`，SimTop 受守卫值 `529,382 → 686,378` `+29.66%`、跨箱发布值 `467,114 → 376,430` `−19.41%`、**超节点 `170,129 → 132,015` `−22.40%`**、单运算状态读镜像 `9,299 → 3,418` `−63.24%`）、以及单通知站点窄状态写无分支 `change_mask` 直通与内部二态无符号位宽写越界检查消除（`P-17`/`P-18`/`E-18`/`E-19`，`if (next != grh_state_...)` `28,458 → 7,634` `−73.17%`、`&& (idx < N)` **`26,999 → 2,213` `−91.80%`**、`if (true && (idx < N))` **`7,212 → 0` `−100.00%`**）。CTest 125/125、生成模型比对 47/47、多线程确定性 5/5、规则检查 85 条、17 份检查点槽位核对及 RAT 512 拍四模式逐字节＋跨拍反向闭包可达性证明（`759` 状态重组 `253` 可观测原状态零差异、`missing=0`）全部通过；五模块合计静态指令降至 `2,860,227`（`0.886×` GSIM，`RAT` `−12.19%`、箱 `−38.02%`，`StoreQueue` 箱 `−8.06%`），F54 ROB（`0.9224 s`，较 GSIM 快 `4.54%`、`a` 达 `0.9048 s`）与 LogPerfEndpoint（`1.1495 s`）动态安全门均通过。SimTop 生成缩短 `10.58%` 至 `413.30 s`、**28 路冷编译再创新低至 `46.37 s`**（`2,001` C++ 文件），Difftest 72,349 条提交与 35 B UART 零差异；**`.text` 骤降 `12.13%` 至 `55,076,940 B`（`−7.60 MB`、`1.135×` GSIM）、静态总指令骤降 `11.45%` 至 `11,175,577`（`−1,445,425`、`1.141×` GSIM，静态 `mov_load` `0.821×`、`mov_store` `0.923×` 双双低于 GSIM）、静态分支骤降 `17.16%` 至 `632,427`（`−131,042`）**；闲置 L3（`< 1.34%`）、纯净 16 GiB scope（`memory.events: max = 0`）同批配对冻结 R13，**CoreMark 50k 动态退休指令骤降 `13.07%` 至 `66.243 G`（`−9.964 G`，比 GSIM `79.318 G` 少 `16.48%`／`−13.074 G`！）、动态退休分支 `−13.91%`（`6.239 G → 5.371 G`）、分支失误骤降 `21.44%` 至 `1.913 G`（仅高出 GSIM `3.36%`！）、宿主周期 `−23.02%`（`229.84 G → 176.94 G`，`1.057×` GSIM）、同批墙钟 `40.56 → 31.02 s`（`−23.52%`／`−9.54 s`，仅 GSIM `29.38 s` 的 `1.056×`！）**，`F60-R14`（`c197387f…`）成为新的冻结静态与动态性能基线。[R14 记录](F60-instruction-count-gap.md#r14--展平端口与内部-declaredsymbols-去保活级联化简全写槽top-窄状态读本地化与受守卫数据锥折半计价单站点无分支状态写与无符号位宽写越界消除) · [证据目录](../../ptmp/firrtl-ingest/F60/rounds/R14/)

R15（`abc`，候选归档，保留 `F60-R14` 基线）实验三项改动：Stage-1 `S-14` `bitsView` 二态标量切片折叠（`DataPath_1` 单元素数组 `698 → 107`、超节点 `−29`、静态指令 `−820`；SimTop 单元素匹配行 `35,971 → 15,565` `−56.73%`）＋`S-26` 数组常量与同状态整组 `registerReadPort` 回流拆分及 16 轮不动点（SimTop 第 11 轮 `fixed-point`，多拆 `2,609` 数组、`memcmp` `−28.96%`、运算 `−1.25%`，但未限制多元素数组整组 `mux` DAG 规模使 `ROB` `2` 个 8 元素深 `mux` 数组复制 `8` 份，致 `ROB` 静态指令 `+2.73%`、动态指令 `+6.43%`）；Stage-2/3 无分支多写 `commitWrite` 全量／受限版均未过 F54 双模块门禁淘汰，`P-31` `common > 0` 收紧亦使 `StoreQueue` `+106` 箱、`ROB` 周期 `+2.26%`；`gsim-byte` `1 MiB` 批预算与 `2 MiB` TU 将批函数由 `2,042` 压至 `541`、`.cpp` 由 `2,001` 压至 `492`，虽使 SimTop 静态指令再降 `−0.75%`（`11,091,312`）、动态退休指令再降 `−1.34%`（`65.353 G`）、动态非条件分支 `−7.12%`、分支失误 `−2.94%`（`1.863 G`），但超大单批函数引发 `compute_dispatch` 栈写 `mov_store` `+14,155`、`.text` `+0.55%` 并溢出 `32 KiB` L1-I 使 CPI `+4.43%`（`2.3906 → 2.4966`）、28 路冷编译退化至 `53.07 s`（最慢 TU `34.97 s`）。CTest 125/125、生成模型比对 47/47、确定性 5/5、规则检查 85 条、RAT 四模式及 SimTop Difftest 全部通过；闲置 L3（邻核均值 `0.36%`）同批配对中，**`F60-R14` 实测达 `28.06 s` / `158.362 G` 周期（较 R00 GSIM `29.38 s` / `167.323 G` 少 `5.36%` 周期、快 `1.32 s`）**，候选 `F60-R15` 为 `28.59 s` / `163.161 G` 周期（`+1.89%` / `+3.03%` 回退），故工作树恢复并继续以 `F60-R14`（`c197387f…`）为活跃基线进入 R16。[R15 记录](F60-instruction-count-gap.md#r15--数组常量自保持数组拆分与-bitsview-切片折叠p-31commitwrite-门禁消融及-1-mib-多字批处理评估保留-r14-为性能基线) · [证据目录](../../ptmp/firrtl-ingest/F60/rounds/R15/)

R16（`abc`，候选归档，保留 `F60-R14` 基线）完成残余只读画像与三步消融：Stage-1 `S-26` 单叶数组通用标量化＋多叶排他自保持（`mux ≤ 4`、零外部逃逸）拆分与 `S-14` `bitsView`／数组 `MuxSlice` 折叠使 **SimTop 单元素状态数组 `1,532 → 0`（`−100%`）、`std::array<T, 1>` 行 `35,971 → 7,897`（`−78.05%`）、运算 `−146,093`（`−3.67%`）**，`ROB` `r14 → a` 静态指令 `−0.81%`、动态指令 `−0.87%`、`DataPath_1` 单叶行 `698 → 8`（仅 `MuxSlice` 对未决多叶数组臂发射回退 `sliceArray` 使 `RAT` `semantic_nodes` `1,445 → 2,884`）；Stage-3 单叶段无帧回退将 **SimTop `34` 个、`ROB` `11` 个单段伪帧箱清零，使 `compute_segment` 静态指令骤降 `−307,880`（`−17.71%`）、整机 `.text` `−3.12%` 至 `53.36 MB`（`1.100×` GSIM）、静态总指令 `−3.29%` 至 `10,808,121`（`1.104×` GSIM）、28 路冷编译创 `43.76 s` 新低**（且筛选测得 `256 KiB` 段源码预算在 `ROB` `3.86 s` 编译下可再减 `−23,951` 静态指令与 `−3.71%` 周期至 `0.8761 s`）；但 Stage-2 `R16-B`（输出可见及 `≤16` 箱 `P-06` 克隆，`copies` `+67,326`）向目标箱注入读先于写反依赖拆散 `B1/B3`（`ROB` 箱 `2,230 → 3,398` `+52.38%`、整机 `guarded_values` `686,378 → 648,027` `−38,351`），导致同批 CoreMark 50k 动态退休指令虽再降 **`−2.03%` 至 `64.896 G`（低于 GSIM `18.18%`）**，动态分支却 `+4.84%`、墙钟由同批 `F60-R14` 的 **`28.13 s`（`158.783 G` 周期，二次确认优于 R00 GSIM `29.38 s`）** 升至 `30.66 s`（`+8.99%`）。CTest 125/125、参考仿真 47/47、确定性 5/5、规则检查 85 条、RAT 四模式及 SimTop Difftest 全部通过；工作树恢复 `F60-R14` 并进入剥离 `R16-B` 的提纯版 R17。[R16 记录](F60-instruction-count-gap.md#r16--单元素数组全量标量化与-muxslice-下推输出可见16-箱状态读本地化负面效应定位及单叶段-grhframe-消除保留-r14-为性能基线) · [证据目录](../../ptmp/firrtl-ingest/F60/rounds/R16/)

R17（`ab256`）在剥离 `R16-B`、保持 Stage-2 分图与批预算不变的前提下完成两步纯净突破：Stage-1 `S-14` `bitsView` 顶层输入穿透与双臂纯标量 `MuxSlice` 折叠＋`S-26` 二态单叶数组全量标量化（含整读多写单叶 `keep-guards` 使能保护与有序 `combArrayUpdate` 选择展开）＋多叶数组常量与排他自保持（`mux ≤ 4`、零外部逃逸）拆分及 16 轮不动点（`S-14`/`S-19`/`S-26`，**SimTop 单元素状态数组 `1,532 → 0` `−100%`、`std::array<T, 1>` 行 `35,971 → 11,154` `−68.99%`、多拆 `3,950` 数组、`memcmp` `−26.09%`、超节点 `132,015 → 130,904` `−1,111` 箱**），叠加 Stage-3 单叶段 `GRHFrame` 回退消除与 `256 KiB` 段源码预算（`P-20`/`P-23`/`E-06`，**SimTop 单段伪帧箱 `34 → 0`、分段箱 `208 → 112` `−46.15%`、叶段 `1,039 → 737` `−29.07%`、段内 `frame.` 引用 `−31.13%`、`compute_segment` 静态指令 `−382,888` `−22.03%`**）。CTest 125/125、参考仿真 47/47、确定性 5/5、规则检查 85 条、20 份检查点槽位核对及 RAT 512 拍四模式逐字节＋反向闭包证明全部通过；五模块全线零退化，合计静态指令降至 **`2,815,432`（`−1.57%`、`0.872×` GSIM：`RAT` `68,112 → 64,470` `−5.35%`、`DataPath_1` 单叶行 `698 → 7`、`StoreQueue` 0 分段、`ROB` 静态指令 `−3.26%` 至 `1,177,331`）**，F54 ROB 20,050 拍动态回放退休指令 `−3.90%`（`5.010 G`）、**循环墙钟破 `0.90 s` 至 `0.8937 s`（较同批 R14 `−3.75%`、较同批 GSIM `0.9674 s` 快 `7.61%`！）**。SimTop 生成 `460.76 s`、28 路冷编译 `49.12 s`，Difftest 72,349 条提交与 35 B UART 零差异；**`.text` 降至 `53,490,427 B`（`−2.88%`、`1.102×` GSIM）、静态总指令降至 `10,827,833`（`−3.11%`／`−347,744`、`1.106×` GSIM，静态 `mov_load` `0.775×`、`mov_store` `0.867×`）、静态分支降至 `618,821`（`−2.15%`）**；闲置 L3（`< 0.40%` 均值）、纯净 16 GiB scope（`memory.events: max = 0`）同批配对冻结 R14，**CoreMark 50k 动态退休指令降至 `65.497 G`（`−1.13%`，低于 GSIM `17.42%`／`−13.821 G`）、动态分支 `−0.94%`（`5.320 G`）、失误 `−1.08%`（`1.894 G`）、宿主周期骤降 `−8.86%`（`160.77 G → 146.52 G`，CPI `2.427 → 2.237`，比 R00 GSIM `167.32 G` 少 `12.43%`！）、同批墙钟由 `28.47 s` 暴降至 `25.71 s`（`−9.69%`／`−2.76 s`，较 R00 GSIM `29.38 s` 快 `12.49%`／`−3.67 s`！）**，`F60-R17`（`4fee96a4…`）成为新的冻结静态与动态性能基线。[R17 记录](F60-instruction-count-gap.md#r17--提纯单叶数组全量标量化双臂纯标量-muxslice排他有界-s-26以及单叶段无帧回退256-kib-段预算整机墙钟-2847--2571-s-969全面反超-gsim) · [证据目录](../../ptmp/firrtl-ingest/F60/rounds/R17/)

R18（`abc`，候选归档，保留 `F60-R17` 基线）消融验证两项优化与分段预算：Stage-1 `R18-B`（`S-14` 私有非输出单叶二态数组到同宽无形状标量 `op::assign` 视图穿透与独占双臂纯标量 `MuxSlice` 折叠）在五模块零超节点扰动下将 **`RAT` 静态指令再降至 `64,317`（`−153` 条，`1.012×` GSIM）、SimTop `std::array<T, 1>` 行由 `11,154` 再斩半至 `5,860`（`−47.46%`）、超节点 `−76`（`130,828`）、`compute_segment` 静态指令 `−22,502`**；Stage-3 `R18-A`（`65..4096` 位二态标量持久槽 `grh_load_*` 缓存＋`limb64` 窄切片）在无分段 `65..128` 位双寄存器数据通路上使 **`DataPath_1` 静态指令 `−1.78%`（`−1,734` 条至 `95,536`）、SimTop 编译峰值内存 `−49.0%`、最慢 TU `15.80 → 10.66 s`**，并与 `R18-B` 合计把 **SimTop `.text` 压至 `53.30 MB`（`1.0985×` GSIM）、静态总指令压至 `10,789,044`（`−38,789` 条，`1.1019×` GSIM，距 `≤ 1.10×` 门槛仅差 `18,545` 条）**；但 `>128` 位及跨段 `GRHFrame` 宽 `grh_load_*` 拷贝叠加 `limb64(&grh_load)` 取址栈化使整机 `frame.` 引用反增 `+9,618`、`ROB` 静态指令 `+7,949`／动态指令 `+25.14 M`／最慢 TU `3.17 → 12.50 s`、整机动态指令 `+0.34%`（`65.497 → 65.717 G`），且整机配对采样期间受另一 CCD 共享内存干扰（同批 `F60-R17 → F60-R18` 虽为 `34.48 → 32.64 s` `−5.34%`、周期 `−4.50%`，但绝对水位高于闲置整机 `25.71 s`）。CTest 126/126、参考仿真 47/47、确定性 5/5、规则检查 85 条、RAT 四模式＋反向闭包及 SimTop Difftest 全部通过；工作树恢复 `F60-R17`（`4fee96a4…`）进入提纯冲刺 R19。[R18 记录](F60-instruction-count-gap.md#r18--宽-_bitint-持久槽缓存limb64-切片与单叶-opassign-视图折叠消融及跨段宽帧槽副作用定位归档候选保留-r17-为性能基线) · [证据目录](../../ptmp/firrtl-ingest/F60/rounds/R18/)

R19（`abc`）完成三项提纯优化并刷新性能前沿：Stage-1 `S-14` 单叶二态数组到标量 `op::assign` 视图与全标量消费者多读者包装折叠＋独占双臂纯标量 `MuxSlice`（**SimTop `std::array<T, 1>` 行 `11,154 → 5,860` `−47.46%`、超节点 `130,904 → 130,828` `−76`**）；Stage-3 `runtime_text.hpp::getWord` 小端 64 位字 `std::memcpy` 直读快路径＋`≤1024` 成员箱 `65..128` 位标量加载缓存并移除 `limb64`（**SimTop `runtime` 静态指令 `60,477 → 50,326` `−10,151`、`GRHFrame` 宽缓存为 `0`、`ROB` 最慢 TU `3.18 s` 且静态／动态指令双降**）；Stage-3 `E-21` 状态池 `.fill({})` 已覆盖的前导全零二态 `Constant`/非随机 `Fill` 初值省去并保留范围校验与池级 provenance（**SimTop `init_dump` 函数 `2,118 → 311`、静态指令 `65,645 → 28,959` `−36,686` `−55.89%`、编译 TU `1,993 → 1,926`、28 路冷编译 `48.41 s`**）。CTest 125/125、参考仿真 47/47、确定性 5/5、规则检查 85 条、40/40 检查点、RAT 四模式 `208,384 B`＋`759` 状态反向闭包（`missing=0`）、F54 `ROB`（动态指令 `−3.19 M`、较同批 GSIM 快 `6.57%`）与 `LogPerfEndpoint`（`−1.81%`、较同批 GSIM 快 `24.34%`）零差异及 SimTop Difftest 全部通过；**五模块全部单调缩减，合计静态指令降至 `2,803,925`（`−11,507` 条、`0.8687×` GSIM：`RAT` `64,217` `1.0108×`、`DataPath_1` `95,362` `−1.96%`、`StoreQueue` `687,427` `0.8017×`、`ROB` `1,176,126`、`LogPerfEndpoint` `780,793` `0.6262×`）**；**SimTop `.text` 压破 `1.10×` 至 `53,201,034 B`（`1.0964×` GSIM）、静态总指令降至 `10,786,106`（`−41,727` 条、`1.1016×` GSIM，距 `≤ 1.1000×` 目标仅差 `15,607` 条）、静态分支降至 `612,933`（`−5,888` 条）**；在全机 31 在线 CPU 双 CCD 闲置（L3 邻核 `0.45%`、另一 CCD `0.05%`）同批配对下，**CoreMark 50k 宿主周期较同批冻结 R17 再降 `−9.04%`（`170.073 → 154.704 G`）、墙钟再降 `−9.74%`（`30.08 → 27.15 s`）**，`F60-R19`（`c94ef05e…`）正式成为新的冻结性能基线。[R19 记录](F60-instruction-count-gap.md#r19--提纯单叶-opassign-全标量消费者穿透折叠getword-字直读快路径1024-成员箱-65128-位双寄存器缓存以及状态池零初值冗余写消除同批较-r17-再快-9743008--2715-s) · [证据目录](../../ptmp/firrtl-ingest/F60/rounds/R19/)

R20 通过 `runtime_text.hpp` 四大运行时模板去单态化（`detail::renderLittleEndianBits` 合并 36 份宽整数多字除基、`detail::dumpLittleEndianArray` 合并 151 份数组导出、`copyBits` 与 `stateDiffers`/`stateWord` `std::span` 长度擦除＋定长 8 字节读取，使 `grh_runtime` 总体积由 `293,530 B` 骤降至 `105,751 B` `−63.97%`）将 **SimTop 静态总指令再削减 `−39,275` 条至 `10,746,831`（`1.09758×` GSIM，低于 `1.1000×` 上限 `23,668` 条！）、`.text` 再缩 `−99,296 B` 至 `53,101,738 B`（`1.0944×` GSIM）、静态分支再降 `−5,573` 条至 `607,360`、五模块静态合计再降至 `2,799,294`（`0.8673×` GSIM：`RAT` `63,777` `1.0039×`、`StoreQueue` `684,825`、`ROB` `1,173,944`）**。CTest 125/125、参考仿真 47/47、确定性 5/5、规则检查 85 条、50/50 检查点、RAT 四模式＋反向闭包、F54 `ROB`（较同批 GSIM 快 `−5.85%`）与 `LogPerfEndpoint`（较同批 GSIM 快 `−20.40%`）零差异及 SimTop Difftest 全部通过；在全机 31 在线 CPU 双 CCD 闲置（L3 邻核 `0.66%`、另一 CCD `0.06%`）同批直接头对头配对中，**`F60-R20`（`3afc507e…`）以 `28.93 s` vs `29.69 s`（`−2.56%`）、宿主周期 `164.615 G` vs `167.208 G`（`−1.55%`）、动态退休指令 `65.652 G` vs `79.318 G`（`−17.23%` / `−13.666 G`）直接击败冻结 `GSIM`（`415468cb…`）**，成为下一阶段冲击静态指令 `< 1.0000×` GSIM（`< 9,791,363`）的新冻结基线。[R20 记录](F60-instruction-count-gap.md#r20--grh_runtime-四大模板去单态化压破--110-gsim-静态指令1074683110976及与冻结-gsim-同批双-ccd-闲置头对头配对基准) · [证据目录](../../ptmp/firrtl-ingest/F60/rounds/R20/)

R21（`ab`）在冻结 `130,828` 箱分图上落地箱内同通知签名 1 字节变化归并 `PublicationPlanner`（`P-18`/`E-18`/`E-19`，SimTop `239,145` 处内联标量值／无分支标量写／`commitWrite` 坍缩为 `53,810` 组，64 位字累加器 `133,400 → 32,014`）与 `gsim-byte` 稀疏字节直发及单字节 `uint8_t` 累加器（`49,032` 个单字节累加器；`movabs` `78,878 → 51,180` `−27,698`、`cmov*` `760,096 → 699,987` `−60,109`、`or byte [mem]` `160,209 → 361,784`）。CTest 125/125、参考仿真 47/47、确定性 5/5、规则检查 85 条、70/70 检查点、RAT 四模式＋反向闭包、F54 `ROB`（周期 `−1.79%`，`a` 达 `−3.25%`）与 `LogPerfEndpoint` 零差异及 SimTop Difftest 全部通过；**五模块静态指令合计降至 `2,752,756`（`−46,538` 条、`0.8529×` GSIM，`RAT` 降至 `58,988` `0.9285×` 首次低于 GSIM！`ROB` `−40,184` 至 `1,133,760`），SimTop `.text` 骤降 `−1.91 MB` 至 `51,193,713 B`（`1.0551×` GSIM）、静态总指令骤降 `−405,231` 条至 `10,341,600`（`−3.77%`、`1.0562×` GSIM，单轮消除 42.4% 缺口至 `+550,237` 条，`compute_dispatch + node` 合计 `−524,586` 条）、动态退休指令再降 `−2.272 G` 至 `63.380 G`（`−3.46%`、`0.7991×` GSIM）**；但因 `flushChange` 对 `42,873` 个组发射了数据依赖的 `if (grh_chg_...)` 条件分支（静态分支 `+42,873`、动态分支失误 `+156 M`）且多字节拆 RMW 与双行 `changeCode` 推高切段使 `compute_segment` 反增 `+119,395` 条，双 CCD 闲置同批配对墙钟为 `26.49 → 28.61 s`（`+8.00%`），故运行时墙钟对照基线继续保留冻结 `F60-R20`（`3afc507e…`，本批 `26.49 s` / `149.338 G` 周期）进入无分支化与深度收敛的 R22。[R21 记录](F60-instruction-count-gap.md#r21--箱内同通知签名变化归并与-gsim-byte-字节级精确唤醒整机静态指令单轮骤降-405231-至-10341600动态退休指令降至-63380-g定位箱尾有分支刷新失误保留-f60-r20-为墙钟基线) · [证据目录](../../ptmp/firrtl-ingest/F60/rounds/R21/)

R22（`ab`）落地单叶无分支数组单元写通知归并＋分段 `uint64_t grh_seg_chg_*` 宽或归约（`P-18`/`E-18`/`E-19`，**SimTop 8 个同构大箱 `104700..105108` 指令全由 `12,846` 暴降至 `408` 条、`kshiftrq` `32,256 → 0`，`compute_segment` 单轮暴降 `−198,501` 条至 `1,276,741`**）＋跨字单非零字节阈值与非全提交组无分支 `grh_cm` 掩码组尾刷新（**SimTop 静态条件跳转 `519,642 → 480,677` `−38,965` 条，低于 R20 `11,183` 条**）＋生产零样本 `gsim-byte` 同构内联超节点共享 `compute_shared_*` 与同字节连续位 `ctz` 循环派发（`E-08`，`36` 个共享函数覆盖 `5,208` 槽、`619` 条连续循环派发 `3,545` 槽）。CTest 125/125、参考仿真 47/47、确定性 5/5、规则检查 85 条、70/70 检查点、RAT 四模式＋反向闭包、F54 `ROB`（较 R20 快 `−4.68%`、较 GSIM 快 `−10.37%`）与 `LogPerfEndpoint`（较 R20 快 `−1.52%`、较 GSIM 快 `−21.21%`）零差异及 SimTop Difftest 全部通过；**五模块静态合计暴降 `−253,488` 条至 `2,545,806`（`0.7887×` GSIM：`StoreQueue` `556,071` `0.6485×`、`ROB` `1,057,256` `−116,688`、`DataPath_1` `84,985` `−10,433`、`RAT` `59,451` `0.9358×`），SimTop `.text` 跌破 50 MB 至 `49,897,985 B`（`1.0284×` GSIM）、静态总指令降至 `10,064,016`（较 R20 `−682,815` / `−6.35%`，`1.0278×` GSIM，仅剩 `+272,653` 条！）**；在全机 31 核双 CCD 闲置（L3 邻核 `0.36%`、远端 CCD `0.02%`）同批配对下，**`F60-R22`（`76e2cc30…`）以 `26.13 s` vs `29.32 s`（`−10.88%` / `−3.19 s`！）、宿主周期 `148.946 G` vs `165.690 G`（`−10.11%`！CPI `2.288`）、动态退休指令 `65.095 G`（`−0.85%`，`0.8207×` GSIM）全面击败冻结 `F60-R20`**，正式成为新冻结基线进入冲破 `< 9,791,363` 的 R23。[R22 记录](F60-instruction-count-gap.md#r22--无分支数组单元写通知归并分段-64-位向量化恢复无分支组尾刷新与同构超节点共享同批较-f60-r20-再快-1088-至-2613-s整机静态指令降至-1006401610278-gsim) · [证据目录](../../ptmp/firrtl-ingest/F60/rounds/R22/)

R23（`abc`）修复 `PublicationPlanner::finish` 未成组站点向 `words_` 累加 `count` 权重与 `cost == 1 / 2` 非提交组精确收益门槛（`P-18`，已归并数组单元写比较 `59,041 → 93,026`、字节累加器恢复至 `50,497`、分段箱降至 `108` 箱／`697` 叶段），并在 `skeleton.cpp` 补齐 `"grh_next_"` 归并写局部候选规范化、参数表自然对齐、`activateBackward`/`again` 支持与 `32 槽 / 36 列 / 560 B` 覆盖扩展（`E-08`，`200` 个共享函数仅 `11,553` 条指令即接管 `21,156` 槽、`2,032` 条连续 `ctz` 循环派发 `11,296` 槽，全芯片前六大同构槽族 `1,490 / 1,260 / 998 / 512 / 366 / 299` 份全部命中，28 路冷编译提速至 `45.94 s`）。CTest 125/125、参考仿真 47/47、确定性 5/5、规则检查 85 条、90/90 检查点、RAT 四模式＋反向闭包、F54 `ROB`（较 GSIM 快 `−9.99%`）与 `LogPerfEndpoint`（较 R22 再快 `−14.24%`、较 GSIM 快 `−33.14%`！）零差异及 SimTop NEMU Difftest（72,349 条提交、35 B UART，实跑耗时 `24.353 s` vs R22 `27.498 s` `−11.44%`）全部通过；**五模块静态合计暴降 `−563,146` 条至 `1,982,660`（`0.6143×` GSIM：`LogPerfEndpoint` `269,422` `0.2161×`、`StoreQueue` `535,143` `0.6241×`、`RAT` `58,335` `0.9182×`），SimTop `.text` 骤降 `−3.81 MB` 至 `46,083,039 B`（`0.9497×` GSIM，低 `−5.03%`！）、静态全部指令单轮暴降 `−817,613` 条至 `9,246,403`（`0.94434×` GSIM，比 GSIM `9,791,363` 少 `−544,960` 条／`−5.57%`！纯计算指令 `9.094 M` vs GSIM `9.715 M`、静态分支较 R22 再降 `−63,248` 条至 `540,914`）**；在同批双 CCD 闲置头对头对决冻结 `GSIM`（`415468cb…`）中，**`F60-R23`（`37ca0865…`）动态退休指令 `68.600 G` vs `79.318 G`（`−13.51%`、`0.8649×`）、动态分支失误 `1.719 G` vs `1.851 G`（`−7.10%`、`0.9290×`，较 R22 `−13.93%`）、宿主周期 `−9.17%`、墙钟 `−9.69%`（`43.72 s` vs `48.41 s`）全线击败 GSIM**！[R23 记录](F60-instruction-count-gap.md#r23--修复-publicationplanner-单目标组与未成组累加器计数补齐-grh_next_-同构超节点共享与自然对齐参数表整机静态指令骤降-817613-条至-924640309443-gsimtext-降至-4608-mb-09497-gsim动静态指令与同批性能全面击败-gsim) · [证据目录](../../ptmp/firrtl-ingest/F60/rounds/R23/)

R24 执行零代码改动的冻结 `GSIM`（`415468cb…`）、`F60-R22`（`76e2cc30…`）与 `F60-R23`（`37ca0865…`）三方同批双 CCD 31 核闲置 CoreMark 50k 终验（`3/3` 次启动，15 项 PMU `100.00%` 覆盖、`memory.events: max = 0`、终点与 35 B UART 全部匹配）：确定性退休指令与分支失误跨批次复现误差 `< 0.0001%`（`F60-R23` `68.600 G` 指令 vs `GSIM` `79.318 G` `−13.51%`，`1.723 G` 分支失误 vs `GSIM` `1.858 G` `−7.30%`），且 **`F60-R23` 实测刷出 `22.17 s` 墙钟与 `126.264 G` 宿主周期（CPI `1.841` / IPC `0.543`）的全系列最佳纪录**（较 `GSIM` 跨全系列最佳记录 `29.38 s / 167.208 G` 快 `−24.54%`、较 `F60-R22` 最佳记录 `26.13 s / 148.946 G` 快 `−15.15%`、较 `F59-R05` 起点 `123.24 s / 702.007 G` 提速 `5.56×`），F60 动静态指令与仿真性能全面超越 GSIM 正式收官。[R24 终验记录](F60-instruction-count-gap.md#r24--冻结-gsim-vs-f60-r22-vs-f60-r23-三方同批双-ccd-闲置终验与-f60-收官f60-r23-实测达-2217-s--126264-g-周期cpi-1841动静态指令体积与性能全维度超越-gsim) · [证据目录](../../ptmp/firrtl-ingest/F60/rounds/R24/)

## F61：以动静态指令削减为驱动冲击整机 2× GSIM 仿真性能

2026-12-15 建立阶段 [F61](F61-2x-gsim-performance.md)，以 `F60-R23`（`wolvrix` `86eeec34fddac75ab917da135b4bf8bc547329ef`、ELF `37ca0865a8cb56bcaa24251f2792b525045fc7a465a79359e6badc0ce5fb4022`）为起点基线，对照冻结 `GSIM`（`415468cbe017cc298d3416561fbaa662a9f652d4bd2b4f640cd0c846335bf258`），在保持 100% 通用事件语义与零运行时样本约束下，继续通过削减宿主静态／动态指令将 `.text` 压入单 CCD `32 MiB` L3 容量内并消除运行时冗余工作量，目标为 `SimTop` CoreMark 50k 同批配对速度达到冻结 `GSIM` 的 **`>= 2.00×`**（墙钟与用户态周期均 `<= 0.500×` 同批 `GSIM`，且绝对墙钟 `<= 14.69 s`、周期 `<= 83.60 G`）。临时工作目录使用 `ptmp/firrtl-ingest/F61/rounds/Rxx/`，每轮整机启动次数严格 `<= 3` 次。

R00（2026-12-15，只读取证）经 `source env.sh && make -f ptmp/firrtl-ingest/F61/rounds/R00/forensics.mk verify` 完成 `F60-R23` 全部 `1,627` 个 TU `.text` 逐字节一致的 `-gline-tables-only` DWARF 指令账本（`9,246,403` 条指令）、双端 4 事件无复用 `perf record`（`cycles:u,instructions:u,ic_cache_fill_l2:u,ic_cache_fill_sys:u`）与整机 CoreMark 50k 确定性轮次／事件检测器／位图／共享队列计数（合计 `3/3` 次整机启动，终点与 `35 B` UART 及 16 GiB scope `memory.events: max = 0` 全部通过）。定位出 `copyBitsSpan`（`4.177 G` 动态指令）＋`128,167` 处 `_BitInt(65)`、`p_compute` `99,497` 次无事件轮与 `50,051` 次下降沿混门空扫、`204.13 M` 次 `compute_shared` 调用（`4.824 G` `push_pop`）与 `1,081` 个同构外提 `compute_node`、`GRHFrame` `7.039 G` 跨段帧读写及 `logic.guards` `25.910 G` 周期五大优化方向。[R00 取证摘要](F61-2x-gsim-performance.md#4-r00全量动静态-dwarfperf-账本与确定性轮次取证2026-12-15) · [取证报告](../../ptmp/firrtl-ingest/F61/rounds/R00/forensics.md) · [证据目录](../../ptmp/firrtl-ingest/F61/rounds/R00/)

R01（`abc`，`wolvrix` `e1c9657bb068b0537ac2ba847c3c7c15ee42d530`）落地 Stage-1 二态标量死高位模算术窄化 `narrowPrefixes`（SimTop 运算 `3,910,312 → 3,818,464` `−91,848`、`_BitInt(65)` `128,167 → 32,028` `−75.01%`）、Stage-3 `ConcatLeaf::NativeInsert` 与标量↔窄数组 64 叶 `inlineProjection` 及 `runtime_text.hpp` 循环外提整除（`≤64` 位叶 `copyBits` 清零、总 `copyBits` `91,030 → 53,613` `−41.10%`）、生产 `p_compute_top()`/`p_compute_event()` 分离与对齐混门批 `1..8` 项脉冲并集门控（无事件轮跳过 `1,866 / 1,906` 批）、以及 `"grh_write_enabled_"` / `pendingByte` 共享解锁、外提未切段 `compute_node_*` 同构共享与同字节 `>= 2` 连续槽 `compute_shared_mask_<J>` 批掩码辅助函数（`115` 个掩码函数接管 `12,015` 槽）。CTest `125/125`、参考仿真 `47/47`、确定性 `5/5`、规则检查 `85/85`、检查点 `110/110`、RAT 四模式＋反向闭包及 SimTop NEMU Difftest 全部通过；五模块静态指令降至 `1,836,344`（`−7.38%`、`0.5689×` GSIM，`StoreQueue` `−25.88%`），F54 `ROB` / `LogPerfEndpoint` 中位周期再降 `−5.72%` / `−3.17%`（`0.800×` / `0.649×` GSIM）；**SimTop 整机 `.text` 降至 `45,181,548 B`（`−0.90 MB`、`0.9312×` GSIM）、静态总指令降至 `9,108,349`（`−138,054`、`0.9302×` GSIM），CoreMark 50k 动态退休指令单轮骤降 `−4.530 G` 至 `64.071 G`（`−6.60%`、`0.8078×` GSIM）、动态总分支 `−503.8 M`（`−8.61%`，非条件 `−19.43%`）、分支失误 `−77.2 M`（`−4.48%`）**（Launch 3 后半程遇同机未持锁进程抢占 CPU 2，进程 `cycles:u` 仍降 `−0.82%`，墙钟参照继续锚定无干扰 `F60-R23`）。[R01 记录](F61-2x-gsim-performance.md#5-r01死高位模算术窄化copybits-内联p_compute_topevent-分离与批掩码同构共享2026-12-15已接受wolvrix-e1c9657) · [证据目录](../../ptmp/firrtl-ingest/F61/rounds/R01/)

R02（`a`，`wolvrix` `cefbcc35f41b035f414a621086e7c9307bd1b4e7`）将 Stage-1 `narrowPrefixes` 升级为单遍逆拓扑低位需求传播（穿透 `assign`、`concat` 与深层模算术／位运算树，SimTop 第 11 轮 `fixed-point` 收敛，`_BitInt(65)` 再降 `32,026 → 24,714` `−22.83%`、累计较 R23 `−80.72%`），并在 Stage-3 平铺 `concat`/`arrayCreate` 跳过全零常量且将 `ConcatLeaf::NativeInsert` 扩展至全部原生宽度 `unsigned _BitInt(W)` 叶（**SimTop `copyBits` 调用由 `53,612` 骤降至 `89` `−99.83%`、累计较 R23 `−99.90%`**，`compute_node` 静态指令 `−110,107`、`runtime` `−6,321`，28 路冷编译 `49.15 s`；因宽位展开文本跨过 `256 KiB` 段源码预算新增 `14` 个切段箱致总静态指令微增 `+0.34%` 至 `9,139,168`）。CTest `125/125`、参考仿真 `47/47`、确定性 `5/5`、规则检查 `85/85`、检查点 `140/140`、RAT 四模式＋反向闭包、F54 `42/42` 回放（`ROB` 周期再降 `−0.91%`／指令 `−49.6 M`，`LogPerfEndpoint` 周期再降 `−1.49%`）及 Launch 1 SimTop NEMU Difftest（ELF `d4e8312c…`，`72,349` 条提交、`35 B` UART）全部通过；配对 PMU 因同机外部进程持续占用 CPU 2 在 Launch 3 前安全中止（消耗 `2/3` 次启动），并由消融锁定无界跨段重物化与 2 槽高字段外提表的负面边界及内联共享扩容（`24/48/440`）的净胜方向。[R02 记录](F61-2x-gsim-performance.md#6-r02单遍逆拓扑-narrowprefixes宽叶-_bitint-nativeinsert-清零-copybits-与跨段重物化外提宽表消融2026-12-15已接受-awolvrix-cefbcc3) · [证据目录](../../ptmp/firrtl-ingest/F61/rounds/R02/)

R03（`abc`，`wolvrix` `d6e9b4ac53095abfb60c5bb70ff1cd0731744540`）落地 `runtime_text.hpp::updateBytes<1..16>` 内联字比较拷贝（SimTop `memcmp` `6,580 → 1,123` `−82.93%`）、`planGuardedWrites` 对 `P-28` 归并标量状态的入口读口守卫下沉（`requiredMergeSpan`）、`512 KiB` `segmentSourceBudget` 退分段（分段箱 `124 → 68` `−45.16%`、`frame.` 引用 `414,721 → 247,366` `−40.35%`）、`parseSharedBody` 的 `byteBits` 通知掩码归一化与 `grh_runtime::`/`std::mem` 定长键支持＋内联 `20/48/360` 与复用度分级外提 `2:96 / 6:384` 同构共享（共享组 `278 → 876`、共享槽 `21,035 → 53,106`、外提 `compute_node_*` `2,129 → 1,372` `−35.56%`），以及 `addGsimByteCompute` 与 `P-24` 的静态 Compute 冷热 TU 分离（混排 Compute TU `425 → 0`）。CTest `125/125`、参考仿真 `47/47`、确定性 `5/5`、规则检查 `85/85`、检查点 `170/170`、RAT 四模式＋反向闭包、F54 `42/42` 回放（五模块静态指令降至 `1,778,255` `0.5509×` GSIM，`ROB` / `LogPerfEndpoint` 中位周期再降 `−3.36%` / `−1.87%` 至 `0.8581×` / `0.6521×` GSIM）及 SimTop Difftest（ELF `2c3fd255…`）全部通过；**SimTop 整机静态指令单轮暴降 `−1,096,795`（`−12.00%`）至 `8,042,373`（`0.8214×` GSIM）、`.text` 暴降 `−5.65 MB`（`−12.44%`）至 `39,762,682 B`（`37.92 MiB` / `0.8195×` GSIM）**；在隔离 `CCD1`（`CPU 13`，邻核 `<=0.258%`、`wall-running=+0.027 s`）同批头对头配对冻结 `GSIM`（`42.68 s / 229.764 G`）中，**`F61-R03` 实测达 `20.94 s` 墙钟与 `113.969 G` 宿主周期（CPI `1.6800`、退休指令 `67.837 G` `0.8553×` GSIM、分支失误 `1.629 G` `0.8776×` GSIM），实现同批 `2.038×` 墙钟与 `2.016×` 周期加速，首次双破同批 `2.0×` 门槛**（距绝对硬上限 `<= 14.69 s / <= 83.60 G` 继续在 R04+ 深挖）。[R03 记录](F61-2x-gsim-performance.md#7-r03updatebytes116p-28-归并写读下沉512-kib-退分段bytebits-共享键归一化与-compute-tu-分离整机首破同批-2038-gsim2026-12-15已接受-abcwolvrix-d6e9b4a) · [证据目录](../../ptmp/firrtl-ingest/F61/rounds/R03/)

R04（`ab`，`wolvrix` `c19dc1df060953fd6e0c278fe9c1b400be9920e6`）落地 `orderByteFunctions` 与 `P-24` 正向调用拓扑热/温前缀连续排布（`cold_before_hot_end = 0`、`mixed_hot_cold_tus = 0`、`probe_mixed_tus = 0`、热代码覆盖前缀由 `35.81 MB` 骤降至 `26,360,083 B` `25.14 MiB` 完整入单 CCD `32 MiB` L3）、`runtime_text.hpp::loadBitIntLimb` 宽 `_BitInt` 简单左值 `≤64` 位静态切片快路径＋段内 `512` 条 `loadBitIntLimb` 上限＋`≥1024` 单比特宽叶拼接反序插入（SimTop 命中 `38,215` 处，保持 `68` 个分段箱不变，28 路冷编译由 `56.45 s` 骤降至 `34.99 s`、最慢 TU 由 `38.23 s` 降至 `6.95 s`）、Stage-1 `grh.assign {grhsim.zeroExtend=true}` 无符号零扩展折叠＋`enable == 0` 死写口删除与 Stage-3 标量 `concat` 零常量跳过（`86,441` 处零移位或与 `172` 处死写分支清零）、`groupWriteGuards`（`P-34`）按状态写秩分桶对齐单写与多写使能＋`P-19` `event-two-layer` 免写组标注同使能连续写合并、以及 `orderSimilarBoxes`（`P-33`）B3 后同事件域就绪同构盒拓扑紧致重排与 `compute_shared_bytes_<J>`（`690` 次调用接管 `28,904` 槽）／`compute_shared_sparse_<J>`／未用共享变体裁剪（单槽 `compute_shared_J` 调用 `31,074 → 4,011` `−87.09%`）。CTest `125/125`、参考仿真 `47/47`、确定性 `5/5`、规则检查 `85/85`、检查点 `205/205`、RAT 四模式＋反向闭包、溯源测试、F54 `48/48` 回放（五模块静态指令降至 `1,756,085` `0.5441×` GSIM，`LogPerfEndpoint` 周期再降 `−4.66%` 至 `0.6367×` GSIM、`ROB` 周期再降 `−0.80%`／指令 `−100.3 M`）及 SimTop Difftest（ELF `306bba10…`）全部通过；**SimTop 整机静态指令再降 `−451,619`（`−5.62%`）至 `7,590,754`（`0.7753×` GSIM）、`.text` 再降 `−2.03 MB` 至 `37,731,051 B`（`35.98 MiB` / `0.7776×` GSIM）、静态总分支锐减 `−81,367` 至 `432,095`（首次低于 GSIM `452,350`）**；在 `CPU 2` 双 CCD 闲置（本地邻核 `<=0.626%`、远端 `<=0.162%`、`wall-running=+0.046 s`）同批头对头配对冻结 `GSIM`（`43.17 s / 244.498 G`）中，**`F61-R04` 实测达 `19.06 s` 墙钟与 `107.880 G` 宿主周期（首破 20 秒！CPI `1.6221`、退休指令 `66.505 G` `0.8385×` GSIM、非条件分支 `−25.60%`、分支失误 `1.464 G` `0.7910×` GSIM），实现同批 `2.265×` 墙钟与 `2.266×` 周期加速**（距绝对硬上限 `<= 14.69 s / <= 83.60 G` 继续在 R05+ 攻坚）。[R04 记录](F61-2x-gsim-performance.md#8-r04正向调用图热前缀连续排布2514-mibloadbitintlimb-宽切片快路径写守卫合并b3-后同构盒紧致重排与多字节共享派发整机首破-20-秒1906-s--107880-g--同批-2265-gsim2026-12-15已接受-abwolvrix-c19dc1d) · [证据目录](../../ptmp/firrtl-ingest/F61/rounds/R04/)

R05（`ab`，`wolvrix` `0a7e036268f785e1ce4d323aa4812260e2c91664`）落地 `hasByteActivity<1..32>`／`hasByteActivitySpan` 多字节共享跨度调用前快跳（`795 / 795` 处 `compute_shared_bytes_<J>` 100% 受守卫）＋`addByteGuards` 对齐 8 字节不切跨度整字粗筛恢复、移除非零活动字节内逐位 `__builtin_expect((pendingByte & mask) != 0, 0)` 冷预测以消除跨页蹦床跳转（静态无条件跳转 `58,349 → 46,819` `−11,530`）、`eval()` 无可观测脉冲下空重采样轮短路（`prev_again || has_event`）、`planSparseByte` 按 `(池名, 第一维常量下标)` 精确判别存储与状态冲突（`compute_shared_sparse_<J>` 调用由 `14` 跃升至 `716`、接管槽数 `44 → 3,004`）、以及内联同构共享三级长度与每字节密度门控（`>=1200 B` 全组 `minSites=6, maxFields=96/192`；`360..1199 B` 同字节 `>=2` 槽 `minSites=6, maxFields=48/64`；`220..359 B` 同字节 `>=4` 槽 `minSites=16, maxFields=24`）＋`<1200 B` 稀疏规划后孤立单槽回退原内联正文与未用组声明省略（共享参数行 `53,909 → 75,539`）。CTest `125/125`（含 `2,138,112` 组 `hasByteActivity` 跨对齐与邻位污染穷举测试）、参考仿真 `47/47`、确定性 `5/5`、规则检查 `85/85`、检查点 `245/245`、RAT 四模式＋反向闭包、溯源测试、F54 `54/54` 交错回放（五模块静态指令降至 `1,664,951` `−5.19%` / `0.5158×` GSIM，`ROB` 静态 `981,923` 首次低于 GSIM！`LogPerfEndpoint` 静态 `180,638` `0.1449×` GSIM、动态周期单轮骤降 `−10.42%` 至 `0.5676×` GSIM，`ROB` 周期再降 `−1.49%` 至 `0.8606×` GSIM）及 SimTop Difftest（ELF `a110e056…`）全部通过；**SimTop 整机静态指令单轮暴降 `−857,068`（`−11.29%`）至 `6,733,686`（`0.6877×` GSIM）、全量 `.text` 暴降 `−4.32 MB` 至 `33,406,235 B`（`31.86 MiB`，首次完整落入单 CCD `32 MiB` L3 容量内！）、热代码覆盖前缀再降 `−4.13 MiB` 至 `22,035,270 B`（`21.01 MiB`，`cold_before_hot_end = 0`）、静态总分支再降 `−56,013` 至 `376,082`（`0.8314×` GSIM）、28 路冷编译提速至 `31.71 s`（最慢 TU `6.48 s`）**；在隔离 `CCD1`（`CPU 13`，本地邻核 `<=0.663%`、`CPU 29` `0.000%`、`wall-running=+0.028 s`）同批配对低冲突 `GSIM`（`34.61 s / 185.924 G`）中，**`F61-R05` 刷出 `18.90 s` 墙钟与 `101.957 G` 宿主周期新低（周期较 R04 再省 `−5.924 G` / `−5.49%`，相对 GSIM 全历史极值 `167.208 G` 已达 `1.640×`！分支失误再降 `−7.72%` 至 `1.351 G`、失误率 `24.11%`，CPI 首破 `1.5` 降至 `1.4835`；消融同时查明 `abc` 无 `mux` 一位布尔写归并使 `StoreQueue` 静态与 `ROB` 周期再优 `−0.93%`，而多位共享 `wdata` `mux` 链在 `RAT` 放大静态指令，留待后续提纯）**。[R05 记录](F61-2x-gsim-performance.md#9-r05hasbyteactivity-跨度快跳活动字节内直落布局空重采样轮短路精确单元级稀疏派发与三级连续度共享全量-text-压破-32-mib3186-mib热前缀-2101-mib周期降至-101957-gcpi-148352026-12-15已接受-abwolvrix-0a7e036) · [证据目录](../../ptmp/firrtl-ingest/F61/rounds/R05/)

R06（2026-12-15，只读取证）经 `source env.sh && make -f ptmp/firrtl-ingest/F61/rounds/R06/forensics.mk verify` 对冻结 `F61-R05`（ELF `a110e056…`）执行 1 次启动无复用 4 事件 `perf record`（`cycles:u,instructions:u,branch-misses:u,ic_cache_fill_l2:u`）与 PIE 加载基址 `0x555555554000` 对齐的逐指令／生成 C++ 映射剖析（使用 `1/3` 次整机启动，工作树 `0` 已跟踪修改）。定量锁定三大核心瓶颈：(1) 未成组单叶单元状态写外层 `if (enable)` 条件跳转风暴（`147` 个外提／叶段函数仅退休 `2.62 G` 指令却耗 `16.93 G` 周期、CPI `6.468`、`485.1 M` 次分支失误与 `1,740.7 M` 次 L2 I-fill，对比 `1,480` 个无分支函数 `12.33 G` 指令仅耗 `15.63 G` 周期、CPI `1.267`，同一模式亦主导 `p_compute_batch_0_763` 与 `compute_shared_1352`，且 `66716`/`66717`/`94300` 存在 `3×352` 同单元连续写）；(2) `compute_node_109836_segment_{2,3}` 栈上小数组标量叶 `combArrayUpdate` 条件跳转（单箱 `1.451 G` 周期、`36.1 M` 分支失误）；(3) 单函数周期第 1 名 `p_compute_event`（`87.7 KiB`、`2.878 G` 周期、`32.9 M` 失误）中 `hasActivity<8..16>` ZMM 自动向量化触发 `1,477+` 处 `vzeroupper`、主时钟脉冲跨外部调用重复内存加载 `569` 次及下降沿空扫，外加 `p_compute_batch_0_{1422,1423}` 内联 `508` 处冷 `[ERROR]` `$fwrite` 断言（`0.684 G` 周期、`11.6 M` 失误）。[R06 取证摘要](F61-2x-gsim-performance.md#10-r06基于-f61-r05-的-4-事件-perf-record-与汇编生成-c-热点根因取证2026-12-15只读取证) · [取证报告](../../ptmp/firrtl-ingest/F61/rounds/R06/forensics.md) · [证据目录](../../ptmp/firrtl-ingest/F61/rounds/R06/)

R07（`a`，`wolvrix` `cee9690dff6ac8b5c60ea944cc7e8b5736a25ad9`）落地 `useBranchlessWriteGuard`／`canUnbranchProducers` 未成组单叶状态写按位 `&` 守卫无分支 `__builtin_unpredictable` 化（保护 `commitWrite` 与纯自唤醒 `>=32` 位标量计数器，SimTop 命中 `34,573` 处）＋连续 `2..8` 条同状态常量叶偏移单单元写链寄存器折叠（合并 `3,270` 条写链、省 `5,542` 次写回，`66716`/`66717`/`94300` 分支由 `1058/1059/3074` 骤降至 `2/3/2`，已分段箱单段限 `512` 条独立选择写保编译耗时）、`<=4 KiB` 小数组标量叶 `combArrayUpdate` 按位 `&` 钳位无分支化＋分段帧池化 `>=16` 项等差步长循环折叠（命中 `8,494` 处，`109836` 分支 `1627 → 67`，`RAT` 静态指令 `59,337 → 48,824` `−17.72%` / `0.7685×` GSIM）、以及 `hasActivity<Words>`／`hasByteActivitySpan`／多项脉冲门标量通用寄存器约束（`p_compute_event` `zmm = 0`、`vzeroupper = 0`）。CTest `125/125`、参考仿真 `47/47`、确定性 `5/5`、规则检查 `85/85`、检查点 `255/255`、RAT 四模式＋反向闭包、溯源测试、F54 `60/60` 回放（五模块静态指令降至 `1,645,798` `0.5099×` GSIM，`ROB` 中位周期单轮大降 `−6.35%` 至 `0.8137×` GSIM）及 SimTop Difftest（ELF `04c46094…`）全部通过；**SimTop 整机静态指令再降至 `6,726,769`（`0.6870×` GSIM）、静态总分支暴降 `−44,050` 至 `332,032`（`0.7340×` GSIM，条件跳转 `243,241`）、热代码连续前缀缩至 `21,835,350 B`（`20.82 MiB`、`cold_before_hot_end = 0`）、28 路冷编译 `33.03 s`（最慢 TU `7.28 s`）**；在隔离 `CCD1`（`CPU 13`，本地邻核 `<=0.593%`、`CPU 29` `<=0.060%`、`wall-running=+0.043 s`）同批头对头配对冻结 `GSIM`（`38.91 s / 209.233 G`）中，**`F61-R07` 单轮暴降 `−11.883 G` 周期（`−11.66%`）与 `−589.0 M` 分支失误（`−43.60%`），刷出 `16.72 s` 墙钟与 `90.073 G` 宿主周期全历史新低（同批加速比 `2.327×` 墙钟 / `2.323×` 周期，分支失误仅 `762.1 M` = `0.4118×` GSIM、失误率 `15.56%`，动态条件分支 `3.949 G` 首次低于 GSIM `4.042 G`，CPI 暴降至 `1.2240`，相对 GSIM 全历史极值 `167.208 G` 已达 `1.856×`；距 `<= 83.60 G` 绝对上限仅剩 `−6.473 G` 周期）**。[R07 记录](F61-2x-gsim-performance.md#11-r07单单元写无分支化同单元写链合并小数组-combarrayupdate-无分支钳位与去-vzeroupper单轮砍掉--436-分支失误与--1188-g-周期刷出-1672-s--90073-gcpi-12240同批-2327-gsim2026-12-15已接受-awolvrix-cee9690) · [证据目录](../../ptmp/firrtl-ingest/F61/rounds/R07/)

R08（2026-12-15，只读取证）经 `source env.sh && make -f ptmp/firrtl-ingest/F61/rounds/R08/forensics.mk verify` 对冻结 `F61-R07`（ELF `04c46094…`）执行 1 次启动无复用 4 事件 `perf record`（`cycles:u,instructions:u,branch-misses:u,ic_cache_fill_l2:u`）与 DWARF／汇编／生成 C++ 映射剖析（严格消耗 `1/3` 次整机启动，主仓与子仓 `0` 已跟踪修改；活跃外提冷符号仅 `833` 个／`5.113 MiB`，全芯片活跃代码工作集 `25.93 MiB < 32 MiB` L3）。精确定位剩余五大正交冲线靶点：(1) 单函数周期第 1 名 `p_compute_event`（`87.8 KiB`、`2.861 G` 周期、`31.6 M` 失误、`130.0 M` L2 I-fill）及 `R07-ab` `LogPerfEndpoint` `+2.50%` 回归根因（`compute_shared_bytes_<J>` 移除 `!(grh_byte & 7U)` 引起 `active_[grh_byte] = 0;` 后未对齐 8 B 加载部分 STLF 停顿）；(2) `p_compute_batch_0_{1422..1425}`（`166 KiB`）内联冷 `[ERROR]` `$fwrite` 断言（`1.185 G` 周期、`19.6 M` 失误）；(3) 单函数周期第 3 名 `activateValue`（`0.677 G` 周期、`5.7 M` 失误）因 `activityTableShardSize = 65,536` 执行二级分片表指针解引用；(4) 单函数周期第 2 名 `compute_shared_bytes_2025`（`251 B` 耗 `0.8014 G` 周期、`1.1435 G` 指令）在 `lhs < rhs` 滚动性能计数器上执行 `178.1 M` 次 64 位无符号硬件 `div`；(5) 多写归并标量 `commitWrite`（`13,897` 处）／`flushChange`（`1,773` 处）／单口 `grh_next_S` 写与 `2..4` 写短 `sharedEnable` 分支失误（主导 `batch_*` `427.1 M`、`shared_mask` `94.6 M`、`compute_node_60889` `6.42 M` CPI `13.64`、`compute_shared_bytes_2409` `5.59 M`）。[R08 取证摘要](F61-2x-gsim-performance.md#12-r08基于-f61-r0790073-g-周期的残余热点-4-事件-perf-record-与五大冲线靶点精算2026-12-15只读取证) · [取证报告](../../ptmp/firrtl-ingest/F61/rounds/R08/forensics.md) · [证据目录](../../ptmp/firrtl-ingest/F61/rounds/R08/)

完整 CoreMark 跨引擎正确性审计（2026-12-15，只读取证）经 `source env.sh && make -f ptmp/firrtl-ingest/F61/debug-coremark-full/debug.mk verify` 从冻结 `SimTop.fir`（`37a9e55c…`）以 `firtool-1.149.0`（不带 `--preserve-aggregate=all`）生成黄金 Verilator 模型并完成完整 2 轮 CoreMark（`296,749` 拍）：确认 GRHSIM（含 `F61-R07`、`F61-R09`、默认 FIRRTL `event` 路线及 SV `xs_grhsim_emu`）与黄金 Verilator 在全部 `643,440` 行指令提交（`f16c737aef76…`）、`419 B` UART（`Total time (ms) : 2396`、`Iterations/Sec : 834`，`197dcfdb5850…`）、`34,305` 条 `[PERF]` 记录（`f79e728b8820…`）及 `8,701` 步 `cpu.rtcClock` 波形（`8d01f2b4be66…`）上 100.0000% 零差异；定位 GSIM 偏离（`Total time (ms) : 239608`）源于其单时钟模型将 100:1 寄存器派生 `cpu.rtcClock` 折叠为每主拍翻转及未清零 `ittage.updateAlloc` 的 FIRRTL `invalidate` 元素。[完整 CoreMark 审计报告](../../ptmp/firrtl-ingest/F61/debug-coremark-full/report.md)

R09（`abc`，`wolvrix` `75a7979d50888fd9a63ff60ad0e4b2581c9c6928`）落地 `emitEventDispatch` 主脉冲 Shannon 余因式分派（`>=32` 批拆 `fast/slow`、`<=256` 批 L1-I 分块、`"memory"` 屏障缓存脉冲＋`>=4` 项门标量寄存器约束，全芯片 14 个 `p_compute_event*` 符号及 15 个微观对象 `zmm=ymm=vzeroupper=0`，保留 `compute_shared_bytes_<J>` `!(grh_byte & 7U)` 零 STLF）＋冷区多次调用 `compute_node_*` 优先排布、`Lowering::systemTask` 低概率预测与 `[[gnu::noinline, gnu::cold]]` 即时任务外提（`7,837` 处）、`activityTableShardSize` `1,048,576` 平坦单级查表、`runtime_text.hpp` 无符号 `<=64` 位 `udivFast`/`umodFast` `lhs < rhs` 快路径（消解 `compute_shared_bytes_2025` `~178 M` 次硬件 `div`）、`useBranchlessCommitWrite` 统一无分支归并标量提交与 `PublicationPlanner`/`verify-plan` 协同（保护闲置 `>=32` 位自保持宽计数器，有分支提交 `13,897 → 291`）＋单口 `grh_next_S` 寄存器选择写（`21,349` 处）＋`2..4` 写短 `guards.runs` 一次采样使能无分支选择写（排除未初始化 `guardedFrameInputs`，`guard_selects` `34,573 → 63,500`、全作用域重复守卫 `348 → 38`、切段上限覆盖全部 ` ? grh_val : ` `512` 项）、以及 Stage C1 装箱后零 `B1` 扰动的 `P-34` `groupWriteGuards` 尾对齐分桶。CTest `125/125`、参考仿真 `47/47`、确定性 `5/5`、规则检查 `85/85`、检查点 `340/340`、RAT 四模式＋反向闭包（静态指令 `48,892 <= 50,000`）、溯源测试、F54 `66/66` 回放（`ROB` 动态指令 `−16.55 M`、`LogPerfEndpoint` 动态指令 `−44.75 M`／分支 `−32.55 M`）及 Launch 1 SimTop Difftest（ELF `2aa5642e…`，`72,349` 条提交、`35 B` UART）全部通过；28 路 PCH 冷编译 `33.50 s`（最慢 TU `7.27 s`），静态条件跳转再降至 `241,665`；在 `CPU 2` 双 CCD 闲置（本地邻核 `<=0.509%` / `<=0.193%`、`wall-running=+0.038 s`）同批头对头配对全历史最低冲突态冻结 `GSIM`（`29.46 s / 166.076 G`）中，**`F61-R09` 刷出 `15.50 s` 墙钟（较 R07 `16.72 s` 再快 `−1.22 s` / `−7.30%`）与 `87.627 G` 宿主周期（较 R07 `90.073 G` 再省 `−2.446 G` / `−2.72%`）全历史新低，动态总分支骤降 `−17.06%`（`4.062 G`）、动态条件分支暴降 `−21.32%`（`−842.0 M` 至 `3.107 G`）、分支预测失误降至 `739.7 M`（`0.3996×` GSIM！）、CPI 降至 `1.1826`，同批低冲突加速比达 `1.9006×` 墙钟 / `1.8953×` 周期（相对历史 `167.208 G` 达 `1.9082×`）**；距双破 `<= 83.0 G / <= 14.69 s` 仅剩最后 `−4.60 G` 周期（`−5.25%`），下一轮 R10 移除轮次私有 `tu-order.ld`（恢复 `.text.unlikely` 隔离）并以 1 次启动 `perf record` 精确锁定剩余周期大户推进 R11 冲线。[R09 记录](F61-2x-gsim-performance.md#13-完整-coremark296749-拍对黄金-verilator-零差异审计与-r09脉冲余因式分派udivfast平坦活动表及统一无分支标量提交整机墙钟降至-1550-s周期降至-87627-gcpi-11826低冲突同批-1901-gsim2026-12-15已接受-abcwolvrix-75a7979) · [证据目录](../../ptmp/firrtl-ingest/F61/rounds/R09/)

R10（2026-12-15，只读取证）经 `source env.sh && make -f ptmp/firrtl-ingest/F61/rounds/R10/forensics.mk verify` 在不重编任何 TU、不使用 `tu-order.ld` 的标准 GNU `ld.bfd 2.42` 链接下核验 `R09` 对象布局并执行带用户态硬件 LBR 分支栈（`-j any,u`）的 4 事件无复用 `perf record`（使用 `2/3` 次整机启动，主仓与子仓 `0` 已跟踪修改）。确认标准 GNU `ld` 自动将全部 `7,411` 个 `.text.unlikely` 冷闭包移至 `eval` 之前（`[eval .. last_hot_end]` 内 `nodes_inside = 0`、`lambdas_inside = 0`，纯热跨度缩减 `−1.16 MB` 至 `21,005,867 B`），并精确定位四大冲线靶点（合计 `8.15 G` 周期候选池）：(1) `skeleton.cpp::normalizeByteBits` 未归一化 `R09-B` 引入的 `{0, 1}` 组标记 `grh_chg_<slot>_<group>`，导致 `18` 张大共享表（`5,600` 行，含 `1,260` 行的 `2400` 表）8 路碎裂为 `144` 个单槽 `compute_shared_<J>` 函数，连同 `37` 个调用批增加 `+2.438 G` 采样周期与 `+277.2 M` L2 I-fill（`shared_single` ABI 保存／恢复指令 `0.116 G → 1.895 G`）；(2) `p_compute_batch_*` 内逐字节 `activeByte != 0`（`2.149 G` 周期 / `95.08 M` 精确 LBR 失误）与逐位 `pendingByte & mask`（`3.280 G` 周期 / `123.77 M` 精确 LBR 失误）及 `compute_shared_bytes_*` 外层扫描（`1.043 G` 周期 / `21.40 M` 精确 LBR 失误）；(3) `75` 个重断言批残余逐条 `if ((fire != 0) && __builtin_expect(en_k, 0))` 热路径跳转（`0.922 G` 周期 / `43.07 M` 精确 LBR 失误）；(4) `compute_node_60140` 族因 `guardedFrameInputs` 一刀切封禁同段零初始化 `guards.shared` 目标损失 `704` 条无分支单元写链（新增 `+8.82 M` 失误），以及 `93668..73` `arrayWriteLoop`、`111797` 小数组读越界三目与 `1930`/`1761` 逆向条件跳转。[R10 取证摘要](F61-2x-gsim-performance.md#14-r10基于-f61-r09-的默认-gnu-ld-布局核验硬件-lbr-零滑移分支栈取证与-244-g-共享表碎片化根因定位2026-12-15只读取证) · [取证报告](../../ptmp/firrtl-ingest/F61/rounds/R10/forensics.md) · [证据目录](../../ptmp/firrtl-ingest/F61/rounds/R10/)

R11（`a`，`wolvrix` `86525d52a1ea254a035de284d40668e2d94ef62f`）在无任何轮次私有链接脚本的标准 GNU `ld.bfd` 构建下落地三项核心优化：(1) `skeleton.cpp::normalizeByteBits`（`E-08`）对 `{0, 1}` 组标记 `grh_chg_<slot>_<group>` 做候选掩码归一化，修复 `18` 张大共享表 8 路碎裂（SimTop `bytes_slots` `28,976 → 37,464` `+8,488`、`mask_slots` `31,537 → 34,375` `+2,838`、`single_shared_calls` `11,045 → 4,124` `−62.66%`）；(2) `planStorageAndScopes` 与 `Lowering::immediateTasks`（`E-16`）在关闭采样和溯源时将同事件／脉冲／重激活方式的连续 `<= 64` 个非初始即时 `systemTask` 跨纯计算合并为单条按位 `&` 低概率析取判断与单个 `[[gnu::noinline, gnu::cold]]` 冷闭包（`cold_lambdas` `7,411 → 4,368` `−41.06%`，重断言批 `1383..1386` 直接 `Jcc` `2,323 → 912` `−60.74%`）；(3) `SegmentValue::zeroInit` 与 `guardedFrameInputs`（`P-19`/`E-06`/`E-18`）仅对跨段 `guards.sharedValues` 独立发射 `{}` 零初始化，将 `guardedFrameInputs` 收紧至含动态下标状态读的生产者（`compute_node_60140` 族恢复 `352` 条单元写链／`704` 次写入，`Jcc` `1,093 → 354` `−67.61%`），并升级 `layout.py` 校验直接成员与 `.text.unlikely` 冷闭包（`[eval .. last_warm_end]` 连续跨度缩减 `−3.04 MB` 至 `19,150,055 B` `18.26 MiB`，`nodes_inside_eval_span == 0`、`lambdas_inside_eval_span == 0`、`mixed_hot_cold_tus == 0`）。CTest `125/125`、参考仿真 `47/47`、确定性 `5/5`、规则检查 `85/85`、检查点 `395/395`、`RAT` 四模式 `208,384 B`＋`759` 状态反向闭包 `missing=0`（静态指令 `48,892 <= 50,000`）、溯源测试、F54 `72/72` 交错回放（五模块静态指令再降至 `1,593,966` `0.4938×` GSIM，`ROB` 中位周期再降 `−4.78%` 至 `4.343 G`、`LogPerfEndpoint` `−1.18%` 至 `4.633 G`）及 Launch 1 SimTop Difftest（ELF `2f079934…`，`72,349` 条提交、`35 B` UART）全部通过；28 路 PCH 冷编译 `33.14 s`（最慢 TU `7.76 s`），全芯片 13 个 `p_compute_event*` 函数及 15 个微观对象 `zmm=ymm=vzeroupper=0`；**SimTop 整机静态指令创全历史新低 `6,486,941`（`−424,633` / `−6.14%`，`0.6625×` GSIM）、`.text` 降至 `31,955,595 B`（`30.48 MiB` / `0.6586×` GSIM）、静态总分支再降 `−45,773` 至 `310,362`（条件跳转 `213,412`）**；在 `CPU 2` 双 CCD 闲置（本地邻核 `<=0.957%`、远端 `<=0.136%`、`wall-running=+0.048 s`）同批头对头配对创全系列最低周期纪录的冻结 `GSIM`（`29.37 s / 164.696 G`）中，**`F61-R11` 单轮再砍 `−5.127 G` 周期（`−5.85%`）与 `−84.02 M` 分支失误（`−11.36%` 至 `655.6 M` = `0.3542×` GSIM！），CPI 暴降 `−8.55%` 至 `1.0814`（IPC `0.9247`），刷出 `14.61 s` 墙钟与 `82.501 G` 宿主周期全历史新低：四项 `>= 2.00×` 完成门槛已破三项（同批配对墙钟 `2.0103×` `0.49745× <= 0.500×` PASS、绝对墙钟 `14.61 s <= 14.69 s` PASS、绝对周期 `82.501 G <= 83.60 G` PASS），同批配对周期达 `1.9963×`（`0.500925×`，距 `82.348 G` 上限仅差 `152.4 M` 周期 / `0.185%`）**；同时保留已通过全套测试与 SimTop 静态反汇编审计（仅 8 个热数组节点即消去 `−1,515` 条 `Jcc`）的 `stage-b.patch` / `stage-c.patch` 进入 `R12` 提纯冲线。[R11 记录](F61-2x-gsim-performance.md#15-r11grh_chg_-组标记共享归一化即时冷任务守卫合并guardssharedvalues-精确零初始化与默认-gnu-ld-布局单轮再省--5127-g-周期刷出-1461-s--82501-gcpi-10814四项--200-门槛击穿三项同批配对周期达-19963-仅差-01852026-12-15已接受-awolvrix-86525d5) · [证据目录](../../ptmp/firrtl-ingest/F61/rounds/R11/)

R12（`a`，候选归档，保留 `F61-R11` `86525d5` 前沿）完成三阶段累积消融：`a`（精确字内前向字节唤醒证明 `wordIntraForwardWake`＋`93` 处对齐跨度／`12,544` 中间槽单正文 `compute_shared_words_*`＋`239` 处整字寄存器批快照＋`1,044` 处满字节 `compute_shared_mask_*` 去二次判零＋移除非快照字节 `__builtin_expect`）使 **`LogPerfEndpoint` 周期较 `R11` 降 `−2.35%`（`4.713 G → 4.602 G`、`0.5619×` GSIM，退休指令 `−256.7 M`、分支 `−32.65 M`）、`ROB` 周期降 `−1.09%`（`4.411 G → 4.363 G`）**；`ab`（`readClamped`＋`preferSelect`＋`selectBytes<1..8>`/`storeBytes<1..8>`）将五模块静态指令降至 `1,581,607`（`−15,411`）并削减 `ROB` `−11.32 M` 分支；`abc`（`E-12` 四类多位常量臂选择 `__builtin_unpredictable` 三目化）将 `ROB` `compute_shared_mask_33` 条件跳转由 `96` 降至 `1` 并再削减 `ROB` `−11.30 M` 分支。CTest `125/125`、参考仿真 `47/47`、确定性 `5/5`、规则检查 `85/85`、检查点 `455/455`、`RAT` 四模式＋反向闭包、F54 `78/78` 回放及 Launch 1 SimTop Difftest（ELF `32608c00…`，16T 生成 `507.55 s`、28 路冷编译 `32.40 s`、最慢 TU `7.28 s`）全部通过；**SimTop CoreMark 50k 动态退休指令较 `R11` 再减 `−973.6 M` 至 `75.316 G`（`−1.28%`、`0.9495×` GSIM）、动态总分支再减 `−121.8 M` 至 `4.184 G`（`−2.83%`）**，但逐批反汇编审计（`branches.json`）证实移除 `725` 个非快照批内 `5,029` 处 `__builtin_expect(selected != 0, 0)` 提示使冷字节体回归热直落路径并新增 `+6,068` 条静态 `Jcc`（全 ELF `+7,256` 条 `Jcc`），致整机分支失误反增 `+21.70 M`、`CPU 2` 同批实测为 `15.18 s / 85.760 G` vs `GSIM` `29.86 s / 167.231 G`（`1.9671×` 墙钟 / `1.9500×` 周期）；按纪律归档 `R12` 三阶段补丁并恢复 `wolvrix` 至 `F61-R11`（`86525d5`，`14.61 s / 82.501 G`）后按用户要求暂停。[R12 记录](F61-2x-gsim-performance.md#16-r12字内前向字节唤醒证明compute_shared_words_小数组无分支读写与常量臂-mux-消融动态指令再减--9736-m定位移除内层字节冷预测提示导致的-6068-jcc-回退并保留-f61-r111461-s--82501-g前沿暂停2026-12-15候选归档恢复-wolvrix-86525d5) · [证据目录](../../ptmp/firrtl-ingest/F61/rounds/R12/)

## F62：昆明湖 v2 整机、DRAMsim3 与双侧 LLVM PGO

**已暂停**。从 F61-R11 的 `86525d52` 起步，保留多时钟通用事件语义。用 `scripts/f62/Makefile` 的 `grh-gen`、`gsim-gen`、`pgo`、`reverse`、`pair`、`report` 建立整程新基准。R00 交错配对中位数 66.793 s / 133.120 s，GRHSIM 速度为 GSIM 的 1.993×。独占生成门槛 457.725 s / 73,306,544 KiB；R02 将两项降至 413.283 s / 61,747,204 KiB，模型哈希不变。证据目录 `ptmp/firrtl-ingest/F62/rounds/`，输入身份、客体计时差异及后续轮次见 [F62 实测记录](F62-coremark-pgo.md)。

为规避插桩编译的错误代码，双侧统一只在训练阶段关 SLP 并从 R00 模型重训（R00S），profile-use 仍用原选项。R00S 同批 66.015 / 98.127 s = 1.486×；相比之下 R08 通过同构掩码派发、私有写尾与任务守卫、连续窄值合并、区间预筛和位打包等将指令从 438.224 G 降到 311.426 G。R08 从原始输入生成 434.156 s 比 R07 慢，插入 R09 后降至 407.582 s / 61,721,352 KiB，模型清单字节不变。R08/R09 同批配对 53.474 / 98.529 s = **1.843×**，未达到 3×；不复用旧的慢 GSIM 结果。

R10（Wolvrix `c33f78b`）合并私有写数据、优化单比特通知并调整分段。双侧 LLVM PGO 正式配对中位数为 GRHSIM 51.309 s / GSIM 98.161 s，墙钟加速 **1.913123×**，未达到 3×。GRHSIM 退休指令 304.733 G，较 R00S 减少 30.46%；生成 391.941 s / 61,726,308 KiB，耗时较 R09 再降 3.84%。493,499 条提交轨迹与 R00、独立 Verilator 参考一致。按用户要求保留 R10 前沿，提交后暂停迭代。

2026-12-16 在两仓 `grhsim/dev-grh-post-pgo-opt` 分支从 R10 恢复迭代。生成优化与仿真候选分开验证；继续采用独立的双侧 LLVM PGO 和正反序配对。

R11（一位布尔选择化简、按位与归约与 K=16）从源生成 371.984 s / 61,750,984 KiB，完整 CoreMark 双侧 PGO 配对 49.207 s / 99.512 s，墙钟比 **2.022325×**。GRHSIM 退休指令为 281.931 G，较 R10 少 7.48%；493,499 条提交轨迹一致，尚未达到 > 3×。[实测记录](F62-coremark-pgo.md#r11-双侧正式配对)

G12B（批量清理语义成员与图编号快路）从源生成 345.807 s / 61,765,416 KiB，较 R11 用时少 7.04%，模型清单逐字节相同。V130z 通过整程验证但未降低指令，未收录。2026-12-16 按用户指示暂停，保留 R11 仿真与 G12B 生成前沿。[实测记录](F62-coremark-pgo.md#d20g12生成路径与等价复验)

## F63 昆明湖整机执行成本与结构优化

2026-12-17 完成 R00、D24–D28 及[三项前置条件](F63-coremark-structure.md#f63-前置条件)。核实并检出 OpenXiangShan/gsim 主线 `4ffac766`，与原有独立计时树相同。GRHSIM 性能程序同时提供按需 FST 和 Difftest 整机快照。完整轨迹 493,499 条一致，两次跨进程恢复的后缀和 DRAM 统计全部通过。

保留调试接口、关闭采样，13 批同 CCD 穿插对照的 GSIM 校正墙钟变化中位数为 −0.522%，未测到回退。独立 6 批正式配对为 GRHSIM 41.750151 s / 7.40730 kHz、GSIM 62.738106 s / 4.85645 kHz，墙钟比 **1.502704×**。已记录[全流程迭代方法](F63-coremark-structure.md#d28-后的迭代方法)，未启动优化。

## F64 香山默认 SystemVerilog 兼容性

| 阶段 | 变更 | MicroBench | Linux 300 秒 | Linux 600 秒 |
| --- | --- | --- | --- | --- |
| R00 | 原始 SV 直跑，FIRRTL + SV 兼容回归 | 通过，326,379 条指令 | 通过 | 通过 |
| R01 | 修正初始断言的静态分支，增加 128 位回退用例 | 两套整机模型与 R00 逐文件一致，沿用 R00 结果 | 同 R00 | 同 R00 |

2026-12-18 按 [F64 计划](F64-xiangshan-sv.md) 启动。此前直接生成在 `bosc_Uncache.sv:2516` 因立即断言中断，临时副本还需改写线网初始化、选择器和端口。已独立构建开发版工具，采用同一份原始 SV 和配对的 FIRRTL + SV 混合输入做回归。

- 前端和生成器通过 5 项 CTest、48 项 `test_grhsim_emit_reference`（含 `native-wide-concat`）及规则表校验。`F64/assertion` 两态小模型在两个失败沿各报告一次源位置，显式 `else` 按条件触发，高电平重复求值无重复报告。
- 香山选择 `CHISEL_TARGET=systemverilog` 后，直接接受 F63 留存的 1,960 个 RTL 文件与 4 个 Difftest 文件。源清单和哈希一致，生成的 C++ 含全部 47 处断言诊断。适配器在编译期选择顶层端口。
- 双输入、双编译模式的完整 CoreMark 分别与 Verilator 存档的 493,499 条提交记录一致。MicroBench 运行 45.478 秒，231,523 拍、IPC 1.409704。Linux 两次在 NEMU 比对开启状态下按时限退出。初次检查误匹配 MicroBench 的 `ras_top_mismatch` 性能计数器，改用独立单词匹配，`verify-smoke` 复核原始日志通过。
- 对两份 PGO 二进制实测 FST 和第 15,000 拍的快照恢复。首次波形检查只查找 FIRRTL 端口名，补充扁平名称后复读同一份 SV 文件通过。两侧恢复至第 20,000 拍时的 PC、指令、周期、DRAM 统计与连续仿真相同。
- 复核发现初始断言如果依赖输入，可能在后续求值时迟发诊断；两个分支分别赋初值时还可能互相覆盖。R01 对无外围条件的常量初始断言只执行选中动作，动态初始断言报不支持。回归通过。SV 的 783 个文件与混合输入的 830 个文件分别与 R00 完全一致，混合输入也与 F63 基线逐文件相同。
- 2026-12-18 完成 30 次同核单进程完整 CoreMark 穿插复测。PGO 下 SV、FIRRTL + SV、GSIM 分别为 5.8764、7.6693、5.3114 kHz，无 PGO 分别为 4.6590、5.6168、3.0766 kHz。新版相对旧版最大下降 0.06%，未见明显回退。详见 [F64 原始读数和复现方法](F64-xiangshan-sv.md#结果)。
- 对外性能数据改用[单 CCD 八进程完整 CoreMark](F64-xiangshan-sv.md#八进程整机对比)。16 批共 128 次全部通过。GRHSIM FIRRTL + SV、GRHSIM SV、GSIM FIRRTL、Verilator SV 的 PGO 总吞吐分别为 57.282、44.291、38.938、20.328 kHz。同一 SV 输入下 GRHSIM 的吞吐为 Verilator 的 **2.179×**，两者完整提交轨迹一致。[生成和编译成本](F64-xiangshan-sv.md#sv-生成和编译成本)均采用整组进程内存峰值。
