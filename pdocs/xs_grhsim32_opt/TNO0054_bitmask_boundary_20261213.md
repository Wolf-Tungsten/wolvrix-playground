# TNO0054 · P0、P0.1 · 位掩码边界与输入基线更新

**固定 V2.3 DCE 的布局，P0.1 对同场基线快 1.0394×，18/18 胜。** P0 和 P0.1 各自与基线测了 36 次，两行不能作同组相减。本轮的 P0 指边界传递，早先 [TNO0050](./TNO0050_cold_commit_accumulate_20261211.md) 的 P0 指冷事件和稀疏写回。

| 同场对照（基线 → 候选） | CoreMark | MicroBench | Linux | 几何平均 | 胜场 |
| --- | ---: | ---: | ---: | ---: | ---: |
| V2.3 DCE → P0 | 1.0267× | 1.0206× | 1.0171× | 1.0215× | 16/18 |
| V2.3 DCE → P0.1 | 1.0455× | 1.0361× | 1.0366× | 1.0394× | 18/18 |

## 改变边界字的传递

`a350cb1` / `2f76679` 接通 `--repcut-bitmask-boundary`。在 [RepCut 运行时](../../wolvrix/lib/emit/verilator_repcut_package.cpp) 用变更位表示活跃边界，消费时原地更新 `prev_in_`。初始化仍要建立完整基线。连续拍只处理激活项，并保持融合正沿和负沿时的可见性。

P0 的间接分发仍有额外代价。P0.1 单独处理首次全量复制，热路径改用两级掩码直接分发，并按活跃字节反向汇总。后续 [TNO0055](./TNO0055_p3_p4_compute_20261213.md) 才在新的通信成本下重新切图。

## 仅比较最后一次发射和编译

| 版本 | 重放发射 s | 编译链接 s | Stage 2 合计 s |
| --- | ---: | ---: | ---: |
| V2.3 DCE | 169.70 | 97.64 | 267.34 |
| P0 | 209.21 | 54.04 | 263.25 |
| P0.1 | 132.04 | 63.48 | 195.52 |

基线分项取 P0 原表。P0.1 表中的基线分项与其给出的总计不相加，本表采用前一份可加记录。P0.1 生成的可执行文件较原基线多约 1.43 MiB。两次 200k 测量都在 node030 CPU 96–127，三负载各 199,999 条 DiffTest 一致。

[随档样本](./data/TNO0054_mask_samples.csv) · [P0 构建](../../build/xs/grhsim32-cutmemread-v23-dce-p0-ccx-pgo-llvm23/build-timings.json) · [P0.1 构建](../../build/xs/grhsim32-cutmemread-v23-dce-p01-ccx-pgo-llvm23/build-timings.json) · [入口及探针测试](../../scripts/test_grhsim32.py)

---

[上一条 · TNO0053](./TNO0053_dce_v23_20261212.md) · [总索引](./README.md) · [下一条 · TNO0055](./TNO0055_p3_p4_compute_20261213.md)
