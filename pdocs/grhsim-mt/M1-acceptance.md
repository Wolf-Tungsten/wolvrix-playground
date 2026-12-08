# GRHSIM-MT M1 验收

主检出 M1-B5，2026-12-09。删除前标签 `grhsim-mt/pre-delete` 在外层为 `973eaf5`，在 Wolvrix 为 `adb91bb4`。删除范围审核以 M1-B4 结束时的外层 `34ab477` 与 Wolvrix `3403d5b1` 为止。保留门全部通过，整机 FIRRTL 摄入通过，ClockGate 可选用例在两个版本都触发同一限制。

## 删除范围与裁定

两个仓库分别运行 `git diff --name-status --diff-filter=D grhsim-mt/pre-delete..HEAD`，使用相同范围的 `--numstat --diff-filter=D` 统计删除行。外层 M1-B4 的 **414 个旧路径**包括 Git 识别的 5 个重命名，整笔提交的 **98,658 行**也包括保留文件内的裁剪。按实际文件删除计，外层 **409 个文件、93,002 行**，其中 `scripts/grhsim/` 有 118 个文件。Wolvrix **176 个文件、68,816 行**，另有 2 个重命名。关闭重命名识别后，旧路径数分别为 **414** 和 **178**。文件级清单及旧行数见文末附表。

(a) 仅服务退役路径，可以删除。(b) 包含通用或 FIRRTL 能力，按表中方式保留、恢复或留在标签。(c) 范围待定，本次无此类文件。

| 组 | 仓库 | 用途 | 文件数 | 删除行数 | 裁定与依据 |
| --- | --- | --- | ---: | ---: | --- |
| O1 | 外层 | 事件流水线、运行时、参考比对和整机 DiffTest 入口 | 18 | 3,097 | (a) 阶段驱动、检查点、发射及旧模型生成使用同一套事件格式。 |
| O2 | 外层 | 采样、重放、归因和 LogPerf | 84 | 14,252 | (a) 依赖旧 CPU 或事件模型的采样签名、生成代码、计数器和重放布局，含 5 份回放输入 TSV。 |
| O3 | 外层 | ROB 事件模型、回放和特定 Verilator 配方 | 11 | 1,848 | (a) 独立 GSIM 生成仍走 `rob-gsim-model`；此组旧目标的分段计时和比较以旧模型或 F50 配方为前提。 |
| O4 | 外层 | F47/F48/F49/F50/F51/F53 试验流程 | 137 | 26,503 | (a) 轮次、性能预算、布局、产物和测量脚本绑定旧 CPU/事件模型与对应 GSIM 对照。 |
| O5 | 外层 | 规则表校验、退役检查和仿真入口 | 16 | 4,141 | (a) 所用规则、执行模型、测试入口和重发射接口随实现退出；HDLBits 的 SV 路径保留，通用快照读取测试由 `test_grh_snapshot.py` 承接。 |
| O6 | 外层 | 旧模型计数、性能和静态诊断 | 120 | 39,034 | (a) 依赖旧检查点、C++/日志/计数 ABI 或 F24/F38/F39/F44/F46 的阶段及输入，通用语义快照 API 仍可用。 |
| O7 | 外层 | 独立 workload 的旧对拍 | 9 | 2,356 | (a) CASE_027 的 Makefile 仅生成和运行旧模型。组件对拍、矩阵和断言报告隔离均依赖旧模型。 |
| O8 | 外层 | 独立 ROB FIRRTL 输入准备 | 1 | 62 | (b) 恢复为 `scripts/prepare_xs_rob_firrtl.py` 和 `rob-firrtl-input`，保留冻结输入中的 verification layers 与两种 reset 边界，并输出摄入 manifest。 |
| O9 | 外层 | F49/F50 ROB 波形参考输入工具 | 3 | 136 | (b) `rob_trace_identity.py` 校验冻结 FIRRTL 哈希与跨输入 ROB 闭包；`rob-tap-hier.vlt` 固定层级编译模块；`rob_tap_perf_overlay.py` 隔离跨分区 LogPerf 探针。绑定旧冻结数据或捕获路径，保留在标签。 |
| O10 | 外层 | F51 独立编译器摄入重放 | 2 | 83 | (b) `gen_ingest.mk`、`gen_ingest_request.py` 提供隔离安装、摄入线程参数覆盖、driver/SemanticTree 检查及对旧 G01 JSON 逐字节比较。当前 Make 摄入门和基准覆盖新版本，旧 G01 重放保留在标签。 |
| O11 | 外层 | ROB 已采集记录的定义域比较 | 2 | 464 | (b) `xs_firrtl_rob_oob_audit.py` 及其测试比较三路存档记录并投影已证实越界的位；当前入口仍可单独审计源。记录比较需要后端输出、布局、掩码和激励，留待 M7 决定接法。 |
| O12 | 外层 | 部分独立参考采集和语义清单 | 5 | 968 | (b) `gsim_runtime_profile_compare.py` 含 GSIM 收集器，但完整报告需旧动态日志及其解析器；`xs_trace.py` 汇总未完成的 F54 trace 前缀；F44 的两脚本能导出、比对语义节点，但入口要求旧单时钟检查点。现有 GSIM 运行时采集、`coremark_trace.py` 与 `semantic_snapshot` 保留。专用包装留在标签。 |
| O13 | 外层 | 通用产物身份测试 | 1 | 58 | (b) 从标签恢复为 `test_xs_firrtl_artifact_identity.py`，覆盖源码身份、输入指纹和 JSON 原子发布。 |
| W1 | Wolvrix | 仿真 dialect、CPU 变换与事件豁免 | 19 | 5,334 | (a) 包括单时钟豁免及事件、NBA、分区和验证相关实现。 |
| W2 | Wolvrix | 分阶段 simplify、guide、partition、emit 与会话状态 | 48 | 19,978 | (a) 删除旧仿真 pass、阶段状态和 guide 工具；通用会话机制保留。 |
| W3 | Wolvrix | CPU/事件 writer、文本存储和运行时 | 15 | 13,549 | (a) 包含只服务旧 CPU writer 的私有 readmem 读入辅助；GRH 初始化与 SV 的 `$readmemh`/`$readmemb` 发射仍在。 |
| W4 | Wolvrix | 采样重放与孤立接口 | 7 | 1,767 | (a) 专用 replay evaluator 随调用方删除，通用逻辑与数组求值保留；`hrbcut.hpp` 在标签时已无实现。 |
| W5 | Wolvrix | 仿真回归、驱动、输入与专用 oracle | 42 | 18,985 | (a) FIRRTL memory/termination 输入和 SV、readmem 数据仅由退役仿真用例引用；通用测试保留独立断言。 |
| W6 | Wolvrix | GrhSIM 现行说明与规则、历史记录 | 39 | 9,000 | (a) 删去退役 dialect、调度、发射和规则说明。旧状态映射等历史细节可从标签查阅。 |
| W7 | Wolvrix | 共用变换转发头与夹具接口 | 3 | 66 | (b) `expr-opt.hpp`、`used-bits.hpp` 的通用实现仍经原生头使用；`firrtl_emit_fixture.hpp` 中的通用命名 pass 执行器已移至 `firrtl_test_fixture.hpp`。旧入口退出，无需恢复路径。 |
| W8 | Wolvrix | 三篇通用变换历史说明 | 3 | 137 | (b) `const-fold`、`expr-opt`、`used-bits` 的通用内容已由 `docs/transform/grh-expression-passes.md` 汇总；原篇可从标签查阅。 |

