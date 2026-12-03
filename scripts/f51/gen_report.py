"""Write the measured G00 baseline, hotspot tables, and RSS curve."""

import argparse
from collections import Counter
from html import escape
import json
import math
from pathlib import Path
import re

from gen_compare import run_stats


GIB_KIB = 1024 ** 2
FOCUS = {
    "ingest-firrtl", "constant-analysis", "split-nodes", "emit-grhsim-cpp",
    "split-static-array", "activity-partition", "dead-code-elim",
}


def read_json(path, default=None):
    return json.loads(path.read_text()) if path.exists() else default


def read_jsonl(path):
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def checkpoint_times(f50):
    log = f50 / "xs_firrtl_grhsim_f50-complete-retry.log"
    if not log.is_file():
        return {}
    matches = re.findall(r"store checkpoint .*?/xiangshan_(flat_grh|grhsim)\.json done (\d+)ms", log.read_text())
    return {
        ("store-flat-grh" if name == "flat_grh" else "store-final-grh", 1): float(ms) / 1000
        for name, ms in matches
    }


def num(value, digits=3):
    return "未测出" if value is None else f"{value:,.{digits}f}"


def share(value):
    return "未测出" if value is None else f"{value:.2f}%"


def metric_name(stage, occurrence):
    return f"{stage} #{occurrence}" if stage == "dead-code-elim" else stage


def symbol_cell(text):
    text = escape(text, quote=False).replace("|", "&#124;")
    return f"<code>{text}</code>"


def stage_data(gen, historical):
    beginnings, occurrences = {}, Counter()
    result = {}
    samples = read_jsonl(gen / "rss.jsonl")
    for row in read_jsonl(gen / "metrics.jsonl"):
        stage, event = row["stage"], row["event"]
        if event == "start":
            beginnings[stage] = row
        if event != "done" and not (event == "exit" and stage == "generator"):
            continue
        occurrences[stage] += 1
        start = beginnings.pop(stage)
        key = stage, occurrences[stage]
        window = (row["monotonic_ns"] - start["monotonic_ns"]) / 1e9
        old = historical.get(key)
        result[key] = {
            "start": start, "end": row, "window_s": window, "old": old, "journal_s": None,
            "user_s": row["user_s"] - start["user_s"],
            "system_s": row["system_s"] - start["system_s"],
            "minor": row["minor_faults"] - start["minor_faults"],
            "major": row["major_faults"] - start["major_faults"],
            "max_threads": max([start["threads"], row["threads"]] + [
                sample["threads"] for sample in samples
                if sample["threads"] is not None and start["monotonic_ns"] <= sample["monotonic_ns"] <= row["monotonic_ns"]
            ]),
        }
    occurrences.clear()
    for row in read_jsonl(gen / "stages.jsonl"):
        if row["scope"] == "pipeline" and row["event"] == "done":
            name = row["stage"]
            occurrences[name] += 1
            key = name, occurrences[name]
            if key in result:
                result[key]["journal_s"] = row["elapsed_s"]
    return result, samples


