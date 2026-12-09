# TNO0007：ROB 三个写回字段的可选 CModel 实验

两组都使用手写 BPU v2。对照组保留 ROB 原 RTL，实验组切换三个字段的写回。原生单线程和 32 分区分别核对了各自的 2,146 个 RTL 输入，只有 `Rob.sv` 的内容有差异。每个后台的 BPU 静态库均与对照组逐字节一致。[输入与模型指纹](../../build/rob-wb-meta-20261129/matched-inputs.json)

## 整机性能

每组内交替两版的运行先后，四组独立计时，每次运行前 100,000 拍。吞吐量取各自四次中位数。加速比逐组取 RTL 耗时除以 CModel 耗时，再取中位数。单线程在 node030 CPU96、NUMA 节点 1 运行，监测同胞 CPU288。32 分区在 node029 CPU96–127 运行。两个后台均关闭 ASLR 并检查私有运行文件及匿名页的位置。[逐样本数据](../../build/rob-wb-meta-20261129/timing.csv) · [配对比及最慢分区](../../build/rob-wb-meta-20261129/results.json)

| 后台 | 负载 | RTL → CModel（客体周期/秒，中位数） | 配对加速比 | 配对范围 | 更快组数 |
|---|---|---:|---:|---:|---:|
| 原生单线程 | CoreMark | 1,265 → 1,289 | 1.0199× | 1.0128–1.0219 | 4/4 |
| 原生单线程 | MicroBench | 1,407 → 1,425 | 1.0137× | 1.0109–1.0143 | 4/4 |
| 原生单线程 | Linux 启动 | 1,050 → 1,070 | 1.0150× | 1.0088–1.0234 | 4/4 |
| 32 分区 | CoreMark | 8,227 → 8,485 | 1.0306× | 1.0283–1.0331 | 4/4 |
| 32 分区 | MicroBench | 8,930 → 9,013 | 1.0095× | 1.0081–1.0117 | 4/4 |
| 32 分区 | Linux 启动 | 7,425 → 7,657 | 1.0317× | 1.0280–1.0331 | 4/4 |

32 分区两版各自由对应 RTL 生成分区。CModel 写回调用在分区 7。CoreMark 和 MicroBench 的两版都是分区 29 最慢，Linux 的 RTL 版是分区 29，CModel 版是分区 20。上述排序在各自四次运行中一致。各负载、各版本在计时期间同胞 CPU 平均空闲率的中位数为 97.6%–98.1%。整机加速比包含分区布局和跨分区通信的影响。[生成代码的调用点和原生模型写口数](../../build/rob-wb-meta-20261129/emitted.json)

## 写回边界

三个字段各有 160 个 ROB 行、每行两个半项。每拍有 8 个 LSQ 分配请求和 29 个执行写回端口。C++ 按优先级处理有效地址。执行写回覆盖三个字段，缺失字段按冻结配置写零。半项只有 LSQ 分配命中时，负载队列索引清零，另外两项保持。ROB 的其他状态、valid、重定向、出队读选择及 DiffTest 输出由原逻辑驱动。[Chisel 写回](../../testcase/xiangshan/src/main/scala/xiangshan/backend/rob/Rob.scala) · [C++ 更新](../../tools/rob_wb_meta/writeback.cpp)

时钟上升沿接收 592 位请求和 2,320 位载荷，另有 24,640 位旧值和同宽的新值。ROB 中的一份寄存器保存三个字段，C++ 在调用期间产生下一值。该接口输入、输出各包含 3,080 字节的状态。较早的稀疏原型使用同一过程内的 DPI 输出驱动逐地址内存写使能，原生 GrhSIM 在该形式上出现图装配错误。以上整机数字对应整份状态提交的实现。[生成器](../../scripts/xs_rob_wb_meta.py) · [前端复现与日志](../../build/rob-wb-meta-20261129/failed-ingest)

随后修正了 Wolvrix 的 DPI 结果装配顺序和计算节点依赖。用原稀疏 SV 重新生成 GrhSIM 后，ROB 单元的 95 个写使能共用一个 DPI 调用点，20,000 拍读写核对通过。同一份 2,146 个 SV 文件的 `SimTop` 输入也已通过前端建图。稀疏版的单线程与 32 分区整机随后完成了独立配对计时。[修复验证](../../build/rob-wb-meta-20261129/wolvrix-fix/verification.json) · [稀疏版整机性能](./TNO0008_wolvrix_dpi_fix_and_rob_sparse_wb_20261129.md)

## 验证

从原始 Rob.sv 提取全部写条件及数据链，对 Verilator 参考进行 63,209 拍逐位对拍。每拍核对 960 个使能、24,640 位存储。输入包括每个端口单写每个半项、全部端口对撞同址、前后半项同时写和越界行。独立原生 GrhSIM 小模型另跑 20,000 拍，每个高电平内变更读地址五次。冻结 RTL 的 960 项可选随机初始化赋值也逐项核对了右值和目标半项。[初始化核对](../../build/rob-wb-meta-20261129/initializers.json)[RTL 对拍日志](../../build/rob-wb-meta-20261129/check-packed.log) · [原生沿间读取日志](../../build/rob-wb-meta-20261129/native-packed.log)

整机三项负载各有 99,999 条 DiffTest 记录。原生使用种子 0 和 1，32 分区使用种子 0，与核对过哈希及运行参数的 BPU v2、ROB RTL 功能轨迹比较。比较包括有效字段及周期字段。CoreMark、MicroBench、Linux 分别提交 250,838、138,514、432,827 条指令。两组的计时都来自本轮运行。[复用的功能参考](../../build/rob-wb-meta-20261129/references.json) · [本轮样本](../../build/rob-wb-meta-20261129/results.json)

默认选项为 `XS_ROB_WB_META_MODEL=rtl`。32 分区使用 `make xs_grhsim XS_BPU_MODEL=cpp XS_ROB_WB_META_MODEL=cpp`。单线程使用 `scripts/grhsim_single_baseline.py build-only --output <dir> --bpu-model cpp --rob-wb-meta-model cpp`。构建时检查冻结 RTL 的写表达式及优先级。[参数和对拍用法](../../docs/grhsim32.md)
