"""Project CoreMark supernode executions onto aligned FIRRTL Nodes."""

import argparse
from bisect import bisect_left
from collections import Counter
import csv
import gzip
from heapq import nlargest
import json
from math import ceil
from pathlib import Path
import re

from coremark_trace import compare_uart, first_mismatch, read_run


STEPS = 50101
GUEST_CYCLES = 50001
STARTUP_STEPS = 101
WORKLOAD_STEPS = STEPS - STARTUP_STEPS
LIMITS = (0, 1, 10, 100, 1000, 10000, WORKLOAD_STEPS - 1, WORKLOAD_STEPS)
BINS = ("0", "1", "2–10", "11–100", "101–1,000", "1,001–10,000",
        "10,001–49,999", "50,000")


def verify_trace(log, baseline, endpoint):
    current, traces = read_run(log, GUEST_CYCLES)
    accepted, expected = read_run(baseline, GUEST_CYCLES)
    fields = ("instructions", "cycles", "guest_cycles", "pc")
    if tuple(current[key] for key in fields) != endpoint:
        raise ValueError(f"{log}: unexpected model endpoint")
    if (len(traces) != 72349 or first_mismatch(expected, traces, lambda row: row) is not None
            or len(current["uart"]["events"]) != 35
            or compare_uart(accepted["uart"], current["uart"]) != {
                "text_matches": True, "first_observation_difference": None
            }):
        raise ValueError(f"{log}: instrumented CoreMark commit or UART trace differs from F47")
    return current


def read_groups(path):
    groups = []
    with path.open() as stream:
        for row in csv.DictReader(stream, delimiter="\t"):
            if int(row["ordinal"]) != len(groups):
                raise ValueError(f"{path}: missing or out-of-order runtime ordinal")
            count = int(row["member_count"])
            if count < 0:
                raise ValueError(f"{path}: negative member count")
            groups.append((int(row["supernode_id"]), count, row["kind"]))
    if len({group[0] for group in groups}) != len(groups):
        raise ValueError(f"{path}: repeated static supernode ID")
    return groups


def read_grh_counters(path, count, steps):
    with path.open() as stream:
        values = {}
        for row in csv.DictReader(stream, delimiter="\t"):
            if row["phase"] != "Compute":
                raise ValueError(f"{path}: unexpected {row['phase']} counter")
            ordinal = int(row["supernode_id"])
            fires = int(row["fires"])
            if ordinal in values or not 0 <= ordinal < count or not 0 < fires <= steps:
                raise ValueError(f"{path}: invalid count at ordinal {ordinal}")
            values[ordinal] = fires
    if not values:
        raise ValueError(f"{path}: incomplete count table")
    # The GrhSIM profiler writes only the nonzero Compute counters.
    return [values.get(ordinal, 0) for ordinal in range(count)]


def read_gsim_windows(path, count):
    full, startup = [], []
    with path.open() as stream:
        for ordinal, row in enumerate(csv.DictReader(stream, delimiter="\t")):
            total = int(row["executions"])
            start = int(row["startup_executions"])
            workload = int(row["workload_executions"])
            if (int(row["supernode_id"]) != ordinal or not 0 <= start <= STARTUP_STEPS
                    or not 0 <= workload <= WORKLOAD_STEPS or total != start + workload):
                raise ValueError(f"{path}: invalid counts at supernode {ordinal}")
            full.append(total)
            startup.append(start)
    if len(full) != count:
        raise ValueError(f"{path}: expected {count} supernode counters")
    return full, startup


def grh_step_count(log, count, steps):
    line = next((line for line in log.read_text().splitlines()
                 if "[EMU_PHASE_TIMING] model_step_count=" in line), "")
    counters = {key: int(value) for key, value in re.findall(r"(\w+)=(\d+)", line)}
    step_keys = ("model_step_count", "eval_count", "total_round_count")
    if any(counters.get(key) != steps for key in step_keys):
        raise ValueError(f"{log}: expected {steps} model steps, evals, and Compute rounds")
    if counters.get("compute_batch_exec_count") != count:
        raise ValueError(f"{log}: per-supernode counts do not sum to the reported Compute executions")
    return counters


