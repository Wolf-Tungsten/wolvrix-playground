"""Reduce interval perf counters over an emulator progress window."""

import argparse
import csv
import json
import re
from collections import defaultdict
from pathlib import Path
from statistics import median


EVENTS = ("cycles:u", "instructions:u")
METRICS = ("cycles_per_sim_cycle", "instructions_per_sim_cycle", "wall_seconds")
L1I_EVENT = "ic_tag_hit_miss.instruction_cache_miss:u"
ITLB_EVENT = "bp_l1_tlb_miss_l2_tlb_miss.all:u"
BRANCH_EVENT = "branch-misses:u"
FRONTEND_EVENTS = (*EVENTS, L1I_EVENT, ITLB_EVENT, BRANCH_EVENT)
FRONTEND_COLUMNS = (
    ("l1i_misses_per_sim_cycle", "L1I 缺失/仿真周期（千）"),
    ("itlb_misses_per_sim_cycle", "L1/L2 iTLB 均缺失/仿真周期（千）"),
    ("branch_misses_per_sim_cycle", "分支预测失败/仿真周期（千）"),
)
STUDY_WINDOWS = ((8000, 12000), (12000, 14000), (12000, 16000), (8000, 20000))
PROGRESS = re.compile(rb"\[EMU_PROGRESS\] host_cycles=(\d+)\b[^\n]*?\bhost_ms=(\d+)")
CYCLE_LIMIT = re.compile(rb"\[CYCLE_LIMIT\] cycles=(\d+) max_cycles=(\d+)\b")
HOST_TIME = re.compile(rb"Host time spent: ([\d,]+)ms")


def progress_times(directory, start_cycle, end_cycle):
    raw_log = (directory / "emu.log").read_bytes()
    progress = {}
    previous_cycle = previous_ms = -1
    for match in PROGRESS.finditer(raw_log):
        cycle, milliseconds = map(int, match.groups())
        if cycle <= previous_cycle or milliseconds < previous_ms:
            raise ValueError(f"out-of-order emulator progress at cycle {cycle}")
        progress[cycle] = milliseconds
        previous_cycle, previous_ms = cycle, milliseconds
    if start_cycle not in progress:
        raise ValueError(f"missing emulator progress at cycle {start_cycle}")

    clock = (directory / "clock.tsv").read_text().splitlines()
    stat_origin = int(next(line.split("\t")[1] for line in clock if line.startswith("stat_child_start_ns\t")))
    relay_epochs = []
    with (directory / "progress-clock.tsv").open() as stream:
        for row in csv.DictReader(stream, delimiter="\t"):
            cycle = int(row["host_cycles"])
            host_ms = int(row["host_ms"])
            if progress.get(cycle) == host_ms:
                relay_epochs.append(int(row["monotonic_ns"]) - host_ms * 1_000_000)
    if not relay_epochs:
        raise ValueError("missing relay timestamps for emulator progress")

    # The driver reports a millisecond clock. Use all observations to align its
    # origin with the monotonic marker inside the perf child.
    offset_s = (median(relay_epochs) - stat_origin) / 1e9
    start_s = progress[start_cycle] / 1000 + offset_s
    end_source = "progress"
    if end_cycle in progress:
        end_s = progress[end_cycle] / 1000 + offset_s
    else:
        limits = [tuple(map(int, match.groups())) for match in CYCLE_LIMIT.finditer(raw_log)]
        if not limits or limits[-1] != (end_cycle, end_cycle):
            raise ValueError(f"missing emulator progress or a matching limit at cycle {end_cycle}")
        limit_clock = directory / "cycle_limit_clock.tsv"
        if limit_clock.is_file():
            timestamp, cycle, cap = map(int, limit_clock.read_text().split())
            if (cycle, cap) != (end_cycle, end_cycle):
                raise ValueError("cycle limit clock does not match the requested end cycle")
            end_s = (timestamp - stat_origin) / 1e9
            end_source = "cycle-limit-relay"
        else:
            host_time = HOST_TIME.search(raw_log)
            if host_time is None:
                raise ValueError("missing elapsed host time at the cycle limit")
            end_s = int(host_time[1].replace(b",", b"")) / 1000 + offset_s
            end_source = "cycle-limit-host-summary"
    jitter_ms = (max(relay_epochs) - min(relay_epochs)) / 1e6
    if end_s <= start_s:
        raise ValueError("nonpositive perf measurement window")
    return start_s, end_s, end_source, jitter_ms


