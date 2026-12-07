#!/usr/bin/env python3
"""Join GSIM and frozen R57 attribution by FIRRTL definition and subsystem."""

import argparse
import csv
import json
import math
from pathlib import Path
from statistics import median


VIEWS = ("primary", "split")
METRICS = ("instructions_per_cycle", "cpu_cycles_per_cycle")
SHAPES = {
    "overhead_instruction_fraction": ("非运算指令占比", ".1%"),
    "overhead_cycle_fraction": ("非运算周期占比", ".1%"),
    "static_instructions_per_fir_statement": ("每 FIRRTL 语句静态指令", ".2f"),
}
WOLV_PURPOSES = {"dispatch": "调度", "call": "调用", "activity": "活动位"}
SIGNIFICANT = 0.002


def read_rows(path):
    with path.open(newline="") as stream:
        return list(csv.DictReader(stream, delimiter="\t"))


def write_rows(path, columns, rows):
    with path.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=columns, delimiter="\t", lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow({name: f"{value:.12g}" if isinstance(value, float) else value
                             for name, value in row.items()})


def counts(row, view, prefix=""):
    if row is None:
        return (0.0, 0.0)
    return tuple(float(row[f"{prefix}{view}_{metric}"]) for metric in METRICS)


def sum_counts(pairs):
    pairs = list(pairs)
    return tuple(math.fsum(pair[index] for pair in pairs) for index in range(len(METRICS)))


def load_gsim(path):
    dimensions = {}
    for dimension, filename, key in (
        ("module", "modules.tsv", "module"),
        ("subsystem", "subsystems.tsv", "instance_path"),
        ("residual", "residual.tsv", "kind"),
    ):
        rows = dimensions[dimension] = {}
        for source in read_rows(path / filename):
            name = source[key]
            if name in rows:
                raise ValueError(f"duplicate GSIM {dimension} {name!r}")
            row = {field.removeprefix("total_"): value for field, value in source.items()}
            for view in VIEWS:
                if any(value < 0 or not math.isfinite(value) for value in counts(row, view)):
                    raise ValueError(f"invalid GSIM {dimension} {name!r} {view} counts")
            rows[name] = row
    return dimensions


def divide(numerator, denominator):
    return numerator / denominator if numerator is not None and denominator else None


def check_totals(actual, expected, context):
    for metric, count, total in zip(METRICS, actual, expected):
        if not math.isclose(count, total, rel_tol=1e-8, abs_tol=1e-6):
            raise ValueError(f"{context}: {metric} {count} != {total}")


def whole_totals(coverage, gsim, gsim_summary):
    wolv_total = sum_counts(tuple(float(row[key]) for key in METRICS)
                            for row in coverage["categories"].values())
    gsim_total = sum_counts(counts(row, "primary") for key in ("module", "residual") for row in gsim[key].values())
    if not all(gsim_total):
        raise ValueError(f"empty GSIM totals {gsim_total}")
    check_totals(gsim_total, tuple(gsim_summary["totals"][key] for key in METRICS), "GSIM perf stat")
    for view in VIEWS:
        modules = sum_counts(counts(row, view) for row in gsim["module"].values())
        subsystems = sum_counts(counts(row, view) for row in gsim["subsystem"].values())
        residual = sum_counts(counts(row, view) for row in gsim["residual"].values())
        check_totals(modules, subsystems, f"GSIM {view} module and subsystem attribution")
        check_totals(sum_counts((modules, residual)), gsim_total, f"GSIM {view} whole attribution")
    return {"wolvrix": wolv_total, "gsim": gsim_total}


