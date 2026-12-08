# M2-1 新 SV 前端香山普查

2026-12-09。Wolvrix 使用主检出的 `3403d5b1`。同一份全 RTL 香山输入在新侧得到一个通过 `grh.verify` 的扁平 `SimTop`，含 **5,763,566 个 op、5,118,212 个值、311,336 个标量寄存器、4,809 个带 shape 的寄存器**。当前可用的 9 个 pass 全部通过。值和状态的最高 rank 均为 1，数组切片和数组端口均使用单下标。[旧流程基线](M0-baseline.md) · [迁移任务](tasks.md)

## 1. 输入与复现

直接读取 M0-A2a 的 `build/xs/grhsim32-p22d-rtlmodels/input.f`，共 2,100 个 SV/V 文件。文件表 SHA-256 为 `f5e6eb4c5768759e884cecacf7ce80295576abf7b6184f82b70cb1a216dd6acb`。顶层为 `SimTop`。`-I` 按顺序为基线的 `build/xs/grhsim32-p22d/rtl/rtl`、`testcase/xiangshan/build/generated-src`、`testcase/xiangshan/difftest/src/test/vsrc/common`。定义 `-D DIFFTEST`。用基线驱动的 `--rtl` 和 include 选择逻辑复核了目录。两侧入口均设置 slang 的 `singleUnit` 和 `AllowTopLevelIfacePorts`。各 pass 保留声明符号，与旧 `PassManager` 的默认值一致。[基线文件表](../../ptmp/grhsim-mt/baseline-newxs/build/xs/grhsim32-p22d-rtlmodels/input.f) · [基线调用](../../ptmp/grhsim-mt/logs/M0-A2a-frontend-d1.log) · [新 SV 入口](../../wolvrix/lib/ingest/sv.cpp#L155)

```sh
make xs_sv_frontend_census SKIP_WOLF_ENV_CHECK=1 \
  PYTHON=.venv/bin/python3 SKIP_PY_INSTALL=1 \
  GRHSIM_MT_CENSUS_WORK=ptmp/grhsim-mt/M2-1/gate
```

复用 M1 已构建的 Python 扩展。新环境可省略 `SKIP_PY_INSTALL=1`，由目标调用 `py_install`。脚本经过 `Session.read_sv`、`run_pass`、`store_json` 和 `read_json_file`。摄入表按尚未实例化展开的模块图计数，共 2,098 图。扁平表与最终表按唯一的 `SimTop` 实例图计数。三个 JSON 快照通过流式读取逐项统计，逻辑域以值自身的类型为准，和 `simplify` 的两态折叠选项分别计量。[普查脚本](../../scripts/grhsim_mt/census_sv_frontend.py) · [运行日志](../../ptmp/grhsim-mt/M2-1/gate/frontend.log) · [逐阶段诊断](../../ptmp/grhsim-mt/M2-1/gate/stages.jsonl)

## 2. 阶段与诊断

每次调用前通过 Linux `/proc/self/clear_refs` 重置进程 RSS 高水位，调用后读 `VmHWM`。表中 RSS 是进程在该调用期间的峰值，包含已驻留的设计和 slang 数据。阶段墙钟与紧随其后的校验分别计时。JSON 统计、人工分析均另计。

| 阶段 | 结果 | 阶段秒 | 峰值 GiB | `grh.verify` | 校验秒 | 校验峰值 GiB |
| --- | --- | ---: | ---: | --- | ---: | ---: |
| SV 摄入 | 通过 | 60.281 | 17.02 | 通过 | 1.221 | 16.15 |
| `xmr-resolve` | 通过，有改动 | 176.032 | 16.04 | 通过 | 1.678 | 15.72 |
| `memory-read-retime` | 通过，有改动 | 0.212 | 15.71 | 通过 | 1.629 | 15.71 |
| `multidriven-guard` | 通过 | 0.077 | 15.71 | 通过 | 1.633 | 15.71 |
| `blackbox-guard` | 通过，有改动 | 0.100 | 15.71 | 通过 | 1.638 | 15.71 |
| `latch-transparent-read` | 通过，有改动 | 0.099 | 15.71 | 通过 | 1.639 | 15.71 |
| `hier-flatten` | 通过，有改动 | 8.901 | 22.27 | 通过 | 1.876 | 20.41 |
| `comb-lane-pack` | 跳过 | — | — | — | — | — |
| `comb-loop-elim` | 通过 | 0.621 | 20.43 | 通过 | 1.870 | 20.43 |
| `simplify` | 通过，有改动 | 58.903 | 22.37 | 通过 | 1.643 | 20.08 |
| `memory-init-check` | 通过 | 0.063 | 19.45 | 通过 | 1.605 | 19.46 |
| 选择性 `mem-to-reg` | 跳过 | — | — | — | — | — |

全程包含三份 JSON 序列化、最终重载及普查，用时 7 分 39.91 秒。初次测量的 `xmr-resolve` 为 47.903 秒，正式运行 176.032 秒，旧基线 1.626 秒。两次运行的三份图 JSON 逐字节一致。慢轮的 8 秒抽样中，811 个用户态周期样本有 68.26% 落在 mimalloc 的释放路径，另有 7.23% 和 3.31% 落在字符串向量拷贝路径。抽样对应慢轮的一个区间，尚无法解释两次轮间差异。[初次日志](../../ptmp/grhsim-mt/M2-1/frontend.log) · [正式运行计时](../../ptmp/grhsim-mt/M2-1/gate-time.log) · [慢轮采样](../../ptmp/grhsim-mt/M2-1/xmr-profile.txt)

`memory-read-retime` 在层级图中检查 136 个数组读口，重定时 10 个，余下 95 个地址来自非寄存器、23 个目标有多写口、8 个事件域不匹配，与本次旧基线的分类一致。`comb-loop-elim` 报告 0 个循环，含真循环、假循环与动态数组循环。`simplify -semantics 2state -max-iter 8` 运行 6 轮，于第 5 轮（从 0 起）收敛。第 0 轮的折叠、冗余消除和 DCE 将 11,369,404 个 op 降到 5,806,373。新实现按 dirty worklist 与批次安排子 pass，日志仍逐轮记录子 pass 的耗时及增删量。旧报告 A 原始样本的 8 轮对应另一份 RTL。同输入 M0 基线也是 6 轮。[新 simplify 实现](../../wolvrix/lib/transform/simplify.cpp) · [同输入旧流程日志](../../ptmp/grhsim-mt/baseline-newxs/build/xs/grhsim32-p22d-rtlmodels/logs/frontend.log)

### 失败与告警

- 摄入、9 个 pass 与 11 次 `grh.verify` 均通过，包含 JSON 重载后校验。当前 SV 图没有通用 pass 拒绝的 op 或 shape。M1 的 FIRRTL ClockGate 语义树故障在这里未触发。摄入、展平、最终图均有 0 棵语义树。
- `comb-lane-pack` 与按名选择的 `mem-to-reg` 缺少新侧实现，按旧链顺序记为跳过。前者的输入是展平后的状态写口数据锥，后者的三个目标及读写口见第 4 节。
- 333,744 条摄入 warning 来自以下诊断。slang 的混合运算符优先级 221,858（例如 `AMOALU.sv:25` 的 `&` 与 `|`）、重复 cast 105,444、隐式改符号 399、宽度扩展 26。Wolvrix 的未连接实例输出 6,017（例如 `Alu.sv:33`）。展平另有 1 条 info（2,097 个 canonical interface），各 pass 及 verifier 均无 warning/error。诊断文件保留了每条消息和来源位置。[分组诊断](../../ptmp/grhsim-mt/M2-1/diagnostics-summary.txt)
- 两个摄入 blackbox 是 `stu_0`、`stu_1`（`StorePipe`，各有一个 `io_lsu_req_valid` 输入且无输出），经 `blackbox-guard` 和展平后为 0。XMR 从摄入的 12,486 个读、0 个写变为 0。最终也无 `instance`。

## 3. 三个检查点的结构

各表中 `final` 指 `memory-init-check` 完成后的图。shape 的总 bit 为每个声明的总 width 求和，叶元素按维度乘积计数，标量计 1。InitSpec 表统计显式带该 kind 的声明数。没有显式步骤的由状态类型提供默认初始化。写口按图内声明符号归并。数组写按 `eventEdge` 数量去掉末尾的 event 操作数后数索引。[摄入明细](../../ptmp/grhsim-mt/M2-1/gate/ingest.census.json) · [展平明细](../../ptmp/grhsim-mt/M2-1/gate/hier-flatten.census.json) · [最终明细](../../ptmp/grhsim-mt/M2-1/gate/final.census.json)

### Op 分布

| 新 IR kind（省略 `grh.`） | ingest | hier-flatten | final | 旧 IR 最终 |
| --- | ---: | ---: | ---: | ---: |
| `aShr` | 3 | 8 | 8 | 8 |
| `add` | 99,474 | 113,951 | 108,746 | 108,746 |
| `arrayCreate` | 53 | 202 | 5,008 | — |
| `assign` | 636,562 | 968,422 | 296,875 | 296,093 |
| `bitAnd` | 673,950 | 921,858 | 838,283 | 846,648 |
| `bitNot` | 130,180 | 219,003 | 99,267 | 103,318 |
| `bitOr` | 487,855 | 716,824 | 668,390 | 667,565 |
| `bitXor` | 13,825 | 43,618 | 31,171 | 31,027 |
| `blackbox` | 2 | 0 | 0 | 0 |
| `concat` | 360,264 | 493,689 | 250,930 | 260,654 |
| `constant` | 1,746,732 | 2,771,743 | 73,130 | 73,276 |
| `div` | 1,252 | 1,252 | 1,252 | 1,252 |
| `dpicCall` | 3,470 | 6,527 | 6,527 | 6,527 |
| `dpicImport` | 406 | 34 | 34 | 34 |
| `eq` | 250,418 | 310,923 | 275,795 | 275,807 |
| `ge` | 991 | 2,092 | 1,983 | 1,983 |
| `gt` | 21,852 | 22,918 | 21,698 | 21,698 |
| `instance` | 4,860 | 0 | 0 | 0 |
| `lShr` | 2,678 | 3,068 | 2,995 | 2,995 |
| `latch` | 1 | 410 | 410 | 410 |
| `latchReadPort` | 1 | 410 | 410 | 410 |
| `latchWritePort` | 1 | 410 | 410 | 410 |
| `le` | 2,606 | 2,643 | 2,635 | 2,635 |
| `logicAnd` | 342,978 | 391,166 | 383,663 | 383,663 |
| `logicNot` | 134,455 | 153,198 | 120,022 | 120,022 |
| `logicOr` | 395,560 | 475,170 | 234,815 | 234,815 |
| `lt` | 18,777 | 21,037 | 20,188 | 20,188 |
| `mod` | 1 | 1 | 0 | 0 |
| `mul` | 107 | 115 | 71 | 93 |
| `mux` | 834,712 | 1,088,559 | 1,012,379 | 963,246 |
| `ne` | 3,651 | 6,199 | 5,746 | 5,746 |
| `reduceAnd` | 27,325 | 36,396 | 12,109 | 12,109 |
| `reduceOr` | 34,112 | 65,692 | 32,853 | 32,853 |
| `reduceXor` | 1,822 | 3,488 | 2,656 | 2,656 |
| `registerDecl` | 230,927 | 316,145 | 316,145 | 见状态对账 |
| `registerReadArrayPort` | 136 | 889 | 889 | 见状态对账 |
| `registerReadPort` | 229,513 | 311,336 | 311,270 | 见状态对账 |
| `registerWriteArrayMaskPort` | 836 | 3,448 | 3,448 | 见状态对账 |
| `registerWriteArrayPort` | 105 | 736 | 736 | 见状态对账 |
| `registerWriteMaskPort` | 0 | 0 | 0 | 见状态对账 |
| `registerWritePort` | 229,512 | 311,335 | 311,335 | 见状态对账 |
| `replicate` | 4,775 | 11,324 | 9,438 | 50,075 |
| `shl` | 4,063 | 12,700 | 5,483 | 5,483 |
| `sliceArray` | 12,844 | 18,917 | 11,407 | 11,403 |
| `sliceDynamic` | 145,627 | 267,485 | 102,355 | 102,355 |
| `sliceStatic` | 685,645 | 1,254,597 | 165,777 | 190,898 |
| `sub` | 7,729 | 12,229 | 7,587 | 7,587 |
| `systemTask` | 4,262 | 7,237 | 7,237 | 7,236 |
| `xmrRead` | 12,486 | 0 | 0 | 0 |
| `combArrayUpdate` | 0 | 0 | 0 | — |
| `registerFillPort` | 0 | 0 | 0 | — |
| `xmrWrite` | 0 | 0 | 0 | 0 |
| 总计 | 7,799,396 | 11,369,404 | 5,763,566 | 5,795,756 |

### 值类型与 rank

| kind / domain / rank | ingest | hier-flatten | final |
| --- | ---: | ---: | ---: |
| logic/4state/0 | 7,584,262 | 10,717,068 | 5,098,562 |
| logic/4state/1 | 3,981 | 6,157 | 6,002 |
| string/4state/0 | 7,698 | 13,648 | 13,648 |
| 总计 | 7,595,941 | 10,736,873 | 5,118,212 |

### 寄存器声明、叶元素和显式初始化

| 指标 | ingest | hier-flatten | final |
| --- | ---: | ---: | ---: |
| registerDecl 数，rank 0 | 229,513 | 311,336 | 311,336 |
| registerDecl 数，rank 1 | 1,414 | 4,809 | 4,809 |
| registerDecl 数合计 | 230,927 | 316,145 | 316,145 |
| registerDecl 叶元素数，rank 0 | 229,513 | 311,336 | 311,336 |
| registerDecl 叶元素数，rank 1 | 215,575 | 3,040,038 | 3,040,038 |
| registerDecl 叶元素数合计 | 445,088 | 3,351,374 | 3,351,374 |
| registerDecl 总 bit，rank 0 | 3,735,321 | 4,568,727 | 4,568,727 |
| registerDecl 总 bit，rank 1 | 19,361,534 | 191,387,240 | 191,387,240 |
| registerDecl 总 bit合计 | 23,096,855 | 195,955,967 | 195,955,967 |
| 有显式 InitSpec 的声明数，rank 0 | 82,153 | 108,982 | 108,982 |
| 有显式 InitSpec 的声明数，rank 1 | 0 | 0 | 0 |
| 有显式 InitSpec 的声明数合计 | 82,153 | 108,982 | 108,982 |
| 含 `const` 初始化的声明数 | 82,152 | 108,981 | 108,981 |
| 含 `fill` 初始化的声明数 | 0 | 0 | 0 |
| 含 `random` 初始化的声明数 | 1 | 1 | 1 |
| 含 `readmem` 初始化的声明数 | 0 | 0 | 0 |
| 不同非空 shape | 179 | 179 | 179 |

### 状态访问、写优先级和数组 op


| 端口 / 目标 rank | ingest | hier-flatten | final |
| --- | ---: | ---: | ---: |
| latchReadPort/0 | 1 | 410 | 410 |
| latchWritePort/0 | 1 | 410 | 410 |
| registerReadArrayPort/1 | 136 | 889 | 889 |
| registerReadPort/0 | 229,513 | 311,336 | 311,270 |
| registerWriteArrayMaskPort/1 | 836 | 3,448 | 3,448 |
| registerWriteArrayPort/1 | 105 | 736 | 736 |
| registerWritePort/0 | 229,512 | 311,335 | 311,335 |

| 数组端口 / 目标 rank / 索引数 | ingest | hier-flatten | final |
| --- | ---: | ---: | ---: |
| registerReadArrayPort/1/1 | 136 | 889 | 889 |
| registerWriteArrayMaskPort/1/1 | 836 | 3,448 | 3,448 |
| registerWriteArrayPort/1/1 | 105 | 736 | 736 |


| 状态种类 / rank / 写口数 | ingest | hier-flatten | final |
| --- | ---: | ---: | ---: |
| latch/0/1 | 1 | 410 | 410 |
| registerDecl/0/0 | 1 | 1 | 1 |
| registerDecl/0/1 | 229,512 | 311,335 | 311,335 |
| registerDecl/1/0 | 1,299 | 3,965 | 3,965 |
| registerDecl/1/1 | 89 | 704 | 704 |
| registerDecl/1/2 | 6 | 49 | 49 |
| registerDecl/1/4 | 2 | 24 | 24 |
| registerDecl/1/6 | 1 | 1 | 1 |
| registerDecl/1/8 | 5 | 24 | 24 |
| registerDecl/1/10 | 3 | 12 | 12 |
| registerDecl/1/16 | 4 | 13 | 13 |
| registerDecl/1/32 | 2 | 3 | 3 |
| registerDecl/1/38 | 1 | 4 | 4 |
| registerDecl/1/76 | 1 | 6 | 6 |
| registerDecl/1/514 | 1 | 4 | 4 |

| 多写口状态 / rank | ingest | hier-flatten | final |
| --- | ---: | ---: | ---: |
| registerDecl/1 | 26 | 140 | 140 |

| 缺少或重复 writerOrder 的状态 | ingest | hier-flatten | final |
| --- | ---: | ---: | ---: |
| 全部状态 | 0 | 0 | 0 |

| `sliceArray` 索引数 | ingest | hier-flatten | final |
| --- | ---: | ---: | ---: |
| 1 | 12,844 | 18,917 | 11,407 |

| `arrayCreate` 元素数 | ingest | hier-flatten | final |
| --- | ---: | ---: | ---: |
| 1 | 4 | 7 | 0 |
| 3 | 5 | 6 | 0 |
| 4 | 6 | 21 | 3,319 |
| 5 | 1 | 8 | 0 |
| 8 | 19 | 62 | 761 |
| 16 | 9 | 75 | 372 |
| 28 | 1 | 1 | 0 |
| 32 | 1 | 1 | 66 |
| 58 | 1 | 8 | 0 |
| 64 | 3 | 3 | 318 |
| 114 | 1 | 8 | 0 |
| 128 | 2 | 2 | 44 |
| 256 | 0 | 0 | 24 |
| 512 | 0 | 0 | 102 |
| 1024 | 0 | 0 | 2 |

### 非空 shape 排行


按声明数排序。每格依次为 shape / 声明数 / 总 bit。

| 名次 | ingest | hier-flatten | final |
| --- | ---: | ---: | ---: |
| 1 | [1] / 390 / 12,480 | [1] / 1,531 / 48,992 | [1] / 1,531 / 48,992 |
| 2 | [2] / 276 / 35,266 | [2] / 688 / 133,628 | [2] / 688 / 133,628 |
| 3 | [3] / 77 / 7,392 | [30] / 193 / 185,280 | [30] / 193 / 185,280 |
| 4 | [4] / 37 / 9,904 | [16384] / 160 / 150,994,944 | [16384] / 160 / 150,994,944 |
| 5 | [5] / 30 / 5,090 | [3] / 155 / 14,880 | [3] / 155 / 14,880 |
| 6 | [8] / 28 / 11,304 | [8] / 138 / 40,536 | [8] / 138 / 40,536 |
| 7 | [6] / 26 / 6,342 | [5] / 128 / 21,930 | [5] / 128 / 21,930 |
| 8 | [30] / 21 / 20,160 | [4] / 114 / 19,636 | [4] / 114 / 19,636 |
| 9 | [9] / 19 / 12,060 | [256] / 114 / 1,714,688 | [256] / 114 / 1,714,688 |
| 10 | [32] / 19 / 27,552 | [512] / 95 / 1,480,192 | [512] / 95 / 1,480,192 |
| 11 | [10] / 18 / 8,890 | [11] / 88 / 30,976 | [11] / 88 / 30,976 |
| 12 | [7] / 17 / 7,182 | [32] / 71 / 124,768 | [32] / 71 / 124,768 |
| 13 | [12] / 17 / 6,528 | [23] / 70 / 51,520 | [23] / 70 / 51,520 |
| 14 | [87] / 17 / 47,328 | [12] / 67 / 25,728 | [12] / 67 / 25,728 |
| 15 | [14] / 14 / 6,272 | [16] / 60 / 86,848 | [16] / 60 / 86,848 |
| 16 | [16] / 14 / 10,448 | [15] / 56 / 26,880 | [15] / 56 / 26,880 |
| 17 | [31] / 13 / 12,400 | [7] / 54 / 25,592 | [7] / 54 / 25,592 |
| 18 | [17] / 12 / 6,528 | [31] / 54 / 53,072 | [31] / 54 / 53,072 |
| 19 | [33] / 11 / 11,616 | [14] / 51 / 22,848 | [14] / 51 / 22,848 |
| 20 | [11] / 10 / 3,520 | [10] / 49 / 28,200 | [10] / 49 / 28,200 |
| 21 | [18] / 10 / 5,760 | [9] / 44 / 26,838 | [9] / 44 / 26,838 |
| 22 | [48] / 9 / 13,824 | [29] / 42 / 38,976 | [29] / 42 / 38,976 |
| 23 | [28] / 8 / 7,168 | [6] / 38 / 12,696 | [6] / 38 / 12,696 |
| 24 | [259] / 8 / 66,304 | [27] / 32 / 27,648 | [27] / 32 / 27,648 |
| 25 | [13] / 7 / 2,912 | [4096] / 32 / 19,972,096 | [4096] / 32 / 19,972,096 |
| 26 | [20] / 7 / 4,480 | [38] / 30 / 36,480 | [38] / 30 / 36,480 |
| 27 | [24] / 7 / 5,376 | [128] / 29 / 304,128 | [128] / 29 / 304,128 |
| 28 | [25] / 7 / 5,600 | [40] / 25 / 32,600 | [40] / 25 / 32,600 |
| 29 | [27] / 7 / 6,048 | [24] / 24 / 18,432 | [24] / 24 / 18,432 |
| 30 | [29] / 7 / 6,496 | [25] / 23 / 18,400 | [25] / 23 / 18,400 |

按总 bit 排序。每格依次为 shape / 声明数 / 总 bit。

| 名次 | ingest | hier-flatten | final |
| --- | ---: | ---: | ---: |
| 1 | [1024] / 5 / 9,295,872 | [16384] / 160 / 150,994,944 | [16384] / 160 / 150,994,944 |
| 2 | [4096] / 5 / 3,309,568 | [4096] / 32 / 19,972,096 | [4096] / 32 / 19,972,096 |
| 3 | [66074] / 1 / 2,114,368 | [1024] / 14 / 10,493,952 | [1024] / 14 / 10,493,952 |
| 4 | [16384] / 2 / 1,572,864 | [66074] / 1 / 2,114,368 | [66074] / 1 / 2,114,368 |
| 5 | [15505] / 1 / 496,160 | [256] / 114 / 1,714,688 | [256] / 114 / 1,714,688 |
| 6 | [4920] / 1 / 157,440 | [512] / 95 / 1,480,192 | [512] / 95 / 1,480,192 |
| 7 | [512] / 7 / 135,168 | [15505] / 1 / 496,160 | [15505] / 1 / 496,160 |
| 8 | [3526] / 1 / 112,832 | [128] / 29 / 304,128 | [128] / 29 / 304,128 |
| 9 | [3038] / 1 / 97,216 | [30] / 193 / 185,280 | [30] / 193 / 185,280 |
| 10 | [128] / 6 / 95,744 | [4920] / 1 / 157,440 | [4920] / 1 / 157,440 |
| 11 | [2889] / 1 / 92,448 | [2] / 688 / 133,628 | [2] / 688 / 133,628 |
| 12 | [2347] / 1 / 75,104 | [32] / 71 / 124,768 | [32] / 71 / 124,768 |
| 13 | [256] / 6 / 74,752 | [64] / 17 / 117,248 | [64] / 17 / 117,248 |
| 14 | [259] / 8 / 66,304 | [3526] / 1 / 112,832 | [3526] / 1 / 112,832 |
| 15 | [1858] / 1 / 59,456 | [3038] / 1 / 97,216 | [3038] / 1 / 97,216 |
| 16 | [87] / 17 / 47,328 | [2889] / 1 / 92,448 | [2889] / 1 / 92,448 |
| 17 | [1206] / 1 / 38,592 | [16] / 60 / 86,848 | [16] / 60 / 86,848 |
| 18 | [1201] / 1 / 38,432 | [830] / 3 / 79,680 | [830] / 3 / 79,680 |
| 19 | [2] / 276 / 35,266 | [2347] / 1 / 75,104 | [2347] / 1 / 75,104 |
| 20 | [265] / 4 / 33,920 | [272] / 8 / 69,632 | [272] / 8 / 69,632 |
| 21 | [1025] / 1 / 32,800 | [259] / 8 / 66,304 | [259] / 8 / 66,304 |
| 22 | [1000] / 1 / 32,000 | [213] / 9 / 61,344 | [213] / 9 / 61,344 |
| 23 | [920] / 1 / 29,440 | [1858] / 1 / 59,456 | [1858] / 1 / 59,456 |
| 24 | [897] / 1 / 28,704 | [857] / 2 / 54,848 | [857] / 2 / 54,848 |
| 25 | [32] / 19 / 27,552 | [31] / 54 / 53,072 | [31] / 54 / 53,072 |
| 26 | [857] / 1 / 27,424 | [23] / 70 / 51,520 | [23] / 70 / 51,520 |
| 27 | [833] / 1 / 26,656 | [1] / 1,531 / 48,992 | [1] / 1,531 / 48,992 |
| 28 | [830] / 1 / 26,560 | [87] / 17 / 47,328 | [87] / 17 / 47,328 |
| 29 | [809] / 1 / 25,888 | [80] / 17 / 43,520 | [80] / 17 / 43,520 |
| 30 | [806] / 1 / 25,792 | [8] / 138 / 40,536 | [8] / 138 / 40,536 |

## 4. 与旧 GRHB 的对账

按扁平声明符号连接新 JSON 和 GRHB v1，数组读写按目标符号计数。旧检查点已运行 `comb-lane-pack` 与选择性 `mem-to-reg`，新检查点在两个位置均跳过。组合 op 的差额包含摄入与简化实现的影响。[符号和端口对账](../../ptmp/grhsim-mt/M2-1/comparison.txt) · [旧基线 census](../../ptmp/grhsim-mt/M0-A2a/checkpoint-census.tsv)

| 项目 | 旧最终 | 新最终 | 新 − 旧 |
| --- | ---: | ---: | ---: |
| `kRegister` → rank 0 `registerDecl` | 311,342 | 311,336 | −6 |
| `kMemory` → rank 1 `registerDecl` | 4,806 | 4,809 | +3 |
| `kRegisterReadPort` → `registerReadPort` | 311,276 | 311,270 | −6 |
| `kRegisterWritePort` → `registerWritePort` | 311,341 | 311,335 | −6 |
| `kMemoryReadPort` → `registerReadArrayPort` | 886 | 889 | +3 |
| `kMemoryWritePort` → `registerWriteArray[Mask]Port` | 4,181 | 4,184 | +3 |
| 存储器 fill | 0 | 0 | 0 |
| latch 声明、读、写，各自 | 410 | 410 | 0 |
| `sliceArray` | 11,403 | 11,407 | +4 |
| `dpicCall` / `dpicImport` | 6,527 / 34 | 6,527 / 34 | 0 / 0 |
| `systemTask` | 7,236 | 7,237 | +1 |
| 总 op | 5,795,756 | 5,763,566 | −32,190 |
| 总值 | 5,150,400 | 5,118,212 | −32,188 |

- **状态。** 4,806 个旧 `kMemory` 全部同名命中新 `registerDecl`，每个 shape 都是 `[旧 row]`，新总宽都是 `旧 row × 旧 width`。包括 `_RANDOM`（例如 `[4] × 32` 位）、队列的 `ram_ext$Memory` 和 cache SRAM 的 `array_ext$Memory`。三个额外带 shape 的状态正是下面显式选择的内存。逐符号比较的数组读和写差额也全部在这三个目标上。旧的 6 个 `$row$N` 寄存器及其各一个读写口对应新图仍保留的 3 个数组。除这 6 项，310,990 个标量符号同名，另有 346 对数量相等的旧 `_op_N` 和新 `$retime_data`（重定时临时状态命名）。诸如 ICache `missUnit$priorityFIFO$regFiles_0…9` 仍为标量声明。普查没有发现应把成组旧标量视为摄入已自动合并的证据。M4 的 `reg-to-mem` 仍需识别标量族，4,809 个已有 shape 的声明可直接走数组状态路径。[新数组状态构造](../../wolvrix/lib/ingest/sv.cpp#L20682)
- **组合数组。** 旧 `kSliceArray(flat,index){sliceWidth}` 的 base 是扁平位图。新 `sliceArray(base,index)` 从类型 shape 和总宽取得叶宽，最终全为单下标读标量叶。旧图的拼接可直接为扁平访问供数。新图增加了 5,008 个显式 `arrayCreate`。新 `redundant-elim` 会把结果 shape 和元素类型匹配的 `assign(concat(...))` 改写为反序的 `arrayCreate`，因此展平图的 202 个数组构造在简化后增至 5,008。按源文件、行、列对账，旧 11,403 个切片的分布是新侧的子集。新增 4 个来自索引 16×9 位 packed 数组的 `io_toLsq_*_bits_robidx_value`，分别是 `VLMergeBufferImp.sv:13242/13258` 各一次、`VSMergeBufferImp.sv:7269` 两个实例各一次。旧图用 `kAssign` 将已有的切片值传至这些具名输出，新图在具名结果处直接定义 `sliceArray`，与供 `_flushItself` 的切片共享相同的 base 和 index。新 CSE 的候选检查保留具名结果。四个具名切片的 base 为 `shape=[16]`、`width=144`，结果为 9 位标量。[切片来源对账](../../ptmp/grhsim-mt/M2-1/slice-array-delta.txt) · [旧输出定义链](../../ptmp/grhsim-mt/M2-1/comparison.txt) · [数组改写和 CSE](../../wolvrix/lib/transform/redundant_elim.cpp#L186)
- **可观察效果。** 410 个 latch 声明符号完全一致，包含 ClockGate 的 `EN`。DPI 调用的目标分布一致，6,527 次中有 6,412 次 `xs_assert_v2`。系统任务两侧各一个 `finish`。`fwrite` 新 7,236 对旧 7,235。对比格式字符串，新增的是 `PrintCommitIDModule.v:10` 的 Commit SHA 打印，op 保留 `procKind=initial`。新摄入对含 void 调用的 initial 块选用语句降级，避免脚本求值吞掉运行时效果。[新 initial 路径](../../wolvrix/lib/ingest/sv.cpp#L12700)
- **总量。** −32,190 个 op（−0.56%）。主要差额为 `mux` +49,133、`replicate` −40,637、`sliceStatic` −25,121、`concat` −9,724、`bitAnd` −8,365、`arrayCreate` +5,008、`bitNot` −4,051，七项净 −33,757，其余 op 合计 +1,567。旧 lane pack 将同构 mux 锥替换为逐 lane 复制选择位、拼接宽掩码、位运算求值和切片回写。旧 GRHB 的来源字段标出 40,637 个 `pack-mux-mask` replicate，恰好等于 replicate 差额。还保留 25,562 个 `pack-result-slice` 和 5,545 个 pack 生成的 concat。组合数组表示与简化策略解释其余同类 op 的差额来源，单项净差包含各变换的叠加。[旧 lane pack 实现（基线）](../../ptmp/grhsim-mt/baseline-newxs/wolvrix/lib/transform/comb_lane_pack.cpp) · [GRHB 来源对账](../../ptmp/grhsim-mt/M2-1/comparison.txt)

### 三个按名选择的内存

完整符号如下。旧 `config/grhsim32.json` 和基线 `memory.txt` 使用相同选择（`row_limit=2`，`strictInit=false`），后两个路径位于 `socMisc`。每个新声明均为无符号 FourState Logic，shape `[2]`，没有显式 InitSpec，且各有 1 个数组读和 1 个无掩码数组写。读写各有一个 1 位索引，写时钟为 `clock` 的 `posedge`，`writerOrder=0`。旧检查点各有两个同叶宽的标量行。[基线配置](../../ptmp/grhsim-mt/baseline-newxs/config/grhsim32.json) · [选择文件](../../ptmp/grhsim-mt/baseline-newxs/build/xs/grhsim32-p22d-rtlmodels/memory.txt)

| 扁平符号 | 总宽 | 叶宽 |
| --- | ---: | ---: |
| `cpu$l_soc$core_with_l2$l2top$inner_buffers_2$nodeIn_d_q$ram_ext$Memory` | 160 | 80 |
| `cpu$l_soc$socMisc$buffers_1$nodeIn_d_q$ram_ext$Memory` | 550 | 275 |
| `cpu$l_soc$socMisc$buffers_1$nodeOut_a_q$ram_ext$Memory` | 718 | 359 |

## 5. 后续迁移建议

1. **M2-4 lane pack。** 建议移植 P22D 的组合优化，然后用后端数据和 M6 实测确认收益。优先覆盖展平图中不同状态写口的同构标量数据锥（`assign`、逐位逻辑、以一位条件选通的 `mux`），包括标量目标和索引抵达标量叶的数组写口。按完整 Logic 类型配组，首版以 shape `[]` 的数据为输入。粗筛写数据直接生产者、rank 0 与旧阈值导出的 8–256 位，标量写口有 84,391 处候选，非掩码数组写口有 202 处。计数尚未验证树签名、邻接距离、跨根依赖或 accumulate sink 排除。旧基线实测为 2,254 组、25,811 个根、815,123 个打包 bit。保留 `enableDeclaredRoots=false` 和 `skipAccumulateSinks=true`。可用 `concat`/位切片处理打包的标量位图，走数组索引时用 `arrayCreate`/`sliceArray`。带掩码写口单独处理 mask。将 mux 改写为位掩码时应显式限定两态语义或验证四态等价，当前图的 Logic 域为 FourState。[根筛选日志](../../ptmp/grhsim-mt/M2-1/lane-roots.txt)
2. **M2-3 按名拆行。** 三个目标各生成两个同 kind、同 domain、同叶宽的标量 `registerDecl`，用 `$row$0`、`$row$1` 关联旧路径。原读操作数为 `[index]`，按 `index == row` 从两个 `registerReadPort()` 中选结果。原写为 `[enable,index,data,event]`，每行写改为 `[enable & (index == row),data,event]`，保留 `eventEdge` 和每行的 `writerOrder`。验证未知/越界地址及初始化语义，旧 pass 的读选择以 0 作兜底。对这些两行内存应测试地址的合法范围及 X。将来若目标有显式 InitSpec 或有掩码写，按行投影初始化并保留 mask。先检查每个目标的 shape 和使用，再整体替换。验收差额为数组声明及数组读写各 −3，标量声明及标量读写各 +6。[旧拆行实现（基线）](../../ptmp/grhsim-mt/baseline-newxs/wolvrix/lib/transform/mem_to_reg.cpp)
3. **M2-6 通用 pass。** SV 香山没有阻断性 verifier 问题。优先处理 `xmr-resolve` 的耗时（旧 1.626 秒）。现有实现逐次线性检索实例名，并在补端口时取、搜索、复制实例端口名向量。按图索引实例、按实例缓存及批量发布端口表可沿用旧侧的策略。其次围绕 `simplify` 测 `redundant-elim` 同源相邻静态切片合并，代码现有拼接展开、拼接内切片转发及数组类型检查，旧侧相邻切片合并是独立规则。优先复用旧用例并用新类型检查控制改写。`memory-read-retime` 候选数和结果一致，guards、展平、循环检查、初始化检查均可直接供 M2-2 使用。摄入的 DPI 采样/宽度行为仍由 M2-5 探针做语义对拍。[实例查找](../../wolvrix/lib/transform/xmr_resolve.cpp#L190) · [实例输出追加](../../wolvrix/lib/transform/xmr_resolve.cpp#L637) · [冗余消除](../../wolvrix/lib/transform/redundant_elim.cpp#L783)
4. **M3 emitter。** 在标量状态路径上支持 311,336 个声明与全宽读写。数组状态路径支持 4,809 个 rank 1 声明，约 191.4 Mbit、304 万个叶元素，889 个索引读与 4,184 个索引写（3,448 个有 mask）。读用 `[index]`，有掩码写用 `[enable,index,data,mask,events...]`，索引零指向最低位的元素，位偏移以叶宽为步长。140 个状态有多个写口，最多 514 个。同一有效位的冲突由较大 `writerOrder` 胜出。实现 11,407 个 `sliceArray` 和 5,008 个 `arrayCreate`，后者最多 1,024 个元素、元素 0 在低位，宽缓冲沿用调用者提供的存储。支持 108,981 个显式 const 初始化、1 个 random 初始化（`cpu$jtag$random_bits`），以及隐式默认值。同时覆盖 latch 和 DPI/系统任务规模。该 SV 门可用 rank 1 和完整索引验收。多维、部分索引、fill、readmem、`combArrayUpdate` 需另带 fixture，SV 香山对它们的观测量为 0。[状态/数组操作规范](../../wolvrix/docs/grh/grh-ir.md)

## 6. JSON 检查点

| 快照 | 字节 | 写入秒 | 写入峰值 GiB | 重载秒 | 重载峰值 GiB |
| --- | ---: | ---: | ---: | ---: | ---: |
| 摄入 | 2,247,723,449 | 4.527 | 16.04 | — | — |
| 展平 | 3,073,651,073 | 5.956 | 20.39 | — | — |
| 最终 | 1,650,343,547 | 3.199 | 19.46 | 36.273 | 20.43 |

最终重载使用新的 Session，在同一次运行中读取刚写入的文件。随后的 `grh.verify` 通过，用时 1.387 秒，峰值 20.42 GiB。

旧 GRHB 为 689,848,136 字节，旧侧存储 6.041 秒。新 JSON 大约是其 2.39 倍，本次写入更快，重载耗时是新 JSON 路径的主要代价。两者图大小和编码字段不同。JSON 使用 `pretty-compact`、关闭 def/users 与源位置，GRHB 自身包含源位置池。M2-7 应用同一份新 IR 对拍 JSON 和二进制的结构及语义，单独计时反复启动的读入。现有体积与重载开销支持保留二进制检查点。[旧存储计时](../../ptmp/grhsim-mt/baseline-newxs/build/xs/grhsim32-p22d-rtlmodels/logs/frontend.log) · [新最终 JSON](../../ptmp/grhsim-mt/M2-1/gate/final.json)
