"""Assemble the F51 R04 report from its measurement evidence."""

import argparse
import json
from pathlib import Path
import re


SIDES = ("complete", "single-clock", "gsim", "gate")
COLUMNS = "完整前沿 R01 | 单周期前沿 | GSIM | 事件门候选 R03"


def metric(topdown, side, phase, event):
    row = topdown[side]["stats"].get(phase, {}).get(event)
    if row is not None and row["running_percent"] == 100:
        return row["count"]
    return None


def cycle_ranges(topdown):
    for side in SIDES:
        stats = topdown[side]["stats"]
        values = [value for phase in stats if (value := metric(topdown, side, phase, "cycles:u"))]
        yield f"{min(values) / 1e9:.2f}–{max(values) / 1e9:.2f}" if values else None


def row(label, values, fmt):
    values = [fmt(value) if value is not None else "—" for value in values]
    return "| " + " | ".join([label, *values]) + " |"


def topdown_section(topdown):
    cycles = {side: metric(topdown, side, "frontend", "cycles:u") for side in SIDES}
    instructions = {side: metric(topdown, side, "frontend", "instructions:u") for side in SIDES}
    rows = ["## 1. 前端、后端与退休", "",
            f"| 项目 | {COLUMNS} |", "| --- | ---: | ---: | ---: | ---: |"]
    for label, values, fmt in (
        ("用户周期 / G", cycles.values(), lambda value: f"{value / 1e9:.2f}"),
        ("各计数遍次的用户周期范围 / G", cycle_ranges(topdown), str),
        ("退休指令 / G", instructions.values(), lambda value: f"{value / 1e9:.2f}"),
        ("IPC", (instructions[side] / cycles[side] if instructions[side] and cycles[side] else None
                 for side in SIDES), lambda value: f"{value:.3f}"),
    ):
        rows.append(row(label, values, fmt))
    terms = (
        ("前端受限 / 延迟 / 带宽", ("frontend", "frontend_latency", "frontend_bandwidth")),
        ("错误推测 / 预测失败 / 流水线重启", ("speculation", "speculation_mispredict", "speculation_restart")),
        ("后端受限 / 内存 / 核心", ("backend", "backend_memory", "backend_core")),
        ("退休 / 快速路径 / 微码", ("retiring", "retiring_fastpath", "retiring_microcode")),
        ("SMT 争用", ("smt",)), ("槽位闭合差（100% − 一级合计）", ("residual",)),
    )
    for label, metrics in terms:
        parts = [[topdown[side]["slot_shares"].get(term) for term in metrics] for side in SIDES]
        rows.append(row(label, parts, lambda values: " / ".join(
            f"{share:.2%}" if share is not None else "—" for share in values)))
    rows.extend(["", "`perf stat --topdown` 在本机缺少通用 Topdown 组。使用本机 Zen 5 `PipelineL1/L2` "
                 "公式，分母为 `8 × cycles:u`（`ls_not_halted_cyc` 同为事件 `0x76`）。"
                 "前端和后端分别用 `de_no_dispatch_per_slot` 的对应空槽位。前端延迟取 "
                 "`8 × 前端空槽位的 cmask=8 计数`，带宽取剩余。后端内存占后端的比例取 "
                 "`ex_no_retire.load_not_complete / ex_no_retire.not_complete`。退休用 `ex_ret_ops`，"
                 "微码用 `ex_ret_ucode_ops`。错误推测用 `de_src_op_disp.all` 减退休宏操作，按 `ex_ret_brn_misp` 与 "
                 "`bp_redirects.resync` 拆分。各组采用本组周期归一化。"
                 " [事件与公式](host.txt) · [计数和换算](topdown.json) · "
                 "[Linux Zen 5 PMU 公式](https://github.com/torvalds/linux/blob/master/tools/perf/pmu-events/arch/x86/amdzen5/pipeline.json)"])
    return "\n".join(rows)