def quantiles(hist):
    if not hist:
        return {}
    ordered = sorted(hist.items())
    size = hist.total()
    out = {}
    for percentile in (10, 25, 50, 75, 90, 95, 99, 100):
        target = ceil(size * percentile / 100)
        for value, count in ordered:
            target -= count
            if target <= 0:
                out[f"p{percentile}"] = value
                break
    return out


def write_groups(path, groups, full, fires):
    with path.open("w") as stream:
        writer = csv.writer(stream, delimiter="\t", lineterminator="\n")
        writer.writerow(("ordinal", "supernode_id", "listed_members", "kind",
                         "fires_including_startup", "startup_fires", "fires"))
        for ordinal, ((group, members, kind), total, count) in enumerate(zip(groups, full, fires, strict=True)):
            writer.writerow((ordinal, group, members, kind, total, total - count, count))
    return {
        "groups": len(groups),
        "active_groups": sum(bool(count) for count in fires),
        "executions": sum(fires),
        "executions_per_step": sum(fires) / WORKLOAD_STEPS,
        "executions_including_startup": sum(full),
        "executions_in_startup": sum(full) - sum(fires),
    }


def direction_summary(deltas):
    return {
        "equal_fires": deltas[0],
        "grh_more": sum(count for delta, count in deltas.items() if delta > 0),
        "gsim_more": sum(count for delta, count in deltas.items() if delta < 0),
    }


