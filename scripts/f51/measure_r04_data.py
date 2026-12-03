"""Summarize F51 R04 load-source IBS samples, data PMU counts, and cycle samples."""

import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path
import re
import subprocess

from measure_r04_run import stat_rows


SIDES = ("complete", "single-clock", "gsim", "gate")
SAMPLE = re.compile(r"PERF_RECORD_SAMPLE\(IP, 0x([0-9a-f]+)\):")
COPY_ROUTINE = re.compile(r"^(?:__\w*?)?(memset|memmove)(?:$|[_@.])")
SOURCE = {
    1: "local_l3_or_peer_l1_l2_in_same_ccx",
    2: "near_ccx_cache",
    3: "dram",
    5: "far_ccx_cache",
    6: "persistent_memory",
    7: "io",
    8: "extension_memory",
    12: "peer_agent_memory",
}
BEYOND_LOCAL_CCX = tuple(name for code, name in SOURCE.items() if code != 1)
LOAD = 1 << 0
STORE = 1 << 1
L1_MISS = 1 << 7
UNCACHEABLE = 1 << 14
L2_MISS = 1 << 20
SOFTWARE_PREFETCH = 1 << 21


def perf_lines(command):
    with subprocess.Popen(command, stdout=subprocess.PIPE, text=True, errors="replace") as process:
        yield from process.stdout
        if process.wait():
            raise subprocess.CalledProcessError(process.returncode, command)


def amd_loads(data):
    counts = Counter(throttle_records=0, unthrottle_records=0, lost_record_notifications=0)
    sources = Counter()
    latency = defaultdict(Counter)
    data2 = None
    data3 = None
    for line in perf_lines(["perf", "report", "-D", "-i", str(data)]):
        if line.startswith("ibs_op_data2:"):
            data2 = int(line.split()[1], 16)
        elif line.startswith("ibs_op_data3:"):
            data3 = int(line.split()[1], 16)
        elif "PERF_RECORD_THROTTLE" in line:
            counts["throttle_records"] += 1
        elif "PERF_RECORD_UNTHROTTLE" in line:
            counts["unthrottle_records"] += 1
        elif "PERF_RECORD_LOST" in line:
            counts["lost_record_notifications"] += 1
        elif match := SAMPLE.search(line):
            if data3 is not None:
                counts["raw_op_samples"] += 1
                if int(match[1], 16) & 7 == 2:
                    counts["user_op_samples"] += 1
                    counts["user_store_samples"] += bool(data3 & STORE)
                    counts["user_load_samples"] += bool(data3 & LOAD)
                    if data3 & LOAD and not data3 & (UNCACHEABLE | SOFTWARE_PREFETCH):
                        counts["cacheable_demand_load_samples"] += 1
                        if data3 & L1_MISS:
                            counts["l1_miss_samples"] += 1
                            wait = (data3 >> 32) & 0xffff
                            latency["l1_miss"][wait] += 1
                            if data3 & L2_MISS:
                                counts["l2_miss_samples"] += 1
                                code = 0 if data2 is None else (data2 & 7) | ((data2 >> 3) & 0x18)
                                source = SOURCE.get(code, "unknown")
                                sources[source] += 1
                                latency[source][wait] += 1
                                latency["l2_miss"][wait] += 1
            data2 = data3 = None

    loads = counts["cacheable_demand_load_samples"]
    beyond = sum(sources[source] for source in BEYOND_LOCAL_CCX)
    return {
        "data": str(data),
        "counts": counts,
        "l2_miss_sources": sources,
        "identified_beyond_local_ccx_loads": beyond,
        "dram_fraction_of_cacheable_demand_loads": sources["dram"] / loads if loads else None,
        "dram_fraction_of_l2_miss_loads": sources["dram"] / counts["l2_miss_samples"]
            if counts["l2_miss_samples"] else None,
        "l1_miss_fraction_of_cacheable_demand_loads": counts["l1_miss_samples"] / loads if loads else None,
        "l2_miss_fraction_of_cacheable_demand_loads": counts["l2_miss_samples"] / loads if loads else None,
        "beyond_local_ccx_fraction_of_cacheable_demand_loads": beyond / loads if loads else None,
        "latency_cycles": {name: latency_summary(hist) for name, hist in latency.items()},
    }


def latency_summary(histogram):
    total = sum(histogram.values())
    quantiles = {}
    cumulative = 0
    for value, count in sorted(histogram.items()):
        cumulative += count
        for percentile in (50, 90, 99):
            if cumulative * 100 >= total * percentile:
                quantiles.setdefault(f"p{percentile}", value)
    return {
        "n": total,
        "mean": sum(value * count for value, count in histogram.items()) / total,
        **quantiles,
        "histogram": dict(sorted(histogram.items())),
    }


