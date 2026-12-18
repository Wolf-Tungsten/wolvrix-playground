# F64　香山默认 SystemVerilog 兼容性

2026-12-18 完成。GRHSIM 已能直接编译香山单核 DefaultConfig 的原始 `sim-verilog` 输出，保留全部 47 处立即断言。同一 CCD 上并发运行八个独立单线程进程，LLVM PGO 下原始 SV 总吞吐为 **44.291 kHz**，FIRRTL 主体加 SV 外围的混合输入为 **57.282 kHz**，分别为同轮 GSIM 的 **1.137× 和 1.471×**。进度见 [steps.md](steps.md#f64-香山默认-systemverilog-兼容性)。

## 使用方式

使用 grhsim-release `70e309c32a`（锁定 Wolvrix `1614f78e46`）和香山 `696ed64e66`（锁定 Difftest `9d4b0008bb`）。未指定 `CHISEL_TARGET` 时，GRHSIM 读取 FIRRTL 主体 `SimTop.fir`，结合 SV 外围模块和 Difftest 公共 Verilog 文件生成模型。下文将这条路径记为「FIRRTL + SV」。选择香山分拆 SV 输入时在香山根目录执行以下命令。

```bash
make emu GRHSIM=1 CHISEL_TARGET=systemverilog -j8
```

只生成 C++ 可将目标换为 `emu-mk`。使用与当前配置匹配的干净构建目录，尤其在更换模拟器、核数或 RTL 配置时。香山的 `--dump-fir` 也会写入 `SimTop.fir`，旧 `build/rtl` 可能留有其他配置的分拆模块。修改开发仓后要重新构建工具，旧发布仓的预编译程序没有这些前端修复。

## 实施与验收

| 问题 | 修改与验收 |
| --- | --- |
| 原版在 `bosc_Uncache.sv:2516` 遇到立即断言后停止 | 在 `lib/ingest/sv.cpp` 保留外围条件、事件沿、成功和失败动作。省略 `else` 时失败产生含源位置的 `$error`，`else ;` 保持静默。香山 47 处断言都生成了诊断。 |
| 只有线网声明赋值的模块被识别为黑盒 | 带初始化的线网与连续赋值一样算作模块实现。无初始化的空壳仍可作为黑盒。 |
| `mux` 的一个数据臂是数组，另一臂是同位宽整数 | 在 `grhsim-emit/shape.cpp` 复用赋值的位序转换。窄值内联，宽值需要复制时只处理选中臂。普通标量走原路径。新增 40、44、64、128 和 256 位双向用例，128 位的 32 个 4 位叶覆盖了 `copyBits`。 |
| firtool 的清单缺失后续生成的 20 个 RAM 模块 | Difftest 的 `grhsim.mk` 从分拆 RTL 目录生成绝对路径清单并跟踪增删。校验 1,960 份原始 RTL 和 4 份公共 Verilog。 |
| SV 的 Difftest 顶层端口为扁平名称 | `grhsim.h` 在编译期选择两种端口布局，适用于复用已生成模型的构建。波形检查器也识别两种日志控制端口名。 |

**支持边界**　支持整数条件的非延迟立即 `assert`。向量先归约，四态条件在前端按 `(|cond) === 1'b1` 判断。运行验证采用两态模型，未验证四态仿真。延迟断言不在本次支持范围。对于 `initial` 中的立即断言，仅接受无外围条件且条件可常量求值的形式，静态选择动作，避免把两臂都当作初值或在后续周期误报。

## 功能验证

实测使用上述三份源码提交前的工作区内容，复用 `grhsim-release` 的 `d08bffc` 启动入口，加载开发仓新编译的库。发布仓在 `f25236971e` 更新 Wolvrix 指针，启动入口未变。对照使用 F63 留存的旧版程序和 GSIM `4ffac766`。新 SV 输入来自 `F63/sv-solo/R00/XiangShan-verilator`，混合输入的 FIRRTL 主体来自 `F63/build-cost/R01/XiangShan-grhsim`。两套冻结 RTL 使用香山 `684c8f07ad` 和 Difftest `ec40af2d88` 生成，复测脚本单独校验该版本，编译时使用新 Difftest 适配器。本轮未重新运行 Scala 展开。两套输入共用相同的 Difftest DPI-C 接口、CoreMark 镜像、NEMU 和 DRAMsim3。

- 前端 5 项 CTest、48 项模型回归和规则表校验通过。两态小模型还核对了条件未启用、通过、连续两次失败、同一高电平重复求值、显式警告和空失败动作。
- `R00` 生成和编译完整模型。补强初始断言语义后，使用独立工具在 `R01` 再次生成。两次 SV 的 783 个文件、混合输入的 830 个文件分别逐文件 SHA-256 一致。混合输入还与 F63 发布基线的 830 个文件全部一致。
- 原始 SV 和混合输入分别以 PGO 与无 PGO 执行两轮完整 CoreMark，共四条轨迹。重新读取 F63 Verilator 的原始提交日志，四次均与其 493,499 条提交记录完全一致，SHA-256 为 `7204eb4d212c96ca695d6f0756decb5f6d2efceafc43845270b18dc049a04c54`。定时器读值为 18、157、2672。
- GRHSIM 在 `0x80001ca0` 正常退出，663,692 条指令、302,639 个 `cycleCnt` 周期、302,645 个 guest 周期，CRC 为 `0x72be`。两路 DRAM 分别读 141 和 136 次，无写入。GSIM 沿用有 RTC 偏差的独立终点，663,764 条指令、302,780 个 `cycleCnt` 周期、302,785 个 guest 周期。
- SV 非 PGO 版的 MicroBench 通过，326,379 条指令、231,523 个周期、IPC 1.409704。两个独立 Linux 窗口均开启 NEMU Difftest，分别运行 300 和 600 秒后按时限退出，未发现断言或比对错误。窗口测试不代表 Linux 已完整启动。
- 计时采用的两套 PGO 二进制均在 guest 第 15,000 拍保存快照，跨进程恢复到第 20,000 拍，连续运行与恢复运行的 PC、指令数、周期数和 DRAM 统计一致。libfst 读取实际文件，校验全周期 14,992–14,998 拍及恢复后 15,002–15,005 拍的时钟、复位、计时器和采样起止值。两套模型端口布局不同，SV 和混合输入的波形分别包含 333,507 和 551,880 个变量。

## 八进程整机对比

每批独立复制同一可执行文件，在 Ryzen 9 7950X3D 的 96 MiB V-Cache CCD 上将八个单线程进程分别绑定到 CPU 0–7，统一起跑。关闭 ASLR，绑定 NUMA 0，在第 1、5、10 秒检查实际运行核、线程数和代码段。每个进程用 NEMU 和 DRAMsim3 跑完两轮 CoreMark。各模型使用各自完整工作负载训练的 LLVM PGO，计时期间关闭提交记录、波形和快照采集。

| 模型 | 批次 | 每进程 kHz | 整批 kHz | 整批墙钟秒数 | 总吞吐相对 GSIM |
| --- | ---: | ---: | ---: | ---: | ---: |
| GRHSIM FIRRTL + SV | 3 | 7.371 | **57.282** | 42.27 | **1.471×** |
| GRHSIM SV | 3 | 5.663 | **44.291** | 54.66 | **1.137×** |
| GSIM FIRRTL | 7 | 4.912 | 38.938 | 62.21 | 1.000× |
| Verilator SV | 3 | 2.556 | 20.328 | 119.10 | 0.522× |

每进程速度取每批八个进程的中位数，整批速度用八份实际 guest 周期总和除以首个进程启动至最后一个退出的墙钟时间。每列再取各批中位数。倍数用未舍入的整批速度计算。

六批 GRHSIM 顺序为 SV、混合、混合、SV、SV、混合。最前、最后以及相邻两批之间各插入一批冻结的 GSIM。13 批 104 份结果都通过校验。各批起跑偏差最大 0.509 ms，八进程共同运行时间至少占 96.19%，最大 SMT 兄弟线程占用 1.82%，最大离核比例 0.146%。312 次抽查均为单线程，映像基址均为 `0x555555554000`。七批 GSIM 墙钟极差占中位数 1.13%。

随后在相同 CPU 上运行 Verilator 5.051 devel（`v5.050-126-gdaf582661`）三批，整批吞吐 20.479、20.186、20.328 kHz。24 次运行全部通过，72 次抽查均为单线程，基址与上面 13 批一致。最大起跑偏差 0.330 ms，最小重叠比例 96.09%，最大 SMT 占用 1.14%，最大离核比例 0.071%。相同 SV 输入下 GRHSIM 的总吞吐为 Verilator 的 **2.179×**。FIRRTL + SV 混合输入为 **2.818×**。Verilator 和前 13 批的运行时输入清单相同，计时分开进行。

Verilator 使用 Difftest `EMU_THREADS=0`，生成的 `VSimTop::threads()` 返回 1。首次开启 SLP 的 PGO 版在第 6 条提交后于 `VSimTop___024root__286.cpp:14143` 译码数组访问时崩溃，失败记录在 `sv-cost/official/diag`。沿用 Difftest 的 Verilator 默认策略，在编译热路径时使用 `-fno-slp-vectorize`，复用相同的生成文件和独立训练画像，重新编译后验证通过。计时仅使用通过验证的正式 PGO 版 `4f594c135709`。GRHSIM 和 GSIM 仍只在插桩构建中关闭 SLP。

## SV 生成和编译成本

同一组冻结 SV 和 DPI-C 文件，复用已经展开的 RTL。用 Clang 22.1.2、`-j28` 在独立目录中串行测量各阶段。每次生成或编译使用独立 cgroup v2，限制 140 GiB，禁用 swap。峰值为整组 `memory.peak`，含文件缓存，各阶段均未触限。编译包含 Difftest 和链接。

| 阶段 | GRHSIM 耗时 | Verilator 耗时 | GRHSIM 峰值 | Verilator 峰值 |
| --- | ---: | ---: | ---: | ---: |
| 生成 C++ | 199.68 s | 174.49 s | 14.20 GiB | 9.75 GiB |
| 普通 emu | 333.00 s | 108.74 s | 20.29 GiB | 12.66 GiB |
| 插桩 emu | 336.66 s | 116.39 s | 20.08 GiB | 12.68 GiB |
| 最终 PGO emu | 353.13 s | 121.89 s | 19.92 GiB | 12.57 GiB |

完整 CoreMark 训练单独计时，GRHSIM 90.14 s，Verilator 335.81 s。生成、插桩编译、训练、最终编译四项合计分别为 979.61 s 和 748.58 s，未计入普通版构建和合并画像的时间。

GRHSIM 成本来自独立重建，最终二进制 SHA-256 前缀为 `1f7d158430b4`，穿插计时沿用 R00 的 `1e0cce8fd9a9`。两个可执行文件有差异，生成的 783 个文件及重新训练的画像均逐字节一致。重建两侧的普通版、PGO 版完整提交轨迹和 R00 两种输入的四份轨迹都与原始 Verilator 参考一致。Verilator 的编译和计时使用同一套 PGO 二进制。

## 早期单进程回归记录

以下原始数据保留用于回查兼容性修复前后的变化。对外性能比较统一使用上面的八进程整机数据。

### 计时方法

本机 AMD Ryzen 9 7950X3D，CPU 2，CCD0，96 MiB L3。Clang 22.1.2，`-O3 -march=native`，分别用自身的完整 CoreMark 插桩训练 LLVM PGO。模型包含按需波形与快照 API，计时期间不采集波形或快照，不输出提交轨迹。每次仅运行一个单线程 emu，完整执行 CoreMark 两轮，以各自的 guest 周期数除以 perf 墙钟秒数和 1,000 得到 kHz。这里的单线程数据与 F63 的同 CCD 八进程压力测试分开记录。

旧 SV 是 F63 在副本上改写断言、线网、选择器和端口后得到的可运行基准。旧工具不能直接生成原始 SV 的整机模型。旧混合版和 GSIM 均为 F63 冻结的原二进制。每种编译模式按下表穿插三轮，同一列代表该轮的执行顺序。速度比较使用各组三次有效运行的中位数。

| 轮次 | 第一项 | 第二项 | 第三项 | 第四项 | 第五项 |
| --- | --- | --- | --- | --- | --- |
| 1 | 旧 SV | 新 SV | GSIM | 新混合版 | 旧混合版 |
| 2 | 旧混合版 | 新混合版 | GSIM | 新 SV | 旧 SV |
| 3 | 新 SV | 旧 SV | GSIM | 旧混合版 | 新混合版 |

每次都在 CPU 2 上独立复制并校验程序，关闭 ASLR，绑定 NUMA 0。运行第 1、5、10 秒读取线程数、所在核心、亲和性和代码段映射。沿用 F62 的同 L3 其他核占用 10%、SMT 兄弟线程占用 5%、离核时间 1% 的噪声上限。

### 结果

| 编译模式 | 整机模型 | 三次速度（kHz） | 中位数（kHz） | 中位墙钟（秒） | 新版相对旧版 | 新版相对 GSIM |
| --- | --- | --- | ---: | ---: | ---: | ---: |
| LLVM PGO | GRHSIM 原始 SV | 5.8801 / 5.8764 / 5.8747 | **5.8764** | 51.502 | +0.01% | **1.106×** |
| LLVM PGO | GRHSIM 旧 SV 临时修补版 | 5.8720 / 5.8758 / 5.8789 | 5.8758 | 51.507 | — | — |
| LLVM PGO | GRHSIM FIRRTL + SV | 7.6693 / 7.6684 / 7.6801 | **7.6693** | 39.462 | −0.06% | **1.444×** |
| LLVM PGO | GRHSIM 旧混合版 | 7.6891 / 7.6679 / 7.6736 | 7.6736 | 39.440 | — | — |
| LLVM PGO | GSIM | 5.3114 / 5.1758 / 5.3535 | 5.3114 | 57.007 | — | — |
| 无 PGO | GRHSIM 原始 SV | 4.6563 / 4.6646 / 4.6590 | **4.6590** | 64.959 | +0.21% | **1.514×** |
| 无 PGO | GRHSIM 旧 SV 临时修补版 | 4.6458 / 4.6559 / 4.6494 | 4.6494 | 65.093 | — | — |
| 无 PGO | GRHSIM FIRRTL + SV | 5.6168 / 5.6177 / 5.5576 | **5.6168** | 53.883 | +0.10% | **1.826×** |
| 无 PGO | GRHSIM 旧混合版 | 5.6113 / 5.6114 / 5.5246 | 5.6113 | 53.935 | — | — |
| 无 PGO | GSIM | 3.0766 / 3.0426 / 3.0901 | 3.0766 | 98.414 | — | — |

PGO 下，SV 和混合输入的新旧差异都小于各自三次运行的波动。每 guest 周期宿主用户态指令数中位数，SV 从 1,425,807 变为 1,426,059，混合输入从 848,747 变为 848,746。SV 的速度约为混合输入的 76.6%。表中倍数按 kHz 中位数相除，GSIM 的 guest 周期数有差异，不能直接把倍数当作墙钟耗时比。

30 次运行全部通过校验，无剔除样本。映像基址均为 `0x555555554000`，三次抽查均为单线程、CPU 2、NUMA 0。同 L3 其他核最大占用 1.606%，SMT 兄弟线程最大占用 0.202%，最大离核比例 0.106%。无 PGO 第三轮两份混合输入程序均比前两轮慢，原始读数予以保留。每组仅三次，百分之零点几的差别不足以认定有稳定提升。

## 本机复现

### 八进程和 SV 构建

从主仓根目录运行。默认 `LABEL=R00`，依赖该目录中的原始模型及 F63 冻结输入。先用以下命令从日志复核已有结果，不重新启动仿真。

```bash
make -f scripts/f64/Makefile eight-report
make -f scripts/f64/Makefile verilator-report
make -f scripts/f64/Makefile sv-cost-report
```

从已冻结的原始 SV 重新构建两侧时，选择未占用的 `COST_LABEL` 和 `EIGHT_LABEL`，按顺序单独运行，避免编译和仿真互相影响。生成和编译依赖用户态 systemd scope 与 cgroup v2。GRHSIM 构建成本复测使用 F64 R01 验证过的工具，重新核对生成清单与八进程计时采用的 R00 清单。

```bash
export LABEL=R00 COST_LABEL=repeat1 EIGHT_LABEL=repeat1
ulimit -s 65536
make -f scripts/f64/Makefile eight
make -f scripts/f64/Makefile verilator-build
make -f scripts/f64/Makefile verilator-trace
make -f scripts/f64/Makefile verilator-eight
make -f scripts/f64/Makefile verilator-trace PHASE=fast
make -f scripts/f64/Makefile sv-grhsim-build
make -f scripts/f64/Makefile sv-grhsim-trace
make -f scripts/f64/Makefile sv-grhsim-trace PHASE=fast
make -f scripts/f64/Makefile sv-cost-report
```

原始八进程对照在 `R00/eight/official`，SV 构建归档在 `R00/sv-cost/official`，其中 Verilator 八进程记录位于 `sv/verilator/eight/official`。每组 `comparison.json` 和 `workers.tsv` 可追溯到每个进程的 `result.json`、`emu.log`、`stat.csv` 和每批的 `placement.json`。

### 原有兼容性回归

从主仓根目录运行，依赖上述 F63 存档、F62 工具和项目虚拟环境。使用未占用的 `LABEL` 和独立工具目录保护实测产物。测试脚本通过 `-o` 复用校验过的顶层 RTL，通过香山 `emu-mk` 和 Difftest 的 `emu` 目标分别生成与编译。

```bash
export LABEL=R02
export NATIVE="$PWD/ptmp/firrtl-ingest/F64/$LABEL/toolchain"
make -f scripts/f64/Makefile native-tools rebuild reference runtime
for input in sv fir; do
    make -f scripts/f64/Makefile INPUT="$input" generate
    make -f scripts/f64/Makefile INPUT="$input" fast pgo
    make -f scripts/f64/Makefile INPUT="$input" trace PHASE=fast
    make -f scripts/f64/Makefile INPUT="$input" trace verify-trace combined
done
make -f scripts/f64/Makefile smoke INPUT=sv SMOKE_PHASE=fast
make -f scripts/f64/Makefile solo
```

原始结果在 `ptmp/firrtl-ingest/F64`。查阅 `logs/`、`R00/{sv,fir}/` 的模型清单、轨迹及 `functional/`，以及 `R00/solo/{use,fast}/` 的 `summary-3.json`、逐次 `result.json` 和 `placement.json`。修改回归用例后复测的模型与单测保存在 `R01/`。
