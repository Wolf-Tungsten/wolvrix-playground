# Route L Step 1 · 固定 K3 布局的后端优化

每个负载运行 100,000 个客体周期。绝对时间取完整进程外部 walltime 的六次中位数。差值和加速比先在同一组三臂中计算，再取中位数。

| 负载 | I5（s） | K3（s） | L1（s） | L1 − K3（s） | K3/L1（六组范围） | L1 − I5（s） | I5/L1（六组范围） |
| --- | --- | --- | --- | --- | --- | --- | --- |
| CoreMark | 4.177 | 7.235 | 5.133 | -2.106 | 1.4081×（1.3834–1.4373） | +0.975 | 0.8120×（0.7981–0.8247） |
| MicroBench | 3.802 | 6.701 | 4.611 | -2.092 | 1.4532×（1.4269–1.4674） | +0.790 | 0.8273×（0.8157–0.8644） |
| Linux | 4.869 | 8.254 | 6.101 | -2.132 | 1.3483×（1.3224–1.3724） | +1.233 | 0.7975×（0.7859–0.8135） |

## 同布局配对归因

下表为 L1 减 K3，单位秒。核均并行工作与关键路径采用不同统计量。累计 eval 是 32 个工作核的时间之和，屏障余量是 part_eval 减最慢工作核 eval，余量还包含派发、差异化等待与计时范围内的控制工作。

| 负载 | wall | part_eval | 最慢核 eval | 屏障余量 | 累计 eval | global_update | 阶段外差值¹ |
| --- | --- | --- | --- | --- | --- | --- | --- |
| CoreMark | -2.106 | -1.030 | -0.070 | -0.949 | -0.763 | +0.002 | -1.081 |
| MicroBench | -2.092 | -1.012 | -0.002 | -1.014 | -0.851 | +0.002 | -1.072 |
| Linux | -2.132 | -1.019 | +0.013 | -1.069 | -0.737 | +0.002 | -1.093 |

¹ 逐组计算 wall − part_eval − global_update 的变化。它包括主线程控制、启动和退出等工作。本轮同时修改控制器和三个工作核，独立函数 CPU 用时需单项消融或函数计时才能测得。

原 K3 的主线程在下降沿比较前读取每个切片，并在上升沿基线位置复制它。L1 以发布 bank 的单元和端口脏位短路，通过字掩码只检查有变化的端口。未更新端口省去读字。接收端保存上一次交付的字，发送端已有新字，因此 pull 路径只需保留顶层非时钟输入的快照。push 路径仍保存掩码后的字。

## 分区与屏障

K3 和 L1 的同号分区对应同一工作。I5 来自另一张分配表，应比较其关键路径和分布。

| 负载 | P07 K3 → L1 | P11 K3 → L1 | P19 K3 → L1 | L1 最慢分区频数 | L1 eval 前三（s） | I5 最慢核（s） |
| --- | --- | --- | --- | --- | --- | --- |
| CoreMark | 2.911 → 2.842 | 0.498 → 0.478 | 3.854 → 3.753 | P19 ×4, P23 ×2 | P23 3.778, P19 3.753, P22 3.700 | P17 2.863 |
| MicroBench | 2.503 → 2.426 | 0.423 → 0.401 | 3.307 → 3.212 | P22 ×5, P23 ×1 | P22 3.390, P23 3.302, P19 3.212 | P17 2.535 |
| Linux | 3.640 → 3.568 | 0.612 → 0.596 | 4.608 → 4.492 | P23 ×5, P22 ×1 | P23 4.911, P22 4.841, P19 4.492 | P17 3.614 |

L1 相对 I5 的配对差值如下。虽然累计工作下降，32 核同步仍由最晚交付的工作核决定，Linux 的最慢核差额已超过两版之间的整机 walltime 差额。

| 负载 | L1 − I5 wall（s） | part_eval（s） | 最慢核 eval（s） | 屏障余量（s） | 累计 eval（s） |
| --- | --- | --- | --- | --- | --- |
| CoreMark | +0.975 | +0.977 | +0.918 | +0.052 | -0.695 |
| MicroBench | +0.790 | +0.793 | +0.855 | -0.071 | -0.732 |
| Linux | +1.233 | +1.231 | +1.344 | -0.106 | -1.676 |

从生成代码看，snapshot_pos_defer_baseline_ 在 part_eval 计时结束前调用。can_defer_negedge_step_ 在进入工作核阶段前判断。这与约一秒计入阶段内、约一秒计入阶段外相符。三条负载中 global_update 的配对改变量约为 2 ms。

## ELF 与结构门禁

相同字内切片按位或合并。旧版的“覆盖字数”由每条快照赋值反查代表接收端和字下标。ELF 字节数来自 nm -S -C 与 size -A 的 .text 节。

| 版本 | 原始切片 | 覆盖字数 / 边数 | 守卫快照数组（B） | 判断函数（B） | 快照函数（B） | 单次求值分区 | ELF .text（B） |
| --- | --- | --- | --- | --- | --- | --- | --- |
| I5 | 11 | 8 / 8 | 88 | 492 | 327 | 28 | 88011442 |
| K3 | 20759 | 330 / 16 | 166072 | 487818 | 388859 | 27 | 89857522 |
| L1 | 20759 | 330 / 16 | 0 | 6247 | 95 | 30 | 89511090 |

常开使能通过一位常量等价检查归一。P07、P11、P19 的透明门控锁存器折叠，生成了单次融合求值函数。P09 和 P15 保留双半拍求值。

