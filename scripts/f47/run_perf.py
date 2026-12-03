"""Collect paired perf stat runs for the retained F46 R13 and F43 simulators."""

import argparse
import json
import os
from pathlib import Path
import re
import shlex
import statistics
import subprocess

from benchmark_grhsim_ir import digest
from grhsim_native_work_compare import endpoint_fields, parse_perf_stat


CYCLES = 50000
EXPECTED = {
    "gsim": (73584, 49998, 50001, "0x8000131e"),
    "grh": (73583, 49997, 50001, "0x8000131c"),
}
EVENT_GROUPS = {
    "base": ("cycles:u", "instructions:u", "branches:u", "branch-misses:u"),
    "frontend": ("cycles:u", "instructions:u", "de_no_dispatch_per_slot.no_ops_from_frontend:u"),
    "icache": ("cycles:u", "instructions:u", "ic_cache_fill_l2:u", "ic_cache_fill_sys:u"),
}
ORDER = ("gsim", "grh", "grh", "gsim")


def save(path, value):
    path.write_text(json.dumps(value, indent=2) + "\n")


def environment():
    clean = ("CPUPROFILE", "CPUPROFILE_FREQUENCY", "LD_PRELOAD", "MAKEFLAGS", "MFLAGS", "MAKEOVERRIDES")
    env = {key: value for key, value in os.environ.items() if key not in clean}
    env.update(WOLF_ENV_SOURCED="1", EMU_RUNTIME_PROFILE="0", EMU_PHASE_TIMING="0", LC_ALL="C")
    return env


def command_for(args, run, design, group, prefix=None, *, launch_prefix=(), events=None):
    build = args.gsim.parent if design == "gsim" else args.grh.parents[2]
    target = "run_xs_gsim_emu" if design == "gsim" else "run_xs_firrtl_grhsim_emu"
    build_variable = "XS_GSIM_BUILD" if design == "gsim" else "XS_FIRRTL_BUILD"
    if prefix is None:
        if events is None:
            events = EVENT_GROUPS[group]
        prefix = [
            "timeout", "--signal=KILL", "300s", "/usr/bin/time", "-f", "wall=%e,exit=%x,rss_kib=%M",
            "-o", str(run / "emu.time"), "taskset", "-c", str(args.cpu), "perf", "stat", "-x,",
            "-e", ",".join(events), "-o", str(run / "perf.csv"), "--", *launch_prefix,
            "stdbuf", "-oL", "-eL",
        ]
    return [
        "make", "--no-print-directory", target, f"{build_variable}={build}",
        f"XS_RTL_BUILD={args.rtl}", f"XS_LOG_DIR={run / 'logs'}", f"RUN_ID={run.name}",
        f"XS_SIM_MAX_CYCLE={CYCLES}", f"XS_EMU_CPU={args.cpu}",
        f"XS_EMU_PREFIX={shlex.join(prefix)}", "XS_NUM_CORES=1", "XS_EMU_THREADS=0", "EMU_THREADS=0",
        "XS_LOG_BEGIN=0", "XS_LOG_END=0", "XS_COMMIT_TRACE=0", "XS_RAM_TRACE=0",
        "XS_WAVEFORM=0", "XS_WAVEFORM_PATH=", "XS_PROGRESS_EVERY_CYCLES=0",
        "PGO_WORKLOAD=", "PGO_CFLAGS=", "PGO_LDFLAGS=", "PGO_BOLT=0",
    ]


def read_run_endpoint(log, *, ignore_perf_lines=False):
    text = log.read_text(errors="replace")
    if "Difftest enabled" not in text or "The reference model is" not in text:
        raise ValueError(f"{log}: missing active NEMU difftest")
    if not re.search(rf"cycles={CYCLES} max_cycles={CYCLES}|max cycles:\s*{CYCLES}\b", text):
        raise ValueError(f"{log}: missing CoreMark 50k cycle limit")
    if ignore_perf_lines:
        text = "\n".join(line for line in text.splitlines() if not line.startswith("[PERF ]"))
    return endpoint_fields(text, require_difftest=True)


def running_percent(perf_text, events):
    values = {}
    for line in perf_text.splitlines():
        fields = line.split(",")
        if len(fields) >= 5 and fields[2].strip() in events:
            values[fields[2].strip()] = float(fields[4].strip().replace("%", ""))
    if set(values) != set(events):
        raise ValueError("perf stat CSV does not contain every requested event")
    return values


def read_run_counts(path, events):
    csv_text = path.read_text()
    counts = parse_perf_stat(csv_text, events)
    running = running_percent(csv_text, events)
    if any(percent != 100.0 for percent in running.values()):
        raise ValueError(f"{path}: multiplexed or incomplete counter run {running}")
    if any(value < 0 for value in counts.values()):
        raise ValueError(f"{path}: negative perf count")
    return counts, running