M1-B5 从标签恢复两处。(O8) 的依赖只到输入提取与 manifest，复用 `rob-extract` 并在 `ROB_WORK` 下写出独立输入。(O13) 回归校验 FIRRTL 工作流仍在使用的产物身份助手，纳入 `test_xs_firrtl_workflow`，恢复两项原有测试。附表保留这两个路径在 M1-B4 时的删除记录。验收提交后的外层实际删除数为 407 个文件、92,882 行，Git 将这两个恢复路径计为重命名。

两仓库的已识别重命名如下。

- 外层 `grhsim_provenance.py` → `artifact_identity.py`、`grhsim_grh_reader.py` → `grh_snapshot.py`，以及 `grhsim_f21_{dce_compare,node_candidates,split_map}.py` 去掉 `grhsim_` 前缀。三个 F21 工具文件内容相同。
- Wolvrix `docs/transform/grhsim-transforms.md` → `grh-expression-passes.md`，`tests/transform/test_grhsim_transforms.cpp` → `test_grh_passes.cpp`。

## 保留的能力

- FIRRTL 解析、类型与形状推导、state/memory/effect lowering、SV 混合链接、外部绑定、会话、索引和 JSON 往返。标签到 M1-B4 的 `wolvrix/{include,lib}/ingest/` 与 native ingest action 无差异，包括 `grh-pre-flatten` 的 8 个阶段。
- `node_attributes`、`SemanticTree`、`node_evolution`、`semantic_exchange`、FIRRTL provenance 的四个属性拼写及 `GRHSIM_TRACK_PROVENANCE`。持久化层继续显式拒绝旧仿真检查点。保留已有 GRH 检查点上的兼容元数据。
- activity scheduling、RepCut、Verilator 打包和适配器，以及通用 GRH 常量和数组求值。保留 oracle 之外的 GRH/语义检查；`firrtl-widths`、`firrtl-aggregate` 仍运行独立的普通 GRH 解释器。HDLBits SV/Verilator、XiangShan GSIM/Verilator 参考路径、独立 FST 工具和外层历史资料继续保留。
- 外层保留 `xs_firrtl_inputs`、`xs_firrtl_pipeline_manifest`、`xs_firrtl_harness_inputs`、`benchmark_xs_firrtl_ingest`、两种输入的组件 GRH/ABI 采集、显式绑定和 ROB 源审计。新入口 `xs_sv_inputs`、`xs_sv_hier_json`、`xs_verilator_repcut` 保留 M2/M4 可用的 SV 与分区准备工作。

## 保留文件的实质改写

下表涵盖保留入口、产物、测试预言与验证路径的改写。单纯删掉的仿真选项、代码、文档链接、规则和断言另见删除清单及[停用断言](M1-disabled-assertions.md)。

| 文件 | 行为变化 |
| --- | --- |
| 外层 `Makefile` | FIRRTL 与混合 wrapper 改为原生检查，`inspect_firrtl_partitions` 委托节点检查，组件生成改为 GRH capture，ROB OOB 改为源审计，增加 SV 输入/层级 JSON/Verilator RepCut 入口。 |
| `scripts/xs_firrtl_inputs.py` | 继续解析并标准化显式输入与外部绑定；pipeline manifest 记录 `ingest-firrtl` 与保留的 GRH pass 名，原三种单时钟模型自动绑定开关退役。 |
| `scripts/xs_firrtl_compare.py` | 两种输入各自入图并跑对应 GRH 链，输出 base JSON、端口几何、FIRRTL 绑定映射及源身份；保留 SV 观察、输入证据和 trace 活动读数，移除模型比较和驱动生成。 |
| `scripts/xs_firrtl_replacer.py` | 复用组件 capture 产生替换器的 FIRRTL/SV GRH 与 ABI 映射；保留最小输入、独立参考记录及数学 oracle，移除后端驱动、三路比较与诊断入口。 |
| `scripts/xs_firrtl_rob_source.py` | 源文件中越界及宽度证据的校验可直接运行并写 JSON，无需加载已采集模型输出。 |
| `scripts/capture_f45_grh.py` | 从当前来源重新执行 ingest/flatten 或 GRH 到 DCE 的链并导出边；旧入口可加载/重放带单时钟标记和旧 generation identity 的检查点。 |
| `scripts/xs_grh.py` | 将通用 SV/FIRRTL pass 链、诊断、slang 参数与 GRH 存储抽出为独立入口，供基准、F45、组件和 SV checkpoint 使用。 |
| `scripts/artifact_identity.py` | 继续采集源码、加载库和输入哈希，身份 API 与 schema 迁移到 `capture_identity` 和 `wolvrix.artifact-identity.v1`。 |
| `scripts/grh_snapshot.py` | 写口识别改用 GRH op 并按 GRH latch 名找状态，旧 edge detector 计数退出。 |
| `scripts/evict_exec.py` | 保留可单独使用的 cache eviction，在本文件实现原 helper，解除旧基准导入。 |
| `scripts/benchmark_f22_xiangshan.py` | 保留 ExprOpt/UsedBits 测量与普通 GRH 快照，JSON 不再输出旧转换区段。 |
| `scripts/test_xs_firrtl_compare.py` | 工作流测试以普通 GRH 端口、几何与绑定替代生成模型访问器、driver、事件和结果记录测试。 |
| `scripts/test_xs_firrtl_replacer.py` | 保留独立数学 oracle 与 reference/输入检查，去掉生成 driver 及模型输出格式检查。 |
| `scripts/test_xs_firrtl_workflow.py` | 围绕 manifest、摄入选项、产物与继续可用的 GRH 路径，退役单时钟、模型生成、重发射的测试。 |
| `scripts/test_grh_snapshot.py` | 接续旧 reader 测试中 7 个可独立运行的快照用例；旧锥配对、签名与执行计数组未迁移。 |
| `scripts/test_f33_native_batch.py` | R4 批处理尾部改为验证合法 GRH；原来验证旧转换拒绝该输入并检查失败后字节稳定性。 |
| `testcase/xs-components/rob.mk` | `rob-ir` 调用 GSIM；捕获与打包保留参考侧，`ROB_TRACE_LAYOUT` 和 `ROB_PORT_PAIRING` 改为输入，不再由旧 C++ 模型头自动生成。 |
| `testcase/xs-components/Makefile` | 组件生成、GSIM 模型和 GSIM objdump 统计仍可调用；默认目标变为 GSIM，双模型 `one` 和 `matrix` 退役。 |
| `testcase/big-comb/Makefile` | 默认目标改为 GSIM，FIRRTL/SV 生成与 GSIM build 保留，旧联合基准退出。 |
| `testcase/xs-bugcase/CASE_001` 至 `CASE_005` 的 `Makefile` | 继续生成 Wolvrix SV 并由 Verilator 对比参考，Python 安装统一走外层目标；旧 GrhSIM 对拍退出。 |
| `testcase/xs-bugcase/CASE_006` 至 `CASE_025` 的 `Makefile` | 保留或显式暴露 `build_ref`，原 `run` 所需的旧模型对拍退出。 |
| `testcase/xs-bugcase/CASE_026/Makefile` | `build` 只构建局部 Verilator 参考库，可独立运行 `verify-extraction`；原 `run`、`reproduce` 退出。 |
| Wolvrix `app/inspect_firrtl_nodes.cpp` | 支持当前 SemanticTree 的节点、op 归属、锚点和绑定统计。带树输入跑 flatten、常量分析及 DCE，再做 JSON 往返；旧 partition 参数、调度快照及 merge trace 退出。 |
| Wolvrix `app/pybind/native/actions/store.cpp` | 从持久化键直接识别旧 GRH fixed-point body 以保持 provenance 计数；移除 `store_text` 和旧 simplify 类型依赖。 |
| Wolvrix `lib/transform/input_validation.hpp`、`rewrite.hpp` | 通用校验保留 GRH dialect 与原语义能力限制，停止解读旧分区和 logic-domain 属性。 |
| Wolvrix `lib/dialect/grh/ops.cpp`、`lib/transform/split_nodes.cpp`、`split_static_array.cpp` | 普通寄存器写、system task、DPI 和拆分不再根据单时钟标记免除事件。标签兼容的 FIRRTL provenance 与数组类型检查保留。 |
| Wolvrix `tests/ingest/firrtl_test_fixture.hpp` | 接续通用的命名 pass 执行、验证和诊断汇集。 |
| Wolvrix `tests/ingest/test_firrtl_{array_update,comb,effects,node_attributes}.cpp` | 改用原生 update 保留/拒绝、FIRRTL 入图、effect 结构与普通根节点往返；不同路径的观察缺口逐项登记。 |
| Wolvrix `tests/transform/test_grh_passes.cpp` | 接续通用测试集合，保持 GRH 验证、JSON、生成组、替换与语义归属；AND 零改为读常量字面量。 |
| Wolvrix `tests/transform/test_dce_array_update.cpp`、`test_f31_dce_singleton_state_index.cpp` | 分别用变换幂等性、未知索引图不变化检查保留原结构回归。 |
| Wolvrix `tests/transform/test_f32_split_nodes.cpp`、`test_split_static_array_pass.cpp` | 用端口集合及 SemanticTree 有效性检查对拍原先观测的边界。 |
| Wolvrix `tests/transform/test_f32_used_bits.cpp`、`test_f32_used_bits_array_state.cpp`、`test_f33_constant_analysis.cpp`、`test_f33_constant_state.cpp` | 直接使用原生通用 pass，保留结构与部分 JSON 往返检查；原观测值及后端转换检查移入停用清单。 |
| Wolvrix `docs/transform/grh-expression-passes.md`、`docs/ingest/{firrtl-combinational,firrtl-effects,firrtl-memory,firrtl-state,mixed,node-attributes}.md` | 文档以存活的 GRH passes、摄入结构、JSON 及语义边界描述当前接口；旧下游模型说明留在标签。 |