def compare(wolv, gsim, totals, shapes=None):
    result = []
    for name in wolv.keys() | gsim.keys():
        row = {"name": name}
        for view in VIEWS:
            wcounts = counts(wolv.get(name), view, "total_")
            gcounts = counts(gsim.get(name), view)
            for model, (instructions, cycles) in (("wolvrix", wcounts), ("gsim", gcounts)):
                row[f"{view}_{model}_instructions_per_cycle"] = instructions
                row[f"{view}_{model}_cpu_cycles_per_cycle"] = cycles
                row[f"{view}_{model}_cpi"] = divide(cycles, instructions)
                row[f"{view}_{model}_whole_cycle_fraction"] = divide(cycles, totals[model][1])
            row[f"{view}_extra_cpu_cycles_per_cycle"] = wcounts[1] - gcounts[1]
            for metric, numerator, denominator in zip(METRICS, wcounts, gcounts):
                row[f"{view}_wolvrix_over_gsim_{metric}"] = divide(numerator, denominator)
            row[f"{view}_wolvrix_over_gsim_cpi"] = divide(row[f"{view}_wolvrix_cpi"], row[f"{view}_gsim_cpi"])
            if shapes is not None:
                for shape in SHAPES:
                    value = shapes.get(name, {}).get(f"{shape}_{view}", "")
                    row[f"{view}_wolvrix_{shape}"] = float(value) if value else None
        result.append(row)
    return sorted(result, key=lambda row: (-row["primary_extra_cpu_cycles_per_cycle"], row["name"]))


def ratio(row, view="primary"):
    return row[f"{view}_wolvrix_over_gsim_cpu_cycles_per_cycle"]


def md_table(stream, header, rows):
    stream.write("| " + " | ".join(header) + " |\n")
    stream.write("| " + " | ".join("---" if index == 0 else "---:" for index in range(len(header))) + " |\n")
    for row in rows:
        stream.write("| " + " | ".join(str(cell) for cell in row) + " |\n")
    stream.write("\n")


def display(value, style=",.2f"):
    return "—" if value is None else format(value, style)


def display_name(name):
    return chr(96) + name.replace("|", "\\|") + chr(96)


def report_counts(stream, rows, title):
    stream.write(f"### {title}\n\n")
    heading = ("分组", "GSIM 指令", "Wolvrix 指令", "GSIM CPU 周期", "Wolvrix CPU 周期",
               "多花周期", "GSIM CPI", "Wolvrix CPI", "指令倍数", "周期倍数", "CPI 倍数")
    rendered = []
    for row in rows:
        totals = [row[f"primary_{model}_{metric}"] / 1000 for metric in METRICS for model in ("gsim", "wolvrix")]
        extra = row["primary_extra_cpu_cycles_per_cycle"] / 1000
        cpis = [row[f"primary_{model}_cpi"] for model in ("gsim", "wolvrix")]
        ratios = [row[f"primary_wolvrix_over_gsim_{metric}"] for metric in (*METRICS, "cpi")]
        rendered.append((display_name(row["name"]), *(display(value) for value in (*totals, extra, *cpis, *ratios))))
    md_table(stream, heading, rendered)


def use_rows(coverage, modules, subsystems, gsim_residual, totals):
    values = [("GSIM", name, "独立剩余项", {view: counts(row, view) for view in VIEWS})
              for name, row in sorted(gsim_residual.items())]
    for purpose, label in WOLV_PURPOSES.items():
        amounts = {view: sum_counts(counts(row, view, f"{purpose}_") for row in modules.values())
                   for view in VIEWS}
        values.append(("Wolvrix", label, "整机用途，已计入模块", amounts))
    for name, row in sorted(coverage["categories"].items()):
        if name not in {"source", "module_source", "synthetic"} and any(row[key] for key in METRICS):
            values.append(("Wolvrix", name, "独立分类", dict.fromkeys(VIEWS, tuple(row[key] for key in METRICS))))
    for name, row, basis in (("[synthetic]", modules["[synthetic]"], "未定位至 FIRRTL 模块"),
                             ("<missing FIRRTL path>", subsystems["<missing FIRRTL path>"], "子系统表剩余项")):
        amounts = {view: counts(row, view, "total_") for view in VIEWS}
        values.append(("Wolvrix", name, basis, amounts))
    result = []
    for model, name, basis, amounts in values:
        row = {"model": model, "category": name, "basis": basis}
        for view, (instructions, cycles) in amounts.items():
            row[f"{view}_instructions_per_cycle"] = instructions
            row[f"{view}_cpu_cycles_per_cycle"] = cycles
            row[f"{view}_cpi"] = divide(cycles, instructions)
            row[f"{view}_whole_cycle_fraction"] = cycles / totals[model.lower()][1]
        result.append(row)
    return result


