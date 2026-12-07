"""Collect historical deltas from the archived PMU windows and Stage 2 models."""

import csv
import json
from pathlib import Path
import re
import subprocess
import sys


def read_json(path):
    return json.loads(path.read_text())


def shape(model):
    histogram = model["size_distribution"]
    assert sum(histogram.values()) == model["node_count"]
    return model["e"], model["node_count"], sum(int(size) * count for size, count in histogram.items())


def span(path, label, start, end):
    with path.open() as handle:
        rows = [
            row for row in csv.DictReader(handle, delimiter="\t")
            if row["binary"] == label and start <= int(row["start_cycle"]) < end
            and int(row["end_cycle"]) <= end
        ]
    assert rows and int(rows[0]["start_cycle"]) == start and int(rows[-1]["end_cycle"]) == end
    assert all(left["end_cycle"] == right["start_cycle"] for left, right in zip(rows, rows[1:]))
    return tuple(
        sum(float(row[field]) * (int(row["end_cycle"]) - int(row["start_cycle"])) for row in rows)
        / (end - start)
        for field in ("instructions_per_sim_cycle", "cpu_cycles_per_sim_cycle")
    )


def rob_log(path):
    entry = next(line for line in path.read_text().splitlines()
                 if line.startswith("ROB_MEASURE segment=steady "))
    fields = dict(re.findall(r"(\w+)=(\d+)", entry))
    return tuple(int(fields[field]) / int(fields["cycles"]) for field in ("instructions", "cpu_cycles"))


def per_cycle(table):
    return table["instructions"], table["cpu_cycles"]


def model_pmu(path, model, order=None, driver=False):
    measured = read_json(path)["models"][model]
    if order:
        return per_cycle(measured["orders"][order]["steady"]["per_cycle"])
    key = "minus_driver_per_cycle" if driver else "per_cycle"
    return per_cycle(measured["segments"]["steady"][key])


def percent(value):
    if value is None:
        return "—"
    if value == 0:
        return "0%"
    if abs(value) < 0.001:
        return "<+0.001%" if value > 0 else ">−0.001%"
    return f"{value:+.3f}%".replace("-", "−")