边界上的能力损失另有两处。第一，工作流仍能单独准备源输入、捕获参考 FST、映射并打包 trace。重建 ROB 布局和配对 TSV 原本依赖生成模型头，当前需提供已有文件，后继模型接入时再确定布局生成器。第二，F45 仍可从当前 FIRRTL 重建边清单，原有绑定生成身份的旧单时钟 checkpoint 回放从标签重现。两者均在摄入端点之后。

## 验收门与数据

日志目录为 `ptmp/grhsim-mt/logs/M1-B5/`。Make 使用 clang/clang++ 和项目环境。Python 测试先经 `py_install` 构建绑定。

| Make 入口 | 通过 | 失败 | 证据 |
| --- | ---: | ---: | --- |
| `test_wolvrix` | 102 | 0 | `make-test_wolvrix.log`，全量构建与 CTest |
| `test_ingest_driver` | 1 | 0 | `make-test_ingest_driver.log` |
| `test_ingest_session` | 4 | 0 | `make-python-gates.log` |
| `test_ingest_mixed` | 1 | 0 | `make-test_ingest_mixed.log` |
| `test_ingest_python` | 9 | 0 | `make-python-gates.log`，含 4 个 session 测试 |
| `test_ingest_indexes` | 1 | 0 | `make-test_ingest_indexes.log` |
| `benchmark_xs_firrtl_ingest` 整机 | 3 | 0 | `make-benchmark-newxs.log`、`make-benchmark-tag-isolated.log`、`make-benchmark-main-repeat.log` |
| `xs_firrtl_inputs` 与 `rob-firrtl-input` | 2 | 0 | `make-xs_firrtl_inputs-rob.log`、`make-rob-firrtl-input.log` 与 `rob-input-checksums.log` |
| `benchmark_xs_firrtl_ingest` 独立 ROB | 1 | 0 | `make-benchmark-rob.log`，10 模块、266,344,634 字节，摄入 30.54 秒 |
| `test_xs_workflow test_xs_firrtl_workflow test_grh_snapshot` | 64 | 0 | `make-workflow-checks.log`，6 + 51 + 7 |
| `test_f32_benchmark_contract test_f32_performance_contract test_f33_performance_contract` | 37 | 0 | `make-remaining-reference-contracts.log`，8 + 21 + 8 |
| `make -C testcase/xs-components rob-test-scripts` | 11 | 0 | `make-rob-test-scripts.log` |

整机使用 M0 已生成的新版香山 `d2018eb9a` 的 `SimTop.fir`（1,912,907,322 字节，SHA-256 `0ecdeeb40a3bb32b59e32bcc0c7c989107277aa1c481cfebc3424a4e2343ea13`），附同次生成使用的 DiffTest `SimJTAG.v`。三个有效整机样本的 manifest 字节相同，lower threads 为 1，Verification 三层开启，测量范围为原生 `read_sources` 摄入。标签用同一 Make wrapper 加载标签独立构建的库，`native-identity.json` 记录实际加载路径与哈希。未重新生成 RTL。

| 版本 | 摄入墙钟 | 峰值 RSS |
| --- | ---: | ---: |
| Wolvrix `adb91bb4` | 140.14 秒 | 41,760,144 KiB |
| 主检出第一次 | 161.01 秒 | 41,694,308 KiB |
| 主检出复测，接续标签样本 | 139.85 秒 | 41,781,676 KiB |

主检出第一次与标签原生构建有重叠。另有一次标签基准试跑被已安装的 editable 包接管，依据库身份剔除；有效标签样本用 `python3 -S` 和独立构建的 `PYTHONPATH` 完成。整机通过判定按摄入成功；测试规模不用于判定性能变化。

从 M1-B1 的标签日志 **117 通过、0 失败**到 M1-B5 **102 通过、0 失败**。101 个注册名沿用，16 个旧注册名退出，新增 `transform-grh-passes` 承接原 `grhsim-transform-tests` 的通用部分。M1-B2 的 364 条与 M1-B3 的 7 处仿真观察均已列入[停用断言](M1-disabled-assertions.md)。这些观察独立于 CTest 注册计数。

### 可选的 `test_firrtl_target`

主检出和 Wolvrix 标签构建，均用原生 `firrtl-target` 处理同一份冻结输入 `ptmp/xs/rtl/rtl/SimTop.fir`（1,671,325,062 字节）。两次均建成可执行文件，且在 ClockGate 的 `hier-flatten` 后于 `latch-transparent-read` 报 `Transparent latch read requires support for SemanticTree membership`。证据为 `make-test_firrtl_target-{main,tag}.log`。标签测试包含原本在此之前的仿真生成步骤，也到达了同一失败点。

Wolvrix `b9b61d64` 已在 `LatchTransparentReadPass` 的输入校验中拒绝同时有语义树和 `grh.latchReadPort` 的图。标签测试的 ClockGate 分支直接执行上述两个 pass，中间没有 `event-exemption`。M1-B1 的 `b2fdb5e8` 删除的是通用分区/仿真元数据检查和单时钟旁路，latch 校验本身无 diff。此处是标签已有缺口，保留独立跟踪，正式摄入门全过。

