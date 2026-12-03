"""Verify the frozen partition and measure each cumulative F47 emitter change."""

import argparse
from collections import defaultdict
import json
from pathlib import Path
import re
import shlex
import statistics
import subprocess
from types import SimpleNamespace

from run_perf import (EVENT_GROUPS, EXPECTED, command_for, digest, environment,
                      read_run_endpoint, run_one, save, summarize_group)


def read(path):
    return json.loads(path.read_text())


def binary(build):
    return build / "emu/grhsim-compile/emu"


def partition(reference, candidate, checkpoint, source_reference=None):
    registering = checkpoint.parent == candidate
    if reference == candidate and (not registering or source_reference in (None, candidate)):
        raise ValueError(f"{candidate}: registering a partition requires a separate source reference")

    control = reference / "model"
    trial = candidate / "model"
    keys = ("ordinal", "partition", "operation_symbols")
    trial_manifest = read(trial / "manifest.json")
    trial_groups = [tuple(row[key] for key in keys) for row in trial_manifest["compute_functions"]]
    stat_keys = ("compute_supernodes", "compute_data_dag_edges", "compute_dependency_dag_edges")
    trial_stats = read(trial / "activation-stats.json")
    stats = {key: trial_stats[key] for key in stat_keys}
    if reference != candidate:
        control_manifest = read(control / "manifest.json")
        reference_groups = [tuple(row[key] for key in keys) for row in control_manifest["compute_functions"]]
        if reference_groups != trial_groups:
            raise ValueError(f"{candidate}: ordered Compute members differ from {reference}")
        control_stats = read(control / "activation-stats.json")
        if stats != {key: control_stats[key] for key in stat_keys}:
            raise ValueError(f"{candidate}: Compute graph statistics differ from {reference}")
    identity = trial / "generation-identity.json"
    if registering:
        checkpoint_sha = digest(checkpoint)
        frozen_identity = read(identity)
        source_reference = source_reference or reference
        reference_identity = read(source_reference / "model/generation-identity.json")
        for key, original in reference_identity["inputs"].items():
            if key != "sources_manifest" and frozen_identity["inputs"][key]["sha256"] != original["sha256"]:
                raise ValueError(f"{candidate}: source {key} differs from {source_reference}")
        if reference != candidate and reference_identity["emit"] != frozen_identity["emit"]:
            raise ValueError(f"{candidate}: checkpoint generation used different emitter settings from {reference}")
    else:
        checkpoint_sha = read(identity)["inputs"]["checkpoint"]["sha256"]
        frozen = read(checkpoint.parent / "partition.json")
        if checkpoint_sha != frozen["checkpoint_sha256"]:
            raise ValueError(f"{candidate}: checkpoint differs from the frozen partition at {checkpoint.parent}")
    save(candidate / "partition.json", {
        **stats,
        "same_ordered_compute_members": True,
        "reference_manifest_sha256": digest(control / "manifest.json"),
        "candidate_manifest_sha256": digest(trial / "manifest.json"),
        "generation_identity_sha256": digest(identity),
        "checkpoint_sha256": checkpoint_sha,
    })
    if reference == candidate:
        print(f"Registered {len(trial_groups):,} ordered Compute memberships in {candidate}")
    else:
        print(f"Verified {len(trial_groups):,} ordered Compute memberships against {reference}")


def verify_correctness(evidence):
    report = read(evidence)
    if (report["accepted_grh_endpoint"] != list(EXPECTED["grh"])
            or not report["grh"]["difftest"]
            or report["grh"]["trace_events"] != 72349
            or len(report["grh"]["uart"]["events"]) != 35
            or any(value is not None for side in report["trace_differences"].values() for value in side.values())
            or not report["uart_comparison"]["text_matches"]
            or report["uart_comparison"]["first_observation_difference"] is not None):
        raise ValueError(f"{evidence}: missing accepted GRH trace")


def code_size(build):
    emu = binary(build)
    sections = subprocess.check_output(["size", "-A", str(emu)], text=True)
    text_bytes = int(re.search(r"^\.text\s+(\d+)", sections, re.MULTILINE)[1])
    manifest = read(build / "model/manifest.json")
    names = [row["name"] for row in manifest["functions"]]
    return {
        "text_bytes": text_bytes,
        "supernode_chunks": sum(re.fullmatch(r"sn_\d+_chunk\d+", name) is not None for name in names),
        "next_copy_functions": sum(re.fullmatch(r"copy_next_\d+", name) is not None for name in names),
    }


def symbol_category(symbol):
    if re.search(r"\bsn_\d+_chunk\d+", symbol):
        return "supernode_chunk"
    if re.search(r"\bsn_\d+", symbol):
        return "supernode"
    if re.search(r"\b(?:compute_active_batch_\d+|p_compute)(?:_chunk\d+)?\b", symbol):
        return "compute_dispatch"
    if re.search(r"\b(?:copy_next_\d+|p_commit)(?:_chunk\d+)?\b", symbol):
        return "commit"
    if "memcmp" in symbol or "memmove" in symbol or "memcpy" in symbol or "memset" in symbol:
        return "memcmp" if "memcmp" in symbol else re.search(r"mem(?:move|cpy|set)", symbol)[0]
    return "other"