def run_one(args, ordinal, design, group, label=None, *, launch_prefix=(), events=None, launch=None,
            expected_endpoint=None):
    run_name = f"{ordinal}-{label or design}"
    run = args.output / group / run_name
    run.mkdir(parents=True)
    if events is None:
        events = EVENT_GROUPS[group]
    command = command_for(args, run, design, group, launch_prefix=launch_prefix, events=events)
    (run / "command.txt").write_text(shlex.join(command) + "\n")
    log = run / "make.log"
    print(f"START {group}/{run_name}", flush=True)
    with log.open("w") as output:
        subprocess.run(command, cwd=args.root, env=environment(), stdout=output,
                       stderr=subprocess.STDOUT, check=True)
    *endpoint, host_s = read_run_endpoint(log, ignore_perf_lines=expected_endpoint is not None)
    expected = EXPECTED[design] if expected_endpoint is None else expected_endpoint
    if tuple(endpoint) != expected:
        raise ValueError(f"{log}: endpoint {endpoint} differs from accepted {expected}")
    counts, running = read_run_counts(run / "perf.csv", events)
    timing = re.fullmatch(r"wall=([\d.]+),exit=0,rss_kib=(\d+)\n", (run / "emu.time").read_text())
    if timing is None:
        raise ValueError(f"{run}: malformed runtime")
    result = {
        "design": design,
        "group": group,
        "endpoint": endpoint,
        "host_s": host_s,
        "wall_s": float(timing[1]),
        "rss_kib": int(timing[2]),
        "counts": counts,
        "running_percent": running,
    }
    if launch is not None:
        result["launch"] = launch
    save(run / "result.json", result)
    print(f"DONE {group}/{run_name} wall={result['wall_s']:.3f}s", flush=True)
    return result


def summarize_group(results, events):
    sides = {}
    for design in ("grh", "gsim"):
        rows = [row for row in results if row["design"] == design]
        means = {event: statistics.mean(row["counts"][event] for row in rows) for event in events}
        sides[design] = {
            "runs": len(rows),
            "wall_s_mean": statistics.mean(row["wall_s"] for row in rows),
            "host_s_mean": statistics.mean(row["host_s"] for row in rows),
            "counts_mean": means,
            "counts_spread_ratio": {
                event: ((max(row["counts"][event] for row in rows)
                         - min(row["counts"][event] for row in rows)) / means[event])
                for event in events
            },
        }
    grh, gsim = sides["grh"], sides["gsim"]
    ratios = {event: grh["counts_mean"][event] / gsim["counts_mean"][event] for event in events}
    ratios["wall_s"] = grh["wall_s_mean"] / gsim["wall_s_mean"]
    ratios["host_s"] = grh["host_s_mean"] / gsim["host_s_mean"]
    normalized = {}
    if "instructions:u" in events:
        ratios["cpi_grh"] = grh["counts_mean"]["cycles:u"] / grh["counts_mean"]["instructions:u"]
        ratios["cpi_gsim"] = gsim["counts_mean"]["cycles:u"] / gsim["counts_mean"]["instructions:u"]
        ratios["cpi"] = ratios["cpi_grh"] / ratios["cpi_gsim"]
        for design, side in sides.items():
            instruction_count = side["counts_mean"]["instructions:u"]
            normalized[design] = {
                event: side["counts_mean"][event] / instruction_count
                for event in events if event not in ("cycles:u", "instructions:u")
            }
            normalized[design]["cycles_per_instruction"] = (
                side["counts_mean"]["cycles:u"] / instruction_count
            )
    if "branches:u" in events:
        ratios["branch_miss_rate_grh"] = (grh["counts_mean"]["branch-misses:u"]
                                            / grh["counts_mean"]["branches:u"])
        ratios["branch_miss_rate_gsim"] = (gsim["counts_mean"]["branch-misses:u"]
                                             / gsim["counts_mean"]["branches:u"])
        normalized["grh"]["branch_miss_rate"] = ratios["branch_miss_rate_grh"]
        normalized["gsim"]["branch_miss_rate"] = ratios["branch_miss_rate_gsim"]
    normalized_ratios = {
        metric: normalized["grh"][metric] / normalized["gsim"][metric]
        for metric in normalized["grh"]
    }
    return {"sides": sides, "normalized_per_instruction": normalized,
            "normalized_grh_over_gsim": normalized_ratios, "grh_over_gsim": ratios}