def rss_plot(path, samples, stages):
    if len(samples) < 2:
        return
    start = stages.get(("ingest-firrtl", 1), {}).get("start", samples[0])["monotonic_ns"]
    points = [((row["monotonic_ns"] - start) / 1e9, row["rss_kib"] / GIB_KIB)
              for row in samples if row["rss_kib"] is not None and row["monotonic_ns"] >= start]
    if len(points) < 2:
        return
    width, height = 1160, 410
    left, right, top, bottom = 75, 1120, 32, 335
    extent_x = math.ceil(points[-1][0] / 100) * 100
    extent_y = math.ceil(max(rss for _, rss in points) / 20) * 20
    x = lambda seconds: left + (right - left) * seconds / extent_x
    y = lambda rss: bottom - (bottom - top) * rss / extent_y
    lines = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" aria-labelledby="title">',
        '<title id="title">G00 resident memory by elapsed time</title>',
        f'<rect width="{width}" height="{height}" fill="white"/>',
        '<g font-family="sans-serif" font-size="13" fill="#233243">',
    ]
    for rss in range(0, extent_y + 1, 20):
        lines.append(f'<line x1="{left}" x2="{right}" y1="{y(rss):.2f}" y2="{y(rss):.2f}" stroke="#e3e8ef"/>')
        lines.append(f'<text x="{left - 12}" y="{y(rss) + 4:.2f}" text-anchor="end">{rss}</text>')
    for seconds in range(0, extent_x + 1, 100):
        lines.append(f'<text x="{x(seconds):.2f}" y="{bottom + 24}" text-anchor="middle">{seconds}</text>')
    for (name, occurrence), item in stages.items():
        if name not in FOCUS or occurrence != 1:
            continue
        seconds = (item["start"]["monotonic_ns"] - start) / 1e9
        at = x(seconds)
        lines.append(f'<line x1="{at:.2f}" x2="{at:.2f}" y1="{top}" y2="{bottom}" stroke="#8898ad" stroke-dasharray="4 4"><title>{name} ({seconds:.1f} s)</title></line>')
    coords = " ".join(f"{x(seconds):.2f},{y(rss):.2f}" for seconds, rss in points)
    lines.extend([
        f'<polyline fill="none" stroke="#136b8c" stroke-width="2" points="{coords}"/>',
        '<text x="18" y="22">GiB</text>',
        f'<text x="{(left + right) / 2}" y="{bottom + 52}" text-anchor="middle">Seconds since ingest-firrtl start</text>',
        '</g></svg>',
    ])
    path.write_text("\n".join(lines) + "\n")