def cycle_section(topdown):
    rows = ["## 完整模型比单周期多出的约 260 G 周期，数据能归到哪里", ""]
    front = "complete"
    single = "single-clock"
    gate = "gate"
    counters = [metric(topdown, side, "frontend", "cycles:u") for side in (front, single, gate)]
    if None in counters:
        return "\n".join([*rows, "前端计数尚缺，无法核算总差。 [当前计数](topdown.json)"])
    complete_cycles, single_cycles, gate_cycles = counters
    gap = (complete_cycles - single_cycles) / 1e9
    gate_gap = (gate_cycles - single_cycles) / 1e9
    rows.append(f"本轮完整前沿比单周期多 {gap:.2f} G 用户周期，事件门候选多 {gate_gap:.2f} G。"
                "各模型槽位份额乘其 `frontend` 组用户周期，换算成周期当量。"
                "各项依次列完整前沿、门候选相对单周期的差值。 [换算](topdown.json)")
    rows.append("")
    a, b, c = (topdown[side]["cycle_equivalent_from_frontend_run"] for side in (front, single, gate))
    parts = (
        ("前端受限", "frontend", (("延迟", "frontend_latency"), ("带宽", "frontend_bandwidth"))),
        ("错误推测", "speculation", (("预测失败", "speculation_mispredict"), ("重启", "speculation_restart"))),
        ("后端受限", "backend", (("内存", "backend_memory"), ("核心", "backend_core"))),
        ("退休", "retiring", ()),
        ("SMT 争用", "smt", ()),
        ("未闭合", "residual", ()),
    )

    def deltas(term):
        return " / ".join(f"{(baseline[term] - b[term]) / 1e9:+.2f}"
                          if term in baseline and term in b else "—" for baseline in (a, c))

    for label, key, children in parts:
        if key not in b or key not in a and key not in c:
            rows.append(f"- {label}缺计数。 [当前计数](topdown.json)")
            continue
        details = [f"{name} {deltas(sub)} G" for name, sub in children
                   if sub in b and (sub in a or sub in c)]
        split = f"，其中{'、'.join(details)}" if details else ""
        rows.append(f"- {label} {deltas(key)} G{split}。 [换算](topdown.json)")
    return "\n".join(rows)