## 剩余引用

对两仓使用忽略大小写的 `rg -il --hidden grhsim`，排除 Git 元数据、`build/`、`ptmp/`、`pdocs/`、`reference/`、`wolvrix/external/` 以及 `testcase/{hdlbits,openc910,xiangshan}/`。初始命中 61 个文件，复查 59 个。逐文件记录在 `reference-classification.tsv`。

| 分类 | 命中 | 处置 |
| --- | ---: | --- |
| intentional-compat | 16 | Wolvrix 的 `store.cpp`、`firrtl_provenance.hpp`、`load.cpp`、`wolvrix.cpp`、`grh/ops.cpp`、`node_evolution.cpp`、`test_grh_sim_foundation.cpp`、`test_load_json_file.cpp` 保留持久化/trace 拼写与测试。外层为本地资料忽略项、可视化 latch 显示、DiffTest harness capture 及测试、ROB 旧布局解析及测试、RAB 证据目录、FST 信号命名约定。 |
| historical record | 43 | 退役目标缺席检查，BigComb/XS bugcase/XS component 的历史驱动、夹具注释、ROOT_CAUSE 和 README。保留的 Make 路径不会调用旧生成器。 |
| to fix | 0 | 已移除 F32/F33 对已退役 profiling 环境变量的登记。XS components、ROB、CASE_026、CASE_027 的 README 已标清现用入口与标签中的复现命令。 |

## 后续衔接

- M3 重新接入 `run_hdlbits_grhsim`。M4 接续 activity schedule、RepCut 与打包；M5 接续整机工具链及 DiffTest 运行时 ABI。
- M7 恢复 364 + 7 条记录中的观察，接入带语义树的 FIRRTL。ClockGate 的 `latch-transparent-read` 缺口须在该路径需要该 pass 时解决。组件后端对比、ROB trace 的新布局与记录比较届时按后端重新接线。
- 无需用户决定的阻塞项。独立但对历史形状、指标或冻结输入有依赖的 O9–O12 工具保留在标签，当前入口按上述范围验收。

## 附表 M1-B4 结束时的逐文件删除清单

每行第一列为 Git 统计的删除行数，后接仓库内路径。O 组位于外层，W 组位于 Wolvrix 根。两个 M1-B5 已恢复的旧路径也列在附表。

<details>
<summary>O1 事件流水线、运行时、参考比对和整机 DiffTest 入口（18 个文件，3,097 行）</summary>

```text
   73  scripts/grhsim/difftest.mk
  146  scripts/grhsim/difftest.py
  283  scripts/grhsim/emit.mk
  677  scripts/grhsim/emit.py
   63  scripts/grhsim/partition.mk
  300  scripts/grhsim/partition.py
   60  scripts/grhsim/reference.mk
  296  scripts/grhsim/reference.py
  110  scripts/grhsim/relink.py
   52  scripts/grhsim/runtime.mk
   61  scripts/grhsim/simplify.mk
  420  scripts/grhsim/simplify.py
   60  scripts/grhsim/termination.py
  131  scripts/grhsim/xiangshan-build.mk
   25  scripts/grhsim/xiangshan.mk
  192  scripts/grhsim/xiangshan_build.py
   84  scripts/grhsim/xs-run.mk
   64  scripts/grhsim/xs_guard.py
```

</details>

<details>
<summary>O2 采样、重放、归因和 LogPerf（84 个文件，14,252 行）</summary>

```text
   94  scripts/grhsim/history/logperf-r62-provenance.mk
   13  scripts/grhsim/history/logperf-r64-report.mk
  126  scripts/grhsim/history/logperf-r64.mk
  328  scripts/grhsim/history/logperf_provenance.py
  217  scripts/grhsim/history/logperf_r64.py
   91  scripts/grhsim/history/logperf_r64_guards.py
  327  scripts/grhsim/history/logperf_r64_report.py
  370  scripts/grhsim/history/logperf_replay.cpp
   27  scripts/grhsim/history/logperf_replay.hpp
   32  scripts/grhsim/history/r13-sample.mk
   13  scripts/grhsim/history/r16-analysis.mk
   76  scripts/grhsim/history/r16-measure.mk
   30  scripts/grhsim/history/r16-samples.mk
   22  scripts/grhsim/history/r26-frontier-static.mk
  124  scripts/grhsim/history/r26-measure.mk
   16  scripts/grhsim/history/r26-perf-analysis.mk
   12  scripts/grhsim/history/r26-static-r25.mk
  223  scripts/grhsim/history/r27-measure.mk
   17  scripts/grhsim/history/r27-metrics.mk
   10  scripts/grhsim/history/r28-analysis.mk
   26  scripts/grhsim/history/r28-frontier-sample.mk
   39  scripts/grhsim/history/r28-sample.mk
   70  scripts/grhsim/history/r57-analysis.mk
  141  scripts/grhsim/history/r57-sampling.mk
   34  scripts/grhsim/history/r57-tables.mk
  380  scripts/grhsim/history/r58-attribution.py
   28  scripts/grhsim/history/r58-audit.mk
  136  scripts/grhsim/history/r58.mk
  306  scripts/grhsim/history/r58_compare.py
  121  scripts/grhsim/history/r58_sampling.py
   43  scripts/grhsim/history/r58_trace.py
   61  scripts/grhsim/history/r63-branch.mk
   17  scripts/grhsim/history/r63-history.mk
   13  scripts/grhsim/history/r63-metrics.mk
   18  scripts/grhsim/history/r63-whole.mk
  169  scripts/grhsim/history/r63_branch.py
  223  scripts/grhsim/history/r63_history.py
  348  scripts/grhsim/history/r63_metrics.py
  273  scripts/grhsim/history/r63_whole.py
  106  scripts/grhsim/logperf-count.mk
   89  scripts/grhsim/logperf-gsim.mk
   77  scripts/grhsim/logperf-measure.mk
   30  scripts/grhsim/logperf-r61.mk
   40  scripts/grhsim/logperf-r62-iteration.mk
   85  scripts/grhsim/logperf-replay.mk
   83  scripts/grhsim/logperf-statics.mk
   14  scripts/grhsim/logperf-trace-berti-downstream.tsv
    6  scripts/grhsim/logperf-trace-berti-training.tsv
   58  scripts/grhsim/logperf-trace-mmu-ifu.tsv
    3  scripts/grhsim/logperf-trace-stream-mode.tsv
    5  scripts/grhsim/logperf-trace-vsmerge.tsv
   80  scripts/grhsim/logperf-trace.mk
  190  scripts/grhsim/logperf.mk
   20  scripts/grhsim/logperf_count_snapshot.hpp
  209  scripts/grhsim/logperf_counts.py
  376  scripts/grhsim/logperf_extract.py
  453  scripts/grhsim/logperf_measure.cpp
  237  scripts/grhsim/logperf_measure.py
  451  scripts/grhsim/logperf_pack.cpp
  181  scripts/grhsim/logperf_pack_state.cpp
  117  scripts/grhsim/logperf_replay_adapter.py
   18  scripts/grhsim/logperf_smoke.cpp
   94  scripts/grhsim/logperf_state.py
  370  scripts/grhsim/logperf_static.py
  480  scripts/grhsim/logperf_trace.py
  343  scripts/grhsim/logperf_verify.cpp
   72  scripts/grhsim/measurement.mk
  278  scripts/grhsim/measurement.py
  364  scripts/grhsim/measurement_summary.py
   81  scripts/grhsim/medium.py
   65  scripts/grhsim/profile.py
    5  scripts/grhsim/provenance.mk
 2726  scripts/grhsim/provenance.py
  159  scripts/grhsim/query_sample_signatures.py
  313  scripts/grhsim/read_sample.py
   83  scripts/grhsim/replay.mk
   25  scripts/grhsim/rtl-attribution.mk
  330  scripts/grhsim/rtl_attribution.py
  325  scripts/grhsim/rtl_attribution_branches.py
  137  scripts/grhsim/rtl_attribution_capture.py
  207  scripts/grhsim/rtl_attribution_sources.py
   95  scripts/grhsim/test_sample_signature_output.py
   57  scripts/grhsim/test_sample_signature_query.py
  101  scripts/grhsim/verify_measurement_trace.py
```

