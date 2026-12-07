"""Aggregate R64 standalone LogPerfEndpoint variants against the original-order baseline."""

import argparse
import json
from pathlib import Path
import subprocess

from r63_metrics import correlation


ROOT = Path(__file__).resolve().parents[3] / "ptmp/firrtl-ingest/F54"
ROUND = ROOT / "rounds/R64"
WORK = ROOT / "logperf/r64"
R62 = ROOT / "logperf/r62"
ORDERS = ("original", "shuffle-43", "shuffle-44")
PMU_KEYS = ("cpu_cycles", "instructions", "cpi", "branch_misses")
L1_EVENT = "l1i_tag_misses"
COUNT_GROUPS = ("all", "combinational", "write", "call")
STATIC_KEYS = ("nodes", "members", "text_bytes")
BUILD_KEYS = ("generate", "compile", "count-generate", "count-compile")
METRICS = {
    "executed_members": "执行成员 M",
    "executions": "超节点激活 F",
    "guard_checks": "写守卫检查 G",
    "branch_misses": "分支失败",
}


def read_json(path):
    if path.is_file():
        with path.open() as stream:
            return json.load(stream)
    return {}


def first_line(path, prefix):
    if path.is_file():
        with path.open(errors="replace") as stream:
            return next((line.rstrip() for line in stream if line.startswith(prefix)), "")
    return ""


def historical_pmu(groups):
    core = groups["core"]["minus_empty"]
    return {**{key: core[key] for key in PMU_KEYS}, L1_EVENT: groups["outer"]["minus_empty"][L1_EVENT]}


def count_metrics(counts):
    result = {}
    for kind in COUNT_GROUPS:
        group = counts.get("groups", {}).get(kind, {})
        suffix = "" if kind == "all" else "_" + kind
        for key, source in (
                ("executions", "executions_per_cycle"),
                ("executed_members", "executed_members_per_cycle"),
                ("unchanged", "unchanged_share")):
            if source in group:
                result[key + suffix] = group[source]
    for key, source in (
            ("attempts", "activity_bit_attempts_per_cycle"),
            ("transitions", "activity_bit_transitions_per_cycle"),
            ("publications", "changed_persistent_combinational_publications_per_cycle"),
            ("rounds", "rounds_per_cycle"),
            ("guard_checks", "write_guard_checks_per_cycle")):
        if source in counts:
            result[key] = counts[source]
    return result


def text_size(elf):
    if elf.is_file():
        output = subprocess.check_output(["llvm-size", "-A", "-d", str(elf)], text=True)
        return next(int(line.split()[1]) for line in output.splitlines() if line.split()[:1] == [".text"])
    return None


def build_metrics(log, model, elf):
    result = {name: read_json(log / (name + ".resources.json")).get("elapsed_s") for name in BUILD_KEYS}
    stage3 = read_json(model / "model.json")
    if stage3:
        result.update(nodes=len(stage3["node_operations"]), members=stage3["operations"])
    result["text_bytes"] = text_size(elf)
    return result