def supporting_evidence(output, topdown):
    fetch = json.loads((output / "fetch.json").read_text())["sides"]
    data = json.loads((output / "data-summary.json").read_text())["models"]
    names = ("complete", "single-clock", "gate", "gsim")
    lines = []
    if all(side in fetch and "outside_l3" in fetch[side]["latencies"] for side in names):
        def miss(side):
            latencies = fetch[side]["latencies"]
            return latencies["outside_l3"]["samples"] / latencies["outside_l2"]["samples"]

        lines.append(f"完整前沿的 L2 外完成取指中，{miss('complete'):.2%} 同时缺失本 CCX L3，"
                     f"单周期为 {miss('single-clock'):.2%}，门候选为 {miss('gate'):.2%}，GSIM 为 {miss('gsim'):.2%}。"
                     "本机 CPU 2 的 L3 为 32 MiB，表中的每周期填充流量含重复行，无法据此确定工作集是否超过 L3。"
                     "前端延迟差中有多少是等待 DRAM 仍无法归因，IBS 给出的是有重叠的请求服务时间。"
                     " [主机](host.txt) · [取指分布](fetch.json) · [槽位计数](topdown.json)")
    a, b = (data[side]["derived"] for side in names[:2])
    if all("memset" in v["routine_cycle_estimates"] for v in (a, b)):
        deltas = {}
        for name in ("memset", "memmove"):
            deltas[name] = (a["routine_cycle_estimates"].get(name, 0) -
                            b["routine_cycle_estimates"].get(name, 0)) / 1e9
        lines.append(f"`memset` / `memmove` 叶符号差为 {deltas['memset']:+.3f} / "
                     f"{deltas['memmove']:+.3f} G 用户周期估计，与槽位归因有交叉。"
                     " [周期采样](data-summary.json)")
    demand = "dram_io_fills_times_mean_ibs_dram_load_latency"
    if a[demand] is not None and b[demand] is not None:
        lines.append("数据侧 DRAM/MMIO 需求填充乘 IBS DRAM load 平均延迟，"
                     f"累计服务量差为 {(a[demand] - b[demand]) / 1e9:+.2f} G 周期。"
                     "该估算含并发请求的重叠。 [数据计数和延迟](data-summary.json)")
    initial_path = output / "fetch-initial.json"
    if initial_path.is_file() and all(side in fetch for side in names):
        initial = json.loads(initial_path.read_text())["sides"]
        contrasts = []

        def neighboring_utilization(side, phase):
            run = topdown[side]["runs"][phase]
            return max(value for cpu, value in run["cpu_utilization_pct"].items()
                       if cpu != str(run["cpu"]) and value is not None)

        for side, label in (("complete", "完整前沿"), ("gate", "门候选")):
            if "sample-quiet" not in topdown[side]["runs"] or side not in initial:
                continue
            old = initial[side]["latencies"]
            old_pct = old["outside_l3"]["samples"] / old["outside_l2"]["samples"]
            if fetch[side]["evidence"] != initial[side]["evidence"]:
                latency = fetch[side]["latencies"]["outside_l2"]["mean"]
                old_util = neighboring_utilization(side, "sample")
                new_util = neighboring_utilization(side, "sample-quiet")
                contrasts.append(f"{label} {old_pct:.2%} → {miss(side):.2%}，"
                                 f"平均延迟 {old['outside_l2']['mean']:.1f} → {latency:.1f} 周期，"
                                 f"同 CCD 其他 CPU 最高利用率 {old_util:.2f}% → {new_util:.2f}%")
        if contrasts:
            lines.append("首轮 IBS 同 CCD 背景较高，复测的 L2 外样本 L3 缺失率为" + "、".join(contrasts) +
                         "。 [首轮 IBS](fetch-initial.json) · [复测 IBS](fetch.json) · [同 CCD 利用率](noise.json)")
    repeats = []
    for side, label in (("complete", "完整前沿"), ("gate", "门候选")):
        primary = metric(topdown, side, "frontend", "cycles:u")
        repeat = metric(topdown, side, "frontend-repeat", "cycles:u")
        latency = metric(topdown, side, "frontend-repeat",
                         "cpu/de_no_dispatch_per_slot.no_ops_from_frontend,cmask=0x8/u")
        if primary and repeat and latency is not None:
            share = topdown[side]["slot_shares"]["frontend_latency"]
            repeats.append(f"{label} {primary / 1e9:.2f} → {repeat / 1e9:.2f} G，"
                           f"前端延迟占比 {share:.2%} → {latency / repeat:.2%}")
    if repeats:
        lines.append("前端组的用户周期复测为" + "、".join(repeats) + "。 [计数和运行记录](topdown.json)")
    if not lines:
        return ""
    return "\n\n" + "\n\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    output = args.output
    topdown = json.loads((output / "topdown.json").read_text())
    title = "# F51 R04 · 完整模型每条指令为何这么贵"
    scope = ("CoreMark 50k，保留的完整前沿、单周期前沿、GSIM 和事件门候选二进制。"
             "CPU 2 串行测量，NEMU 差分开启，每次运行核对冻结终点。G = 10⁹，MB = 10⁶ 字节。"
             " [主机和 PMU](host.txt) · [运行与计数](topdown.json)")
    sections = [title, scope, topdown_section(topdown)]
    fetch = (output / "fetch-tables.md").read_text().strip()
    q2, q5 = fetch.split("\n## 5", 1)
    layout = (output / "layout-report.md").read_text().strip()
    q4, q6 = layout.split("\n## 6", 1)
    data = (output / "data-report.md").read_text().strip()
    sections.extend([q2.strip(), data, q4.strip(), "## 5" + q5, "## 6" + q6,
                     cycle_section(topdown) + supporting_evidence(output, topdown)])
    report = "\n\n".join(sections) + "\n"
    count = len(report.splitlines())
    if count > 120:
        raise ValueError(f"The final report has {count} lines (limit 120)")
    links = re.findall(r"\]\(([^)]+)\)", report)
    missing = sorted({link for link in links if "://" not in link and not (output / link).is_file()})
    if missing:
        raise ValueError(f"Report evidence files missing: {', '.join(missing)}")
    (output / "report.md").write_text(report)


if __name__ == "__main__":
    main()