def main(out):
    rounds = out.parent
    rob = rounds.parent / "rob"

    def whole(label, attempt="attempt-1"):
        return shape(read_json(rounds / label / attempt / "stage2/model.json"))

    def rob_model(label):
        return shape(read_json(rob / label / "stage2/model.json"))

    pairs = []
    scan = read_json(rounds / "R21/static/summary.json")
    for model in scan[1:]:
        detail = "静态扫描，R22 补测" if model["capacity"] == 256 else "静态扫描，冷编译超时"
        pairs.append((f'R21 K={model["capacity"]} / K=64', shape(scan[0]), shape(model),
                      None, None, detail, "../R21/report.md"))

    whole_spans = [
        ("R18 / R15", "R15", "R18", "attempt-1", "R18/attempt-1/run/segments/segments.tsv",
         "r15", "r18", 24000, 38000, "分段单次"),
        ("R22 K=256 / R18", "R18", "R22", "K256", "R22/K256/run/analysis/segments.tsv",
         "r18", "k256", 24000, 38000, "分段单次"),
        ("R23 / R18", "R18", "R23", "attempt-1", "R23/metrics/segments.tsv",
         "r18", "r23", 1000, 46000, "分段单次"),
        ("R25 / R23", "R23", "R25", "attempt-1", "R25/metrics/segments.tsv",
         "r23", "r25", 24000, 38000, "分段单次"),
        ("R29 K=256, N=16 / R25", "R25", "R29", "cost-16", "R29/cost-16/metrics/segments.tsv",
         "r25", "candidate", 24000, 38000, "分段单次，K 与代价同变"),
        ("R29 K=256, N=64 / R25", "R25", "R29", "cost-64", "R29/cost-64/metrics/segments.tsv",
         "r25", "candidate", 24000, 38000, "分段单次，K 与代价同变"),
    ]
    for label, baseline, candidate, attempt, path, a, b, start, end, note in whole_spans:
        pairs.append((label, whole(baseline), whole(candidate, attempt),
                      span(rounds / path, a, start, end), span(rounds / path, b, start, end),
                      f"{start // 1000}k–{end // 1000}k，{note}", f"../{candidate}/report.md"))

    # Medians in the contemporary reports, in millions of instructions and CPU cycles.
    whole_batches = [
        ("R30", "R25", (4.512, 30.503), (4.595, 38.862), "R33 同批复测", "R33"),
        ("R32", "R25", (4.512, 30.503), (4.364, 28.984), "R33 同批反转早期单次方向", "R33"),
        ("R34", "R32", (4.364, 28.828), (4.157, 26.730), "同批", "R34"),
        ("R35", "R34", (4.160, 22.417), (3.708, 21.990), "同批，写节点 −10.85%", "R35"),
        ("R36", "R35", (3.708, 21.996), (3.694, 21.935), "同批，区间重叠", "R36"),
        ("R37", "R35", (3.706, 26.061), (3.693, 25.906), "同批，区间重叠", "R37"),
        ("R39", "R37", (3.690, 21.719), (3.742, 23.618), "同批", "R39"),
        ("R42", "R37", (3.690, 21.724), (3.547, 24.067), "同批，R43 复核", "R42"),
        ("R44", "R37", (3.689, 22.620), (3.414, 21.155), "三链接顺序，区间分开", "R44"),
        ("R47", "R44", (3.414, 20.627), (3.347, 20.466), "三链接顺序，16/21 样本", "R47"),
        ("R50 整机", "R47", (3.346, 19.796), (3.334, 19.627), "原序同批，小于批内极差", "R50"),
    ]
    for candidate, baseline, before, after, note, source in whole_batches:
        pairs.append((f"{candidate} / {baseline}", whole(baseline), whole(candidate.split()[0]),
                      tuple(value * 1e6 for value in before), tuple(value * 1e6 for value in after),
                      f"8k–20k，{note}", f"../{source}/report.md"))

    r49_reference = rob_model("event-staged")
    r50_model = rob_model("r50-final")
    r49_probes = rounds / "R49/probes"
    for label, model in [("capacity128", "r49-capacity128"), ("no-counters", "r49-no-counters")]:
        pairs.append((f"R49 {label} / R49 原版", r49_reference, rob_model(model),
                      rob_log(r49_probes / "baseline/measure.log"),
                      rob_log(r49_probes / label / "measure.log"), "独立 ROB，单趟", "../R49/report.md"))

    r50_pmu = rob / "measurements/r50-final/summary.json"
    pairs.append(("R50 ROB / R49", r49_reference, r50_model,
                  model_pmu(r50_pmu, "event-staged-before", driver=True),
                  model_pmu(r50_pmu, "event-staged", driver=True),
                  "独立 ROB，同批三链接顺序，扣空驱动", "../R50/report.md"))

    r51_batch = rob / "r51/measurements/graph/summary.json"
    r51_reference = model_pmu(r51_batch, "r50", "original")
    for label, log in [("equal", "equal-retry"), ("adjacent", "adjacent"),
                       ("graph", "graph"), ("graph-oracle", "graph-oracle")]:
        if label == "graph":
            before = model_pmu(r51_batch, "r50")
            after = model_pmu(r51_batch, "event-staged")
            note = "独立 ROB，同批三链接顺序"
            source = "../../rob/r51/measurements/graph/summary.json"
        else:
            path = rounds / "R51" / "rob" / log / "pmu/result.json"
            before = r51_reference
            after = per_cycle(read_json(path)["segments"]["steady"]["per_cycle"])
            note = "独立 ROB，原序单趟对 R50 原序中位数"
            source = f"../R51/rob/{log}/pmu/result.json"
        pairs.append((f"R51 {label} / R50", r50_model, rob_model(f"r51/{label}"),
                      before, after, note, source))
    pairs.append(("R51 equal-cap64 / R50", r50_model, rob_model("r51/equal-cap64"),
                  None, None, "独立 ROB，只有回放和静态图", "../R51/rob/equal-cap64/replay.log"))

    r52_pmu = rounds / "R52/rob/measure/summary.json"
    pairs.append(("R52 / R50", r50_model, r50_model, model_pmu(r52_pmu, "r50"),
                  model_pmu(r52_pmu, "event-staged"), "独立 ROB，同批，生成结果逐字节一致",
                  "../R52/report.md"))

    header = ["对照", "ΔE", "Δ超节点", "Δ静态成员", "Δ退休指令", "ΔCPU 周期", "方向与取样"]
    lines = [
        "## 3. 历史改动前后对照",
        "",
        "各行使用对应基线。静态成员为阶段二节点大小直方图中的 Σ(节点大小 × 节点数)。"
        "指令数和 CPU 周期按同一仿真窗归一化，独立 ROB 窗口为 8k–20.05k。"
        "表中“反向”指指标与 CPU 周期的增减方向相反。",
        "",
        "| " + " | ".join(header) + " |",
        "| --- | ---: | ---: | ---: | ---: | ---: | --- |",
    ]
    valid = []
    with (out / "history.tsv").open("w") as handle:
        writer = csv.writer(handle, delimiter="\t")
        fields = ("edges", "nodes", "members", "instructions_per_cycle", "cpu_cycles_per_cycle")
        writer.writerow(["comparison", *(f"{name}_{suffix}" for name in fields
                                        for suffix in ("before", "after", "delta_pct")), "evidence", "source"])
        for name, base_shape, new_shape, base_pmu, new_pmu, evidence, source in pairs:
            before = (*base_shape, *(base_pmu or (None, None)))
            after = (*new_shape, *(new_pmu or (None, None)))
            changes = [(b / a - 1) * 100 if a is not None else None for a, b in zip(before, after)]
            writer.writerow([name, *(value for triplet in zip(before, after, changes) for value in triplet),
                             evidence, source])
            if new_pmu is None:
                direction = "缺 PMU"
            else:
                valid.append(changes)
                if abs(changes[-1]) < 1.3 and any(
                    phrase in evidence for phrase in ("区间重叠", "极差", "16/21", "逐字节一致")
                ):
                    direction = "周期差未分辨"
                else:
                    opposite = [metric for metric, change in zip(header[1:5], changes)
                                if change * changes[-1] < 0]
                    direction = "反向 " + "、".join(opposite) if opposite else "同向或持平"
            lines.append("| " + " | ".join(
                [name, *(percent(value) for value in changes), f"{direction}。{evidence} [来源]({source})"]
            ) + " |")

    failures = [values for values in valid if values[-1] > 0 and min(values[:-1]) < 0]
    counts = [sum(values[i] < 0 for values in failures) for i in range(4)]
    lines += [
        "",
        f"**{len(valid)} 项带 PMU 的前后对照中，{len(failures)} 项出现至少一项指标下降而 CPU 周期上升。**"
        f"分指标为 E {counts[0]}、超节点 {counts[1]}、静态成员 {counts[2]}、退休指令 {counts[3]} 次。"
        "同一对照可计入多项。R22 和 R29 两档来自早期分段单趟，R29 同时改变容量与固定代价。"
        "R51 的四个变体共享基线，且其中三个为原序单趟。R51 graph 和 R42 有同批对照支持。"
        "R49 no-counters 的单趟反向读数与 R42 同方向，单项归因仍缺受控对照。",
        "",
        "R23 的静态成员总数持平，R24 的计数构建记录每周期被执行成员 1,039,658→537,315 和节点执行 20,767→37,528。"
        "R42 的 I_op 恒定为 3.631，入口配对 18→15 条，实际 CPI 从 5.89 升至 6.78。"
        "R44 的 C_op 为 5,358,619→5,358,208（−0.008%），数组读改写与发射形态调整后 CPU 周期下降 6.47%。"
        "这些是改动前后对照。 [R24](../R24/report.md) · [R42](../R42/report.md) · [R44](../R44/report.md)",
        "",
    ]
    (out / "history.md").write_text("\n".join(lines))
    now = subprocess.check_output(["date", "+%F %T %z"], text=True).strip()
    with (out / "progress.md").open("a") as progress:
        progress.write(f"- {now} 已汇总历史对照，{len(valid)} 项有 PMU，"
                       f"{len(failures)} 项至少一个指标下降而 CPU 周期上升，已落盘 history.md 和 history.tsv。\n")


if __name__ == "__main__":
    main(Path(sys.argv[1]).resolve())