def stat_window(path, start_s, end_s, events=EVENTS):
    intervals = defaultdict(dict)
    with path.open() as stream:
        for row in csv.reader(stream, delimiter=";"):
            if len(row) < 6 or row[3].strip() not in events:
                continue
            timestamp = float(row[0])
            event = row[3].strip()
            if event in intervals[timestamp]:
                raise ValueError(f"duplicate perf event {event} at {timestamp}s")
            intervals[timestamp][event] = (row[1].strip(), row[5].strip())
    if not intervals or max(intervals) < end_s - 0.003:
        raise ValueError("perf stat does not cover the measurement end")
    totals = dict.fromkeys(events, 0.0)
    minimum_running = dict.fromkeys(events, 100.0)
    left = 0.0
    for right, values in sorted(intervals.items()):
        overlap = min(right, end_s) - max(left, start_s)
        if overlap > 0:
            for event in events:
                count, running = values.get(event, ("<missing>", "0"))
                if count.startswith("<") or not running or float(running) <= 0:
                    raise ValueError(f"unavailable perf event {event} at {right}s ({count})")
                # Perf's displayed value is already scaled to the event's enabled time.
                totals[event] += float(count) * overlap / (right - left)
                minimum_running[event] = min(minimum_running[event], float(running))
        if right >= end_s:
            break
        left = right
    return totals, minimum_running


def measure(directory, start_cycle, end_cycle, events=EVENTS):
    directory = Path(directory)
    if not 0 < start_cycle < end_cycle:
        raise ValueError("expected 0 < start cycle < end cycle")
    exit_status = int((directory / "exit-status").read_text())
    if exit_status:
        raise ValueError(f"sample exited with status {exit_status}")
    start_s, end_s, end_source, clock_jitter = progress_times(directory, start_cycle, end_cycle)
    totals, running = stat_window(directory / "perf-stat.csv", start_s, end_s, events)
    sim_cycles = end_cycle - start_cycle
    result = {
        "start_cycle": start_cycle,
        "end_cycle": end_cycle,
        "end_source": end_source,
        "perf_start_s": start_s,
        "perf_end_s": end_s,
        "clock_jitter_ms": clock_jitter,
        "perf_min_running_pct": running,
        "cycles_per_sim_cycle": totals["cycles:u"] / sim_cycles,
        "instructions_per_sim_cycle": totals["instructions:u"] / sim_cycles,
        "wall_seconds": end_s - start_s,
    }
    if events == FRONTEND_EVENTS:
        result.update(
            l1i_misses_per_sim_cycle=totals[L1I_EVENT] / sim_cycles,
            itlb_misses_per_sim_cycle=totals[ITLB_EVENT] / sim_cycles,
            branch_misses_per_sim_cycle=totals[BRANCH_EVENT] / sim_cycles,
        )
    return result


def markdown_row(columns):
    return "| " + " | ".join(str(column).replace("|", "\\|") for column in columns) + " |"


def stats(values):
    low, middle, high = min(values), median(values), max(values)
    return low, middle, high, 100 * (high - low) / middle


def format_stats(stat, scale):
    low, middle, high, spread = stat
    return f"{low / scale:.3f} / {middle / scale:.3f} / {high / scale:.3f} / {spread:.2f}%"