COMMIT_EVENTS = (
    "cycles:u", "branch-misses:u", "ls_dmnd_fills_from_sys.all:u",
    "ls_dmnd_fills_from_sys.local_l2:u",
)


def profile(run_args, output, events=EVENT_GROUPS["base"], *,
            sample_fields="period,event,ip,sym", record_options=(), launch=None,
            expected_endpoint=EXPECTED["grh"]):
    output.mkdir(parents=True)
    perf_data = output / "perf.data"
    prefix = ["timeout", "--signal=KILL", "300s", "taskset", "-c", str(run_args.cpu),
              "perf", "record", *record_options, "-e", ",".join(events), "-F", "997", "-o", str(perf_data),
              "--", *(launch["prefix"] if launch else ()), "stdbuf", "-oL", "-eL"]
    command = command_for(run_args, output, "grh", "base", prefix)
    (output / "command.txt").write_text(shlex.join(command) + "\n")
    log = output / "make.log"
    with log.open("w") as stream:
        subprocess.run(command, cwd=run_args.root, env=environment(), stdout=stream,
                       stderr=subprocess.STDOUT, check=True)
    *endpoint, _ = read_run_endpoint(log)
    if tuple(endpoint) != expected_endpoint:
        raise ValueError(f"{log}: profile endpoint {endpoint} differs from {expected_endpoint}")
    samples = output / "samples.txt"
    with samples.open("w") as stream:
        subprocess.run(["perf", "script", "-i", str(perf_data), "-F", sample_fields],
                       env=environment(), stdout=stream, check=True)
    return summarize_profile(samples, events, launch=launch)


def summarize_profile(samples, events=EVENT_GROUPS["base"], output=None, *, launch=None):
    output = samples.parent if output is None else output
    output.mkdir(parents=True, exist_ok=True)
    totals = defaultdict(int)
    buckets = defaultdict(lambda: defaultdict(int))
    hotspots = defaultdict(lambda: defaultdict(int))
    supernodes = defaultdict(lambda: defaultdict(int))
    with samples.open() as stream:
        for line in stream:
            match = re.match(r"\s*(\d+)\s+(\S+):\s+\S+\s+(\S+)", line)
            if not match:
                continue
            weight, event, symbol = match.groups()
            weight = int(weight)
            totals[event] += weight
            buckets[symbol_category(symbol)][event] += weight
            if node := re.search(r"\bsn_(\d+)", symbol):
                supernodes[node[1]][event] += weight
                if node[1] in {"7955", "11859", "30308", "30310", "30312", "30314",
                                "39458", "56408", "59079", "62758"}:
                    hotspots[node[0]][event] += weight
    if set(totals) != set(events) or min(totals.values()) <= 0:
        raise ValueError(f"{samples}: missing sampled events")
    result = {"sample_weight": totals, "by_category": buckets, "by_hotspot": hotspots}
    if launch is not None:
        result["launch"] = launch
    save(output / "supernodes.json", {"launch": launch, "supernodes": supernodes} if launch else supernodes)
    save(output / "summary.json", result)
    return result


def summarize(rows, build):
    events = EVENT_GROUPS["base"]
    result = {field: statistics.mean(row[field] for row in rows) for field in ("wall_s", "host_s")}
    result.update({event: statistics.mean(row["counts"][event] for row in rows) for event in events})
    return {**result, **code_size(build)}


def percent_change(current, reference):
    return {key: 100 * (value / reference[key] - 1) for key, value in current.items() if reference[key] != 0}