def copy_cycles(data):
    weights = Counter()
    samples = Counter()
    symbols = Counter()
    for line in perf_lines(["perf", "script", "-i", str(data), "-F", "misc,period,event,ip,sym,dso"]):
        fields = line.split(maxsplit=5)
        if len(fields) != 6 or fields[0] != "U" or not fields[2].startswith(("cycles/", "cycles:")):
            continue
        _, raw_period, _, _, symbol, _ = fields
        period = int(raw_period)
        weights["total"] += period
        samples["total"] += 1
        if not symbol.endswith("@plt") and (match := COPY_ROUTINE.match(symbol)):
            routine = match[1]
            weights[routine] += period
            samples[routine] += 1
            symbols[symbol] += period
    return {
        "data": str(data),
        "counts": samples,
        "weights": weights,
        "symbol_weights": dict(symbols.most_common()),
        "shares": {name: weights[name] / weights["total"] if weights["total"] else None
                   for name in ("memset", "memmove")},
    }


def count(rows, name):
    row = rows.get(name)
    if row and row["running_percent"] == 100.0:
        return row["count"]
    return None


def multiply(left, right):
    return left * right if left is not None and right is not None else None


def completed_stat(path):
    return stat_rows(path) if path.with_name("run.json").is_file() else {}


def summarize_side(path):
    quiet = path / "sample-quiet" / "perf.data"
    raw = path / "sample" / "perf.data"
    if quiet.is_file() and quiet.with_name("run.json").is_file():
        before = json.loads(raw.with_name("run.json").read_text())
        after = json.loads(quiet.with_name("run.json").read_text())
        if any(before[key] != after[key] for key in ("sha256", "cpu", "endpoint")):
            raise ValueError(f"{quiet}: repeat identity differs from {raw}")
        raw = quiet
    sample_complete = raw.is_file() and raw.with_name("run.json").is_file()
    ibs = amd_loads(raw) if sample_complete else {}
    if ibs.get("counts", {}).get("lost_record_notifications"):
        raise ValueError(f"{raw}: perf reported lost records")
    cycle_samples = copy_cycles(raw) if sample_complete else {}
    frontend_path = path / "frontend" / "perf.csv"
    backend_path = path / "backend" / "perf.csv"
    counts_path = path / "data-stat" / "perf.csv"
    extra_path = path / "data-extra" / "perf.csv"
    backend = completed_stat(backend_path)
    data_pmu = completed_stat(counts_path)
    extra = completed_stat(extra_path)
    cycles = count(completed_stat(frontend_path), "cycles:u")
    loads = count(data_pmu, "ls_dispatch.ld_dispatch:u")
    dram_io = count(data_pmu, "ls_dmnd_fills_from_sys.dram_io_all:u")
    dram = ibs.get("latency_cycles", {}).get("dram")
    estimated_load_ops = {
        level: multiply(loads, ibs.get(f"{level}_fraction_of_cacheable_demand_loads"))
        for level in ("l1_miss", "l2_miss", "beyond_local_ccx", "dram")
    }
    return {
        "ibs_op": ibs,
        "cycle_samples": cycle_samples,
        "cycle_scale_stat": str(frontend_path),
        "data_stat": {"path": str(counts_path), "events": data_pmu},
        "backend_stat": {"path": str(backend_path), "events": backend},
        "data_extra": {"path": str(extra_path), "events": extra},
        "derived": {
            "l1_demand_fills": count(data_pmu, "ls_dmnd_fills_from_sys.all:u"),
            "l1_fills_all_sources": count(extra, "ls_any_fills_from_sys.all:u"),
            "l1_demand_fills_from_local_l2": count(extra, "ls_dmnd_fills_from_sys.local_l2:u"),
            "l1_demand_fills_from_other_local_ccx_cache": count(extra, "ls_dmnd_fills_from_sys.local_ccx:u"),
            "l2_dcache_request_misses": count(data_pmu, "l2_cache_req_stat.ls_rd_blk_c:u"),
            "demand_dram_or_io_fills": dram_io,
            "demand_dram_or_io_fills_per_dispatched_load": dram_io / loads if dram_io is not None and loads else None,
            "non_forwardable_store_load_conflicts": count(backend, "ls_bad_status2.stli_other:u"),
            "store_load_forwarding_hits": count(extra, "ls_stlf:u"),
            "dispatched_loads_times_ibs_sample_fractions": estimated_load_ops,
            "dram_io_fills_times_mean_ibs_dram_load_latency": multiply(dram_io, dram["mean"] if dram else None),
            "user_cycles": cycles,
            "routine_cycle_estimates": {name: multiply(cycles, share)
                                        for name, share in cycle_samples.get("shares", {}).items()},
        },
    }


def in_billions(value):
    return f"{value / 1e9:.3f}" if value is not None else "待测"