def render_summary(batch_dir, base_label=None):
    grouped = defaultdict(list)
    summaries = {}
    windows = set()
    batch_dir = Path(batch_dir)
    schedule_path = batch_dir / "schedule.json"
    schedule = json.loads(schedule_path.read_text()) if schedule_path.is_file() else {}
    frontend = tuple(schedule.get("events", [])) == FRONTEND_EVENTS
    metric_keys = (*METRICS, *(key for key, _ in FRONTEND_COLUMNS)) if frontend else METRICS
    headings = ("CPU 周期/仿真周期（百万）", "指令/仿真周期（百万）", "墙钟（秒）")
    scales = (1e6, 1e6, 1)
    if frontend:
        headings += tuple(heading for _, heading in FRONTEND_COLUMNS)
        scales += (1e3,) * len(FRONTEND_COLUMNS)
    align = ("---:",) * len(headings)
    lines = [
        markdown_row(("样本", "二进制", *headings, "拷贝路径")),
        markdown_row(("---", "---", *align, "---")),
    ]
    for metadata_path in sorted(batch_dir.glob("*/metadata.json")):
        directory = metadata_path.parent
        metadata = json.loads(metadata_path.read_text())
        label = metadata["label"]
        copy = metadata.get("copy", "—")
        metrics_path = directory / "metrics.json"
        if metrics_path.is_file():
            result = json.loads(metrics_path.read_text())
            grouped[label].append(result)
            windows.add((result["start_cycle"], result["end_cycle"]))
            values = [f"{result[metric] / scale:.3f}" for metric, scale in zip(metric_keys, scales)]
        else:
            status_path = directory / "exit-status"
            status = f"状态 {status_path.read_text().strip()}" if status_path.is_file() else "待完成"
            values = ("缺测", "缺测", status, *("缺测",) * (len(headings) - 3))
        lines.append(markdown_row((directory.name, label, *values, f"`{copy}`")))
    if len(windows) > 1:
        raise ValueError("cannot combine measurements with different windows")
    if not grouped:
        return "\n".join(lines) + "\n"

    start, end = windows.pop()
    lines += [
        "",
        f"窗口为 {start:,}–{end:,} 仿真周期。每格依次为最小值 / 中位数 / 最大值 / 极差占中位数。",
        "",
        markdown_row(("二进制", "有效样本", *headings)),
        markdown_row(("---", "---:", *align)),
    ]
    for label, results in grouped.items():
        summary = [stats([result[metric] for result in results]) for metric in metric_keys]
        summaries[label] = summary
        formatted = [format_stats(stat, scale) for stat, scale in zip(summary, scales)]
        lines.append(markdown_row((label, len(results), *formatted)))

    if base_label is None:
        base_label = schedule.get("baseline", next(iter(summaries)))
    if base_label not in summaries or len(summaries) < 2:
        return "\n".join(lines) + "\n"
    lines += [
        "",
        markdown_row((f"较 {base_label} 的中位数变化", "CPU 周期", "指令", "墙钟", "CPU 周期判断", "墙钟判断")),
        markdown_row(("---", "---:", "---:", "---:", "---", "---")),
    ]
    base = summaries[base_label]
    for label, summary in summaries.items():
        if label == base_label:
            continue
        differences = [100 * (current[1] / reference[1] - 1) for current, reference in zip(summary[:3], base[:3])]
        judgments = []
        for index in (0, 2):
            current, reference = summary[index], base[index]
            separated = current[2] < reference[0] or reference[2] < current[0]
            above_noise = abs(differences[index]) > max(current[3], reference[3])
            if min(len(grouped[label]), len(grouped[base_label])) < 2:
                judgments.append("需重复取样")
            elif separated and above_noise:
                judgments.append("区间分开，超过批内极差")
            else:
                judgments.append("未通过批内极差判据")
        lines.append(markdown_row((label, *(f"{change:+.2f}%" for change in differences), *judgments)))
    return "\n".join(lines) + "\n"


def render_window_study(batch_dir, labels, base_label, samples):
    accepted = []
    for metrics_path in sorted(Path(batch_dir).glob("*/metrics.json")):
        directory = metrics_path.parent
        label = json.loads((directory / "metadata.json").read_text())["label"]
        if labels and label not in labels:
            continue
        full = json.loads(metrics_path.read_text())
        elapsed = json.loads((directory / "resources.json").read_text())["elapsed_s"]
        overhead = max(0.0, elapsed - full["perf_end_s"])
        accepted.append((label, directory, full, overhead))

    lines = [
        markdown_row(("窗口", "二进制", "样本", "CPU 周期/仿真周期（百万）", "墙钟（秒）", "指令极差", "CPU 周期变化",
                      "墙钟变化", f"每侧 {samples} 次（分钟）")),
        markdown_row(("---", "---", "---:", "---:", "---:", "---:", "---:", "---:", "---:")),
    ]
    for start, end in STUDY_WINDOWS:
        runs = defaultdict(list)
        for label, directory, full, overhead in accepted:
            if full["end_cycle"] < end:
                continue
            result = full if (full["start_cycle"], full["end_cycle"]) == (start, end) else measure(directory, start, end)
            runs[label].append((result, result["perf_end_s"] + overhead))
        if not runs:
            continue

        summary = {}
        for label, results in runs.items():
            metrics = [stats([result[metric] for result, _ in results]) for metric in METRICS]
            summary[label] = (*metrics, median(elapsed for _, elapsed in results))
        reference_label = base_label or next(iter(summary))
        base = summary.get(reference_label)
        for label, (cycles, instructions, wall, elapsed) in summary.items():
            deltas = ("—", "—", "—")
            if base and label != reference_label:
                deltas = (
                    f"{100 * (cycles[1] / base[0][1] - 1):+.2f}%",
                    f"{100 * (wall[1] / base[2][1] - 1):+.2f}%",
                    f"{samples * (elapsed + base[3]) / 60:.2f}",
                )
            lines.append(markdown_row((f"{start / 1000:g}k–{end / 1000:g}k", label, len(runs[label]),
                                       format_stats(cycles, 1e6), format_stats(wall, 1),
                                       f"{instructions[3]:.2f}%", *deltas)))
    lines += [
        "",
        "每格依次为最小值 / 中位数 / 最大值 / 极差占中位数。短窗由已验收的长跑日志重算。",
        "批次耗时按各侧到达窗口终点的中位数估算，含 cgroup 启动与退出，拷贝及校验另计。",
        "短窗的工作负载与整段有差别。用短窗分辨 3% 前，先在实际截断长度下做 A/A 复测。",
    ]
    return "\n".join(lines) + "\n"