def read_variant(name):
    log = ROUND / "variants" / name
    work = WORK / name
    model = work / "event-staged"
    elf = work / "measure/build/event-staged/original/logperf_measure"
    final = read_json(log / "result.json")
    result = {"id": name}
    if final:
        shape = final["static"]
        result.update(final["timings_s"], nodes=shape["supernodes"], members=shape["members"],
                      text_bytes=shape["text_bytes"])
    else:
        result.update(build_metrics(log, model, elf))
    counts = final.get("counts") or read_json(log / "counts/event-staged/summary.json")
    counts.update(read_json(log / "guard-counts.json"))
    result.update(count_metrics(counts))
    if counts.get("write_guard_count_issues"):
        result["guard_count_issues"] = counts["write_guard_count_issues"]
    replay = work / "replay/replay-event-staged.log"
    strict = first_line(replay, "LOGPERF_VERIFY status=pass mode=strict records=20049 ")
    ready = (log / ".built").is_file()
    diff = first_line(replay, "LOGPERF_DIFF ")
    if diff:
        result["error"] = diff
    elif failure := first_line(replay, "LOGPERF_VERIFY_ERROR ") or first_line(replay, "LOGPERF_VERIFY status=fail "):
        result["error"] = failure
    for resource in sorted(log.glob("*.resources.json")):
        data = read_json(resource)
        if data.get("returncode", 0) != 0 and not resource.name.startswith("relink-"):
            phase = resource.name.removesuffix(".resources.json")
            timing = f"（{data['elapsed_s']:.2f} 秒）" if "elapsed_s" in data else ""
            result.setdefault("error", f"{phase} {data.get('result')}{timing}")
    comparison = read_json(log / "default-compare.json")
    if comparison:
        result["default_compare"] = comparison
        if comparison["differences"]:
            result.setdefault("error", f"默认发射文件差异 {len(comparison['differences'])}")
    result["pmu_orders"] = {}
    for result_file in sorted(log.glob("*-result.json")):
        orders = read_json(result_file).get("pmu", {})
        if all(order in orders for order in ORDERS):
            result["pmu_orders"] = {order: orders[order] for order in ORDERS}
    for order in ORDERS[1:]:
        if order in final.get("pmu", {}):
            result["pmu_orders"][order] = final["pmu"][order]
    original = final.get("pmu", {}).get("original", {})
    if ready and strict and not result.get("error") and all(key in original for key in (*PMU_KEYS, L1_EVENT)):
        result.update(original)
    if "error" in result:
        result["status"] = "错误"
    elif "cpu_cycles" in result:
        result["status"] = "通过"
    elif ready:
        result["status"] = "回放通过，待 PMU"
    elif strict:
        result["status"] = "回放通过，构建未完成"
    elif log.is_dir():
        result["status"] = "构建未完成"
    else:
        result["status"] = "待运行"
    return result


def historical():
    samples = read_json(R62 / "measure/samples-v2/summary.json")["models"]
    r62_round = ROOT / "rounds/R62"
    iterations = R62 / "iteration"
    baseline = {"id": "R62 默认原序", "status": "通过"}
    baseline.update(build_metrics(r62_round / "iteration", iterations / "event-staged",
                                  iterations / "measure/build/event-staged/original/logperf_measure"))
    for phase in BUILD_KEYS[:2]:
        baseline[phase] = read_json(r62_round / "iteration" / (phase + "-event-staged.resources.json"))["elapsed_s"]
    baseline.update(count_metrics(read_json(r62_round / "counts/event-staged/summary.json")))
    baseline.update(historical_pmu(samples["event-staged"]["orders"]["original"]))
    gsim = historical_pmu(samples["gsim"]["groups"])
    overall = historical_pmu(samples["event-staged"]["groups"])
    return baseline, gsim, overall


def metric(row, baseline, key):
    value = row.get(key)
    if value is None:
        return "—"
    reference = baseline.get(key)
    absolute = row is baseline or not reference
    if key.startswith("unchanged"):
        return f"{100 * value:.1f}%" if absolute else f"{round(100 * (value - reference), 1) or 0.0:+.1f} pp"
    if absolute:
        return f"{value:,.3f}" if key == "cpi" else f"{value:,.2f}" if isinstance(value, float) else f"{value:,}"
    return f"{round(100 * (value / reference - 1), 1) or 0.0:+.1f}%"


def table_row(row, baseline, gsim):
    groups = [PMU_KEYS + (L1_EVENT,), BUILD_KEYS, STATIC_KEYS,
              ("executions", *("executions_" + kind for kind in COUNT_GROUPS[1:])),
              ("executed_members", "executed_members_combinational", "executed_members_write"),
              ("unchanged", "unchanged_combinational", "unchanged_write"),
              ("attempts", "transitions", "publications", "rounds"), ("guard_checks",)]
    values = [" / ".join(metric(row, baseline, key) for key in keys) for keys in groups]
    ratios = " / ".join(f"{row[key] / gsim[key]:.2f}×" for key in ("instructions", "cpu_cycles")) if "cpu_cycles" in row else "—"
    name = row["id"]
    if (ROUND / "variants" / name).is_dir():
        name = f"[{name}](variants/{name}/)"
    return "| " + " | ".join([name, row["status"], *values, ratios]) + " |"