def percentage(fraction):
    return f"{fraction:.3%}" if fraction is not None else "待测"


def question_table(models):
    rows = {
        "L1D 需求填充／全部填充（G）": [],
        "L2D 请求缺失（G）": [],
        "L3 缺失代理（IBS 超本 CCX 缺失／需求 load 样本，外推 G）": [],
        "DRAM load（IBS 样本数，占全部／L2 缺失需求 load，平均／P50／P90 周期）": [],
        "DRAM 或 MMIO 需求填充（G）": [],
        "store→load 不可转发冲突／转发命中（G）": [],
        "`memset`／`memmove` 周期份额（用户态叶符号）": [],
    }
    for model in models.values():
        derived = model["derived"]
        ibs = model["ibs_op"]
        loads = ibs.get("counts", {}).get("cacheable_demand_load_samples")
        beyond = ibs.get("identified_beyond_local_ccx_loads")
        beyond_estimate = derived["dispatched_loads_times_ibs_sample_fractions"]["beyond_local_ccx"]
        dram = ibs.get("latency_cycles", {}).get("dram")
        dram_percent = "／".join(percentage(ibs.get(f"dram_fraction_of_{denominator}_loads"))
                                  for denominator in ("cacheable_demand", "l2_miss"))
        shares = model["cycle_samples"].get("shares", {})
        values = (
            "／".join(in_billions(derived[name]) for name in ("l1_demand_fills", "l1_fills_all_sources")),
            in_billions(derived["l2_dcache_request_misses"]),
            f"{beyond:,}／{loads:,}，{in_billions(beyond_estimate)}" if loads else "待测",
            f"{dram['n']}，{dram_percent}，{dram['mean']:.0f}／{dram['p50']}／{dram['p90']}"
            if dram else dram_percent,
            in_billions(derived["demand_dram_or_io_fills"]),
            "／".join(in_billions(derived[name]) for name in
                     ("non_forwardable_store_load_conflicts", "store_load_forwarding_hits")),
            "／".join(percentage(shares.get(name)) for name in ("memset", "memmove")) if shares else "待测",
        )
        for key, value in zip(rows, values):
            rows[key].append(value)

    lines = [
        "## 3. 数据侧",
        "",
        "| 指标 | 完整前沿 | 单周期前沿 | GSIM | 事件门候选 |",
        "| --- | ---: | ---: | ---: | ---: |",
        *("| " + " | ".join((label, *values)) + " |" for label, values in rows.items()),
        "",
        "L1D 用 `ls_dmnd_fills_from_sys.all` 和 `ls_any_fills_from_sys.all` 计填充，"
        "L2D 用 `l2_cache_req_stat.ls_rd_blk_c` 计请求缺失。"
        "本机未暴露 `amd_l3` PMU。L3 用 IBS 可识别的超本 CCX load 作代理，"
        "其样本比例乘 `ls_dispatch.ld_dispatch` 外推 load 次数。"
        "DRAM/MMIO 用 `ls_dmnd_fills_from_sys.dram_io_all`，存储转发用 `ls_bad_status2.stli_other` 和 `ls_stlf`。"
        "叶符号份额按 `cycles:u` 采样 period 加权，内联清零与复制未单独计入。"
        " [证据及原始路径](data-summary.json)",
    ]
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    summary = {
        "pmu_sysfs": sorted(path.name for path in Path("/sys/bus/event_source/devices").iterdir()),
        "methods": {
            "raw_decoder": "IBS OP_DATA2/3 per Linux v7.0 arch/x86/include/asm/amd/ibs.h and "
                           "arch/x86/events/amd/ibs.c, Zen4 extended source coding as exposed on Zen5",
            "ibs_scope": "User-mode IBS load ops with neither uncacheable nor software prefetch set. "
                         "Level-source counts require both L1 and L2 miss. Unknown sources stay separate. "
                         "Local CCX source can include peer L1/L2. Load-op estimates multiply each "
                         "sample fraction by dispatched loads and assume similar retired "
                         "and dispatched load mix. It is not a literal L3 lookup count.",
            "dram_exposure": "Demand DRAM-or-MMIO line fills times mean sampled demand DRAM-load "
                             "latency. Overlapping requests and different sampling/counting scopes apply.",
            "cycles": "Period-weighted user-mode leaf symbol samples, scaled to the frontend stat run user cycles. "
                      "Copy symbols exclude PLT stubs. Inlined clear/copy instructions lack a separate symbol.",
        },
        "models": {side: summarize_side(args.output / side) for side in SIDES},
    }
    destination = args.output / "data-summary.json"
    pending = destination.with_suffix(".pending")
    pending.write_text(json.dumps(summary, indent=2) + "\n")
    pending.replace(destination)
    (args.output / "data-report.md").write_text(question_table(summary["models"]))
    print(destination)


if __name__ == "__main__":
    main()