def compare_nodes(mapping, out, grh_groups, gsim_groups, grh_counts, gsim_counts, grh_full, gsim_full):
    pair_hist = Counter()
    kinds = Counter()
    deltas = Counter()
    active_deltas = Counter()
    grh_hist = Counter()
    gsim_hist = Counter()
    full_deltas = Counter()
    full_grh_sum = full_gsim_sum = 0
    groups_by_delta = Counter()
    representatives = {}
    with gzip.open(mapping, "rt", encoding="utf-8", newline="") as src, \
            gzip.open(out / "node-activations.tsv.gz", "wt", encoding="utf-8", compresslevel=3) as dest:
        reader = csv.DictReader(src, delimiter="\t")
        writer = csv.writer(dest, delimiter="\t", lineterminator="\n")
        writer.writerow([*reader.fieldnames, "grh_fires", "gsim_fires", "grh_minus_gsim",
                         "grh_fires_including_startup", "gsim_fires_including_startup"])
        for row in reader:
            grh = int(row["grh_supernode_ordinal"])
            gsim = int(row["gsim_supernode_ordinal"])
            if (not 0 <= grh < len(grh_groups) or not 0 <= gsim < len(gsim_groups)
                    or grh_groups[grh][0] != int(row["grh_supernode_id"])
                    or gsim_groups[gsim][0] != int(row["gsim_supernode_id"])):
                raise ValueError(f"{mapping}: ordinal and partition group disagree for {row['name']}")
            a, b = grh_counts[grh], gsim_counts[gsim]
            delta = a - b
            writer.writerow([*row.values(), a, b, delta, grh_full[grh], gsim_full[gsim]])
            kinds[row["match_kind"]] += 1
            if row["match_kind"] != "unique_name":
                continue
            full_grh_sum += grh_full[grh]
            full_gsim_sum += gsim_full[gsim]
            full_deltas[grh_full[grh] - gsim_full[gsim]] += 1
            pair_hist[bisect_left(LIMITS, a), bisect_left(LIMITS, b)] += 1
            grh_hist[a] += 1
            gsim_hist[b] += 1
            deltas[delta] += 1
            if a or b:
                active_deltas[delta] += 1
            if delta:
                key = grh, gsim
                groups_by_delta[key] += 1
                representatives.setdefault(key, row["name"])
    with (out / "distribution.tsv").open("w") as stream:
        print("grh_fires\tgsim_fires\tnodes", file=stream)
        for i, grh_bin in enumerate(BINS):
            for j, gsim_bin in enumerate(BINS):
                print(grh_bin, gsim_bin, pair_hist[i, j], sep="\t", file=stream)
    with (out / "largest-differences.tsv").open("w") as stream:
        print("side\tgrh_ordinal\tgsim_ordinal\tgrh_fires\tgsim_fires\taligned_nodes\t"
              "absolute_delta_sum\texample_node", file=stream)
        for label, sign in (("grh", 1), ("gsim", -1)):
            entries = ((sign * (grh_counts[a] - gsim_counts[b]) * count, a, b, count)
                       for (a, b), count in groups_by_delta.items()
                       if sign * (grh_counts[a] - gsim_counts[b]) > 0)
            for weight, a, b, count in nlargest(100, entries):
                print(label, a, b, grh_counts[a], gsim_counts[b], count, weight, representatives[a, b],
                      sep="\t", file=stream)
    return {
        "mapped_nodes": dict(kinds),
        "unique_name_nodes": deltas.total(),
        "both_zero": pair_hist[0, 0],
        "grh_only_active": sum(pair_hist[i, 0] for i in range(1, len(BINS))),
        "gsim_only_active": sum(pair_hist[0, i] for i in range(1, len(BINS))),
        **direction_summary(deltas),
        "fires_sum": {
            "grh": sum(value * count for value, count in grh_hist.items()),
            "gsim": sum(value * count for value, count in gsim_hist.items()),
        },
        "marginals": {
            "grh": {label: sum(pair_hist[i, j] for j in range(len(BINS))) for i, label in enumerate(BINS)},
            "gsim": {label: sum(pair_hist[j, i] for j in range(len(BINS))) for i, label in enumerate(BINS)},
        },
        "fires_quantiles": {"grh": quantiles(grh_hist), "gsim": quantiles(gsim_hist)},
        "delta_quantiles_for_active_nodes": quantiles(active_deltas),
        "absolute_delta_sum": sum(abs(delta) * count for delta, count in deltas.items()),
        "including_startup": {
            **direction_summary(full_deltas),
            "fires_sum": {"grh": full_grh_sum, "gsim": full_gsim_sum},
        },
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("mapping", "output", "grh-groups", "gsim-groups", "grh-fires", "gsim-windows",
                 "grh-log", "grh-startup-fires", "grh-startup-log", "gsim-log", "correctness"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    expected = json.loads(args.correctness.read_text())
    grh_trace = verify_trace(args.grh_log, Path(expected["grh"]["log"]), tuple(expected["accepted_grh_endpoint"]))
    gsim_trace = verify_trace(args.gsim_log, Path(expected["gsim"]["log"]), tuple(expected["accepted_gsim_endpoint"]))
    grh_groups = read_groups(args.grh_groups)
    gsim_groups = read_groups(args.gsim_groups)
    grh_full = read_grh_counters(args.grh_fires, len(grh_groups), STEPS)
    grh_startup = read_grh_counters(args.grh_startup_fires, len(grh_groups), STARTUP_STEPS)
    gsim_full, gsim_startup = read_gsim_windows(args.gsim_windows, len(gsim_groups))
    grh_counters = grh_step_count(args.grh_log, sum(grh_full), STEPS)
    grh_step_count(args.grh_startup_log, sum(grh_startup), STARTUP_STEPS)
    grh_fires = [total - start for total, start in zip(grh_full, grh_startup, strict=True)]
    if any(not 0 <= count <= WORKLOAD_STEPS for count in grh_fires):
        raise ValueError("Invalid GRH workload count after subtracting startup")
    gsim_fires = [total - start for total, start in zip(gsim_full, gsim_startup, strict=True)]
    grh = write_groups(args.output / "grh-supernodes.tsv", grh_groups, grh_full, grh_fires)
    gsim = write_groups(args.output / "gsim-supernodes.tsv", gsim_groups, gsim_full, gsim_fires)
    report = {
        "guest_cycles": GUEST_CYCLES,
        "model_steps_including_reset": STEPS,
        "startup_model_steps": STARTUP_STEPS,
        "compared_model_steps": WORKLOAD_STEPS,
        "window": "Full run minus the -C 0 run. Each run includes one exit statistics step at its own endpoint.",
        "correctness": {"grh": grh_trace, "gsim": gsim_trace},
        "grh_runtime_counters": grh_counters,
        "supernodes": {"grh": grh, "gsim": gsim},
        "aligned": compare_nodes(args.mapping, args.output, grh_groups, gsim_groups,
                                 grh_fires, gsim_fires, grh_full, gsim_full),
        "inputs": {name: str(value.resolve()) for name, value in vars(args).items() if name != "output"},
    }
    (args.output / "summary.json").write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    main()