def render_history(rounds, start, end):
    if not 0 < start < end:
        raise ValueError("expected 0 < start cycle < end cycle")
    cycle_event, instruction_event = EVENTS
    runs = [
        ("R23", "R23/attempt-1/run/candidate", EVENTS),
        ("R25", "R25/attempt-1/run/candidate", EVENTS),
        ("R26 R25 fetch", "R26/run/r25/fetch", (cycle_event,)),
        *[(f"R27 {variant}", f"R27/{variant}/run", EVENTS) for variant in
          ("baseline", "o2", "os", "no-align", "order-schedule", "order-profile")],
        *[(f"R29 {variant}", f"R29/{variant}/run/candidate", EVENTS) for variant in ("cost-16", "cost-64")],
        ("R30 core", "R30/attempt-1/run/core", EVENTS),
        ("R30 fetch", "R30/attempt-1/run/fetch", (cycle_event,)),
        ("R32", "R32/attempt-1/run/candidate", EVENTS),
        ("R16 GSIM", "R16/run/gsim", EVENTS),
        ("R16 前沿", "R16/run/frontier", EVENTS),
    ]
    lines = [
        f"从原始计数复算 {start:,}–{end:,} 仿真周期。",
        "",
        markdown_row(("归档运行", "CPU 周期/仿真周期（百万）", "指令/仿真周期（百万）", "墙钟（秒）", "原始目录")),
        markdown_row(("---", "---:", "---:", "---:", "---")),
    ]
    scale = (end - start) * 1e6
    for label, relative, events in runs:
        directory = rounds / relative
        start_s, end_s, _, _ = progress_times(directory, start, end)
        counts, _ = stat_window(directory / "perf-stat.csv", start_s, end_s, events)
        instructions = f"{counts[instruction_event] / scale:.3f}" if instruction_event in counts else "未采集"
        lines.append(markdown_row((label, f"{counts[cycle_event] / scale:.3f}", instructions,
                                   f"{end_s - start_s:.3f}", f"`{relative}`")))
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    sample = commands.add_parser("sample")
    sample.add_argument("directory", type=Path)
    sample.add_argument("--start", type=int, default=8000)
    sample.add_argument("--end", type=int, default=20000)
    summary = commands.add_parser("summary")
    summary.add_argument("directory", type=Path)
    summary.add_argument("--base")
    window_study = commands.add_parser("window-study")
    window_study.add_argument("directory", type=Path)
    window_study.add_argument("--base")
    window_study.add_argument("--labels", nargs="+", default=())
    window_study.add_argument("--samples", type=int, default=5)
    history = commands.add_parser("history")
    history.add_argument("directory", type=Path)
    history.add_argument("--start", type=int, default=8000)
    history.add_argument("--end", type=int, default=20000)
    args = parser.parse_args()
    if args.action == "sample":
        print(json.dumps(measure(args.directory, args.start, args.end), indent=2))
    elif args.action == "window-study":
        if args.samples < 1:
            parser.error("--samples must be positive")
        print(render_window_study(args.directory, args.labels, args.base, args.samples), end="")
    elif args.action == "history":
        print(render_history(args.directory, args.start, args.end), end="")
    else:
        print(render_summary(args.directory, args.base), end="")


if __name__ == "__main__":
    main()