def report_uses(stream, uses):
    stream.write("### 独立剩余项与 Wolvrix 用途\n\n")
    md_table(stream, ("模型", "类别", "口径", "指令", "CPU 周期", "整机周期占比"),
             [(row["model"], display_name(row["category"]), row["basis"],
               display(row["primary_instructions_per_cycle"] / 1000), display(row["primary_cpu_cycles_per_cycle"] / 1000),
               display(row["primary_whole_cycle_fraction"], ".2%")) for row in uses])


def report_shapes(stream, significant, highest):
    stream.write("### 高倍数模块形态\n\n")
    heading = ("模块", "周期倍数", "均分周期倍数", "Wolvrix 整机周期份额", "Wolvrix CPI",
               *(label for label, _ in SHAPES.values()))
    md_table(stream, heading, [
        (display_name(row["name"]), display(ratio(row)), display(ratio(row, "split")),
         display(row["primary_wolvrix_whole_cycle_fraction"], ".2%"), display(row["primary_wolvrix_cpi"]),
         *(display(row[f"primary_wolvrix_{name}"], style) for name, (_, style) in SHAPES.items()))
        for row in highest
    ])
    medians = []
    for name, (label, style) in {"cpi": ("CPI", ".2f"), **SHAPES}.items():
        column = f"primary_wolvrix_{name}"
        top = [row[column] for row in highest if row[column] is not None]
        all_values = [row[column] for row in significant if row[column] is not None]
        if top and all_values:
            medians.append(f"{label} {median(top):{style}} / {median(all_values):{style}}")
    if medians:
        stream.write("倍数前列 / 达到 0.2% 阈值模块的中位数为 " + "、".join(medians) + "。\n\n")