按位时钟低电平证明跨宽端口传播，按 MSB-first 拼接顺序解析。接收端在当前下降沿可能读到发布端在上一上升沿写入的门控时钟。对受这类事件驱动、又送往另一工作核的状态，融合求值在两个半拍之间交付更新。对顶层可观察输出及副作用，分析检查接收端输入是否已变化。定向测试比较 push、pull、延迟开关和 fork 后的逐半拍输出。

## 正确性与测量审计

K3/L1 assignment 的 SHA-256 为 `cebbe13b924ca2098eefa41d1af2d2440cf5e271155687d0cf66747b810fdd72`。重提取 initial.hgr、reduced.hgr 和 isolation.json 均与 K3 逐字节一致。Ubuntu Clang 19.1.1 构建，54 个 harness 对象与控制版相同。校核代码生成用的第二份重放与正式包共 7,866 个源文件、头文件和 Makefile 逐字节一致。

- `config/grhsim32.json` SHA-256 为 `306c14a62fefe80c20c3580ec94d28145b964f4b196cd270067a68dd51747ee3`。
- `Makefile` SHA-256 为 `bae15640b3e20d39455e509046cc6b46a05a7c10e220a235c0131ca1d6765d8e`。

1T 和 32T 的 35,064 项 PERF 记录与公共冻结参考按时间、模块、名称、数值及重数完全一致。并行打印允许行序变化。独立 verify 开启 NEMU DiffTest 与 difftrace，三臂各自三条轨迹每条 99,999 条，文件 SHA-256 和终点一致。

| 负载 | 指令提交数 | 终点 PC | 轨迹 SHA-256 |
| --- | --- | --- | --- |
| CoreMark | 250838 | 0x80000c1a | 2363790b58052733557be0d2f6e16789892f01b7c20820dd512c0e848a438bfb |
| MicroBench | 138514 | 0x80000446 | 9d5611d7eb708e13799544b249cd9d3ce43cc997344d0eea2d74fc01d83f64ca |
| Linux | 432827 | 0x8000f5de | 7d1cf82c261e4c2e26ab8b9530356e54310dec4ecedb2c4ae3dfeaa492ff89bc |

node030 NUMA1，CPU96–127，同胞 CPU288–319。每个负载覆盖全部六个三臂排列。正式计时开启 NEMU DiffTest，关闭 ASLR 和轨迹写盘。54 个样本全部覆盖 2 MiB 代码大页。工作核和同胞核启动准入最低空闲率分别为 99.005%、99.005%，运行中同胞最低 99.315%。321 份本地页快照的受检远端页总数为零。排除的整组尝试为 13。

前三个完整三臂组完成后，私有运行库出现远端文件页。协调进程按 NUMA1 内存策略重启，工作线程与同胞的 CPU 掩码、仿真命令及验收门槛沿用 Step 2b。续跑复用了 3 个已核验完整组，继续执行预先保存的六种次序。另有 0 个中断或未提交的尝试目录。

## 独立前端修复与重放证明

WriteBackPass 在递归投影或替换表达式时持有 lowering.values 中的 ExprNode 引用。递归生成切片、拼接和选择表达式可以追加节点并触发 vector 重新分配，随后读取的操作数或源位置就已失效。两个 projectRange 和两个 replace 入口各复制一份当前节点，递归返回后继续使用这份快照。

同一 Clang 19 测试可执行文件仅切换前端库，原库触发 SIGSEGV，修正四处引用后返回 0。[A/B 结果](../../build/route-l-step1-backend-20261205/ingest-ab.json) · [独立补丁](../../build/route-l-step1-backend-20261205/ingest-lifetime.patch)

前端修入后，从冻结的 memory.json 和 assignment.txt 启动独立重放，递归逐字节核对了 7,930 个生成文件（含 32 个分区子目录的元数据）。使用内容寻址对象缓存重新归档、按相同 harness 链接，静态库与正式计时二进制均逐字节一致。ELF SHA-256 为 `c720009143acb0bed3810ec24afcbfb0a8c0f3b0808cb6671ea42bddbbaef419`。node030 表格的配对差值对应后端变化。[重放与链接证明](../../build/route-l-step1-backend-20261205/postfix-replay-proof.json)

工作区修正后，以 Ubuntu Clang 19.1.1 的 Release 构建运行完整 Wolvrix CTest，134/134 通过。grhsim32 原生回归 4/4，Python 回归 44/44。

回归记录见 [Clang 19 Wolvrix CTest](../../build/route-l-step1-backend-20261205/clang19-postfix-ctest.log) · [原生工具 CTest](../../build/route-l-step1-backend-20261205/tools-ctest.log) · [Python](../../build/route-l-step1-backend-20261205/python.log)。

[样本](../../build/route-l-step1-backend-20261205/samples.csv) · [分区](../../build/route-l-step1-backend-20261205/partitions.csv) · [阶段](../../build/route-l-step1-backend-20261205/timing-summary.json) · [守卫和 ELF](../../build/route-l-step1-backend-20261205/guard-audit.json) · [轨迹](../../build/route-l-step1-backend-20261205/verify.json) · [计数器](../../build/route-l-step1-backend-20261205/L1-perf-parity.json) · [原始计数器行逐字节对比](../../build/route-l-step1-backend-20261205/perf-lines.json) · [运行审计](../../build/route-l-step1-backend-20261205/audit.json) · [布局](../../build/route-l-step1-backend-20261205/layout-audit.json) · [复现脚本](../../build/route-l-step1-backend-20261205/measure.py)
