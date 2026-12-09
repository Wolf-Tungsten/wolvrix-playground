# M4 `reg-to-mem` 验收

`reg-to-mem` 从标量状态读端口构成的 `arrayCreate` 和 `concat` 恢复一维状态。
判据包括索引读取、共享读取、共享拼接结果和有规律的重复或端点填充。
数组构造从低位开始，拼接从高位开始。候选组重叠时优先使用较大的组。
同一批成员的候选布局优先选择能直接索引读取的布局。
混合初始化、掩码、全部事件以及同一行的写优先级随端口迁移。
[转换文档](../../wolvrix/docs/transform/reg-to-mem.md)

## 香山结构普查

输入为 M2-7 的 `SimTop` 切分前快照，包含 311,336 个标量状态声明和
4,809 个已有形状的状态声明。使用生产实现的分析模式，关闭 declared symbol 保留。
随后在同一输入上实际运行改写并执行 `grh.verify`，得到相同的选择结果。
[输入快照](../../ptmp/grhsim-mt/M2-7/xs-binary/memory.grhb) · [M2 状态普查](M2-census.md) · [改写与验证日志](../../ptmp/grhsim-mt/M4-reg-to-mem/inventory-rewrite-final.log)

| 量 | 数量 |
| --- | ---: |
| `arrayCreate` 锚点 | 2,291 |
| `concat` 锚点 | 2,901 |
| 带索引读取的锚点 | 3,939 |
| 重复或端点填充锚点 | 50 |
| 选中的互不重叠的组 | 4,117 |
| 因重叠跳过的组 | 733 |
| 选中组的标量寄存器 | 107,707 |
| 改写为直接索引状态读的读取 | 7,827 |

最大组来自 `inner_busPMU_1` 的 1,024 条 `latencyRecord`，分别恢复
1 位 `valid`、64 位 `timeStamp` 和 8 位 `reqType` 三个数组。其他组包括
BPU 的 532 位历史及 MicroTage 的 512 项计数器。生产重放对分区局部图运行
同一变换，切分前计数用于估计可恢复状态的规模。
[锚点实例](../../ptmp/grhsim-mt/M4-reg-to-mem/inventory-rewrite-final.log)

## 行为回归

`transform-reg-to-mem` 经 pass factory 运行，改写前后各跑一次 `grh.verify`。
同一个输入序列对比原图和改写后的 GrhSIM 模型的 80 条输出记录。
用例覆盖两种构造顺序、初始化、同沿冲突掩码、第二事件、狭窄乘法溢出、
越界、索引位偏移的逻辑域转换、重复读取、重叠候选、XMR 目标及已标记的累加写端口。
最终 `make test_wolvrix` 通过 127/127。
[用例日志](../../ptmp/grhsim-mt/M4-reg-to-mem/test-final.log) · [全量回归日志](../../ptmp/grhsim-mt/M4-reg-to-mem/test-wolvrix-final.log)