def measure(args):
    builds = {"baseline": args.baseline, "previous": args.previous, "candidate": args.candidate}
    output = args.output or args.candidate / "paired"
    output.mkdir()
    paths = set()
    for build in builds.values():
        correctness = (args.baseline_correctness if build == args.baseline
                       else build / "correctness/comparison.json")
        verify_correctness(correctness)
        paths.update((binary(build), correctness, build / "model/generation-identity.json"))
        if build != args.baseline:
            paths.add(build / "partition.json")
    paths.update(args.root / "testcase/xiangshan/ready-to-run" / name for name in
                 ("coremark-2-iteration.bin", "riscv64-nemu-interpreter-so"))
    hashes = {str(path): digest(path) for path in sorted(paths)}
    if args.previous == args.baseline:
        order = ("baseline", "candidate", "candidate", "baseline")
    else:
        order = ("baseline", "previous", "candidate", "candidate", "previous", "baseline")
    save(output / "registration.json", {"cpu": args.cpu, "order": order, "sha256": hashes,
                                         "builds": {key: str(path) for key, path in builds.items()}})
    rows = defaultdict(list)
    for ordinal, label in enumerate(order, start=1):
        run_args = SimpleNamespace(root=args.root, output=output, grh=binary(builds[label]),
                                   rtl=args.rtl, cpu=args.cpu)
        rows[label].append(run_one(run_args, ordinal, "grh", "base", label))
    if "previous" not in rows:
        rows["previous"] = rows["baseline"]
    measures = {label: summarize(rows[label], build) for label, build in builds.items()}
    report = {
        "mean": measures,
        "change_vs_previous_pct": percent_change(measures["candidate"], measures["previous"]),
        "change_vs_baseline_pct": percent_change(measures["candidate"], measures["baseline"]),
        "runs": rows,
    }
    run_args = SimpleNamespace(root=args.root, grh=binary(args.candidate), rtl=args.rtl, cpu=args.cpu)
    report["profile"] = profile(run_args, output / "profile")
    if any(digest(Path(path)) != sha for path, sha in hashes.items()):
        raise ValueError("measurement inputs changed during sampling")
    save(output / "summary.json", report)
    print(json.dumps({key: value for key, value in report.items() if key != "runs"}, indent=2))


def compare_gsim(args):
    output = args.output
    output.mkdir()
    correctness = args.candidate / "correctness/comparison.json"
    verify_correctness(correctness)
    paths = (binary(args.candidate), args.gsim, correctness, args.candidate / "partition.json",
             args.candidate / "model/generation-identity.json",
             args.root / "testcase/xiangshan/ready-to-run/coremark-2-iteration.bin",
             args.root / "testcase/xiangshan/ready-to-run/riscv64-nemu-interpreter-so")
    hashes = {str(path): digest(path) for path in paths}
    order = ("gsim", "grh", "grh", "gsim")
    save(output / "registration.json", {"cpu": args.cpu, "order": order, "sha256": hashes})
    run_args = SimpleNamespace(root=args.root, output=output, grh=binary(args.candidate),
                               gsim=args.gsim, rtl=args.rtl, cpu=args.cpu)
    rows = [run_one(run_args, index, design, "base")
            for index, design in enumerate(order, 1)]
    if any(digest(path) != hashes[str(path)] for path in paths):
        raise ValueError("GSIM comparison inputs changed during measurement")
    report = summarize_group(rows, EVENT_GROUPS["base"])
    save(output / "summary.json", report)
    print(json.dumps(report, indent=2))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    partition_parser = commands.add_parser("partition")
    partition_parser.add_argument("reference", type=Path)
    partition_parser.add_argument("candidate", type=Path)
    partition_parser.add_argument("checkpoint", type=Path)
    partition_parser.add_argument("--source-reference", type=Path)
    perf_parser = commands.add_parser("perf")
    for name in ("root", "rtl", "baseline", "previous", "candidate", "baseline-correctness"):
        perf_parser.add_argument("--" + name, type=Path, required=True)
    perf_parser.add_argument("--cpu", type=int, required=True)
    perf_parser.add_argument("--output", type=Path)
    profile_parser = commands.add_parser("summarize-profile")
    profile_parser.add_argument("paired", type=Path)
    commit_parser = commands.add_parser("commit-profile")
    for name in ("root", "rtl", "candidate", "output"):
        commit_parser.add_argument("--" + name, type=Path, required=True)
    commit_parser.add_argument("--cpu", type=int, required=True)
    gsim_parser = commands.add_parser("gsim-pair")
    for name in ("root", "rtl", "candidate", "gsim", "output"):
        gsim_parser.add_argument("--" + name, type=Path, required=True)
    gsim_parser.add_argument("--cpu", type=int, required=True)
    args = parser.parse_args()
    if args.action == "partition":
        source_reference = args.source_reference.resolve() if args.source_reference else None
        partition(args.reference.resolve(), args.candidate.resolve(), args.checkpoint.resolve(), source_reference)
    elif args.action == "summarize-profile":
        summary = args.paired / "summary.json"
        result = read(summary)
        result["profile"] = summarize_profile(args.paired / "profile/samples.txt")
        save(summary, result)
    elif args.action == "commit-profile":
        verify_correctness(args.candidate / "correctness/comparison.json")
        executable = binary(args.candidate)
        sha = digest(executable)
        profile(SimpleNamespace(root=args.root, grh=executable, rtl=args.rtl, cpu=args.cpu),
                args.output, COMMIT_EVENTS)
        if digest(executable) != sha:
            raise ValueError("Commit profiling executable changed")
        save(args.output / "registration.json", {"binary": str(executable), "sha256": sha,
                                                 "cpu": args.cpu, "events": COMMIT_EVENTS})
    elif args.action == "gsim-pair":
        compare_gsim(args)
    else:
        measure(args)


if __name__ == "__main__":
    main()
