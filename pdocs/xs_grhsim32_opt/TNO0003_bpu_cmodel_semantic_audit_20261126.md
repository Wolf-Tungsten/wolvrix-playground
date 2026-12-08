# TNO0003：从端口行为重新检查手写 BPU CModel

这次从已合并上轮十项改写的版本出发，检查单核 `DefaultConfig` 中哪些状态能产生外部可区分的结果。做了六项原型，并复现了一个原始手写版就有的 RAS 端口错误。六项改动保存在实验目录，RAS 修正也可以单独应用。这次只做等价性验证。此前的整机计时已停止，Linux 原生单线程留下三组完整配对。[上轮十项改写](./TNO0004_bpu_cmodel_behavior_simplification_20261126.md) · [本轮补丁与复现材料](../../backups/bpu-cmodel-semantic-audit-20261126.tar.gz)

## CommonHR 实际只需要两份历史

Chisel 为每个取指块预留队列项，到 S3 才把计算出的历史填进去。队列有八项，有入队、预测、写回和恢复四个指针。S0 能读到当前 S3 的旁路值、最近两次写回之一，或还未填入的空项。redirect 另有当拍占位和次拍修复，S2 override 会复用 S1 已经携带的历史。端口没有暴露队列的物理下标。[Chisel 中的更新和读优先级](../../testcase/xiangshan/src/main/scala/xiangshan/frontend/bpu/history/commonhr/CommonHR.scala#L315) · [BPU 的 fire 与 flush](../../tools/bpu/cmodel/bpu.cpp#L32)

原型把写回位置当作坐标原点，保存两份记录、待填的块数，以及预测和恢复各自向前回看的深度。S3 完成一个块时，两份历史向前移一格。S3 override 从恢复深度取值。若连续两拍 redirect，前一次 redirect 的修复有权覆盖后一次刚装入的占位。这条优先级也在原型中保留。CommonHR 的 C++ 对象从 264 降到 188 字节。[两份历史的实现](../../build/bpu-semantic-audit-20261126/prototype/tools/bpu/cmodel/common_history.cpp#L84)

用独立的八项环形队列与两份历史的表示做了可达状态穷举。每个有效的 S2、S3 都允许任选是否 override，FTQ 可以随时反压或 redirect，SRAM 就绪可以延迟。对每次写入独立赋任意单比特值，足以检查只经过存取和选择的 25 个历史位。枚举得到 30 个控制状态、968 个两种表示的配对状态，检查了含复位在内的 12,716 条转移。向前或向后跨回绕边界只旋转物理槽位，枚举按写指针统一旋转八个槽位。把第二份历史删去、总是取最近一份时，真实 CoreMark 的首个差异出现在第 8,995 拍上升沿，RTL 的 `redirectMeta_commonHRMeta_bw` 为 `0x55`，改坏的版本为 `0xaa`。[枚举程序](../../build/bpu-semantic-audit-20261126/common_history_proof.py) · [枚举结果](../../build/bpu-semantic-audit-20261126/common-history-proof.json) · [CoreMark 反例](../../build/bpu-semantic-audit-20261126/one-history-coremark.log)

## 主 RAS 可以共享待写和前递载荷，写使能要按字段区分

Scala 分开保存可前递的栈顶和即将写入投机队列的栈项。检查所有读取点后可以确定，前递变为有效的那个沿，一定发生了被接受的重做 push，或一次允许前递的正常 push。在这两种情况下，两处保存的返回地址、递归计数和前驱指针均相同。原型只保留一个待写栈项，状态取空、仅待写、可前递三种值。它仍保留最后一次写载荷，因为有的推测 push 即使关闭 RAS 预测也会写队列。主 RAS 对象从 904 降到 888 字节。[前递有效条件](../../testcase/xiangshan/src/main/scala/xiangshan/frontend/bpu/ras/RasStack.scala#L173) · [投机 push 与 fire 的不同条件](../../testcase/xiangshan/src/main/scala/xiangshan/frontend/bpu/ras/Ras.scala#L65) · [原型](../../build/bpu-semantic-audit-20261126/prototype/tools/bpu/cmodel/ras.cpp#L77)

这个检查暴露了旧模型的一处错误。`realWriteEntry` 的返回地址和递归计数在 `spec.fire || redirect.isCall` 时采样。写队列地址和 `realNos` 前驱指针在 `spec.fire || (redirect.valid && redirect.isCall)` 时采样。redirect 载荷能在 valid 降低后保留上一次的 call 属性。旧 CModel 在较宽的第一个条件下赋值给整个栈项，连前驱指针也改了。[Scala 的三个写使能](../../testcase/xiangshan/src/main/scala/xiangshan/frontend/bpu/ras/RasStack.scala#L295) · [独立修正补丁](../../build/bpu-semantic-audit-20261126/ras-link-fix.patch)

这条 590 拍的定向用例只驱动 BPU 公开引脚。保持主 BTB 开启、RAS 预测关闭，第 550–555 拍从 MBIST 把一条跳回本块的直接 call 写到主 BTB，第 560 拍送入一个 call redirect。第 564 拍上升沿，`io_toFtq_meta_valid=1`，RTL 的 `io_toFtq_meta_bits_redirectMeta_ras_nos_flag=0`，原始手写版和上轮十项合并版均输出 1。只改前驱指针的采样使能就能通过全部 590 拍。修正不依赖六项简化。[公开引脚激励生成器](../../build/bpu-semantic-audit-20261126/ras_link_trace.py) · [旧版首个差异](../../build/bpu-semantic-audit-20261126/ras-link-original-native.log) · [修正后的相邻拍与有效位](../../build/bpu-semantic-audit-20261126/port-witness.log)

## 主 BTB 需要的是每个分支位置的结果

主 BTB 接收八条解析分支，两个 align bank 对每个主 way 和 victim way 反复按位置比较。训练只需知道每个位置是否有条件分支、是否有 taken 的条件分支，以及是否有任意类型的 taken 分支。前两项决定方向计数器的写掩码和增减，第三项决定是否触碰替换状态。用三个 32 位集合就能完整回答。另存一份误预测分支的合成载荷，微 BTB 和两个 align bank 可共用它。当外部同时置多个 mispredict 位时仍按各字段逐位或。TAGE 和 SC 的元数据按位置选择编号最小的 raw-hit 槽，原型在解包 FTQ 训练输入时建一次索引。主 BTB 的训练记录由 456 降到 304 字节。[Chisel 的计数器和替换触碰](../../testcase/xiangshan/src/main/scala/xiangshan/frontend/bpu/mbtb/MainBtbAlignBank.scala#L316) · [FTQ 的误预测载荷](../../testcase/xiangshan/src/main/scala/xiangshan/frontend/bpu/Bundles.scala#L296) · [位置集合](../../build/bpu-semantic-audit-20261126/prototype/tools/bpu/cmodel/main_btb.cpp#L13)

同一输入包对不同消费者的含义不同。两条位于同一位置、均 taken 的条件分支，对主 BTB 只训练一次，对 SC 却可以贡献 `+2`。SC 申请读 bank 和实际改计数器也是两个条件。定向构造了 SC 正确且有信心、TAGE 同它意见相反的情况。所有训练增量都是零，在时钟保持高、`train.valid=0` 时，训练读同一 bank 时 RTL 的 `train.ready=0`，改为另一个 bank 后立刻变为 1，回到同一 bank 但让两个预测器都正确时也是 1。按“计数是否改变”判断能否接收训练会丢失这个行为。[SC 的读条件](../../testcase/xiangshan/src/main/scala/xiangshan/frontend/bpu/sc/Sc.scala#L390) · [各分支增量的合并](../../testcase/xiangshan/src/main/scala/xiangshan/frontend/bpu/sc/Sc.scala#L497) · [同拍引脚观察](../../build/bpu-semantic-audit-20261126/port-witness.log) · [4,096 个训练包的检查](../../build/bpu-semantic-audit-20261126/semantic-corners.log)

## micro-TAGE 的写记录可以直接找到最新版

八项 shadow buffer 按写入顺序循环覆盖，每个 index 的查询只需要最近一次写入所在的槽。因此每张表用 512 个一字节槽号作索引，再核对槽的 valid 和 index。覆盖一个地址的最新副本时，该地址的更老副本必定已经被覆盖。即使保留索引内的旧槽号，核对也会得到 miss。drain 只清 dirty，仍可命中已写回的干净副本。[Chisel 的选择和环形追加](../../testcase/xiangshan/src/main/scala/xiangshan/frontend/bpu/utage/BypassShadowBuffer.scala#L99) · [C++ 的直接查询](../../build/bpu-semantic-audit-20261126/prototype/tools/bpu/cmodel/micro_tage.cpp#L24)

这里要记住的是槽号。预测在边沿前按 index 选中一个槽，随后从这个槽取得载荷。如果同一沿复用该槽，读到的是新载荷。把查到的旧载荷立即缓存会改变结果。定向测试用同一套训练及写回代码制造重复 index、清空、回绕和同拍覆盖。2,048,000 次查找与按新旧顺序扫描的参考实现一致，其中有 3,061 次预测正好选中当拍要改作他用的槽。[测试代码](../../build/bpu-semantic-audit-20261126/semantic_corners.cpp) · [结果](../../build/bpu-semantic-audit-20261126/semantic-corners.log)

## micro-TAGE 的 useful 老化是集合变换

每张表的 512 个两位计数器可以用三个集合描述，分别表示值至少为 1、2、3 的 index。短历史表的老化是饱和减一，三个新集合依次等于原“至少为 2”、原“至少为 3”、空集。长历史表的老化是整除二，新集合依次等于原“至少为 2”、空集、空集。分配时只查询第一个集合，单项训练再修改对应成员关系。老化沿的读看到旧值，同沿的分配或 useful 更新让位于老化。这两个表的 useful 存储合计由 1,024 降到 384 字节。加上上一项的两个直接索引，整个 micro-TAGE 对象净增 384 字节。[Chisel 的老化与优先级](../../testcase/xiangshan/src/main/scala/xiangshan/frontend/bpu/utage/BypassShadowBuffer.scala#L198) · [三个集合](../../build/bpu-semantic-audit-20261126/prototype/tools/bpu/cmodel/micro_tage.hpp#L14) · [4,096,000 次计数器比较和两种写入冲突](../../build/bpu-semantic-audit-20261126/semantic-corners.log)

## TAGE 与 ITTAGE 可以共享一个分配序列

生成的 RTL 中两处都实例化了 `MaxPeriodFibonacciLFSR`，接同一 clock 和 reset，也都没有 enable。两态初始化相同，复位都置 1，每个上升沿执行相同的递推。因此分配表的选择可以统一读取同一个 15 位状态。TAGE 和 ITTAGE 分别使用它的低 8 位和低 5 位。原型让两个消费者先读沿前的状态，再推进一次。即使没有训练和分配，时钟仍会改变下次分配看到的掩码。[TAGE 的分配规则](../../testcase/xiangshan/src/main/scala/xiangshan/frontend/bpu/tage/Tage.scala#L545) · [ITTAGE 的分配规则](../../testcase/xiangshan/src/main/scala/xiangshan/frontend/bpu/ittage/Ittage.scala#L301) · [一次推进的实现](../../build/bpu-semantic-audit-20261126/prototype/tools/bpu/cmodel/bpu.cpp#L210)

## 验证和复现

验证了两个可独立使用的版本。一个在冻结的手写版上仅修 RAS，另一个在上轮十项合并版上加本轮六项语义改写和同一修正。两者都与原 RTL 做了 C++ 引脚、原生 GrhSIM DPI 两种对拍，每种包括 CoreMark、MicroBench、Linux 各 100,050 拍，90,000 拍定向、50,000 拍随机及新增的 590 拍 RAS 回归，共 440,740 拍。比较全部 473 个输出、3,043 位，含无效载荷。CommonHR 的可达性结论另有独立穷举，其余整机端口结论限于已跑的序列。六项合入后 BPU 对象从 386,928 到 387,088 字节。[逐项结果与源文件校验](../../build/bpu-semantic-audit-20261126/results.json) · [相对十项版的补丁](../../build/bpu-semantic-audit-20261126/semantic.patch) · [复现步骤](../../build/bpu-semantic-audit-20261126/REPLAY.md)