def summarize_changes(rows, baseline):
    labels = {
        "executions": "总激活", "executed_members": "总执行成员",
        "executions_combinational": "组合激活", "executions_write": "写激活",
        "executions_call": "调用激活", "executed_members_combinational": "组合成员",
        "executed_members_write": "写成员", "guard_checks": "写守卫",
        "attempts": "活动位尝试", "transitions": "活动位 0→1",
        "publications": "发布改值", "rounds": "调度轮数",
    }
    findings = []
    for row in rows:
        change = row["cpu_cycles"] / baseline["cpu_cycles"] - 1
        if abs(change) <= .03:
            continue
        counters = []
        for key, label in labels.items():
            if row.get(key) is not None and baseline.get(key) and abs(row[key] / baseline[key] - 1) > .005:
                counters.append(f"{label} {metric(row, baseline, key)}")
        findings.append(f"- `{row['id']}` CPU 周期 {change:+.1%}。" + ("，".join(counters) + "。" if counters else "表内执行计数变动均在 0.5% 以内。"))
    if not rows:
        return ["- 尚无含有效 PMU 的变体。"]
    return findings or ["- 已测变体的 CPU 周期变化均在 3% 以内。"]


def correlations(rows, subset):
    valid = [row for row in rows if row["id"] == "default" or row["id"] in subset]
    result = []
    for key, label in METRICS.items():
        pairs = [row for row in valid if row.get(key) is not None]
        pearson, spearman = correlation(pairs, key, "cpu_cycles")
        if pearson is None:
            result.append(f"{label} 无系数（n={len(pairs)}）")
        else:
            result.append(f"{label} {pearson:+.3f}/{spearman:+.3f}（n={len(pairs)}）")
    names = "、".join(f"`{row['id']}`" for row in valid) or "无"
    return ["Pearson r / Spearman ρ，样本为同一模块的默认和单项分图变体。" + "，".join(result) + "。",
            "纳入配置为 " + names + "。写守卫取发射后的标量写使能检查位置数乘所属写节点的实测激活次数后求和。"]


def remaining_cost(rows, baseline, gsim, overall):
    if not rows:
        return ["尚无有效 PMU 变体，周期倍数和剩余成本未检验。"]
    fastest = rows[0]
    variants = [row for row in rows if row["id"] != "default"]
    result = [f"R62 总中位数为 {overall['cpu_cycles'] / gsim['cpu_cycles']:.2f}×。本轮最快为 `{fastest['id']}` 的 "
              f"**{fastest['cpu_cycles'] / gsim['cpu_cycles']:.2f}×**，"
              f"实测 {fastest['cpu_cycles']:,.0f} CPU 周期/guest 周期。"]
    write_rows = [row for row in variants if row.get("executions_write") is not None and row.get("unchanged_write") is not None]
    if write_rows:
        write_min, unchanged_min = (min(row[key] for row in write_rows) for key in ("executions_write", "unchanged_write"))
        write_hi, unchanged_hi = (max(row[key] for row in write_rows) for key in ("executions_write", "unchanged_write"))
        result.append(f"默认写节点每周期激活 {baseline['executions_write']:,.0f} 次，"
                      f"其中 {baseline['unchanged_write']:.1%} 无持久值变化。"
                      f"有效变体范围为 {write_min:,.0f}–{write_hi:,.0f} 次和 {unchanged_min:.1%}–{unchanged_hi:.1%}。"
                      f"最快配置仍有 {fastest['executions_write']:,.0f} 次写激活、{fastest['unchanged_write']:.1%} 无变化"
                      f"（每周期 {fastest['executions_write'] * fastest['unchanged_write']:,.0f} 次，默认 "
                      f"{baseline['executions_write'] * baseline['unchanged_write']:,.0f} 次）。")
        if fastest.get("guard_checks") is not None and baseline.get("guard_checks") is not None:
            result.append(f"最快配置每周期检查 {fastest['guard_checks']:,.0f} 次标量写守卫，"
                          f"默认值为 {baseline['guard_checks']:,.0f} 次。")
    result.append("R62 默认每 guest 周期约 252k 周期归于写守卫。本轮 PMU 统计端点总量，各变体的用途周期尚未分解。 [R62](../R62/report.md)")
    return result