</details>

<details>
<summary>O3 ROB 事件模型、回放和特定 Verilator 配方（11 个文件，1,848 行）</summary>

```text
   12  scripts/grhsim/rob-gsim-build.mk
   95  scripts/grhsim/rob-link.mk
  164  scripts/grhsim/rob-models.mk
  214  scripts/grhsim/rob-trace.mk
   48  scripts/grhsim/rob.mk
  394  scripts/grhsim/rob_adapter.py
   31  scripts/grhsim/rob_link_order.py
  262  scripts/grhsim/rob_measure.py
   82  scripts/grhsim/rob_model_stats.py
  504  scripts/grhsim/rob_replay.cpp
   42  scripts/grhsim/rob_replay.hpp
```

</details>

<details>
<summary>O4 F47/F48/F49/F50/F51/F53 试验流程（137 个文件，26,503 行）</summary>

```text
  108  scripts/f47/Makefile
  105  scripts/f47/coremark_trace.py
  266  scripts/f47/node_activity.py
  286  scripts/f47/run_perf.py
  397  scripts/f47/runtime_attribution.py
  130  scripts/f47/tuning.mk
  302  scripts/f47/tuning.py
   77  scripts/f47/validate.py
  114  scripts/f48/Makefile
  304  scripts/f48/attribution.py
  197  scripts/f48/branch_classify.py
  414  scripts/f48/branch_record.py
  217  scripts/f48/construct_attribution.py
  336  scripts/f48/dispatch.py
  159  scripts/f48/finalize_r17.py
  113  scripts/f48/gap.py
  711  scripts/f48/gate.py
  287  scripts/f48/isomorphism.py
  360  scripts/f48/isomorphism_cpp.py
  495  scripts/f48/isomorphism_giants.py
  347  scripts/f48/isomorphism_layout.py
  282  scripts/f48/isomorphism_report.py
  183  scripts/f48/isomorphism_weights.py
   27  scripts/f48/launch.sh
    7  scripts/f48/line-tables.mk
  368  scripts/f48/measure_pmu.py
  352  scripts/f48/mispredict_constructs.py
  203  scripts/f48/noise.py
  251  scripts/f48/placement.py
  137  scripts/f48/static_counts.py
  218  scripts/f49/Makefile
   48  scripts/f49/counting.mk
  369  scripts/f49/counting.py
   43  scripts/f49/gate.mk
  340  scripts/f49/gate_check.py
   67  scripts/f49/inputs_check.py
  203  scripts/f49/inventory.py
   96  scripts/f49/lifecycle_check.py
  160  scripts/f49/load_metadata.py
   12  scripts/f49/machine.json
   33  scripts/f49/machine.py
   46  scripts/f49/measurement.mk
  257  scripts/f49/measurement.py
   52  scripts/f49/measurement_check.py
  256  scripts/f49/metrics.py
   35  scripts/f49/models.mk
  293  scripts/f49/models.py
  121  scripts/f49/reference.py
  524  scripts/f49/run_gate.py
  251  scripts/f49/sampling.py
   28  scripts/f49/writer-census.mk
  359  scripts/f49/writer_census.py
  151  scripts/f50/Makefile
  300  scripts/f50/call_census.py
  386  scripts/f50/census.py
   52  scripts/f50/emit_semantics.py
   41  scripts/f50/partition_census.py
   46  scripts/f50/semantics.mk
   14  scripts/f51/Makefile
   56  scripts/f51/build.mk
  382  scripts/f51/builds.py
  100  scripts/f51/capacity.mk
   19  scripts/f51/gate.mk
   52  scripts/f51/gen.mk
  313  scripts/f51/gen_compare.py
   34  scripts/f51/gen_constant.mk
   29  scripts/f51/gen_dce.mk
   67  scripts/f51/gen_emit.mk
   61  scripts/f51/gen_measure.py
   64  scripts/f51/gen_partition-verify.mk
   54  scripts/f51/gen_partition-verify_replay.py
   36  scripts/f51/gen_prep.mk
  245  scripts/f51/gen_prep_frontier.py
  301  scripts/f51/gen_prep_replay_compare.py
  175  scripts/f51/gen_prep_replay_worker.py
  229  scripts/f51/gen_profile.py
  311  scripts/f51/gen_report.py
  293  scripts/f51/gen_run.py
   42  scripts/f51/gen_split-nodes.mk
   16  scripts/f51/machine.json
  152  scripts/f51/measure.mk
  216  scripts/f51/measure_deconfound.py
  564  scripts/f51/measure_profile.py
   60  scripts/f51/measure_r04.mk
  302  scripts/f51/measure_r04_data.py
  422  scripts/f51/measure_r04_fetch.py
  517  scripts/f51/measure_r04_layout.py
  209  scripts/f51/measure_r04_report.py
  263  scripts/f51/measure_r04_run.py
  191  scripts/f51/measure_r07.mk
   75  scripts/f51/measure_r07_variant.py
   29  scripts/f51/measure_r09.mk
  285  scripts/f51/measure_r09_activation.py
  511  scripts/f51/measure_r09_attribution.py
  129  scripts/f51/measure_r09_decomposition.py
  694  scripts/f51/measure_r09_matched.py
   62  scripts/f51/measure_r09b.mk
  618  scripts/f51/measure_r09b_complete.py
  100  scripts/f51/measure_r09b_event.py
  311  scripts/f51/measure_r09b_gsim.py
  206  scripts/f51/measure_r09b_inventory.py
  307  scripts/f51/measure_r09b_normalize.py
  178  scripts/f51/measure_r09b_reconcile.py
  454  scripts/f51/measure_r09b_scale.py
   89  scripts/f51/measure_r09b_storage.py
   46  scripts/f51/measure_r17.mk
   13  scripts/f51/measure_r17_graph.mk
  297  scripts/f51/measure_r17_graph.py
  454  scripts/f51/measure_r17_shapes.py
   96  scripts/f51/measure_report.py
  256  scripts/f51/measure_schedule.py
  161  scripts/f51/measure_static.py
  231  scripts/f51/measure_static_lines.py
   52  scripts/f51/r02.mk
   16  scripts/f51/r05.mk
  104  scripts/f51/r05_build.py
   46  scripts/f51/r05_sample.mk
   93  scripts/f51/r06.mk
   95  scripts/f51/r17.mk
   29  scripts/f51/r17_replay.py
   26  scripts/f51/regen.py
   23  scripts/f51/replay.mk
  374  scripts/f51/run_gate.py
   72  scripts/f51/timing.py
   56  scripts/f51/timing_check.py
  191  scripts/f51/verdict.py
  177  scripts/f51/verdict_check.py
   71  scripts/f53/Makefile
  127  scripts/f53/build.mk
   23  scripts/f53/frame_stats.mk
   85  scripts/f53/frame_stats.py
  250  scripts/f53/frontier.py
  302  scripts/f53/round_clock.py
  119  scripts/f53/sample.py
  220  scripts/f53/static_count.py
  150  scripts/f53/test_round_clock.py
   89  scripts/f53/test_static_count.py
```

