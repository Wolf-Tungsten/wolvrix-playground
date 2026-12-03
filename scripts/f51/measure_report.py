"""Assemble the R00b evidence tables in their requested order."""

import argparse
import json
from pathlib import Path
import re


def sections(path):
    return {part[0]: "\n".join(part).strip() for part in
            (block.splitlines() for block in re.split(r"(?=^## [ABDF]\.)",
                                                     path.read_text(), flags=re.M))
            if part and part[0].startswith("## ")}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    output = parser.parse_args().output
    tables = sections(output / "profile.md")
    f_key = next(k for k in tables if k.startswith("## F."))
    tables[f_key], _, profile_commands = tables[f_key].partition("\n```sh\n")
    scheduling = output / "scheduling.md"
    c = scheduling.read_text().strip() if scheduling.is_file() else (
        "## C. 调度工作量\n\n"
        "| 指标 | 结果 | 证据 |\n| --- | --- | --- |\n"
        "| 求值、轮次和逐类执行次数 | 未测出，计数运行尚无可汇总输出 | "
        "[计数构建](../counting-sn/compile.time) |")
    p1 = (output / "deconfound-table.md").read_text().strip()
    profile = json.loads((output / "profile.json").read_text())
    complete = profile["profiles"].get("complete", {})
    phase = complete.get("phase_classes", {}).get("p_compute")
    source_classes = (profile.get("compute_lines") or {}).get("classes", {})
    top = []
    for name, label in (("dispatch", "Compute 调度、入口判断和活动位扫描"),
                        ("supernode_body", "Compute 超节点本体"),
                        ("state_detection_and_publication", "Compute 状态变化检测、置位和发布")):
        if row := source_classes.get(name):
            top.append((row["estimate"]["cycles:u"],
                        f"{label} {row['estimate']['cycles:u'] / 1e9:.3f} G 周期"
                        f"（{row['share']['cycles:u']:.3%}） [源行采样](../profiles/complete/compute-lines.json)"))
    if not top and phase:
        for name, label in (("p_compute", "Compute"), ("p_input", "Input"), ("p_event", "Event")):
            row = complete["phase_classes"][name]
            top.append((row["estimate"]["cycles:u"],
                        f"{label} {row['estimate']['cycles:u'] / 1e9:.3f} G 周期"
                        f"（{row['share']['cycles:u']:.3%}） [阶段采样](../profiles/complete/profile.json)"))
    ranking = "\n".join(f"{i}. {label}" for i, (_, label) in
                        enumerate(sorted(top, reverse=True), 1))
    body = [
        "# F51 R00b · F50 配置去混杂与完整模型归因",
        "负载为 CoreMark 50k，开启 NEMU difftest。P1 每种配置在 CPU 2 上用新二进制副本采一组"
        "用户态计数，沿用 F49 的启动口径。表中 G 为十亿，取指填充指 `ic_cache_fill_sys:u`。"
        "四种配置逐条匹配冻结参照的 72,349 条提交记录、35 个 UART 观测和终点 "
        "`73580, 49996, 50001, 0x80001312`。 [任务书](../task.md) · [P1 完整数据](deconfound.json)",
        "## P1. 配置矩阵",
        p1,
        "关闭内联并开启两项 guard 测得 507.180 G 周期，较复用的 F50 默认构建低 29.62%，"
        "较同一重发射路线、关闭内联且关闭两项 guard 的构建低 6.42%。"
        "后两者的发射统计分别记录了 396 和 0 个受批次 guard 保护的 Compute 批次。"
        "内联路线沿用自身的批次条件，`guard-compute-batches` 的独立计数为 0。"
        "`guard-write-arguments` 控制符合条件的 `$write` 参数求值。 [开关与计数](deconfound.json) · "
        "[发射器](../../../../../../wolvrix/lib/emit/grhsim/cpu-st-cpp.cpp)",
        "默认二进制来自 F50 的原 FIRRTL 生成流程，其余三行从同一冻结 NBA 检查点重发射。"
        "重发射使用与 Wolvrix HEAD 源文件哈希相符的归档编译器包。默认构建与重新发射的"
        "内联构建分别有 447 和 352 个翻译单元。源码注释、ID 与 TU 打包的差异随归档基线保留，"
        "因此默认行与重发射行的差值包含生成路线因素。编译秒数为各次实际墙钟，"
        "本轮变体共用编译 CPU。 [编译器、检查点及每行证据](deconfound.json)",
        "```sh\nmake -f scripts/f51/measure.mk p1-emit\n"
        "make -f scripts/f51/measure.mk p1-build\n"
        "make -f scripts/f51/measure.mk p1-correctness\n"
        "make -f scripts/f51/measure.mk p1-count p1-summary\n```",
        *(next(t for k, t in tables.items() if k.startswith(f"## {letter}.")) for letter in "AB"),
        c,
        next(t for k, t in tables.items() if k.startswith("## D.")),
        (output / "static.md").read_text().strip(),
        tables[f_key].strip(),
        ("最低周期候选的 A、B 在本轮时限内未测出。候选的整机计数见 P1。 [候选计数](deconfound.json)"
         if "inline-off-guards-on" not in profile["profiles"] else
         "最低周期候选的估计量以本轮 P1 同一二进制的计数缩放。"),
        "完整模型默认构建的估计量以本轮 P1 计数缩放。GSIM 和单周期前沿"
        "以对应的 F50 判定批计数均值缩放。"
        "采样百分比的分母均为该构建的整机用户态事件。 [F50 判定批](../../../../F49/rounds/F50/verdict.json)",
    ]
    if profile_commands:
        body.append("```sh\n" + profile_commands.strip())
    body.append("汇总命令为 `make -f scripts/f51/measure.mk measure-report`。 [归因 JSON](profile.json)")
    body.append("## 数据直接支持的前三个最大开销来源")
    body.append(ranking or "未测出。")
    temporary = output / "report.md.pending"
    temporary.write_text("\n\n".join(body) + "\n")
    temporary.replace(output / "report.md")


if __name__ == "__main__":
    main()