def render(args):
    skipped = dict(args.skip)
    names = dict.fromkeys([*args.variants, *skipped])
    rows = [{"id": name, "status": "跳过", "error": skipped[name]} if name in skipped else read_variant(name)
            for name in names]
    default = next((row for row in rows if row["id"] == "default" and "cpu_cycles" in row), None)
    measured = sorted((row for row in rows if "cpu_cycles" in row), key=lambda row: row["cpu_cycles"])
    r62_baseline, gsim, overall = historical()
    baseline = default or r62_baseline
    lines = ["# F54 R64 · LogPerfEndpoint 开关扫描", "",
             "严格回放覆盖 20,049 条记录。执行计数和 PMU 归一到 guest 周期 8,000–20,000 窗口。"
             "原始链接顺序每组两趟，取中位数后扣同组空驱动。"
             "L1I 取原生标签缺失。", "",
             f"默认行列绝对值，其余行列相对 `{baseline['id']}` 的变化。时间单位秒，`.text` 为测量 ELF 的字节数。"
             f"GSIM 固定使用 R62 总中位数 {gsim['instructions']:,.2f} 指令、{gsim['cpu_cycles']:,.2f} CPU 周期/guest 周期。 [R62](../R62/report.md)", ""]
    if default:
        shift = default["cpu_cycles"] / r62_baseline["cpu_cycles"] - 1
        lines.extend([f"本轮默认对 R62 原序的周期变化为 {shift:+.1%}。", ""])
    lines.extend([
             "| 变体 | 状态 | 周期／指令／CPI／分支失败／L1I | 生成／编译／计数生成／计数编译 | 静态节点／成员／`.text` | 激活全部／组合／写／调用 | 执行成员全部／组合／写 | 无变化全部／组合／写 | 活动尝试／0→1／改值发布／调度轮 | 写守卫 | 对 GSIM 指令／周期 |",
             "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"])
    if default is None:
        lines.append(table_row(baseline, baseline, gsim))
    lines.extend(table_row(row, baseline, gsim) for row in measured)
    lines.extend(table_row(row, baseline, gsim) for row in rows if "cpu_cycles" not in row)
    lines.extend(["", "## CPU 周期变化超过 3%", "", *summarize_changes(measured, baseline), "",
                  "## 阶段二指标", "", *correlations(measured, args.partition), "",
                  "## 与 GSIM 的差距", "", *remaining_cost(measured, baseline, gsim, overall), "",
                  "## 链接顺序", ""])
    supplemental = [row for row in measured if row["pmu_orders"]]
    if supplemental:
        lines.append("同批原序、种子 43、44 各两趟。每组沿用同批原序空驱动对照。")
        lines.append("")
    for row in supplemental:
        orders = {"original": row, **row["pmu_orders"]}
        readings = "，".join(f"{'原序' if order == 'original' else order.removeprefix('shuffle-')} " + " / ".join(
            f"{reading[key]:,.3f}" if key == "cpi" else f"{reading[key]:,.0f}" for key in (*PMU_KEYS, L1_EVENT))
            for order, reading in orders.items())
        lines.append(f"- `{row['id']}` 周期／指令／CPI／分支失败／L1I（每 guest 周期） {readings}。")
    if not supplemental:
        lines.append("暂无种子 43、44 的有效补测。")
    lines.extend(["", "## 出错、跳过及未完成", ""])
    failures = [row for row in rows if "error" in row]
    lines.extend(f"- `{row['id']}` {row['status']}。`{row['error']}`" for row in failures)
    guard_failures = [row for row in measured if row.get("guard_count_issues")]
    lines.extend(f"- `{row['id']}` 写守卫读数缺失。{'，'.join(row['guard_count_issues'][:2])}。" for row in guard_failures)
    pending = [f"`{row['id']}`（{row['status']}）" for row in rows if row["status"] not in ("通过", "错误", "跳过")]
    if pending:
        lines.append("- 未完成 " + "、".join(pending) + "。")
    if args.note:
        lines.extend(f"- {note}" for note in args.note)
    if not (failures or guard_failures or pending or args.note):
        lines.append("无。")
    check = next((row["default_compare"] for row in rows if "default_compare" in row), {})
    if check and not check["differences"]:
        lines.extend(["", f"默认配置的 {check['files']} 个生成文件与 R62 逐字节一致。 [逐文件比对](variants/default/default-compare.json)"])
    lines.extend(["", "单变体入口为 `make -f scripts/grhsim/history/logperf-r64.mk logperf_r64_variant WOLF_ENV_SOURCED=1 R64_VARIANT=<名称>`，另传所需 `GRHSIM_*` 或 `WOLVRIX_GRHSIM_*` 变量。 [进度与原始日志](progress.md)", ""])
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--variants", nargs="+", required=True)
    parser.add_argument("--partition", nargs="+", default=[])
    parser.add_argument("--skip", nargs=2, action="append", default=[], metavar=("VARIANT", "REASON"))
    parser.add_argument("--note", action="append", default=[])
    args = parser.parse_args()
    print(render(args), end="")


if __name__ == "__main__":
    main()