</details>

<details>
<summary>O5 规则表校验、退役检查和仿真入口（16 个文件，4,141 行）</summary>

```text
  384  scripts/check_grhsim_rule_entries.py
  430  scripts/check_grhsim_rule_options.py
  383  scripts/check_grhsim_rules.py
  147  scripts/check_remove_grhsim_ir.py
   91  scripts/grhsim_checkpoint_identity.py
  394  scripts/grhsim_flow.py
  123  scripts/reemit_grhsim.py
  104  scripts/test_grhsim_checkpoint_identity.py
  339  scripts/test_grhsim_flow.py
  312  scripts/test_grhsim_grh_reader.py
  294  scripts/test_grhsim_readable.py
  148  scripts/test_remove_grhsim_ir_tooling.py
   91  scripts/test_xs_firrtl_checkpoint.py
  221  scripts/test_xs_grhsim_reset.py
  103  scripts/wolvrix_hdlbits_grhsim.py
  577  scripts/wolvrix_xs_grhsim.py
```

</details>

<details>
<summary>O6 旧模型计数、性能和静态诊断（120 个文件，39,034 行）</summary>

```text
  261  scripts/analyze_f24_activation_edges.py
  338  scripts/benchmark_grhsim_ir.py
  125  scripts/capture_f38_compute_trace.py
  252  scripts/census_f39_compute_membership.py
  789  scripts/compare_f38_partition_traces.py
  139  scripts/compare_f46_supernode_members.py
   80  scripts/grhsim_algebra_residue_stats.py
  365  scripts/grhsim_batch_profile_compare.py
  557  scripts/grhsim_bit_update_census.py
  200  scripts/grhsim_bitselect_const_census.py
  320  scripts/grhsim_bitselect_fusion_census.py
   95  scripts/grhsim_boundary_layout_stats.py
  333  scripts/grhsim_boundary_pack_census.py
  218  scripts/grhsim_boundary_pack_profit_census.py
  252  scripts/grhsim_boundary_pack_static_census.py
  168  scripts/grhsim_branch_decomp_stats.py
  693  scripts/grhsim_bucket_dyn_price.py
  151  scripts/grhsim_canon_sim_stats.py
   77  scripts/grhsim_cast_fold_census.py
   95  scripts/grhsim_change_implication_stats.py
  173  scripts/grhsim_commit_cluster_stats.py
  615  scripts/grhsim_commit_history_stats.py
   65  scripts/grhsim_compile_time_wrapper.sh
   97  scripts/grhsim_compute_anatomy_stats.py
  387  scripts/grhsim_compute_batch_overlap.py
  122  scripts/grhsim_compute_storage_stats.py
  336  scripts/grhsim_cone_clone_census.py
  317  scripts/grhsim_cone_guard_census.py
  240  scripts/grhsim_cone_replicate_stats.py
  173  scripts/grhsim_cpu_profile.py
  288  scripts/grhsim_declared_pack_census.py
  441  scripts/grhsim_demonitor_census.py
  281  scripts/grhsim_demonitor_gates.py
   50  scripts/grhsim_disasm_census.py
 1045  scripts/grhsim_dyn_iclass_profile.py
  163  scripts/grhsim_dynamic_stats.py
  383  scripts/grhsim_edgecomplete_census.py
  263  scripts/grhsim_edgecomplete_gates.py
  342  scripts/grhsim_eq_field_fold_census.py
  202  scripts/grhsim_execution_counts.py
   94  scripts/grhsim_fanout_span_stats.py
  114  scripts/grhsim_fanout_structure_stats.py
  287  scripts/grhsim_fuse_chain_stats.py
  219  scripts/grhsim_fuse_expr_census.py
  349  scripts/grhsim_gather_hoist_census.py
 1502  scripts/grhsim_gsim_module_compare.py
  307  scripts/grhsim_guard_absorb_stats.py
  614  scripts/grhsim_guarded_write_census.py
   60  scripts/grhsim_history_sharing_stats.py
  526  scripts/grhsim_ir_pools_census.py
  163  scripts/grhsim_kernel_cooccur_stats.py
  840  scripts/grhsim_kind_cost_census.py
   93  scripts/grhsim_lane_fusion_stats.py
  238  scripts/grhsim_lazy_select_stats.py
  168  scripts/grhsim_localization_stats.py
  878  scripts/grhsim_lut_cone_stats.py
  510  scripts/grhsim_migrate_ec_census.py
  586  scripts/grhsim_migrate_ec_gates.py
  356  scripts/grhsim_migration_census.py
  375  scripts/grhsim_migration_gates.py
  187  scripts/grhsim_misc_form_stats.py
 1177  scripts/grhsim_module_attribution.py
  457  scripts/grhsim_motifs_census.py
  223  scripts/grhsim_mux_algebra_census.py
  145  scripts/grhsim_mux_fusion_stats.py
  256  scripts/grhsim_mux_region_stats.py
  404  scripts/grhsim_native_work_compare.py
  239  scripts/grhsim_nonsink_publication_stats.py
  131  scripts/grhsim_op_mix_stats.py
  550  scripts/grhsim_opt_metrics.py
 1291  scripts/grhsim_paired_cone_diff.py
  388  scripts/grhsim_pc_costs.py
  437  scripts/grhsim_perf_search.py
   64  scripts/grhsim_predicate_stats.py
  527  scripts/grhsim_rat_gcone_census.py
   40  scripts/grhsim_replicate_stats.py
  840  scripts/grhsim_reset_write_census.py
  476  scripts/grhsim_residual_write_cones.py
  377  scripts/grhsim_residue_fold_census.py
  507  scripts/grhsim_residue_fold_gates.py
  320  scripts/grhsim_runtime_profile_compare.py
   77  scripts/grhsim_slice_chain_stats.py
  303  scripts/grhsim_state_read_stats.py
  689  scripts/grhsim_supernode_origin_stats.py
  104  scripts/grhsim_task_read_cache_stats.py
  502  scripts/grhsim_topocut_stats.py
  426  scripts/grhsim_used_bits_stats.py
  629  scripts/grhsim_vchg_profile.py
  182  scripts/no0087_collect_metrics.py
  113  scripts/profile_grhsim_ir.py
   38  scripts/report_f46_merge_pairs.jq
  139  scripts/test_analyze_f24_activation_edges.py
  144  scripts/test_benchmark_grhsim_ir.py
  180  scripts/test_f38_partition_traces.py
  369  scripts/test_grhsim_bit_update_census.py
  275  scripts/test_grhsim_bucket_dyn_price.py
   88  scripts/test_grhsim_cpu_profile.py
  160  scripts/test_grhsim_demonitor_census.py
  124  scripts/test_grhsim_demonitor_gates.py
  546  scripts/test_grhsim_dyn_iclass_profile.py
  195  scripts/test_grhsim_edgecomplete_census.py
  177  scripts/test_grhsim_edgecomplete_gates.py
  190  scripts/test_grhsim_execution_counts.py
  356  scripts/test_grhsim_gsim_module_compare.py
  428  scripts/test_grhsim_guarded_write_census.py
  302  scripts/test_grhsim_kind_cost_census.py
  277  scripts/test_grhsim_migrate_ec_census.py
  428  scripts/test_grhsim_migrate_ec_gates.py
  160  scripts/test_grhsim_migration_census.py
  220  scripts/test_grhsim_migration_gates.py
   56  scripts/test_grhsim_module_attribution.py
  150  scripts/test_grhsim_native_work_compare.py
  348  scripts/test_grhsim_paired_cone_diff.py
  391  scripts/test_grhsim_perf_search.py
  249  scripts/test_grhsim_rat_gcone_census.py
  240  scripts/test_grhsim_residual_write_cones.py
  269  scripts/test_grhsim_residue_fold_census.py
  377  scripts/test_grhsim_residue_fold_gates.py
  205  scripts/test_grhsim_vchg_profile.py
  122  scripts/xs_no0076_stats.py
```

