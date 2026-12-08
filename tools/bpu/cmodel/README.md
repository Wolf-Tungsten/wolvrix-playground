# XiangShan BPU CModel

本目录实现香山单核 `DefaultConfig` 的 BPU。端口以半字为单位传递 `PrunedAddr.addr`。接口包括握手、无效拍载荷、FTQ 元数据、性能信息和 SRAM 测试口。[对应的 Chisel 设计](../../../testcase/xiangshan/src/main/scala/xiangshan/frontend/bpu/Bpu.scala)

## 从入口读代码

- `Standalone::eval(inputs)` 接受按原声明顺序打包的全部输入，包括时钟和异步复位。调用方可在任意输入改变后取回 3,043 位输出。这个接口可以直接链接到 C++ 程序。[standalone.hpp](standalone.hpp)
- `Bpu::step` 在时钟沿先取旧状态下的预测和训练请求，再更新预测器、历史和 FTQ 流水，最后发布新状态。S0 的 PC 依次选 redirect、S3 override、S2 override、S1 或停顿时保存的 PC。各级有效位、FTQ 指针和 CSR 的两拍延迟都在这个控制器内。[bpu.cpp](bpu.cpp)
- `earlyPrediction` 在微 BTB、ahead-BTB、微 TAGE、微 RAS 和顺序取指之间选择。S2 用主 BTB 的十个候选和 TAGE 的快速方向，S3 再确认慢方向、SC、间接跳转和返回地址。保存在流水中的候选顺序决定位置相同时哪个 way 胜出。[prediction_stages.cpp](prediction_stages.cpp)
- `training` 解析一次 FTQ 返回的八个分支及随预测保存的元数据，再向各预测器提交训练请求。主 BTB 按位置归并条件、taken 和误预测信息，SC 保留同一位置多个分支的增量。[training.cpp](training.cpp)
- 主 BTB 有两个对齐 bank，每个包含四个索引 bank、四个 way 和一组 16 项的 victim CAM。主表使用连续行数组。模型保留尚未写回的表项以及替换过程中的 victim 状态。[main_btb.cpp](main_btb.cpp) · [main_btb_bank.cpp](main_btb_bank.cpp) · [MainBtb.scala](../../../testcase/xiangshan/src/main/scala/xiangshan/frontend/bpu/mbtb/MainBtb.scala)
- 微 BTB 通过 tag 桶索引物理 way。Ahead-BTB 读取下一块的四个候选，微 TAGE 通过 index 定位最近一次训练的槽，用两张不同历史长度的表修正条件方向。[micro_btb.hpp](micro_btb.hpp) · [ahead_btb.cpp](ahead_btb.cpp) · [micro_tage.cpp](micro_tage.cpp) · [AheadBtb.scala](../../../testcase/xiangshan/src/main/scala/xiangshan/frontend/bpu/abtb/AheadBtb.scala)
- TAGE 的八张表按 PC 和折叠 PHR 索引。预测选择 provider 和 alternate，训练更新饱和计数器和 useful 位。TAGE 和 ITTAGE 读取同一分配 LFSR 的沿前状态。空闲 bank 在排空待写和延迟的读响应后可以跳过。ITTAGE 另外保存间接目标的 region 与 offset。[tage.cpp](tage.cpp) · [tage_table.cpp](tage_table.cpp) · [Tage.scala](../../../testcase/xiangshan/src/main/scala/xiangshan/frontend/bpu/tage/Tage.scala) · [ittage.cpp](ittage.cpp)
- SC 按候选位置从七张普通表和一张 bias 表打分，并根据 TAGE 置信度选择阈值。保存当前 SRAM 响应和上一份锁存响应，使异步复位能在两沿之间撤销读旁路。[statistical_corrector.cpp](statistical_corrector.cpp) · [Sc.scala](../../../testcase/xiangshan/src/main/scala/xiangshan/frontend/bpu/sc/Sc.scala)
- PHR 用 532 位环和增量折叠推进，FTQ 回滚时用指针与低 13 位恢复。公共历史保存最近两份已解析的 GHR 和后向分支历史，按预测和恢复各自需要的深度取值。主 RAS 共享待写栈项和前递载荷，并分别采样返回地址和前驱指针。微 RAS 在临时栈上重放尚未到达主栈的调用和返回。[path_history.cpp](path_history.cpp) · [common_history.cpp](common_history.cpp) · [ras.cpp](ras.cpp) · [micro_ras.hpp](micro_ras.hpp) · [Phr.scala](../../../testcase/xiangshan/src/main/scala/xiangshan/frontend/bpu/history/phr/Phr.scala)
- MBIST 与预测、训练访问同一批 SRAM 行。前五个测试总线经过流水和 SRAM ID 选择，SC 的十六个 bank 直接接测试口。[sram_ports.cpp](sram_ports.cpp) · [mbist.hpp](mbist.hpp)

## 接入仿真器

纯 C++ 调用方可包含构建目录中的 `ports.hpp`，按公开端口名读写同一份引脚帧。宽于 64 位的端口通过最后一个参数选择低位优先的机器字。例如

```cpp
#include "standalone.hpp"
#include "ports.hpp"

using namespace xs_bpu::cmodel;

void first_reset_edge(Standalone& model, Inputs& in) {
    ports::write(in, ports::inputs::reset, 1);
    ports::write(in, ports::inputs::clock, 0);
    model.eval(in);
    ports::write(in, ports::inputs::clock, 1);
    model.eval(in);
}

bool training_ready(const Standalone& model) {
    return ports::read(model.outputs(), ports::outputs::fromFtq_train_ready);
}
```

从仓库根目录构建自己的 `driver.cpp` 时，将 `rtl` 指向包含此配置 `Bpu.sv` 的目录。

```bash
python3 tools/bpu/cmodel/bind.py --rtl "$rtl" --output build/bpu-cmodel
c++ -std=c++20 -Itools/bpu/cmodel -Ibuild/bpu-cmodel \
    driver.cpp build/bpu-cmodel/libxs_bpu.a -o bpu-driver
```

`bind.py` 读到公开的 `module Bpu(...);` 声明末尾即结束读取。生成的 `pins.hpp` 定义位偏移，`Bpu.sv` 连接一份 C++ 实例。正常上升沿调用一次 `xs_bpu_step`。低相位采样 SRAM 门控依赖。FTQ 的 `train.ready` 对当拍训练载荷和重定向引起的 bank 变化立即响应。[bind.py](bind.py) · [ready.sv](ready.sv) · [dpi.cpp](dpi.cpp)

`tools/bpu/bench.py --model` 可用纯 C++ 回放采集的端口输入。加 `--grhsim-package` 可测量包含原生 GrhSIM 调度、DPI 边界和全部输出校验的单体。整机开关、对拍指令和 node030 的测量条件见构建说明。[构建与验证](../../../docs/grhsim32.md)