def report_findings(stream, modules, subsystems, totals):
    stream.write("### 周期差额与较接近的模块\n\n")
    whole_gap = totals["wolvrix"][1] - totals["gsim"][1]
    if whole_gap > 0:
        for group, rows in (("模块", modules), ("子系统", subsystems)):
            extra = math.fsum(row["primary_extra_cpu_cycles_per_cycle"] for row in rows[:5])
            names = "、".join(display_name(row["name"]) for row in rows[:5])
            stream.write(f"- {group}差额前五 {names} 合计多花 {extra / 1e6:.3f}M CPU 周期/仿真周期，"
                         f"占整机净差 {extra / whole_gap:.1%}。\n")
    def share(row):
        return max(row["primary_wolvrix_whole_cycle_fraction"], row["primary_gsim_whole_cycle_fraction"])

    paired = [row for row in modules if row["primary_wolvrix_cpu_cycles_per_cycle"] > 0
              and row["split_wolvrix_cpu_cycles_per_cycle"] > 0
              and ratio(row) is not None and ratio(row, "split") is not None]
    better = [row for row in paired if ratio(row) <= 1 and ratio(row, "split") <= 1]
    close = [row for row in paired if 1 < ratio(row) <= 1.2 and ratio(row, "split") <= 1.2]
    for label, selected in (("两种口径均不超过 GSIM 的模块", better),
                            ("主口径高于 GSIM 且两种口径均至多 1.20 倍的模块", close)):
        ordered = sorted(selected, key=lambda row: (-share(row), ratio(row), row["name"]))
        significant = [row for row in ordered if share(row) >= SIGNIFICANT]
        shown = significant[:8] if significant else ordered[:5]
        values = "、".join(f"{display_name(row['name'])} {ratio(row):.2f}× / {ratio(row, 'split'):.2f}×"
                          f"（两侧较大整机份额 {share(row):.3%}）" for row in shown)
        stream.write(f"- {label}中，较大者为 {values or '无'}。\n")
    stream.write("\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--r57", required=True, type=Path)
    parser.add_argument("--gsim", required=True, type=Path, help="GSIM attribution output directory")
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    tables = args.r57 / "tables"
    coverage = json.loads((tables / "coverage.json").read_text())
    modules = {row["module"]: row for row in read_rows(tables / "modules.tsv")}
    subsystems = {row["instance_path"]: row for row in read_rows(tables / "subsystems.tsv")}
    shapes = {row["module"]: row for row in read_rows(tables / "shape.tsv")}
    gsim = load_gsim(args.gsim)
    totals = whole_totals(coverage, gsim, json.loads((args.gsim / "summary.json").read_text()))
    windows = [json.loads((args.r57 / "samples" / f"R56-{trial}" / "window.json").read_text())
               for trial in (1, 2)]
    for window in windows:
        if (window["start_cycle"], window["end_cycle"], window["sim_cycles"]) != (8000, 20000, 12000):
            raise ValueError(f"unexpected R57 window {window}")
    check_totals(totals["wolvrix"], sum_counts(
        (window["instructions_per_sim_cycle"] / len(windows), window["cycles_per_sim_cycle"] / len(windows))
        for window in windows), "R57 perf stat")
    for view in VIEWS:
        check_totals(sum_counts(counts(row, view, "total_") for row in modules.values()),
                     totals["wolvrix"], f"R57 {view} modules and whole coverage")
        check_totals(sum_counts(counts(row, view, "total_") for row in subsystems.values()),
                     tuple(coverage["model"][metric] for metric in METRICS), f"R57 {view} subsystems and model coverage")

    all_modules = compare(modules, gsim["module"], totals, shapes)
    all_subsystems = compare(subsystems, gsim["subsystem"], totals)
    named_modules = [row for row in all_modules if row["name"] in shapes]
    named_subsystems = [row for row in all_subsystems if not row["name"].startswith("<")]
    significant = [row for row in named_modules if row["primary_wolvrix_whole_cycle_fraction"] >= SIGNIFICANT]
    highest = sorted((row for row in significant if ratio(row) is not None),
                     key=lambda row: (-ratio(row), -row["primary_wolvrix_cpu_cycles_per_cycle"], row["name"]))[:10]
    zero_gsim = [row for row in significant if ratio(row) is None]
    uses = use_rows(coverage, modules, subsystems, gsim["residual"], totals)
    for filename, rows, template in (
        ("subsystems.tsv", all_subsystems, all_subsystems),
        ("modules.tsv", all_modules, all_modules),
        ("top25-subsystems-extra-cycles.tsv", named_subsystems[:25], all_subsystems),
        ("top25-modules-extra-cycles.tsv", named_modules[:25], all_modules),
        ("top10-modules-cycle-ratio.tsv", highest, all_modules),
        ("significant-modules-zero-gsim-cycles.tsv", zero_gsim, all_modules),
        ("residual-and-uses.tsv", uses, uses),
    ):
        write_rows(args.output / filename, tuple(template[0]), rows)

    summary = {model: {**dict(zip(METRICS, values)), "cpi": divide(values[1], values[0])}
               for model, values in totals.items()}
    summary["wolvrix_over_gsim"] = {key: divide(summary["wolvrix"][key], summary["gsim"][key])
                                     for key in (*METRICS, "cpi")}
    (args.output / "comparison-summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    with (args.output / "report-tables.md").open("w") as stream:
        stream.write("表内指令和 CPU 周期均为每仿真周期的千计数。排序和表内读数用主归因，TSV 含均分口径。"
                     "倍数均为 Wolvrix / GSIM，分母为零时留空。\n\n")
        report_counts(stream, named_subsystems[:25], "子系统周期差额前 25")
        report_counts(stream, named_modules[:25], "模块定义周期差额前 25")
        report_counts(stream, highest, "模块定义周期倍数前 10")
        if zero_gsim:
            values = "、".join(f"{display_name(row['name'])}（{row['primary_wolvrix_whole_cycle_fraction']:.2%}）"
                              for row in zero_gsim)
            stream.write(f"Wolvrix 整机周期占比达到 0.2% 且 GSIM 主归因无周期样本的模块为 {values}。\n\n")
        report_uses(stream, uses)
        report_shapes(stream, significant, highest)
        report_findings(stream, named_modules, named_subsystems, totals)
    print(f"{len(named_subsystems)} subsystem rows, {len(named_modules)} module rows, "
          f"{len(zero_gsim)} significant zero-sample modules")


if __name__ == "__main__":
    main()