</details>

<details>
<summary>O7 独立 workload 的旧对拍（9 个文件，2,356 行）</summary>

```text
   32  testcase/xs-bugcase/CASE_027/Makefile
   49  testcase/xs-components/scripts/collect_matrix.py
  350  testcase/xs-components/scripts/collect_runtime_profile_matrix.py
  423  testcase/xs-components/scripts/compare_rob.py
  110  testcase/xs-components/scripts/model_stats.py
  631  testcase/xs-components/scripts/regress_runtime_cost_model.py
  293  testcase/xs-components/scripts/rob_array_create_ab.py
  162  testcase/xs-components/scripts/strip_rob_asserts.py
  306  testcase/xs-components/scripts/verify_grhsim_vs_verilator.py
```

</details>

<details>
<summary>O8 独立 ROB FIRRTL 输入准备（1 个文件，62 行）</summary>

```text
   62  scripts/grhsim/rob_firrtl_input.py
```

</details>

<details>
<summary>O9 F49/F50 ROB 波形参考输入工具（3 个文件，136 行）</summary>

```text
    5  scripts/grhsim/rob-tap-hier.vlt
   60  scripts/grhsim/rob_tap_perf_overlay.py
   71  scripts/grhsim/rob_trace_identity.py
```

</details>

<details>
<summary>O10 F51 独立编译器摄入重放（2 个文件，83 行）</summary>

```text
   55  scripts/f51/gen_ingest.mk
   28  scripts/f51/gen_ingest_request.py
```

</details>

<details>
<summary>O11 ROB 已采集记录的定义域比较（2 个文件，464 行）</summary>

```text
  121  scripts/test_xs_firrtl_rob_oob_audit.py
  343  scripts/xs_firrtl_rob_oob_audit.py
```

</details>

<details>
<summary>O12 部分独立参考采集和语义清单（5 个文件，968 行）</summary>

```text
  295  scripts/capture_f44_prepartition_nodes.py
   71  scripts/export_f44_grh_prepartition.py
   68  scripts/grhsim/xs_trace.py
  376  scripts/gsim_runtime_profile_compare.py
  158  scripts/test_gsim_runtime_profile_compare.py
```

</details>

<details>
<summary>O13 通用产物身份测试（1 个文件，58 行）</summary>

```text
   58  scripts/test_grhsim_provenance.py
```

</details>

<details>
<summary>W1 仿真 dialect、CPU 变换与事件豁免（19 个文件，5,334 行）</summary>

```text
   38  include/dialect/grhsim/ops.hpp
   24  include/transform/event_exemption.hpp
   41  include/transform/grhsim/activity-partition.hpp
   24  include/transform/grhsim/grh-to-grhsim.hpp
   40  include/transform/grhsim/nba-schedule.hpp
   20  include/transform/grhsim/split-compute-nba.hpp
   21  include/transform/grhsim/split-event-output.hpp
   33  include/transform/grhsim/validation.hpp
  511  lib/dialect/grhsim/ops.cpp
  314  lib/transform/event_exemption.cpp
 1417  lib/transform/grhsim/activity-partition.cpp
  333  lib/transform/grhsim/event-partition.cpp
   42  lib/transform/grhsim/event-partition.hpp
  963  lib/transform/grhsim/grh-to-grhsim.cpp
  213  lib/transform/grhsim/partition-internal.hpp
  125  lib/transform/grhsim/rewrite.hpp
  541  lib/transform/grhsim/split-compute-nba.cpp
  205  lib/transform/grhsim/split-event-output.cpp
  429  lib/transform/grhsim/validation.cpp
```

</details>

<details>
<summary>W2 分阶段 simplify、guide、partition、emit 与会话状态（48 个文件，19,978 行）</summary>

```text
   95  app/grhsim_guide_size.cpp
   14  include/transform/grhsim-emit/emit.hpp
  221  include/transform/grhsim-emit/shape.hpp
   87  include/transform/grhsim-emit/skeleton.hpp
   60  include/transform/grhsim-guide/model.hpp
   17  include/transform/grhsim-guide/size.hpp
  104  include/transform/grhsim-partition/agenda.hpp
   36  include/transform/grhsim-partition/decode.hpp
  151  include/transform/grhsim-partition/local.hpp
  259  include/transform/grhsim-partition/partition.hpp
   26  include/transform/grhsim-partition/shape.hpp
   29  include/transform/grhsim-partition/skeleton.hpp
  112  include/transform/grhsim-simplify/simplify.hpp
  343  lib/transform/grhsim-emit/passes.cpp
  279  lib/transform/grhsim-emit/shape-internal.hpp
 1962  lib/transform/grhsim-emit/shape.cpp
 1185  lib/transform/grhsim-emit/skeleton.cpp
   31  lib/transform/grhsim-event-session.hpp
  339  lib/transform/grhsim-guide/model.cpp
   73  lib/transform/grhsim-guide/passes.cpp
  165  lib/transform/grhsim-guide/size.cpp
  368  lib/transform/grhsim-partition/checkpoint.cpp
  292  lib/transform/grhsim-partition/cones.cpp
  170  lib/transform/grhsim-partition/decode.cpp
  405  lib/transform/grhsim-partition/duplicate.cpp
   17  lib/transform/grhsim-partition/local-internal.hpp
  542  lib/transform/grhsim-partition/local.cpp
 1251  lib/transform/grhsim-partition/order.cpp
 1621  lib/transform/grhsim-partition/partition.cpp
  799  lib/transform/grhsim-partition/passes.cpp
   70  lib/transform/grhsim-partition/shape-decisions.hpp
 1251  lib/transform/grhsim-partition/shape.cpp
  119  lib/transform/grhsim-partition/skeleton-decisions.hpp
  505  lib/transform/grhsim-partition/skeleton.cpp
  399  lib/transform/grhsim-partition/verify-plan.cpp
  643  lib/transform/grhsim-partition/verify.cpp
 1766  lib/transform/grhsim-simplify/eliminate.cpp
  623  lib/transform/grhsim-simplify/import.cpp
   81  lib/transform/grhsim-simplify/local-bits.hpp
  746  lib/transform/grhsim-simplify/local-rules.cpp
  160  lib/transform/grhsim-simplify/local-rules.hpp
 1365  lib/transform/grhsim-simplify/normalize.cpp
  566  lib/transform/grhsim-simplify/passes.cpp
   24  lib/transform/grhsim-simplify/shape-rules.cpp
   61  lib/transform/grhsim-simplify/shape-rules.hpp
  253  lib/transform/grhsim-simplify/state-declarations.cpp
  274  lib/transform/grhsim-simplify/verify.cpp
   19  lib/transform/grhsim-stats.hpp
```

</details>

<details>
<summary>W3 CPU/事件 writer、文本存储和运行时（15 个文件，13,549 行）</summary>