def baseline_section(stages, summary):
    emitted = stages.get(("emit-grhsim-cpp", 1), {}).get("end")
    stage_sum = sum(row["journal_s"] for row in stages.values() if row["journal_s"] is not None)
    old_sum = sum(row["old"] for row in stages.values()
                  if row["old"] is not None and row["journal_s"] is not None)
    machine = summary.get("machine_at_start")
    rows = ["## 生成基线", ""]
    if emitted and summary.get("exit_status") == 0:
        ingest = stages["ingest-firrtl", 1]["start"]["monotonic_ns"]
        wall = (emitted["monotonic_ns"] - ingest) / 1e9
        peak = summary["peak_rss_kib"]
        rows += [
            f"从 ingest 开始到 C++ 发射完成共 **{num(wall)} s**，阶段日志合计 **{num(stage_sum)} s**。"
            f"生成进程进入入口至发射完成 **{num(summary['wall_s'])} s**，Make 启动至发射完成 **{num(summary.get('make_to_emit_s'))} s**。"
            f"截至发射完成峰值 RSS **{num(peak / GIB_KIB)} GiB（{peak:,} KiB）**。"
            " [生成摘要](../gen/gen-summary.json) · [阶段日志](../gen/stages.jsonl)",
            "",
        ]
    else:
        rows += ["完整生成墙钟、完整阶段合计与峰值 RSS 未测出。下表列出已完成阶段。 [阶段日志](../gen/stages.jsonl)", ""]
    if machine:
        load = " / ".join(num(x, 2) for x in machine["loadavg"])
        rows += [
            f"启动前等待 {num(machine['waited_s'])} s，1 / 5 / 15 分钟负载 {load}，"
            f"检测到的同用户构建、仿真或生成进程数为 {len(machine['competing_jobs'])}。 [启动检查](../gen/machine.jsonl)",
            "",
        ]
    rows += [
        "用户 CPU 取进程全部线程的 `ru_utime` 增量。用户 CPU/墙钟和阶段末 RSS 来自同一对单调时钟边界。线程列为这些边界和每 2 秒采样观测到的最大线程数，包含空闲线程。页错误列为进程计数增量。",
        "",
        "| 阶段 | F50.4 墙钟 (s) | G00 墙钟 (s) | Δ (s) | 用户 CPU (s) | CPU/墙钟 | 阶段末 RSS (GiB) | 最大观测线程数 | 次要 / 主要页错误 |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for (stage, occurrence), row in stages.items():
        if stage == "generator":
            continue
        elapsed = row["journal_s"] if row["journal_s"] is not None else row["window_s"]
        delta = elapsed - row["old"] if row["old"] is not None else None
        rows.append(f"| `{metric_name(stage, occurrence)}` | {num(row['old'])} | {num(elapsed)} | {num(delta)} | "
                    f"{num(row['user_s'])} | {num(row['user_s'] / row['window_s'], 2)} | "
                    f"{num(row['end']['rss_kib'] / GIB_KIB, 2)} | {row['max_threads']} | {row['minor']:,} / {row['major']:,} |")
    rows += [
        f"| 阶段日志合计 | {num(old_sum)} | {num(stage_sum)} | {num(stage_sum - old_sum)} |  |  |  |  |  |",
        "",
        "![G00 RSS 曲线](rss.svg)",
        "",
        "虚线标记重点阶段的起点。原始曲线每 2 秒采样，瞬时峰值来自内核的进程 RSS 高水位。 [曲线数据](../gen/rss.jsonl) · [边界数据](../gen/metrics.jsonl)",
        "",
    ]
    return rows


def difference_rows(verdict, source_comparison):
    rows = ["## 确定性", ""]
    if not verdict:
        return rows + ["与 F50.4 的逐文件及检查点判定未测出，完整比较结果尚未生成。", ""]
    model = verdict["model"]
    cpp = model["cpp"]
    for name, item in (("C/C++ 源文件及头文件", cpp), ("全部发射文件", model)):
        state = "逐字节相同" if item["identical"] else "有差异"
        rows.append(f"- {name} **{state}**。比较 {item['files_compared']} 个同名文件，"
                    f"内容改变 {len(item['changed'])} 个，新增 {len(item['added'])} 个，缺失 {len(item['removed'])} 个。")
        if item["first_difference"] and (item is cpp or item["first_difference"] != cpp["first_difference"]):
            rows.extend(diff_detail(item["first_difference"], "  "))
    if source_comparison.is_file():
        comparisons = [line.split("\t") for line in source_comparison.read_text().splitlines()[1:]]
        if comparisons and all(row[2] == "true" for row in comparisons):
            lines = sum(int(row[1]) for row in comparisons)
            rows.append(f"- 七个文件的 {lines} 处差异均为 `SimJTAG.v` 源位置注释中的相对路径前缀。"
                        "仅在比较数据流中改写该前缀后，七个文件均通过 `cmp`。"
                        "原始逐字节判定为 `false`。 [注释差异对照](../gen/source-comment-comparison.tsv)")
    for name, item in verdict.get("checkpoints", {}).items():
        state = {True: "逐字节相同", False: "有差异", None: "未测出，检查点文件缺失"}[item["identical"]]
        rows.append(f"- `{name}` **{state}**。F50.4 {num(item['reference_bytes'], 0)} 字节，G00 {num(item['candidate_bytes'], 0)} 字节。")
        if item["first_difference"]:
            rows.extend(diff_detail(item["first_difference"], "  "))
    provenance = verdict.get("provenance", {})
    inputs = provenance.get("inputs", {})
    if inputs:
        matched = sum(value["identical"] for value in inputs.values())
        rows.append(f"- 出处记录中 {matched}/{len(inputs)} 个输入 SHA-256 一致。Flow 和 C++ 发射参数分别为"
                    f"**{'一致' if provenance['flow_options_identical'] else '有差异'}**、"
                    f"**{'一致' if provenance['emit_options_identical'] else '有差异'}**。")
        if provenance["different_arguments"]:
            keys = ", ".join(f"`{key}`" for key in provenance["different_arguments"])
            rows.append(f"  与输出目录无关的命令行参数差异见 {keys}。")
    return rows + ["", "机器可读结果逐一记录了新增、缺失与改变的文件。出处文件单独核对，其内容包含运行路径。 [生成判定](../gen/gen-verdict.json)", ""]


def diff_detail(item, indent):
    names = {"content": "内容", "numbering": "编号", "order": "顺序", "added": "新增", "removed": "缺失"}
    name = f"`{item['path']}` " if item.get("path") else ""
    if "line" not in item:
        return [f"{indent}第一处为 {name}（{names[item['classification']]}）。"]
    return [
        f"{indent}第一处为 {name}第 {item['line']:,} 行第 {item['byte_column']:,} 字节，"
        f"文件偏移 {item['byte_offset']:,}（{names[item['classification']]}）。",
        f"{indent}F50.4 {symbol_cell(item['reference_excerpt'][-320:])}",
        f"{indent}G00 {symbol_cell(item['candidate_excerpt'][-320:])}",
    ]


def hotspot_section(stages, profile):
    rows = ["## Perf 热点", ""]
    if not profile:
        return rows + ["热点未测出，缺少成功解码的 Perf 数据。", ""]
    rows += [
        "Perf 以 49 Hz 记录用户态 `cycles:u` 和 DWARF 调用栈，按生成进程 PID、线程 TID 及每次阶段的 CLOCK_MONOTONIC 起止时间切片。百分比按样本 period 加权。自身占比取采样指令地址的函数。子树按每条直接调用边归并，复用样本可计入多条边。表中调用者限于解释器和绑定入口之下的函数。分配、哈希与字符串按函数符号判断，内联代码可能少计，栈内类别可以交叠。",
        "",
        f"解码报告包含 {len(profile['lost_records'])} 条丢失记录。页错误的时间及其占比未测出，采样事件仅覆盖用户态。各阶段的页错误次数见基线表。 [Perf 原始数据](../gen/perf.data) · [切片摘要](../gen/profile.json) · [调用栈离线校正记录](perf-unwind.md)",
        "",
    ]
    for item in profile["stages"]:
        name, occurrence = item["stage"], item["occurrence"]
        if name not in FOCUS:
            continue
        rows.extend([f"### `{metric_name(name, occurrence)}`", ""])
        if not item["samples"]:
            rows.extend(["未测出，阶段区间内无解码后的周期样本。", ""])
            continue
        threads = item["threads"]
        head = next(iter(threads))
        coverage = stages[name, occurrence]["max_threads"]
        worker = "单线程" if len(threads) == 1 and coverage == 1 else (
            "主要工作由单线程执行" if threads[head] > 99.9 else f"周期采到 {len(threads)} 个活跃 TID")
        rows += [
            f"{item['samples']:,} 个样本，{worker}。最重 TID {head} 占 {threads[head]:.4f}%，"
            f"共 {len(threads)} 个 TID 有周期样本，无调用者占 {share(item['no_caller_pct'])}。",
            "",
            "| 自身时间前 15 | 周期占比 |", "| --- | ---: |",
        ]
        rows += [f"| {symbol_cell(x['function'])} | {share(x['pct'])} |" for x in item["self"]]
        rows += ["", "| 子树前 10 的调用者 | 被调用函数 | 周期占比 |", "| --- | --- | ---: |"]
        rows += [f"| {symbol_cell(x['caller'])} | {symbol_cell(x['callee'])} | {share(x['pct'])} |" for x in item["subtrees"]]
        rows += ["", "| 类别 | 自身占比 | 栈内占比 |", "| --- | ---: | ---: |"]
        for category, value in item["categories"].items():
            if category == "page fault handler":
                continue
            rows.append(f"| {category} | {share(value['self_pct'])} | {share(value['stack_pct'])} |")
        rows.append("")
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--gen", type=Path, required=True)
    parser.add_argument("--f50", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    gen, out = args.gen, args.output
    historic, _ = run_stats(args.f50, historical=True)
    historical_times = {key: row["elapsed_s"] for key, row in historic.items()}
    historical_times.update(checkpoint_times(args.f50))
    summary = read_json(gen / "gen-summary.json", {})
    profile = read_json(gen / "profile.json")
    stages, samples = stage_data(gen, historical_times)
    verdict = read_json(gen / "gen-verdict.json")
    out.mkdir(parents=True, exist_ok=True)
    rss_plot(out / "rss.svg", samples, stages)
    rows = ["# F51 G00 · FIRRTL → C++ 生成基线与归因", ""]
    provenance = out / "compiler-provenance.md"
    if provenance.is_file():
        rows.extend(["#" + provenance.read_text().strip(), ""])
    rows += baseline_section(stages, summary)
    rows += difference_rows(verdict, gen / "source-comment-comparison.tsv")
    rows += hotspot_section(stages, profile)
    for section in ("ingest.md", "static.md", "reproduce.md", "ranking.md"):
        path = out / section
        if path.is_file():
            rows.extend([path.read_text().strip(), ""])
    report = out / "report.md"
    report.write_text("\n".join(rows) + "\n")
    print(report)


if __name__ == "__main__":
    main()