def summarize_existing(output):
    summaries = {}
    for group, events in EVENT_GROUPS.items():
        results_path = output / group / "results.json"
        rows = json.loads(results_path.read_text())
        summary = summarize_group(rows, events)
        save(output / group / "summary.json", summary)
        summaries[group] = summary
    save(output / "summary.json", summaries)
    print(json.dumps(summaries, indent=2))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--grh", type=Path, required=True)
    parser.add_argument("--gsim", type=Path, required=True)
    parser.add_argument("--rtl", type=Path, required=True)
    parser.add_argument("--cpu", type=int, required=True)
    parser.add_argument("--summarize-only", action="store_true")
    args = parser.parse_args()
    args.root = args.root.resolve()
    args.output = args.output.resolve()
    args.grh = args.grh.resolve()
    args.gsim = args.gsim.resolve()
    args.rtl = args.rtl.resolve()
    if args.summarize_only:
        summarize_existing(args.output)
        return
    if args.cpu not in os.sched_getaffinity(0):
        parser.error(f"CPU {args.cpu} is not available in this process affinity")

    binaries = {"grh": args.grh, "gsim": args.gsim}
    if any(not path.is_file() or not os.access(path, os.X_OK) for path in binaries.values()):
        parser.error("expected executable GRH and GSIM simulator paths")
    comparison = args.output.parent / "correctness/comparison.json"
    if not comparison.is_file():
        parser.error(f"missing validated F47 correctness record {comparison}")
    correctness = json.loads(comparison.read_text())
    if correctness["accepted_gsim_endpoint"] != list(EXPECTED["gsim"]):
        parser.error("F47 correctness record does not contain the accepted GSIM endpoint")
    if correctness["accepted_grh_endpoint"] != list(EXPECTED["grh"]):
        parser.error("F47 correctness record does not contain the accepted GRH endpoint")

    input_paths = [
        *binaries.values(),
        args.root / "testcase/xiangshan/ready-to-run/coremark-2-iteration.bin",
        args.root / "testcase/xiangshan/ready-to-run/riscv64-nemu-interpreter-so",
        args.root / "build/xs/rtl/rtl/SimTop.fir",
        args.root / "ptmp/firrtl-ingest/F46/r13/benchmark/model/generation-identity.json",
        args.root / "ptmp/firrtl-ingest/F46/r13/benchmark/compiler-fingerprints.json",
        args.root / "ptmp/firrtl-ingest/F43/commit-share/build.log",
        args.root / "ptmp/firrtl-ingest/F43/commit-share/gsim-lines/compile-resources.log",
        args.root / "ptmp/firrtl-ingest/F43/commit-share/gsim-lines/compile.log",
        comparison,
    ]
    inputs = {str(path.resolve()): digest(path) for path in input_paths}
    git_revisions = {
        "wolvrix_playground": subprocess.check_output(
            ["git", "-C", str(args.root), "rev-parse", "HEAD"], text=True).strip(),
        "xiangshan": subprocess.check_output(
            ["git", "-C", str(args.root / "testcase/xiangshan"), "rev-parse", "HEAD"],
            text=True).strip(),
        "reference_gsim": subprocess.check_output(
            ["git", "-C", str(args.root / "reference/gsim"), "rev-parse", "HEAD"],
            text=True).strip(),
    }
    args.output.mkdir(parents=True, exist_ok=True)
    registration = {
        "cpu": args.cpu,
        "cpu_model": "AMD Ryzen 9 7950X3D",
        "guest_cycle_limit": CYCLES,
        "order_per_event_group": ORDER,
        "event_groups": {name: list(events) for name, events in EVENT_GROUPS.items()},
        "accepted_endpoints": {name: list(endpoint) for name, endpoint in EXPECTED.items()},
        "sha256": inputs,
        "git_revisions_at_measurement": git_revisions,
        "binary_builds": {
            "grh": "F46 R13 retained build, generated from the R13 capacity-15 model",
            "gsim": "F43 retained GSIM build, generated model reused from F39 capacity-15 output",
        },
        "correctness_record": str(comparison),
    }
    save(args.output / "registration.json", registration)
    all_results = {}
    for group, events in EVENT_GROUPS.items():
        rows = []
        for ordinal, design in enumerate(ORDER, start=1):
            row = run_one(args, ordinal, design, group)
            rows.append(row)
            save(args.output / f"{group}/results.json", rows)
        all_results[group] = summarize_group(rows, events)
        save(args.output / f"{group}/summary.json", all_results[group])
    if any(digest(Path(path)) != checksum for path, checksum in inputs.items()):
        raise ValueError("simulator binary, input, generated model, or correctness evidence changed during measurement")
    save(args.output / "summary.json", all_results)
    print(json.dumps(all_results, indent=2))


if __name__ == "__main__":
    main()