```text
   14  include/emit/grhsim-emit/writer.hpp
   41  include/emit/grhsim/cpu-st-cpp.hpp
   41  include/emit/grhsim/readable-store.hpp
   18  include/emit/grhsim_runtime.hpp
   68  include/emit/readmem.hpp
  977  lib/emit/grhsim-emit/runtime_text.hpp
  300  lib/emit/grhsim-emit/window_runtime_text.hpp
  951  lib/emit/grhsim-emit/writer.cpp
 6486  lib/emit/grhsim/cpu-st-cpp.cpp
  677  lib/emit/grhsim/function-writer.cpp
  106  lib/emit/grhsim/function-writer.hpp
  147  lib/emit/grhsim/json-writer.hpp
  433  lib/emit/grhsim/readable-store.cpp
  214  lib/emit/grhsim/reset-write-guards.hpp
 3076  lib/emit/grhsim_runtime.cpp
```

</details>

<details>
<summary>W4 采样重放与孤立接口（7 个文件，1,767 行）</summary>

```text
  153  app/grhsim_sample_activity.hpp
  618  app/grhsim_sample_replay.cpp
  287  app/grhsim_sample_signature_writer.hpp
   76  include/core/sample_replay.hpp
   36  include/transform/hrbcut.hpp
   18  include/transform/replay_eval.hpp
  579  lib/core/sample_replay.cpp
```

</details>

<details>
<summary>W5 仿真回归、驱动、输入与专用 oracle（42 个文件，18,985 行）</summary>

```text
   79  tests/emit/data/f50/event.sv
  291  tests/emit/data/f50/event_driver.cpp
    8  tests/emit/data/f50/pending.sv
   51  tests/emit/data/f50/pending_driver.cpp
   30  tests/emit/data/grhsim-event/clocks_sd.sv
   54  tests/emit/data/grhsim-event/clocks_sd_driver.cpp
  161  tests/emit/data/grhsim-event/difftest_driver.cpp
    6  tests/emit/data/grhsim-event/difftest_packed.h
   60  tests/emit/data/grhsim-event/difftest_simtop.sv
   71  tests/emit/data/grhsim-event/memory.fir
   45  tests/emit/data/grhsim-event/memory_driver.cpp
    3  tests/emit/data/grhsim-event/runtime.bin
    4  tests/emit/data/grhsim-event/runtime.hex
   34  tests/emit/data/grhsim-event/runtime.sv
   39  tests/emit/data/grhsim-event/runtime_driver.cpp
   21  tests/emit/data/grhsim-event/sample_replay.sv
   43  tests/emit/data/grhsim-event/sample_replay_driver.cpp
   30  tests/emit/data/grhsim-event/sram_component.cpp
   16  tests/emit/data/grhsim-event/termination.fir
   37  tests/emit/data/grhsim-event/termination_driver.cpp
   15  tests/emit/data/grhsim-event/very_wide.sv
   30  tests/emit/data/grhsim-event/very_wide_driver.cpp
 7123  tests/emit/test_grhsim_cpu_st_cpp.cpp
  164  tests/emit/test_grhsim_readable_store.cpp
    8  tests/transform/data/grhsim-simplify-feedback.sv
  829  tests/transform/grhsim_oracle.hpp
  181  tests/transform/grhsim_partition_fixture.hpp
  313  tests/transform/grhsim_partition_interpreter.hpp
  778  tests/transform/test_grh_to_grhsim.cpp
  364  tests/transform/test_grhsim_dialect.cpp
 2587  tests/transform/test_grhsim_emit_reference.cpp
  298  tests/transform/test_grhsim_firrtl_nodes.cpp
  398  tests/transform/test_grhsim_guide_model.cpp
  195  tests/transform/test_grhsim_nba_schedule.cpp
  835  tests/transform/test_grhsim_partition_interpreter.cpp
  458  tests/transform/test_grhsim_partition_order.cpp
  504  tests/transform/test_grhsim_partition_passes.cpp
  329  tests/transform/test_grhsim_partition_verify.cpp
  373  tests/transform/test_grhsim_simplify_import.cpp
  350  tests/transform/test_grhsim_simplify_normalize.cpp
  805  tests/transform/test_grhsim_simplify_passes.cpp
  965  tests/transform/test_grhsim_virtual_partitions.cpp
```

</details>

<details>
<summary>W6 GrhSIM 现行说明与规则、历史记录（39 个文件，9,000 行）</summary>

```text
  206  docs/emit/grhsim-cpu-st-cpp.md
  734  docs/emit/grhsim-emit-combines.md
  573  docs/emit/grhsim-scheduling.md
  418  docs/emit/grhsim-xiangshan-width.md
  150  docs/grh/grhsim-dialect.md
  118  docs/grhsim-rules/README.md
  600  docs/grhsim-rules/emit-rules.md
  651  docs/grhsim-rules/partition-rules.md
  274  docs/grhsim-rules/rule-id-map.md
  205  docs/grhsim-rules/scheduling-model.md
  587  docs/grhsim-rules/simplify-rules.md
  107  docs/grhsim.md
  968  docs/history/grhsim-ir/backends/cpu.md
  110  docs/history/grhsim-ir/cpu-boolean-reduction-proposal.md
  545  docs/history/grhsim-ir/dialects/core.md
  106  docs/history/grhsim-ir/dialects/cpu.md
   11  docs/history/grhsim-ir/flows/README.md
  465  docs/history/grhsim-ir/flows/cpu-st.md
  516  docs/history/grhsim-ir/overview.md
   35  docs/history/grhsim-ir/passes/bitwise-muxes.md
   41  docs/history/grhsim-ir/passes/bitwise-predicates.md
   50  docs/history/grhsim-ir/passes/build-event-activation-map.md
   85  docs/history/grhsim-ir/passes/build-general-nodes.md
   46  docs/history/grhsim-ir/passes/build-mem-write-plan.md
   57  docs/history/grhsim-ir/passes/build-phase-schedule.md
   37  docs/history/grhsim-ir/passes/classify-event-inputs.md
  112  docs/history/grhsim-ir/passes/clone-shared-boundaries.md
   40  docs/history/grhsim-ir/passes/extract-output-cones.md
   93  docs/history/grhsim-ir/passes/grhsim-split-phases.md
   91  docs/history/grhsim-ir/passes/layout-named-stores.md
  109  docs/history/grhsim-ir/passes/lower-edge-detect.md
  123  docs/history/grhsim-ir/passes/merge-general-supernodes.md
  100  docs/history/grhsim-ir/passes/migrate-timeslot-tasks.md
  159  docs/history/grhsim-ir/passes/overview.md
   52  docs/history/grhsim-ir/passes/pack-general-functions.md
   55  docs/history/grhsim-ir/passes/plan-translation-units.md
  214  docs/history/grhsim-ir/passes/reg-to-mem.md
  136  docs/history/grhsim-ir/passes/select-state-stores.md
   21  docs/history/grhsim-ir/passes/split-phases.md
```

</details>

<details>
<summary>W7 共用变换转发头与夹具接口（3 个文件，66 行）</summary>

```text
   11  include/transform/grhsim/expr-opt.hpp
   11  include/transform/grhsim/used-bits.hpp
   44  tests/ingest/firrtl_emit_fixture.hpp
```

</details>

<details>
<summary>W8 三篇通用变换历史说明（3 个文件，137 行）</summary>

```text
   33  docs/history/grhsim-ir/passes/const-fold.md
   24  docs/history/grhsim-ir/passes/expr-opt.md
   80  docs/history/grhsim-ir/passes/used-bits.md
```

</details>
